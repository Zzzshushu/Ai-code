"""包装文字擦除：检测商品包装上的文字并擦掉，避免生图时被模型重绘出错。

背景：实测参考图上的文字会被生图模型重绘且出错（「精华霜」→「框华霜」），
提示词层面禁止文字无效，因为文字本来就存在于输入图里。所以改成：
生成前先把包装文字擦掉 -> 模型没有文字可重绘 -> 产物不再出现错别字。

检测：Qwen3-VL 返回归一化文字框（实测谷雨面霜的「谷雨」「光感美白修护焕能精华霜」
      「Whitening Luminosity Cream」「®」四个区域全部框准）。
擦除：优先用 OpenCV Telea 修复——先只把文字笔画做成掩膜（保留包装表面纹理），
      再在掩膜内修复；没有 OpenCV 时退回线性插值 + 松弛迭代。全程本地计算。
"""
import logging
import math
import math
from pathlib import Path

import requests
import numpy as np
from PIL import Image

from hotshot import imageops
from hotshot.config import settings

try:
    import cv2
except ImportError:  # OpenCV 只是增强填充质量，缺失时退回插值方案
    cv2 = None

logger = logging.getLogger("hotshot.textclean")

# 实测：这个「逐行/不要遗漏」的提示词比简短提示稳定得多（3 行全中，且每次一致）
DETECT_PROMPT = (
    "这是电商商品主图。请逐行框出商品包装上出现的每一行文字，包括品牌名、中文产品名、"
    "英文产品名以及 ® 等标记，务必不要遗漏任何一行。输出 JSON："
    '{"count":行数,"texts":[{"text":"该行文字","box":[x1,y1,x2,y2]}]}，'
    "box 为相对图片宽高的 0~1000 归一化整数坐标，左上角 [x1,y1]，右下角 [x2,y2]。"
    "没有文字时 count 为 0。只输出 JSON。"
)

MERGE_IOU = 0.5   # 与已接受框重合度超过该值视为同一行文本

MARGIN_X = 0.10   # 文字框横向外扩比例（覆盖抗锯齿边缘）
MARGIN_Y = 0.25   # 文字框纵向外扩比例（覆盖上下出头笔画）
MIN_MARGIN = 3.0  # 最小外扩像素（视觉模型给的框常常刚好切在笔画上）
RELAX_PAD = 48    # 松弛窗口在孔洞外围多留的已知像素
RELAX_ITERATIONS = 200  # 松弛迭代次数：越大填充越贴合四周边界
WARN_FILL_DAMAGE = 15.0   # 可信度偏差超过它就告警（填充可能被看出来）
MAX_FILL_DAMAGE = 40.0    # 超过它说明擦除把商品画坏了，干脆放弃擦除用原图

# OpenCV 修复：只擦文字笔画而不是整个方框，配合 Telea 传播边缘，痕迹更小
STROKE_RING_PAD = 4       # 取「框外一圈中位色」的环带外扩像素
STROKE_THRESHOLD = 45.0   # 与环带中位色任一通道差超过它视为文字笔画
STROKE_MIN_RATIO = 0.02   # 框内笔画占比过低视为误检 -> 退回整框
STROKE_MAX_RATIO = 0.55   # 占比过高说明表面太花无法区分 -> 退回整框
INPAINT_RADIUS = 4

MIN_TEXTURE_RETENTION = 0.25  # 擦后文字区相对纹理保留低于它 -> 擦糊了，放弃擦字用原图

MAX_BOX_RATIO = 0.6      # 单框面积超过整图这个比例则视为误检
MIN_BOX_SIDE = 4         # 归一化坐标下的最小边长


def _iou(a: list[int], b: list[int]) -> float:
    """两个框的交并比（用较小面积归一化，避免大框吞小框时误判）。"""
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / min(area_a, area_b)


def _detect_once(image_path: Path) -> list[dict]:
    """单次调用视觉模型做文字检测。"""

    if not settings.api_key:
        return []
    import base64
    import json

    blob = base64.b64encode(image_path.read_bytes()).decode()
    body = {
        "model": settings.vlm_model,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{blob}"}},
            {"type": "text", "text": DETECT_PROMPT},
        ]}],
        "response_format": {"type": "json_object"},
        "max_tokens": 900,
    }
    try:
        response = requests.post(
            f"{settings.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {settings.api_key}"},
            json=body, timeout=settings.vlm_timeout,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"].strip()
        if content.startswith("```"):
            content = content.strip("`")
            if content.startswith("json"):
                content = content[4:]
        start, end = content.find("{"), content.rfind("}")
        data = json.loads(content[start:end + 1]) if start != -1 else {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("文字检测失败：%s", exc)
        return []

    regions = []
    for item in (data.get("texts") or []):
        box = item.get("box") or []
        if len(box) != 4:
            continue
        try:
            x1, y1, x2, y2 = (int(round(float(v))) for v in box)
        except (TypeError, ValueError):
            continue
        if x2 - x1 < MIN_BOX_SIDE or y2 - y1 < MIN_BOX_SIDE:
            continue
        if (x2 - x1) * (y2 - y1) > MAX_BOX_RATIO * 1000 * 1000:
            continue
        regions.append({"text": str(item.get("text") or "").strip(),
                        "box": [max(0, x1), max(0, y1), min(1000, x2), min(1000, y2)]})
    return regions


def detect_text_regions(image_path: Path, passes: int = 2) -> list[dict]:
    """多轮检测并合并，降低漏检（模型单次输出有随机性）。

    返回 [{"text": str, "box": [x1, y1, x2, y2]}]（0~1000 归一化）。
    """
    merged: list[dict] = []
    for _ in range(max(1, passes)):
        for region in _detect_once(image_path):
            if all(_iou(region["box"], seen["box"]) < MERGE_IOU for seen in merged):
                merged.append(region)
    return merged


def _to_pixel_boxes(regions, width, height, margin_x=MARGIN_X, margin_y=MARGIN_Y):
    """归一化文字框 -> 像素框。

    视觉模型给的是「包含式」坐标，且常常刚好切在笔画上，所以向外取整
    （左上 floor、右下 ceil）并保证最小外扩 MIN_MARGIN 像素。
    """
    boxes = []
    for region in regions:
        x1, y1, x2, y2 = region["box"]
        px1, px2 = x1 * width / 1000.0, x2 * width / 1000.0
        py1, py2 = y1 * height / 1000.0, y2 * height / 1000.0
        mx = max(MIN_MARGIN, (px2 - px1) * margin_x)
        my = max(MIN_MARGIN, (py2 - py1) * margin_y)
        box = (int(max(0, math.floor(px1 - mx))), int(max(0, math.floor(py1 - my))),
               int(min(width, math.ceil(px2 + mx))), int(min(height, math.ceil(py2 + my))))
        if box[2] - box[0] >= 2 and box[3] - box[1] >= 2:
            boxes.append(box)
    return boxes


GROW_TOLERANCE = 20       # 偏离该侧中位色超过它就算异常像素
GROW_MIN_RATIO = 0.04     # 异常像素少于这个比例视为噪点
GROW_MAX_RATIO = 0.35     # 超过这个比例说明整条线被真实边界劈开，不能算笔画
GROW_RATIO = 0.15         # 单侧每轮最多外扩框尺寸的这个比例
GROW_MAX = 12             # 单侧每轮最多外扩像素
GROW_ROUNDS = 8           # 最多扩几轮


def _edge_has_stroke(line) -> bool:
    """紧邻框边的一条线上是否还压着笔画。

    区分「残留笔画」和「真实边界」：笔画只占少数像素，真实边界会把整条线
    劈成两大块。用自身中位色做参照，按偏离像素的占比判断——这样不会因为
    瓶身与木盖的交界线（实测踩过这个坑）把框一路撑大。
    """
    count = line.shape[0]
    if count < 8:
        return False
    median = np.median(line, axis=0)
    deviation = np.abs(line - median).max(axis=1)
    ratio = float((deviation > GROW_TOLERANCE).mean())
    return GROW_MIN_RATIO <= ratio <= GROW_MAX_RATIO


def _grow_box(arr, box, width, height):
    """把文字框向外扩张，直到紧邻的一圈不再压到笔画为止。

    视觉模型给的框经常刚好切掉笔画的一小截（实测 OLAY 的 logo 擦完留残影），
    扩到圈外干净为止，残留才不会被抄进生图产物。
    """
    x1, y1, x2, y2 = box
    step_x = max(2, min(GROW_MAX, int((x2 - x1) * GROW_RATIO)))
    step_y = max(2, min(GROW_MAX, int((y2 - y1) * GROW_RATIO)))
    for _ in range(GROW_ROUNDS):
        changed = False
        if y1 > 0 and _edge_has_stroke(arr[y1 - 1, x1:x2]):
            y1 = max(0, y1 - step_y)
            changed = True
        if y2 < height and _edge_has_stroke(arr[y2, x1:x2]):
            y2 = min(height, y2 + step_y)
            changed = True
        if x1 > 0 and _edge_has_stroke(arr[y1:y2, x1 - 1]):
            x1 = max(0, x1 - step_x)
            changed = True
        if x2 < width and _edge_has_stroke(arr[y1:y2, x2]):
            x2 = min(width, x2 + step_x)
            changed = True
        if not changed:
            break
    return (x1, y1, x2, y2)


def _interp_line(values, known_index, length):
    """把已知锚点插值成一条长度为 length 的线，返回 shape=(length, 3)。

    锚点先做一次中值滤波：框外残留的单像素笔画会把插值整条带偏（实测过）。
    """
    count = values.shape[0]
    if count >= 5:
        padded = np.pad(values, ((2, 2), (0, 0)), mode="edge")
        stacked = np.stack([padded[i:i + count] for i in range(5)])
        values = np.median(stacked, axis=0)
    positions = np.arange(length)
    return np.stack([np.interp(positions, known_index, values[:, c]) for c in range(3)], axis=1)


def _linear_fill(image_arr, hole):
    """线性插值填充孔洞：先按列（取上下邻居），再按行兜底。

    文字带通常「扁而宽」——上下边界只有几个像素，左右边界却有几百像素。
    按列插值取的是最近的已知像素，比按行横跨整个商品准确得多；对宽文字带
    （比如横跨整个瓶身的英文大字）按行插值会把背景颜色拖进商品里，实测会
    在瓶身上留下横向白带。
    """
    out = image_arr.astype(np.float32)
    known = ~hole
    height, width = hole.shape
    ys = np.arange(height)
    xs = np.arange(width)

    done = np.zeros(width, dtype=bool)
    for x in range(width):
        if not hole[:, x].any():
            done[x] = True
            continue
        known_y = ys[known[:, x]]
        if known_y.size >= 2:
            out[:, x, :] = _interp_line(out[known_y, x, :], known_y, height)
            done[x] = True

    still = hole & ~done[None, :]
    if still.any():
        for y in range(height):
            if not still[y].any():
                continue
            known_x = xs[known[y]]
            if known_x.size >= 2:
                out[y, :, :] = _interp_line(out[y, known_x, :], known_x, width)
    return out


def _fill_damage(vertical, horizontal, hole):
    """填充可信度：两种插值方向的结果差多少（0~255）。

    差得大说明这个孔洞横跨了强边界（文字压到了商品轮廓外的背景），
    两条路径给出的颜色不一致，填充结果不可信 -> 宁可不用擦除版。
    """
    if not hole.any():
        return 0.0
    diff = np.abs(vertical[hole] - horizontal[hole])
    return float(diff.mean())


def _relax(arr, hole, iterations=RELAX_ITERATIONS):
    """孔洞内反复取 4 邻域均值（Jacobi 松弛），已知像素固定。

    线性插值只在插值方向上连续，补丁与另一方向的边界仍有台阶；松弛后与四周边界都连续，
    肉眼看不到矩形补丁的痕迹。
    """
    out = arr.astype(np.float32).copy()
    for _ in range(iterations):
        avg = (np.roll(out, 1, 0) + np.roll(out, -1, 0) +
               np.roll(out, 1, 1) + np.roll(out, -1, 1)) * 0.25
        out[hole] = avg[hole]
    return out


def _stroke_mask(arr, box):
    """框内文字笔画掩膜：与框外一圈中位色差异明显的像素。

    只擦笔画而不是整个方框，包装表面的纹理（布料/皮革颗粒）得以保留；
    表面太花（差异像素占比过高）或太干净（占比过低）时返回 None，退回整框。
    """
    height, width = arr.shape[:2]
    x1, y1, x2, y2 = box
    pad = STROKE_RING_PAD
    oy1, oy2 = max(0, y1 - pad), min(height, y2 + pad)
    ox1, ox2 = max(0, x1 - pad), min(width, x2 + pad)
    if oy2 - oy1 < 6 or ox2 - ox1 < 6:
        return None
    outer = arr[oy1:oy2, ox1:ox2]
    inner_top, inner_bottom = y1 - oy1, y2 - oy1
    inner_left, inner_right = x1 - ox1, x2 - ox1
    ring = np.ones(outer.shape[:2], dtype=bool)
    ring[inner_top:inner_bottom, inner_left:inner_right] = False
    ring_pixels = outer[ring]
    if ring_pixels.size < 16:
        return None
    median = np.median(ring_pixels.reshape(-1, 3), axis=0)
    inner = arr[y1:y2, x1:x2]
    diff = np.abs(inner - median).max(axis=2)
    stroke = diff > STROKE_THRESHOLD
    ratio = float(stroke.mean())
    if ratio < STROKE_MIN_RATIO or ratio > STROKE_MAX_RATIO:
        return None
    return stroke


def _inpaint_fill(arr, boxes):
    """OpenCV Telea 修复：掩膜只盖文字笔画，表面纹理被保留下来。"""
    height, width = arr.shape[:2]
    mask = np.zeros((height, width), dtype=np.uint8)
    for box in boxes:
        x1, y1, x2, y2 = _grow_box(arr, box, width, height)
        stroke = _stroke_mask(arr, (x1, y1, x2, y2))
        if stroke is None:
            mask[y1:y2, x1:x2] = 255
        else:
            mask[y1:y2, x1:x2] = np.where(stroke, 255, 0).astype(np.uint8)
    if not mask.any():
        return arr
    kernel = np.ones((3, 3), dtype=np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    mask = cv2.dilate(mask, kernel, iterations=1)
    bgr = arr.astype(np.uint8)[:, :, ::-1]
    repaired = cv2.inpaint(bgr, mask, INPAINT_RADIUS, cv2.INPAINT_TELEA)
    return repaired[:, :, ::-1].astype(np.float32)


def _texture_retention(original_arr, clean_arr, boxes):
    """擦后文字区「相对纹理保留」：clean 的内/外边缘能量比 除以 原图的内/外比。

    接近 1 表示区域与周边纹理保持一致；明显小于 1（例如 <0.25）说明文字区被擦成
    模糊色块（相对周边变平），应放弃擦字改用原图，避免把糊块喂给生图模型。
    """
    def _energy(arr):
        gray = np.asarray(Image.fromarray(
            np.clip(arr, 0, 255).astype(np.uint8)).convert("L"), dtype=np.float32)
        gx = np.abs(np.diff(gray, axis=1, prepend=0))
        gy = np.abs(np.diff(gray, axis=0, prepend=0))
        return (gx + gy) / 2.0

    height, width = original_arr.shape[:2]
    mask = np.zeros((height, width), dtype=bool)
    for x1, y1, x2, y2 in boxes:
        mask[y1:y2, x1:x2] = True
    inside, outside = mask, ~mask
    if not inside.any() or not outside.any():
        return 1.0
    e_orig = _energy(original_arr)
    e_clean = _energy(clean_arr)
    ratio_orig = float(e_orig[inside].mean() / (e_orig[outside].mean() + 1e-6))
    ratio_clean = float(e_clean[inside].mean() / (e_clean[outside].mean() + 1e-6))
    return ratio_clean / (ratio_orig + 1e-6)


def _fill_holes(image: Image.Image, boxes: list[tuple[int, int, int, int]]):
    """擦掉文字框：有 OpenCV 走 Telea（只擦笔画），否则退回插值 + 松弛。

    返回 (图像, 可信度偏差)；可信度仍用两种插值方向的差异估（不依赖 OpenCV）。
    """
    width, height = image.size
    arr = np.asarray(image.convert("RGB"), dtype=np.float32)
    hole = np.zeros((height, width), dtype=bool)
    grown = []
    for box in boxes:
        g = _grow_box(arr, box, width, height)
        grown.append(g)
        x1, y1, x2, y2 = g
        hole[y1:y2, x1:x2] = True

    vertical = _linear_fill(arr, hole)
    # 对照：按行插值（转置后复用同一函数），两个方向的差异就是填充可信度
    horizontal = _linear_fill(arr.transpose(1, 0, 2).copy(), hole.T.copy()).transpose(1, 0, 2)
    damage = _fill_damage(vertical, horizontal, hole)

    if cv2 is not None:
        out = _inpaint_fill(arr, grown)
    else:
        out = vertical
        if hole.any():
            ys, xs = np.nonzero(hole)
            wy1, wy2 = max(0, ys.min() - RELAX_PAD), min(height, ys.max() + 1 + RELAX_PAD)
            wx1, wx2 = max(0, xs.min() - RELAX_PAD), min(width, xs.max() + 1 + RELAX_PAD)
            out[wy1:wy2, wx1:wx2] = _relax(out[wy1:wy2, wx1:wx2], hole[wy1:wy2, wx1:wx2])
    return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8), "RGB"), damage


def erase_regions(image: Image.Image, boxes: list[tuple[int, int, int, int]]) -> Image.Image:
    """擦除文字框（对外接口，只返回图像）。"""
    if not boxes:
        return image
    return _fill_holes(image, boxes)[0]


def clean_reference(image_path: Path, dest_path: Path, passes: int = 2) -> dict:
    """检测并擦除包装文字，输出干净参考图。

    返回 {clean_path, clean_phash, text_boxes}；未检测到文字时返回 {}。
    """
    regions = detect_text_regions(image_path, passes=passes)
    if not regions:
        return {}
    if not dest_path.is_absolute():
        dest_path = settings.root / dest_path
    image = Image.open(image_path).convert("RGB")
    original_arr = np.asarray(image, dtype=np.float32)
    applied, boxes = [], []
    for region in regions:
        pixel_boxes = _to_pixel_boxes([region], image.width, image.height)
        if pixel_boxes:
            boxes.append(pixel_boxes[0])
            applied.append(region)
    image, damage = _fill_holes(image, boxes)
    retention = _texture_retention(original_arr, np.asarray(image, dtype=np.float32), boxes)
    if retention < MIN_TEXTURE_RETENTION:
        logger.warning(
            "擦字后文字区纹理被抹平（相对保留 %.0f%%），放弃擦字改用原图：%s",
            retention * 100, image_path,
        )
        return {}
    if damage > MAX_FILL_DAMAGE:
        logger.warning("擦除可信度过低（偏差 %.1f），放弃擦除改用原图：%s", damage, image_path)
        return {}
    if damage > WARN_FILL_DAMAGE:
        logger.warning("擦除可信度偏低（偏差 %.1f），填充痕迹可能可见：%s", damage, image_path)

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(dest_path, format="JPEG", quality=92)
    return {
        "clean_path": str(dest_path.relative_to(settings.root)).replace("\\", "/"),
        "clean_phash": imageops.phash(image),
        "text_boxes": applied,
    }

"""本地合成：背景池 + 商品抠图合成（路线 A，零 API 成本）。

思路：背景图（场景）可跨商品复用；商品用白底主图本地抠出，
再合成到背景上。商品像素 100% 保真，一张背景可给 N 个商品用。

现状与天花板：
- 抠图是「白底/纯色底」版：基于到背景色的距离 + Otsu 自适应阈值，
  对彩色商品效果干净；白色商品（背景接近商品色）分不出来，会整图矩形兜底。
- 背景目前是程序化生成（渐变/光斑/桌面），干净但有塑料感；
  充值后把 local_background 换成本地不依赖 API 的接口不变，切真实背景只需改一行。
- 将来可把 cutout 换成 RMBG-2.0 之类抠图模型 / OpenCV GrabCut，合成不动。
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

SIZE = (1024, 1024)


# ---------------------------------------------------------------- 背景估计 + 抠图

def _bg_color(image: Image.Image, frame: int = 24) -> np.ndarray:
    """用四边画框区域的中位色估计背景色（3,）。"""
    a = np.asarray(image.convert("RGB"), dtype=np.float32)
    h, w = a.shape[:2]
    frame = min(frame, h // 4, w // 4)
    edges = np.concatenate(
        [a[:frame].reshape(-1, 3), a[-frame:].reshape(-1, 3),
         a[:, :frame].reshape(-1, 3), a[:, -frame:].reshape(-1, 3)]
    )
    return np.median(edges, axis=0)


def _otsu(values: np.ndarray, bins: int = 64) -> float:
    """一维 Otsu 阈值。单峰分布时返回接近 0 的低值（调用方有兜底）。"""
    hist, edges = np.histogram(values, bins=bins, range=(0.0, 255.0))
    centers = (edges[:-1] + edges[1:]) / 2.0
    total = hist.sum()
    if total == 0:
        return 16.0
    w = np.cumsum(hist)
    mean = np.cumsum(hist * centers)
    mu_total = mean[-1] / total
    best_t, best_var = 0.0, -1.0
    for i in range(1, bins):
        w0, w1 = w[i - 1], total - w[i - 1]
        if w0 < 2 or w1 < 2:
            continue
        m0 = mean[i - 1] / w0
        m1 = (mu_total * total - mean[i - 1]) / w1
        var = w0 * w1 * (m0 - m1) ** 2
        if var > best_var:
            best_var, best_t = var, centers[i - 1]
    return float(best_t)


def cutout(image: Image.Image, soften: float = 16.0, min_coverage: float = 0.06) -> Image.Image:
    """白底主图 -> 透明底商品图（已裁剪到主体包围盒）。

    返回 RGBA；若检测不到可靠主体（如白色商品），兜底返回整图矩形 RGBA。
    """
    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    bg = _bg_color(image)
    dist = np.sqrt(((rgb - bg) ** 2).sum(axis=2))  # H,W，到背景色的欧氏距离
    t = _otsu(dist)
    alpha = np.clip((dist - (t - soften / 2.0)) / soften, 0.0, 1.0) * 255.0
    alpha_img = Image.fromarray(alpha.astype(np.uint8), "L")
    alpha_img = alpha_img.filter(ImageFilter.GaussianBlur(1.6))  # 边缘羽化

    # 兜底：几乎抠不出东西（白色商品 / 纯色图）就退回整图矩形
    strong = np.asarray(alpha_img).astype(np.float32)
    coverage = float((strong > 200).sum()) / strong.size
    if coverage < min_coverage:
        rgba = image.convert("RGBA")
        rgba.putalpha(Image.new("L", rgba.size, 255))
        return rgba

    rgba = image.convert("RGBA")
    rgba.putalpha(alpha_img)
    bbox = alpha_img.getbbox()
    if bbox:
        rgba = rgba.crop(bbox)
    return rgba


# ---------------------------------------------------------------- 阴影 + 合成

def _soft_shadow(fg: Image.Image, width: float = 1.2, height: float = 0.15,
                 alpha_max: int = 72) -> Image.Image:
    """商品脚下椭圆渐变投影（RGBA，比商品略宽、只有一小条高度）。"""
    fw, fh = fg.size
    sw, sh = max(24, round(fw * width)), max(8, round(fh * height))
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    r = np.sqrt(((xx + 0.5 - sw / 2.0) / (sw * 0.52)) ** 2 +
                ((yy + 0.5 - sh * 0.55) / (sh * 0.48)) ** 2)
    a = np.clip(1.0 - r, 0.0, 1.0) ** 2.2 * alpha_max
    img = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    img.putalpha(Image.fromarray(a.astype(np.uint8), "L"))
    return img


def composite_product(product: Image.Image, background: Image.Image, scale: float = 0.72,
                      x_ratio: float = 0.5, bottom_margin: float = 0.03,
                      with_shadow: bool = True) -> Image.Image:
    """把透明底商品合成到背景：缩放 -> 定位 -> 阴影 -> 粘贴。"""
    bg = background.convert("RGB").copy()
    fg = product
    if fg.mode != "RGBA":
        fg = fg.convert("RGBA")
    fg_h = max(40, round(bg.height * scale))
    fg_w = max(40, round(fg.width * fg_h / fg.height))
    fg = fg.resize((fg_w, fg_h), Image.Resampling.LANCZOS)

    margin = round(bg.height * bottom_margin)
    x = round(bg.width * x_ratio) - fg.width // 2
    y = bg.height - margin - fg.height
    if with_shadow and fg.getbbox() is not None:
        sh = _soft_shadow(fg)
        sx = x + (fg.width - sh.width) // 2
        sy = bg.height - margin - sh.height
        bg.paste(sh, (sx, sy), sh)
    bg.paste(fg, (x, y), fg)
    return bg


# ---------------------------------------------------------------- 程序化背景（演示用）

def _vertical_gradient(top, bottom, size) -> Image.Image:
    w, h = size
    t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    top = np.asarray(top, dtype=np.float32)[None, None, :]
    bottom = np.asarray(bottom, dtype=np.float32)[None, None, :]
    a = (top * (1.0 - t) + bottom * t).repeat(w, axis=1)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGB")


def _soft_blobs(size, blobs) -> Image.Image:
    """blobs: (y_ratio, x_ratio, r_ratio, color, strength)；叠加柔和光斑。"""
    base = np.zeros((*size, 3), dtype=np.float32)
    h, w = size
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    for y_r, x_r, r_r, color, strength in blobs:
        cy, cx, rr = y_r * h, x_r * w, r_r * max(h, w)
        d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        m = np.clip(1.0 - d / rr, 0.0, 1.0) ** 2 * strength
        base += m[..., None] * np.asarray(color, dtype=np.float32)[None, None, :]
    return base


def _bg_white(size):
    img = _vertical_gradient((255, 255, 255), (252, 252, 252), size)
    # 底部地面投影
    overlay = _soft_blobs(size, [(0.86, 0.5, 0.38, (120, 120, 120), 26)])
    arr = np.asarray(img, dtype=np.float32) * (1 - overlay / 255) + overlay
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def _bg_studio(size):
    img = _vertical_gradient((246, 246, 246), (232, 230, 228), size)
    overlay = _soft_blobs(size, [(0.5, 0.5, 0.55, (255, 255, 255), 30),
                                 (0.88, 0.5, 0.4, (120, 120, 120), 22)])
    arr = np.asarray(img, dtype=np.float32) * (1 - overlay / 255) + overlay
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def _bg_home(size):
    w, h = size
    wall = _vertical_gradient((252, 248, 242), (246, 236, 224), (w, round(h * 0.76)))
    table = _vertical_gradient((216, 182, 144), (200, 164, 124), (w, h - wall.height))
    img = Image.new("RGB", size)
    img.paste(wall, (0, 0))
    img.paste(table, (0, wall.height))
    overlay = _soft_blobs(size, [
        (0.22, 0.78, 0.42, (255, 250, 238), 42),    # 窗边光
        (0.30, 0.10, 0.20, (128, 150, 108), 26),    # 虚化植物（左）
        (0.18, 0.90, 0.16, (120, 142, 100), 20),    # 虚化植物（右）
    ])
    arr = np.asarray(img, dtype=np.float32) * (1 - overlay / 255) + overlay
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def _bg_outdoor(size):
    w, h = size
    sky = _vertical_gradient((208, 226, 240), (232, 240, 246), (w, round(h * 0.48)))
    stone = _vertical_gradient((226, 224, 219), (214, 212, 206), (w, round(h * 0.22)))
    grass = _vertical_gradient((152, 182, 122), (128, 160, 104), (w, h - sky.height - stone.height))
    img = Image.new("RGB", size)
    img.paste(sky, (0, 0)); img.paste(stone, (0, sky.height)); img.paste(grass, (0, sky.height + stone.height))
    overlay = _soft_blobs(size, [
        (0.24, 0.35, 0.30, (255, 250, 235), 34),    # 清晨光
        (0.20, 0.78, 0.22, (110, 138, 92), 24),     # 虚化树影
    ])
    arr = np.asarray(img, dtype=np.float32) * (1 - overlay / 255) + overlay
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def _bg_festival(size):
    img = _vertical_gradient((255, 214, 160), (238, 116, 86), size)
    overlay = _soft_blobs(size, [
        (0.30, 0.30, 0.30, (255, 236, 190), 40),
        (0.45, 0.72, 0.24, (180, 60, 60), 32),
        (0.62, 0.18, 0.20, (255, 200, 140), 26),
        (0.80, 0.55, 0.34, (200, 90, 70), 22),
    ])
    arr = np.asarray(img, dtype=np.float32) * (1 - overlay / 255) + overlay
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def _bg_lifestyle(size):
    w, h = size
    wall = _vertical_gradient((246, 241, 232), (240, 232, 220), (w, round(h * 0.62)))
    table = _vertical_gradient((228, 202, 162), (212, 180, 138), (w, h - wall.height))
    img = Image.new("RGB", size)
    img.paste(wall, (0, 0)); img.paste(table, (0, wall.height))
    overlay = _soft_blobs(size, [
        (0.25, 0.55, 0.36, (255, 250, 240), 36),    # 窗光
        (0.78, 0.12, 0.14, (196, 168, 128), 22),    # 近景桌面暖调
    ])
    arr = np.asarray(img, dtype=np.float32) * (1 - overlay / 255) + overlay
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


BACKGROUND_FACTORIES = {
    "home": _bg_home, "outdoor": _bg_outdoor, "studio": _bg_studio,
    "festival": _bg_festival, "white": _bg_white, "lifestyle": _bg_lifestyle,
}


def local_background(scene: str, size=SIZE) -> Image.Image:
    """程序化场景背景（演示用）。给同一个商品的多个场景各调一次即可。"""
    factory = BACKGROUND_FACTORIES.get(scene)
    if factory is None:
        raise KeyError(f"未知场景：{scene}")
    return factory(size)

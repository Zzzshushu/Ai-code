"""最小生图试验：商品图 -> 大模型 -> 生图 -> 左右对比页。

目的：在搭完整系统之前，用最小成本验证「商品图 + 提示词 -> 模型生图」这条链路的效果。

用法：
  # 1) 公开商品图 URL
  python mini/gen_preview.py --image "https://xxx.jpg" --scene home --scene outdoor

  # 2) 本地图片
  python mini/gen_preview.py --image "E:\\pics\\a.jpg"

  # 3) 批量（每行一个 URL 或本地路径，# 开头为注释）
  python mini/gen_preview.py --images-file mini/images.txt --max-images 2

  # 4) 只下载不调模型（不花钱，先确认输入图正常）
  python mini/gen_preview.py --images-file mini/images.txt --dry-run

产物：
  output/mini/inputs/     下载并归一化后的输入图
  output/mini/gen/        生成的图
  output/mini/raw/        接口原始响应（排查用）
  output/mini/report.html 左右对比页（用浏览器打开）

说明：
  不同厂商的图像接口字段名不一样（硅基流动 image_size/batch_size，OpenAI size/n），
  脚本会按候选形态依次试探，成功后把命中的形态记到 output/mini/api_shape.json，后续直接复用。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import time
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "output" / "mini"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


def load_env():
    """读取项目根目录 .env（不覆盖已有环境变量）。"""
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def cfg(*names, default=""):
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return default


SCENES = {
    "home": {
        "label": "家居场景",
        "scene": "浅色原木桌面上，窗边自然光，背景是虚化的绿植与暖色墙面，干净明亮的居家氛围",
        "style": "高级商业摄影，柔和自然光，浅景深",
    },
    "outdoor": {
        "label": "户外自然场景",
        "scene": "户外石质台面，清晨柔光，背景是虚化的草地与树影",
        "style": "自然光商业摄影，通透干净",
    },
    "festival": {
        "label": "节日促销氛围",
        "scene": "暖红与金色调的节日背景，柔和光斑与少量装饰元素虚化在后方",
        "style": "节日促销视觉，高级不杂乱",
    },
    "white": {
        "label": "纯白底主图",
        "scene": "纯白无缝背景，影棚柔光，商品下方有自然浅灰投影",
        "style": "电商白底主图，干净利落",
    },
}


def build_prompt(scene_key: str) -> str:
    """结构化提示词：对齐项目一 imagegen 的写法，重点约束「商品本体不变」。"""
    item = SCENES[scene_key]
    return (
        "Use case: e-commerce marketing\n"
        f"Asset type: 电商商品营销图（{item['label']}）\n"
        f"Scene/backdrop: {item['scene']}\n"
        f"Style/medium: {item['style']}\n"
        "Composition/framing: 商品居中或三分法，主体完整不被裁切，四周保留少量留白\n"
        "Preserve: 严格保持参考图中商品的形状、颜色、材质、图案、比例与结构不变，只替换背景、光线与氛围\n"
        "Constraints: 不生成任何文字、字母、数字、水印、logo、品牌标识；不改变商品结构；不添加第二个商品\n"
        "Brightness: 整体明亮通透，避免昏暗、暗调、偏色\n"
        "Avoid: 低清晰度、模糊、畸形、杂乱背景、过曝、商品变形"
    )


def normalize_image(raw: bytes, max_side: int = 1600) -> bytes:
    """EXIF 旋转 -> RGB -> 等比缩放到最长边 max_side -> JPEG。"""
    image = Image.open(io.BytesIO(raw))
    image = ImageOps.exif_transpose(image).convert("RGB")
    if max(image.size) > max_side:
        scale = max_side / max(image.size)
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                             Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=92)
    return buffer.getvalue()


def download_image(source: str, timeout: float = 30.0) -> bytes:
    """下载或读取本地图片，统一返回 bytes。"""
    if source.startswith(("http://", "https://")):
        response = requests.get(source, headers={"User-Agent": UA}, timeout=timeout)
        response.raise_for_status()
        return response.content
    return Path(source).read_bytes()
def _data_uri(path: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()


def _headers(key: str) -> dict:
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


# 候选接口形态：不同厂商字段名不同，逐个试探并在成功后记住
SHAPES = {
    "sf_json": "JSON /images/generations + image_size + batch_size + image(base64)",
    "sf_size_n": "JSON /images/generations + size + n + image(base64)",
    "edits_multipart": "multipart /images/edits + image(文件) + size + n",
}


def call_api(shape, base, key, model, prompt, size, n, ref, timeout):
    """按指定形态调用图像接口，返回 (response, 请求摘要)。"""
    root = base.rstrip("/")
    if shape in ("sf_json", "sf_size_n"):
        body = {"model": model, "prompt": prompt}
        if shape == "sf_json":
            body["image_size"] = size
            body["batch_size"] = n
        else:
            body["size"] = size
            body["n"] = n
        if ref is not None:
            body["image"] = _data_uri(ref)
        response = requests.post(f"{root}/images/generations", headers=_headers(key),
                                 json=body, timeout=timeout)
        summary = {k: (f"<{len(v)} 字符>" if isinstance(v, str) and len(v) > 64 else v)
                   for k, v in body.items()}
    else:
        data = {"model": model, "prompt": prompt, "size": size, "n": str(n)}
        files = {"image": ("product.jpg", ref.read_bytes(), "image/jpeg")} if ref else None
        response = requests.post(f"{root}/images/edits",
                                 headers={"Authorization": f"Bearer {key}"},
                                 data=data, files=files, timeout=timeout)
        summary = {"model": model, "prompt": prompt, "size": size, "n": n,
                   "image": "multipart 文件"}
    return response, summary


def decode_images(response) -> list[bytes]:
    """兼容 b64_json / url / images[].url 等返回形态。"""
    try:
        payload = response.json()
    except Exception:
        return []
    items = payload.get("data") or payload.get("images") or []
    if isinstance(items, dict):
        items = [items]
    out: list[bytes] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if item.get("b64_json"):
            out.append(base64.b64decode(item["b64_json"]))
        elif item.get("url"):
            got = requests.get(item["url"], timeout=60)
            got.raise_for_status()
            out.append(got.content)
    return out


def save_raw(tag: str, response) -> str:
    """把接口原始响应落盘，便于排查字段名问题。"""
    OUT.joinpath("raw").mkdir(parents=True, exist_ok=True)
    path = OUT / "raw" / f"{tag}.json"
    try:
        path.write_text(json.dumps(response.json(), ensure_ascii=False)[:20000], encoding="utf-8")
    except Exception:
        path.write_text(response.text[:20000], encoding="utf-8")
    return path.name


def shape_cache_path() -> Path:
    return OUT / "api_shape.json"
def _esc(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


REPORT_HEAD = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>生图试验对比</title><style>
:root{color-scheme:light}
body{margin:0;padding:24px;background:#f6f7f9;color:#111;
  font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
h1{font-size:20px;margin:0 0 6px}
.summary{color:#555;margin-bottom:20px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:16px;margin-bottom:18px}
.card h2{font-size:15px;margin:0 0 4px}
.meta{color:#6b7280;font-size:12px;margin:0 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px}
figure{margin:0;background:#fafafa;border:1px solid #eee;border-radius:8px;overflow:hidden}
figure img{display:block;width:100%;height:240px;object-fit:contain;background:#fff}
figcaption{padding:6px 8px;font-size:12px;color:#555;border-top:1px solid #eee}
.err{grid-column:1/-1;background:#fef2f2;border:1px solid #fecaca;color:#991b1b;
  border-radius:8px;padding:10px;font-size:12px;word-break:break-all}
details{margin-top:10px}
summary{cursor:pointer;color:#2563eb;font-size:12px}
pre{white-space:pre-wrap;background:#f8fafc;border:1px solid #eee;border-radius:6px;
  padding:10px;font-size:12px;color:#334155}
</style></head><body>"""


def render_report(records, model, base, dry_run, seconds):
    ok = sum(1 for r in records if r["status"] == "ok")
    failed = sum(1 for r in records if r["status"] == "failed")
    parts = [REPORT_HEAD]
    parts.append(f"<h1>生图试验对比（{len(records)} 个场景，成功 {ok} / 失败 {failed}）</h1>")
    parts.append(
        f'<p class="summary">模型 <code>{_esc(model)}</code> · 接口 {_esc(base)} · '
        f'耗时 {seconds:.0f}s{" · 试跑模式（未调用模型）" if dry_run else ""}</p>'
    )
    for rec in records:
        figures = [f'<figure><img src="{rec["input_rel"]}" loading="lazy">'
                   f'<figcaption>原图 · {_esc(rec["input_note"])}</figcaption></figure>']
        if rec["status"] == "ok":
            for rel, elapsed, shape in zip(rec["files"], rec["elapsed"], rec["shapes"]):
                figures.append(f'<figure><img src="{rel}" loading="lazy">'
                               f'<figcaption>生成图 · {elapsed:.0f}s · {_esc(shape)}</figcaption></figure>')
        elif rec["status"] == "skipped":
            figures.append('<div class="err">试跑模式：未调用模型</div>')
        else:
            figures.append(f'<div class="err">生成失败：{_esc(rec["error"])}</div>')
        parts.append(
            f'<section class="card"><h2>{_esc(rec["input_name"])} · {_esc(rec["label"])}</h2>'
            f'<p class="meta">场景 {_esc(rec["scene"])} · 状态 {rec["status"]}</p>'
            f'<div class="grid">{"".join(figures)}</div>'
            f'<details><summary>查看提示词</summary><pre>{_esc(rec["prompt"])}</pre></details>'
            "</section>"
        )
    parts.append("</body></html>")
    return "\n".join(parts)


def sniff_ext(blob: bytes) -> str:
    if blob[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if blob[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return ".webp"
    return ".png"
def load_cached_shape():
    path = shape_cache_path()
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8")).get("shape")
        except Exception:
            return None
    return None


def save_cached_shape(shape: str):
    OUT.mkdir(parents=True, exist_ok=True)
    shape_cache_path().write_text(
        json.dumps({"shape": shape, "updated_at": datetime.now().isoformat(timespec="seconds")},
                   ensure_ascii=False),
        encoding="utf-8",
    )


def try_generate(base, key, model, prompt, size, n, ref, timeout):
    """按候选形态生成图片；命中后记住形态，后续调用直接复用。"""
    order: list[str] = []
    cached = load_cached_shape()
    if cached in SHAPES:
        order.append(cached)
    order += [name for name in SHAPES if name not in order]

    errors: list[str] = []
    for shape in order:
        started = time.time()
        try:
            response, _ = call_api(shape, base, key, model, prompt, size, n, ref, timeout)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{shape}: 请求异常 {exc}")
            continue
        elapsed = time.time() - started
        tag = f"{datetime.now():%H%M%S}_{shape}"
        if response.status_code == 200:
            images = decode_images(response)
            if images:
                save_cached_shape(shape)
                save_raw(f"{tag}_ok", response)
                return shape, images, "", elapsed
            errors.append(f"{shape}: HTTP 200 但未解析到图片（见 raw/{save_raw(tag, response)}）")
        else:
            errors.append(f"{shape}: HTTP {response.status_code} {response.text[:200]}"
                          f"（见 raw/{save_raw(tag, response)}）")
    return None, [], " | ".join(errors), 0.0


def collect_sources(args) -> list[str]:
    sources = list(args.image or [])
    if args.images_file:
        for line in Path(args.images_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                sources.append(line)
    return sources
def main() -> int:
    args = build_parser().parse_args()
    load_env()
    base = cfg("IMAGE_BASE_URL", "LLM_BASE_URL", default="https://api.siliconflow.cn/v1")
    key = cfg("IMAGE_API_KEY", "LLM_API_KEY")
    model = args.model or cfg("IMAGE_MODEL", default="Qwen/Qwen-Image")
    scenes = args.scene or ["home", "outdoor"]
    sources = collect_sources(args)[: args.max_images]

    if not sources:
        print("[错误] 请用 --image 或 --images-file 指定至少一张商品图")
        return 2
    if not args.dry_run and not key:
        print("[错误] 未找到 API Key：请在项目根目录 .env 配置 IMAGE_API_KEY 或 LLM_API_KEY")
        return 2

    (OUT / "inputs").mkdir(parents=True, exist_ok=True)
    (OUT / "gen").mkdir(parents=True, exist_ok=True)
    print(f"模型 {model} | 接口 {base} | 商品 {len(sources)} 个 | 场景 {','.join(scenes)}")

    records: list[dict] = []
    started_all = time.time()
    run_stamp = f"{datetime.now():%m%d_%H%M%S}"
    for index, source in enumerate(sources, 1):
        tag = hashlib.sha256(source.encode("utf-8")).hexdigest()[:8]
        input_name = f"商品{index}"
        try:
            raw = download_image(source)
            normalized = normalize_image(raw)
            input_path = OUT / "inputs" / f"{index:02d}_{tag}.jpg"
            input_path.write_bytes(normalized)
        except Exception as exc:  # noqa: BLE001
            print(f"[{index}] 输入图处理失败：{exc}")
            for scene in scenes:
                records.append({
                    "input_name": input_name, "input_note": source[:60], "input_rel": "",
                    "scene": scene, "label": SCENES[scene]["label"], "prompt": "",
                    "status": "failed", "error": f"输入图不可用：{exc}",
                    "files": [], "elapsed": [], "shapes": [],
                })
            continue
        print(f"[{index}] 输入图就绪 {input_path.name}（{len(normalized) // 1024} KB）")

        for scene in scenes:
            prompt = build_prompt(scene)
            record = {
                "input_name": input_name, "input_note": source[:60],
                "input_rel": f"inputs/{input_path.name}", "scene": scene,
                "label": SCENES[scene]["label"], "prompt": prompt,
                "status": "pending", "error": "", "files": [], "elapsed": [], "shapes": [],
            }
            if args.dry_run:
                record["status"] = "skipped"
                records.append(record)
                continue

            shape, images, error, elapsed = try_generate(
                base, key, model, prompt, args.size, args.n, input_path, args.timeout
            )
            if images:
                for seq, blob in enumerate(images, 1):
                    name = f"{index:02d}_{tag}_{scene}_{seq}_{run_stamp}{sniff_ext(blob)}"
                    (OUT / "gen" / name).write_bytes(blob)
                    record["files"].append(f"gen/{name}")
                    record["elapsed"].append(elapsed / len(images))
                    record["shapes"].append(shape)
                record["status"] = "ok"
                print(f"    {scene}: 成功 {len(images)} 张（{elapsed:.0f}s，形态 {shape}）")
            else:
                record["status"] = "failed"
                record["error"] = error
                print(f"    {scene}: 失败 {error[:160]}")
            records.append(record)

    seconds = time.time() - started_all
    history = load_history() + records
    save_history(history)
    report = OUT / "report.html"
    report.write_text(render_report(history, model, base, args.dry_run, seconds), encoding="utf-8")
    ok = sum(1 for r in records if r["status"] == "ok")
    print(f"\n完成：本次成功 {ok} / 共 {len(records)} 个场景，耗时 {seconds:.0f}s"
          f"（历史累计 {len(history)} 条记录，对比页展示全部）")
    print(f"对比页：{report}")
    if args.open and hasattr(os, "startfile"):
        os.startfile(report)  # noqa: S606
    return 0


def history_path() -> Path:
    return OUT / "records.json"


def load_history() -> list[dict]:
    path = history_path()
    if not path.exists():
        return []
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return []


def save_history(records: list[dict]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    history_path().write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="最小生图试验：商品图 -> 大模型 -> 左右对比页")
    parser.add_argument("--image", "-i", action="append", help="商品图 URL 或本地路径，可重复")
    parser.add_argument("--images-file", help="图片清单文件（每行一个 URL/路径，# 为注释）")
    parser.add_argument("--scene", "-s", action="append", choices=sorted(SCENES),
                        help="场景，可重复；默认 home + outdoor")
    parser.add_argument("--model", "-m", help="生图模型，默认取 .env 的 IMAGE_MODEL")
    parser.add_argument("--size", default="1024x1024", help="输出尺寸，默认 1024x1024")
    parser.add_argument("--n", type=int, default=1, help="每个场景生成几张，默认 1")
    parser.add_argument("--max-images", type=int, default=3, help="最多处理几个商品（控成本）")
    parser.add_argument("--timeout", type=float, default=180.0, help="单次请求超时（秒）")
    parser.add_argument("--dry-run", action="store_true", help="只下载输入图，不调用模型")
    parser.add_argument("--open", action="store_true", help="完成后自动打开对比页")
    return parser


if __name__ == "__main__":
    raise SystemExit(main())

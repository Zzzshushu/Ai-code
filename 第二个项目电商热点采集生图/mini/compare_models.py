"""生图模型横向对比：同一张参考图 + 同一个提示词，跑多个模型，输出对比页。

换便宜模型前先在这里看效果和耗时，别直接改配置上量。

    # 从库里取 1 号商品的参考图（优先擦除版）+ 它的分析描述
    python -X utf8 mini/compare_models.py --product 1

    # 指定参考图和候选模型
    python -X utf8 mini/compare_models.py --image output/products/1/main_1_clean.jpg ^
        --models Kwai-Kolors/Kolors,Tongyi-MAI/Z-Image-Turbo,Qwen/Qwen-Image

    # 每个模型都发两种请求（带 image / 不带），验证便宜的文生图模型是否收参考图
    python -X utf8 mini/compare_models.py --product 1 --mode both

    # 只看将要发出什么请求，不花钱
    python -X utf8 mini/compare_models.py --product 1 --dry-run

结果落在 output/mini/compare/（图片 + report.html）。
"""
import argparse
import base64
import io
import sys
import time
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image
from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # 直接跑 mini/ 下的脚本也能 import hotshot

from hotshot import imagegen, pricing, prompts
from hotshot.config import settings
from hotshot.db import get_engine
from hotshot.models import product_image, product_item

# 已知支持 image（图生图）的模型；不在这个集合里的按文生图发。
# 判定口径与线上生图一致，统一走 imagegen，避免两边各写一份白名单后走偏
KNOWN_I2I = set(imagegen.REFERENCE_MODELS)

# 默认候选：当前实测能出图的文生图模型（图生图 2026-10-08 起网关不响应）
DEFAULT_CANDIDATES = (
    "Kwai-Kolors/Kolors",
    "Tongyi-MAI/Z-Image-Turbo",
    "Qwen/Qwen-Image",
)

CSS = """
body{margin:0;padding:24px;background:#f6f7f9;color:#111;
  font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
h1{font-size:20px;margin:0 0 6px}
.summary{color:#555;margin:0 0 18px}
table{border-collapse:collapse;background:#fff;border:1px solid #e5e7eb;border-radius:10px;overflow:hidden;width:100%}
th,td{padding:10px 12px;border-bottom:1px solid #f0f1f3;text-align:left;vertical-align:top;font-size:13px}
th{background:#f9fafb;font-size:12px;color:#6b7280}
img{display:block;width:240px;height:240px;object-fit:contain;background:#fff;border:1px solid #eee;border-radius:8px}
code{font-size:12px;color:#475569}
.ok{color:#047857;font-weight:600}
.fail{color:#b91c1c;font-weight:600}
.err{color:#b91c1c;font-size:12px;word-break:break-all;max-width:380px}
"""


def resolve_reference(product_id, image_path):
    """返回 (参考图路径, 商品标题描述, 是否用了擦除版)。"""
    if image_path:
        path = Path(image_path)
        if not path.is_absolute():
            path = settings.root / path
        return path, "", False
    engine = get_engine()
    with engine.connect() as conn:
        row = conn.execute(select(product_image).where(product_image.c.product_id == product_id)).mappings().first()
        product = conn.execute(select(product_item).where(product_item.c.id == product_id)).mappings().first()
    if row is None:
        raise SystemExit("商品 %s 没有图片记录，请先用 --image 指定参考图" % product_id)
    clean = row["clean_path"]
    if clean and (settings.root / clean).exists():
        return settings.root / clean, "", True
    return settings.root / row["local_path"], (product or {}).get("title") or "", False


def subject_of(product_id):
    engine = get_engine()
    with engine.connect() as conn:
        detail = conn.execute(select(product_item.c.analysis_detail).where(product_item.c.id == product_id)).scalar()
    if isinstance(detail, dict) and detail.get("desc"):
        return detail["desc"]
    return ""


def call(model, prompt, ref_path, with_image, size, timeout=180):
    body = {"model": model, "prompt": prompt, "image_size": size, "batch_size": 1}
    if with_image:
        body["image"] = "data:image/jpeg;base64," + base64.b64encode(ref_path.read_bytes()).decode()
    started = time.time()
    try:
        response = requests.post(settings.base_url.rstrip("/") + "/images/generations",
                                 headers={"Authorization": "Bearer " + settings.api_key},
                                 json=body, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return None, "%.1f" % (time.time() - started), "%s: %s" % (type(exc).__name__, exc)
    elapsed = time.time() - started
    if response.status_code != 200:
        return None, "%.1f" % elapsed, "HTTP %s %s" % (response.status_code, response.text[:180])
    items = response.json().get("images") or []
    if not items:
        return None, "%.1f" % elapsed, "返回里没有图片"
    url = items[0].get("url")
    if not url:
        return None, "%.1f" % elapsed, "返回里没有 url"
    return requests.get(url, timeout=timeout).content, "%.1f" % elapsed, ""


def save_png(blob, out_dir, model, tag):
    name = model.replace("/", "_") + ("_" + tag if tag else "") + ".png"
    path = out_dir / name
    Image.open(io.BytesIO(blob)).save(path, format="PNG")
    return path


def render(results, out_dir, prompt):
    parts = ["<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">",
             "<title>生图模型对比</title><style>", CSS, "</style></head><body>",
             "<h1>生图模型对比</h1>"]
    ok = [r for r in results if r["status"] == "ok"]
    spent = sum(pricing.image_price(r["model"]) for r in ok)
    parts.append("<p class=\"summary\">%s · 成功 %d / 共 %d · 本轮估算 ¥%.2f</p>" % (
        datetime.now().strftime("%Y-%m-%d %H:%M"), len(ok), len(results), spent))
    parts.append("<table><tr><th>产物</th><th>模型</th><th>单价</th><th>模式</th><th>耗时</th><th>结果</th></tr>")
    for item in results:
        if item["status"] == "ok":
            image = Image.open(item["path"]).convert("RGB")
            if max(image.size) > 640:
                scale = 640 / max(image.size)
                image = image.resize((round(image.width * scale), round(image.height * scale)), Image.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=85)
            cell = "<img src=\"data:image/jpeg;base64,%s\" loading=\"lazy\">" % base64.b64encode(buffer.getvalue()).decode()
            verdict = "<span class=\"ok\">成功</span>"
        else:
            cell = "-"
            verdict = "<span class=\"fail\">失败</span><div class=\"err\">%s</div>" % item["error"].replace("<", "&lt;")
        parts.append("<tr><td>%s</td><td><code>%s</code></td><td>¥%.2f</td><td>%s</td><td>%ss</td><td>%s</td></tr>" % (
            cell, item["model"], pricing.image_price(item["model"]),
            "图生图(带 image)" if item["with_image"] else "文生图", item["elapsed"], verdict))
    parts.append("</table>")
    parts.append("<h2 style=\"font-size:15px\">本轮提示词</h2><pre style=\"white-space:pre-wrap;background:#fff;"
                 "border:1px solid #e5e7eb;border-radius:8px;padding:12px;font-size:12px\">%s</pre>"
                 % prompt.replace("<", "&lt;"))
    parts.append("</body></html>")
    path = out_dir / "report.html"
    path.write_text("\n".join(parts), encoding="utf-8")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description="同一张参考图跑多个生图模型，横向对比效果/耗时/价格")
    parser.add_argument("--product", type=int, help="从库里取该商品的参考图（优先擦除版）")
    parser.add_argument("--image", help="参考图路径（相对项目根目录）")
    parser.add_argument("--subject", default="", help="商品描述，默认取库里的视觉分析结果")
    parser.add_argument("--scene", default="home", help="场景，见 prompts.SCENE_LIBRARY")
    parser.add_argument("--models", default=",".join(DEFAULT_CANDIDATES), help="逗号分隔的模型列表")
    parser.add_argument("--mode", choices=("auto", "i2i", "t2i", "both"), default="auto",
                        help="auto=按已知能力决定；both=每个模型带/不带 image 各发一次")
    parser.add_argument("--size", default=None, help="输出尺寸，默认 %s" % settings.image_size)
    parser.add_argument("--out", default="output/mini/compare", help="输出目录")
    parser.add_argument("--dry-run", action="store_true", help="只打印将发出的请求")
    args = parser.parse_args(argv)

    if not args.product and not args.image:
        raise SystemExit("请给 --product N 或 --image 路径")
    ref_path, title, used_clean = resolve_reference(args.product, args.image)
    if not ref_path.exists():
        raise SystemExit("参考图不存在：%s" % ref_path)
    subject = args.subject or (subject_of(args.product) if args.product else "") or title or "参考图中的商品本体"
    prompt = prompts.build_prompt(args.scene, subject, blank_surface=used_clean)
    size = args.size or settings.image_size
    models = [m.strip() for m in args.models.split(",") if m.strip()]

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = settings.root / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    print("参考图：%s%s" % (ref_path.relative_to(settings.root), "（擦除版）" if used_clean else ""))
    print("场景：%s · 尺寸：%s · 候选模型：%d 个" % (args.scene, size, len(models)))

    if not args.dry_run and not settings.api_key:
        raise SystemExit("没有配置 API Key（.env 里的 IMAGE_API_KEY）")

    results = []
    for model in models:
        is_i2i = model in KNOWN_I2I
        if args.mode == "both":
            plans = [("i2i", True), ("t2i", False)]
        elif args.mode == "i2i":
            plans = [("i2i", True)]
        elif args.mode == "t2i":
            plans = [("t2i", False)]
        else:
            plans = [("i2i", True)] if is_i2i else [("t2i", False)]

        for tag, with_image in plans:
            if args.dry_run:
                print("  [dry-run] %s  %s  image=%s  单价 ¥%.2f" % (
                    model, tag, "有" if with_image else "无", pricing.image_price(model)))
                continue
            print("  跑 %s（%s）..." % (model, tag), end="", flush=True)
            blob, elapsed, error = call(model, prompt, ref_path, with_image, size)
            item = {"model": model, "with_image": with_image, "elapsed": elapsed, "error": error}
            if blob:
                item["status"] = "ok"
                item["path"] = save_png(blob, out_dir, model, "" if args.mode == "auto" else tag)
                print(" OK %ss -> %s" % (elapsed, item["path"].name))
            else:
                item["status"] = "failed"
                print(" 失败 %ss %s" % (elapsed, error[:80]))
            results.append(item)

    if args.dry_run:
        return 0
    path = render(results, out_dir, prompt)
    ok = [r for r in results if r["status"] == "ok"]
    print("\n成功 %d / %d 张，估算花费 ¥%.2f" % (len(ok), len(results),
                                                sum(pricing.image_price(r["model"]) for r in ok)))
    print("对比页：%s" % path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

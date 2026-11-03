"""对比报告：商品原图 vs 生成图，附卖点、提示词、质量分。

图片以 data URI 内嵌（缩到展示尺寸），因此报告不依赖相对路径，
在任意浏览器（含应用内浏览器）或离线发送给他人时都能正常显示。
"""
import base64
import io
from datetime import datetime

from PIL import Image

from hotshot import pricing, revenue
from hotshot.config import settings

# 产物「参考图」一栏的文案。brief / prompt 都是「没有参考图进模型」这件事的两种成因，
# 不能笼统写成「原图」——那会让人误以为模型看过采集图。
REF_LABEL = {
    "clean": "已擦字",
    "raw": "原图",
    "brief": "无（爆款再创作·文生图）",
    "prompt": "无（模型不收参考图）",
}

CSS = """
:root{color-scheme:light}
body{margin:0;padding:24px;background:#f6f7f9;color:#111;
  font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
h1{font-size:20px;margin:0 0 6px}
.summary{color:#555;margin-bottom:20px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:16px;margin-bottom:18px}
.card h2{font-size:15px;margin:0 0 4px}
.meta{color:#6b7280;font-size:12px;margin:0 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px}
figure{margin:0;background:#fafafa;border:1px solid #eee;border-radius:8px;overflow:hidden}
figure img{display:block;width:100%;height:260px;object-fit:contain;background:#fff}
figcaption{padding:6px 8px;font-size:12px;color:#555;border-top:1px solid #eee}
.tag{display:inline-block;padding:1px 6px;border-radius:4px;font-size:11px;margin-right:4px}
.ok{background:#ecfdf5;color:#047857}
.blocked{background:#fef2f2;color:#b91c1c}
.failed{background:#f3f4f6;color:#6b7280}
.points{margin:10px 0 0;padding-left:18px;color:#374151;font-size:13px}
details{margin-top:10px}
summary{cursor:pointer;color:#2563eb;font-size:12px}
pre{white-space:pre-wrap;background:#f8fafc;border:1px solid #eee;border-radius:6px;
  padding:10px;font-size:12px;color:#334155}
.err{background:#fef2f2;border:1px solid #fecaca;color:#991b1b;border-radius:8px;
  padding:10px;font-size:12px;word-break:break-all}
"""


def _esc(value) -> str:
    return str(value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_uri_cache: dict[str, str] = {}


def _rel(local_path: str) -> str:
    """仓库相对路径 -> 相对报告文件的路径（统一成 / 分隔，Windows 下也不出错）。"""
    normalized = (local_path or "").replace("\\", "/")
    prefix = settings.out_dir.relative_to(settings.root).as_posix() + "/"
    return normalized[len(prefix):] if normalized.startswith(prefix) else normalized


def _display_uri(local_path: str, max_side: int = 720) -> str:
    """把图片压成展示尺寸并转 data URI；缓存避免同一张图重复编码。"""
    key = f"{local_path}|{max_side}"
    if key in _uri_cache:
        return _uri_cache[key]
    full = settings.root / (local_path or "").replace("\\", "/")
    if not local_path or not full.exists():
        return ""
    image = Image.open(full).convert("RGB")
    if max(image.size) > max_side:
        scale = max_side / max(image.size)
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                             Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=82)
    uri = "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()
    _uri_cache[key] = uri
    return uri


def _money(value) -> str:
    return f"¥{float(value):.2f}" if value is not None else "-"


def _commission_text(product) -> str:
    """商品卡上的佣金一行。

    报告是给运营看的，佣金比提示词更该出现在这里。口径说明见 hotshot/revenue.py：
    京东只有累计评论数当销量，所以它的「佣金规模」是代理估计值，必须就地标明。
    """
    metrics = revenue.metrics(product.get("heat_metrics"))
    if metrics["commission_yuan"] is None:
        return ""
    parts = [f'单件佣金 {_money(metrics["commission_yuan"])}']
    if metrics["rate_pct"] is not None:
        parts.append(f'{metrics["rate_pct"]}%')
    if metrics["scale_yuan"] is not None:
        parts.append(f'{metrics["volume_basis"]} {metrics["volume"]} → 约 '
                     f'{_money(metrics["scale_yuan"])}'
                     + ("（代理口径）" if metrics["scale_is_proxy"] else ""))
    return " · 佣金 " + " · ".join(parts)


def _selection_text(product) -> str:
    """商品卡上的选品分一行（算式见 hotshot/selection.py）。

    「为什么先做这件」是选品结论，报告里必须看得到。没跑过分析的商品没有分，
    这里返回空串而不是 0 分——报告里空着才看得出「这件还没打分」。
    """
    score = product.get("match_score")
    if score is None:
        return ""
    detail = product.get("selection_detail")
    note = detail.get("note") or "" if isinstance(detail, dict) else ""
    return f' · 选品分 {float(score):.1f}' + (f'（{_esc(note)}）' if note else "")


def render(products, assets, images, trace_id: str):
    """渲染 output/report.html。products/assets/images 来自数据库。"""
    by_product_assets, by_product_images = {}, {}
    for asset in assets:
        by_product_assets.setdefault(asset["product_id"], []).append(asset)
    for image in images:
        by_product_images.setdefault(image["product_id"], []).append(image)

    total_ok = sum(1 for a in assets if a.get("status") == "ok")
    total_blocked = sum(1 for a in assets if a.get("status") == "blocked")
    total_failed = sum(1 for a in assets if a.get("status") == "failed")
    total_cost = sum(float(a.get("cost") or 0) for a in assets)
    # 只有报告里出现多种模型时才标出模型与单价（换模型后能一眼看出哪张是哪个模型出的）
    show_model = len({a.get("model") for a in assets if a.get("model")}) > 1

    parts = [
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">",
        "<title>HotShot 生图报告</title><style>", CSS, "</style></head><body>",
        "<h1>HotShot 生图报告</h1>",
        f'<p class="summary">trace <code>{_esc(trace_id)}</code> · {datetime.now():%Y-%m-%d %H:%M} · '
        f'商品 {len(products)} 个 · 产物 {len(assets)} 张'
        f'（通过 {total_ok} / 拦截 {total_blocked} / 失败 {total_failed}）'
        f' · 约 ¥{total_cost:.2f}</p>',
    ]

    for product in products:
        analysis = product.get("analysis_detail") or {}
        figures = []
        for image in by_product_images.get(product["id"], []):
            if image.get("status") != "ok":
                continue
            figures.append(
                f'<figure><img src="{_display_uri(image["local_path"])}" loading="lazy">'
                f'<figcaption>原图 · {image["width"]}×{image["height"]} · '
                f'<code>{_esc(_rel(image["local_path"]))}</code></figcaption></figure>'
            )
            if image.get("clean_path"):
                hits = len(image.get("text_boxes") or [])
                figures.append(
                    f'<figure><img src="{_display_uri(image["clean_path"])}" loading="lazy">'
                    f'<figcaption>擦除文字后的参考图 · 命中 {hits} 处'
                    f'<br><code>{_esc(_rel(image["clean_path"]))}</code></figcaption></figure>'
                )
        for asset in by_product_assets.get(product["id"], []):
            if asset.get("status") == "failed":
                figures.append(f'<div class="err">生成失败：{_esc(asset.get("error"))}</div>')
                continue
            tag = asset.get("status") or "pending"
            note = asset.get("review_note") or ""
            model_tag = ""
            if show_model and asset.get("model"):
                model_tag = f' · {_esc(asset["model"])} ¥{pricing.image_price(asset["model"]):.2f}'
            figures.append(
                f'<figure><img src="{_display_uri(asset["local_path"])}" loading="lazy">'
                f'<figcaption><span class="tag {tag}">{tag}</span>'
                f'{_esc(asset.get("scene_label"))} · 参考图 '
                f'{_esc(REF_LABEL.get(asset.get("ref_variant") or "", "原图"))} · '
                f'质量分 {asset.get("quality_score") or "-"}{model_tag}'
                f'{" · " + _esc(note) if note else ""}<br><code>{_esc(_rel(asset["local_path"]))}</code>'
                f'</figcaption></figure>'
            )
        points = analysis.get("selling_points") or []
        parts.append(
            f'<section class="card"><h2>#{product.get("rank") or "-"} {_esc(product.get("title"))}</h2>'
            f'<p class="meta">{_esc(product.get("platform"))} · {_money(product.get("price"))} · '
            f'{_esc(product.get("category"))} · <a href="{_esc(product.get("url"))}" target="_blank">来源</a>'
            f'{_commission_text(product)}'
            f'{_selection_text(product)}'
            f'</p><div class="grid">{"".join(figures)}</div>'
            + (f'<ul class="points">{"".join(f"<li>{_esc(p)}</li>" for p in points)}</ul>' if points else "")
            + f'<details><summary>外观描述与提示词</summary><pre>{_esc(analysis.get("desc"))}'
              f'{"".join(chr(10) + _esc(a.get("prompt")) for a in by_product_assets.get(product["id"], []) if a.get("prompt"))}'
              f'</pre></details></section>'
        )

    parts.append("</body></html>")
    settings.report_path.parent.mkdir(parents=True, exist_ok=True)
    settings.report_path.write_text("\n".join(parts), encoding="utf-8")
    return settings.report_path

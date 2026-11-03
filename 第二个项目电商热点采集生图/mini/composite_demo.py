"""路线 A 演示：背景池 + 本地合成（零 API，不花钱看效果）。

从数据库取商品主图（优先擦字版）-> 本地抠图 -> 合成到 6 个场景背景，
输出 output/composite/report.html。抠图与合成全部本地完成，只有背景将来
换真实生图时才调用模型（一张可复用所有商品）。
"""
import base64
import io
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image

from hotshot import composite

OUT = ROOT / "output" / "composite"
SCENES = ("home", "outdoor", "studio", "festival", "white", "lifestyle")
SCENE_LABELS = {
    "home": "家居场景", "outdoor": "户外自然", "studio": "高级影棚",
    "festival": "节日促销", "white": "纯白主图", "lifestyle": "生活方式",
}
CSS = """
body{margin:0;padding:24px;background:#f6f7f9;color:#111;
  font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
h1{font-size:20px;margin:0 0 6px}
.summary{color:#555;margin-bottom:20px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:16px;margin-bottom:18px}
.card h2{font-size:15px;margin:0 0 4px}
.meta{color:#6b7280;font-size:12px;margin:0 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:12px}
figure{margin:0;background:#fafafa;border:1px solid #eee;border-radius:8px;overflow:hidden}
figure img{display:block;width:100%;height:230px;object-fit:contain;background:#fff}
figcaption{padding:6px 8px;font-size:12px;color:#555;border-top:1px solid #eee}
.tag{display:inline-block;padding:1px 6px;border-radius:4px;font-size:11px;margin-right:4px;background:#eff6ff;color:#1d4ed8}
.cost{background:#f0fdf4;color:#15803d;padding:6px 10px;border-radius:8px;display:inline-block;font-size:12px}
.warn{background:#fffbeb;color:#b45309;padding:6px 10px;border-radius:8px;display:inline-block;font-size:12px}
"""


def uri(path: Path, max_side: int = 640) -> str:
    img = Image.open(path).convert("RGB")
    if max(img.size) > max_side:
        s = max_side / max(img.size)
        img = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))),
                         Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "cut").mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(ROOT / "hotshot.db")
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "select p.id, p.title, p.platform, p.price, p.category, p.rank, "
        "i.local_path, i.clean_path, i.width, i.height "
        "from product_item p join product_image i on i.product_id = p.id "
        "where i.status='ok' order by p.id"
    ).fetchall()

    cards = []
    for r in rows:
        ref = (r["clean_path"] and (ROOT / r["clean_path"]).exists() and r["clean_path"]) or r["local_path"]
        src = Image.open(ROOT / ref).convert("RGB")
        cut = composite.cutout(src)
        cut_path = OUT / "cut" / f"{r['id']}.png"
        cut.save(cut_path)
        # 统计透明区占比，白商品会退回整图矩形 -> 在报告里标注
        alpha = cut.split()[-1]
        solid_ratio = sum(1 for p in alpha.getdata() if p > 200) / (alpha.width * alpha.height)
        if solid_ratio > 0.97:
            cut_note = "未识别到主体（商品接近背景色），整图贴上"
        else:
            cut_note = f"已抠图，主体占比 {solid_ratio * 100:.0f}%"

        figures = []
        figures.append(f'<figure><img src="{uri(ROOT / r["local_path"])}">'
                       f'<figcaption>原图 · {r["width"]}×{r["height"]}</figcaption></figure>')
        figures.append(f'<figure><img src="{uri(cut_path)}">'
                       f'<figcaption>本地抠图 · {cut_note}</figcaption></figure>')
        for scene in SCENES:
            bg = composite.local_background(scene)
            comp = composite.composite_product(cut, bg)
            out_path = OUT / f"{r['id']}_{scene}.png"
            comp.save(out_path)
            figures.append(f'<figure><img src="{uri(out_path)}">'
                           f'<figcaption>{SCENE_LABELS[scene]} · 合成图</figcaption></figure>')

        score = "正常合成" if "未识别" not in cut_note else "抠图失败，需要抠图模型"
        cards.append(
            f'<section class="card"><h2>#{r["rank"]} {r["title"]}</h2>'
            f'<p class="meta">{r["platform"]} · ¥{r["price"]} · {r["category"]}</p>'
            f'<div class="grid">{"".join(figures)}</div></section>'
        )

    parts = [
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<title>路线 A · 背景池 + 本地合成</title><style>" + CSS + "</style></head><body>",
        "<h1>路线 A：背景池 + 本地合成（演示，零 API 成本）</h1>",
        f'<p class="summary">{datetime.now():%Y-%m-%d %H:%M} · 商品 {len(rows)} 个 · '
        f'场景 {len(SCENES)} 个 × 商品 = 合成图 {len(rows) * len(SCENES)} 张 · '
        f'生图成本 ¥0.00（背景为程序化占位）</p>',
        '<p><span class="cost">合成成本：¥0.00（全部本地）</span> '
        '<span class="warn">背景目前是程序化占位（渐变+光斑）；充值后可切真实生图背景，一张复用所有商品</span></p>',
    ] + cards + ["</body></html>"]
    html = "\n".join(parts)
    (OUT / "report.html").write_text(html, encoding="utf-8")
    print(f"done: {len(rows)} products x {len(SCENES)} scenes -> {OUT / 'report.html'}")


if __name__ == "__main__":
    main()

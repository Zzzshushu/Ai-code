"""公开榜单数据源示例：当当图书畅销榜（服务端渲染，robots 未禁止该路径）。

用途：验证「采集层能自动从真实站点拿到商品」这条链路（标题/价格/排名/评论解析均已实测通过）。
限制：榜单页封面图最大只有 200x200（实测 _l_=150、_b_=200、_s_=100、_m_=120），
      低于生图输入下限 300px，会被 imageops 的尺寸校验拒绝——该源只用于验证采集解析。
      拿到联盟资质后请改用 sources/union.py。
"""
import re

from hotshot import net
from hotshot.sources import NormalizedProduct

PLATFORM = "dangdang"
BASE_URL = "http://bang.dangdang.com/books/bestsellers/01.00.00.00.00.00-recent7-0-0-1-{page}"

ITEM_RE = re.compile(r"<li>(.*?)</li>", re.S)
RANK_RE = re.compile(r'class="list_num[^"]*">\s*(\d+)')
PIC_RE = re.compile(r'<div class="pic">\s*<a href="([^"]+)"[^>]*>\s*<img src="([^"]+)"')
TITLE_RE = re.compile(r'<div class="name">\s*<a[^>]*title="([^"]*)"')
PRICE_RE = re.compile(r'class="price_n">\s*[^\d]*([\d.]+)')
COMMENT_RE = re.compile(r">\s*([\d]+)条评论")


def _text(value: str) -> str:
    return re.sub(r"<[^>]+>", "", value or "").strip()


def fetch(limit: int = 10, category: str | None = None, page: int = 1) -> list[NormalizedProduct]:
    response = net.get(BASE_URL.format(page=page))
    response.encoding = response.apparent_encoding or "gb18030"
    html = response.text

    items: list[NormalizedProduct] = []
    for block in ITEM_RE.findall(html):
        pic = PIC_RE.search(block)
        title_match = TITLE_RE.search(block)
        if not (pic and title_match):
            continue
        title = _text(title_match.group(1))
        price_match = PRICE_RE.search(block)
        comment_match = COMMENT_RE.search(block)
        rank_match = RANK_RE.search(block)
        items.append(
            NormalizedProduct(
                platform=PLATFORM,
                origin_id=re.search(r"/(\d+)\.html", pic.group(1)).group(1)
                if re.search(r"/(\d+)\.html", pic.group(1))
                else str(len(items) + 1),
                title=title,
                image_urls=[pic.group(2)],
                price=float(price_match.group(1)) if price_match else None,
                sales=int(comment_match.group(1)) if comment_match else None,
                category=category or "图书",
                rank=int(rank_match.group(1)) if rank_match else len(items) + 1,
                rank_type="hot",
                url=pic.group(1),
                heat_metrics={
                    "comments": int(comment_match.group(1)) if comment_match else None,
                    "source_page": page,
                },
            )
        )
        if len(items) >= limit:
            break
    return items
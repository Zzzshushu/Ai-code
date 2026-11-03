# -*- coding: utf-8 -*-
"""苏宁易购数据源：搜索页公开 HTML 解析。

2026-09-28 实测：
- https://www.suning.com/robots.txt 返回 404（站点未声明 robots 规则），页面公开可访问
- 搜索页 https://search.suning.com/{关键词}/ 返回完整商品列表 HTML
- 商品原图可直接下载：imgserviceN.suning.cn/uimg1/b2c/image/xxx.jpg
  （去掉缩略图后缀 _400w_400h_4e 即为大图）
- 列表页价格/评价数由 JS 异步填充，HTML 内不含 -> price 暂缺

采集注意：请求统一走 hotshot.crawler（伪装 UA / 代理池 / 低频限速 / 风控识别），
只取公开搜索页，不碰详情页/私有接口。
"""
import re
import logging
import time
import urllib.parse

from hotshot import crawler
from hotshot.sources import NormalizedProduct

logger = logging.getLogger("hotshot.suning_source")

PLATFORM = "suning"
SITE_NAME = "苏宁易购"
SEARCH_URL = "https://search.suning.com/{keyword}/"
# 翻页安全上限：单页去重后约 29 条，100 条只需 4 页；防页面结构异常时死循环。
MAX_PAGES = 50

# 排序：default=综合（站点默认）；sales=按销量（&st=8）。
# 销量序下的位次可直接当「热度」代理（页面无销量数字，但排序本身反映销量）。
SORTS = {"default": "", "sales": "&st=8"}


def _page_url(base_url: str, page: int, sort: str = "default") -> str:
    """拼一页搜索 URL：第 1 页不带 cp；排序后缀已占用了 `&` 分隔符，翻页要跟着变。"""
    suffix = SORTS.get(sort, "")
    if page <= 1:
        return base_url + suffix
    return f"{base_url}{suffix}{'&' if suffix else '?'}cp={page}"

# 页面请求的额外头（UA / 语言 / 限速由 crawler 统一处理）
PAGE_HEADERS = {"Accept": "text/html,application/xhtml+xml"}

BLOCK_RE = re.compile(
    r'<div class="product-box[^"]*">(.*?)(?=<div class="product-box|</div>\s*</div>\s*</div>\s*<div class="page)', re.S
)
IMG_RE = re.compile(r'<img[^>]+alt="([^"]*)"[^>]+src="([^"]+)"[^>]*>')
LINK_RE = re.compile(r'href="(//product\.suning\.com/[^"]+\.html)"')
TITLE_RE = re.compile(r'<div class="title-selling-point">\s*<a[^>]*>(.*?)</a>', re.S)
EM_RE = re.compile(r"<em[^>]*>.*?</em>", re.S)
SHOP_RE = re.compile(r'<a[^>]*(?:title|class)="([^"]*(?:store-class|苏宁)[^"]*)"[^>]*>([^<]*)</a>')
SALES_RE = re.compile(r"<i>(\d+)</i>评价")


def _block_split(html: str) -> list[str]:
    parts = []
    for m in BLOCK_RE.finditer(html):
        parts.append(m.group(0))
    return parts


def _clean_title(raw: str) -> str:
    raw = re.sub(r"<[^>]+>", "", raw)
    return re.sub(r"\s+", " ", raw).strip()


THUMB_RE = re.compile(r"_\d+w_\d+h(?:_\w+)?(?:\.\w+)?$")


def _full_img(src: str) -> str:
    src = src.strip()
    if src.startswith("//"):
        src = "https:" + src
    return THUMB_RE.sub("", src)


def _parse_block(block: str) -> dict | None:
    img = IMG_RE.search(block)
    if not img:
        return None
    alt, src = img.group(1), img.group(2)
    title = _clean_title(alt) or ""
    m = TITLE_RE.search(block)
    if m:
        title = _clean_title(EM_RE.sub("", m.group(1))) or title
    if not title:
        return None
    link = ""
    m = LINK_RE.search(block)
    if m:
        link = "https:" + m.group(1)
    shop = ""
    m = SHOP_RE.search(block)
    if m:
        shop = _clean_title(m.group(2)) or _clean_title(m.group(1))
    sales = None
    m = SALES_RE.search(block)
    if m:
        sales = int(m.group(1))
    return {
        "title": title,
        "image_url": _full_img(src),
        "url": link,
        "shop": shop,
        "sales": sales,
    }


def available() -> tuple[bool, str]:
    """公开搜索页，无需凭证；请求频率由 crawler 统一限速。"""
    return True, ""


def fetch(limit: int = 10, category: str | None = None,
          sort: str = "default") -> list[NormalizedProduct]:
    """采一页批商品。sort='sales' 时按销量排序（位次可当热度代理）。"""
    keyword = (category or "女鞋").strip()
    base_url = SEARCH_URL.format(keyword=urllib.parse.quote(keyword))
    items: list[NormalizedProduct] = []
    seen: set[str] = set()
    page = 1
    while len(items) < limit and page <= MAX_PAGES:
        url = _page_url(base_url, page, sort)
        html = crawler.fetch_text(url, timeout=20, headers=PAGE_HEADERS)
        blocks = _block_split(html)
        if not blocks:
            # 第一页解析不到商品块：页面结构可能变了，也可能被风控了。**不能静默返回 []**，
            # 否则会和「这个关键词确实没货」混为一谈。判定依据仍是「解析不到块」，
            # 不是「页面含登录/扫码字样」（苏宁导航栏本来就有这些字样）。
            # 后续页为空则正常结束翻页（前面页已拿到商品）。
            if not items:
                raise crawler.CrawlBlocked(
                    url,
                    f"苏宁搜索页解析到 0 个商品块（关键词 {keyword}，HTML {len(html)} 字节）："
                    "页面结构可能已变或被风控，按异常处理而非空结果")
            break
        new_items = 0
        for block in blocks:
            parsed = _parse_block(block)
            if not parsed:
                continue
            # 同页“精选区/列表区”以及跨页都可能重复，统一按图片 URL 去重
            if parsed["image_url"] in seen:
                continue
            seen.add(parsed["image_url"])
            new_items += 1
            # 商品 ID 才是稳定身份：标题哈希会随商家改标题而变，同标题的
            # 不同商品也会被合并（实测 100 条里有 5 条因此丢失），时间序列会断档。
            origin_id = _product_id_from_url(parsed["url"]) \
                or re.sub(r"\W+", "", parsed["title"])[:32]
            items.append(
                NormalizedProduct(
                    platform=PLATFORM,
                    site=SITE_NAME,
                    origin_id=origin_id,
                    title=parsed["title"],
                    image_urls=[parsed["image_url"]],
                    price=None,
                    sales=parsed["sales"],
                    shop=parsed["shop"],
                    category=keyword,
                    rank=len(items) + 1,
                    rank_type="hot",
                    url=parsed["url"],
                    heat_metrics={"sale_comments": parsed["sales"],
                                  "source": "suning_search", "rank_basis": sort},
                )
            )
            if len(items) >= limit:
                break
        if new_items == 0:
            break  # 这一页没有新商品（已到末尾），停止翻页
        page += 1
    return items


# ---------------------------------------------------------------- 价格补齐


def parse_price_text(text: str) -> float | None:
    """从苏宁价格文本取最小值：'¥199.00' -> 199.0；'199.00-299.00' -> 199.0；
    '暂不销售' / 空串 -> None。"""
    if not text:
        return None
    numbers = [float(value) for value in re.findall(r"\d+(?:\.\d+)?", str(text))]
    return min(numbers) if numbers else None


def _product_id_from_url(url: str) -> str | None:
    """从商品详情链接 product.suning.com/{vendor}/{pid}.html 提取商品 ID。"""
    match = re.search(r"product\.suning\.com/[^/]+/(\d+)\.html", url or "")
    return match.group(1) if match else None


def apply_prices(items: list[NormalizedProduct], price_map: dict[str, str]) -> int:
    """把 {商品ID: 价格文本} 按商品 URL 填进 items，返回成功条数。"""
    priced = 0
    for item in items:
        product_id = _product_id_from_url(item.url)
        if not product_id or product_id not in price_map:
            continue
        price = parse_price_text(price_map[product_id])
        if price is None:
            continue
        item.price = price
        metrics = dict(item.heat_metrics or {})
        metrics["price_raw"] = price_map[product_id]
        item.heat_metrics = metrics
        priced += 1
    return priced


def _search_page_urls(limit: int, keyword: str, sort: str = "default") -> list[str]:
    """按列表页约 29 条/页估算需要渲染的搜索页 URL（与 fetch 的分页一致）。"""
    base = SEARCH_URL.format(keyword=urllib.parse.quote(keyword))
    pages = max(1, -(-limit // 29))
    return [_page_url(base, page, sort) for page in range(1, pages + 1)]


def _render_page_prices(url: str, driver, wait_seconds: float = 15.0) -> dict[str, str]:
    """渲染一次搜索页，滚动触发懒加载价格后返回 {datasku首位商品ID: 价格文本}。

    苏宁列表价不是纯 HTTP 填充，也不是进页就全量渲染：首屏只填约 1/3 的 .def-price，
    滚到底部后浏览器才会继续批量补价。所以这里一边滚动一边重读，直到补齐或不再增长。
    """
    driver.get(url)
    rows = []
    last_filled = -1
    stable = 0
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        try:
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        except Exception:  # noqa: BLE001 - 页面仍在加载，忽略滚动失败
            pass
        try:
            rows = driver.execute_script(
                "return Array.prototype.map.call("
                "document.querySelectorAll('span.def-price'),"
                "function(el){var sku=(el.getAttribute('datasku')||'').split('|')[0];"
                "return {sku:sku,txt:(el.textContent||'').trim()};});"
            )
        except Exception:  # noqa: BLE001 - 页面仍在加载，继续等
            rows = []
        filled = sum(1 for row in rows if row.get("txt"))
        if filled == last_filled:
            stable += 1
        else:
            stable, last_filled = 0, filled
        if rows and filled == len(rows):
            break
        if stable >= 3 and filled > 0:
            break
        time.sleep(1.0)
    return {row["sku"]: row["txt"] for row in (rows or []) if row.get("txt")}


def fill_prices(items: list[NormalizedProduct],
                sort: str = "default") -> list[NormalizedProduct]:
    """用浏览器渲染搜索页补齐商品价格（公开页面，复用 Selenium 数据源的驱动能力）。

    - 列表页价格由 JS 异步填充，纯 HTTP 拿不到；浏览器渲染后读 .def-price 文本。
    - 全部代理都失败时只告警并原样返回（价格留 None，评价数/排名仍可快照）。
    - sort 必须与 fetch 用的一致，否则渲染的页面对不上商品集合、补价会大面积落空。
    """
    if not items:
        return items
    from hotshot.sources import selenium_source as sel

    sel._ensure_selenium()
    keyword = items[0].category or "女鞋"
    # 页数要按「最大榜位」算，不能按条数：这批商品可能横跨 1~200 名，
    # 按 103 条只会渲染 4 页（≈116 名），后面的排名一条也补不到。
    ranks = [item.rank for item in items if item.rank]
    span = max(max(ranks), len(items)) if ranks else len(items)
    pages = _search_page_urls(span, keyword, sort)
    ua = sel._ua()
    allowed = []
    for url in pages:
        if sel._robots_allowed(url, ua):
            allowed.append(url)
        else:
            logger.warning("价格渲染跳过 robots 禁止页：%s", url)
    if not allowed:
        logger.warning("苏宁价格渲染页全部被 robots 拦截，跳过价格补齐")
        return items

    proxies = sel._proxy_list()
    last_error: Exception | None = None
    for index, proxy in enumerate(proxies, 1):
        driver = None
        try:
            driver = sel._new_driver(proxy)
            price_map: dict[str, str] = {}
            for url in allowed:
                try:
                    price_map.update(_render_page_prices(url, driver))
                    apply_prices(items, price_map)
                    if all(item.price is not None for item in items):
                        break
                except Exception as exc:  # noqa: BLE001 - 单页失败不影响其它页
                    logger.warning("渲染价格页 %s 失败：%s", url, exc)
            if price_map:
                priced = apply_prices(items, price_map)
                logger.info("苏宁价格补齐：%d/%d 条（代理 %s）", priced, len(items),
                            proxy or "直连")
                return items
            raise RuntimeError("渲染完成后仍未拿到价格（页面结构可能已变或被风控）")
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            logger.warning("价格渲染代理 %s 失败（第 %d/%d 次）：%s",
                           proxy or "直连", index, len(proxies), exc)
        finally:
            if driver is not None:
                try:
                    driver.quit()
                except Exception:  # noqa: BLE001
                    pass
    logger.warning("苏宁价格补齐失败，已尝试 %d 个代理：%s", len(proxies), last_error)
    return items

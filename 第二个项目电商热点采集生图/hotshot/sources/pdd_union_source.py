# -*- coding: utf-8 -*-
"""多多进宝官方数据源（pdd.ddk.goods.search，商品搜索）。

为什么不是爬网页：`mobile.yangkeduo.com/robots.txt` 是 `User-agent: * / Disallow: /`
（拼多多全站禁止抓取），所以拼多多走官方开放平台。

资质与配置（open.pinduoduo.com → 控制台 → 应用管理，需「多多进宝」权限）：
    PDD_UNION_CLIENT_ID      应用 client_id
    PDD_UNION_CLIENT_SECRET  应用 client_secret（参与签名）
    PDD_UNION_PID            推广位 ID（部分账号必填，填了就会带上）
    PDD_UNION_GATEWAY        可选，默认 https://gw-api.pinduoduo.com/api/router

签名：sign = MD5(secret + 按 key 升序拼接 k1v1k2v2…（不含 sign）+ secret).upper()
返回的 goods_image_url 可能带 `_200x200.jpg` 之类的后缀，去掉才是大图；
价格字段单位是「分」，需 /100。

合规：只走官方接口，翻页间隔 ≥0.5s，单次最多 2 页。
"""
import hashlib
import logging
import re
import time

from hotshot import crawler
from hotshot.config import get as env_get
from hotshot.sources import NormalizedProduct

logger = logging.getLogger("hotshot.sources.pdd_union")

PLATFORM = "pdd"
SITE_NAME = "拼多多"
DEFAULT_GATEWAY = "https://gw-api.pinduoduo.com/api/router"
METHOD = "pdd.ddk.goods.search"
SORT_TYPE = "2"          # 2 = 销量降序（多多进宝商品搜索的排序枚举）
PAGE_SIZE = 20
MAX_PAGES = 2
REQUEST_INTERVAL = 0.5

# 拼多多图片压缩后缀：xxx.jpg_200x200.jpg / xxx_200x200.jpg / xxx.jpg_400x400
# 尺寸段只删自己：b_200x200.jpg -> b.jpg，b.jpg_400x400 -> b.jpg，b.jpg_200x200.jpg -> b.jpg
_PDD_SUFFIX = re.compile(r"_\d+x\d+(?=\.[a-z]{2,4}$|$)", re.I)
_DUP_EXT = re.compile(r"\.(jpe?g|png|webp|gif)\.\1$", re.I)
_SALES_TIP = re.compile(r"([\d.]+)\s*(万|w|k|千)?")


def available() -> tuple[bool, str]:
    """是否已配置多多进宝凭证；未配置时给出可直接照做的提示。"""
    missing = [name for name in ("PDD_UNION_CLIENT_ID", "PDD_UNION_CLIENT_SECRET")
               if not env_get(name)]
    if not missing:
        return True, ""
    return False, ("未配置多多进宝：" + "、".join(missing) +
                   "（open.pinduoduo.com → 应用管理，申请多多进宝权限后填到 .env）")


def _sign(params: dict, secret: str) -> str:
    """多多进宝签名：排序拼接 k1v1k2v2…，首尾各拼一次 secret，MD5 大写。"""
    parts = "".join(f"{k}{v}" for k, v in sorted(params.items()) if k != "sign" and v is not None)
    return hashlib.md5((secret + parts + secret).encode("utf-8")).hexdigest().upper()


def big_image(url: str) -> str:
    """去掉拼多多图片的尺寸后缀，还原商品大图。"""
    url = (url or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    url = _PDD_SUFFIX.sub("", url)
    return _DUP_EXT.sub(r".\1", url)


def parse_sales(text: str | None) -> int | None:
    """把「已拼1.2万件」「1.2万」这类文案解析成整数销量。"""
    if not text:
        return None
    match = _SALES_TIP.search(str(text).replace(",", ""))
    if not match:
        return None
    value = float(match.group(1))
    unit = (match.group(2) or "").lower()
    if unit in ("万", "w"):
        value *= 10000
    elif unit in ("k", "千"):
        value *= 1000
    return int(value)


def _call(params: dict, gateway: str, timeout: float = 20.0) -> dict:
    """调用多多进宝网关：官方 API 不是网页爬取，跳过 robots 校验，仍受限速/代理统一管理。"""
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            response = crawler.fetch(
                gateway, params=params, timeout=timeout, respect_robots=False,
                min_interval=REQUEST_INTERVAL, retries=0,
                headers={"Accept": "application/json"})
            return response.json()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt == 0:
                logger.warning("多多进宝网关请求失败，重试一次：%s", exc)
                time.sleep(1.0)
    raise RuntimeError(f"多多进宝网关请求失败：{last_error}")


def _query_page(client_id: str, secret: str, gateway: str, keyword: str,
                page: int, page_size: int, pid: str = "") -> list[dict]:
    params = {
        "type": METHOD,
        "client_id": client_id,
        "timestamp": str(int(time.time())),
        "data_type": "JSON",
        "keyword": keyword,
        "page": str(page),
        "page_size": str(page_size),
        "sort_type": SORT_TYPE,
    }
    if pid:
        params["pid"] = str(pid)
    params["sign"] = _sign(params, secret)
    payload = _call(params, gateway)
    error = payload.get("error_response")
    if error:
        raise RuntimeError(
            "多多进宝接口报错：" +
            f"error_code={error.get('error_code')} sub_code={error.get('sub_code')} "
            f"msg={error.get('error_msg') or error.get('sub_msg')}"
            "（未开通多多进宝权限时常见 10001/权限不足）")
    result = payload.get("goods_search_response") or {}
    return result.get("goods_list") or []


def _to_product(row: dict, index: int, keyword: str) -> NormalizedProduct | None:
    goods_id = row.get("goods_id") or row.get("goodsId")
    title = str(row.get("goods_name") or row.get("goodsName") or "").strip()
    image_url = big_image(row.get("goods_image_url") or row.get("goods_thumbnail_url") or "")
    if not goods_id or not title or not image_url:
        return None

    def _price(cents):
        try:
            return round(float(cents) / 100, 2) if cents not in (None, "") else None
        except (TypeError, ValueError):
            return None

    sales = row.get("sold_quantity")
    if sales in (None, ""):
        sales = parse_sales(row.get("sales_tip"))
    else:
        try:
            sales = int(sales)
        except (TypeError, ValueError):
            sales = parse_sales(row.get("sales_tip"))
    return NormalizedProduct(
        platform=PLATFORM,
        site=SITE_NAME,
        origin_id=str(goods_id),
        title=title,
        image_urls=[image_url],
        price=_price(row.get("min_group_price") or row.get("min_normal_price")),
        sales=sales,
        shop=str(row.get("mall_name") or "").strip(),
        category=keyword,
        rank=index,
        rank_type="union_hot",
        url=f"https://mobile.yangkeduo.com/goods.html?goods_id={goods_id}",
        heat_metrics={"sales_tip": row.get("sales_tip"),
                      "coupon_discount": row.get("coupon_discount"),
                      "promotion_rate": row.get("promotion_rate"),
                      "source": "pdd_ddk"},
    )


def fetch(limit: int = 10, category: str | None = None) -> list[NormalizedProduct]:
    """按关键词取多多进宝热销商品（销量降序），返回标准化商品。"""
    ok, reason = available()
    if not ok:
        raise RuntimeError(reason)
    client_id = env_get("PDD_UNION_CLIENT_ID")
    secret = env_get("PDD_UNION_CLIENT_SECRET")
    pid = env_get("PDD_UNION_PID")
    gateway = env_get("PDD_UNION_GATEWAY", DEFAULT_GATEWAY)
    keyword = (category or "女鞋").strip()
    limit = max(1, int(limit))
    pages = min(MAX_PAGES, (limit + PAGE_SIZE - 1) // PAGE_SIZE)
    items: list[NormalizedProduct] = []
    seen: set[str] = set()
    for page in range(1, max(1, pages) + 1):
        if page > 1:
            time.sleep(REQUEST_INTERVAL)
        rows = _query_page(client_id, secret, gateway, keyword, page, PAGE_SIZE, pid)
        if not rows:
            break
        for row in rows:
            product = _to_product(row, len(items) + 1, keyword)
            if product is None or product.origin_id in seen:
                continue
            seen.add(product.origin_id)
            items.append(product)
            if len(items) >= limit:
                return items
    return items

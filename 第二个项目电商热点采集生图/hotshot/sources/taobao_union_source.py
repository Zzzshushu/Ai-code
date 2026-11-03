# -*- coding: utf-8 -*-
"""淘宝客官方数据源（taobao.tbk.dg.material.optional.**upgrade** 物料搜索升级版）。

为什么不是爬网页：`s.taobao.com/robots.txt` 是 `Disallow: /`，淘宝搜索页明确禁止抓取
（拼多多 `mobile.yangkeduo.com` 同样全站 Disallow）。所以淘宝走官方开放平台。

为什么是 `.upgrade` 而不是 `.optional`（2026-10-09 真网关实测）：
    权限包 27939 已下发（scope 列表里出现），但它覆盖的是**升级版**接口；
    调用旧版 `taobao.tbk.dg.material.optional` 仍然返回
    `code=11 isv.permission-api-package-limit`。换 `.upgrade` 立刻返回数据。

资质与配置（aff-open.taobao.com 淘宝联盟开放平台 → 创建应用、申请权限包）：
    TAOBAO_UNION_APP_KEY     应用 AppKey
    TAOBAO_UNION_APP_SECRET  应用 AppSecret（参与签名）
    TAOBAO_UNION_ADZONE_ID   推广位 ID（PID 最后一段；填整条 PID 会自动取最后一段）
    TAOBAO_UNION_GATEWAY     可选，默认 https://eco.taobao.com/router/rest

签名（TOP 规则）：sign = MD5(secret + 按 key 升序拼接 k1v1k2v2…（不含 sign）+ secret).upper()

返回字段是嵌套的（item_basic_info / price_promotion_info / publish_info），
并且 `item_id` **每次调用都变**（内嵌单次 token），所以身份用「标题 + 主图」哈希，
`item_id` 只记进 heat_metrics 备查。

合规：只走官方接口，翻页间隔 ≥0.5s，单次最多 3 页。
"""
import hashlib
import logging
import re
import time

from hotshot import crawler
from hotshot.config import get as env_get
from hotshot.sources import NormalizedProduct

logger = logging.getLogger("hotshot.sources.taobao_union")

PLATFORM = "taobao"
SITE_NAME = "淘宝"
DEFAULT_GATEWAY = "https://eco.taobao.com/router/rest"
METHOD = "taobao.tbk.dg.material.optional.upgrade"
SORT = "total_sales_des"          # 销量降序
PAGE_SIZE = 20
MAX_PAGES = 3
REQUEST_INTERVAL = 0.5

# alicdn 图片压缩后缀（整段删掉，保留基础图自己的扩展名）
_ALICDN_SUFFIX = (
    re.compile(r"_\d+x\d+q\d+\.(?:jpe?g|png)$", re.I),   # xxx.jpg_430x430q90.jpg
    re.compile(r"_\d+x\d+\.(?:jpe?g|png)$", re.I),       # xxx.jpg_200x200.jpg
    re.compile(r"_q\d+\.(?:jpe?g|png)$", re.I),          # xxx.jpg_q50.jpg
)


def normalize_adzone_id(raw: str) -> str:
    """统一推广位标识：既接受纯推广位 ID，也接受整条 PID。

    接口的 adzone_id 要的是 PID 最后一段（mm_成员ID_站点ID_推广位ID → 推广位ID），
    但从联盟后台复制时经常整条 PID 一起粘过来，这里统一取最后一段。
    """
    text = (raw or "").strip()
    if "_" in text:
        text = text.rsplit("_", 1)[-1].strip()
    return text


def available() -> tuple[bool, str]:
    """是否已配置淘宝客凭证；未配置时给出可直接照做的提示。"""
    missing = [name for name in ("TAOBAO_UNION_APP_KEY", "TAOBAO_UNION_APP_SECRET",
                                 "TAOBAO_UNION_ADZONE_ID") if not env_get(name)]
    if missing:
        return False, ("未配置淘宝客：" + "、".join(missing) +
                       "（aff-open.taobao.com 淘宝联盟开放平台 → 创建应用"
                       "并申请权限包后填到 .env）")
    if not normalize_adzone_id(env_get("TAOBAO_UNION_ADZONE_ID")).isdigit():
        return False, ("淘宝客 TAOBAO_UNION_ADZONE_ID 不合法：应为纯数字推广位 ID，"
                       "或整条 PID（mm_成员ID_站点ID_推广位ID）")
    return True, ""


def _sign(params: dict, secret: str) -> str:
    """TOP 签名：排序拼接 k1v1k2v2…，首尾各拼一次 secret，MD5 大写。"""
    parts = "".join(f"{k}{v}" for k, v in sorted(params.items()) if k != "sign" and v is not None)
    return hashlib.md5((secret + parts + secret).encode("utf-8")).hexdigest().upper()


def big_image(url: str) -> str:
    """去掉 alicdn 压缩后缀，还原商品原图。"""
    url = (url or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    url = re.sub(r"\.webp$", "", url, flags=re.I)   # xxx.jpg_.webp -> xxx.jpg
    url = url.rstrip("_")
    for pattern in _ALICDN_SUFFIX:
        url = pattern.sub("", url)
    return url


def _call(params: dict, gateway: str, timeout: float = 20.0) -> dict:
    """调用 TOP 网关：官方 API 不是网页爬取，跳过 robots 校验，仍受限速/代理统一管理。"""
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            response = crawler.fetch(
                gateway, params=params, timeout=timeout, respect_robots=False,
                headers={"User-Agent": "HotShot/0.1 (taobao-tbk)"})
            return response.json()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt == 0:
                logger.warning("淘宝客网关请求失败，重试一次：%s", exc)
                time.sleep(1.0)
    raise RuntimeError(f"淘宝客网关请求失败：{last_error}")


def _query_page(app_key: str, secret: str, adzone_id: str, gateway: str,
                keyword: str, page_no: int, page_size: int) -> list[dict]:
    params = {
        "method": METHOD,
        "app_key": app_key,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "format": "json",
        "v": "2.0",
        "sign_method": "md5",
        "q": keyword,
        "sort": SORT,
        "page_no": str(page_no),
        "page_size": str(page_size),
        "adzone_id": str(adzone_id),
    }
    params["sign"] = _sign(params, secret)
    payload = _call(params, gateway)
    error = payload.get("error_response")
    if error:
        sub = str(error.get("sub_code") or "")
        hint = ("（应用尚未被授予该权限包：27939 已下发时仍报此错，说明调用的是旧版接口，"
                "本数据源用的升级版 .upgrade 才是 27939 覆盖的接口）"
                if "permission" in sub else "")
        raise RuntimeError(
            "淘宝客接口报错："
            f"code={error.get('code')} sub_code={error.get('sub_code')} "
            f"msg={error.get('sub_msg') or error.get('msg')}{hint}")
    envelope = payload.get("tbk_dg_material_optional_upgrade_response") or {}
    result = envelope.get("result_list") or {}
    return result.get("map_data") or []


def _num(value):
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _int(value):
    number = _num(value)
    return int(number) if number is not None else None


def parse_annual_vol(text) -> int | None:
    """把「6万+」「1万」「3000+」这类年销量文案转成数值。

    接口的 tk_total_sales 是**分档值**（实测清一色 100），对选品没有区分度，
    而 annual_vol 有梯度，所以单独解析出来放进 heat_metrics 备用。
    """
    raw = str(text or "").strip().replace("+", "")
    if not raw:
        return None
    match = re.match(r"^([\d.]+)\s*(万|亿)?", raw)
    if not match:
        return None
    try:
        number = float(match.group(1))
    except ValueError:
        return None
    unit = match.group(2)
    if unit == "万":
        number *= 10000
    elif unit == "亿":
        number *= 100000000
    return int(number)


def stable_origin_id(title: str, image_url: str) -> str:
    """跨调用稳定的身份：`item_id` 每次调用都会变，不能当主键（与京东同款坑）。"""
    raw = f"{(title or '').strip()}|{(image_url or '').strip()}".encode("utf-8")
    return "tb-" + hashlib.sha1(raw).hexdigest()[:20]


def _to_product(row: dict, index: int, keyword: str) -> NormalizedProduct | None:
    basic = row.get("item_basic_info") or {}
    price_info = row.get("price_promotion_info") or {}
    publish = row.get("publish_info") or {}

    title = str(basic.get("title") or basic.get("short_title") or "").strip()
    image_url = big_image(basic.get("pict_url") or "")
    if not title or not image_url:
        return None

    # 券后价优先（final_promotion_price），没有再看 zk_final_price
    price = _num(price_info.get("final_promotion_price")) or _num(price_info.get("zk_final_price"))
    # 淘客总销量优先（tk_total_sales），再看 volume
    sales = _int(basic.get("tk_total_sales")) or _int(basic.get("volume"))
    click_url = str(publish.get("click_url") or "").strip()
    if click_url.startswith("//"):
        click_url = "https:" + click_url
    income = publish.get("income_info") or {}
    small = (basic.get("small_images") or {}).get("string") or []
    images = [image_url] + [big_image(u) for u in small[:2] if u]

    return NormalizedProduct(
        platform=PLATFORM,
        site=SITE_NAME,
        origin_id=stable_origin_id(title, image_url),
        title=title,
        image_urls=images,
        price=price,
        sales=sales,
        shop=str(basic.get("shop_title") or "").strip(),
        category=keyword,
        rank=index,
        rank_type="union_hot",
        url=click_url,
        heat_metrics={"source": "taobao_tbk_upgrade",
                      "item_id": row.get("item_id"),
                      "tk_total_sales": basic.get("tk_total_sales"),
                      "volume": basic.get("volume"),
                      "annual_vol": basic.get("annual_vol"),
                      "annual_vol_num": parse_annual_vol(basic.get("annual_vol")),
                      "commission_rate": income.get("commission_rate"),
                      "commission_amount": income.get("commission_amount"),
                      "coupon_share_url": publish.get("coupon_share_url"),
                      "category_name": basic.get("category_name"),
                      "brand_name": basic.get("brand_name")},
    )


def fetch(limit: int = 10, category: str | None = None,
          sort: str | None = None) -> list[NormalizedProduct]:
    """按关键词取淘宝客商品（默认销量降序），返回标准化商品。

    sort：为兼容统一采集层保留（本接口固定 total_sales_des），传入会被忽略。
    """
    ok, reason = available()
    if not ok:
        raise RuntimeError(reason)
    app_key = env_get("TAOBAO_UNION_APP_KEY")
    secret = env_get("TAOBAO_UNION_APP_SECRET")
    adzone_id = normalize_adzone_id(env_get("TAOBAO_UNION_ADZONE_ID"))
    gateway = env_get("TAOBAO_UNION_GATEWAY", DEFAULT_GATEWAY)
    keyword = (category or "女鞋").strip()
    limit = max(1, int(limit))
    pages = min(MAX_PAGES, (limit + PAGE_SIZE - 1) // PAGE_SIZE)
    items: list[NormalizedProduct] = []
    seen: set[str] = set()
    for page_no in range(1, max(1, pages) + 1):
        if page_no > 1:
            time.sleep(REQUEST_INTERVAL)
        rows = _query_page(app_key, secret, adzone_id, gateway, keyword, page_no, PAGE_SIZE)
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

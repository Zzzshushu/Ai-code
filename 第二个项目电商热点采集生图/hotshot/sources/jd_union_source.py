# -*- coding: utf-8 -*-
"""京东联盟官方数据源（jd.union.open.goods.rank.query 联盟实时热销榜）。

为什么不是 `jd.union.open.goods.query`：
    那个「按关键词搜商品」的接口在本应用上**未开通**（真网关返回 `403 无访问权限`，
    2026-10-09 复核；联盟开放平台控制台的 API 列表里也没有它）。而 `goods.rank.query`
    是**已开通**的，且 `rankId=200008`「时尚生活」实测含 adidas / PUMA / 亚瑟士 / 特步
    等鞋类商品，字段带价格、评论数、好评率、佣金比例，足够支撑选品与生图。

资质与配置（union.jd.com 开放平台 → 我的应用）：
    JD_UNION_APP_KEY     应用 AppKey
    JD_UNION_APP_SECRET  应用 AppSecret（参与签名）
    JD_UNION_GATEWAY     可选，默认 https://api.jd.com/routerjson
    JD_UNION_RANK_ID     可选，榜单 ID，默认 200008（时尚生活）
    JD_UNION_SORT_TYPE   可选，1=2小时榜 / 2=高佣榜 / 3=24小时榜，默认 1

签名：sign = MD5(appSecret + 按 key 升序拼接的 k1v1k2v2…（不含 sign）+ appSecret).upper()
业务参数放在 360buy_param_json 里；热销榜的包装键是 **`RankGoodsReq`（首字母大写）**，
写成小写 `rankGoodsReq` 会被网关判为「参数错误 400」。

合规：只走官方接口，翻页间隔 ≥0.5s，单页最多 20 条。
"""
import hashlib
import json
import logging
import re
import time

import httpx

from hotshot.config import get as env_get
from hotshot.sources import NormalizedProduct

logger = logging.getLogger("hotshot.sources.jd_union")

PLATFORM = "jd"
SITE_NAME = "京东"
DEFAULT_GATEWAY = "https://api.jd.com/routerjson"
METHOD = "jd.union.open.goods.rank.query"
BIGFIELD_METHOD = "jd.union.open.goods.bigfield.query"
PAGE_SIZE = 20                     # 接口上限：单页最大 20
DEFAULT_MAX_PAGES = 10             # 默认最多翻 10 页（200 条榜单）
REQUEST_INTERVAL = 0.5
_IMAGE_VARIANT = re.compile(r"/n\d+/")

# 榜单 ID（取自官方文档；实测 200008「时尚生活」含鞋类）
RANK_NAMES = {
    200000: "全部", 200001: "食品酒水", 200002: "家庭清洁", 200003: "个护美妆",
    200004: "医药保健", 200005: "生鲜", 200006: "数码家电", 200007: "家居日用",
    200008: "时尚生活",
}
DEFAULT_RANK_ID = 200008
SORT_TYPES = {1: "2小时榜", 2: "高佣榜", 3: "24小时榜"}
DEFAULT_SORT_TYPE = 1

# 榜单翻到尽头时网关返回的业务码（实测 totalCount=100、每页 20 → 第 6 页就会撞到）。
# 这是正常结束，不是错误，不能当权限问题报出去。
NO_MORE_RESULT_CODES = {"2003202"}


def available() -> tuple[bool, str]:
    """是否已配置京东联盟凭证；未配置时给出可直接照做的提示。"""
    if env_get("JD_UNION_APP_KEY") and env_get("JD_UNION_APP_SECRET"):
        return True, ""
    return False, ("未配置京东联盟：请在 .env 填 JD_UNION_APP_KEY / JD_UNION_APP_SECRET"
                   "（union.jd.com 开放平台 → 我的应用）")


def _sign(params: dict, secret: str) -> str:
    parts = "".join(f"{k}{v}" for k, v in sorted(params.items()) if k != "sign" and v is not None)
    return hashlib.md5((secret + parts + secret).encode("utf-8")).hexdigest().upper()


def _big_image(url: str) -> str:
    """缩略图变体（/n1/、/n7/ …）统一换成原图 /n0/。"""
    url = (url or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    return _IMAGE_VARIANT.sub("/n0/", url)


def _call(params: dict, gateway: str, timeout: float = 20.0) -> dict:
    """调用网关，瞬时错误重试一次。"""
    last_error = None
    for attempt in range(2):
        try:
            response = httpx.get(gateway, params=params, timeout=timeout,
                                 headers={"User-Agent": "HotShot/0.1 (jd-union)"})
            response.raise_for_status()
            return response.json()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt == 0:
                logger.warning("京东联盟请求失败，重试一次：%s", exc)
                time.sleep(1.0)
    raise RuntimeError(f"京东联盟网关请求失败：{last_error}")


def _query_rank(app_key: str, app_secret: str, gateway: str, rank_id: int,
                sort_type: int, page_index: int, page_size: int) -> list[dict]:
    """取热销榜一页。返回 data 数组（每项一个商品）。"""
    body = {"RankGoodsReq": {"rankId": int(rank_id), "sortType": int(sort_type),
                             "pageIndex": int(page_index), "pageSize": int(page_size)}}
    params = {
        "method": METHOD,
        "app_key": app_key,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "format": "json",
        "v": "1.0",
        "sign_method": "md5",
        "360buy_param_json": json.dumps(body, ensure_ascii=False, separators=(",", ":")),
    }
    params["sign"] = _sign(params, app_secret)
    payload = _call(params, gateway)
    if payload.get("error_response"):
        err = payload["error_response"]
        raise RuntimeError("京东联盟接口报错："
                           f"code={err.get('code')} msg={err.get('msg')} zh={err.get('zh_desc')}")
    # 网关返回的键名带拼写错误 responce；queryResult 是转义过的 JSON 字符串
    result = (payload.get("jd_union_open_goods_rank_query_responce")
              or payload.get("jd_union_open_goods_rank_query_response") or {})
    if result.get("code") not in (None, 0, "0"):
        raise RuntimeError(f"京东联盟响应异常：code={result.get('code')} msg={result.get('msg')}")
    query_result = json.loads(result.get("queryResult") or "{}")
    code = query_result.get("code")
    if str(code) in NO_MORE_RESULT_CODES:
        return []                                   # 没有更多页了，正常收工
    if str(code) not in ("200", "0"):
        message = query_result.get("message")
        hint = ("（403 才是未开通：确认应用已开通 jd.union.open.goods.rank.query）"
                if str(code) == "403" else "")
        raise RuntimeError(f"京东联盟热销榜失败：code={code} message={message}{hint}")
    data = query_result.get("data")
    if isinstance(data, dict):                      # 文档示例是单对象，实测是数组
        rows = data.get("rankGoodsResp")
        return rows if isinstance(rows, list) else ([rows] if rows else [])
    return data or []


def _query_bigfield(app_key: str, app_secret: str, gateway: str,
                    item_ids: list[str]) -> dict[str, dict]:
    """按 itemId 批量取大字段，返回 {itemId: 行}。

    存在的意义是拿 **mainSkuId**：热销榜返回的 itemId 每次调用都会变（内嵌了
    单次请求的 token，实测同一商品两次取值不同），拿它当去重主键会让每轮采集都
    新增一份重复商品。mainSkuId 才是跨调用稳定的商品身份，顺便还能拼详情链接。
    """
    ids = [str(i) for i in item_ids if i]
    if not ids:
        return {}
    body = {"goodsReq": {"itemIds": ids}}
    params = {
        "method": BIGFIELD_METHOD,
        "app_key": app_key,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "format": "json",
        "v": "1.0",
        "sign_method": "md5",
        "360buy_param_json": json.dumps(body, ensure_ascii=False, separators=(",", ":")),
    }
    params["sign"] = _sign(params, app_secret)
    payload = _call(params, gateway)
    if payload.get("error_response"):
        err = payload["error_response"]
        raise RuntimeError(f"京东联盟大字段接口报错：code={err.get('code')} msg={err.get('msg')}")
    result = (payload.get("jd_union_open_goods_bigfield_query_responce")
              or payload.get("jd_union_open_goods_bigfield_query_response") or {})
    query_result = json.loads(result.get("queryResult") or "{}")
    if str(query_result.get("code")) not in ("200", "0"):
        raise RuntimeError(f"京东联盟大字段接口失败：code={query_result.get('code')} "
                           f"message={query_result.get('message')}")
    rows = query_result.get("data") or []
    if isinstance(rows, dict):
        rows = [rows]
    return {str(row.get("itemId")): row for row in rows if row.get("itemId")}


def _fallback_origin_id(title: str, image_url: str) -> str:
    """大字段拿不到 mainSkuId 时的兜底身份：标题+主图的哈希（跨调用稳定）。"""
    raw = f"{(title or '').strip()}|{(image_url or '').strip()}".encode("utf-8")
    return "jd-" + hashlib.sha1(raw).hexdigest()[:20]


# 类目关键词 -> 标题里该出现的中文词（榜单是混合频道，没有精确类目时按标题粗筛）
_CATEGORY_TOKENS = {"鞋": ("鞋",), "服": ("服", "衣", "裤", "外套", "羽绒"),
                    "包": ("包", "背包", "行李箱"), "袜": ("袜",)}


def _category_names(category_info) -> str:
    """把 bigfield 的三级类目名拼成一串（cid1Name/cid2Name/cid3Name）。"""
    if not isinstance(category_info, dict):
        return ""
    return "".join(str(category_info.get(key) or "")
                   for key in ("cid1Name", "cid2Name", "cid3Name"))


def matches_category(title: str, category: str | None, category_info=None) -> bool:
    """榜单是「时尚生活」混合频道，需要筛品类；品类为空则全要。

    优先用真实类目名（bigfield 返回的三级类目），没有再退回标题粗筛。
    """
    if not category:
        return True
    names = _category_names(category_info)
    if names and (category in names or _token_hit(names, category)):
        return True
    title = title or ""
    if category in title:
        return True
    return _token_hit(title, category)


def _token_hit(text: str, category: str) -> bool:
    for key, tokens in _CATEGORY_TOKENS.items():
        if key in category and any(token in text for token in tokens):
            return True
    return False


def _to_product(row: dict, index: int, category: str,
                big: dict | None = None) -> NormalizedProduct | None:
    """把榜单一行转成标准商品。big 是 bigfield 补的字段（含 mainSkuId 与三级类目）。"""
    big = big or {}
    sku_name = str(row.get("skuName") or "").strip()
    image_url = _big_image(row.get("imageUrl") or (row.get("imgList") or [""])[0])
    if not sku_name or not image_url:
        return None
    sku_id = str(big.get("mainSkuId") or "").strip()
    # 身份只用「必有数据」推导，不依赖 bigfield：它的失败是限流（实测 code=1002011
    # 查询超过上限），若同一商品在限流时换成 sku 身份、恢复后又换回来，就会重复入库。
    # mainSkuId 只用来拼详情链接，不作为主键。
    origin_id = _fallback_origin_id(sku_name, image_url)
    price_info = row.get("purchasePriceInfo") or {}
    raw_price = price_info.get("purchasePrice") or row.get("wlprice")
    try:
        price = float(raw_price) if raw_price else None
    except (TypeError, ValueError):
        price = None
    comments = row.get("comments")
    try:
        sales = int(comments) if comments not in (None, "") else None
    except (TypeError, ValueError):
        sales = None
    return NormalizedProduct(
        platform=PLATFORM,
        site=SITE_NAME,
        origin_id=origin_id,
        title=sku_name,
        image_urls=[image_url],
        price=price,
        sales=sales,
        shop="",
        category=category,
        rank=index,
        rank_type="union_rank",
        url=f"https://item.jd.com/{sku_id}.html" if sku_id else "",
        heat_metrics={"source": "jd_union_rank",
                      "item_id": row.get("itemId"),
                      "sku_id": sku_id or None,
                      "category": _category_names(big.get("categoryInfo")) or None,
                      "comments": comments,
                      "wlprice": row.get("wlprice"),
                      "commission": row.get("commission"),
                      "commission_share": row.get("commissionShare"),
                      "good_comments_share": row.get("goodCommentsShare"),
                      "tags": [t.get("name") for t in (row.get("skuTagList") or [])
                               if isinstance(t, dict)]},
    )


def fetch(limit: int = 10, category: str | None = None,
          rank_id: int | None = None, sort_type: int | None = None,
          sort: str | None = None) -> list[NormalizedProduct]:
    """取京东联盟热销榜商品，按标题粗筛品类（如「女鞋」）。

    榜单是混合频道，命中率随品类而变：实测「时尚生活」2小时榜一页 20 条里约 9 条是鞋，
    所以会多翻几页直到凑够 limit 或翻页到上限。

    sort：为兼容统一采集层（`sources.fetch_items` 只透传 sort），这里接受
    "1"/"2"/"3" 直接当 sortType 用（1=2小时榜 2=高佣榜 3=24小时榜）。
    """
    ok, reason = available()
    if not ok:
        raise RuntimeError(reason)
    app_key = env_get("JD_UNION_APP_KEY")
    app_secret = env_get("JD_UNION_APP_SECRET")
    gateway = env_get("JD_UNION_GATEWAY", DEFAULT_GATEWAY)
    rank_id = int(rank_id or env_get("JD_UNION_RANK_ID", DEFAULT_RANK_ID) or DEFAULT_RANK_ID)
    if sort_type is None and str(sort or "").strip() in {"1", "2", "3"}:
        sort_type = int(str(sort).strip())
    sort_type = int(sort_type or env_get("JD_UNION_SORT_TYPE", DEFAULT_SORT_TYPE)
                    or DEFAULT_SORT_TYPE)
    max_pages = int(env_get("JD_UNION_MAX_PAGES", DEFAULT_MAX_PAGES) or DEFAULT_MAX_PAGES)
    category = (category or "女鞋").strip() or "女鞋"
    limit = max(1, int(limit))

    items: list[NormalizedProduct] = []
    seen: set[str] = set()
    for page_index in range(1, max(1, max_pages) + 1):
        if page_index > 1:
            time.sleep(REQUEST_INTERVAL)
        rows = _query_rank(app_key, app_secret, gateway, rank_id, sort_type,
                           page_index, PAGE_SIZE)
        if not rows:
            break
        time.sleep(REQUEST_INTERVAL)
        try:
            big = _query_bigfield(app_key, app_secret, gateway,
                                  [r.get("itemId") for r in rows])
        except Exception as exc:  # noqa: BLE001 - 补不到就用标题哈希兜底，不中断采集
            logger.warning("京东大字段补充失败（少了详情链接/精确类目，不影响入库）：%s", exc)
            big = {}
        for row in rows:
            info = big.get(str(row.get("itemId"))) or {}
            if not matches_category(str(row.get("skuName") or ""), category,
                                    info.get("categoryInfo")):
                continue
            product = _to_product(row, len(items) + 1, category, info)
            if product is None or product.origin_id in seen:
                continue
            seen.add(product.origin_id)
            items.append(product)
            if len(items) >= limit:
                return items
    return items

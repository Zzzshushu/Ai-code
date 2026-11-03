# -*- coding: utf-8 -*-
"""爆款元素分析：把一批爆款商品图拆解成结构化元素，聚合成看板，并评估元素对原图的适配性。

- 分析模板（profile）：鞋类 `shoes` / 奢侈品 `luxury`，各自一套固定维度词表。
  值域受控才能聚合出「爆款共同点」，否则只会得到一堆无法统计的自由文本。
- 元素抽取：逐图让多模态模型从词表里挑值。
- 看板聚合：按维度统计取值分布（占比 + 平均置信度 + 代表图），生成一句话总结。
- 适配性评估：给一张原图，逐个判断看板里的热门元素「是否适合加到这张原图上」。

奢侈品模板的用意：奢侈品新款往往是元素源头，这些元素之后会**逐季下沉**到大众款。
所以维度刻意选「品牌印记 / 五金 / 材质 / 廓形」这类可被模仿、可被下沉的视觉特征，
下沉可行性再交给右侧「适配性评估」逐项判断。

模型不可用（未配置 key）时全部降级为空结构，看板提示「还没有分析样本」而不报错。
抽取结果按商品缓存、适配性按商品缓存，重复打开页面不重复调用模型。
"""
import logging

from sqlalchemy import delete, select

from hotshot import cancellation, clock, vlm
from hotshot.config import settings
from hotshot.models import (element_suitability, product_element, product_image,
                            product_item)

logger = logging.getLogger("hotshot.elements")


SHOE_DIMENSIONS = (
    {"key": "color_scheme", "label": "配色方案",
     "values": ("纯色", "拼色", "撞色", "渐变", "印花", "其他")},
    {"key": "silhouette", "label": "鞋型",
     "values": ("厚底", "老爹鞋", "小白鞋", "乐福鞋", "玛丽珍", "尖头鞋",
                "圆头休闲", "运动跑鞋", "靴子", "其他")},
    {"key": "toe_shape", "label": "鞋头",
     "values": ("圆头", "方头", "尖头", "露趾", "其他")},
    {"key": "sole", "label": "鞋底/跟型",
     "values": ("平底", "厚底", "低跟", "粗跟", "细跟", "松糕", "其他")},
    {"key": "material", "label": "主要材质",
     "values": ("皮革", "帆布", "针织", "绒面", "网面", "漆皮", "拼接", "其他")},
    {"key": "decoration", "label": "装饰元素",
     "values": ("无装饰", "金属扣", "蝴蝶结", "编织", "亮片", "铆钉", "镂空",
                "系带装饰", "其他")},
    {"key": "closure", "label": "穿脱方式",
     "values": ("系带", "一脚蹬", "魔术贴", "拉链", "松紧带", "其他")},
    {"key": "style", "label": "风格",
     "values": ("简约", "甜美", "复古", "运动休闲", "通勤", "街头", "其他")},
)

# 奢侈品词表：key 一律带 lux_ 前缀。
# product_element 是 (商品, 维度) 唯一，加前缀可避免与鞋类同名字段（material/style）串味。
LUXURY_DIMENSIONS = (
    {"key": "lux_category", "label": "品类",
     "values": ("手袋", "小皮具", "鞋履", "配饰", "成衣", "其他")},
    {"key": "lux_silhouette", "label": "廓形",
     "values": ("托特包", "腋下包/单肩", "斜挎小包", "手提包", "水桶包", "双肩包", "其他")},
    {"key": "lux_brand_marking", "label": "品牌印记",
     "values": ("大logo满印", "小logo点缀", "老花/字母印花", "金属字母标",
                "无logo低调", "其他")},
    {"key": "lux_material", "label": "材质",
     "values": ("牛皮", "羊皮", "稀有皮", "帆布", "尼龙", "麂皮", "拼接", "其他")},
    {"key": "lux_color", "label": "配色",
     "values": ("黑色", "棕色系", "米白", "老花棕", "金属色", "亮色", "撞色", "其他")},
    {"key": "lux_hardware", "label": "五金",
     "values": ("金色五金", "银色五金", "枪色/黑金", "做旧五金", "无五金", "其他")},
    {"key": "lux_pattern", "label": "图案",
     "values": ("纯色", "老花印花", "格纹", "动物纹", "几何线条", "其他")},
    {"key": "lux_style", "label": "风格",
     "values": ("经典优雅", "通勤实用", "街头潮流", "复古", "度假", "运动休闲", "其他")},
)

PROFILES = {
    "shoes": {
        "label": "鞋类爆款",
        "dimensions": SHOE_DIMENSIONS,
        "system": "你是资深电商选品买手，擅长从商品图里拆解可复用的爆款元素。",
        "suit_system": "你是资深电商视觉与选品顾问，擅长判断爆款元素能否迁移到另一款商品上。",
        "keywords": ("女鞋", "运动鞋", "单鞋", "靴子"),
        "hint": "",
        "min_price": None,          # 鞋类不限价，穷也能卖成爆款
    },
    "luxury": {
        "label": "奢侈品",
        "dimensions": LUXURY_DIMENSIONS,
        "system": ("你是资深奢侈品与时尚买手，擅长从商品图里拆解可被大众款复用的奢侈品设计元素。"),
        "suit_system": ("你是资深奢侈品与大众市场双向的选品顾问，"
                        "擅长判断奢侈品设计元素能否下沉到普通商品上。"),
        # 奢侈品模板不自带具体品类：它是「在当前品类上叠奢侈属性」。
        # 女鞋 -> 轻奢女鞋 / 名牌女鞋；直接搜「奢侈品」会出来一堆包袋配饰，跟原图品类对不上。
        # 限定词必须能真搜到千元级（实测 2026-10-09，各取 20 条）：
        # 奢侈品 17/20、古驰 20/20、普拉达 20/20、设计师 4/20；
        # 而「轻奢 / 大牌 / 高端 / 专柜 / 高定」最高才 ¥394~¥999，**一条都过不了千**，放进去只会让预设按钮点了出 0 条。
        "qualifiers": ("奢侈品", "古驰", "普拉达", "设计师"),
        "hint": ("奢侈品元素通常会逐季下沉到大众款：先看占比高的维度（品牌印记 / 五金 / 材质 / 廓形），"
                 "再用右侧「适配性评估」逐项判断能不能搬到你的原图上。"),
        # 业务定义：**价格 > ¥1000 才算奢侈品**（用户指定）。
        # 不过千的都是平替/轻奢，不属于要分析的奢侈品样本。
        # 页面上可改；若想看轻奢款，把下限调低即可。
        "min_price": 1000,
    },
}
DEFAULT_PROFILE = "shoes"

# 关键词搜出来的「服务类」条目：标题里带「奢侈品/名牌」但卖的其实是维修、翻新、租赁等，
# 会污染爆款元素统计（实测「奢侈品」关键词前 10 条里混进 2 条维修翻新）。
# 默认按标题过滤，页面可关掉。
NOISE_WORDS = ("维修", "翻新", "修复", "补漆", "补色", "改色", "修理", "租赁", "洗护", "保养")


ALL_QUALIFIERS = tuple(q for meta in PROFILES.values() for q in (meta.get("qualifiers") or ()))


def base_category(category: str | None) -> str:
    """剥掉奢侈限定词拿基础品类：「轻奢女鞋」->「女鞋」；本来就没有限定词就原样返回。"""
    text = (category or "").strip()
    for word in ALL_QUALIFIERS:
        if text.startswith(word) and len(text) > len(word):
            return text[len(word):].strip()
    return text


def match_terms(category: str | None) -> tuple[str, ...]:
    """看板/抽取的品类匹配词。

    用「轻奢女鞋」采回来的商品 category 就是「轻奢女鞋」，但看板想覆盖同品类的
    所有奢侈品（名牌女鞋、高端女鞋…），所以同时用基础品类「女鞋」去匹配。
    """
    full = (category or "").strip()
    if not full:
        return ()
    base = base_category(full)
    return (full,) if base == full else (full, base)


def is_noise_title(title: str) -> bool:
    """标题像「服务类」条目（维修/翻新/租赁…）而不是在卖商品。"""
    text = title or ""
    return any(word in text for word in NOISE_WORDS)

# 兼容旧引用（默认鞋类模板）
DIMENSIONS = SHOE_DIMENSIONS
DIMENSION_MAP = {dim["key"]: dim for dim in SHOE_DIMENSIONS}
SYSTEM = PROFILES["shoes"]["system"]


def resolve_profile(profile: str | None) -> str:
    """未知模板一律回落到默认，避免前端传错就整页报错。"""
    return profile if profile in PROFILES else DEFAULT_PROFILE


def dimensions(profile: str | None = DEFAULT_PROFILE) -> tuple:
    return PROFILES[resolve_profile(profile)]["dimensions"]


def dimension_map(profile: str | None = DEFAULT_PROFILE) -> dict:
    return {dim["key"]: dim for dim in dimensions(profile)}


def catalog(profile: str | None = DEFAULT_PROFILE) -> list[dict]:
    """维度词表（前端展示 + 文档用）。"""
    return [{"key": dim["key"], "label": dim["label"], "values": list(dim["values"])}
            for dim in dimensions(profile)]


def profiles() -> list[dict]:
    """全部模板（前端下拉框用）。scoped=True 表示该模板需要叠在品类上。"""
    return [{"key": key, "label": meta["label"],
             "keywords": list(meta.get("keywords") or ()),
             "qualifiers": list(meta.get("qualifiers") or ()),
             "scoped": bool(meta.get("qualifiers")),
             "min_price": meta.get("min_price"),
             "hint": meta["hint"]}
            for key, meta in PROFILES.items()]


def preset_keywords(profile: str | None = DEFAULT_PROFILE,
                    category: str | None = None) -> list[str]:
    """页面「常用品类」按钮的文案。

    - 鞋类模板：直接给品类词（女鞋 / 运动鞋 …）。
    - 奢侈品模板：给「限定词 + 当前品类」（女鞋 → 轻奢女鞋 / 名牌女鞋 / 高端女鞋 …）。
      这样搜出来的是**该品类下的奢侈品**，而不是泛奢侈品（包袋配饰）——
      泛奢侈品跟你的原图品类对不上，也就谈不上元素下沉。
    """
    meta = PROFILES[resolve_profile(profile)]
    qualifiers = meta.get("qualifiers")
    if not qualifiers:
        return list(meta.get("keywords") or ())
    # 先用基础品类，避免二次叠加（品类已是「轻奢女鞋」时不能算出「轻奢轻奢女鞋」）
    cat = base_category((category or "").strip())
    return [f"{word}{cat}" for word in qualifiers] if cat else list(qualifiers)


def _file_url(local_path) -> str | None:
    if not local_path:
        return None
    return "/files/" + str(local_path).replace("\\", "/").removeprefix("output/")


# ---------------------------------------------------------------- 元素抽取

def _normalize_extract(data, profile: str | None = DEFAULT_PROFILE) -> dict:
    """把模型输出收敛到词表内：未知取值映射为「其他」，置信度夹到 0~1。"""
    if not isinstance(data, dict):
        return {}
    result = {}
    for dim in dimensions(profile):
        item = data.get(dim["key"])
        if isinstance(item, dict):
            raw_value = str(item.get("value") or "").strip()
            raw_conf = item.get("confidence")
        elif isinstance(item, str):
            raw_value, raw_conf = item.strip(), None
        else:
            continue
        if raw_value in dim["values"]:
            value = raw_value
        else:
            value = next((v for v in dim["values"]
                          if v not in ("其他",) and v in raw_value), "其他")
        try:
            confidence = float(raw_conf)
        except (TypeError, ValueError):
            confidence = 0.0
        result[dim["key"]] = {"value": value,
                              "confidence": round(max(0.0, min(1.0, confidence)), 3)}
    return result


def extract_from_image(image_path, title: str = "",
                       profile: str | None = DEFAULT_PROFILE) -> dict:
    """单图元素抽取，返回 {dimension: {value, confidence}}；失败返回 {}。"""
    if not vlm.available():
        return {}
    profile = resolve_profile(profile)
    meta = PROFILES[profile]
    options = "\n".join(
        f"- {dim['key']}（{dim['label']}）：{' / '.join(dim['values'])}"
        for dim in meta["dimensions"]
    )
    prompt = _EXTRACT_HEAD + options + _EXTRACT_TAIL
    if title:
        prompt = f"商品标题：{title}\n" + prompt
    data = vlm.ask_json(meta["system"], prompt, image_paths=[image_path], max_tokens=600)
    return _normalize_extract(data, profile)
# 提示词里带字面 JSON 示例，务必不要用 str.format()：花括号会被当成占位符。
_EXTRACT_HEAD = """看这张商品图，为下面每个维度各挑一个最贴近的取值。
取值必须从给定选项里选（不要自创词），把握不大就选最接近的，实在无法判断选「其他」。

"""
_EXTRACT_TAIL = """

只输出 JSON（不要任何额外说明文字），每个维度给 value 与 confidence(0~1)：
{"color_scheme":{"value":"纯色","confidence":0.9},"silhouette":{"value":"厚底","confidence":0.8}}
"""

_SUIT_HEAD = """下面是这张原图（商品原始主图）以及一组「爆款元素」。请逐个判断该元素
「是否适合加到这张原图上」——结合原图自身的品类、配色与风格判断迁移难度，
并考虑该元素作为奢侈品设计特征下沉到这件商品上是否成立。

爆款元素清单：
"""
_SUIT_TAIL = """

只输出 JSON（不要任何额外说明文字）：
{"items":[{"dimension":"color_scheme","value":"纯色","score":80,"fit":true,"reason":"一句话理由"}],
  "overall":"整体建议，1~2 句"}
score 为 0~100 的适合度，fit 为 true/false。
"""


def _pick_image(candidates):
    """优先本地文件存在的 ok 图（新到旧）。"""
    for image in candidates or []:
        if image.get("status") != "ok" or not image.get("local_path"):
            continue
        if (settings.root / image["local_path"]).exists():
            return image
    return None


def is_below_floor(price, min_price) -> bool:
    """价格低于下限才算被排除；价格未知（None）**不排除**。

    不排除的理由：价格经常拿不到（联盟源的价格字段本身会缺，补价流程对当前注册源不生效），
    拿“未知”当“便宜”会把好货误杀。
    """
    if min_price is None or price is None:
        return False
    return float(price) < float(min_price)


def is_above_ceiling(price, max_price) -> bool:
    if max_price is None or price is None:
        return False
    return float(price) > float(max_price)


def filter_collected(entries, *, exclude_noise: bool = True, min_price=None,
                     max_price=None):
    """采集后、下图前先用同一套规则过一遍。

    下图是最贵的一步（每张都要联网下载），而价格下限 1000 这种条件会直接淘汰掉大部分
    搜索结果；先筛再下图能省掉这些白干活。
    """
    kept, dropped_noise, dropped_price = [], 0, 0
    for entry in entries:
        item = entry["item"]
        if exclude_noise and is_noise_title(getattr(item, "title", "")):
            dropped_noise += 1
            continue
        price = getattr(item, "price", None)
        if is_below_floor(price, min_price) or is_above_ceiling(price, max_price):
            dropped_price += 1
            continue
        kept.append(entry)
    return kept, {"dropped_noise": dropped_noise, "dropped_price": dropped_price}


def _candidates(engine, limit: int, category: str | None, exclude_noise: bool = False,
                min_price: float | None = None, max_price: float | None = None):
    """爆款候选商品：同商品去重留最新，按 rank 由热到冷，并附上可用主图。

    - exclude_noise=True：先剔掉「维修/翻新/租赁」这类服务类条目；
    - min_price / max_price：价格区间。奢侈品模板靠它挡掉莆田平替那种 ¥10 级仿款；
      价格未知的不排除（见 is_below_floor 注释）。
    两个过滤都在取 limit 之前生效，避免剔完不够数。
    """
    stats = {"skipped_noise": 0, "skipped_price": 0, "unknown_price": 0}
    with engine.connect() as conn:
        rows = conn.execute(select(product_item).order_by(product_item.c.id.desc())).mappings().all()
        seen = {}
        for row in rows:
            seen.setdefault((row["platform"], row["origin_id"]), row)
        items = list(seen.values())
        terms = match_terms(category)
        if terms:
            items = [r for r in items
                     if any(t in (r["category"] or "") or t in (r["title"] or "")
                            for t in terms)]
        if exclude_noise:
            before = len(items)
            items = [r for r in items if not is_noise_title(r["title"])]
            stats["skipped_noise"] = before - len(items)
        if min_price is not None or max_price is not None:
            before = len(items)
            stats["unknown_price"] = sum(1 for r in items if r["price"] is None)
            items = [r for r in items
                     if not is_below_floor(r["price"], min_price)
                     and not is_above_ceiling(r["price"], max_price)]
            stats["skipped_price"] = before - len(items)
        items.sort(key=lambda r: (r["rank"] if r["rank"] is not None else 10 ** 6, -int(r["id"])))
        items = items[: max(1, int(limit))]
        images = {}
        if items:
            ids = tuple(r["id"] for r in items)
            for img in conn.execute(
                select(product_image).where(product_image.c.product_id.in_(ids))
                .order_by(product_image.c.id.desc())
            ).mappings():
                images.setdefault(img["product_id"], []).append(dict(img))
    return items, images, stats


def _save_elements(engine, product_id: int, image_id, data: dict) -> None:
    now = clock.utcnow()
    with engine.begin() as conn:
        conn.execute(delete(product_element).where(product_element.c.product_id == product_id))
        for key, item in data.items():
            conn.execute(product_element.insert().values(
                product_id=product_id, image_id=image_id, dimension=key,
                value=item["value"], confidence=item["confidence"], source="vlm",
                created_at=now))


def analyze_products(engine, limit: int = 100, category: str | None = None,
                     force: bool = False, on_progress=None,
                     profile: str | None = DEFAULT_PROFILE,
                     exclude_noise: bool = True,
                     min_price: float | None = None,
                     max_price: float | None = None) -> dict:
    """逐图抽取爆款元素并入库。已分析过的商品默认跳过（force=True 重算）。"""
    profile = resolve_profile(profile)
    keys = {dim["key"] for dim in dimensions(profile)}
    items, images, stats = _candidates(engine, limit, category,
                                       exclude_noise=exclude_noise,
                                       min_price=min_price, max_price=max_price)
    with engine.connect() as conn:
        # 只把「同一模板」的维度算作已分析：换了模板要重新抽，否则看板会空
        done_ids = {row["product_id"] for row in conn.execute(
            select(product_element.c.product_id).where(
                product_element.c.dimension.in_(tuple(keys))).distinct()).mappings()}
    analyzed = skipped = failed = 0
    for index, row in enumerate(items, 1):
        cancellation.check()          # 取消后不再抽新图（已抽的保留）
        product_id = row["id"]
        if not force and product_id in done_ids:
            skipped += 1
            if on_progress:
                on_progress(index, len(items), row, "skip")
            continue
        image = _pick_image(images.get(product_id))
        if not image:
            failed += 1
            if on_progress:
                on_progress(index, len(items), row, "no-image")
            continue
        data = extract_from_image(settings.root / image["local_path"], row["title"] or "",
                                  profile)
        if not data:
            failed += 1
            if on_progress:
                on_progress(index, len(items), row, "failed")
            continue
        _save_elements(engine, product_id, image["id"], data)
        analyzed += 1
        if on_progress:
            on_progress(index, len(items), row, "ok")
    return {"products": len(items), "analyzed": analyzed, "skipped": skipped,
            "failed": failed, "profile": profile, **stats}


# ---------------------------------------------------------------- 看板聚合

def _summary_text(dimensions_, sample: int, profile: str | None = DEFAULT_PROFILE) -> str:
    if not dimensions_ or not sample:
        return "还没有分析样本：选好模板、品类与样本数后点「开始分析」，结果会聚合成爆款元素看板。"
    parts = []
    for dim in dimensions_:
        if not dim["values"]:
            continue
        top = dim["values"][0]
        parts.append(f"{dim['label']}以「{top['value']}」为主（{top['share'] * 100:.0f}%）")
    text = f"共分析 {sample} 个爆款样本；" + "；".join(parts) + "。"
    hint = PROFILES[resolve_profile(profile)]["hint"]
    return text + hint if hint else text



def build_advice(dimensions_, sample: int, profile: str | None = DEFAULT_PROFILE) -> list[str]:
    """从看板数据里推出「建议关注什么」（分板块与元素）。

    刚刚分析完就得到一堆占比数字，但选品人真正需要的是「接下来做什么」。
    """
    if not dimensions_ or not sample:
        return []
    advice: list[str] = []
    tops = [d for d in dimensions_ if d["values"]]
    # 1) 高度集中的维度：占比 ≥50% 说明是这批爆款的共识
    lead = [d for d in tops if d["values"][0]["share"] >= 0.5]
    if lead:
        items = "、".join("%s「%s」%.0f%%" % (d["label"], d["values"][0]["value"],
                                                    d["values"][0]["share"] * 100) for d in lead[:4])
        advice.append("重点跟进：%s —— 占比过半，是这批样本的共识元素。" % items)
    # 2) 每个维度的头名，给出可直接落地的元素清单
    top_items = ["%s：%s" % (d["label"], d["values"][0]["value"]) for d in tops[:5]]
    if top_items:
        advice.append("优先备选元素：" + "、".join(top_items) + "。")
    # 3) 有分化的维度：前两名接近，说明两种都有市场，可以各出一款
    split = [d for d in tops if len(d["values"]) >= 2
             and d["values"][1]["share"] >= 0.25
             and abs(d["values"][0]["share"] - d["values"][1]["share"]) <= 0.15]
    if split:
        items = "、".join("%s「%s/%s」" % (d["label"], d["values"][0]["value"],
                                                  d["values"][1]["value"]) for d in split[:3])
        advice.append("可分化布局：%s —— 两种取值势均力敌，适合各出一款测。" % items)
    # 4) 奢侈品模板：给下沉建议
    if resolve_profile(profile) == "luxury":
        advice.append("下沉打法：先用右侧「适配性评估」逐项判断上面的元素能不能搬到你的原图上；"
                      "优先做高分元素（例如小logo点缀、纯色、素材升级），不建议硬加大logo满印与高饱和亮色。")
    else:
        advice.append("下一步：拿这些元素去「元素适配性评估」逐项验，看哪些能加到你的原图上。")
    return advice


def aggregate(engine, limit: int = 100, category: str | None = None,
              profile: str | None = DEFAULT_PROFILE,
              exclude_noise: bool = True,
              min_price: float | None = None,
              max_price: float | None = None) -> dict:
    """聚合成看板数据：每个维度的取值分布 + 占比 + 代表图，并给一句话总结。"""
    profile = resolve_profile(profile)
    items, images, stats = _candidates(engine, limit, category,
                                       exclude_noise=exclude_noise,
                                       min_price=min_price, max_price=max_price)
    meta = {}
    for row in items:
        image = _pick_image(images.get(row["id"]))
        meta[row["id"]] = {
            "product_id": row["id"], "title": row["title"], "rank": row["rank"],
            "url": _file_url((image or {}).get("local_path")),
        }
    rows = []
    if meta:
        with engine.connect() as conn:
            rows = conn.execute(select(product_element).where(
                product_element.c.product_id.in_(tuple(meta)))).mappings().all()
    by_dim = {}
    for row in rows:
        by_dim.setdefault(row["dimension"], []).append(row)
    sample = len({row["product_id"] for row in rows})

    board_dimensions = []
    for dim in dimensions(profile):
        entries = by_dim.get(dim["key"], [])
        if not entries:
            continue
        counts, confs, examples = {}, {}, {}
        for entry in entries:
            value = entry["value"]
            counts[value] = counts.get(value, 0) + 1
            confs.setdefault(value, []).append(float(entry["confidence"] or 0))
            bucket = examples.setdefault(value, [])
            if len(bucket) < 4 and entry["product_id"] in meta:
                bucket.append(meta[entry["product_id"]])
        values = []
        for value, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            values.append({
                "value": value, "count": count,
                "share": round(count / sample, 4) if sample else 0.0,
                "confidence": round(sum(confs[value]) / len(confs[value]), 3),
                "examples": examples.get(value, []),
            })
        board_dimensions.append({"key": dim["key"], "label": dim["label"], "values": values})

    return {
        "category": category or "",
        "profile": profile,
        "profile_label": PROFILES[profile]["label"],
        "sample": sample,
        "candidates": len(items),
        "exclude_noise": bool(exclude_noise),
        "min_price": min_price,
        "max_price": max_price,
        **stats,
        "dimensions": board_dimensions,
        "catalog": catalog(profile),
        "profiles": profiles(),
        "summary": _summary_text(board_dimensions, sample, profile),
        "advice": build_advice(board_dimensions, sample, profile),
        "generated_at": clock.now().isoformat(timespec="seconds"),
    }
# ---------------------------------------------------------------- 适配性评估

def _product_with_image(engine, product_id: int):
    with engine.connect() as conn:
        product = conn.execute(select(product_item).where(
            product_item.c.id == product_id)).mappings().first()
        if not product:
            raise ValueError("商品不存在")
        images = [dict(r) for r in conn.execute(
            select(product_image).where(product_image.c.product_id == product_id)
            .order_by(product_image.c.id.desc())).mappings()]
    return dict(product), _pick_image(images)


def _canonical_suit(data, elements):
    """规范化适配性结果：维度兼容中文标签，只保留清单内的元素，分数夹到 0~100。

    标签→key 的映射直接从传入的元素清单推，不依赖某个模板的全局词表。
    """
    allowed = {(item["dimension"], item["value"]) for item in elements}
    label_to_key = {item["label"]: item["dimension"] for item in elements if item.get("label")}
    labels = {item["dimension"]: item["label"] for item in elements}
    items = []
    raw = data.get("items") if isinstance(data, dict) else None
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        raw_key = str(entry.get("dimension") or "").strip()
        key = label_to_key.get(raw_key, raw_key)
        value = str(entry.get("value") or "").strip()
        if (key, value) not in allowed and (raw_key, value) not in allowed:
            continue
        try:
            score = float(entry.get("score"))
        except (TypeError, ValueError):
            score = 0.0
        items.append({
            "dimension": key, "value": value, "label": labels.get(key, key),
            "score": round(max(0.0, min(100.0, score)), 1),
            "fit": bool(entry.get("fit")),
            "reason": str(entry.get("reason") or "").strip()[:200],
        })
    items.sort(key=lambda item: -item["score"])
    overall = str((data or {}).get("overall") or "").strip()
    return items, overall


def _judge_suitability(image_path, elements, profile: str | None = DEFAULT_PROFILE):
    """调多模态模型评估；失败或返回空时重试一次，仍空则给出可读的失败原因。"""
    if not vlm.available():
        return [], "未配置多模态模型（IMAGE_API_KEY / LLM_API_KEY）无法评估。"
    if not elements:
        return [], "看板里还没有可评估的爆款元素：先跑一次元素分析。"
    listing = "\n".join(
        f"- {item['dimension']}（{item['label']}）：{item['value']}" for item in elements)
    items, overall = [], ""
    for attempt in (1, 2):
        prompt = _SUIT_HEAD + listing + _SUIT_TAIL
        if attempt > 1:
            prompt += ("\n注意：必须逐项完整输出 items 数组，不要省略；"
                       "dimension 用英文 key（如 lux_brand_marking），只输出 JSON。")
        data = vlm.ask_json(PROFILES[resolve_profile(profile)]["suit_system"], prompt,
                            image_paths=[image_path], max_tokens=2400)
        items, overall = _canonical_suit(data, elements)
        if items:
            break
    if not items:
        logger.warning("适配性评估未得到可用元素（overall=%r）", overall)
        if not overall:
            overall = "模型没有返回可评估的元素（应答可能超长被截断），可点「重新评估」再试。"
    return items, overall


def _label_for(key: str, profile: str | None = DEFAULT_PROFILE) -> str:
    """缓存里的维度 key 找回中文标签；跨模板的 key（如 lux_*）也能兜住。"""
    for name, meta in PROFILES.items():
        for dim in meta["dimensions"]:
            if dim["key"] == key:
                return dim["label"]
    return key


def _load_suitability(engine, product_id: int, profile: str | None = DEFAULT_PROFILE):
    with engine.connect() as conn:
        rows = conn.execute(select(element_suitability).where(
            element_suitability.c.product_id == product_id
        ).order_by(element_suitability.c.score.desc())).mappings().all()
    if not rows:
        return None
    # 缓存在 element_suitability 里只按商品存，没存模板；所以换模板后必须校验维度归属，
    # 否则同一商品在鞋类模板评过，切到奢侈品会直接返回旧的鞋类结果。
    keys = {dim["key"] for dim in dimensions(profile)}
    if not any(row["dimension"] in keys for row in rows):
        return None
    items, overall, generated = [], "", None
    for row in rows:
        if row["created_at"] and (generated is None or row["created_at"] > generated):
            generated = row["created_at"]
        if row["dimension"] == "__overall__":
            overall = row["reason"] or ""
            continue
        items.append({
            "dimension": row["dimension"], "value": row["value"],
            "label": _label_for(row["dimension"]),
            "score": float(row["score"] or 0), "fit": bool(row["fit"]),
            "reason": row["reason"] or "",
        })
    return {"items": items, "overall": overall,
            "generated_at": clock.to_local(generated).isoformat(timespec="seconds")
            if generated else ""}


def _save_suitability(engine, product_id: int, items, overall) -> None:
    now = clock.utcnow()
    with engine.begin() as conn:
        conn.execute(delete(element_suitability).where(
            element_suitability.c.product_id == product_id))
        for item in items:
            conn.execute(element_suitability.insert().values(
                product_id=product_id, dimension=item["dimension"], value=item["value"],
                fit=1 if item["fit"] else 0, score=item["score"],
                reason=(item["reason"] or "")[:250], created_at=now))
        if overall:
            conn.execute(element_suitability.insert().values(
                product_id=product_id, dimension="__overall__", value="",
                fit=0, score=None, reason=overall[:250], created_at=now))


def evaluate_suitability(engine, product_id: int, limit: int = 100,
                         category: str | None = None, force: bool = False,
                         profile: str | None = DEFAULT_PROFILE,
                         exclude_noise: bool = True,
                         min_price: float | None = None,
                         max_price: float | None = None) -> dict:
    """评估热门爆款元素对某商品原图的适配性；默认命中缓存不重复调用模型。"""
    product, image = _product_with_image(engine, product_id)
    if not image:
        raise ValueError("该商品还没有可用主图：先跑一次「采集 → 图片」阶段")
    base = {
        "product": {"id": product["id"], "title": product["title"], "rank": product["rank"]},
        "image_url": _file_url(image["local_path"]),
    }
    if not force:
        cached = _load_suitability(engine, product_id, profile)
        if cached:
            return {**base, "items": cached["items"], "overall": cached["overall"],
                    "cached": True, "generated_at": cached["generated_at"]}
    board = aggregate(engine, limit=limit, category=category, profile=profile,
                      exclude_noise=exclude_noise, min_price=min_price,
                      max_price=max_price)
    elements = []
    for dim in board["dimensions"]:
        for value in dim["values"][:3]:
            elements.append({"dimension": dim["key"], "label": dim["label"],
                             "value": value["value"]})
    items, overall = _judge_suitability(settings.root / image["local_path"], elements, profile)
    if items:
        _save_suitability(engine, product_id, items, overall)
    return {**base, "items": items, "overall": overall, "cached": False,
            "generated_at": clock.now().isoformat(timespec="seconds")}


def analyzed_products(engine, limit: int = 200) -> list[dict]:
    """已抽取过元素的商品（供适配性评估下拉框用）。"""
    with engine.connect() as conn:
        ids = [row["product_id"] for row in conn.execute(
            select(product_element.c.product_id).distinct()).mappings()]
        if not ids:
            return []
        products = {r["id"]: dict(r) for r in conn.execute(
            select(product_item).where(product_item.c.id.in_(tuple(ids)))).mappings()}
        images = {}
        for img in conn.execute(
            select(product_image).where(product_image.c.product_id.in_(tuple(ids)))
            .order_by(product_image.c.id.desc())
        ).mappings():
            images.setdefault(img["product_id"], []).append(dict(img))
    result = []
    for product_id in ids[:limit]:
        product = products.get(product_id)
        if not product:
            continue
        result.append({"id": product_id, "title": product["title"], "rank": product["rank"],
                       "url": _file_url((_pick_image(images.get(product_id)) or {}).get("local_path"))})
    result.sort(key=lambda r: (r["rank"] if r["rank"] is not None else 10 ** 6, r["id"]))
    return result

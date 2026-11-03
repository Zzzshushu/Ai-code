# -*- coding: utf-8 -*-
"""佣金接入：把 `heat_metrics` 里「卖这件货能赚多少」归一化出来。

两个联盟源在采集时就已经把佣金字段写进了 `product_item.heat_metrics`（JSON 列），
但在此之前全项目只有采集层与测试在读它，产品层（排序 / 看板 / 报表 / 台账）一处没用——
等于把佣金白采了。本模块是唯一读取点，免得各处重复解析同一份 JSON。

口径（只用各源自己的原始字段，**不做跨源换算，也不猜单位**）：

| 指标 | 淘宝客 `taobao_tbk_upgrade` | 京东联盟 `jd_union_rank` |
|------|-----------------------------|--------------------------|
| 单件佣金（元） | `commission_amount` | `commission` |
| 销量代理 | `annual_vol_num`（年销量，由「6万+」这类文案解析而来） | `comments`（累计评论数） |
| 佣金率 | `commission_rate` **÷ 100** 才是百分比 | `commission_share` 本身就是百分比 |

**佣金率的单位是反算出来的，不是猜的**：2026-10-12 用库里全部商品校验
「`单件佣金 ÷ 价格 × 100` 应等于归一化后的佣金率」——60/60 全部吻合，
最大偏差 0.046 个百分点（来自金额本身四舍五入到分）。
`RATE_DIVISORS` 就是这张换算表；改它之前请重跑同样的校验。

**两个可选排序口径**（`sort_value(by=...)`）：
- `scale`（默认）= 单件佣金 × 销量代理，答「这个款又卖得动、又能赚多少」；
- `rate` = 归一化后的佣金率，答「同样的销售额里，哪家分给我的比例更高」。

**可比性**：两个源的销量代理不是一回事（年销量 vs 累计评论数），
所以 `scale_yuan` 只在**同源组内**可比，跨源混排只做展示。
"""
import json


# 单件佣金（元）：按顺序取第一个有值的，两个源字段名不同
COMMISSION_FIELDS = ("commission_amount", "commission")
# 佣金率：原始值，单位未确证，只做同源比较与展示
RATE_FIELDS = ("commission_share", "commission_rate")
# 佣金率原始值 -> 百分比的除数。按**字段名**分，不按源名，免得源改名就失配。
RATE_DIVISORS = {"commission_share": 1.0,   # 京东：2.0 就是 2%（409×2% = 8.18 对得上）
                 "commission_rate": 100.0}  # 淘客：135 才是 1.35%（4.24 / 314.00 = 1.35%）
# 销量代理：(字段, 口径名)。年销量优先——淘客的 tk_total_sales 是分档值，没有区分度
VOLUME_FIELDS = (("annual_vol_num", "年销量"), ("comments", "累计评论数"))
# 真·销量口径。京东联盟不返回销量，只有累计评论数，乘出来的规模只能算代理估计值，
# 所以必须让调用方知道——不然「5 万评论 × 6.38 = 31.9 万」会被读成「一年赚 31.9 万」。
SALES_BASES = frozenset({"年销量"})


def _as_dict(heat_metrics) -> dict:
    """heat_metrics 是 JSON 列：ORM 查出来是 dict，但**裸 SQL 查出来是 JSON 文本**
    （`mini/build_ledger.py` 就是裸 SQL，2026-10-12 之前台账的佣金列因此全是空的）。
    两种都认；None / 解析失败 / 意外类型（数组等）一律当空，绝不抛异常打断台账生成。
    """
    if isinstance(heat_metrics, dict):
        return heat_metrics
    if isinstance(heat_metrics, (str, bytes, bytearray)):
        try:
            parsed = json.loads(heat_metrics)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _number(value):
    """转 float；None / 空串 / 非数字一律 None（不编造 0：0 与「未知」不是一回事）。"""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def commission_yuan(heat_metrics) -> float | None:
    """单件佣金（元/件）。"""
    metrics = _as_dict(heat_metrics)
    for field in COMMISSION_FIELDS:
        value = _number(metrics.get(field))
        if value is not None:
            return value
    return None


def rate_raw(heat_metrics) -> tuple[str, float] | None:
    """佣金率原始值与来源字段名（原始值原样透出，便于回溯与对账）。"""
    metrics = _as_dict(heat_metrics)
    for field in RATE_FIELDS:
        value = _number(metrics.get(field))
        if value is not None:
            return field, value
    return None


def rate_pct(heat_metrics) -> float | None:
    """佣金率百分比。各源原始值单位不同，按 RATE_DIVISORS 归一。"""
    found = rate_raw(heat_metrics)
    if not found:
        return None
    field, value = found
    return round(value / RATE_DIVISORS.get(field, 1.0), 4)


def volume(heat_metrics) -> tuple[int, str] | None:
    """销量代理与它的口径名（年销量 / 累计评论数）。"""
    metrics = _as_dict(heat_metrics)
    for field, basis in VOLUME_FIELDS:
        value = _number(metrics.get(field))
        if value is not None:
            return int(value), basis
    return None


def _note(commission, vol) -> str:
    """缺失原因的人话说明（调用方直接显示，不用自己拼）。"""
    if commission is None and vol is None:
        return "该源未返回佣金与销量"
    if commission is None:
        return "该源未返回单件佣金"
    if vol is None:
        return "该源未返回销量口径"
    return ""


def metrics(heat_metrics) -> dict:
    """一次性算出选品要用的全部佣金指标；缺什么就是 None，不猜、不补 0。"""
    commission = commission_yuan(heat_metrics)
    rate = rate_raw(heat_metrics)
    vol = volume(heat_metrics)
    scale = commission * vol[0] if commission is not None and vol else None
    return {
        "commission_yuan": round(commission, 4) if commission is not None else None,
        "rate_raw": rate[1] if rate else None,
        "rate_field": rate[0] if rate else None,
        "rate_pct": rate_pct(heat_metrics),
        "volume": vol[0] if vol else None,
        "volume_basis": vol[1] if vol else "",
        "scale_yuan": round(scale, 2) if scale is not None else None,
        "scale_is_proxy": bool(scale is not None and vol and vol[1] not in SALES_BASES),
        "note": _note(commission, vol),
    }


def sort_value(heat_metrics, by: str = "scale") -> tuple[bool, float]:
    """排序键：值大的在前；算不出来的（该源没返回对应字段）一律沉底。

    by="scale"（默认，佣金规模）或 "rate"（佣金率，不需要销量字段也能排）。
    """
    result = metrics(heat_metrics)
    value = result["scale_yuan"] if by == "scale" else result["rate_pct"]
    return (value is None, -(value or 0.0))

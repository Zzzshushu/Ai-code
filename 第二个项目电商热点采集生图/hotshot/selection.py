# -*- coding: utf-8 -*-
"""选品打分：把「这件货值不值得占用产能去推」算成一个可复现的 0-100 分。

`score()` 是纯函数（无 IO、不调模型），`apply()` 是它唯一的落库入口。

**分数不依赖视觉分析**：主因子（佣金规模 + 佣金率）在采集阶段就齐了，所以
`stage_collect` 落完库立刻算一次分——选品结论必须在「下载图片 / 调模型看图」**之前**拿到，
否则就是拿最贵的一步去决定一件本来用佣金就能算清楚的事。分析阶段再调一次 `apply()`，
把卖点因子加进来（`selling_points=None` = 还没分析，该因子剔除、权重摊回其余因子）。

**旧算法（2026-10-12 之前，已废弃）**：`60 + 8 × 卖点数`，封顶 100。
它其实在回答「视觉模型从图里数出了几个卖点」，跟「推这件货能不能赚钱」没有关系；
而且卖点条数本身会随模型每次输出漂移，同一件货重跑一次分数就变。

**新算法**：只用库里已有的确定性字段，四项加权，分项与折扣全部落库
（`product_item.selection_detail`），UI 直接展示「为什么是这个分」：

    选品分 = 100 × Σ(权重 × 因子分) ÷ Σ(权重) × 竞品密度折扣

| 因子 | 权重 | 输入 | 含义 |
|------|------|------|------|
| 佣金规模 | 0.65 | 单件佣金 × 销量代理（元） | 推得动 + 赚得到，主因子 |
| 佣金率   | 0.20 | 归一化佣金率（%）        | 同样的销售额里分给我的比例 |
| 卖点丰富度 | 0.15 | 视觉模型给出的卖点条数    | 保留旧信号但降权：它管「图能不能写好」，不管「值不值得推」|

**为什么取对数**：佣金规模实测跨 5 个数量级（0 ~ 32 万元）、佣金率跨 2 个（0.09% ~ 15%），
线性归一会让极少数头部把其余商品全压成 0 分。所以两个因子都用 log(1+x) 饱和：
规模 100 元记 0 分、10 万元记满分；佣金率 0% 记 0 分、20% 记满分（`SCALE_FLOOR/CEIL`、`RATE_CEIL`）。

**缺数据怎么算**：某因子没有输入（例如某个源不返回佣金、或者这件货还没跑过分析）时，
该因子**从加权里剔除、权重按比例摊回其余因子**——数据缺失不等于货不好，不该直接判 0 分。
被剔除的因子名写进 `missing`，调用方要显示出来，免得用户拿一个只由卖点算出的分数去比佣金。

**竞品密度折扣**（`crowding_factor`，入参是「同价位竞品数」）：同源（平台）、同品类里
**价格在 ±30% 内**的已收录候选越多，整分打折（1 件 → 1.0，10 件 → 0.5，100 件 → 0.33）。
含义是「这条价格带上我们自己的候选池堆了多少对手」，**不是市场份额数据**，
只用来在候选之间做相对取舍：同样是 3% 佣金，一条价格带上堆了 30 件对手的，
不如只有 3 件的值得先做。

**为什么收窄到价格带**：一次采集通常只跑一个品类（`--category 女鞋`），若按整个品类计数，
同一次采集里**每一件**都会拿到同一个折扣——对「同品类里挑最值得做的几件」零区分度，
而这正是选品分要回答的问题。收窄到价格带后，折扣才真正随商品变化。
价格缺失或 ≤0 的候选退回「同源同品类候选总数」口径（信息更粗，但不会因为缺价就免折扣），
`inputs.crowding_basis` 写明这一件用的是哪种口径（`price_band` / `category`）。
跨品类比总分仍然没有意义（价格带不同）。

权重与阈值都是本模块的显式常量，改它们只需改这一处；`VERSION` 会随分数一起落库，
便于以后回看「这条数据是用哪版算式打的分」。

落两个地方：`match_score`（分数本身，供排序与阈值）与 `selection_detail`（分项明细，供 UI）。
明细**没有**塞进 `analysis_detail`：选品分不是视觉分析的子字段——采集完就要有分，
而那时 `analysis_detail` 还是空的。
"""
from bisect import bisect_left, bisect_right
from datetime import date
from math import log10

from sqlalchemy import select

from hotshot import clock, revenue
from hotshot.models import product_item

# 打分版本：写进 selection_detail.version，便于回看历史数据用的是哪版算式。
# 算式或折扣口径一变就 +1；apply() 见到版本不符会重写明细（分数没变也写）。
# v1 = 60 + 8×卖点数（已废弃，无落库版本号）；v2 = 佣金/卖点加权 + 品类口径拥挤度；
# v3 = 拥挤度改按「同价位竞品数」（±30% 价格带），价格缺失退回品类口径。
VERSION = 3

WEIGHTS = {"scale": 0.65, "rate": 0.20, "points": 0.15}
SCALE_FLOOR, SCALE_CEIL = 100.0, 100_000.0   # 元：佣金规模 < 100 记 0 分，≥ 10 万记满分
RATE_CEIL = 20.0                              # %：佣金率 ≥ 20% 记满分
POINTS_FULL = 5                               # 条：5 个卖点记满分（沿用旧算法的上限）
BAND_PCT = 30.0                               # %：同价位价格带，±30% 内的同源同品类候选算「竞品」


def _unit(value, floor, ceil):
    """log(1+x) 饱和归一：<=floor 记 0，>=ceil 记满分，中间线性插值。None 原样透出（=缺数据）。"""
    if value is None:
        return None
    if value <= floor:
        return 0.0
    if value >= ceil:
        return 1.0
    lo, hi = log10(1.0 + floor), log10(1.0 + ceil)
    return (log10(1.0 + value) - lo) / (hi - lo)


def scale_factor(scale_yuan):
    """佣金规模因子（0-1）。None = 该源没返回佣金或销量。"""
    return _unit(scale_yuan, SCALE_FLOOR, SCALE_CEIL)


def rate_factor(rate_pct):
    """佣金率因子（0-1）。None = 该源没返回佣金率。"""
    return _unit(rate_pct, 0.0, RATE_CEIL)


def points_factor(selling_points):
    """卖点丰富度因子（0-1）。None = 还没分析过（缺数据），[] = 分析过但没提炼出卖点（真 0）。"""
    if selling_points is None:
        return None
    return min(1.0, len(selling_points) / POINTS_FULL)


def crowding_factor(count) -> float:
    """竞品密度折扣：同价位竞品数 count → 折扣系数（1 件 → 1.0，10 件 → 0.5，100 件 → 0.33）。"""
    return round(1.0 / (1.0 + log10(max(1, int(count or 1)))), 4)


LABELS = {"scale": "佣金规模", "rate": "佣金率", "points": "卖点丰富度"}


def _note(missing: list, rev: dict) -> str:
    """缺数据的说明（UI / 报告 / 台账直接显示，调用方不用自己拼）。

    要同时回答两件事：**缺什么**、**那这个分是按什么算出来的**——
    只说「缺佣金」会让读者以为分数不可用，只说权重摊回又不知道缺了什么。
    """
    if not missing:
        return ""
    if len(missing) == len(LABELS):
        return "佣金、销量与卖点全缺，无法算分"
    missing_text = "、".join(LABELS[name] for name in LABELS if name in missing)
    used_text = "、".join(LABELS[name] for name in LABELS if name not in missing)
    reason = f"（{rev['note']}）" if rev["note"] else ""
    return (f"缺 {missing_text} 数据{reason}，该因子已剔除、权重摊回其余因子；"
            f"本分只由 {used_text} 算出")


def score(heat_metrics, selling_points=None, crowding=1, category_candidates=None,
          crowding_basis="price_band") -> dict:
    """算选品分。heat_metrics 取 product_item.heat_metrics（口径见 revenue.py）。

    selling_points 传 None 表示「还没分析过」，传 [] 表示「分析过但没提炼出卖点」——
    两者含义不同，别混。crowding 传同价位竞品数（`crowding_counts()` 的 `candidates`），
    category_candidates 传同源同品类候选总数，crowding_basis 标明 crowding 是
    `price_band` 还是退回的 `category` 口径。
    返回的 dict 直接塞进 selection_detail 落库，UI 读它展示打分依据。
    """
    rev = revenue.metrics(heat_metrics)
    factors = {
        "scale": scale_factor(rev["scale_yuan"]),
        "rate": rate_factor(rev["rate_pct"]),
        "points": points_factor(selling_points),
    }
    missing = sorted(name for name, value in factors.items() if value is None)
    total_weight = sum(WEIGHTS[name] for name, value in factors.items() if value is not None)
    weighted = (sum(WEIGHTS[name] * value for name, value in factors.items()
                    if value is not None) / total_weight) if total_weight else 0.0
    crowd = crowding_factor(crowding)
    return {
        "version": VERSION,
        "score": round(min(100.0, 100.0 * weighted * crowd), 2),
        "factors": {name: (None if value is None else round(value, 4))
                    for name, value in factors.items()},
        "weights": dict(WEIGHTS),
        "crowding_factor": crowd,
        "inputs": {
            "scale_yuan": rev["scale_yuan"],
            "rate_pct": rev["rate_pct"],
            "selling_points": None if selling_points is None else len(selling_points),
            "candidates": max(1, int(crowding or 1)),
            "category_candidates": max(1, int(category_candidates or crowding or 1)),
            "crowding_basis": crowding_basis,
        },
        "missing": missing,
        "note": _note(missing, rev),
    }


def _positive(value):
    """价格转 float；None / 非数字 / <=0 一律 None（<=0 是不可用的价格，按缺价处理）。"""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _latest_rows(rows, key_fields: tuple) -> dict:
    """按 key_fields 分组，每组只留最新一行，返回 {key: (order, row)}。

    同一件货跨天重采会新增 product_item 行（唯一键含 collection_date），直接计数会让
    「今天有没有再跑一次采集」改变结果。最新 = collection_date 大者胜，同日再比自增 id。
    """
    latest = {}
    for row in rows:
        key = tuple(row[name] or "" for name in key_fields)
        order = (row["collection_date"] or date.min, row["id"] or 0)
        if key not in latest or order > latest[key][0]:
            latest[key] = (order, row)
    return latest


def crowding_counts(engine) -> dict:
    """每件候选的「同价位竞品数」，喂给 crowding_factor。

    竞品 = 同源（platform）、同品类里**价格在 ±BAND_PCT% 内**的已收录候选数（含自己，最小 1）。
    价格缺失或非正数的候选退回「同源同品类候选总数」——信息更粗，但不会因为缺价就免折扣。

    为什么按价格带而不是整个品类：一次采集通常只跑一个品类（`--category 女鞋`），
    按品类计数会让同一次采集里每一件都拿到同一个折扣，等于对「同品类里挑最值得做的几件」
    零区分度——而这正是选品分要回答的问题（详见模块文档）。

    返回 {(platform, category, origin_id): {"candidates", "category_candidates", "basis"}}，
    basis ∈ {"price_band", "category"}（后者=该件没价格，退回了品类口径）。
    """
    with engine.connect() as conn:
        rows = conn.execute(select(
            product_item.c.id, product_item.c.platform, product_item.c.category,
            product_item.c.origin_id, product_item.c.price,
            product_item.c.collection_date)).mappings().all()
    groups = {}
    latest = _latest_rows(rows, ("platform", "category", "origin_id"))
    for key, (_, row) in latest.items():
        groups.setdefault(key[:2], []).append((key[2], _positive(row["price"])))
    ratio = BAND_PCT / 100.0
    counts = {}
    for group_key, members in groups.items():
        prices = sorted(price for _, price in members if price is not None)
        total = len(members)
        for origin_id, price in members:
            if price is None:
                counts[group_key + (origin_id,)] = {
                    "candidates": total, "category_candidates": total, "basis": "category"}
                continue
            band = (bisect_right(prices, price * (1 + ratio))
                    - bisect_left(prices, price / (1 + ratio)))
            counts[group_key + (origin_id,)] = {
                "candidates": max(1, band), "category_candidates": total, "basis": "price_band"}
    return counts


# 分布直方图的分档上界，最后一档是「≥ 80」
SCORE_BUCKETS = (10, 20, 30, 40, 50, 60, 80)


def _percentile(values, q):
    """线性插值分位数（values 必须已升序）；空列表返回 None。"""
    if not values:
        return None
    if len(values) == 1:
        return round(values[0], 2)
    pos = (len(values) - 1) * q
    low = int(pos)
    high = min(low + 1, len(values) - 1)
    frac = pos - low
    return round(values[low] * (1 - frac) + values[high] * frac, 2)


def distribution(engine, threshold=None, buckets=SCORE_BUCKETS) -> dict:
    """选品分分布 + 阈值预览：让设置页的 `min_match_score` 不再是盲设。

    「阈值设多少合适」只能看实际分布回答。按 (平台, origin_id) 去重取最新一行，
    与原图页列表看到的口径一致（同一件货跨天重采只算一件）。

    给了 threshold 就多算一段「这个阈值会保留几件」——保留数按**全部商品**算：
    分低于阈值、以及还没算过分（`match_score` 为空）的商品都会被生图阶段跳过。
    """
    with engine.connect() as conn:
        rows = conn.execute(select(
            product_item.c.id, product_item.c.platform, product_item.c.origin_id,
            product_item.c.match_score, product_item.c.collection_date)).mappings().all()
    latest = _latest_rows(rows, ("platform", "origin_id"))
    scores = sorted(float(row["match_score"]) for _, row in latest.values()
                    if row["match_score"] is not None)
    histogram = []
    lower = 0.0
    for upper in buckets:
        histogram.append({"low": lower, "high": float(upper),
                          "count": sum(1 for score in scores if lower <= score < upper)})
        lower = float(upper)
    histogram.append({"low": lower, "high": None,
                      "count": sum(1 for score in scores if score >= lower)})
    result = {
        "version": VERSION,
        # 算式常量也一起透出：前端「选品推荐」页要显示算式，硬编码权重迟早跟这里对不上
        "weights": dict(WEIGHTS),
        "band_pct": BAND_PCT,
        "points_full": POINTS_FULL,
        "scale_range": [SCALE_FLOOR, SCALE_CEIL],
        "rate_ceil": RATE_CEIL,
        "total": len(latest),
        "scored": len(scores),
        "unscored": len(latest) - len(scores),
        "min": round(scores[0], 2) if scores else None,
        "p25": _percentile(scores, 0.25),
        "median": _percentile(scores, 0.5),
        "p75": _percentile(scores, 0.75),
        "max": round(scores[-1], 2) if scores else None,
        "mean": round(sum(scores) / len(scores), 2) if scores else None,
        "histogram": histogram,
    }
    if threshold is not None:
        cut = float(threshold)
        kept = len(latest) if cut <= 0 else sum(
            1 for _, row in latest.values()
            if row["match_score"] is not None and float(row["match_score"]) >= cut)
        result["threshold"] = {
            "value": cut, "kept": kept, "total": len(latest),
            "ratio": round(kept / len(latest), 4) if latest else 0.0,
        }
    return result


def apply(engine, product_ids=None) -> dict:
    """按算式重算选品分并落库：不联网、不调模型、不碰图片，纯读库算算写写。

    三种调用场景：
    - `stage_collect` 落完库立刻算（卖点因子还缺，分数由佣金口径决定）；
    - `stage_analyze` 每件算一次（把卖点因子加进来）；
    - 回填 / 迁移：`product_ids=None` 走全表（`POST /api/selection/rescore` 与页面按钮）。

    **分数没变、明细已在库、且明细版本是当前 `VERSION` 的行不写**——否则每轮采集都会把
    `updated_at` 抖一遍。明细缺失（老数据）或版本过期（换过算式 / 折扣口径）的行即使分数没变
    也会补写，所以回填既幂等又能自愈。
    返回 {"scored": 看了几件, "changed": 写了几件}。
    """
    counts = crowding_counts(engine)
    with engine.begin() as conn:
        query = select(product_item.c.id, product_item.c.platform, product_item.c.category,
                       product_item.c.origin_id, product_item.c.heat_metrics,
                       product_item.c.analysis_detail, product_item.c.match_score,
                       product_item.c.selection_detail)
        if product_ids is not None:
            ids = [int(pid) for pid in product_ids]
            if not ids:
                return {"scored": 0, "changed": 0}
            query = query.where(product_item.c.id.in_(tuple(ids)))
        rows = conn.execute(query).mappings().all()
        changed = 0
        for row in rows:
            analysis = row["analysis_detail"] if isinstance(row["analysis_detail"], dict) else {}
            info = counts.get(((row["platform"] or ""), (row["category"] or ""),
                               (row["origin_id"] or ""))) or {}
            pick = score(row["heat_metrics"], analysis.get("selling_points"),
                         crowding=info.get("candidates", 1),
                         category_candidates=info.get("category_candidates"),
                         crowding_basis=info.get("basis", "price_band"))
            detail = row["selection_detail"]
            previous = row["match_score"]
            unchanged = (previous is not None and abs(float(previous) - pick["score"]) < 0.01
                         and isinstance(detail, dict) and detail.get("version") == VERSION)
            if unchanged:
                continue
            conn.execute(product_item.update().where(product_item.c.id == row["id"]).values(
                match_score=pick["score"], selection_detail=pick, updated_at=clock.utcnow()))
            changed += 1
    return {"scored": len(rows), "changed": changed}

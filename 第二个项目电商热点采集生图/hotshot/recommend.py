# -*- coding: utf-8 -*-
"""选品推荐：从库里已有候选里挑出「今天先做哪几件」，并给每一件的入选/落选一个理由。

`selection.py` 回答「这件货值多少分」，本模块回答「那今天到底做哪几件」。差别在**先筛后排**：
分数是个连续量，直接 `ORDER BY match_score DESC LIMIT 10` 会把四类候选顶到前面——
佣金字段缺失的、佣金规模小到主因子记 0 分的、只有评论数当销量的、
以及分析过却一个卖点都没提炼出来的。它们的分数在数学上没错，但拿来决定产能分配是错的：

- 第一类是**数据缺失**（`revenue.metrics().scale_yuan is None`）；
- 第二类是**主因子失效**：规模低于 `selection.SCALE_FLOOR`（¥100）时佣金规模按定义记 0 分，
  剩下的分只由佣金率/卖点撑——那能排「谁佣金率高」，排不了「谁值得占产能」；
- 第三类是**口径不可比**：京东不返回销量，用累计评论数当代理（`scale_is_proxy=True`），
  乘出来的规模跟淘客的年销量不是一个量纲；
- 第四类是**图写不出文案**：`selling_points == []` 只让卖点因子记 0，其余权重摊回佣金口径，
  分数反而可能偏高（`analysis_detail` 为空 = 还没分析过，那是缺数据，不算这一类）。

输出分三段，每段都带人话理由：

- `items`：推荐清单（≤ limit），选品分降序，同分先做佣金率高的；
- `dropped`：过了硬门槛但没进前列的，带与推荐线最后一名的分差 `gap_to_cut`，
  用户想「换下一件」时看这里；
- `excluded`：被硬门槛挡掉的，每条带 reason 代码 + 人话说明（代码表见 `EXCLUDED`）。

**为什么按 (平台, 品类) 分组**：`scale_yuan` 来自两个源，淘宝客是年销量、京东是累计评论数，
量纲不同；品类不同则价格带不同（女鞋 99 元与奢侈品女鞋 3000 元的「同价位竞品」不是一回事）。
跨组比总分没有意义，所以**只在一组内排序**，多组时分别给各组清单。传 `category`+`platform`
收窄到一组时，`items` 会额外给一份扁平清单，供脚本/看板直接用。

**口径与 selection.py 对齐**：同一件货跨天重采只算最新一行（复用 `selection._latest_rows`），
与分布、拥挤度计数看到的是同一批候选，免得三个页面各说各话。
"""
import logging

from sqlalchemy import select

from hotshot import revenue, selection, settings_store
from hotshot.models import product_item

logger = logging.getLogger("hotshot.recommend")

# 硬门槛：命中任何一条就不进推荐清单。挡的不是「分低」，而是「这个分不能拿来挑货」。
EXCLUDED = {
    "unscored": "还没算过选品分（先在原图页点「重算选品分」）",
    "no_commission": "佣金口径缺失：单件佣金或销量代理缺一个，主因子算不出来",
    "scale_too_small": "佣金规模太小，主因子按定义就记 0 分，推它赚不到钱",
    "proxy_volume": "销量按累计评论数估计（该源不返回销量），跟别家不可比",
    "below_floor": "选品分低于门槛",
    "no_selling_points": "分析过但一个卖点都没提炼出来，文案写不出，不值得占产能",
}


def _yuan(value):
    """金额显示：≥1 万走「万」，≥100 走整数，小额保留两位。"""
    if value is None:
        return "-"
    value = float(value)
    if abs(value) >= 10000:
        return f"¥{value / 10000:.2f} 万"
    if abs(value) >= 100:
        return f"¥{value:,.0f}"
    return f"¥{value:.2f}"


def _pct(value):
    return f"{round(float(value) * 100)}%"


def _detail(row):
    """selection_detail 取成 dict（老数据可能没有，也可能被裸 SQL 读成文本）。"""
    value = row.get("selection_detail")
    return value if isinstance(value, dict) else {}


def _floor(engine, min_score):
    """门槛：显式传的 use 它，否则跟生图阶段的跳过阈值保持一致（设置页 min_match_score）。"""
    if min_score is not None:
        try:
            return max(0.0, float(min_score))
        except (TypeError, ValueError):
            return 0.0
    try:
        return max(0.0, float(settings_store.limits(engine).get("min_match_score") or 0.0))
    except Exception as exc:  # noqa: BLE001 - 读配置失败不该让推荐整页挂掉
        logger.warning("读 min_match_score 失败，门槛按 0 处理：%s", exc)
        return 0.0


def _exclude_reason(row, metrics, floor, include_proxy):
    """命中硬门槛就返回 reason 代码，否则 None。顺序即优先级（先说最前面的问题）。"""
    if row["match_score"] is None:
        return "unscored"
    scale = metrics["scale_yuan"]
    if scale is None:
        return "no_commission"
    # 低于 SCALE_FLOOR 的规模在算式里就是 0 分，分只剩佣金率/卖点撑着。
    # 那种分能排「谁佣金率高」，但排不了「谁值得占产能」——推荐清单不能收它。
    if scale < selection.SCALE_FLOOR:
        return "scale_too_small"
    if metrics["scale_is_proxy"] and not include_proxy:
        return "proxy_volume"
    if float(row["match_score"]) < floor:
        return "below_floor"
    analysis = row["analysis_detail"] if isinstance(row["analysis_detail"], dict) else {}
    points = analysis.get("selling_points")
    if isinstance(points, list) and not points:
        return "no_selling_points"
    return None


def _reasons(detail, metrics):
    """入选理由：把 selection_detail 的分项翻成人话，逐条列出「这个分从哪来」。"""
    lines = []
    factors = detail.get("factors") or {}
    inputs = detail.get("inputs") or {}
    if factors.get("scale") is not None:
        lines.append(
            f"佣金规模约 {_yuan(inputs.get('scale_yuan'))}"
            f"（单件 {_yuan(metrics['commission_yuan'])} × {metrics['volume_basis']} {metrics['volume']}）"
            f"，该项得分 {_pct(factors['scale'])}")
    if factors.get("rate") is not None:
        lines.append(f"佣金率 {inputs.get('rate_pct')}%，该项得分 {_pct(factors['rate'])}")
    if factors.get("points") is not None:
        lines.append(f"卖点 {inputs.get('selling_points')} 条，该项得分 {_pct(factors['points'])}")
    elif detail.get("missing"):
        lines.append("还没跑过分析，卖点因子未计入、权重已摊回佣金口径")
    crowd = detail.get("crowding_factor")
    if crowd is not None:
        candidates = inputs.get("candidates") or 1
        if inputs.get("crowding_basis") == "category":
            lines.append(f"该件没记价格，竞品按整个品类 {candidates} 件算，整分 ×{crowd}")
        else:
            lines.append(
                f"同价位（±{selection.BAND_PCT:.0f}%）竞品 {candidates} 件，整分 ×{crowd}")
    return lines


def _warnings(detail, metrics):
    """要提醒但不拦的事：缺数据说明、以及代理口径的规模只能当估计值看。"""
    out = []
    # 只缺卖点这一项时理由里已经写了「还没跑过分析」，别再复述一遍
    if detail.get("note") and (detail.get("missing") or []) != ["points"]:
        out.append(detail["note"])
    if metrics["scale_is_proxy"]:
        out.append("销量按累计评论数估计，佣金规模只是代理值，不能跨源比较")
    return out


def _entry(row, detail, metrics):
    score = float(row["match_score"]) if row["match_score"] is not None else None
    return {
        "product_id": row["id"],
        "title": row["title"],
        "platform": row["platform"],
        "site": row["site"] or "",
        "category": row["category"] or "",
        "price": float(row["price"]) if row["price"] is not None else None,
        "rank": row["rank"],
        "url": row["url"],
        "score": round(score, 2) if score is not None else None,
        "revenue": metrics,
        "reasons": _reasons(detail, metrics),
        "warnings": _warnings(detail, metrics),
        "_metrics": metrics,
    }


def _order_key(entry):
    """组内排序：选品分降序 → 佣金率降序（同样销售额里谁分我更多）→ 佣金规模降序 → id 倒序。"""
    metrics = entry["_metrics"]
    rate = metrics["rate_pct"] if metrics["rate_pct"] is not None else -1.0
    scale = metrics["scale_yuan"] if metrics["scale_yuan"] is not None else -1.0
    return (-(entry["score"] or 0.0), -float(rate), -float(scale), -int(entry["product_id"]))


def _public(entry):
    return {key: value for key, value in entry.items() if not key.startswith("_")}


def recommend(engine, limit=10, category="", platform="", min_score=None,
              include_proxy=False) -> dict:
    """算一份选品推荐。纯读库，不联网、不调模型、不写库。

    limit 是**每组**的推荐件数（不是总数）：分组之后各组各自排序，强行跨组砍到 N 件
    会把「女鞋」和「奢侈品女鞋」混在一个榜里，那正是本模块要避免的错。
    """
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 10
    floor = _floor(engine, min_score)
    with engine.connect() as conn:
        rows = conn.execute(select(
            product_item.c.id, product_item.c.platform, product_item.c.site,
            product_item.c.category, product_item.c.origin_id, product_item.c.title,
            product_item.c.price, product_item.c.rank, product_item.c.url,
            product_item.c.match_score, product_item.c.selection_detail,
            product_item.c.heat_metrics, product_item.c.analysis_detail,
            product_item.c.collection_date)).mappings().all()
    # 同一件货跨天重采只留最新一行：与分布 / 拥挤度计数同一口径
    latest = selection._latest_rows(rows, ("platform", "category", "origin_id"))

    groups = {}
    for _, row in latest.values():
        if category and (row["category"] or "") != category:
            continue
        if platform and (row["platform"] or "") != platform:
            continue
        groups.setdefault((row["platform"] or "", row["category"] or ""), []).append(row)

    out_groups = []
    proxy_dropped = 0
    unscored = 0
    for (plat, cat), members in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        items, excluded = [], []
        for row in members:
            detail = _detail(row)
            metrics = revenue.metrics(row["heat_metrics"])
            entry = _entry(row, detail, metrics)
            reason = _exclude_reason(row, metrics, floor, include_proxy)
            if reason:
                proxy_dropped += 1 if reason == "proxy_volume" else 0
                unscored += 1 if reason == "unscored" else 0
                excluded.append({**_public(entry), "reason": reason,
                                 "reason_label": EXCLUDED[reason]})
            else:
                items.append(entry)
        items.sort(key=_order_key)
        best, rest = items[:limit], items[limit:]
        cut = best[-1]["score"] if best else None
        dropped = []
        for entry in rest:
            dropped.append({**_public(entry),
                            "gap_to_cut": round(cut - entry["score"], 2) if cut else None})
        counts = {}
        for entry in excluded:
            counts[entry["reason"]] = counts.get(entry["reason"], 0) + 1
        out_groups.append({
            "platform": plat,
            "category": cat,
            "candidates": len(members),
            "kept": len(best),
            "items": [_public(entry) for entry in best],
            "dropped": dropped,
            "excluded": excluded,
            "excluded_counts": counts,
        })

    notes = []
    if len(out_groups) > 1:
        notes.append(
            f"库里有 {len(out_groups)} 组候选（平台 × 品类）。跨组比总分没有意义——"
            "各源销量口径不同（年销量 vs 累计评论数），品类不同则价格带不同，"
            "所以分组各自排序。只想推一组就传 category 和 platform。")
    if proxy_dropped:
        notes.append(f"有 {proxy_dropped} 件是评论数代理销量口径，已默认换下；"
                     "要一起看请勾「保留代理口径」。")
    if unscored:
        notes.append(f"有 {unscored} 件还没算过选品分，去原图页点「重算选品分」后再看它们。")
    if floor > 0:
        notes.append(f"门槛：选品分 ≥ {floor}（可用参数 min_score 覆盖）。")
    if not out_groups:
        notes.append("没有符合条件的候选：检查筛选条件，或先跑一轮采集。")

    scoped = len(out_groups) == 1
    return {
        "status": "ok",
        "version": selection.VERSION,
        "limit": limit,
        "scoped": scoped,
        "filters": {"min_score": floor, "include_proxy": bool(include_proxy),
                    "category": category, "platform": platform},
        "excluded_labels": dict(EXCLUDED),
        # 只有一组时给一份扁平清单：脚本 / 看板 / 导出直接用，不用自己遍历 groups
        "items": out_groups[0]["items"] if scoped else [],
        "groups": out_groups,
        "notes": notes,
    }

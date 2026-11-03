# -*- coding: utf-8 -*-
"""品类热度：一个模块里两件事，别混。

一是**热度拐点与时间序列曲线**（基于 product_snapshot，只读、不花钱）：

- 每个商品把「价格 / 评价数 / 排名」按时间排成序列；
- 相邻快照求增量：评价数增量（热度代理）与降价幅度；
- 「升温」判定为两个透明信号之一：评价数上升，或价格下降；
  后续快照越多，这个信号越接近「火起来的时间」。

看板只读这个模块的 curves()，不写库、不调模型。

二是**品类爆款共性**（load / analyze_and_save，要调视觉模型、结果落盘 data/trends/）：
把一组同品类爆款图交给 vlm.analyze_trend() 提炼共性，供生图提示词注入与看板展示。
两条链的调用方都写成 `trend.xxx()`，所以放在同一个模块里。
"""
import json
import logging
import re
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from hotshot import clock, vlm
from hotshot.config import settings
from hotshot.models import product_item, product_snapshot

logger = logging.getLogger("hotshot.trend")

MIN_POINTS = 2     # 至少两轮快照才能算增量

# 位次最小提升幅度才算升温。实测（2026-10-09）：两轮之间 16 个商品只动了 1 位，
# 那是有商品进出 Top100 导致整段位移的榜单抖动，不是单品变热；真信号是 +11 这种。
MIN_RANK_GAIN = 3


def _iso(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    return str(value)


def make_points(snapshot_rows):
    """把某商品按时间排序的快照行变成曲线点，补 delta_sales 与 price_drop。"""
    points = []
    prev = None
    for row in snapshot_rows:
        price = float(row["price"]) if row.get("price") is not None else None
        sales = row.get("sales")
        extra = row.get("extra") or {}
        basis = extra.get("rank_basis") if isinstance(extra, dict) else None
        point = {
            "at": _iso(row.get("snapshot_at")),
            "price": price,
            "sales": sales,
            "rank": row.get("rank"),
            "rank_basis": basis,
            "delta_sales": None,
            "rank_gain": None,
            "price_drop": 0.0,
        }
        if prev is not None:
            if point["sales"] is not None and prev["sales"] is not None:
                point["delta_sales"] = point["sales"] - prev["sales"]
            if point["price"] is not None and prev["price"] is not None:
                point["price_drop"] = round(max(0.0, prev["price"] - point["price"]), 2)
            # 位次前进（数字变小）= 热度上升。
            # 只在两轮排序口径一致时比较：综合序会被广告位/个性化打乱，
            # 跨口径比较位次是纯噪声，不能当升温信号。
            # 口径未知（早期快照没记 rank_basis）时不比位次：宁可不报，也不放假信号
            known_basis = point["rank_basis"] is not None \
                and point["rank_basis"] == prev["rank_basis"]
            if known_basis and point["rank"] is not None and prev["rank"] is not None:
                point["rank_gain"] = prev["rank"] - point["rank"]
        points.append(point)
        prev = point
    return points


def detect_inflections(points):
    """返回 {at, reasons}：第一个升温时间 + 触发原因。

    可观测信号有三个，理由刻意保持可解释：位次前进 / 评价数上升 / 降价（都带数值）。
    页面没有销量数字，所以「销量序位次前进」是「火起来」最可靠的代理。
    """
    fire_at = None
    reasons = []
    for point in points[1:]:
        if point.get("rank_gain") is not None and point["rank_gain"] >= MIN_RANK_GAIN:
            reasons.append(f"位次 ↑{point['rank_gain']}")
            fire_at = fire_at or point["at"]
        if point.get("delta_sales") is not None and point["delta_sales"] > 0:
            reasons.append(f"评价数 +{point['delta_sales']}")
            fire_at = fire_at or point["at"]
        if point.get("price_drop"):
            reasons.append(f"降价 ¥{point['price_drop']:.2f}")
            fire_at = fire_at or point["at"]
    reasons = sorted(set(reasons))
    return {"at": fire_at, "reasons": reasons}


def curves(engine, *, category=None, limit=100):
    """时间序列 + 拐点，给看板用。有升温信号的排前面。"""
    query = (
        select(
            product_item.c.id.label("product_id"),
            product_item.c.title,
            product_item.c.shop,
            product_item.c.url,
            product_snapshot.c.snapshot_at,
            product_snapshot.c.price,
            product_snapshot.c.sales,
            product_snapshot.c.rank,
            product_snapshot.c.extra,
        )
        .select_from(product_snapshot.join(
            product_item, product_snapshot.c.product_id == product_item.c.id))
    )
    if category:
        query = query.where(product_snapshot.c.category == category)
    query = query.order_by(product_item.c.id, product_snapshot.c.snapshot_at)

    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(query).mappings()]
    # snapshot_at 库里是 UTC，曲线上显示本地时间。先换算再交给 make_points，
    # 好让 make_points 保持纯函数（用例直接喂构造好的行）
    for row in rows:
        row["snapshot_at"] = clock.to_local(row["snapshot_at"])

    grouped = {}
    for row in rows:
        pid = row["product_id"]
        entry = grouped.setdefault(pid, {
            "product_id": pid,
            "title": row["title"],
            "shop": row["shop"],
            "url": row["url"],
            "raw": [],
        })
        entry["raw"].append(row)

    items = []
    for entry in grouped.values():
        points = make_points(entry["raw"])
        fire = detect_inflections(points) if len(points) >= MIN_POINTS else {"at": None, "reasons": []}
        latest_dt = entry["raw"][-1]["snapshot_at"]
        items.append({
            "product_id": entry["product_id"],
            "title": entry["title"],
            "shop": entry["shop"],
            "url": entry["url"],
            "points": points,
            "fire": fire,
            "enough": len(points) >= MIN_POINTS,
            "latest_at": points[-1]["at"] if points else None,
            "_latest_dt": latest_dt,
        })

    # 有升温信号的排最前，其余按最近一次快照时间倒序
    items.sort(key=lambda item: (
        item["fire"]["at"] is None,
        -item["_latest_dt"].timestamp() if item.get("_latest_dt") else 0,
    ))
    for item in items:
        item.pop("_latest_dt", None)
    return {
        "category": category,
        "items": items[: int(limit or 100)],
        "total": len(items),
        "fired": sum(1 for item in items if item["fire"]["at"]),
        "min_points": MIN_POINTS,
        "min_rank_gain": MIN_RANK_GAIN,
    }


# ---------------------------------------------------------------- 品类爆款共性

TREND_SUBDIR = "trends"


def trend_path(category: str) -> Path:
    """品类分析结果落盘位置：data/trends/trend_<品类>.json。

    品类名是用户输入，可能带路径分隔符，先换掉非法字符再拼文件名，
    否则「女鞋/凉鞋」这类输入会写到子目录里去。
    """
    safe = re.sub(r'[\\/:*?"<>|]', "_", str(category or "").strip()) or "未命名"
    return settings.data_dir / TREND_SUBDIR / f"trend_{safe}.json"


def load(category: str) -> dict:
    """读已落盘的品类分析；没算过或文件坏了都返回空 dict（调用方按「没有」处理）。"""
    if not category:
        return {}
    path = trend_path(category)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 坏文件不该让管线挂掉，重算即可
        logger.warning("品类分析读取失败（当作没有，下次会重算）：%s（%s）", path, exc)
        return {}
    return data if isinstance(data, dict) else {}


def analyze_and_save(category: str, image_paths, titles=None) -> dict:
    """一组爆款图交给视觉模型提炼共性并落盘，返回结果（失败降级为空结构）。

    只有拿到 summary 才落盘：模型不可用时 analyze_trend 会降级成空结构，
    把空结果写下来会变成「已经分析过」的假象，反而挡住下一轮重试。
    """
    if not category:
        return {}
    result = vlm.analyze_trend(category, image_paths, titles)
    if not result.get("summary"):
        return result
    path = trend_path(category)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - 落盘失败不影响本次结果的使用
        logger.warning("品类分析落盘失败（结果仍返回）：%s（%s）", path, exc)
    return result

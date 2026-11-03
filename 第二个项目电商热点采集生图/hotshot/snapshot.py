# -*- coding: utf-8 -*-
"""热度/价格快照：定时采集 Top N 商品并落 product_snapshot。

- 复用数据源适配器（默认 taobao_union）取「标题 / 图片 / 评价数 / 排名」，可选补价格；
- 每次运行把同一批商品 upsert 进 product_item，并追加一行 product_snapshot（时间序列）；
- 「火起来时间」拐点判定和看板曲线，后续基于 product_snapshot 计算。
"""
import logging

from sqlalchemy import select

from hotshot import clock, selection, settings_store
from hotshot.models import product_item, product_snapshot
from hotshot.sources import DEFAULT_SOURCE, fetch_items, fill_prices

logger = logging.getLogger("hotshot.snapshot")


def _upsert_products(engine, items) -> list[dict]:
    """按 platform+origin_id 去重写 product_item，返回 [{id, item}]（与管线同规则）。"""
    now = clock.utcnow()
    today = clock.now().date()      # collection_date 是本地日期，跟 collected_at 不是一回事
    entries = []
    with engine.begin() as conn:
        for item in items:
            values = {
                "platform": item.platform, "site": item.site, "origin_id": item.origin_id,
                "title": item.title, "price": item.price, "sales": item.sales,
                "shop": item.shop, "category": item.category, "rank": item.rank,
                "rank_type": item.rank_type, "url": item.url,
                "heat_metrics": item.heat_metrics,
                "collection_date": today, "collected_at": now, "updated_at": now,
            }
            existing = conn.execute(
                select(product_item.c.id).where(
                    (product_item.c.platform == item.platform)
                    & (product_item.c.origin_id == item.origin_id)
                )
            ).scalar()
            if existing:
                # 同 pipeline._store_products：补价失败时不能让 None 抹掉已有价格
                patch = {key: value for key, value in values.items()
                         if value is not None and value != ""}
                conn.execute(product_item.update().where(
                    product_item.c.id == existing).values(**patch))
                product_id = existing
            else:
                product_id = conn.execute(product_item.insert().values(
                    **values)).inserted_primary_key[0]
            entries.append({"id": product_id, "item": item})
    # 与主采集同一处理：快照行也是选品候选，落库后立刻算一次选品分
    # （不联网、不调模型；算式见 hotshot/selection.py）
    selection.apply(engine, [entry["id"] for entry in entries])
    return entries


def _write_snapshots(engine, entries, *, source, category, now=None) -> int:
    """为每个商品追加一行快照（同秒重复跳过），返回写入行数。"""
    now = now or clock.utcnow()
    rows = 0
    with engine.begin() as conn:
        for entry in entries:
            product_id = entry["id"]
            item = entry["item"]
            dup = conn.execute(select(product_snapshot.c.id).where(
                (product_snapshot.c.product_id == product_id)
                & (product_snapshot.c.snapshot_at == now)
            )).scalar()
            if dup:
                continue
            extra = dict(item.heat_metrics or {})
            # 位次口径：趋势模块只在两轮 rank_basis 一致时才比较位次（trend.make_points），
            # 而两个在用的联盟源都不写这个字段（历史上只有已下线的苏宁写过）——不在这里补上，
            # 「位次前进」这个最可靠的升温信号永远不会触发。rank_type 就是「位次来自哪个榜单」。
            if item.rank_type:
                extra.setdefault("rank_basis", item.rank_type)
            conn.execute(product_snapshot.insert().values(
                product_id=product_id, snapshot_at=now, price=item.price,
                sales=item.sales, rank=item.rank, category=item.category or category,
                source=source, extra=extra,
            ))
            rows += 1
    return rows


def capture(engine, *, source=DEFAULT_SOURCE, limit=100, category="女鞋", with_price=True,
            sort="sales") -> dict:
    """采集一批商品并落快照。价格补齐失败只告警，评价数/排名照常快照。

    注意（2026-10-12）：`sort` 与 `with_price` 目前都是空转——唯一实现 `fetch(sort=)`
    与 `fill_prices()` 的苏宁适配器已下线，两个联盟源都不支持。传了不报错，只是不生效；
    参数保留是为了将来接入支持排序 / 补价的源时不用改调用方。
    """
    if limit is None or int(limit) <= 0:
        limit = 100
    limit = int(limit)
    category = (category or "女鞋").strip() or "女鞋"

    paused, reason = settings_store.is_paused(engine, source)
    if paused:
        return {"status": "paused", "reason": reason or "数据源已暂停", "rows": 0}

    try:
        items = fetch_items(source, limit=limit, category=category, sort=sort)
        if with_price:
            try:
                fill_prices(source, items, sort=sort)
            except Exception as exc:  # noqa: BLE001 - 价格补齐失败不阻塞快照
                logger.warning("价格补齐失败（本条快照继续落库）：%s", exc)
    except Exception as exc:  # noqa: BLE001
        from hotshot.pipeline import _maybe_pause_on_risk
        if _maybe_pause_on_risk(engine, source, exc):
            return {"status": "paused", "reason": "疑似风控，已自动暂停数据源", "rows": 0}
        raise

    entries = _upsert_products(engine, items)
    written = _write_snapshots(engine, entries, source=source, category=category)
    priced = sum(1 for entry in entries if entry["item"].price is not None)
    return {
        "status": "ok",
        "rows": len(entries),
        "snapshot_rows": written,
        "priced": priced,
        "source": source,
        "category": category,
        "sort": sort,
    }


def recent(engine, *, limit=60, category=None):
    """最近快照明细（按时间倒序），供接口与后续看板曲线使用。"""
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
            product_snapshot.c.category,
        )
        .select_from(product_snapshot.join(
            product_item, product_snapshot.c.product_id == product_item.c.id))
    )
    if category:
        query = query.where(product_snapshot.c.category == category)
    query = query.order_by(product_snapshot.c.snapshot_at.desc(),
                           product_snapshot.c.id.desc()).limit(int(limit or 60))
    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(query).mappings()]
    # snapshot_at 库里是 UTC，页面要显示本地时间
    for row in rows:
        row["snapshot_at"] = clock.to_local(row["snapshot_at"])
    return rows

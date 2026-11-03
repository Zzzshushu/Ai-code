"""素材/仪表盘数据访问。"""
from datetime import date as Date, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from hotpress.models import article, hot_topic, publish_record, source_item
from hotpress.repositories.base import count_table, fetch_all, get_engine

UPSERT_COLUMNS = (
    "title", "url", "author", "heat_metrics", "summary", "topic_tags", "collected_at",
)


def upsert_rows(conn, table, rows):
    """按唯一键 upsert 素材行（MySQL / SQLite 方言自适应）。"""
    if conn.dialect.name == "mysql":
        stmt = mysql_insert(table)
        upd = {k: getattr(stmt.inserted, k) for k in UPSERT_COLUMNS}
        stmt = stmt.on_duplicate_key_update(**upd)
    else:
        stmt = sqlite_insert(table)
        upd = {k: getattr(stmt.excluded, k) for k in UPSERT_COLUMNS}
        stmt = stmt.on_conflict_do_update(
            index_elements=["platform", "origin_id", "collection_date"], set_=upd)
    conn.execute(stmt, rows)


def count_source_items(conn):
    """当前素材总数。"""
    return conn.execute(select(func.count()).select_from(source_item)).scalar()


def list_by_ids(conn, ids):
    """按 id 集合返回素材（保持 id 升序）。"""
    if not ids:
        return []
    rows = conn.execute(
        select(source_item).where(source_item.c.id.in_(tuple(ids))).order_by(source_item.c.id)
    ).mappings().all()
    return [dict(row) for row in rows]


def list_all(conn):
    """返回全部素材（分析筛选用）。"""
    rows = conn.execute(select(source_item)).mappings().all()
    return [dict(row) for row in rows]


def update_analysis_result(conn, item_id, *, domain, confidence, match_score, match_detail):
    """写入素材的分析结果（领域、置信度、匹配分与明细）。"""
    conn.execute(
        source_item.update()
        .where(source_item.c.id == item_id)
        .values(
            domain=domain,
            confidence=confidence,
            match_score=match_score,
            match_detail=match_detail,
            updated_at=datetime.now(),
        )
    )


def dashboard_summary(engine=None):
    """首页概览统计。"""
    engine = engine or get_engine()
    today = Date.today()
    with engine.connect() as conn:
        today_collected = conn.execute(
            select(func.count()).select_from(source_item)
            .where(source_item.c.collection_date == today)
        ).scalar() or 0
        gate_blocked = conn.execute(
            select(func.count()).select_from(article)
            .where(article.c.gate_status == "blocked")
        ).scalar() or 0
    return {
        "material_total": count_table(source_item, engine),
        "topic_total": count_table(hot_topic, engine),
        "article_total": count_table(article, engine),
        "publish_total": count_table(publish_record, engine),
        "today_collected": today_collected,
        "gate_blocked": gate_blocked,
    }


def activity_dates(limit=30, engine=None):
    """按自然日聚合素材与文章数量，返回最近 limit 天。"""
    engine = engine or get_engine()
    material_day = source_item.c.collection_date.label("activity_date")
    article_day = func.date(article.c.created_at).label("activity_date")
    with engine.connect() as conn:
        material_rows = conn.execute(
            select(material_day, func.count().label("count"))
            .group_by(material_day)
        ).all()
        article_rows = conn.execute(
            select(article_day, func.count().label("count"))
            .group_by(article_day)
        ).all()

    counts = {}
    for row in material_rows:
        key = row.activity_date.isoformat() if hasattr(row.activity_date, "isoformat") else str(row.activity_date)
        counts.setdefault(key, {"date": key, "material_count": 0, "article_count": 0})
        counts[key]["material_count"] = int(row.count)
    for row in article_rows:
        key = row.activity_date.isoformat() if hasattr(row.activity_date, "isoformat") else str(row.activity_date)
        counts.setdefault(key, {"date": key, "material_count": 0, "article_count": 0})
        counts[key]["article_count"] = int(row.count)

    items = sorted(counts.values(), key=lambda item: item["date"], reverse=True)[:limit]
    return {"items": items, "total": len(counts)}


def list_materials(platform=None, domain=None, date=None, page=1, size=20, engine=None):
    """素材分页列表（按采集时间倒序、按自然日重排 daily_id）。"""
    engine = engine or get_engine()
    filters = (
        (source_item.c.platform, platform),
        (source_item.c.domain, domain),
        (source_item.c.collection_date, date),
    )
    ranges = ()
    return fetch_all(
        source_item,
        filters,
        page,
        size,
        ranges,
        daily_id_date_expression=source_item.c.collection_date,
        newest_first=False,
        order_by_expressions=(
            source_item.c.collected_at.desc(),
            source_item.c.id.desc(),
        ),
        daily_id_order_by_expressions=(
            source_item.c.collected_at.desc(),
            source_item.c.id.desc(),
        ),
        engine=engine,
    )
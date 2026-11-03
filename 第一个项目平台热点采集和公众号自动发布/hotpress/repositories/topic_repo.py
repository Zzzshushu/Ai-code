"""选题数据访问。"""
from sqlalchemy import select

from hotpress.models import article, hot_topic
from hotpress.repositories.base import fetch_all, get_engine


def list_topics(status=None, page=1, size=20, engine=None):
    """选题分页列表，附带同选题最新文章 id。"""
    engine = engine or get_engine()
    result = fetch_all(hot_topic, ((hot_topic.c.status, status),), page, size, engine=engine)
    topic_ids = [item["id"] for item in result["items"]]
    if topic_ids:
        with engine.connect() as conn:
            article_rows = conn.execute(
                select(article.c.id, article.c.hot_topic_id)
                .where(article.c.hot_topic_id.in_(topic_ids))
                .order_by(article.c.id.desc())
            ).all()
        article_ids = {}
        for article_id, hot_topic_id in article_rows:
            article_ids.setdefault(hot_topic_id, article_id)
        for item in result["items"]:
            article_id = article_ids.get(item["id"])
            if article_id is not None:
                item["article_id"] = article_id
    return result


def get_topic(topic_id, engine=None):
    """按 id 取单个选题，不存在时返回 None。"""
    engine = engine or get_engine()
    with engine.connect() as conn:
        row = conn.execute(
            select(hot_topic).where(hot_topic.c.id == topic_id)
        ).mappings().first()
    return dict(row) if row else None


def update_topic_feedback(topic_id, status, match_detail, engine=None):
    """写入选题状态与反馈明细。"""
    engine = engine or get_engine()
    with engine.begin() as conn:
        conn.execute(
            hot_topic.update().where(hot_topic.c.id == topic_id)
            .values(status=status, match_detail=match_detail)
        )


def list_by_statuses(conn, statuses):
    """按状态集合返回选题。"""
    rows = conn.execute(
        select(hot_topic).where(hot_topic.c.status.in_(tuple(statuses)))
    ).mappings().all()
    return [dict(row) for row in rows]


def get_by_id(conn, topic_id):
    """按 id 取单个选题，不存在时返回 None。"""
    row = conn.execute(
        select(hot_topic).where(hot_topic.c.id == topic_id)
    ).mappings().first()
    return dict(row) if row else None


def update_status(conn, topic_id, status):
    """更新选题状态。"""
    conn.execute(
        hot_topic.update().where(hot_topic.c.id == topic_id).values(status=status)
    )


def list_source_item_ids(conn):
    """返回全部选题的 source_item_ids（分析去重用）。"""
    return list(conn.execute(select(hot_topic.c.source_item_ids)).scalars().all())


def find_id_by_title(conn, title):
    """按标题精确查选题 id（存在返回 id，否则 None）。"""
    return conn.execute(select(hot_topic.c.id).where(hot_topic.c.title == title)).scalar()


def insert_topic(conn, values):
    """插入一条候选选题。"""
    conn.execute(hot_topic.insert().values(**values))


def update_title(conn, topic_id, title):
    """更新选题标题。"""
    conn.execute(hot_topic.update().where(hot_topic.c.id == topic_id).values(title=title))


def list_latest(conn, limit):
    """按 id 倒序取最近 limit 条选题。"""
    rows = conn.execute(
        select(hot_topic).order_by(hot_topic.c.id.desc()).limit(limit)
    ).mappings().all()
    return [dict(row) for row in rows]


def list_titles_since(conn, cutoff):
    """返回 cutoff 之后创建的选题标题（历史去重用）。"""
    rows = conn.execute(
        select(hot_topic.c.title).where(hot_topic.c.created_at >= cutoff)
    ).scalars().all()
    return [title for title in rows if title]
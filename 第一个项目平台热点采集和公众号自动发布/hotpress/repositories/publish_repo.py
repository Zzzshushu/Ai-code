"""发布记录数据访问。"""
from sqlalchemy import select

from hotpress.models import publish_record
from hotpress.repositories.base import fetch_all, get_engine


def list_publishes(page=1, size=20, engine=None):
    """发布记录分页列表。"""
    engine = engine or get_engine()
    return fetch_all(publish_record, (), page, size, engine=engine)


def latest_by_article(conn, article_id):
    """按文章取最新一条发布记录，不存在时返回 None。"""
    row = conn.execute(
        select(publish_record)
        .where(publish_record.c.article_id == article_id)
        .order_by(publish_record.c.id.desc())
        .limit(1)
    ).mappings().first()
    return dict(row) if row else None


def insert_publish_record(conn, values):
    """插入一条发布记录。"""
    conn.execute(publish_record.insert().values(**values))


def update_publish_record(conn, record_id, values):
    """更新指定发布记录字段。"""
    conn.execute(
        publish_record.update().where(publish_record.c.id == record_id).values(**values)
    )
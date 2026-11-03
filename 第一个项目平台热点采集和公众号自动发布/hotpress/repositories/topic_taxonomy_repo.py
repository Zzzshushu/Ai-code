"""选题分类字典数据访问。"""
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from hotpress.models import topic_taxonomy
from hotpress.repositories.base import get_engine


def list_taxonomy(engine=None):
    """全量返回选题分类字典。"""
    engine = engine or get_engine()
    stmt = select(topic_taxonomy).order_by(topic_taxonomy.c.id)
    with engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
    return {"items": [jsonable_encoder(dict(r)) for r in rows], "total": len(rows)}


def list_rows(conn):
    """在已有连接/事务内全量返回选题分类字典（按 id 升序）。"""
    rows = conn.execute(
        select(topic_taxonomy).order_by(topic_taxonomy.c.id)
    ).mappings().all()
    return [dict(row) for row in rows]
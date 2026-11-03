"""文章数据访问。"""
from datetime import date as Date, datetime, time, timedelta

from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select

from hotpress.models import article
from hotpress.repositories.base import fetch_all, get_engine


def day_range(value: Date):
    """把自然日转换为 [start, end) 的 datetime 区间。"""
    start = datetime.combine(value, time.min)
    return start, start + timedelta(days=1)


def list_articles(gate_status=None, date=None, page=1, size=20, engine=None):
    """文章分页列表（按创建时间倒序、按自然日重排 daily_id）。"""
    engine = engine or get_engine()
    ranges = ()
    if date:
        start, end = day_range(date)
        ranges = ((article.c.created_at, start, end),)
    return fetch_all(
        article,
        ((article.c.gate_status, gate_status),),
        page,
        size,
        ranges,
        daily_id_date_expression=func.date(article.c.created_at),
        newest_first=False,
        engine=engine,
    )


def get_article(article_id, engine=None):
    """按 id 取单篇文章（已序列化），不存在时返回 None。"""
    engine = engine or get_engine()
    with engine.connect() as conn:
        row = conn.execute(
            select(article).where(article.c.id == article_id)
        ).mappings().first()
    return jsonable_encoder(dict(row)) if row else None


def latest_by_hot_topic(conn, hot_topic_id):
    """按选题取最新一篇文章，不存在时返回 None。"""
    row = conn.execute(
        select(article)
        .where(article.c.hot_topic_id == hot_topic_id)
        .order_by(article.c.id.desc())
        .limit(1)
    ).mappings().first()
    return dict(row) if row else None


def list_all(conn):
    """按 id 升序返回全部文章。"""
    rows = conn.execute(select(article).order_by(article.c.id)).mappings().all()
    return [dict(row) for row in rows]


def list_by_gate_status(conn, gate_status):
    """按闸门状态返回文章（按 id 升序，保证处理顺序稳定）。"""
    rows = conn.execute(
        select(article).where(article.c.gate_status == gate_status).order_by(article.c.id)
    ).mappings().all()
    return [dict(row) for row in rows]


def list_html_rows(conn):
    """返回文章 id / 标题 / Markdown 正文与当前 HTML（刷新 HTML 用）。"""
    rows = conn.execute(
        select(article.c.id, article.c.title, article.c.content_md, article.c.content_html)
        .order_by(article.c.id)
    ).mappings().all()
    return [dict(row) for row in rows]


def insert_article(conn, values):
    """插入一篇文章。"""
    conn.execute(article.insert().values(**values))


def update_article(conn, article_id, values):
    """更新指定文章字段。"""
    conn.execute(article.update().where(article.c.id == article_id).values(**values))
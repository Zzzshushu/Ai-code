"""熔断状态与告警日志数据访问。"""
from datetime import datetime

from sqlalchemy import func, select

from hotpress.models import alert_log, article, circuit_breaker_state, publish_record
from hotpress.repositories.base import get_engine


def get_circuit_state(name="publish", engine=None):
    """读取熔断状态，缺省视为已闭合（closed）。"""
    engine = engine or get_engine()
    with engine.connect() as conn:
        row = conn.execute(
            select(circuit_breaker_state).where(circuit_breaker_state.c.name == name)
        ).mappings().first()
    if row:
        return dict(row)
    return {"name": name, "status": "closed", "reason": None}


def set_circuit_state(name, status, reason=None, engine=None):
    """写入熔断状态（存在则更新，否则新增）。"""
    engine = engine or get_engine()
    with engine.begin() as conn:
        existing = conn.execute(
            select(circuit_breaker_state.c.id).where(circuit_breaker_state.c.name == name)
        ).scalar()
        if existing:
            conn.execute(
                circuit_breaker_state.update()
                .where(circuit_breaker_state.c.name == name)
                .values(status=status, reason=reason, updated_at=datetime.now())
            )
        else:
            conn.execute(
                circuit_breaker_state.insert().values(
                    name=name, status=status, reason=reason, updated_at=datetime.now()
                )
            )
    return {"name": name, "status": status, "reason": reason}


def insert_alert(channel, level, title, content, status, engine=None):
    """写一条告警日志。"""
    engine = engine or get_engine()
    with engine.begin() as conn:
        conn.execute(
            alert_log.insert().values(
                channel=channel,
                level=level,
                title=title,
                content=content,
                status=status,
            )
        )

def count_gated_articles(conn, statuses, since):
    """按闸门状态统计某时间之后的文章数（熔断自动判断用）。"""
    return conn.execute(
        select(func.count()).select_from(article)
        .where(article.c.gate_status.in_(statuses), article.c.created_at >= since)
    ).scalar() or 0


def recent_publish_results(conn, limit=10):
    """最近 limit 条发布结果（新旧倒序）。"""
    return list(conn.execute(
        select(publish_record.c.result)
        .order_by(publish_record.c.id.desc())
        .limit(limit)
    ).scalars().all())
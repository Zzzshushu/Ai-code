"""Repository 基座：统一 engine 生命周期与通用查询。

分层纪律：本模块只承载数据访问，不依赖 HTTP 上下文（`jsonable_encoder`
是纯 JSON 序列化工具，用于保持响应与原 `api.py` 逐字节一致）。
"""
import threading

from fastapi.encoders import jsonable_encoder
from sqlalchemy import create_engine, func, select

from hotpress.config import settings

_ENGINE = None
_ENGINE_LOCK = threading.Lock()


def get_engine():
    """返回进程内共享的 SQLAlchemy Engine（懒加载单例）。"""
    global _ENGINE
    if _ENGINE is None:
        with _ENGINE_LOCK:
            if _ENGINE is None:
                _ENGINE = create_engine(settings.db_url, future=True)
    return _ENGINE


def fetch_all(
    table,
    filters=(),
    page=1,
    size=20,
    range_filters=(),
    daily_id_date_expression=None,
    newest_first=True,
    order_by_expressions=None,
    daily_id_order_by_expressions=None,
    engine=None,
):
    """分页查询整表，支持等值过滤、区间过滤与按自然日重排行号。"""
    engine = engine or get_engine()
    stmt = select(table)
    count_stmt = select(func.count()).select_from(table)
    for col, val in filters:
        if val is not None and val != "":
            stmt = stmt.where(col == val)
            count_stmt = count_stmt.where(col == val)
    for col, start, end in range_filters:
        stmt = stmt.where(col >= start, col < end)
        count_stmt = count_stmt.where(col >= start, col < end)
    if order_by_expressions:
        order_by = tuple(order_by_expressions)
    else:
        order_by = (table.c.id.desc() if newest_first else table.c.id.asc(),)
    stmt = stmt.order_by(*order_by).offset((page - 1) * size).limit(size)
    with engine.connect() as conn:
        total = conn.execute(count_stmt).scalar() or 0
        rows = conn.execute(stmt).mappings().all()
        if daily_id_date_expression is not None:
            daily_id_order_by = daily_id_order_by_expressions or (table.c.id,)
            daily_id = func.row_number().over(
                partition_by=daily_id_date_expression,
                order_by=daily_id_order_by,
            ).label("daily_id")
            daily_rows = conn.execute(
                select(table.c.id, daily_id)
            ).all()
            daily_ids = {row.id: row.daily_id for row in daily_rows}
        else:
            daily_ids = {}

    items = []
    for row in rows:
        item = dict(row)
        if daily_ids:
            item["daily_id"] = daily_ids.get(item["id"])
        items.append(jsonable_encoder(item))
    return {"items": items, "total": total}


def count_table(table, engine=None):
    """统计整表行数。"""
    engine = engine or get_engine()
    with engine.connect() as conn:
        return conn.execute(select(func.count()).select_from(table)).scalar() or 0
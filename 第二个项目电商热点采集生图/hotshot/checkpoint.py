"""断点续跑：每个阶段跑完把上下文快照落库，中断后可从断点继续。

存的是阶段级断点（不是节点级）：生图阶段很贵，重跑时缓存命中会直接复用，
因此「从上一个跑完的阶段之后继续」既安全又省事。

ctx 里有 dataclass（NormalizedProduct）、datetime/Decimal（DB 行）等不可 JSON 化的值，
落库前统一转成 JSON 安全类型，恢复时把 products[].item 还原成 NormalizedProduct，
这样 stage_* 里的 `entry["item"].title` 之类属性访问在续跑时依然可用。
"""
import dataclasses
import logging
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import select

from hotshot import clock
from hotshot.models import pipeline_checkpoint
from hotshot.sources import NormalizedProduct

logger = logging.getLogger("hotshot.checkpoint")

STATE_KEYS = ("products", "images", "assets", "analysis", "trend", "errors")
_MAPPING_KEYS = ("analysis", "trend", "errors")


def _jsonable(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if dataclasses.is_dataclass(value):
        return _jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    return str(value)


def snapshot(ctx: dict) -> dict:
    return {key: _jsonable(ctx.get(key) if ctx.get(key) is not None else ({} if key in _MAPPING_KEYS else []))
            for key in STATE_KEYS}


def restore(row: dict) -> dict:
    """把检查点行还原成可继续执行的 ctx。"""
    state = dict(row.get("state") or {})
    for key in STATE_KEYS:
        state.setdefault(key, {} if key in _MAPPING_KEYS else [])
    known = {field.name for field in dataclasses.fields(NormalizedProduct)}
    for entry in state.get("products") or []:
        item = entry.get("item")
        if isinstance(item, dict):
            entry["item"] = NormalizedProduct(**{k: v for k, v in item.items() if k in known})
    state["trace_id"] = row.get("trace_id") or state.get("trace_id")
    return state


def save(engine, ctx: dict, stage: str, *, status: str = "running", params: dict | None = None) -> int | None:
    """按 trace_id upsert 检查点；返回检查点 id。"""
    trace_id = ctx.get("trace_id")
    if not trace_id:
        return None
    values = {
        "stage": stage,
        "status": status,
        "state": snapshot(ctx),
        "params": _jsonable(params if params is not None else (ctx.get("params") or {})),
        "updated_at": clock.utcnow(),
    }
    with engine.begin() as conn:
        existing = conn.execute(
            select(pipeline_checkpoint.c.id).where(pipeline_checkpoint.c.trace_id == trace_id)
        ).scalar()
        if existing:
            conn.execute(pipeline_checkpoint.update().where(
                pipeline_checkpoint.c.id == existing).values(**values))
            return existing
        return conn.execute(pipeline_checkpoint.insert().values(
            trace_id=trace_id, **values)).inserted_primary_key[0]


def load(engine, trace_id: str | None = None) -> dict | None:
    """读检查点；trace_id 为空时取最近一个「未跑完」的。"""
    stmt = select(pipeline_checkpoint)
    if trace_id:
        stmt = stmt.where(pipeline_checkpoint.c.trace_id == trace_id)
    else:
        stmt = stmt.where(pipeline_checkpoint.c.status != "done")
    stmt = stmt.order_by(pipeline_checkpoint.c.id.desc()).limit(1)
    with engine.connect() as conn:
        row = conn.execute(stmt).mappings().first()
    return dict(row) if row else None


def latest_resumable(engine) -> dict | None:
    """最近一个「还值得续跑」的断点：只有 status=running 才算。

    之前首页拿的是「最新一条断点」（不看状态），于是一堆昨天遗留的 running 断点
    一直在首页挂着「断点续跑」按钮——点一下就会从旧断点继续跑后面的 analyze/trend/
    **genimage**（真花钱）。所以这里收紧成只认 running，陈旧断点会被显式 abandon。
    """
    with engine.connect() as conn:
        row = conn.execute(
            select(pipeline_checkpoint)
            .where(pipeline_checkpoint.c.status == "running")
            .order_by(pipeline_checkpoint.c.id.desc()).limit(1)).mappings().first()
    return dict(row) if row else None


def abandon(engine, *, keep_running: str | None = None) -> list[str]:
    """把陈旧的 running 断点标成 abandoned（不可续跑）。返回被标记的 trace_id。"""
    stmt = select(pipeline_checkpoint.c.trace_id).where(
        pipeline_checkpoint.c.status == "running")
    if keep_running:
        stmt = stmt.where(pipeline_checkpoint.c.trace_id != keep_running)
    with engine.begin() as conn:
        traces = [row[0] for row in conn.execute(stmt)]
        if traces:
            conn.execute(pipeline_checkpoint.update().where(
                pipeline_checkpoint.c.trace_id.in_(tuple(traces))
            ).values(status="abandoned", updated_at=clock.utcnow()))
    return traces


def list_checkpoints(engine, limit: int = 10) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(pipeline_checkpoint).order_by(pipeline_checkpoint.c.id.desc()).limit(limit)
        ).mappings().all()
    return [{
        "trace_id": row["trace_id"],
        "stage": row["stage"],
        "status": row["status"],
        "updated_at": clock.local_iso(row["updated_at"]),
    } for row in rows]

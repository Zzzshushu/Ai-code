# -*- coding: utf-8 -*-
"""定时任务：按「固定间隔」或「每天定点」自动跑管线（方案 17.4-5）。

不引入 APScheduler/Redis 等额外依赖：任务与下次执行时间都记在 SQLite 的
schedule_job 表里，由 API 进程内的一个后台线程轮询到点执行。

调度规则（可叠加，取最近的一次）：
    every_minutes  距上次执行 N 分钟后跑一次（服务停机期间错过的会在启动后补跑）
    daily_at       "09:30,18:30" 每天这些时刻各跑一次
next_run_at 在每次执行/跳过/改配置后重算，页面直接显示「下次执行」。

时间口径：`daily_at` 说的是**本地时间**，所以这个模块内部一律按本地时间算；
库里的时间列统一存 UTC（见 hotshot/clock.py），只在读写库的两个边界换算。
"""
import logging
from datetime import datetime, timedelta

from sqlalchemy import select

from hotshot import clock
from hotshot.models import schedule_job
from hotshot.sources import DEFAULT_SOURCE, REGISTRY

logger = logging.getLogger("hotshot.scheduler")

MIN_INTERVAL_MINUTES = 5
SKIP_RETRY_MINUTES = 5      # 已有任务在跑时，顺延多久再试

# 允许写进 params 的管线参数（避免页面塞进任意字段）
PARAM_KEYS = ("source", "limit", "category", "scenes", "style_desc", "creative", "brief",
              "auto_scene", "use_cache", "variants", "clean_text", "reclean", "gate", "model",
              "with_price", "sort")

# 任务动作：pipeline 跑完整管线；snapshot 只做热度/价格快照（不分析、不生图）
ACTIONS = ("pipeline", "snapshot")

# 首次启动时若无任何快照任务，自动创建一个默认每日快照（10:00 / 22:00 女鞋 Top100）
DEFAULT_SNAPSHOT_JOB = {
    "name": "每日热度快照（女鞋 Top100）",
    "action": "snapshot",
    "every_minutes": 0,
    "daily_at": "10:00,22:00",
    "params": {"source": DEFAULT_SOURCE, "limit": 100, "category": "女鞋", "with_price": True,
               "sort": "sales"},
}


def retired_source(params) -> str:
    """任务参数里指向「已下线 / 不存在的数据源」时返回它，正常返回空串。

    背景：2026-10-10 苏宁移出注册表之后，库里留着一批 `params.source="suning"` 的停用任务。
    停着时无害，可一旦被启用就会按排期反复失败（错误还埋在 last_error 里，容易被忽略）。
    所以这里只做一件事：**不允许把任务启用到一个已下线的源上**。
    """
    source = (params or {}).get("source")
    if source and source not in REGISTRY:
        return str(source)
    return ""


def check_source(params) -> None:
    """启用前的数据源校验。停用的任务允许留着老参数——改名字 / 停用不该被它卡住。"""
    bad = retired_source(params)
    if bad:
        raise ValueError(
            f"数据源 {bad} 已下线或不存在（现在可选：{'/'.join(REGISTRY)}）；"
            "请先改成本轮在用的源再启用")


def _as_datetime(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


# 库里存 UTC 的时间列；进出这个模块都要换成本地
_TIME_FIELDS = ("created_at", "last_run_at", "next_run_at", "updated_at")


def _row_local(row: dict) -> dict:
    """读库边界：UTC -> 本地，供 compute_next 与页面显示。"""
    return {key: (clock.to_local(value) if key in _TIME_FIELDS else value)
            for key, value in row.items()}


def parse_daily(text):
    """解析 "09:30,18:30" -> [(9,30),(18,30)]；非法项直接忽略。"""
    result = []
    for chunk in str(text or "").replace("，", ",").split(","):
        chunk = chunk.strip()
        if not chunk or ":" not in chunk:
            continue
        hour, _, minute = chunk.partition(":")
        try:
            h, m = int(hour), int(minute)
        except ValueError:
            continue
        if 0 <= h <= 23 and 0 <= m <= 59:
            result.append((h, m))
    return result


def compute_next(job, now=None):
    """按任务配置算下一次执行时间（本地时间口径）；未配置任何触发方式时返回 None。"""
    now = now or clock.now()
    last = _as_datetime(job.get("last_run_at")) or _as_datetime(job.get("created_at")) or now
    candidates = []
    try:
        every = int(job.get("every_minutes") or 0)
    except (TypeError, ValueError):
        every = 0
    if every > 0:
        candidates.append(last + timedelta(minutes=every))
    for hour, minute in parse_daily(job.get("daily_at")):
        candidate = last.replace(hour=hour, minute=minute, second=0, microsecond=0)
        while candidate <= last:
            candidate += timedelta(days=1)
        candidates.append(candidate)
    return min(candidates) if candidates else None


def list_jobs(engine):
    with engine.connect() as conn:
        return [_row_local(dict(row)) for row in conn.execute(
            select(schedule_job).order_by(schedule_job.c.id)).mappings()]


def get_job(engine, job_id):
    with engine.connect() as conn:
        row = conn.execute(select(schedule_job).where(
            schedule_job.c.id == job_id)).mappings().first()
    return _row_local(dict(row)) if row else None


def _clean_params(params):
    if not isinstance(params, dict):
        return {}
    return {key: params[key] for key in PARAM_KEYS if key in params and params[key] is not None}


def create_job(engine, *, name, every_minutes=60, daily_at="", params=None, enabled=True,
               action="pipeline"):
    name = (name or "").strip()
    if not name:
        raise ValueError("任务名不能为空")
    action = (action or "pipeline").strip()
    if action not in ACTIONS:
        raise ValueError("任务类型必须是 %s 之一" % "/".join(ACTIONS))
    now = clock.now()
    job = {"name": name, "action": action, "every_minutes": int(every_minutes or 0),
           "daily_at": (daily_at or "").strip(), "created_at": now}
    if job["every_minutes"] <= 0 and not parse_daily(job["daily_at"]):
        raise ValueError("至少要设置一种触发方式：间隔分钟数 或 每天定点时间")
    if 0 < job["every_minutes"] < MIN_INTERVAL_MINUTES:
        raise ValueError("间隔不能小于 %d 分钟" % MIN_INTERVAL_MINUTES)
    job["params"] = _clean_params(params)
    if enabled:
        check_source(job["params"])
    with engine.begin() as conn:
        if conn.execute(select(schedule_job.c.id).where(schedule_job.c.name == name)).scalar():
            raise ValueError("任务名已存在：%s" % name)
        # compute_next 吃的是本地时间，落库前统一换算：created_at / next_run_at 是算出来的，
        # updated_at 是「这一刻」，直接取 UTC
        values = dict(job)
        values.update(enabled=1 if enabled else 0, created_at=clock.to_utc(now),
                      next_run_at=clock.to_utc(compute_next(job, now)),
                      updated_at=clock.utcnow())
        return conn.execute(schedule_job.insert().values(
            **values)).inserted_primary_key[0]


_EDITABLE = ("name", "every_minutes", "daily_at", "enabled", "action")


def update_job(engine, job_id, **fields):
    current = get_job(engine, job_id)
    if not current:
        return False
    values = {key: fields[key] for key in _EDITABLE if fields.get(key) is not None}
    if "name" in values:
        values["name"] = str(values["name"]).strip()
        if not values["name"]:
            raise ValueError("任务名不能为空")
    if "enabled" in values:
        values["enabled"] = 1 if values["enabled"] else 0
    if "action" in values:
        values["action"] = str(values["action"]).strip()
        if values["action"] not in ACTIONS:
            raise ValueError("任务类型必须是 %s 之一" % "/".join(ACTIONS))
    if "every_minutes" in values:
        values["every_minutes"] = int(values["every_minutes"])
    if "daily_at" in values:
        values["daily_at"] = str(values["daily_at"]).strip()
    if fields.get("params") is not None:
        values["params"] = _clean_params(fields["params"])
    merged = dict(current)
    merged.update(values)
    if merged.get("enabled") and not int(merged.get("every_minutes") or 0) \
            and not parse_daily(merged.get("daily_at")):
        raise ValueError("至少要设置一种触发方式：间隔分钟数 或 每天定点时间")
    if 0 < int(merged.get("every_minutes") or 0) < MIN_INTERVAL_MINUTES:
        raise ValueError("间隔不能小于 %d 分钟" % MIN_INTERVAL_MINUTES)
    if merged.get("enabled"):
        check_source(merged.get("params") or {})
    values["next_run_at"] = clock.to_utc(compute_next(merged))
    values["updated_at"] = clock.utcnow()
    with engine.begin() as conn:
        if "name" in values:
            dup = conn.execute(select(schedule_job.c.id).where(
                (schedule_job.c.name == values["name"])
                & (schedule_job.c.id != job_id))).scalar()
            if dup:
                raise ValueError("任务名已存在：%s" % values["name"])
        conn.execute(schedule_job.update().where(
            schedule_job.c.id == job_id).values(**values))
    return True


def delete_job(engine, job_id):
    with engine.begin() as conn:
        return bool(conn.execute(schedule_job.delete().where(
            schedule_job.c.id == job_id)).rowcount)


def due_jobs(engine, now=None):
    """到点且启用的任务（`now` 按本地时间给）；顺带把从未算过 next_run_at 的任务补上。"""
    now = now or clock.now()
    for job in list_jobs(engine):
        if job.get("enabled") and not _as_datetime(job.get("next_run_at")):
            update_job(engine, job["id"])
    with engine.connect() as conn:
        rows = conn.execute(select(schedule_job).where(
            (schedule_job.c.enabled == 1)
            & (schedule_job.c.next_run_at.is_not(None))
            & (schedule_job.c.next_run_at <= clock.to_utc(now))).order_by(
                schedule_job.c.id)).mappings()
        return [_row_local(dict(row)) for row in rows]


def record_run(engine, job_id, *, trace_id="", status="ok", error="", summary="", when=None):
    """记录一次执行结果并推进 next_run_at。`when` 是本次执行的**本地**时间。"""
    when = when or clock.now()
    job = get_job(engine, job_id) or {}
    job["last_run_at"] = when
    with engine.begin() as conn:
        conn.execute(schedule_job.update().where(schedule_job.c.id == job_id).values(
            last_run_at=clock.to_utc(when), last_trace_id=trace_id or None, last_status=status[:32],
            last_error=(error or "")[:255] or None,
            last_summary=(summary or "")[:255] or None,
            next_run_at=clock.to_utc(compute_next(job, when)), updated_at=clock.utcnow()))


def record_skip(engine, job_id, reason, when=None):
    """本轮没跑（比如已有任务在跑）：记状态并顺延几分钟再试。"""
    when = when or clock.now()
    with engine.begin() as conn:
        conn.execute(schedule_job.update().where(schedule_job.c.id == job_id).values(
            last_status="skipped", last_error=reason[:255],
            next_run_at=clock.to_utc(when + timedelta(minutes=SKIP_RETRY_MINUTES)),
            updated_at=clock.utcnow()))


def ensure_default_snapshot_job(engine) -> int | None:
    """首次启动时建一个默认每日快照任务；已有任意快照任务则跳过，返回已建 job_id。

    判据是**动作**而不是任务名：按名字判断的话，用户自己建的快照任务挡不住这个默认任务
    （启动时会多出一个重复任务，两个都去采女鞋），而用户把默认任务改名或删掉，
    下次启动又会被重新建出来——两种结果都跟「别重复建」这个目的相反。
    """
    with engine.connect() as conn:
        exists = conn.execute(select(schedule_job.c.id).where(
            schedule_job.c.action == "snapshot")).scalar()
    if exists:
        return None
    return create_job(
        engine,
        name=DEFAULT_SNAPSHOT_JOB["name"],
        action=DEFAULT_SNAPSHOT_JOB["action"],
        every_minutes=DEFAULT_SNAPSHOT_JOB["every_minutes"],
        daily_at=DEFAULT_SNAPSHOT_JOB["daily_at"],
        params=DEFAULT_SNAPSHOT_JOB["params"],
    )

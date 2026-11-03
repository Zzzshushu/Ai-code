"""成本熔断与告警（对应方案第 11 节「成本、限流与合规控制」）。

三件事：
1. 每日额度：统计 `generated_asset` 当天「计费」产物（`status != 'failed'` 且 `cost > 0`）
   的张数与金额，超过 `image_daily_limit` / `image_daily_cost_limit` 就拒绝继续生图。
2. 熔断：生图连续失败到阈值（默认 3）打开断路器，暂停生图；余额不足（HTTP 402）
   立即熔断，人工重置前不再调用模型。
3. 告警：超限 / 熔断写 `alert_log`，同一 kind+message 在 10 分钟内只记一条，避免刷屏。

口径说明：统计来自本地库，作用是「自我刹车」，不等于厂商账单；
缓存命中不花钱，计费列写 0，因此既不占额度也不计成本。
SQLite 的 `CURRENT_TIMESTAMP` 存的是 UTC，所以「当天」要按本地时区换算成 UTC 再比较。
"""
import logging
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select

from hotshot import pricing
from hotshot import clock
from hotshot import settings_store
from hotshot.config import settings
from hotshot.models import alert_log, circuit_breaker, generated_asset

logger = logging.getLogger("hotshot.guard")

IMAGE_BREAKER = "imagegen"
ALERT_DEDUPE_MINUTES = 10

_QUOTA_MARKERS = ("402", "余额", "欠费", "quota", "insufficient", "balance")
_TRANSIENT_MARKERS = ("timeout", "timed out", "connection", "ssl", "500", "502", "503", "504", "429", "too many")


def _utcnow() -> datetime:
    """写库统一用 clock.utcnow()；这里保留旧名字给既有调用点。"""
    return clock.utcnow()


def utc_offset() -> timedelta:
    """本地时间相对 UTC 的偏移（东八区为 +8h）。"""
    return clock.offset()


def to_local(value: datetime | None) -> datetime | None:
    return clock.to_local(value)


def local_iso(value: datetime | None) -> str | None:
    """库里 UTC -> 展示用的本地时间串（统一收口到 clock.local_iso）。"""
    return clock.local_iso(value)


def day_window(day: date | None = None) -> tuple[datetime, datetime]:
    """本地「当天」对应的 UTC 左闭右开区间。"""
    start_local = datetime.combine(day or date.today(), time.min)
    start = start_local - utc_offset()
    return start, start + timedelta(days=1)


def classify_error(error: str) -> str:
    """把生图错误分成 quota（余额/额度，立刻熔断）/ transient（可重试）/ other。"""
    text = (error or "").lower()
    if any(marker in text for marker in _QUOTA_MARKERS):
        return "quota"
    if any(marker in text for marker in _TRANSIENT_MARKERS):
        return "transient"
    return "other"


# ---------------------------------------------------------------- 用量与预算

def daily_usage(engine, day: date | None = None) -> dict:
    """当天已计费的生图张数与金额（不含失败与缓存命中）。"""
    start, end = day_window(day)
    limits = settings_store.limits(engine)
    with engine.connect() as conn:
        count, cost = conn.execute(
            select(func.count(), func.coalesce(func.sum(generated_asset.c.cost), 0)).where(
                generated_asset.c.created_at >= start,
                generated_asset.c.created_at < end,
                generated_asset.c.status != "failed",
                generated_asset.c.cost > 0,
            )
        ).one()
    return {
        "day": (day or date.today()).isoformat(),
        "count": int(count or 0),
        "cost": round(float(cost or 0), 4),
        "limit_count": limits["daily_limit"],
        "limit_cost": limits["daily_cost_limit"],
    }


def budget_check(engine, planned: int = 1, model: str | None = None,
                 day: date | None = None) -> dict:
    """检查「再出 planned 张」是否超当日额度；planned=0 时只报当前用量。"""
    usage = daily_usage(engine, day)
    limit_count = usage["limit_count"]
    limit_cost = usage["limit_cost"]
    planned = max(0, planned)
    unit = pricing.image_price(model or "") if model else 0.0
    projected_count = usage["count"] + planned
    projected_cost = usage["cost"] + unit * planned
    reasons: list[str] = []
    if limit_count and projected_count > limit_count:
        reasons.append(f"今日生图 {usage['count']} 张，上限 {limit_count} 张")
    if limit_cost and projected_cost > limit_cost:
        reasons.append(
            f"今日生图 ¥{usage['cost']:.2f}，预计 ¥{projected_cost:.2f} "
            f"超过上限 ¥{limit_cost:.2f}"
        )
    return {
        "allowed": not reasons,
        "reason": "；".join(reasons),
        "planned": planned,
        "projected_count": projected_count,
        "projected_cost": round(projected_cost, 4),
        **usage,
    }


# ---------------------------------------------------------------- 告警

def alert(engine, kind: str, message: str, *, level: str = "warning", payload=None,
          dedupe_minutes: int = ALERT_DEDUPE_MINUTES) -> int | None:
    """写一条告警；同 kind+message 在去重窗口内已存在则跳过。返回告警 id 或 None。"""
    with engine.begin() as conn:
        if dedupe_minutes > 0:
            since = _utcnow() - timedelta(minutes=dedupe_minutes)
            duplicated = conn.execute(
                select(alert_log.c.id).where(
                    alert_log.c.kind == kind,
                    alert_log.c.message == message,
                    alert_log.c.created_at >= since,
                ).limit(1)
            ).scalar()
            if duplicated:
                return None
        return conn.execute(alert_log.insert().values(
            kind=kind, level=level, message=message[:500], payload=payload, acknowledged=0,
        )).inserted_primary_key[0]


def list_alerts(engine, limit: int = 30, only_unacknowledged: bool = False) -> list[dict]:
    stmt = select(alert_log)
    if only_unacknowledged:
        stmt = stmt.where(alert_log.c.acknowledged == 0)
    stmt = stmt.order_by(alert_log.c.id.desc()).limit(limit)
    with engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
    return [{
        "id": row["id"],
        "kind": row["kind"],
        "level": row["level"],
        "message": row["message"],
        "payload": row["payload"],
        "acknowledged": bool(row["acknowledged"]),
        "created_at": local_iso(row["created_at"]),
    } for row in rows]


def acknowledge(engine, alert_id: int) -> bool:
    with engine.begin() as conn:
        result = conn.execute(
            alert_log.update().where(alert_log.c.id == alert_id).values(acknowledged=1)
        )
    return bool(result.rowcount)


def unacknowledged_count(engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(
            select(func.count()).select_from(alert_log).where(alert_log.c.acknowledged == 0)
        ).scalar() or 0)


# ---------------------------------------------------------------- 熔断

def _breaker_row(conn, name: str):
    return conn.execute(select(circuit_breaker).where(circuit_breaker.c.name == name)).mappings().first()


def _breaker_out(row, name: str) -> dict:
    if not row:
        return {"name": name, "state": "closed", "failures": 0, "reason": None,
                "opened_at": None, "opened_at_local": None}
    opened = row["opened_at"]
    return {
        "name": row["name"],
        "state": row["state"] or "closed",
        "failures": int(row["failures"] or 0),
        "reason": row["reason"],
        "opened_at": opened.isoformat(sep=" ", timespec="seconds") if opened else None,
        "opened_at_local": local_iso(opened),
    }


def breaker_state(engine, name: str = IMAGE_BREAKER) -> dict:
    with engine.connect() as conn:
        return _breaker_out(_breaker_row(conn, name), name)


def is_open(engine, name: str = IMAGE_BREAKER) -> bool:
    return breaker_state(engine, name)["state"] == "open"


def _open(conn, name: str, reason: str) -> None:
    now = _utcnow()
    row = _breaker_row(conn, name)
    if row is None:
        conn.execute(circuit_breaker.insert().values(
            name=name, state="open", failures=max(1, int(settings.image_breaker_threshold)),
            reason=reason[:255], opened_at=now, updated_at=now))
    else:
        conn.execute(circuit_breaker.update().where(circuit_breaker.c.name == name).values(
            state="open", reason=reason[:255], opened_at=now, updated_at=now))


def open_breaker(engine, reason: str, name: str = IMAGE_BREAKER) -> bool:
    """打开断路器（幂等）；返回是否本次新打开。"""
    if is_open(engine, name):
        return False
    with engine.begin() as conn:
        _open(conn, name, reason)
    alert(engine, "breaker", f"生图熔断已打开：{reason}", level="error",
          payload={"breaker": name, "reason": reason})
    return True


def record_failure(engine, error: str, name: str = IMAGE_BREAKER,
                   threshold: int | None = None) -> dict:
    """记一次生图失败；余额问题或连续失败到阈值即熔断。"""
    threshold = threshold or settings_store.limits(engine).get("breaker_threshold") \
        or settings.image_breaker_threshold
    quota = classify_error(error) == "quota"
    reason = (f"余额/额度问题：{error}" if quota
              else f"连续 {threshold} 次生图失败：{error}")
    now = _utcnow()
    with engine.begin() as conn:
        row = _breaker_row(conn, name)
        failures = int(row["failures"] or 0) + 1 if row else 1
        if row is None:
            conn.execute(circuit_breaker.insert().values(
                name=name, state="closed", failures=failures, updated_at=now))
        else:
            conn.execute(circuit_breaker.update().where(circuit_breaker.c.name == name).values(
                failures=failures, updated_at=now))
        should_open = quota or (threshold > 0 and failures >= threshold)
        if should_open:
            _open(conn, name, reason)
    if should_open:
        alert(engine, "breaker", f"生图熔断已打开：{reason}", level="error",
              payload={"breaker": name, "failures": failures, "error": error[:200]})
    return {"failures": failures, "opened": should_open}


def record_success(engine, name: str = IMAGE_BREAKER) -> None:
    """生图成功：清零连续失败计数（不自动关闭已熔断的断路器）。"""
    with engine.begin() as conn:
        conn.execute(circuit_breaker.update().where(
            circuit_breaker.c.name == name, circuit_breaker.c.state == "closed"
        ).values(failures=0, updated_at=_utcnow()))


def reset_breaker(engine, name: str = IMAGE_BREAKER) -> dict:
    """人工重置：关闭断路器并清零计数。"""
    now = _utcnow()
    with engine.begin() as conn:
        if _breaker_row(conn, name) is None:
            conn.execute(circuit_breaker.insert().values(
                name=name, state="closed", failures=0, updated_at=now))
        else:
            conn.execute(circuit_breaker.update().where(circuit_breaker.c.name == name).values(
                state="closed", failures=0, reason=None, opened_at=None, updated_at=now))
    return breaker_state(engine, name)

"""时间口径：**库里一律 UTC，人看的和「每天 10:00」这类业务规则用本地时间**。

- `utcnow()`：naive UTC，写库用。和 models 里 `server_default=func.now()` 同口径。
- `now()`：进程本地时间。只用于展示、文件名、以及「每天 10:00 / 22:00」这类本地语义。
- `offset()`：本地相对 UTC 的偏移（东八区 +8h），按进程时区实时算。
- `to_local()` / `to_utc()`：两个方向的换算，`None` 原样返回。
- `local_iso()`：把库里的 UTC 值渲染成给人看的本地时间串，读接口都用它。

为什么要有这个模块：2026-10-13 之前代码写入的时间列存的是本地时间，而
`server_default=func.now()` 那些列存的是 UTC，同一个事件在两个表里能差 8 小时
（`product_item.collected_at` 10:05 vs `product_snapshot.created_at` 02:05）。
迁移见 `db.migrate_local_timestamps()`，此后所有写入都必须走这里。
"""
from datetime import datetime, timedelta, timezone


def utcnow() -> datetime:
    """当前 UTC（naive，不带 tzinfo），写库统一用这个。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def now() -> datetime:
    """当前本地时间，只给「给人看」和本地业务规则用。"""
    return datetime.now()


def offset() -> timedelta:
    """本地时间相对 UTC 的偏移（东八区为 +8h），整秒取值。

    取整是因为 now() 与 utcnow() 是两次独立取值，中间差几微秒；不取整的话每次
    换算都带一点抖动（同一时刻算两次结果不同），迁移时还会把 8h 变成 8h±ε、
    把偏移分钟数算成 479。真实时区的偏移都是整秒，取整不丢信息。
    """
    return timedelta(seconds=round((now() - utcnow()).total_seconds()))


def to_local(value: datetime | None) -> datetime | None:
    """UTC -> 本地（展示用）。"""
    return value + offset() if value else None


def to_utc(value: datetime | None) -> datetime | None:
    """本地 -> UTC（写库用）。"""
    return value - offset() if value else None


def local_iso(value, *, sep=" ", timespec="seconds") -> str | None:
    """库里的 UTC 值 -> 展示用的本地时间串；空值透传成 None。"""
    local = to_local(value)
    return local.isoformat(sep=sep, timespec=timespec) if local else None

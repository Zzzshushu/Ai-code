"""数据库引擎、建表与轻量迁移。"""
import logging

from sqlalchemy import MetaData, Table, create_engine, inspect, select, text, update
from sqlalchemy.engine import Engine

from hotshot.config import settings
from hotshot.models import app_setting, metadata

logger = logging.getLogger("hotshot.db")

_engine: "Engine | None" = None

# 已存在的表需要补的新列（SQLite 下 create_all 不会修改已存在的表）
EXTRA_COLUMNS = {
    "product_item": {
        "site": "VARCHAR(32)",
        "selection_detail": "JSON",
    },
    "generated_asset": {
        "ref_variant": "VARCHAR(16)",
        "variant": "VARCHAR(16)",
        "pick": "INTEGER",
        "template_id": "INTEGER",
        "thumb_path": "VARCHAR(512)",
    },
    "product_image": {
        "clean_path": "VARCHAR(512)",
        "clean_phash": "VARCHAR(32)",
        "text_boxes": "JSON",
        "cutout_path": "VARCHAR(512)",
    },
    "schedule_job": {
        "action": "VARCHAR(16)",
        "last_summary": "VARCHAR(255)",
    },
}


# 2026-10-13 之前，下面这些列由代码写入，存的是**本地时间**；而 server_default=func.now()
# 的列存的是 UTC —— 同一个事件在两个表里能差 8 小时（collected_at 10:05 vs created_at 02:05）。
# 这里一次性把它们整体平移到 UTC，之后所有写入统一走 clock.utcnow()。
# 每项是 (表, 列, 附加条件)。清单是照现网数据逐列核对出来的，不是照代码猜的：
#   product_snapshot / product_image / generated_asset / pipeline_checkpoint / prompt_template
#   的 created_at 都走 `server_default=func.now()`，本来就是 UTC；
#   circuit_breaker / alert_log 由 guard 用 UTC 写。
# 这些列**不能**再减一次偏移，否则会被重复平移 8 小时。
# schedule_job.created_at 是 create_job 显式传进去的本地时间，先前漏了，得一起搬。
LOCAL_TIME_COLUMNS = (
    ("product_item", ("collected_at", "updated_at"), None),
    ("product_snapshot", ("snapshot_at",), None),
    ("task_run", ("started_at", "finished_at"), None),
    ("prompt_template", ("updated_at",), None),
    ("schedule_job", ("created_at", "last_run_at", "next_run_at", "updated_at"), None),
    ("app_setting", ("updated_at",), None),
    ("product_element", ("created_at",), None),
    ("element_suitability", ("created_at",), None),
    # pipeline_checkpoint.updated_at 一直是 UTC（checkpoint.save 用的就是 _utcnow），
    # 只有 abandon() 当初误写成本地时间；只平移这几行，别把其它行也拉下水。
    ("pipeline_checkpoint", ("updated_at",), "status = 'abandoned'"),
)
LOCAL_TIME_MIGRATION_KEY = "migration_local_time_to_utc_v1"


def migrate_local_timestamps(engine: Engine, *, offset=None) -> int:
    """把历史「本地时间」列整体平移到 UTC，返回改动的行数。

    只做一次：干完写一条 `app_setting` 标记，之后启动直接跳过（重复调用是幂等的）。
    逐行读改写而不用 SQL 日期函数，是因为 SQLite 与 MySQL 的写法不一样，而这里
    行数只有几百到几千，读回来改一遍最省心、也最好测。

    个别列是「同一列里混了两种口径」（pipeline_checkpoint.updated_at），靠
    LOCAL_TIME_COLUMNS 里的附加条件只搬那几行。
    """
    from hotshot import clock

    delta = clock.offset() if offset is None else offset
    if not delta:
        return 0      # 本来就是 UTC 的机器，历史值不用动
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    if "app_setting" not in tables:
        return 0
    changed = 0
    with engine.begin() as conn:
        if conn.execute(select(app_setting.c.value).where(
                app_setting.c.key == LOCAL_TIME_MIGRATION_KEY)).scalar():
            return 0
        for table, columns, predicate in LOCAL_TIME_COLUMNS:
            if table not in tables:
                continue
            present = {column["name"] for column in inspector.get_columns(table)}
            names = tuple(name for name in columns if name in present)
            if not names:
                continue
            reflected = Table(table, MetaData(), autoload_with=conn)
            key = reflected.primary_key.columns.values()[0]
            stmt = select(key, *(reflected.c[name] for name in names))
            if predicate:
                stmt = stmt.where(text(predicate))
            for row in conn.execute(stmt).all():
                value, *values = row
                patch = {name: item - delta for name, item in zip(names, values) if item is not None}
                if not patch:
                    continue
                target = update(reflected).where(key == value)
                if predicate:
                    target = target.where(text(predicate))
                conn.execute(target.values(**patch))
                changed += 1
        conn.execute(app_setting.delete().where(app_setting.c.key == LOCAL_TIME_MIGRATION_KEY))
        conn.execute(app_setting.insert().values(
            key=LOCAL_TIME_MIGRATION_KEY, updated_at=clock.utcnow(),
            value={"rows": changed, "offset_minutes": int(delta.total_seconds() // 60),
                   "applied_at": clock.utcnow().isoformat(sep=" ", timespec="seconds")}))
    # 全新库没有历史值，别每次都刷一行日志
    log = logger.info if changed else logger.debug
    log("时间列迁移：%d 行本地时间 -> UTC（偏移 %s 分钟）",
        changed, int(delta.total_seconds() // 60))
    return changed


def migrate_schema(engine: Engine) -> list[str]:
    """为已存在的表补齐缺失列，返回实际执行的变更列表。"""
    applied: list[str] = []
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for table, columns in EXTRA_COLUMNS.items():
            if table not in tables:
                continue
            present = {column["name"] for column in inspector.get_columns(table)}
            for name, ddl in columns.items():
                if name not in present:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                    applied.append(f"{table}.{name}")
    return applied


def get_engine() -> Engine:
    """进程内单例 engine；首次调用时建表并补列。"""
    global _engine
    if _engine is None:
        _engine = create_engine(settings.db_url, future=True)
        # WAL：允许 UI 读取与管线写入并发（否则后台线程写库时读请求会拿到 database is locked）
        with _engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA busy_timeout=5000"))
        metadata.create_all(_engine)
        migrate_schema(_engine)
        migrate_local_timestamps(_engine)
    return _engine

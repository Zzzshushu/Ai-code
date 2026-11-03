"""协调器旧入口（薄适配器）：逻辑已迁至 `services/collect_service.py`。

保留 `create_engine` / `COLLECTORS` / `_serialize` / `upsert`，供既有测试
注入临时数据库与导入，行为与原实现一致。
"""
from sqlalchemy import create_engine

from hotpress import COLLECTORS  # noqa: F401  兼容 tests patch.dict("hotpress.pipeline.COLLECTORS")
from hotpress.config import settings
from hotpress.repositories import source_repo
from hotpress.services import collect_service


def _serialize(row):
    return collect_service._serialize(row)


def upsert(conn, table, rows):
    """素材 upsert（方言自适应），委托给 Repository。"""
    return source_repo.upsert_rows(conn, table, rows)


def run_once(platforms=None, limit=None):
    return collect_service.run_once(
        platforms=platforms,
        limit=limit,
        engine=create_engine(settings.db_url, future=True),
    )


def get_platform_states(platforms=None, engine=None):
    engine = engine or create_engine(settings.db_url, future=True)
    return collect_service.get_platform_states(platforms=platforms, engine=engine)


def reset_platform_pause(platform, engine=None):
    engine = engine or create_engine(settings.db_url, future=True)
    return collect_service.reset_platform_pause(platform, engine)
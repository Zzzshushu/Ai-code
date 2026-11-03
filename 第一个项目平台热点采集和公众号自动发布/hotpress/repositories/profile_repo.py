"""账号定位（profile）数据访问。"""
from sqlalchemy import func, select

from hotpress.models import account_profile
from hotpress.repositories.base import get_engine
from fastapi.encoders import jsonable_encoder


def _active_profile_stmt():
    return (
        select(account_profile)
        .where(account_profile.c.enabled == 1)
        .order_by(account_profile.c.version.desc())
        .limit(1)
    )


def get_active_profile(engine=None):
    """取当前启用的最新版本，不存在时返回 None。"""
    engine = engine or get_engine()
    with engine.connect() as conn:
        row = conn.execute(_active_profile_stmt()).mappings().first()
    return jsonable_encoder(dict(row)) if row else None


def active_profile_row(conn):
    """在已有连接/事务内取当前启用的最新版本，不存在时返回 None。"""
    row = conn.execute(_active_profile_stmt()).mappings().first()
    return dict(row) if row else None


def latest_version(engine=None):
    """当前最大版本号（无记录时返回 0）。"""
    engine = engine or get_engine()
    with engine.connect() as conn:
        return int(conn.execute(
            select(func.max(account_profile.c.version))).scalar() or 0)


def insert_profile(values, engine=None):
    """插入一条新的定位版本，返回含 id 的响应体。"""
    engine = engine or get_engine()
    with engine.begin() as conn:
        result = conn.execute(account_profile.insert().values(**values))
        new_id = result.inserted_primary_key[0]
    return jsonable_encoder({**values, "id": new_id})


def list_versions(engine=None):
    """按版本号倒序列出全部定位版本。"""
    engine = engine or get_engine()
    stmt = select(account_profile).order_by(account_profile.c.version.desc())
    with engine.connect() as conn:
        rows = conn.execute(stmt).mappings().all()
    return [jsonable_encoder(dict(r)) for r in rows]


def get_version(version, engine=None):
    """按版本号取定位（同版本多条时取 id 最大者），不存在返回 None。"""
    engine = engine or get_engine()
    with engine.connect() as conn:
        row = conn.execute(
            select(account_profile).where(account_profile.c.version == version)
            .order_by(account_profile.c.id.desc())
        ).mappings().first()
    return dict(row) if row else None
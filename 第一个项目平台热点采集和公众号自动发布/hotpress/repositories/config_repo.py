"""平台配置数据访问（platform_config 表）。"""
from sqlalchemy import select

from hotpress.models import platform_config
from hotpress.repositories.base import get_engine


def load_platform_extras(conn, platforms):
    """批量读取平台 extra（连续失败/暂停等状态）。"""
    if not platforms:
        return []
    return list(conn.execute(
        select(platform_config.c.platform, platform_config.c.extra)
        .where(platform_config.c.platform.in_(platforms))
    ).all())


def get_platform_config(conn, platform):
    """读取单个平台配置，不存在时返回 None。"""
    return conn.execute(
        select(platform_config).where(platform_config.c.platform == platform)
    ).mappings().first()


def get_platform_config_id(conn, platform):
    """读取平台配置主键，不存在时返回 None。"""
    return conn.execute(
        select(platform_config.c.id).where(platform_config.c.platform == platform)
    ).scalar()


def update_platform_config(conn, config_id, **values):
    """按主键更新平台配置字段。"""
    conn.execute(
        platform_config.update().where(platform_config.c.id == config_id).values(**values)
    )


def update_platform_extra(conn, config_id, extra):
    """按主键更新平台 extra。"""
    conn.execute(
        platform_config.update().where(platform_config.c.id == config_id).values(extra=extra)
    )


def insert_platform_config(conn, platform, enabled=1, schedule=None, credential=None, extra=None):
    """新增平台配置行。"""
    conn.execute(
        platform_config.insert().values(
            platform=platform,
            enabled=enabled,
            schedule=schedule,
            credential=credential,
            extra=extra,
        )
    )
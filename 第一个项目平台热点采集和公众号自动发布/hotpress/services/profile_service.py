"""账号定位 Service：读取、保存新版本、AI 建议与版本回滚。"""
from datetime import datetime

from hotpress import llm
from hotpress.repositories import profile_repo
from hotpress.services.errors import NotFoundError

DEFAULT_PROFILE = {
    "id": 0,
    "mission": None,
    "audience": None,
    "domain_weights": {},
    "include_keywords": [],
    "exclude_keywords": [],
    "match_weights": {},
    "min_match_score": 60.0,
    "version": 1,
    "enabled": True,
}

_PROFILE_FIELDS = (
    "mission",
    "audience",
    "domain_weights",
    "include_keywords",
    "exclude_keywords",
    "match_weights",
    "min_match_score",
)


def get_profile() -> dict:
    """当前启用版本；库中无记录时返回默认定位。"""
    return profile_repo.get_active_profile() or dict(DEFAULT_PROFILE)


def update_profile(payload: dict) -> dict:
    """保存为一条新版本。"""
    values = {field: payload.get(field) for field in _PROFILE_FIELDS}
    values["version"] = profile_repo.latest_version() + 1
    values["enabled"] = 1
    values["created_at"] = datetime.now()
    return profile_repo.insert_profile(values)


def suggest_profile(description: str) -> dict:
    """基于描述生成定位建议（不落库）。"""
    suggested = llm.suggest_profile(description)
    return {
        "id": 0,
        **suggested,
        "version": 0,
        "enabled": False,
    }


def list_versions() -> dict:
    items = profile_repo.list_versions()
    return {"items": items, "total": len(items)}


def rollback(version: int) -> dict:
    """以历史版本内容生成一个新版本。"""
    target = profile_repo.get_version(version)
    if target is None:
        raise NotFoundError("版本不存在")

    values = {field: target[field] for field in _PROFILE_FIELDS}
    values["version"] = profile_repo.latest_version() + 1
    values["enabled"] = 1
    values["created_at"] = datetime.now()
    return profile_repo.insert_profile(values)
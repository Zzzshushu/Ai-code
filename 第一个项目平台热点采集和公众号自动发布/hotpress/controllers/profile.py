"""账号定位 Controller。"""
from typing import Any

from fastapi import APIRouter, Depends

from hotpress.auth import get_current_user
from hotpress.schemas import ProfileIn
from hotpress.services import profile_service

router = APIRouter(tags=["profile"])


@router.get("/profile")
def get_profile(_user: str = Depends(get_current_user)):
    return profile_service.get_profile()


@router.put("/profile")
def update_profile(body: ProfileIn, _user: str = Depends(get_current_user)):
    return profile_service.update_profile(body.model_dump())


@router.post("/profile/ai-suggest")
def profile_ai_suggest(body: dict[str, Any], _user: str = Depends(get_current_user)):
    description = body.get("description", "")
    return profile_service.suggest_profile(description)


@router.get("/profile/versions")
def profile_versions(_user: str = Depends(get_current_user)):
    return profile_service.list_versions()


@router.post("/profile/{version}/rollback")
def rollback_profile(version: int, _user: str = Depends(get_current_user)):
    return profile_service.rollback(version)
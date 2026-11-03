"""发布记录 Controller。"""
from fastapi import APIRouter, Depends, Query

from hotpress.auth import get_current_user
from hotpress.services import publish_service

router = APIRouter(tags=["publishes"])


@router.get("/publishes")
def list_publishes(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _user: str = Depends(get_current_user),
):
    return publish_service.list_publishes(page, size)
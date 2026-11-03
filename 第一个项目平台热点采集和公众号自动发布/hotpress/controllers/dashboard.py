"""仪表盘 Controller。"""
from fastapi import APIRouter, Depends, Query

from hotpress.auth import get_current_user
from hotpress.services import dashboard_service

router = APIRouter(tags=["dashboard"])


@router.get("/dashboard/summary")
def dashboard_summary(_user: str = Depends(get_current_user)):
    return dashboard_service.summary()


@router.get("/activity/dates")
def list_activity_dates(
    limit: int = Query(30, ge=1, le=365),
    _user: str = Depends(get_current_user),
):
    return dashboard_service.activity_dates(limit)
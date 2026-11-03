"""任务运行记录 Controller。"""
from fastapi import APIRouter, Depends, Query

from hotpress.auth import get_current_user
from hotpress.services import task_service

router = APIRouter(tags=["tasks"])


@router.get("/tasks")
def list_tasks(
    stage: str | None = None,
    status: str | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _user: str = Depends(get_current_user),
):
    return task_service.list_tasks(stage, status, page, size)
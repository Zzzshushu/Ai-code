"""选题 Controller：列表、删除、反馈与分类字典。"""
from fastapi import APIRouter, Depends, Query

from hotpress.auth import get_current_user
from hotpress.schemas import FeedbackIn
from hotpress.services import topic_service

router = APIRouter(tags=["topics"])


@router.get("/topics")
def list_topics(
    status: str | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _user: str = Depends(get_current_user),
):
    return topic_service.list_topics(status, page, size)


@router.delete("/topics/all")
def remove_all_topics(_user: str = Depends(get_current_user)):
    return topic_service.delete_all()


@router.delete("/topics/{topic_id}")
def remove_topic(topic_id: int, _user: str = Depends(get_current_user)):
    return topic_service.delete(topic_id)


@router.get("/taxonomy")
def get_taxonomy(_user: str = Depends(get_current_user)):
    return topic_service.taxonomy()


@router.post("/topics/{topic_id}/feedback")
def topic_feedback(topic_id: int, body: FeedbackIn, _user: str = Depends(get_current_user)):
    return topic_service.feedback(topic_id, body.feedback)
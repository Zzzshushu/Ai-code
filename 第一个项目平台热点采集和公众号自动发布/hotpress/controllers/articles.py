"""文章 Controller。"""
from datetime import date as Date

from fastapi import APIRouter, Depends, Query

from hotpress.auth import get_current_user
from hotpress.services import article_service

router = APIRouter(tags=["articles"])


@router.get("/articles")
def list_articles(
    gate_status: str | None = None,
    date: Date | None = None,
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    _user: str = Depends(get_current_user),
):
    return article_service.list_articles(gate_status, date, page, size)


@router.delete("/articles/all")
def remove_all_articles(_user: str = Depends(get_current_user)):
    return article_service.delete_all()


@router.get("/articles/{article_id}")
def get_article(article_id: int, _user: str = Depends(get_current_user)):
    return article_service.get_article(article_id)


@router.delete("/articles/{article_id}")
def remove_article(article_id: int, _user: str = Depends(get_current_user)):
    return article_service.delete(article_id)
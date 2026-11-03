"""文章 Service。"""
from hotpress.repositories import article_repo
from hotpress.services import management_service
from hotpress.services.errors import NotFoundError


def list_articles(gate_status=None, date=None, page=1, size=20) -> dict:
    return article_repo.list_articles(gate_status, date, page, size)


def get_article(article_id: int) -> dict:
    row = article_repo.get_article(article_id)
    if row is None:
        raise NotFoundError("文章不存在")
    return row


def delete_all() -> dict:
    return management_service.delete_all_articles()


def delete(article_id: int) -> dict:
    result = management_service.delete_article(article_id)
    if not result["deleted"]:
        raise NotFoundError("文章不存在或已经被删除")
    return result
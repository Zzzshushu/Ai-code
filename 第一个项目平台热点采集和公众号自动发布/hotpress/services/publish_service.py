"""发布记录 Service（查询侧；阶段三并入发布执行）。"""
from hotpress.repositories import publish_repo


def list_publishes(page: int = 1, size: int = 20) -> dict:
    return publish_repo.list_publishes(page, size)
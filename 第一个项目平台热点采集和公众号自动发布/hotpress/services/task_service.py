"""任务运行记录 Service。"""
from hotpress.repositories import task_repo


def list_tasks(stage=None, status=None, page=1, size=20) -> dict:
    return task_repo.list_tasks(stage, status, page, size)
"""仪表盘 Service。"""
from hotpress.repositories import source_repo


def summary() -> dict:
    return source_repo.dashboard_summary()


def activity_dates(limit: int = 30) -> dict:
    return source_repo.activity_dates(limit)
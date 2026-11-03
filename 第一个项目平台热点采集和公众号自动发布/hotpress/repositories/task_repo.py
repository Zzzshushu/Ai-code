"""任务运行记录数据访问。"""
from datetime import datetime

from hotpress.models import task_run
from hotpress.repositories.base import fetch_all, get_engine


def list_tasks(stage=None, status=None, page=1, size=20, engine=None):
    """任务运行记录分页列表。"""
    engine = engine or get_engine()
    return fetch_all(
        task_run,
        ((task_run.c.stage, stage), (task_run.c.status, status)),
        page,
        size,
        engine=engine,
    )


def insert_task_run(
    conn,
    stage,
    started_at,
    trace_id,
    status="success",
    input_summary=None,
    output_summary=None,
    finished_at=None,
):
    """写一条任务运行记录。"""
    conn.execute(
        task_run.insert().values(
            stage=stage,
            trace_id=trace_id,
            started_at=started_at,
            finished_at=finished_at or datetime.now(),
            status=status,
            input_summary=input_summary,
            output_summary=output_summary,
        )
    )
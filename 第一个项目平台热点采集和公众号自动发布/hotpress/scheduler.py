"""APScheduler 定时调度：采集每小时执行，分析与内容管线按日执行（cron 不变，引擎切 LangGraph 子图）。

阶段三起：5 个 cron job 改为调用图入口的单阶段子集（`pipeline_service.run_scheduled_stage`），
与手动 `/pipeline/run` 共用同一张图与 SqliteSaver 检查点；thread_id 为 `sched-<stage>-<uuid>`，
不与手动任务的 job_id 冲突。
"""
import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from hotpress.config import settings
from hotpress.services.pipeline_service import run_scheduled_stage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("hotpress.scheduler")


def build_scheduler():
    sched = BlockingScheduler(timezone="Asia/Shanghai")

    sched.add_job(
        lambda: run_scheduled_stage("collect"),
        CronTrigger.from_crontab(settings.collect_cron),
        id="collect_hourly",
        name="素材定时采集（LangGraph 子图）",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=300,
    )

    sched.add_job(
        lambda: run_scheduled_stage("analysis"),
        CronTrigger(hour=5, minute=0, timezone="Asia/Shanghai"),
        id="analyze_daily",
        name="热点分析与筛选（LangGraph 子图）",
        max_instances=1,
        coalesce=True,
    )

    sched.add_job(
        lambda: run_scheduled_stage("generate"),
        CronTrigger(hour=5, minute=10, timezone="Asia/Shanghai"),
        id="generate_daily",
        name="AI 文案生成（LangGraph 子图）",
        max_instances=1,
        coalesce=True,
    )

    sched.add_job(
        lambda: run_scheduled_stage("gate"),
        CronTrigger(hour=5, minute=20, timezone="Asia/Shanghai"),
        id="gate_daily",
        name="质量与合规闸门（LangGraph 子图）",
        max_instances=1,
        coalesce=True,
    )

    sched.add_job(
        lambda: run_scheduled_stage("publish"),
        CronTrigger(hour=8, minute=0, timezone="Asia/Shanghai"),
        id="publish_daily",
        name="自动发布（LangGraph 子图）",
        max_instances=1,
        coalesce=True,
    )

    return sched


def main():
    logger.info(
        "启动调度：采集 cron=%s，分析 05:00，生成 05:10，闸门 05:20，发布 08:00",
        settings.collect_cron,
    )
    sched = build_scheduler()
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("调度已停止")


if __name__ == "__main__":
    main()
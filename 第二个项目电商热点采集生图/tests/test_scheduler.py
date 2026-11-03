# -*- coding: utf-8 -*-
"""定时任务：时间解析、下次执行计算、到点判定、执行记录与顺延。"""
import unittest
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select

from hotshot import api, clock, scheduler
from hotshot.models import schedule_job
from tests.support import TempEnvMixin


class SchedulerParseTest(unittest.TestCase):

    def test_parse_daily(self):
        self.assertEqual(scheduler.parse_daily("09:30, 18:30"), [(9, 30), (18, 30)])
        self.assertEqual(scheduler.parse_daily("9:5"), [(9, 5)])
        self.assertEqual(scheduler.parse_daily("25:00"), [])
        self.assertEqual(scheduler.parse_daily("12:99"), [])
        self.assertEqual(scheduler.parse_daily("不是时间"), [])
        self.assertEqual(scheduler.parse_daily(""), [])
        self.assertEqual(scheduler.parse_daily("09:30，18:30"), [(9, 30), (18, 30)])

    def test_compute_next_every_minutes(self):
        created = datetime(2026, 1, 1, 8, 0, 0)
        job = {"every_minutes": 30, "created_at": created}
        self.assertEqual(scheduler.compute_next(job, created), datetime(2026, 1, 1, 8, 30))

    def test_compute_next_prefers_last_run(self):
        job = {"every_minutes": 60, "created_at": datetime(2026, 1, 1, 8, 0),
               "last_run_at": datetime(2026, 1, 1, 9, 20)}
        self.assertEqual(scheduler.compute_next(job, datetime(2026, 1, 1, 9, 30)),
                         datetime(2026, 1, 1, 10, 20))

    def test_compute_next_daily_rolls_to_tomorrow(self):
        job = {"daily_at": "09:30", "created_at": datetime(2026, 1, 1, 0, 0),
               "last_run_at": datetime(2026, 1, 1, 10, 0)}
        self.assertEqual(scheduler.compute_next(job, datetime(2026, 1, 1, 10, 0)),
                         datetime(2026, 1, 2, 9, 30))

    def test_compute_next_picks_earliest_of_both(self):
        job = {"every_minutes": 10, "daily_at": "23:00",
               "created_at": datetime(2026, 1, 1, 8, 0)}
        self.assertEqual(scheduler.compute_next(job, datetime(2026, 1, 1, 8, 0)),
                         datetime(2026, 1, 1, 8, 10))

    def test_compute_next_without_trigger(self):
        self.assertIsNone(scheduler.compute_next({"created_at": datetime(2026, 1, 1)}))


class RetiredSourceGuardTest(TempEnvMixin, unittest.TestCase):
    """指向已下线数据源的任务：不允许启用，但不拦着改名 / 停用 / 删除。

    背景：苏宁 2026-10-10 下线后，库里留着 `params.source="suning"` 的停用任务。
    停着无害，可一旦启用就会按排期反复失败，错误埋在 last_error 里很容易被忽略。
    """

    def _legacy_job(self):
        """造一条和库里那条一模一样的老任务（停用状态）。"""
        return scheduler.create_job(self.engine, name="苏宁热度快照（女鞋 Top100）",
                                    every_minutes=0, daily_at="10:00,22:00",
                                    params={"source": "suning", "limit": 100}, enabled=False)

    def test_retired_source_is_reported(self):
        self.assertEqual(scheduler.retired_source({"source": "suning"}), "suning")
        self.assertEqual(scheduler.retired_source({"source": "taobao_union"}), "")
        self.assertEqual(scheduler.retired_source({}), "")
        self.assertEqual(scheduler.retired_source(None), "")

    def test_disabled_legacy_job_can_still_be_renamed(self):
        """老任务允许改名 / 保持停用，否则连清理都做不了。"""
        job_id = self._legacy_job()
        self.assertTrue(scheduler.update_job(self.engine, job_id, name="苏宁快照（待清理）"))
        self.assertTrue(scheduler.update_job(self.engine, job_id, enabled=False))
        self.assertFalse(scheduler.get_job(self.engine, job_id)["enabled"])

    def test_enabling_a_retired_source_is_rejected(self):
        job_id = self._legacy_job()
        with self.assertRaises(ValueError) as caught:
            scheduler.update_job(self.engine, job_id, enabled=True)
        self.assertIn("suning", str(caught.exception))
        self.assertIn("taobao_union", str(caught.exception))     # 提示里要给出可选值
        self.assertFalse(scheduler.get_job(self.engine, job_id)["enabled"])

    def test_creating_an_enabled_job_on_retired_source_is_rejected(self):
        with self.assertRaises(ValueError):
            scheduler.create_job(self.engine, name="新苏宁任务", every_minutes=30,
                                 params={"source": "suning"})
        self.assertIsNotNone(scheduler.create_job(               # 换成在用的源就能建
            self.engine, name="新淘宝任务", every_minutes=30,
            params={"source": "taobao_union"}))

    def test_job_list_flags_retired_source(self):
        self._legacy_job()
        items = {row["name"]: row for row in api.api_schedules()["items"]}
        self.assertEqual(items["苏宁热度快照（女鞋 Top100）"]["retired_source"], "suning")

    def test_running_a_retired_job_is_refused_before_spending_a_request(self):
        job_id = self._legacy_job()
        with self.assertRaises(HTTPException) as caught:
            api.api_schedule_run(job_id)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn("suning", caught.exception.detail)


class SchedulerJobTest(TempEnvMixin, unittest.TestCase):

    def test_create_job_validations(self):
        with self.assertRaises(ValueError):
            scheduler.create_job(self.engine, name="  ", every_minutes=30)
        with self.assertRaises(ValueError):
            scheduler.create_job(self.engine, name="无触发", every_minutes=0, daily_at="")
        with self.assertRaises(ValueError):
            scheduler.create_job(self.engine, name="太频繁", every_minutes=1)
        job_id = scheduler.create_job(self.engine, name="定时", every_minutes=30,
                                      params={"source": "taobao_union", "乱写字段": 1})
        self.assertIsNotNone(job_id)
        with self.assertRaises(ValueError):
            scheduler.create_job(self.engine, name="定时", every_minutes=30)
        job = scheduler.get_job(self.engine, job_id)
        self.assertEqual(job["params"], {"source": "taobao_union"})   # 只保留白名单参数
        self.assertIsNotNone(job["next_run_at"])

    def test_due_jobs_respects_next_run(self):
        job_id = scheduler.create_job(self.engine, name="到点", every_minutes=30)
        self.assertEqual(scheduler.due_jobs(self.engine), [])
        # next_run_at 在库里是 UTC，直接写库要用 UTC 口径（页面那边看到的是换算后的本地时间）
        past = clock.utcnow() - timedelta(minutes=1)
        with self.engine.begin() as conn:
            conn.execute(schedule_job.update().where(
                schedule_job.c.id == job_id).values(next_run_at=past))
        due = scheduler.due_jobs(self.engine)
        self.assertEqual([row["id"] for row in due], [job_id])

    def test_due_jobs_skips_disabled(self):
        job_id = scheduler.create_job(self.engine, name="禁用", every_minutes=30, enabled=False)
        with self.engine.begin() as conn:
            conn.execute(schedule_job.update().where(
                schedule_job.c.id == job_id).values(next_run_at=clock.utcnow() - timedelta(minutes=1)))
        self.assertEqual(scheduler.due_jobs(self.engine), [])

    def test_due_jobs_backfills_missing_next_run(self):
        job_id = scheduler.create_job(self.engine, name="缺下次时间", every_minutes=30)
        with self.engine.begin() as conn:
            conn.execute(schedule_job.update().where(
                schedule_job.c.id == job_id).values(next_run_at=None))
        scheduler.due_jobs(self.engine)
        self.assertIsNotNone(scheduler.get_job(self.engine, job_id)["next_run_at"])

    def test_record_run_advances_next_run(self):
        job_id = scheduler.create_job(self.engine, name="记录", every_minutes=30)
        when = datetime(2026, 1, 1, 10, 0)
        scheduler.record_run(self.engine, job_id, trace_id="t1", status="ok", when=when)
        job = scheduler.get_job(self.engine, job_id)
        self.assertEqual(job["last_status"], "ok")
        self.assertEqual(job["last_trace_id"], "t1")
        self.assertEqual(job["last_run_at"], when)
        self.assertEqual(job["next_run_at"], datetime(2026, 1, 1, 10, 30))

    def test_record_run_failure_keeps_message(self):
        job_id = scheduler.create_job(self.engine, name="失败", every_minutes=30)
        scheduler.record_run(self.engine, job_id, status="failed", error="boom")
        job = scheduler.get_job(self.engine, job_id)
        self.assertEqual(job["last_status"], "failed")
        self.assertEqual(job["last_error"], "boom")

    def test_record_skip_delays_retry(self):
        job_id = scheduler.create_job(self.engine, name="顺延", every_minutes=30)
        when = datetime(2026, 1, 1, 10, 0)
        scheduler.record_skip(self.engine, job_id, "已有任务在跑", when=when)
        job = scheduler.get_job(self.engine, job_id)
        self.assertEqual(job["last_status"], "skipped")
        self.assertEqual(job["next_run_at"], when + timedelta(minutes=scheduler.SKIP_RETRY_MINUTES))

    def test_stored_times_are_utc(self):
        """本地时间进、本地时间出；但库里存的必须是 UTC（换个时区的机器读同一份库不能错 8 小时）。"""
        job_id = scheduler.create_job(self.engine, name="UTC 口径", every_minutes=30)
        when = datetime(2026, 1, 1, 10, 0)
        scheduler.record_run(self.engine, job_id, status="ok", when=when)
        offset = clock.offset()
        with self.engine.connect() as conn:
            row = conn.execute(select(schedule_job).where(
                schedule_job.c.id == job_id)).mappings().first()
        self.assertEqual(row["last_run_at"], when - offset)
        self.assertEqual(row["next_run_at"], datetime(2026, 1, 1, 10, 30) - offset)
        # created_at 是建任务那一刻，取的是真实时间，只能比对量级
        self.assertLess(abs((row["created_at"] - clock.utcnow()).total_seconds()), 60)

    def test_update_job_validations(self):
        job_id = scheduler.create_job(self.engine, name="可改", every_minutes=30)
        with self.assertRaises(ValueError):
            scheduler.update_job(self.engine, job_id, every_minutes=1)
        with self.assertRaises(ValueError):
            scheduler.update_job(self.engine, job_id, every_minutes=0, daily_at="")
        self.assertTrue(scheduler.update_job(self.engine, job_id, name="改名"))
        self.assertEqual(scheduler.get_job(self.engine, job_id)["name"], "改名")
        self.assertFalse(scheduler.update_job(self.engine, 99999, name="不存在"))

    def test_delete_job(self):
        job_id = scheduler.create_job(self.engine, name="删我", every_minutes=30)
        self.assertTrue(scheduler.delete_job(self.engine, job_id))
        self.assertFalse(scheduler.delete_job(self.engine, job_id))


    def test_record_run_keeps_summary(self):
        """执行结果要留下人话摘要，页面才能告诉用户成功与否。"""
        job_id = scheduler.create_job(self.engine, name="摘要测试", daily_at="10:00")
        scheduler.record_run(self.engine, job_id, status="ok",
                             summary="采集 100 个商品 · 落 100 条快照 · 98 条有价")
        job = scheduler.get_job(self.engine, job_id)
        self.assertEqual(job["last_status"], "ok")
        self.assertIn("100 条快照", job["last_summary"])

    def test_record_run_summary_is_optional(self):
        job_id = scheduler.create_job(self.engine, name="无摘要", daily_at="10:00")
        scheduler.record_run(self.engine, job_id, status="ok")
        self.assertIsNone(scheduler.get_job(self.engine, job_id)["last_summary"])


if __name__ == "__main__":
    unittest.main()

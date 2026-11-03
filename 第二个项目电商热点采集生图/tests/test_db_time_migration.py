# -*- coding: utf-8 -*-
"""一次性时间迁移：把历史「本地时间」列整体平移到 UTC，且只做一次。

这份清单是照现网数据逐列核对出来的（见 hotshot/db.py 的注释），所以用例要同时
钉死两件事：该搬的搬了，**不该搬的一列都不能动**——重复平移 8 小时比不搬更糟。
"""
import unittest
from datetime import datetime, timedelta

from sqlalchemy import select

from hotshot import db
from hotshot.models import (app_setting, pipeline_checkpoint, product_image,
                            product_item, product_snapshot, schedule_job, task_run)
from tests.support import TempEnvMixin

OFFSET = timedelta(hours=8)
MARKER = db.LOCAL_TIME_MIGRATION_KEY


class LocalTimeMigrationTest(TempEnvMixin, unittest.TestCase):
    """伪造一个「迁移前的老库」：代码写入的列是本地时间，server_default 的列是 UTC。"""

    def setUp(self):
        super().setUp()
        with self.engine.begin() as conn:
            # 测试库在首次 get_engine() 时就打过标记了（那一刻库是空的），先抹掉
            conn.execute(app_setting.delete().where(app_setting.c.key == MARKER))
            # —— 代码写入的列：存的是本地时间，要搬到 UTC ——
            conn.execute(product_item.insert().values(
                platform="suning", origin_id="p1", title="迁移鞋", category="女鞋",
                collected_at=datetime(2026, 10, 13, 10, 5),
                updated_at=datetime(2026, 10, 13, 10, 5)))
            conn.execute(product_snapshot.insert().values(
                product_id=1, snapshot_at=datetime(2026, 10, 13, 10, 5),
                price=100.0, sales=10, rank=1, category="女鞋", source="suning"))
            conn.execute(task_run.insert().values(
                stage="collect", trace_id="t1",
                started_at=datetime(2026, 10, 13, 10, 5),
                finished_at=datetime(2026, 10, 13, 10, 6)))
            conn.execute(schedule_job.insert().values(
                name="老任务", action="snapshot", every_minutes=0, daily_at="10:00",
                created_at=datetime(2026, 10, 10, 9, 21),
                next_run_at=datetime(2026, 10, 13, 22, 0),
                updated_at=datetime(2026, 10, 13, 10, 5)))
            # —— server_default / guard 写入的列：本来就是 UTC，一列都不能动 ——
            conn.execute(product_image.insert().values(
                product_id=1, role="main", local_path="a.png", status="ok",
                created_at=datetime(2026, 10, 10, 2, 48)))
            conn.execute(pipeline_checkpoint.insert().values(
                trace_id="utc-done", stage="collect", status="done",
                updated_at=datetime(2026, 10, 10, 2, 49)))
            # pipeline_checkpoint.updated_at 是「混了一列」：只有 abandon() 写的那几行是本地时间
            conn.execute(pipeline_checkpoint.insert().values(
                trace_id="local-abandoned", stage="collect", status="abandoned",
                updated_at=datetime(2026, 10, 10, 10, 53)))

    def _migrate(self, offset=OFFSET):
        return db.migrate_local_timestamps(self.engine, offset=offset)

    def _one(self, table, **where):
        with self.engine.connect() as conn:
            return conn.execute(select(table).where(
                *[table.c[key] == value for key, value in where.items()])).mappings().first()

    def _marker(self):
        with self.engine.connect() as conn:
            return conn.execute(select(app_setting.c.value).where(
                app_setting.c.key == MARKER)).scalar()

    def test_shifts_local_columns(self):
        self.assertEqual(self._migrate(), 5)          # 4 张表各 1 行 + 1 行 abandoned 断点
        item = self._one(product_item, id=1)
        self.assertEqual(item["collected_at"], datetime(2026, 10, 13, 2, 5))
        self.assertEqual(item["updated_at"], datetime(2026, 10, 13, 2, 5))
        self.assertEqual(self._one(product_snapshot, id=1)["snapshot_at"],
                         datetime(2026, 10, 13, 2, 5))
        run = self._one(task_run, id=1)
        self.assertEqual(run["started_at"], datetime(2026, 10, 13, 2, 5))
        self.assertEqual(run["finished_at"], datetime(2026, 10, 13, 2, 6))
        job = self._one(schedule_job, id=1)
        self.assertEqual(job["created_at"], datetime(2026, 10, 10, 1, 21))
        self.assertEqual(job["next_run_at"], datetime(2026, 10, 13, 14, 0))
        self.assertEqual(job["updated_at"], datetime(2026, 10, 13, 2, 5))

    def test_leaves_utc_columns_alone(self):
        """server_default 的列（product_image.created_at）与已跑完的断点不能被再减 8 小时。"""
        self._migrate()
        self.assertEqual(self._one(product_image, id=1)["created_at"],
                         datetime(2026, 10, 10, 2, 48))
        self.assertEqual(self._one(pipeline_checkpoint, trace_id="utc-done")["updated_at"],
                         datetime(2026, 10, 10, 2, 49))
        self.assertEqual(self._one(pipeline_checkpoint, trace_id="local-abandoned")["updated_at"],
                         datetime(2026, 10, 10, 2, 53))

    def test_writes_marker_and_runs_only_once(self):
        self.assertEqual(self._migrate(), 5)
        marker = self._marker()
        self.assertEqual(marker["rows"], 5)
        self.assertEqual(marker["offset_minutes"], 480)
        self.assertEqual(self._migrate(), 0)          # 第二次直接跳过（幂等）
        self.assertEqual(self._one(product_item, id=1)["collected_at"],
                         datetime(2026, 10, 13, 2, 5))   # 没有被减第二次

    def test_zero_offset_leaves_history_untouched(self):
        """机器本来就是 UTC 时不该动任何历史值，也不留标记（下次启动会再判断一次）。"""
        self.assertEqual(self._migrate(offset=timedelta(0)), 0)
        self.assertEqual(self._one(product_item, id=1)["collected_at"],
                         datetime(2026, 10, 13, 10, 5))
        self.assertIsNone(self._marker())


if __name__ == "__main__":
    unittest.main()

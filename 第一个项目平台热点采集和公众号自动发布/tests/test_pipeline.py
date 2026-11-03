import os
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, func, select

from hotpress.db import init_db
from hotpress.models import platform_config, source_item
from hotpress.pipeline import _serialize, upsert, run_once


class DailyMaterialSnapshotTest(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="hotpress_pipeline_")
        os.close(fd)
        os.remove(self.db_path)
        self.engine = create_engine(f"sqlite:///{self.db_path}", future=True)
        init_db(self.engine)

    def tearDown(self):
        self.engine.dispose()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _row(self, collected_at, title):
        return _serialize({
            "platform": "github",
            "origin_id": "daily-1",
            "title": title,
            "url": "https://github.com/example/daily",
            "author": "example",
            "heat_metrics": {"stargazers_count": 100},
            "summary": "daily snapshot",
            "topic_tags": {"language": "Python"},
            "collected_at": collected_at,
        })

    def test_same_material_is_kept_per_day(self):
        with self.engine.begin() as conn:
            upsert(conn, source_item, [self._row("2026-09-13 08:00:00", "day one")])
            upsert(conn, source_item, [self._row("2026-09-14 08:00:00", "day two")])
            upsert(conn, source_item, [self._row("2026-09-14 09:00:00", "day two updated")])

        with self.engine.connect() as conn:
            count = conn.execute(select(func.count()).select_from(source_item)).scalar()
            rows = conn.execute(
                select(source_item.c.collection_date, source_item.c.title)
                .order_by(source_item.c.collection_date)
            ).all()

        self.assertEqual(count, 2)
        self.assertEqual(
            [(row.collection_date.isoformat(), row.title) for row in rows],
            [
                ("2026-09-13", "day one"),
                ("2026-09-14", "day two updated"),
            ],
        )


class PlatformPauseStateTest(unittest.TestCase):
    """连续失败计数需跨轮次持久化，达到阈值后自动暂停该平台。"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="hotpress_pause_")
        os.close(fd)
        os.remove(self.db_path)
        self.engine = create_engine(f"sqlite:///{self.db_path}", future=True)
        init_db(self.engine)

    def tearDown(self):
        self.engine.dispose()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _state(self):
        with self.engine.connect() as conn:
            return conn.execute(
                select(platform_config.c.extra)
                .where(platform_config.c.platform == "github")
            ).scalar()

    def _run_round(self, collector_cls):
        with (
            patch("hotpress.pipeline.create_engine", return_value=self.engine),
            patch.dict("hotpress.pipeline.COLLECTORS", {"github": collector_cls}),
        ):
            return run_once(platforms=["github"], limit=1)

    def test_consecutive_failures_accumulate_and_pause_platform(self):
        class FailingCollector:
            def collect(self):
                raise RuntimeError("模拟采集失败")

        for _ in range(3):
            self._run_round(FailingCollector)

        state = self._state()
        self.assertEqual(state["consecutive_failures"], 3)
        self.assertTrue(state["paused"])

        results = self._run_round(FailingCollector)
        self.assertEqual(results["github"]["status"], "paused")

    def test_success_resets_consecutive_failures(self):
        class FailingCollector:
            def collect(self):
                raise RuntimeError("模拟采集失败")

        class SucceedingCollector:
            def collect(self):
                return []

        self._run_round(FailingCollector)
        self._run_round(FailingCollector)

        state = self._state()
        self.assertEqual(state["consecutive_failures"], 2)
        self.assertFalse(state["paused"])

        self._run_round(SucceedingCollector)

        state = self._state()
        self.assertEqual(state["consecutive_failures"], 0)
        self.assertFalse(state["paused"])


if __name__ == "__main__":
    unittest.main()

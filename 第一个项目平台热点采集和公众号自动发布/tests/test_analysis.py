import os
import re
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import create_engine, select

from hotpress.analysis import _chinese_topic_title, run_analysis
from hotpress.db import init_db
from hotpress.models import filter_log, hot_topic, source_item


class AnalysisDedupTest(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="hotpress_test_")
        os.close(fd)
        os.remove(self.db_path)
        self.engine = create_engine(f"sqlite:///{self.db_path}", future=True)
        init_db(self.engine)
        self.now = datetime.now()

    def tearDown(self):
        self.engine.dispose()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _insert_items(self):
        with self.engine.begin() as conn:
            conn.execute(hot_topic.insert(), [
                {
                    "title": "Java 性能优化实战",
                    "heat_score": 80,
                    "match_score": 70,
                    "source_item_ids": [],
                    "status": "candidate",
                }
            ])
            conn.execute(source_item.insert(), [
                {
                    "platform": "github", "origin_id": "e1", "title": "大模型新进展",
                    "url": "https://github.com/x", "author": "a",
                    "heat_metrics": {"stargazers_count": 1000},
                    "summary": "LLM 新进展", "topic_tags": {"language": "Python"},
                    "collected_at": self.now,
                },
                {
                    "platform": "zhihu", "origin_id": "e2", "title": "大模型 新进展",
                    "url": "https://zhihu.com/x", "author": "b",
                    "heat_metrics": {"answer_count": 100},
                    "summary": "大模型", "topic_tags": {},
                    "collected_at": self.now,
                },
                {
                    "platform": "github", "origin_id": "e3", "title": "Java性能优化实战",
                    "url": "https://github.com/y", "author": "c",
                    "heat_metrics": {"stargazers_count": 500},
                    "summary": "Java 优化", "topic_tags": {"language": "Java"},
                    "collected_at": self.now,
                },
            ])

    def test_dedup_and_history_filter(self):
        self._insert_items()
        result = run_analysis(self.engine)
        self.assertEqual(result["processed"], 3)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["created_topics"], 1)

        with self.engine.connect() as conn:
            reasons = conn.execute(select(filter_log.c.reason)).scalars().all()
        self.assertTrue(any("180天内选题相似" in reason for reason in reasons))
        self.assertTrue(any("跨平台语义近似重复" in reason for reason in reasons))

    def test_english_topic_falls_back_to_chinese(self):
        with patch("hotpress.analysis.llm.generate_topic_title", return_value=None):
            title = _chinese_topic_title(
                "github/spec-kit",
                summary=None,
                domain="AI/大模型",
                platform="github",
            )
        self.assertTrue(re.search(r"[\u4e00-\u9fff]", title))
        self.assertIn("开源项目", title)

    def test_previously_passed_material_is_reconsidered(self):
        with self.engine.begin() as conn:
            conn.execute(source_item.insert().values(
                platform="github",
                origin_id="retry-pass-1",
                title="大模型性能优化新方案",
                url="https://github.com/example/retry-pass",
                author="example",
                heat_metrics={"stargazers_count": 5000},
                summary="介绍大模型 Agent 性能优化与架构实践",
                topic_tags={"language": "Python"},
                domain="AI/大模型",
                confidence=0.9,
                match_score=80,
                match_detail={"filter": "pass"},
                collected_at=self.now,
            ))

        with (
            patch("hotpress.analysis.llm.audience_fit", return_value=0.8),
            patch("hotpress.analysis.llm.generate_topic_title", return_value=None),
        ):
            result = run_analysis(self.engine)

        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["eligible"], 1)
        self.assertEqual(result["created_topics"], 1)


if __name__ == "__main__":
    unittest.main()

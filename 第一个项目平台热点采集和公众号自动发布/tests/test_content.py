import os
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, func, select

from hotpress.content import repair_placeholder_articles, run_generation, run_publish
from hotpress.db import init_db
from hotpress import circuit
from hotpress.models import article, hot_topic, publish_record, task_run


class PublishRetryTest(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="hotpress_content_")
        os.close(fd)
        os.remove(self.db_path)
        self.engine = create_engine(f"sqlite:///{self.db_path}", future=True)
        init_db(self.engine)

    def tearDown(self):
        self.engine.dispose()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_pending_publish_record_is_retried(self):
        with self.engine.begin() as conn:
            result = conn.execute(article.insert().values(
                hot_topic_id=1,
                title=["测试文章"],
                content_md="# 测试",
                content_html="<h1>测试</h1>",
                gate_status="passed",
                version=1,
            ))
            article_id = result.inserted_primary_key[0]
            conn.execute(publish_record.insert().values(
                article_id=article_id,
                publish_type="draft",
                result="pending",
                error_detail="未配置微信凭证",
            ))

        with (
            patch("hotpress.content.wechat.submit", return_value={
                "ok": True,
                "msg_id": "draft-id",
                "action": "draft",
            }),
            patch("hotpress.content.imagegen.generate_cover", return_value=None),
            patch("hotpress.content.wechat.get_config", return_value={
                "publish_mode": "draft",
                "enabled": True,
                "app_id": "test-app",
                "app_secret": "test-secret",
            }),
        ):
            summary = run_publish(self.engine)

        self.assertEqual(summary["created_publish_records"], 0)
        self.assertEqual(summary["retried_publish_records"], 1)
        self.assertEqual(summary["skipped_publish_records"], 0)

        with self.engine.connect() as conn:
            count = conn.execute(
                select(func.count()).select_from(publish_record)
            ).scalar()
            row = conn.execute(select(publish_record)).mappings().one()
        self.assertEqual(count, 1)
        self.assertEqual(row["result"], "success")
        self.assertEqual(row["msg_id"], "draft-id")
        self.assertIsNone(row["error_detail"])

    def test_generation_repairs_placeholder_article(self):
        with self.engine.begin() as conn:
            topic_id = conn.execute(hot_topic.insert().values(
                title="占位文章选题",
                source_item_ids=[],
                status="generated",
            )).inserted_primary_key[0]
            conn.execute(article.insert().values(
                hot_topic_id=topic_id,
                title=["旧标题"],
                content_md="# 旧标题\n\n（AI 生成占位正文，待接入 LLM 模块替换）",
                content_html="<p>（AI 生成占位正文，待接入 LLM 模块替换）</p>",
                gate_status="passed",
                version=1,
            ))

        with patch("hotpress.content.llm.generate_article", return_value={
            "titles": ["新标题"],
            "content_md": "# 新标题\n\n这是修复后的完整正文。",
        }):
            summary = repair_placeholder_articles(self.engine)

        self.assertEqual(summary["repaired_articles"], 1)
        with self.engine.connect() as conn:
            row = conn.execute(select(article)).mappings().one()
        self.assertIn("修复后的完整正文", row["content_md"])
        self.assertNotIn("占位正文", row["content_md"])
        self.assertEqual(row["gate_status"], "pending")
        self.assertEqual(row["version"], 2)

    def test_generation_failure_does_not_create_placeholder_article(self):
        with self.engine.begin() as conn:
            topic_id = conn.execute(hot_topic.insert().values(
                title="生成失败选题",
                source_item_ids=[],
                status="candidate",
            )).inserted_primary_key[0]

        with patch("hotpress.content.llm.generate_article", return_value=None):
            with self.assertRaises(RuntimeError):
                run_generation(self.engine)

        with self.engine.connect() as conn:
            article_count = conn.execute(
                select(func.count()).select_from(article)
            ).scalar()
            topic_status = conn.execute(
                select(hot_topic.c.status).where(hot_topic.c.id == topic_id)
            ).scalar()
            task_status = conn.execute(
                select(task_run.c.status).order_by(task_run.c.id.desc()).limit(1)
            ).scalar()
        self.assertEqual(article_count, 0)
        self.assertEqual(topic_status, "candidate")
        self.assertEqual(task_status, "failed")


class PublishFailureOutcomeTest(unittest.TestCase):
    """发布失败需写入 failed 并计入熔断；未配置凭证时保持 pending 且不熔断。"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="hotpress_publish_outcome_")
        os.close(fd)
        os.remove(self.db_path)
        self.engine = create_engine(f"sqlite:///{self.db_path}", future=True)
        init_db(self.engine)

    def tearDown(self):
        self.engine.dispose()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _add_passed_articles(self, count):
        with self.engine.begin() as conn:
            for index in range(count):
                conn.execute(article.insert().values(
                    hot_topic_id=index + 1,
                    title=[f"待发布文章 {index}"],
                    content_md="# 正文",
                    content_html="<p>正文</p>",
                    gate_status="passed",
                    version=1,
                ))

    def _publish_with(self, configured, submit_result):
        with (
            patch("hotpress.content.wechat.available", return_value=configured),
            patch("hotpress.content.wechat.submit", return_value=submit_result),
            patch("hotpress.content.imagegen.generate_cover", return_value=None),
            patch("hotpress.content.wechat.get_config", return_value={"publish_mode": "draft"}),
            patch("hotpress.circuit.send_alert", return_value="skipped"),
        ):
            return run_publish(self.engine)

    def test_publish_failure_is_recorded_as_failed(self):
        self._add_passed_articles(1)
        self._publish_with(True, {"ok": False, "reason": "接口报错"})

        with self.engine.connect() as conn:
            row = conn.execute(select(publish_record)).mappings().one()
        self.assertEqual(row["result"], "failed")
        self.assertEqual(row["error_detail"], "接口报错")
        self.assertIsNone(row["published_at"])

    def test_consecutive_publish_failures_trip_circuit(self):
        self._add_passed_articles(2)
        self.assertEqual(circuit.get_state("publish", self.engine)["status"], "closed")

        self._publish_with(True, {"ok": False, "reason": "接口报错"})

        state = circuit.get_state("publish", self.engine)
        self.assertEqual(state["status"], "open")

    def test_unconfigured_wechat_stays_pending_without_tripping(self):
        self._add_passed_articles(2)
        self._publish_with(False, {"ok": False, "reason": "未配置微信凭证"})

        with self.engine.connect() as conn:
            results = conn.execute(select(publish_record.c.result)).scalars().all()
        self.assertEqual(set(results), {"pending"})
        self.assertEqual(circuit.get_state("publish", self.engine)["status"], "closed")


if __name__ == "__main__":
    unittest.main()

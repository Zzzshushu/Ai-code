import os
import tempfile
import unittest

from sqlalchemy import create_engine, func, select

from hotpress.db import init_db
from hotpress.management import (
    delete_all_articles,
    delete_all_materials,
    delete_all_topics,
    delete_article,
    delete_material,
    delete_topic,
    reconcile_generated_topics,
)
from hotpress.models import (
    article,
    filter_log,
    hot_topic,
    publish_record,
    source_item,
)


class DeleteManagementTest(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="hotpress_management_")
        os.close(fd)
        os.remove(self.db_path)
        self.engine = create_engine(f"sqlite:///{self.db_path}", future=True)
        init_db(self.engine)

    def tearDown(self):
        self.engine.dispose()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _insert_material(self):
        with self.engine.begin() as conn:
            material_id = conn.execute(source_item.insert().values(
                platform="github",
                origin_id="delete-material",
                title="待删除素材",
                url="https://example.com/material",
                heat_metrics={},
                collected_at=__import__("datetime").datetime.now(),
            )).inserted_primary_key[0]
            conn.execute(filter_log.insert().values(
                source_item_id=material_id,
                filter_type="hard",
                reason="测试",
            ))
            topic_id = conn.execute(hot_topic.insert().values(
                title="关联选题",
                source_item_ids=[material_id],
                status="candidate",
            )).inserted_primary_key[0]
        return material_id, topic_id

    def test_delete_single_material_cleans_references(self):
        material_id, topic_id = self._insert_material()
        result = delete_material(self.engine, material_id)
        self.assertEqual(result["deleted"], 1)

        with self.engine.connect() as conn:
            self.assertIsNone(conn.execute(
                select(source_item.c.id).where(source_item.c.id == material_id)
            ).scalar())
            self.assertEqual(conn.execute(
                select(func.count()).select_from(filter_log)
            ).scalar(), 0)
            self.assertEqual(conn.execute(
                select(hot_topic.c.source_item_ids).where(hot_topic.c.id == topic_id)
            ).scalar(), [])

    def test_delete_all_materials(self):
        self._insert_material()
        result = delete_all_materials(self.engine)
        self.assertEqual(result["deleted"], 1)
        with self.engine.connect() as conn:
            self.assertEqual(conn.execute(
                select(func.count()).select_from(source_item)
            ).scalar(), 0)
            self.assertEqual(conn.execute(
                select(func.count()).select_from(filter_log)
            ).scalar(), 0)

    def test_delete_article_removes_publish_and_resets_topic(self):
        with self.engine.begin() as conn:
            topic_id = conn.execute(hot_topic.insert().values(
                title="文章选题",
                source_item_ids=[],
                status="generated",
            )).inserted_primary_key[0]
            article_id = conn.execute(article.insert().values(
                hot_topic_id=topic_id,
                title=["测试文章"],
                gate_status="passed",
                version=1,
            )).inserted_primary_key[0]
            conn.execute(publish_record.insert().values(
                article_id=article_id,
                publish_type="draft",
                result="success",
            ))

        result = delete_article(self.engine, article_id)
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(result["publish_records"], 1)
        self.assertTrue(result["topic_reset"])
        with self.engine.connect() as conn:
            self.assertEqual(conn.execute(
                select(hot_topic.c.status).where(hot_topic.c.id == topic_id)
            ).scalar(), "candidate")
            self.assertEqual(conn.execute(
                select(func.count()).select_from(publish_record)
            ).scalar(), 0)

    def test_delete_all_articles(self):
        with self.engine.begin() as conn:
            topic_id = conn.execute(hot_topic.insert().values(
                title="全部删除",
                source_item_ids=[],
                status="generated",
            )).inserted_primary_key[0]
            article_id = conn.execute(article.insert().values(
                hot_topic_id=topic_id,
                title=["待删除"],
                gate_status="passed",
                version=1,
            )).inserted_primary_key[0]
            conn.execute(publish_record.insert().values(
                article_id=article_id,
                publish_type="draft",
                result="success",
            ))

        result = delete_all_articles(self.engine)
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(result["publish_records"], 1)
        self.assertEqual(result["topics_reset"], 1)
        with self.engine.connect() as conn:
            self.assertEqual(conn.execute(
                select(func.count()).select_from(article)
            ).scalar(), 0)
            self.assertEqual(conn.execute(
                select(func.count()).select_from(publish_record)
            ).scalar(), 0)

    def test_reconcile_resets_generated_topic_without_article(self):
        with self.engine.begin() as conn:
            topic_id = conn.execute(hot_topic.insert().values(
                title="外部删除后的选题",
                source_item_ids=[],
                status="generated",
            )).inserted_primary_key[0]

        reset = reconcile_generated_topics(self.engine)

        self.assertEqual(reset, 1)
        with self.engine.connect() as conn:
            status = conn.execute(
                select(hot_topic.c.status).where(hot_topic.c.id == topic_id)
            ).scalar()
        self.assertEqual(status, "candidate")

    def test_delete_topic_cascades_articles_and_publish_records(self):
        with self.engine.begin() as conn:
            topic_id = conn.execute(hot_topic.insert().values(
                title="待删除选题",
                source_item_ids=[],
                status="generated",
            )).inserted_primary_key[0]
            article_id = conn.execute(article.insert().values(
                hot_topic_id=topic_id,
                title=["待删除文章"],
                gate_status="passed",
                version=1,
            )).inserted_primary_key[0]
            conn.execute(publish_record.insert().values(
                article_id=article_id,
                publish_type="draft",
                result="success",
            ))

        result = delete_topic(self.engine, topic_id)

        self.assertEqual(result["deleted"], 1)
        self.assertEqual(result["articles"], 1)
        self.assertEqual(result["publish_records"], 1)
        with self.engine.connect() as conn:
            self.assertEqual(conn.execute(select(func.count()).select_from(hot_topic)).scalar(), 0)
            self.assertEqual(conn.execute(select(func.count()).select_from(article)).scalar(), 0)
            self.assertEqual(conn.execute(select(func.count()).select_from(publish_record)).scalar(), 0)

    def test_delete_all_topics_cascades_articles_and_publish_records(self):
        with self.engine.begin() as conn:
            topic_id = conn.execute(hot_topic.insert().values(
                title="全部删除选题",
                source_item_ids=[],
                status="candidate",
            )).inserted_primary_key[0]
            article_id = conn.execute(article.insert().values(
                hot_topic_id=topic_id,
                title=["全部删除文章"],
                gate_status="passed",
                version=1,
            )).inserted_primary_key[0]
            conn.execute(publish_record.insert().values(
                article_id=article_id,
                publish_type="draft",
                result="success",
            ))

        result = delete_all_topics(self.engine)

        self.assertEqual(result["deleted"], 1)
        self.assertEqual(result["articles"], 1)
        self.assertEqual(result["publish_records"], 1)
        with self.engine.connect() as conn:
            self.assertEqual(conn.execute(select(func.count()).select_from(hot_topic)).scalar(), 0)
            self.assertEqual(conn.execute(select(func.count()).select_from(article)).scalar(), 0)
            self.assertEqual(conn.execute(select(func.count()).select_from(publish_record)).scalar(), 0)


if __name__ == "__main__":
    unittest.main()

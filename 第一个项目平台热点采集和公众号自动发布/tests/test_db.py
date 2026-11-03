import os
import tempfile
import unittest

from sqlalchemy import create_engine, inspect, select, text

from hotpress.db import init_db, migrate_schema
from hotpress.models import metadata, source_item


class DatabaseInitTest(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db", prefix="hotpress_test_")
        os.close(fd)
        os.remove(self.db_path)
        self.engine = create_engine(f"sqlite:///{self.db_path}", future=True)

    def tearDown(self):
        self.engine.dispose()
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_init_creates_all_tables(self):
        counts = init_db(self.engine)
        tables = set(inspect(self.engine).get_table_names())
        self.assertTrue(set(metadata.tables).issubset(tables))
        self.assertEqual(counts["platform_config"], 4)
        self.assertEqual(counts["account_profile"], 1)

    def test_init_is_idempotent(self):
        init_db(self.engine)
        second = init_db(self.engine)
        self.assertEqual(second["platform_config"], 0)
        self.assertEqual(second["account_profile"], 0)

    def test_migrates_legacy_source_item_snapshot(self):
        with self.engine.begin() as conn:
            conn.execute(text("""
                CREATE TABLE source_item (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform VARCHAR(20) NOT NULL,
                    origin_id VARCHAR(64) NOT NULL,
                    title VARCHAR(512) NOT NULL,
                    url VARCHAR(1024) NOT NULL,
                    author VARCHAR(255),
                    heat_metrics JSON NOT NULL,
                    summary TEXT,
                    topic_tags JSON,
                    domain VARCHAR(64),
                    confidence NUMERIC(5, 2),
                    match_score NUMERIC(5, 2),
                    match_detail JSON,
                    collected_at DATETIME NOT NULL,
                    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (platform, origin_id)
                )
            """))
            conn.execute(text("""
                INSERT INTO source_item (
                    platform, origin_id, title, url, heat_metrics, collected_at
                ) VALUES (
                    'github', 'legacy-1', 'legacy material',
                    'https://example.com/legacy', '{}', '2026-09-13 08:00:00'
                )
            """))

        migrate_schema(self.engine)

        columns = {column["name"] for column in inspect(self.engine).get_columns("source_item")}
        with self.engine.connect() as conn:
            row = conn.execute(
                select(source_item.c.collection_date, source_item.c.title)
            ).one()
        self.assertIn("collection_date", columns)
        self.assertEqual(row.collection_date.isoformat(), "2026-09-13")
        self.assertEqual(row.title, "legacy material")


if __name__ == "__main__":
    unittest.main()

"""校验 SQLAlchemy 模型能正确编译为 MySQL 8 DDL。

用法：
    python scripts/validate_schema.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable

from hotpress.models import metadata

REQUIRED_TABLES = {
    "source_item",
    "hot_topic",
    "article",
    "publish_record",
    "platform_config",
    "prompt_template",
    "task_run",
    "sensitive_word",
    "account_profile",
    "topic_taxonomy",
    "filter_log",
    "circuit_breaker_state",
    "alert_log",
}


def main():
    missing = REQUIRED_TABLES - set(metadata.tables)
    if missing:
        raise SystemExit(f"缺少表：{sorted(missing)}")

    for table in metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=mysql.dialect()))
        if table.name not in ddl:
            raise SystemExit(f"DDL 编译异常：{table.name}")
        print(f"OK {table.name}")

    print(f"\n校验通过：{len(metadata.tables)} 张表均可编译为 MySQL 8 DDL")


if __name__ == "__main__":
    main()


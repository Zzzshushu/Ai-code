"""SQLAlchemy 表定义，与需求文档 5.1 及 sql/*.sql 保持一致。"""
from sqlalchemy import (
    Column, Date, DateTime, Integer, JSON, LargeBinary, MetaData, Numeric,
    String, Table, Text, UniqueConstraint, func,
)

metadata = MetaData()

source_item = Table(
    "source_item", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", String(20), nullable=False),
    Column("origin_id", String(64), nullable=False),
    Column("title", String(512), nullable=False),
    Column("url", String(1024), nullable=False),
    Column("author", String(255)),
    Column("heat_metrics", JSON, nullable=False),
    Column("summary", Text),
    Column("topic_tags", JSON),
    Column("domain", String(64), index=True),
    Column("confidence", Numeric(5, 2)),
    Column("match_score", Numeric(5, 2), index=True),
    Column("match_detail", JSON),
    Column(
        "collection_date", Date, nullable=False, index=True,
        server_default=func.current_date(),
    ),
    Column("collected_at", DateTime, nullable=False, index=True),
    Column("created_at", DateTime, nullable=False, server_default=func.now()),
    Column("updated_at", DateTime, nullable=False, server_default=func.now(), onupdate=func.now()),
    UniqueConstraint("platform", "origin_id", "collection_date", name="uk_platform_origin_date"),
)

hot_topic = Table(
    "hot_topic", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("title", String(512), nullable=False),
    Column("heat_score", Numeric(10, 2)),
    Column("match_score", Numeric(5, 2)),
    Column("match_detail", JSON),
    Column("recommend_reason", Text),
    Column("source_item_ids", JSON),
    Column("status", String(32), nullable=False, default="candidate"),
    Column("created_at", DateTime, nullable=False, server_default=func.now()),
)

article = Table(
    "article", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("hot_topic_id", Integer, nullable=False, index=True),
    Column("title", JSON),
    Column("content_md", Text),
    Column("content_html", Text),
    Column("cover_text", String(512)),
    Column("quality_score", Numeric(5, 2)),
    Column("gate_status", String(32), nullable=False, default="pending"),
    Column("version", Integer, nullable=False, default=1),
    Column("created_at", DateTime, nullable=False, server_default=func.now()),
)

publish_record = Table(
    "publish_record", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("article_id", Integer, nullable=False, index=True),
    Column("publish_type", String(16), nullable=False),
    Column("scheduled_at", DateTime),
    Column("published_at", DateTime),
    Column("msg_id", String(64)),
    Column("result", String(16)),
    Column("error_detail", Text),
)

platform_config = Table(
    "platform_config", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", String(20), nullable=False, unique=True),
    Column("enabled", Integer, nullable=False, default=1),
    Column("schedule", String(64)),
    Column("credential", LargeBinary(1024)),
    Column("extra", JSON),
)

prompt_template = Table(
    "prompt_template", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(64), nullable=False),
    Column("type", String(32), nullable=False),
    Column("content", Text, nullable=False),
    Column("version", Integer, nullable=False, default=1),
    Column("enabled", Integer, nullable=False, default=1),
)

task_run = Table(
    "task_run", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("stage", String(32), nullable=False),
    Column("trace_id", String(64), nullable=False, index=True),
    Column("started_at", DateTime),
    Column("finished_at", DateTime),
    Column("status", String(16), nullable=False, default="running"),
    Column("input_summary", Text),
    Column("output_summary", Text),
    Column("error", Text),
)

sensitive_word = Table(
    "sensitive_word", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("word", String(255), nullable=False),
    Column("level", String(16), nullable=False, default="warning"),
    Column("enabled", Integer, nullable=False, default=1),
    UniqueConstraint("word", name="uk_word"),
)

account_profile = Table(
    "account_profile", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("mission", Text),
    Column("audience", Text),
    Column("domain_weights", JSON),
    Column("include_keywords", JSON),
    Column("exclude_keywords", JSON),
    Column("match_weights", JSON),
    Column("min_match_score", Numeric(5, 2), nullable=False, default=60),
    Column("version", Integer, nullable=False, default=1),
    Column("enabled", Integer, nullable=False, default=1),
    Column("created_at", DateTime, nullable=False, server_default=func.now()),
)

topic_taxonomy = Table(
    "topic_taxonomy", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("domain", String(64), nullable=False),
    Column("keywords", JSON),
    Column("platform_tags", JSON),
    Column("updated_at", DateTime, nullable=False, server_default=func.now(), onupdate=func.now()),
    UniqueConstraint("domain", name="uk_domain"),
)

filter_log = Table(
    "filter_log", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("source_item_id", Integer, nullable=False, index=True),
    Column("filter_type", String(16), nullable=False),
    Column("domain", String(64)),
    Column("reason", Text),
    Column("match_score", Numeric(5, 2)),
    Column("created_at", DateTime, nullable=False, server_default=func.now()),
)

circuit_breaker_state = Table(
    "circuit_breaker_state", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(64), nullable=False),
    Column("status", String(16), nullable=False, default="closed"),
    Column("reason", Text),
    Column("updated_at", DateTime, nullable=False, server_default=func.now(), onupdate=func.now()),
    UniqueConstraint("name", name="uk_circuit_name"),
)

alert_log = Table(
    "alert_log", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("channel", String(32), nullable=False),
    Column("level", String(16), nullable=False, default="warning"),
    Column("title", String(255), nullable=False),
    Column("content", Text),
    Column("status", String(16), nullable=False, default="pending"),
    Column("created_at", DateTime, nullable=False, server_default=func.now()),
)

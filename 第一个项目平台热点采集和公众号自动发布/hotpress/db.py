"""数据库初始化与种子数据。

用法：
    python -m hotpress.db
"""
from sqlalchemy import create_engine, func, inspect, select, text

from hotpress.config import settings
from hotpress.models import (
    account_profile, filter_log, hot_topic, metadata, platform_config,
    prompt_template, sensitive_word, source_item, topic_taxonomy,
)

DEFAULT_PLATFORMS = [
    {"platform": "github", "enabled": 1, "schedule": None, "credential": None, "extra": None},
    {"platform": "v2ex", "enabled": 1, "schedule": None, "credential": None, "extra": None},
    {"platform": "bilibili", "enabled": 1, "schedule": None, "credential": None, "extra": None},
    {"platform": "zhihu", "enabled": 1, "schedule": None, "credential": None, "extra": None},
]

DEFAULT_PROFILE = {
    "mission": "面向后端/算法工程师的深度技术内容",
    "audience": "后端工程师、算法工程师、技术负责人",
    "domain_weights": {"AI/大模型": 1.0, "后端开发": 0.8, "开源": 0.9, "娱乐": 0.0},
    "include_keywords": ["大模型", "架构", "源码", "性能优化", "LLM", "Agent"],
    "exclude_keywords": ["娱乐圈", "八卦", "带货", "时政"],
    "match_weights": {"domain": 0.5, "keyword": 0.3, "audience": 0.2},
    "min_match_score": 60.0,
    "version": 1,
    "enabled": 1,
}

DEFAULT_TAXONOMY = [
    {
        "domain": "AI/大模型",
        "keywords": ["大模型", "LLM", "Agent", "AIGC", "生成式AI", "人工智能"],
        "platform_tags": {
            "github": ["ai", "llm", "agent", "openai"],
            "v2ex": ["ai", "llm", "openai"],
            "bilibili": ["科技"],
            "zhihu": ["人工智能", "大模型"],
        },
    },
    {
        "domain": "后端开发",
        "keywords": ["Java", "架构", "后端", "微服务", "数据库", "性能优化"],
        "platform_tags": {
            "github": ["java", "backend", "database"],
            "v2ex": ["java", "programmer", "db"],
            "bilibili": ["编程"],
            "zhihu": ["后端", "Java"],
        },
    },
    {
        "domain": "开源",
        "keywords": ["开源", "源码", "GitHub", "仓库", "框架"],
        "platform_tags": {
            "github": ["awesome", "open-source"],
            "v2ex": ["programmer", "github"],
            "bilibili": ["知识"],
            "zhihu": ["开源"],
        },
    },
    {
        "domain": "娱乐",
        "keywords": ["明星", "综艺", "电影", "八卦"],
        "platform_tags": {
            "github": [],
            "v2ex": [],
            "bilibili": ["娱乐"],
            "zhihu": ["娱乐"],
        },
    },
]

DEFAULT_PROMPTS = [
    {
        "name": "默认技术号文风",
        "type": "style",
        "content": "语气专业、克制，使用第二人称；避免营销腔；文末强制附加AI生成标识。",
        "version": 1,
        "enabled": 1,
    },
    {
        "name": "本周 GitHub 热榜盘点",
        "type": "column",
        "content": "结构：引入 → 核心数据/事实 → 观点解读 → 结尾互动；正文1500~2500字。",
        "version": 1,
        "enabled": 1,
    },
    {
        "name": "文章质量评分",
        "type": "score",
        "content": "按事实一致性、结构完整性、可读性、标题吸引力四个维度评分，输出JSON。",
        "version": 1,
        "enabled": 1,
    },
]

DEFAULT_SENSITIVE_WORDS = [
    {"word": "赌博", "level": "block", "enabled": 1},
    {"word": "诈骗", "level": "block", "enabled": 1},
    {"word": "色情", "level": "block", "enabled": 1},
    {"word": "暴力", "level": "block", "enabled": 1},
    {"word": "政治敏感", "level": "block", "enabled": 1},
]


def _add_missing_sqlite_columns(engine):
    if engine.dialect.name != "sqlite":
        return
    inspector = inspect(engine)
    for table in metadata.sorted_tables:
        if not inspector.has_table(table.name):
            continue
        existing = {column["name"] for column in inspector.get_columns(table.name)}
        with engine.begin() as conn:
            for column in table.columns:
                if column.name in existing:
                    continue
                column_type = column.type.compile(engine.dialect)
                conn.execute(text(
                    f"ALTER TABLE {table.name} ADD COLUMN {column.name} {column_type}"
                ))
                if column.name in {"created_at", "updated_at"}:
                    conn.execute(text(
                        f"UPDATE {table.name} SET {column.name} = CURRENT_TIMESTAMP"
                    ))


def _rebuild_sqlite_source_item(engine):
    inspector = inspect(engine)
    existing_columns = {column["name"] for column in inspector.get_columns("source_item")}
    target_columns = [column.name for column in source_item.columns]
    quoted_columns = ", ".join(f'"{name}"' for name in target_columns)
    select_columns = []
    for name in target_columns:
        if name == "collection_date":
            select_columns.append("DATE(collected_at)")
        elif name in existing_columns:
            select_columns.append(f'"{name}"')
        else:
            select_columns.append("NULL")

    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE source_item RENAME TO source_item_legacy"))
        source_item.create(conn)
        conn.execute(text(
            f"INSERT INTO source_item ({quoted_columns}) "
            f"SELECT {', '.join(select_columns)} FROM source_item_legacy"
        ))
        conn.execute(text("DROP TABLE source_item_legacy"))


def _migrate_mysql_source_item(engine):
    inspector = inspect(engine)
    columns = {column["name"]: column for column in inspector.get_columns("source_item")}
    column = columns.get("collection_date")
    with engine.begin() as conn:
        if not column:
            conn.execute(text(
                "ALTER TABLE source_item "
                "ADD COLUMN collection_date DATE NULL "
                "COMMENT '本地采集日期，用于每日素材分区' AFTER match_detail"
            ))
        if not column or column.get("nullable", True):
            conn.execute(text(
                "UPDATE source_item SET collection_date = DATE(collected_at) "
                "WHERE collection_date IS NULL"
            ))
            conn.execute(text(
                "ALTER TABLE source_item "
                "MODIFY COLUMN collection_date DATE NOT NULL "
                "COMMENT '本地采集日期，用于每日素材分区'"
            ))

    inspector = inspect(engine)
    index_names = {
        index["name"] for index in inspector.get_indexes("source_item")
        if index.get("name")
    }
    unique_names = {
        constraint["name"] for constraint in inspector.get_unique_constraints("source_item")
        if constraint.get("name")
    }
    with engine.begin() as conn:
        if "uk_platform_origin" in index_names or "uk_platform_origin" in unique_names:
            conn.execute(text("ALTER TABLE source_item DROP INDEX uk_platform_origin"))
        if "uk_platform_origin_date" not in index_names and "uk_platform_origin_date" not in unique_names:
            conn.execute(text(
                "ALTER TABLE source_item "
                "ADD UNIQUE KEY uk_platform_origin_date "
                "(platform, origin_id, collection_date)"
            ))
        if "idx_collection_date" not in index_names:
            conn.execute(text(
                "ALTER TABLE source_item "
                "ADD KEY idx_collection_date (collection_date)"
            ))


def migrate_schema(engine):
    inspector = inspect(engine)
    if not inspector.has_table("source_item"):
        return

    if engine.dialect.name == "sqlite":
        columns = {column["name"] for column in inspector.get_columns("source_item")}
        table_sql = ""
        with engine.connect() as conn:
            table_sql = conn.execute(text(
                "SELECT sql FROM sqlite_master "
                "WHERE type = 'table' AND name = 'source_item'"
            )).scalar() or ""
        if "collection_date" not in columns or (
            "uk_platform_origin" in table_sql
            and "uk_platform_origin_date" not in table_sql
        ):
            _rebuild_sqlite_source_item(engine)
    elif engine.dialect.name == "mysql":
        _migrate_mysql_source_item(engine)


def _seed_if_empty(engine, table, rows):
    if not rows:
        return 0
    with engine.begin() as conn:
        count = conn.execute(select(func.count()).select_from(table)).scalar() or 0
        if count == 0:
            conn.execute(table.insert(), rows)
        return len(rows) if count == 0 else 0


def init_db(engine=None, reset=False):
    engine = engine or create_engine(settings.db_url, future=True)
    if reset:
        metadata.drop_all(engine)
    metadata.create_all(engine)
    migrate_schema(engine)
    _add_missing_sqlite_columns(engine)
    counts = {
        "platform_config": _seed_if_empty(engine, platform_config, DEFAULT_PLATFORMS),
        "topic_taxonomy": _seed_if_empty(engine, topic_taxonomy, DEFAULT_TAXONOMY),
        "prompt_template": _seed_if_empty(engine, prompt_template, DEFAULT_PROMPTS),
        "sensitive_word": _seed_if_empty(engine, sensitive_word, DEFAULT_SENSITIVE_WORDS),
        "account_profile": _seed_if_empty(engine, account_profile, [DEFAULT_PROFILE]),
    }
    return counts


if __name__ == "__main__":
    engine = create_engine(settings.db_url, future=True)
    counts = init_db(engine)
    print("数据库初始化完成：", counts)



"""数据表定义：对应方案文档 5.1~5.3，字段按 MVP 做了精简。

- product_item    商品素材
- product_image    商品图资产（下载/归一化后的本地文件）
- generated_asset  生图产物（含审核状态与质量分）
- task_run         各阶段执行记录（可观测性）
- alert_log        告警（预算超限 / 熔断 / 风控）
- circuit_breaker  熔断状态（生图连续失败 / 余额不足）
- pipeline_checkpoint 管线断点（每个阶段跑完后的上下文快照，供续跑）
- prompt_template  用户可编辑的提示词模板（生图时按 类目/场景 命中覆盖内置模板）
- schedule_job     定时任务（间隔 / 每天定点自动跑管线）
- app_setting      运行期可改的配置（设置页：平台开关、默认值、预算、敏感词）
- product_element  爆款元素抽取结果（商品 × 维度 -> 取值，看板聚合用）
- element_suitability 爆款元素对某张原图的适配性评估（是否适合加到原图上）
- product_snapshot  热度/价格快照（每次定时采集一行，供「火起来时间」拐点分析）
"""
from sqlalchemy import (
    JSON,
    Column,
    Date,
    DateTime,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    func,
)

metadata = MetaData()

product_item = Table(
    "product_item",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("platform", String(20), nullable=False),
    Column("site", String(32)),
    Column("origin_id", String(64), nullable=False),
    Column("title", String(512)),
    Column("price", Numeric(10, 2)),
    Column("sales", Integer),
    Column("shop", String(128)),
    Column("category", String(64)),
    Column("rank", Integer),
    Column("rank_type", String(16)),
    Column("url", String(1024)),
    Column("heat_metrics", JSON),
    Column("image_count", Integer, default=0),
    Column("match_score", Numeric(5, 2)),
    Column("selection_detail", JSON),
    Column("analysis_detail", JSON),
    Column("collection_date", Date),
    Column("collected_at", DateTime),
    Column("updated_at", DateTime),
    UniqueConstraint("platform", "origin_id", "collection_date", name="uk_product_item"),
)

product_image = Table(
    "product_image",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("product_id", Integer, nullable=False, index=True),
    Column("role", String(16), default="main"),
    Column("source_url", String(1024)),
    Column("local_path", String(512)),
    Column("thumb_path", String(512)),
    Column("width", Integer),
    Column("height", Integer),
    Column("bytes", Integer),
    Column("phash", String(32)),
    Column("clean_path", String(512)),
    Column("clean_phash", String(32)),
    Column("text_boxes", JSON),
    Column("cutout_path", String(512)),
    Column("status", String(16), default="ok"),
    Column("error", String(255)),
    Column("created_at", DateTime, server_default=func.now()),
    UniqueConstraint("product_id", "source_url", name="uk_product_image"),
)

generated_asset = Table(
    "generated_asset",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("product_id", Integer, nullable=False, index=True),
    Column("source_image_id", Integer),
    Column("mode", String(8), default="i2i"),
    Column("ref_variant", String(16)),
    Column("model", String(64)),
    Column("scene", String(32)),
    Column("scene_label", String(64)),
    Column("prompt", Text),
    Column("size", String(16)),
    Column("variant", String(16)),
    Column("template_id", Integer),
    Column("local_path", String(512)),
    Column("thumb_path", String(512)),
    Column("status", String(16), default="pending"),
    Column("review_status", String(16), default="pending"),
    Column("review_note", String(255)),
    Column("quality_score", Numeric(5, 2)),
    Column("pick", Integer, default=0),
    Column("cost", Numeric(10, 4)),
    Column("cache_key", String(64)),
    Column("error", String(255)),
    Column("created_at", DateTime, server_default=func.now()),
)

task_run = Table(
    "task_run",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("stage", String(32), nullable=False),
    Column("trace_id", String(64), nullable=False, index=True),
    Column("started_at", DateTime),
    Column("finished_at", DateTime),
    Column("status", String(16), default="running"),
    Column("input_summary", Text),
    Column("output_summary", Text),
    Column("error", Text),
)

alert_log = Table(
    "alert_log",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("kind", String(32), nullable=False, index=True),
    Column("level", String(16), default="warning"),
    Column("message", Text, nullable=False),
    Column("payload", JSON),
    Column("acknowledged", Integer, default=0),
    Column("created_at", DateTime, server_default=func.now(), index=True),
)

circuit_breaker = Table(
    "circuit_breaker",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(32), nullable=False, unique=True),
    Column("state", String(16), default="closed"),      # closed 正常 / open 已熔断
    Column("failures", Integer, default=0),             # 连续失败次数（成功即清零）
    Column("reason", String(255)),
    Column("opened_at", DateTime),
    Column("updated_at", DateTime),
)

pipeline_checkpoint = Table(
    "pipeline_checkpoint",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("trace_id", String(64), nullable=False, unique=True),
    Column("stage", String(32)),                        # 最后一个跑完的阶段
    Column("status", String(16), default="running"),    # running / done / failed
    Column("params", JSON),                             # 续跑所需的运行参数
    Column("state", JSON),                              # ctx 快照（products/images/assets/analysis/trend）
    Column("created_at", DateTime, server_default=func.now()),
    Column("updated_at", DateTime),
)

prompt_template = Table(
    "prompt_template",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(128), nullable=False, unique=True),
    Column("kind", String(16), nullable=False, default="brief"),  # brief / creative / scene
    Column("category", String(64)),                     # 空 = 全类目通用
    Column("scene", String(32)),                        # 空 = 全场景通用
    Column("content", Text, nullable=False),
    Column("enabled", Integer, default=1),
    Column("note", String(255)),
    Column("created_at", DateTime, server_default=func.now()),
    Column("updated_at", DateTime),
)

schedule_job = Table(
    "schedule_job",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("name", String(128), nullable=False, unique=True),
    Column("action", String(16), default="pipeline"),      # pipeline 管线 / snapshot 热度快照
    Column("enabled", Integer, default=1),
    Column("every_minutes", Integer, default=60),      # >0 按间隔触发
    Column("daily_at", String(255)),                   # "HH:MM,HH:MM" 每天定点，与间隔可叠加
    Column("params", JSON),                            # 传给管线 run 的参数
    Column("last_run_at", DateTime),
    Column("next_run_at", DateTime, index=True),
    Column("last_trace_id", String(64)),
    Column("last_status", String(32)),
    Column("last_error", String(255)),
    Column("last_summary", String(255)),                   # 人话结果，页面直接显示
    Column("created_at", DateTime, server_default=func.now()),
    Column("updated_at", DateTime),
)

app_setting = Table(
    "app_setting",
    metadata,
    Column("key", String(64), primary_key=True),
    Column("value", JSON),
    Column("updated_at", DateTime),
)

product_element = Table(
    "product_element",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("product_id", Integer, nullable=False, index=True),
    Column("image_id", Integer),
    Column("dimension", String(32), nullable=False),
    Column("value", String(64), nullable=False),
    Column("confidence", Numeric(4, 3)),
    Column("source", String(16), default="vlm"),
    Column("created_at", DateTime, server_default=func.now()),
    UniqueConstraint("product_id", "dimension", name="uk_product_element"),
)

element_suitability = Table(
    "element_suitability",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("product_id", Integer, nullable=False, index=True),
    Column("dimension", String(32), nullable=False),
    Column("value", String(64), nullable=False),
    Column("fit", Integer, default=0),
    Column("score", Numeric(5, 2)),
    Column("reason", String(255)),
    Column("created_at", DateTime, server_default=func.now()),
    UniqueConstraint("product_id", "dimension", "value", name="uk_element_suitability"),
)

product_snapshot = Table(
    "product_snapshot",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("product_id", Integer, nullable=False, index=True),
    Column("snapshot_at", DateTime, nullable=False, index=True),
    Column("price", Numeric(10, 2)),
    Column("sales", Integer),
    Column("rank", Integer),
    Column("category", String(64)),
    Column("source", String(16)),
    Column("extra", JSON),
    Column("created_at", DateTime, server_default=func.now()),
    UniqueConstraint("product_id", "snapshot_at", name="uk_product_snapshot"),
)

"""HotPress 配置：环境变量优先，默认值兜底。"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 数据库（demo 默认 sqlite，生产切 mysql+pymysql://user:pwd@host/db）
    db_url: str = "sqlite:///hotpress.db"

    # LangGraph 检查点（SqliteSaver 落盘文件，与业务库 hotpress.db 分离）
    graph_checkpoint_path: str = "data/graph_checkpoints.sqlite"

    # 采集频率（cron 表达式，默认每小时整点）
    collect_cron: str = "0 * * * *"

    # 采集参数
    default_limit: int = 20
    timeout: float = 30.0
    min_interval_sec: float = 60.0  # 非官方接口最小请求间隔（秒）

    # Scrapy 重试与子进程超时
    retries: int = 2
    collector_crawl_timeout: float = 300.0

    # 连续失败熔断阈值
    max_consecutive_failures: int = 3
    collector_proxy: str = ""
    v2ex_api_url: str = "https://www.v2ex.com/api/topics/hot.json"

    # 凭证
    github_token: str = ""

    # 平台开关
    platforms: str = "github,v2ex,bilibili,zhihu"

    # LLM（OpenAI 兼容接口，未配置 key 时自动降级为规则/占位实现）
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_timeout: float = 60.0
    image_base_url: str = ""
    image_api_key: str = ""
    image_model: str = "Kwai-Kolors/Kolors"
    image_size: str = "1024x1024"
    image_timeout: float = 120.0
    image_output_dir: str = "output/imagegen/covers"

    # 微信公众平台（未配置凭证时发布记录保持 pending）
    wechat_app_id: str = ""
    wechat_app_secret: str = ""
    wechat_publish_mode: str = "draft"  # draft=草稿箱，group=群发（需认证账号）

    # 告警通知（可留空，未配置时仅写 alert_log）
    serverchan_send_key: str = ""
    wecom_webhook: str = ""

    # 鉴权（单管理员账号，生产必须通过环境变量覆盖）
    auth_username: str = "admin"
    auth_password: str = "admin123"
    jwt_secret: str = "hotpress-dev-secret-change-me-0123456789"
    jwt_expire_minutes: int = 720


settings = Settings()

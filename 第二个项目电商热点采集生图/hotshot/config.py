"""HotShot 配置：环境变量优先，项目根目录 .env 兜底。"""
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env():
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def apply_timezone() -> str:
    """把 .env 里的 HOTSHOT_TZ / TZ 落到进程时区（Linux 上补一次 time.tzset()）。

    调度按「本地时间」算每天的 10:00 / 22:00，每日生图额度按「本地零点」切天，
    而云主机（阿里云 ECS 等）默认就是 UTC：只改系统时区还不够，进程也必须对上。
    Windows 没有 tzset，配了 TZ 也不生效，时区跟随系统设置。
    """
    zone = os.environ.get("HOTSHOT_TZ") or os.environ.get("TZ") or ""
    if zone and hasattr(time, "tzset"):
        os.environ["TZ"] = zone
        time.tzset()
    return zone


def timezone_hint(offset_hours: float) -> str | None:
    """进程时区是 UTC 时给一句部署提示（否则返回 None）。"""
    if offset_hours:
        return None
    return ("进程时区是 UTC：定时任务的「每天 10:00 / 22:00」和每日生图额度都会按 UTC 结算，"
            "比北京时间差 8 小时。在 .env 里加一行 TZ=Asia/Shanghai 后重启，"
            "或在系统里执行 timedatectl set-timezone Asia/Shanghai。")


_load_env()
apply_timezone()


def get(name: str, default: str = "") -> str:
    return os.environ.get(name) or default


class Settings:
    """全部配置集中在这里，便于后续搬到 pydantic-settings。"""

    def __init__(self):
        self.root = ROOT
        self.db_path = ROOT / "hotshot.db"
        self.db_url = get("HOTSHOT_DB", f"sqlite:///{self.db_path.as_posix()}")
        self.base_url = get("IMAGE_BASE_URL", get("LLM_BASE_URL", "https://api.siliconflow.cn/v1"))
        self.api_key = get("IMAGE_API_KEY", get("LLM_API_KEY"))
        # 生图模型：2026-10-08 实测 Qwen-Image-Edit 系列在网关上已不响应（300s 读超时），
        # 默认改用文生图 Qwen/Qwen-Image（实测 12~21s 出图）；更便宜的备选见 pricing.IMAGE_PRICES
        self.image_model = get("IMAGE_MODEL", "Qwen/Qwen-Image")
        self.image_size = get("IMAGE_SIZE", "1024x1024")
        self.image_timeout = float(get("IMAGE_TIMEOUT", "180"))
        # 视觉理解模型：看图 -> 卖点 + 场景
        self.vlm_model = get("VLM_MODEL", "Qwen/Qwen3-VL-30B-A3B-Instruct")
        self.vlm_timeout = float(get("VLM_TIMEOUT", "120"))
        # 多 agent 编排用的文本模型：规划 / 协调 / 阶段摘要。
        # 独立于视觉与生图模型，未配置 AGENT_* 时回退到 LLM_* 再回退到 IMAGE_*。
        self.agent_base_url = get("AGENT_BASE_URL", get("LLM_BASE_URL", self.base_url))
        self.agent_api_key = get("AGENT_API_KEY", get("LLM_API_KEY", self.api_key))
        self.agent_model = get("AGENT_MODEL", get("LLM_MODEL", "deepseek-ai/DeepSeek-V4-Flash"))
        self.agent_timeout = float(get("AGENT_TIMEOUT", "90"))
        self.out_dir = ROOT / get("OUTPUT_DIR", "output")
        self.data_dir = ROOT / "data"
        self.image_max_side = int(get("IMAGE_MAX_SIDE", "1600"))
        self.min_image_side = int(get("MIN_IMAGE_SIDE", "300"))
        # 成本与熔断（方案第 11 节）：0 表示不限制
        self.image_daily_limit = int(get("IMAGE_DAILY_LIMIT", "200"))
        self.image_daily_cost_limit = float(get("IMAGE_DAILY_COST_LIMIT", "30"))
        self.image_qps = float(get("IMAGE_QPS", "1.0"))
        self.image_breaker_threshold = int(get("IMAGE_BREAKER_THRESHOLD", "3"))

    @property
    def product_image_dir(self) -> Path:
        return self.out_dir / "products"

    @property
    def gen_dir(self) -> Path:
        return self.out_dir / "gen"

    @property
    def report_path(self) -> Path:
        return self.out_dir / "report.html"


settings = Settings()

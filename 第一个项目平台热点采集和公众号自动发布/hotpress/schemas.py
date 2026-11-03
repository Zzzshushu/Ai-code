"""Pydantic 请求/响应 DTO —— Controller 层入参模型集中管理。"""
from pydantic import BaseModel


class LoginIn(BaseModel):
    username: str
    password: str


class ProfileIn(BaseModel):
    mission: str | None = None
    audience: str | None = None
    domain_weights: dict[str, float] = {}
    include_keywords: list[str] = []
    exclude_keywords: list[str] = []
    match_weights: dict[str, float] = {}
    min_match_score: float = 60.0


class FeedbackIn(BaseModel):
    feedback: str


class WechatConfigIn(BaseModel):
    app_id: str | None = None
    app_secret: str | None = None
    publish_mode: str = "draft"
    enabled: bool = True


class PipelineRunIn(BaseModel):
    stages: list[str] = ["collect", "analysis", "content"]
    limit: int = 20
    top_n: int = 3
    platforms: list[str] = []
    min_match_score: float | None = None
    generate_cover: bool = True
    continue_on_error: bool = False
    remark: str = ""
    allow_regenerate: bool = False  # 闸门拦截时是否回 generate 重生成（默认关闭，与现状一致）
    max_regenerate_rounds: int = 2  # 重生成轮数上限，防死循环
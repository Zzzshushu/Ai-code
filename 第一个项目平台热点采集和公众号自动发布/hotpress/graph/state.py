"""PipelineState：一次管线运行在图中的全部上下文与结果。"""
from typing import Any, TypedDict


class PipelineState(TypedDict, total=False):
    # 运行上下文
    trace_id: str
    job_id: str | None            # 任务 ID，同时作为 LangGraph thread_id
    stages: list[str]             # 原始输入（阶段二简化：等于展开后的 steps）
    steps: list[str]              # 展开后的执行序列（固定顺序子集，默认全量 5 阶段）
    platforms: list[str] | None   # None = 全部平台
    limit: int
    top_n: int
    min_match_score: float | None
    generate_cover: bool
    continue_on_error: bool

    # 重生成控制（阶段三启用；阶段二固定 False/0，行为与现状一致）
    allow_regenerate: bool        # 默认 False；True 时闸门拦截可回 generate_node
    max_regenerate_rounds: int    # 上限，默认 2，防死循环
    regenerate_count: int         # 已重生成轮数，由 generate_node 回绕时递增

    # 运行结果
    results: dict[str, Any]       # 各阶段结果，key=阶段名
    errors: dict[str, str]        # 各阶段失败信息，key=阶段名
    current_stage: str | None     # 正在执行的阶段名
    failed: bool                  # 任一阶段失败置 True（fail_node 维护）
    publish_blocked: bool         # 熔断置 True（publish_node 维护），统一走 END
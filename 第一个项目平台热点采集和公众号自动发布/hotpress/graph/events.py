"""图运行事件桥：节点不直接触碰快照全局变量，只发出阶段事件。

`pipeline_service` 在启动时注入 reporter；事件只携带 job_id 与阶段名，
由 Service 层完成 `_PIPELINE_JOBS` 快照更新（持 `_PIPELINE_LOCK`）。
"""
_reporter = None


def set_reporter(reporter) -> None:
    """注入事件处理函数（可传 None 关闭）。"""
    global _reporter
    _reporter = reporter


def emit(event: str, **payload) -> None:
    """节点阶段事件：stage_started / stage_finished / stage_failed。"""
    if _reporter is not None:
        _reporter(event, **payload)
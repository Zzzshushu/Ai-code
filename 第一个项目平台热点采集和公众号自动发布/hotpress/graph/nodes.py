"""图节点：5 个阶段节点 + fail_node（含 ensure_stage no-op 跳过与异常包装）。"""
import logging
import uuid
from datetime import datetime

from hotpress.errors import humanize_exception
from hotpress.graph import events
from hotpress.graph.stages import STAGE_LABELS
from hotpress.repositories import task_repo
from hotpress.repositories.base import get_engine
from hotpress.services import analysis_service, collect_service, content_service

logger = logging.getLogger("hotpress.graph.nodes")


def ensure_stage(state, stage: str) -> bool:
    """当前阶段不在 steps 子集中则 no-op 跳过（方案 A：固定拓扑 + 节点内跳过）。"""
    return stage in (state.get("steps") or [])


def _emit(event: str, state, stage: str, **extra) -> None:
    payload = {"job_id": state.get("job_id"), "stage": stage}
    payload.update(extra)
    events.emit(event, **payload)


def _failure(state, stage: str, exc: Exception):
    message = humanize_exception(exc, STAGE_LABELS[stage])
    _emit("stage_failed", state, stage, message=message)
    return {
        "current_stage": stage,
        "errors": {**state.get("errors", {}), stage: message},
        "failed": True,
    }


def collect_node(state):
    stage = "collect"
    if not ensure_stage(state, stage):
        return {"current_stage": stage}
    _emit("stage_started", state, stage)
    try:
        result = collect_service.run_once(
            platforms=state.get("platforms"),
            limit=state.get("limit"),
            trace_id=state.get("trace_id"),
        )
    except Exception as exc:  # noqa: BLE001
        return _failure(state, stage, exc)
    _emit("stage_finished", state, stage, result=result)
    return {
        "current_stage": stage,
        "results": {**state.get("results", {}), stage: result},
    }


def analyze_node(state):
    stage = "analysis"
    if not ensure_stage(state, stage):
        return {"current_stage": stage}
    _emit("stage_started", state, stage)
    try:
        result = analysis_service.run_analysis(
            top_n=state.get("top_n", 3),
            min_match_score=state.get("min_match_score"),
            trace_id=state.get("trace_id"),
        )
    except Exception as exc:  # noqa: BLE001
        return _failure(state, stage, exc)
    _emit("stage_finished", state, stage, result=result)
    return {
        "current_stage": stage,
        "results": {**state.get("results", {}), stage: result},
    }


def generate_node(state):
    stage = "generate"
    if not ensure_stage(state, stage):
        return {"current_stage": stage}
    update = {}
    # 重生成轮数在此维护：gate 拦截回绕（current_stage=gate）时递增，route_after_gate 用其判断上限
    if state.get("allow_regenerate") and state.get("current_stage") == "gate":
        update["regenerate_count"] = int(state.get("regenerate_count") or 0) + 1
    _emit("stage_started", state, stage)
    try:
        result = content_service.run_generation(trace_id=state.get("trace_id"))
    except Exception as exc:  # noqa: BLE001
        update.update(_failure(state, stage, exc))
        return update
    _emit("stage_finished", state, stage, result=result)
    update.update(
        {
            "current_stage": stage,
            "results": {**state.get("results", {}), stage: result},
        }
    )
    return update


def gate_node(state):
    stage = "gate"
    if not ensure_stage(state, stage):
        return {"current_stage": stage}
    _emit("stage_started", state, stage)
    try:
        result = content_service.run_gate(trace_id=state.get("trace_id"))
    except Exception as exc:  # noqa: BLE001
        return _failure(state, stage, exc)
    _emit("stage_finished", state, stage, result=result)
    return {
        "current_stage": stage,
        "results": {**state.get("results", {}), stage: result},
    }


def publish_node(state):
    stage = "publish"
    if not ensure_stage(state, stage):
        return {"current_stage": stage}
    _emit("stage_started", state, stage)
    try:
        result = content_service.run_publish(
            generate_cover=state.get("generate_cover", True),
            trace_id=state.get("trace_id"),
        )
    except Exception as exc:  # noqa: BLE001
        return _failure(state, stage, exc)
    _emit("stage_finished", state, stage, result=result)
    return {
        "current_stage": stage,
        "results": {**state.get("results", {}), stage: result},
        "publish_blocked": bool((result or {}).get("blocked")),
    }


def fail_node(state):
    """统一失败处理：写 task_run failed 记录；续跑/停止由 route_after_fail 决定。"""
    stage = state.get("current_stage")
    message = (state.get("errors") or {}).get(stage or "")
    try:
        now = datetime.now()
        with get_engine().begin() as conn:
            task_repo.insert_task_run(
                conn,
                stage=stage,
                started_at=now,
                trace_id=state.get("trace_id") or uuid.uuid4().hex,
                status="failed",
                input_summary=f"stage={stage}",
                output_summary=message or "",
                finished_at=now,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("fail_node 写 task_run 失败：%s", exc)
    # 不重复写 current_stage：失败阶段已由 _failure 写入，避免 LastValue 通道同一步内重复更新
    return None
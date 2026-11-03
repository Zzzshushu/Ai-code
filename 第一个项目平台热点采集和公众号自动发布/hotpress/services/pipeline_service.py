"""管线编排 Service：任务快照、后台执行与采集平台暂停状态。

阶段二：执行从线性 for 循环切换为 LangGraph 状态图（`graph/pipeline_graph.py` 一次性构建，
所有运行共享，`job_id` 作 `thread_id`）；快照仍由阶段事件回调更新 `_PIPELINE_JOBS`
（持 `_PIPELINE_LOCK`），前端轮询契约不变。
阶段三：默认检查点切 SqliteSaver（`data/graph_checkpoints.sqlite`）；开放 `allow_regenerate` /
`max_regenerate_rounds` 参数（闸门拦截回 generate 重生成，达上限即停）；新增 `run_scheduled_stage`
（cron 单阶段子图入口）与 `resume_job`（同一 `thread_id` 从检查点续跑）。
"""
import copy
import logging
import threading
import uuid
from datetime import datetime
from typing import Any

from langgraph.errors import EmptyInputError

from hotpress.config import settings
from hotpress.errors import humanize_exception
from hotpress.graph import checkpointer, events as graph_events
from hotpress.graph.pipeline_graph import build_graph
from hotpress.graph.stages import STAGE_LABELS
from hotpress.pipeline import get_platform_states, reset_platform_pause

logger = logging.getLogger("hotpress.pipeline_service")

_PIPELINE_JOBS: dict[str, dict[str, Any]] = {}
_PIPELINE_LOCK = threading.Lock()
_PIPELINE_STEP_DEFS = STAGE_LABELS
PIPELINE_PLATFORMS = {"github", "v2ex", "bilibili", "zhihu"}
_PIPELINE_PLATFORMS = PIPELINE_PLATFORMS

_GRAPH = None
_GRAPH_LOCK = threading.Lock()


def _expand_pipeline_steps(stages: list[str]) -> list[str]:
    selected = set(stages)
    steps = []
    if "collect" in selected:
        steps.append("collect")
    if "analysis" in selected:
        steps.append("analysis")
    if "content" in selected:
        steps.extend(["generate", "gate", "publish"])
    return steps


def _normalize_pipeline_platforms(platforms: list[str]) -> list[str] | None:
    """清洗前端传入的平台列表；返回 None 表示使用全部平台。"""
    selected = [p.strip().lower() for p in platforms if p and p.strip()]
    if not selected:
        return None
    valid = [p for p in selected if p in _PIPELINE_PLATFORMS]
    return valid or None


def _pipeline_snapshot(job: dict[str, Any]) -> dict[str, Any]:
    snapshot = copy.deepcopy(job)
    steps = snapshot.get("steps", [])
    if steps:
        completed = sum(1 for step in steps if step["status"] == "completed")
        running = sum(1 for step in steps if step["status"] == "running")
        snapshot["progress"] = round(100 * (completed + 0.5 * running) / len(steps))
    else:
        snapshot["progress"] = 0
    return snapshot


def _update_pipeline_job(job_id: str, **fields: Any) -> None:
    with _PIPELINE_LOCK:
        job = _PIPELINE_JOBS.get(job_id)
        if not job:
            return
        job.update(fields)
        job["updated_at"] = datetime.now().isoformat(timespec="seconds")


def _update_pipeline_step(job_id: str, step_id: str, **fields: Any) -> None:
    with _PIPELINE_LOCK:
        job = _PIPELINE_JOBS.get(job_id)
        if not job:
            return
        for step in job["steps"]:
            if step["id"] == step_id:
                step.update(fields)
                break
        job["updated_at"] = datetime.now().isoformat(timespec="seconds")


def _get_graph():
    """全进程共享一张图：固定拓扑一次构建，默认 SqliteSaver 并存多 job 的 thread_id。"""
    global _GRAPH
    if _GRAPH is None:
        with _GRAPH_LOCK:
            if _GRAPH is None:
                _GRAPH = build_graph(checkpointer=checkpointer.default_saver())
    return _GRAPH


def _on_graph_event(event: str, **payload: Any) -> None:
    """阶段事件 → 快照更新（节点不直接写全局变量）。"""
    job_id = payload.get("job_id")
    stage = payload.get("stage")
    if not job_id or not stage:
        return
    now = datetime.now().isoformat(timespec="seconds")
    if event == "stage_started":
        _update_pipeline_step(job_id, stage, status="running", started_at=now)
    elif event == "stage_finished":
        _update_pipeline_step(
            job_id, stage, status="completed", result=payload.get("result"), finished_at=now
        )
    elif event == "stage_failed":
        message = payload.get("message") or "阶段执行失败"
        _update_pipeline_step(job_id, stage, status="failed", error=message, finished_at=now)
        _update_pipeline_job(job_id, status="failed", error=message, finished_at=now)


graph_events.set_reporter(_on_graph_event)


def _make_state(
    *,
    job_id: str,
    steps: list[str],
    limit: int,
    top_n: int,
    platforms: list[str] | None,
    min_match_score: float | None,
    generate_cover: bool,
    continue_on_error: bool,
    allow_regenerate: bool,
    max_regenerate_rounds: int,
) -> dict[str, Any]:
    return {
        "trace_id": job_id,
        "job_id": job_id,
        "stages": list(steps),
        "steps": list(steps),
        "platforms": platforms,
        "limit": limit,
        "top_n": top_n,
        "min_match_score": min_match_score,
        "generate_cover": generate_cover,
        "continue_on_error": continue_on_error,
        "allow_regenerate": allow_regenerate,
        "max_regenerate_rounds": max_regenerate_rounds,
        "regenerate_count": 0,
        "results": {},
        "errors": {},
        "current_stage": None,
        "failed": False,
        "publish_blocked": False,
    }


def _run_pipeline_job(
    job_id: str,
    steps: list[str],
    limit: int,
    top_n: int,
    platforms: list[str] | None = None,
    min_match_score: float | None = None,
    generate_cover: bool = True,
    continue_on_error: bool = False,
    remark: str = "",
    allow_regenerate: bool = False,
    max_regenerate_rounds: int = 2,
) -> None:
    _update_pipeline_job(job_id, status="running")
    state = _make_state(
        job_id=job_id,
        steps=steps,
        limit=limit,
        top_n=top_n,
        platforms=platforms,
        min_match_score=min_match_score,
        generate_cover=generate_cover,
        continue_on_error=continue_on_error,
        allow_regenerate=allow_regenerate,
        max_regenerate_rounds=max_regenerate_rounds,
    )
    config = {"configurable": {"thread_id": job_id}}
    try:
        final = _get_graph().invoke(state, config)
    except Exception as exc:  # noqa: BLE001
        message = humanize_exception(exc, "管线执行")
        _update_pipeline_job(
            job_id,
            status="failed",
            error=message,
            finished_at=datetime.now().isoformat(timespec="seconds"),
        )
        return

    now = datetime.now().isoformat(timespec="seconds")
    if final.get("failed") and not continue_on_error:
        # 阶段失败事件已把 job 置为 failed，这里只补齐结束时间
        _update_pipeline_job(job_id, finished_at=now)
    else:
        _update_pipeline_job(job_id, status="completed", finished_at=now)


def start_job(
    steps: list[str],
    limit: int | None = None,
    top_n: int = 3,
    platforms: list[str] | None = None,
    min_match_score: float | None = None,
    generate_cover: bool = True,
    continue_on_error: bool = False,
    remark: str = "",
    allow_regenerate: bool = False,
    max_regenerate_rounds: int = 2,
) -> dict[str, Any]:
    """创建并启动后台管线任务；已有运行中任务时直接复用。"""
    limit = limit or settings.default_limit
    max_regenerate_rounds = max(1, int(max_regenerate_rounds or 2))
    platforms = _normalize_pipeline_platforms(platforms or [])

    with _PIPELINE_LOCK:
        active_id = next(
            (job_id for job_id, job in _PIPELINE_JOBS.items() if job["status"] == "running"),
            None,
        )
        if active_id:
            return {"ok": True, "job_id": active_id, "status": "running", "reused": True}

        job_id = uuid.uuid4().hex
        now = datetime.now().isoformat(timespec="seconds")
        _PIPELINE_JOBS[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "remark": remark or "",
            "steps": [
                {
                    "id": step_id,
                    "label": _PIPELINE_STEP_DEFS[step_id],
                    "status": "pending",
                    "started_at": None,
                    "finished_at": None,
                    "result": None,
                    "error": None,
                }
                for step_id in steps
            ],
            "error": None,
            "created_at": now,
            "updated_at": now,
            "finished_at": None,
        }

        finished_jobs = [
            key for key, job in _PIPELINE_JOBS.items()
            if job["status"] in {"completed", "failed"}
        ]
        if len(finished_jobs) > 50:
            for key in finished_jobs[:len(finished_jobs) - 50]:
                _PIPELINE_JOBS.pop(key, None)

    worker = threading.Thread(
        target=_run_pipeline_job,
        args=(
            job_id,
            steps,
            limit,
            top_n,
            platforms,
            min_match_score,
            generate_cover,
            continue_on_error,
            remark,
            allow_regenerate,
            max_regenerate_rounds,
        ),
        daemon=True,
    )
    worker.start()
    return {"ok": True, "job_id": job_id, "status": "queued", "reused": False}


def run_scheduled_stage(stage: str) -> dict[str, Any]:
    """调度入口：同步执行单阶段子图，返回 final state（cron 复用，不建任务快照）。"""
    if stage not in _PIPELINE_STEP_DEFS:
        raise ValueError(f"未知调度阶段: {stage}")
    job_id = f"sched-{stage}-{uuid.uuid4().hex}"
    state = _make_state(
        job_id=job_id,
        steps=[stage],
        limit=settings.default_limit,
        top_n=3,
        platforms=None,
        min_match_score=None,
        generate_cover=True,
        continue_on_error=False,
        allow_regenerate=False,
        max_regenerate_rounds=2,
    )
    final = _get_graph().invoke(state, {"configurable": {"thread_id": job_id}})
    if final.get("failed"):
        logger.error("调度阶段 %s 失败：%s", stage, (final.get("errors") or {}))
    return final


def resume_job(job_id: str) -> dict[str, Any] | None:
    """从检查点续跑未完成管线（同一 thread_id）；该 thread 无检查点返回 None。"""
    config = {"configurable": {"thread_id": job_id}}
    try:
        final = _get_graph().invoke(None, config)
    except EmptyInputError:
        return None
    except Exception as exc:  # noqa: BLE001
        message = humanize_exception(exc, "管线恢复")
        now = datetime.now().isoformat(timespec="seconds")
        with _PIPELINE_LOCK:
            job = _PIPELINE_JOBS.get(job_id)
            if job:
                job.update(status="failed", error=message, finished_at=now)
                return _pipeline_snapshot(job)
        return {
            "job_id": job_id,
            "status": "failed",
            "error": message,
            "remark": "",
            "steps": [],
            "created_at": now,
            "updated_at": now,
            "finished_at": now,
            "progress": 0,
        }

    now = datetime.now().isoformat(timespec="seconds")
    with _PIPELINE_LOCK:
        job = _PIPELINE_JOBS.get(job_id)
        if not job:
            # 进程重启后 _PIPELINE_JOBS 为空：从 final state 重建快照（尽力而为）
            job = _rebuild_job_from_final(job_id, final, now)
            _PIPELINE_JOBS[job_id] = job
        if final.get("failed") and not final.get("continue_on_error"):
            job["status"] = "failed"
        else:
            job["status"] = "completed"
        job["finished_at"] = now
        job["updated_at"] = now
        return _pipeline_snapshot(job)


def _rebuild_job_from_final(job_id: str, final: dict[str, Any], now: str) -> dict[str, Any]:
    """从图终态重建任务快照（进程重启后恢复用）。"""
    steps = list(final.get("steps") or [])
    results = final.get("results") or {}
    errors = final.get("errors") or {}
    return {
        "job_id": job_id,
        "status": "running",
        "remark": "",
        "steps": [
            {
                "id": step_id,
                "label": _PIPELINE_STEP_DEFS.get(step_id, step_id),
                "status": (
                    "failed" if step_id in errors
                    else "completed" if step_id in results
                    else "pending"
                ),
                "started_at": None,
                "finished_at": None,
                "result": results.get(step_id),
                "error": errors.get(step_id),
            }
            for step_id in steps
        ],
        "error": (errors or {}).get(next(iter(errors)), None) if errors else None,
        "created_at": now,
        "updated_at": now,
        "finished_at": None,
    }


def get_job(job_id: str) -> dict[str, Any] | None:
    """取任务快照，不存在时返回 None。"""
    with _PIPELINE_LOCK:
        job = _PIPELINE_JOBS.get(job_id)
        if not job:
            return None
        return _pipeline_snapshot(job)


def get_active_job() -> dict[str, Any] | None:
    """取当前排队/运行中的任务快照。"""
    with _PIPELINE_LOCK:
        active_job = next(
            (job for job in _PIPELINE_JOBS.values() if job["status"] in {"queued", "running"}),
            None,
        )
        return _pipeline_snapshot(active_job) if active_job else None


def list_platform_states() -> list[dict[str, Any]]:
    """各采集平台连续失败次数与暂停状态。"""
    return get_platform_states(sorted(PIPELINE_PLATFORMS))


def resume_platform(platform: str) -> dict[str, Any]:
    """人工恢复被自动暂停的平台采集。"""
    return reset_platform_pause(platform)
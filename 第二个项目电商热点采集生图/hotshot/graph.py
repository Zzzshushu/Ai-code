# -*- coding: utf-8 -*-
"""LangGraph 编排版管线。

stage_* 阶段函数原样作为节点，构成线性 DAG：
    collect -> images -> analyze -> trend -> genimage -> review -> report -> export

review 后带一条回绕边：闸门有拦截且还没用完回绕次数时 review -> regen -> review（换提示词重出）。

与顺序编排（pipeline.run）行为一致：单阶段失败经 _run_stage 记录后不中断整条链，
outcome 通过 on_stage 回调实时上报（供 Web UI 进度展示）。
"""
import logging
import uuid
from typing import Callable, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from hotshot import pipeline, prompts
from hotshot.config import settings
from hotshot.db import get_engine
from hotshot.pipeline import _run_stage
from hotshot.sources import DEFAULT_SOURCE

logger = logging.getLogger("hotshot.graph")


class PipelineState(TypedDict, total=False):
    """跨节点共享状态：ctx 与顺序版一致，阶段结果/错误都在里面。"""

    ctx: dict
    outcomes: dict
    on_stage: Optional[Callable]

    source: str
    limit: int
    category: Optional[str]
    scenes: list[str]
    scene_limit: int
    use_cache: bool
    trace_id: Optional[str]
    source_path: Optional[str]
    reanalyze: bool
    clean_text: bool
    reclean: bool
    model: Optional[str]
    variants: int
    trend_category: Optional[str]
    trend_force: bool
    style_desc: Optional[str]
    creative: bool
    auto_scene: bool
    brief: bool
    gate: bool
    max_rewind: int
    rewind: int


def _notify(state: PipelineState, stage: str, outcome: dict) -> None:
    state["outcomes"][stage] = outcome
    on_stage = state.get("on_stage")
    if on_stage:
        on_stage(stage, outcome)


def node_collect(state: PipelineState) -> dict:
    engine = get_engine()
    ctx = state["ctx"]
    outcome = _run_stage(
        engine, ctx, "collect",
        lambda: pipeline.stage_collect(engine, ctx, state["source"], state["limit"], state["category"]),
        f"source={state['source']} limit={state['limit']}",
    )
    _notify(state, "collect", outcome)
    return {"ctx": ctx}


def node_images(state: PipelineState) -> dict:
    engine = get_engine()
    ctx = state["ctx"]
    outcome = _run_stage(
        engine, ctx, "images",
        lambda: pipeline.stage_images(engine, ctx, clean_text=state["clean_text"],
                                      reclean=state["reclean"]),
        "下载商品图",
    )
    _notify(state, "images", outcome)
    return {"ctx": ctx}


def node_analyze(state: PipelineState) -> dict:
    engine = get_engine()
    ctx = state["ctx"]
    outcome = _run_stage(engine, ctx, "analyze",
                         lambda: pipeline.stage_analyze(engine, ctx, state["reanalyze"]),
                         "视觉模型分析")
    _notify(state, "analyze", outcome)
    return {"ctx": ctx}


def node_trend(state: PipelineState) -> dict:
    engine = get_engine()
    ctx = state["ctx"]
    outcome = _run_stage(
        engine, ctx, "trend",
        lambda: pipeline.stage_trend(engine, ctx, state["trend_category"], state["trend_force"]),
        f"品类={state['trend_category'] or '-'}",
    )
    _notify(state, "trend", outcome)
    return {"ctx": ctx}


def node_genimage(state: PipelineState) -> dict:
    engine = get_engine()
    ctx = state["ctx"]
    model = state.get("model") or settings.image_model
    outcome = _run_stage(
        engine, ctx, "genimage",
        lambda: pipeline.stage_genimage(
            engine, ctx, state["scenes"], state["use_cache"], state["model"],
            state["variants"], creative=bool(state["creative"]), style_desc=state["style_desc"],
            auto_scene=bool(state.get("auto_scene", True)),
            brief=bool(state.get("brief", True)),
            gate=bool(state.get("gate", True)),
        ),
        f"场景={','.join(state['scenes'])} 模型={model}",
    )
    _notify(state, "genimage", outcome)
    return {"ctx": ctx}


def node_review(state: PipelineState) -> dict:
    engine = get_engine()
    ctx = state["ctx"]
    outcome = _run_stage(engine, ctx, "review",
                         lambda: pipeline.stage_review(engine, ctx), "质量闸门")
    _notify(state, "review", outcome)
    return {"ctx": ctx}


def node_regen(state: PipelineState) -> dict:
    """闸门回绕重生：质量闸门有拦截产物时，换提示词重出一版再送闸门。"""
    engine = get_engine()
    ctx = state["ctx"]
    attempt = int(state.get("rewind") or 0) + 1
    outcome = _run_stage(engine, ctx, "regen",
                         lambda: pipeline.stage_regen_blocked(engine, ctx, attempt=attempt),
                         f"闸门回绕第 {attempt} 轮")
    _notify(state, "regen", outcome)
    return {"ctx": ctx, "rewind": attempt}


def route_after_review(state: PipelineState) -> str:
    """回绕条件：闸门有拦截 且 还没用完回绕次数 → 重生；否则去报告。"""
    outcome = (state.get("outcomes") or {}).get("review") or {}
    blocked = int(outcome.get("blocked") or 0)
    used = int(state.get("rewind") or 0)
    limit = int(state.get("max_rewind") or 0)
    return "regen" if blocked > 0 and used < limit else "report"


def node_report(state: PipelineState) -> dict:
    engine = get_engine()
    ctx = state["ctx"]
    outcome = _run_stage(engine, ctx, "report",
                         lambda: pipeline.stage_report(engine, ctx), "生成对比页")
    _notify(state, "report", outcome)
    return {"ctx": ctx}


def node_export(state: PipelineState) -> dict:
    engine = get_engine()
    ctx = state["ctx"]
    outcome = _run_stage(engine, ctx, "export",
                         lambda: pipeline.stage_export(engine, ctx), "打包已审核产物")
    _notify(state, "export", outcome)
    return {"ctx": ctx}


def build_graph():
    builder = StateGraph(PipelineState)
    builder.add_node("collect", node_collect)
    builder.add_node("images", node_images)
    builder.add_node("analyze", node_analyze)
    builder.add_node("trend", node_trend)
    builder.add_node("genimage", node_genimage)
    builder.add_node("review", node_review)
    builder.add_node("regen", node_regen)
    builder.add_node("report", node_report)
    builder.add_node("export", node_export)
    builder.add_edge(START, "collect")
    builder.add_edge("collect", "images")
    builder.add_edge("images", "analyze")
    builder.add_edge("analyze", "trend")
    builder.add_edge("trend", "genimage")
    builder.add_edge("genimage", "review")
    builder.add_conditional_edges("review", route_after_review,
                                  {"regen": "regen", "report": "report"})
    builder.add_edge("regen", "review")
    builder.add_edge("report", "export")
    builder.add_edge("export", END)
    return builder.compile()


APP = build_graph()


def run_graph(*, source=DEFAULT_SOURCE, limit=3, category=None, scenes=None, scene_limit=2,
              use_cache=True, trace_id=None, source_path=None, on_stage=None, reanalyze=False,
              clean_text=False, reclean=False, model=None, variants=1,
              trend_category=None, trend_force=False, style_desc=None, creative=True,
              auto_scene=True, brief=True, gate=True, max_rewind=1) -> dict:
    """LangGraph 编排入口：签名与 pipeline.run 保持一致，返回 ctx（含各阶段结果与错误）。"""
    # 借鉴式创作：参考图取自本轮选中的数据源，不再固定改源（同 pipeline.run 的说明）
    creative = bool(creative and style_desc)
    if creative:
        trend_category = trend_category or category
        if trend_category:
            trend_force = True
    scene_keys = list(scenes or prompts.DEFAULT_SCENES)[:scene_limit]
    ctx = {
        "trace_id": trace_id or uuid.uuid4().hex[:12],
        "products": [], "images": [], "assets": [], "analysis": {}, "trend": {}, "errors": {},
    }
    ctx["params"] = {
        "source": source, "limit": limit, "category": category, "scenes": scene_keys,
        "scene_limit": scene_limit, "use_cache": use_cache, "reanalyze": reanalyze,
        "clean_text": clean_text, "reclean": reclean, "model": model, "variants": variants,
        "trend_category": trend_category, "trend_force": trend_force, "style_desc": style_desc,
        "creative": creative, "auto_scene": auto_scene, "brief": brief, "gate": gate,
        "max_rewind": max_rewind,
    }
    initial: PipelineState = {
        "ctx": ctx, "outcomes": {}, "on_stage": on_stage,
        "source": source, "limit": limit, "category": category, "scenes": scene_keys,
        "scene_limit": scene_limit, "use_cache": use_cache, "trace_id": ctx["trace_id"],
        "source_path": source_path, "reanalyze": reanalyze, "clean_text": clean_text,
        "reclean": reclean, "model": model, "variants": variants,
        "trend_category": trend_category, "trend_force": trend_force,
        "style_desc": style_desc, "creative": creative, "auto_scene": auto_scene,
        "brief": brief,
        "gate": gate,
        "max_rewind": max_rewind,
        "rewind": 0,
    }
    APP.invoke(initial)
    return ctx

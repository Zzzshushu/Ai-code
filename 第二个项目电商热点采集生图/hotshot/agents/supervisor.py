"""SupervisorAgent：多 agent 编排入口。

用文本模型把用户目标规划成「按序执行哪些专职 agent + 每步附言」，再逐个派发；
质检拦截时按闸门原因触发 regen 回绕（与顺序版语义一致）。模型不可用或规划失败
时自动退化为固定阶段顺序，保证管线照常跑通。
"""
import json
import logging
import uuid

from hotshot import pipeline, prompts
from hotshot.agents.base import parse_json
from hotshot.agents.llm import ChatClient
from hotshot.agents.workers import build_workers
from hotshot.db import get_engine
from hotshot.sources import DEFAULT_SOURCE

logger = logging.getLogger("hotshot.agents.supervisor")

CANONICAL = ("collect", "images", "analyze", "trend", "genimage", "review", "report", "export")

SYSTEM = """你是电商营销物料生产线的多 agent 协调者（Supervisor）。

你有 8 个专职 agent 可用：
collect(采集)、images(图片下载清洗)、analyze(视觉卖点分析)、trend(品类爆款共性)、
genimage(批量生图)、review(质量闸门)、report(对比报告)、export(打包导出)。

数据依赖固定为：collect -> images -> analyze -> trend -> genimage -> review -> report -> export。
你的职责是给每个 agent 写一句它本步要特别注意的 note（可留空），并按依赖顺序规划执行。
只输出 JSON（不要额外说明文字），格式：
{"steps":[{"agent":"collect","note":"..."},{"agent":"images"},...]}
"""

PLAN_PROMPT = """请根据下面的用户目标，按 collect->images->analyze->trend->genimage->review->report->export 的顺序，
为每个 agent 写一句本步注意点（没有就留空），并输出步骤 JSON。
注意：每个 agent 都要出现一次；不要改动顺序；不要发明新的 agent 名。

用户目标：{goal}
"""


def _build_goal(params: dict) -> str:
    parts = [f"从 {params.get('source', DEFAULT_SOURCE)} 采集最多 {params.get('limit', 3)} 个商品"]
    if params.get("category"):
        parts.append(f"类目/关键词为「{params['category']}」")
    if params.get("style_desc"):
        parts.append(f"用户需求描述：「{params['style_desc']}」")
    scenes = params.get("scenes") or []
    parts.append(f"生成场景：{', '.join(scenes) if scenes else '由模型自动选择'}")
    return "；".join(parts) + "。"


class Supervisor:
    def __init__(self, llm=None):
        self.llm = llm or ChatClient()
        self.engine = None
        self.ctx = None

    def plan(self, goal: str) -> list[dict]:
        """产出按依赖顺序排好的执行计划（每步带 note）。规划失败时退化为默认计划。"""
        default = [{"agent": name, "note": ""} for name in CANONICAL]
        if not self.llm.available():
            return default
        try:
            raw = self.llm.complete(SYSTEM, PLAN_PROMPT.format(goal=goal), max_tokens=700)
            data = parse_json(raw)
            steps = data.get("steps") or []
        except Exception as exc:  # noqa: BLE001
            logger.warning("监督者规划失败，退回默认计划：%s", exc)
            return default
        if not steps:
            return default
        notes = {}
        known = set(CANONICAL)
        for step in steps:
            if isinstance(step, dict) and step.get("agent") in known:
                notes[step["agent"]] = str(step.get("note") or "").strip()
        return [{"agent": name, "note": notes.get(name, "")} for name in CANONICAL]

    def execute(self, workers: dict, plan: list[dict], on_stage=None, max_rewind=1) -> dict:
        """按计划派发 worker，收集汇报；review 拦截后按预算触发 regen 回绕。"""
        transcripts = []
        rewind_left = max(0, int(max_rewind or 0))
        for step in plan:
            worker = workers[step["agent"]]
            result = worker.execute(note=step.get("note"))
            if on_stage:
                on_stage(result["stage"], result["outcome"])
            transcripts.append({"agent": step["agent"], "summary": result["summary"]})
            if result["stage"] == "review":
                blocked = int(result["outcome"].get("blocked") or 0)
                for attempt in range(1, rewind_left + 1):
                    if blocked <= 0:
                        break
                    regen_outcome = pipeline._run_stage(
                        self.engine, self.ctx, "regen",
                        lambda a=attempt: pipeline.stage_regen_blocked(self.engine, self.ctx, attempt=a),
                        f"闸门回绕第 {attempt} 轮（agent 调度）")
                    if on_stage:
                        on_stage("regen", regen_outcome)
                    if not regen_outcome.get("regenerated"):
                        break
                    review_outcome = pipeline._run_stage(
                        self.engine, self.ctx, "review",
                        lambda: pipeline.stage_review(self.engine, self.ctx),
                        f"质量闸门（第 {attempt} 轮重生后）")
                    if on_stage:
                        on_stage("review", review_outcome)
                    blocked = int(review_outcome.get("blocked") or 0)
        self.ctx["agent_transcript"] = transcripts
        return self.ctx


def run_agents(*, source=DEFAULT_SOURCE, limit=3, category=None, scenes=None, scene_limit=2,
               use_cache=True, trace_id=None, source_path=None, on_stage=None, reanalyze=False,
               clean_text=False, reclean=False, model=None, variants=1,
               trend_category=None, trend_force=False, style_desc=None, creative=True,
               auto_scene=True, brief=True, gate=True, max_rewind=1) -> dict:
    """多 agent 编排入口：签名与 pipeline.run 对齐，返回 ctx（含各阶段结果与错误）。"""
    engine = get_engine()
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

    llm = ChatClient()
    workers = build_workers(engine, ctx, ctx["params"], llm)
    supervisor = Supervisor(llm)
    supervisor.engine = engine
    supervisor.ctx = ctx
    goal = _build_goal(ctx["params"])
    plan = supervisor.plan(goal)
    ctx["agent_plan"] = plan
    logger.info("多 agent 计划：%s", json.dumps(plan, ensure_ascii=False))
    return supervisor.execute(workers, plan, on_stage=on_stage, max_rewind=max_rewind)

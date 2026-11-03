"""专职 worker agent：每个 agent 只负责一个管线阶段，持有该阶段工具并向上回报摘要。

执行层复用 pipeline.stage_*（保留落库/断点/成本闸门/内容安全等既有语义）；
LLM 只在阶段跑完后做一次「结果摘要 + 风险提炼」，供 SupervisorAgent 决定下一步。
文本模型不可用时摘要自动退化为结构化字段拼接，不影响执行本身。
"""
import json
import logging

from hotshot import pipeline
from hotshot.sources import DEFAULT_SOURCE

logger = logging.getLogger("hotshot.agents.workers")

ROLE_PROMPTS = {
    "collect": "你是采集 agent：负责从指定平台抓取并入库商品。关注拿到多少商品、是否被平台暂停或触发风控。",
    "images": "你是图片 agent：负责下载/校验/归一化商品主图并擦除包装文字。关注下载成功数、失败数与擦字失败数。",
    "analyze": "你是视觉分析 agent：负责让多模态模型看图提炼卖点与拍摄场景。关注分析覆盖数与失败降级情况。",
    "trend": "你是品类趋势 agent：负责从一组爆款图里提炼共同风格/配色/卖点。关注是否产出有效共性。",
    "genimage": "你是生图 agent：负责按提示词批量生成营销图并写缓存。关注出图数、缓存命中、被预算/熔断拦截的数量。",
    "review": "你是质检 agent：负责对生成图跑质量闸门。关注通过/拦截数量与拦截原因。",
    "regen": "你是重生 agent：负责把被质检拦下的图按修正提示词重新生成一版。",
    "report": "你是报告 agent：负责生成原图/生成图左右对比的 HTML 报告。",
    "export": "你是导出 agent：负责把已审核通过的产物打包成 zip 并生成清单。",
}


def _plain_summary(stage: str, outcome: dict) -> str:
    if outcome.get("status") == "failed":
        return f"{stage} 失败：{outcome.get('error') or '未知错误'}"
    return f"{stage} 完成：{json.dumps(outcome, ensure_ascii=False, default=str)[:200]}"


class Worker:
    """一个专职 agent：确定性执行自己的阶段，再用文本模型向协调者汇报。"""

    def __init__(self, name, stage, func, engine, ctx, llm=None):
        self.name = name
        self.stage = stage
        self.func = func
        self.engine = engine
        self.ctx = ctx
        self.llm = llm
        self.system = ROLE_PROMPTS.get(name, f"你是 {name} agent，负责 {stage} 阶段。")

    def execute(self, note: str = "") -> dict:
        outcome = pipeline._run_stage(
            self.engine, self.ctx, self.stage, self.func, f"agent:{self.name}")
        summary = self.summarize(outcome, note)
        return {"agent": self.name, "stage": self.stage,
                "outcome": outcome, "summary": summary}

    def summarize(self, outcome: dict, note: str = "") -> str:
        fallback = _plain_summary(self.stage, outcome)
        if not (self.llm and self.llm.available()):
            return fallback
        user = (
            f"阶段执行结果（JSON）：{json.dumps(outcome, ensure_ascii=False, default=str)}\n"
            + (f"协调者附言：{note}\n" if note else "")
            + "请用 1~2 句话向协调者汇报：本阶段结果、是否有关键问题或需要后续处理的事项。只输出汇报文字。"
        )
        try:
            text = self.llm.complete(self.system, user, max_tokens=300)
        except Exception as exc:  # noqa: BLE001
            logger.warning("worker %s 摘要失败：%s", self.name, exc)
            return fallback
        return text or fallback


def build_workers(engine, ctx, params: dict, llm=None) -> dict:
    """按参数把 8 个专职 worker 建出来（regen 不在内，由协调者按需触发）。"""
    workers = {}

    def add(name, stage, func):
        workers[name] = Worker(name, stage, func, engine, ctx, llm)

    add("collect", "collect",
        lambda: pipeline.stage_collect(engine, ctx, params.get("source", DEFAULT_SOURCE),
                                       params.get("limit", 3), params.get("category")))
    add("images", "images",
        lambda: pipeline.stage_images(engine, ctx, clean_text=bool(params.get("clean_text")),
                                      reclean=bool(params.get("reclean"))))
    add("analyze", "analyze",
        lambda: pipeline.stage_analyze(engine, ctx, bool(params.get("reanalyze"))))
    add("trend", "trend",
        lambda: pipeline.stage_trend(engine, ctx, params.get("trend_category"),
                                     bool(params.get("trend_force"))))
    add("genimage", "genimage",
        lambda: pipeline.stage_genimage(
            engine, ctx, list(params.get("scenes") or []), params.get("use_cache", True),
            params.get("model"), int(params.get("variants") or 1),
            creative=bool(params.get("creative")), style_desc=params.get("style_desc"),
            auto_scene=bool(params.get("auto_scene", True)),
            brief=bool(params.get("brief", True)), gate=bool(params.get("gate", True))))
    add("review", "review", lambda: pipeline.stage_review(engine, ctx))
    add("report", "report", lambda: pipeline.stage_report(engine, ctx))
    add("export", "export", lambda: pipeline.stage_export(engine, ctx))
    return workers

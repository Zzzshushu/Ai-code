# -*- coding: utf-8 -*-
"""多 agent 编排：规划降级、worker 执行复用 stage、质检回绕派发。"""
import unittest
from unittest import mock

from hotshot import pipeline
from hotshot.agents.supervisor import CANONICAL, Supervisor, _build_goal
from hotshot.agents.workers import build_workers


class NullLLM:
    """离线 LLM：available 为 False，触发所有降级路径。"""

    def available(self):
        return False

    def complete(self, *args, **kwargs):
        return ""

    def chat(self, *args, **kwargs):
        return {"content": "", "tool_calls": []}


class FakeWorker:
    def __init__(self, name, outcome):
        self.name = name
        self.outcome = outcome

    def execute(self, note=""):
        return {"agent": self.name, "stage": self.name,
                "outcome": self.outcome, "summary": f"{self.name}-summary"}


class SupervisorPlanTest(unittest.TestCase):

    def test_plan_falls_back_to_canonical_without_llm(self):
        plan = Supervisor(llm=NullLLM()).plan("采集女鞋并生成营销图")
        self.assertEqual([step["agent"] for step in plan], list(CANONICAL))

    def test_plan_merges_llm_notes_and_keeps_order(self):
        class StubLLM(NullLLM):
            def available(self):
                return True

            def complete(self, *args, **kwargs):
                return ('{"steps":[{"agent":"genimage","note":"注意白底"},'
                        '{"agent":"collect","note":"抓女鞋"}]}')

        plan = Supervisor(llm=StubLLM()).plan("采集女鞋")
        self.assertEqual([step["agent"] for step in plan], list(CANONICAL))
        by_name = {step["agent"]: step["note"] for step in plan}
        self.assertEqual(by_name["collect"], "抓女鞋")
        self.assertEqual(by_name["genimage"], "注意白底")


class BuildGoalTest(unittest.TestCase):

    def test_goal_includes_source_category_and_scenes(self):
        goal = _build_goal({"source": "suning", "limit": 3, "category": "女鞋",
                            "style_desc": "", "scenes": ["white", "studio"]})
        self.assertIn("suning", goal)
        self.assertIn("女鞋", goal)
        self.assertIn("white", goal)


class WorkerExecutionTest(unittest.TestCase):

    def test_worker_executes_stage_and_summarizes_offline(self):
        workers = build_workers(object(), {}, {"source": "csv", "limit": 2,
                                               "scenes": ["white"]}, llm=NullLLM())
        self.assertEqual(set(workers),
                         {"collect", "images", "analyze", "trend", "genimage",
                          "review", "report", "export"})
        with mock.patch("hotshot.pipeline._run_stage",
                        return_value={"status": "ok", "rows": 0}) as run_stage:
            result = workers["collect"].execute()
        self.assertTrue(run_stage.called)
        self.assertEqual(result["stage"], "collect")
        self.assertIn("collect 完成", result["summary"])


class SupervisorExecuteTest(unittest.TestCase):

    def test_regen_review_rewind_when_blocked(self):
        sup = Supervisor(llm=NullLLM())
        sup.engine = object()
        sup.ctx = {}
        workers = {
            "collect": FakeWorker("collect", {"status": "ok"}),
            "review": FakeWorker("review", {"status": "ok", "blocked": 1}),
        }
        plan = [{"agent": "collect", "note": ""}, {"agent": "review", "note": ""}]
        side_effects = [{"status": "ok", "regenerated": 1}, {"status": "ok", "blocked": 0}]
        with mock.patch("hotshot.pipeline._run_stage", side_effect=side_effects) as run_stage:
            sup.execute(workers, plan, on_stage=None, max_rewind=1)
        self.assertEqual(run_stage.call_count, 2)
        self.assertEqual([item["agent"] for item in sup.ctx["agent_transcript"]],
                         ["collect", "review"])


class PipelineAgentsBranchTest(unittest.TestCase):

    def test_pipeline_delegates_to_run_agents(self):
        with mock.patch("hotshot.agents.run_agents",
                        return_value={"trace_id": "t-agents"}) as run_agents:
            ctx = pipeline.run(source="csv", limit=1, orchestrator="agents")
        run_agents.assert_called_once()
        self.assertEqual(ctx["trace_id"], "t-agents")


if __name__ == "__main__":
    unittest.main()
"""阶段二：LangGraph 状态图行为测试（隔离，mock 阶段 Service）。"""
import unittest
import uuid
from unittest.mock import Mock, patch

from langgraph.checkpoint.memory import MemorySaver

from hotpress.graph import nodes, stages
from hotpress.graph.pipeline_graph import build_graph

ALL_STAGES = list(stages.CHAIN)


def base_state(**over):
    state = {
        "trace_id": "t",
        "job_id": "t",
        "stages": list(ALL_STAGES),
        "steps": list(ALL_STAGES),
        "platforms": None,
        "limit": 20,
        "top_n": 3,
        "min_match_score": None,
        "generate_cover": True,
        "continue_on_error": False,
        "allow_regenerate": False,
        "max_regenerate_rounds": 2,
        "regenerate_count": 0,
        "results": {},
        "errors": {},
        "current_stage": None,
        "failed": False,
        "publish_blocked": False,
    }
    state.update(over)
    return state


class GraphFlowTest(unittest.TestCase):
    def setUp(self):
        self.graph = build_graph(checkpointer=MemorySaver())

    def _invoke(self, state):
        return self.graph.invoke(
            state, {"configurable": {"thread_id": uuid.uuid4().hex}}
        )

    @patch.object(nodes.collect_service, "run_once", return_value={"ok": 3})
    @patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1})
    @patch.object(nodes.content_service, "run_generation", return_value={"created_articles": 1})
    @patch.object(nodes.content_service, "run_gate", return_value={"passed": 1, "blocked": 0})
    @patch.object(nodes.content_service, "run_publish", return_value={"created_publish_records": 1})
    def test_full_flow_runs_all_stages(self, publish, gate, generation, analysis, collect):
        final = self._invoke(base_state())
        self.assertFalse(final["failed"])
        self.assertEqual(set(final["results"]), set(ALL_STAGES))
        collect.assert_called_once()
        analysis.assert_called_once()
        generation.assert_called_once()
        gate.assert_called_once()
        publish.assert_called_once()
        self.assertFalse(final["publish_blocked"])

    @patch.object(nodes.content_service, "run_publish", return_value={"ok": True})
    @patch.object(nodes.content_service, "run_gate", return_value={"passed": 1, "blocked": 0})
    @patch.object(nodes.content_service, "run_generation", return_value={"created_articles": 1})
    @patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1})
    @patch.object(nodes.collect_service, "run_once", return_value={"ok": 1})
    def test_analysis_only_skips_other_stages(self, collect, analysis, generation, gate, publish):
        final = self._invoke(base_state(steps=["analysis"], stages=["analysis"]))
        collect.assert_not_called()
        generation.assert_not_called()
        gate.assert_not_called()
        publish.assert_not_called()
        analysis.assert_called_once()
        self.assertEqual(set(final["results"]), {"analysis"})

    @patch.object(nodes.task_repo, "insert_task_run")
    @patch.object(nodes.content_service, "run_publish", return_value={"ok": True})
    @patch.object(nodes.content_service, "run_gate", return_value={"passed": 0, "blocked": 0})
    @patch.object(nodes.content_service, "run_generation", side_effect=RuntimeError("生成失败"))
    @patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1})
    @patch.object(nodes.collect_service, "run_once", return_value={"ok": 1})
    def test_generate_failure_stops_without_continue(
        self, collect, analysis, generation, gate, publish, insert_task_run
    ):
        final = self._invoke(base_state(continue_on_error=False))
        self.assertTrue(final["failed"])
        self.assertIn("generate", final["errors"])
        gate.assert_not_called()
        publish.assert_not_called()
        insert_task_run.assert_called_once()

    @patch.object(nodes.task_repo, "insert_task_run")
    @patch.object(nodes.content_service, "run_publish", return_value={"created_publish_records": 1})
    @patch.object(nodes.content_service, "run_gate", return_value={"passed": 1, "blocked": 0})
    @patch.object(nodes.content_service, "run_generation", side_effect=RuntimeError("生成失败"))
    @patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1})
    @patch.object(nodes.collect_service, "run_once", return_value={"ok": 1})
    def test_generate_failure_continues_with_flag(
        self, collect, analysis, generation, gate, publish, insert_task_run
    ):
        final = self._invoke(base_state(continue_on_error=True))
        self.assertTrue(final["failed"])
        self.assertIn("generate", final["errors"])
        gate.assert_called_once()
        publish.assert_called_once()
        self.assertIn("publish", final["results"])

    @patch.object(nodes.content_service, "run_publish", return_value={"created_publish_records": 1})
    @patch.object(nodes.content_service, "run_gate", return_value={"passed": 1, "blocked": 2})
    @patch.object(nodes.content_service, "run_generation", return_value={"created_articles": 1})
    @patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1})
    @patch.object(nodes.collect_service, "run_once", return_value={"ok": 1})
    def test_gate_blocked_without_regenerate_publishes(
        self, collect, analysis, generation, gate, publish
    ):
        final = self._invoke(base_state(allow_regenerate=False))
        publish.assert_called_once()
        self.assertEqual(final["regenerate_count"], 0)

    @patch.object(nodes.content_service, "run_publish", return_value={"created_publish_records": 1})
    @patch.object(
        nodes.content_service,
        "run_gate",
        side_effect=[{"passed": 0, "blocked": 2}, {"passed": 1, "blocked": 0}],
    )
    @patch.object(nodes.content_service, "run_generation", return_value={"created_articles": 1})
    @patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1})
    @patch.object(nodes.collect_service, "run_once", return_value={"ok": 1})
    def test_gate_blocked_with_regenerate_loops_once(
        self, collect, analysis, generation, gate, publish
    ):
        final = self._invoke(base_state(allow_regenerate=True, max_regenerate_rounds=1))
        self.assertEqual(generation.call_count, 2)
        self.assertEqual(final["regenerate_count"], 1)
        publish.assert_called_once()

    @patch.object(nodes.content_service, "run_publish", return_value={"ok": True})
    @patch.object(nodes.content_service, "run_gate", return_value={"passed": 1, "blocked": 0})
    @patch.object(nodes.content_service, "run_generation", return_value={"created_articles": 1})
    @patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1})
    @patch.object(nodes.collect_service, "run_once", return_value={"ok": 1})
    def test_collect_only_skips_other_stages(self, collect, analysis, generation, gate, publish):
        final = self._invoke(base_state(steps=["collect"], stages=["collect"]))
        collect.assert_called_once()
        analysis.assert_not_called()
        generation.assert_not_called()
        gate.assert_not_called()
        publish.assert_not_called()
        self.assertEqual(set(final["results"]), {"collect"})

    @patch.object(nodes.content_service, "run_publish", return_value={"created_publish_records": 1})
    @patch.object(nodes.content_service, "run_gate", return_value={"passed": 0, "blocked": 2})
    @patch.object(nodes.content_service, "run_generation", return_value={"created_articles": 1})
    @patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1})
    @patch.object(nodes.collect_service, "run_once", return_value={"ok": 1})
    def test_gate_blocked_reaches_max_regenerate_rounds(self, collect, analysis, generation, gate, publish):
        final = self._invoke(base_state(allow_regenerate=True, max_regenerate_rounds=2))
        self.assertEqual(generation.call_count, 3)
        self.assertEqual(gate.call_count, 3)
        self.assertEqual(final["regenerate_count"], 2)
        publish.assert_called_once()
        self.assertFalse(final["failed"])
        self.assertIn("publish", final["results"])

    def test_resume_after_process_crash_reuses_checkpoint(self):
        import os as _os
        import tempfile as _tempfile

        from hotpress.graph import checkpointer as _checkpointer

        fd, db_path = _tempfile.mkstemp(suffix=".db", prefix="hotpress_graph_ckpt_")
        _os.close(fd)
        _os.remove(db_path)
        orig_analyze = nodes.analyze_node
        calls = {"n": 0}
        config = {"configurable": {"thread_id": uuid.uuid4().hex}}

        def crash_then_ok(state):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("模拟进程崩溃")
            return orig_analyze(state)

        saver = None
        try:
            with (
                patch.object(nodes.collect_service, "run_once", return_value={"ok": 1}),
                patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1}),
                patch.object(nodes.content_service, "run_generation", return_value={"created_articles": 1}),
                patch.object(nodes.content_service, "run_gate", return_value={"passed": 1, "blocked": 0}),
                patch.object(nodes.content_service, "run_publish", return_value={"created_publish_records": 1}),
                patch.object(nodes.task_repo, "insert_task_run"),
                patch.object(nodes, "analyze_node", crash_then_ok),
            ):
                saver = _checkpointer.sqlite_saver(db_path)
                graph = build_graph(checkpointer=saver)
                with self.assertRaises(RuntimeError):
                    graph.invoke(base_state(), config)
                final = graph.invoke(None, config)
        finally:
            if saver is not None:
                saver.conn.close()
                _checkpointer._SAVERS.pop(db_path, None)
            if _os.path.exists(db_path):
                _os.remove(db_path)

        self.assertFalse(final["failed"])
        self.assertEqual(set(final["results"]), set(ALL_STAGES))
        self.assertEqual(calls["n"], 2)
    def test_publish_circuit_open_marks_publish_blocked(self):
        with (
            patch.object(nodes.collect_service, "run_once", return_value={"ok": 1}),
            patch.object(nodes.analysis_service, "run_analysis", return_value={"created_topics": 1}),
            patch.object(nodes.content_service, "run_generation", return_value={"created_articles": 1}),
            patch.object(nodes.content_service, "run_gate", return_value={"passed": 1, "blocked": 0}),
            patch.object(nodes.content_service, "run_publish", return_value={"blocked": True}),
        ):
            final = self._invoke(base_state())
        self.assertTrue(final["publish_blocked"])


if __name__ == "__main__":
    unittest.main()
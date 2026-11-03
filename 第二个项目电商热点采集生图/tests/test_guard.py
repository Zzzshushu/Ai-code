# -*- coding: utf-8 -*-
"""成本熔断与告警：每日额度、连续失败熔断、余额熔断、告警去重。"""
import unittest

from hotshot import guard, settings_store
from tests.support import TempEnvMixin, add_asset, add_product, utcnow


class GuardTest(TempEnvMixin, unittest.TestCase):

    def setUp(self):
        super().setUp()
        self.product_id = add_product(self.engine)

    def test_classify_error(self):
        self.assertEqual(guard.classify_error("HTTP 402 余额不足"), "quota")
        self.assertEqual(guard.classify_error("read timeout"), "transient")
        self.assertEqual(guard.classify_error("HTTP 429 too many requests"), "transient")
        self.assertEqual(guard.classify_error("奇怪的错误"), "other")
        self.assertEqual(guard.classify_error(""), "other")

    def test_daily_usage_only_counts_billed_assets(self):
        add_asset(self.engine, self.product_id, status="ok", cost=0.3,
                  created_at=utcnow())
        add_asset(self.engine, self.product_id, status="ok", cost=0)          # 缓存命中
        add_asset(self.engine, self.product_id, status="failed", cost=0.3)    # 失败
        usage = guard.daily_usage(self.engine)
        self.assertEqual(usage["count"], 1)
        self.assertAlmostEqual(usage["cost"], 0.3, places=4)

    def test_budget_check_blocks_over_limit(self):
        settings_store.save(self.engine, {"daily_limit": 1, "daily_cost_limit": 0})
        self.assertTrue(guard.budget_check(self.engine, planned=1)["allowed"])
        add_asset(self.engine, self.product_id, status="ok", cost=0.3,
                  created_at=utcnow())
        check = guard.budget_check(self.engine, planned=1)
        self.assertFalse(check["allowed"])
        self.assertIn("上限", check["reason"])

    def test_budget_check_cost_limit(self):
        settings_store.save(self.engine, {"daily_limit": 0, "daily_cost_limit": 1})
        settings_store.save(self.engine, {"daily_limit": 0})
        check = guard.budget_check(self.engine, planned=1,
                                   model="Qwen/Qwen-Image-Edit-2509")
        # 单价 0.3，计划 1 张不超 ¥1；一次计划 10 张就会超
        self.assertTrue(check["allowed"])
        self.assertFalse(guard.budget_check(
            self.engine, planned=10, model="Qwen/Qwen-Image-Edit-2509")["allowed"])

    def test_breaker_opens_at_configured_threshold(self):
        settings_store.save(self.engine, {"breaker_threshold": 2})
        first = guard.record_failure(self.engine, "HTTP 500 boom")
        self.assertFalse(first["opened"])
        self.assertFalse(guard.is_open(self.engine))
        second = guard.record_failure(self.engine, "HTTP 500 boom")
        self.assertTrue(second["opened"])
        self.assertTrue(guard.is_open(self.engine))
        self.assertIn("连续 2 次", guard.breaker_state(self.engine)["reason"])

    def test_success_resets_failure_counter(self):
        settings_store.save(self.engine, {"breaker_threshold": 2})
        guard.record_failure(self.engine, "HTTP 500 boom")
        guard.record_success(self.engine)
        self.assertEqual(guard.breaker_state(self.engine)["failures"], 0)
        self.assertFalse(guard.record_failure(self.engine, "HTTP 500 boom")["opened"])

    def test_quota_error_opens_immediately(self):
        settings_store.save(self.engine, {"breaker_threshold": 9})
        result = guard.record_failure(self.engine, "HTTP 402 账户余额不足")
        self.assertTrue(result["opened"])
        self.assertTrue(guard.is_open(self.engine))
        self.assertIn("余额", guard.breaker_state(self.engine)["reason"])

    def test_reset_breaker_closes_and_clears(self):
        guard.open_breaker(self.engine, "手工测试")
        self.assertTrue(guard.is_open(self.engine))
        state = guard.reset_breaker(self.engine)
        self.assertEqual(state["state"], "closed")
        self.assertEqual(state["failures"], 0)
        self.assertFalse(guard.is_open(self.engine))

    def test_alerts_dedupe_and_acknowledge(self):
        first = guard.alert(self.engine, "budget", "今日额度已用完")
        second = guard.alert(self.engine, "budget", "今日额度已用完")
        self.assertTrue(first is not None)
        self.assertIsNone(second)                       # 10 分钟内同 kind+message 只记一条
        rows = guard.list_alerts(self.engine)
        self.assertEqual(len(rows), 1)
        self.assertIn("额度", rows[0]["message"])
        self.assertEqual(guard.unacknowledged_count(self.engine), 1)
        self.assertTrue(guard.acknowledge(self.engine, rows[0]["id"]))
        self.assertEqual(guard.unacknowledged_count(self.engine), 0)


if __name__ == "__main__":
    unittest.main()

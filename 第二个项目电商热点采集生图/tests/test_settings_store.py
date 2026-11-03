# -*- coding: utf-8 -*-
"""设置页存储层：默认值回退 / 保存覆盖 / 敏感词合并 / 平台开关 / 限流缓存。"""
import os
import unittest

from hotshot import settings_store
from tests.support import TempEnvMixin


class SettingsStoreTest(TempEnvMixin, unittest.TestCase):

    def setUp(self):
        super().setUp()
        for name in ("DEFAULT_SOURCE", "DEFAULT_CATEGORY", "IMAGE_DAILY_LIMIT",
                     "IMAGE_DAILY_COST_LIMIT", "IMAGE_QPS", "IMAGE_BREAKER_THRESHOLD"):
            os.environ.pop(name, None)

    def test_limits_fall_back_to_builtin_defaults(self):
        limits = settings_store.limits(self.engine)
        self.assertEqual(limits["daily_limit"], 200)
        self.assertEqual(limits["daily_cost_limit"], 30.0)
        self.assertEqual(limits["image_qps"], 1.0)
        self.assertEqual(limits["breaker_threshold"], 3)
        self.assertEqual(limits["min_match_score"], 0.0)

    def test_env_is_used_when_table_is_empty(self):
        os.environ["IMAGE_DAILY_LIMIT"] = "7"
        self.assertEqual(settings_store.limits(self.engine)["daily_limit"], 7)

    def test_unset_env_falls_back_to_builtin_default(self):
        # 回归：.env 没配时 env_get 返回空串，默认值不能被空串顶掉
        for name in ("DEFAULT_SOURCE", "DEFAULT_CATEGORY"):
            os.environ.pop(name, None)
        values = settings_store.defaults(self.engine)
        self.assertEqual(values["default_source"],
                         settings_store.DEFAULT_KEYS["default_source"][1])
        self.assertEqual(values["default_category"],
                         settings_store.DEFAULT_KEYS["default_category"][1])

    def test_saved_value_beats_env_and_survives_bad_input(self):
        os.environ["IMAGE_DAILY_LIMIT"] = "7"
        settings_store.save(self.engine, {"daily_limit": 12})
        self.assertEqual(settings_store.limits(self.engine)["daily_limit"], 12)
        settings_store.set_raw(self.engine, "daily_limit", "not-a-number")
        self.assertEqual(settings_store.limits(self.engine)["daily_limit"], 7)

    def test_defaults_and_scenes(self):
        settings_store.save(self.engine, {
            "default_source": "dangdang", "default_category": "图书",
            "default_limit": 5, "default_variants": 3, "auto_scene": False,
            "default_scenes": ["white", "outdoor"],
        })
        values = settings_store.defaults(self.engine)
        self.assertEqual(values["default_source"], "dangdang")
        self.assertEqual(values["default_category"], "图书")
        self.assertEqual(values["default_limit"], 5)
        self.assertEqual(values["default_variants"], 3)
        self.assertFalse(values["auto_scene"])
        self.assertEqual(values["default_scenes"], ["white", "outdoor"])

    def test_editable_merges_limits_defaults_words(self):
        payload = settings_store.editable(self.engine)
        for key in ("daily_limit", "default_source", "sensitive_words", "platforms",
                    "default_scenes", "min_match_score", "sensitive_words_effective"):
            self.assertIn(key, payload)

    def test_editable_words_exclude_builtins(self):
        # 页面只该看到自定义词，否则保存后内置词会被回写进自定义列表
        settings_store.save(self.engine, {"sensitive_words": ["自定义禁词"]})
        payload = settings_store.editable(self.engine)
        self.assertEqual(payload["sensitive_words"], ["自定义禁词"])
        self.assertIn("毒品", payload["sensitive_words_effective"])

    def test_sensitive_words_are_builtin_plus_custom(self):
        settings_store.save(self.engine, {"sensitive_words": ["自定义禁词", "  ", ""]})
        words = settings_store.sensitive_words(self.engine)
        self.assertIn("自定义禁词", words)
        for builtin in settings_store.BUILTIN_SENSITIVE:
            self.assertIn(builtin, words)

    def test_sensitive_words_accept_comma_string(self):
        settings_store.save(self.engine, {"sensitive_words": "甲，乙,丙"})
        words = settings_store.sensitive_words(self.engine)
        for word in ("甲", "乙", "丙"):
            self.assertIn(word, words)

    def test_pause_resume_roundtrip(self):
        self.assertEqual(settings_store.is_paused(self.engine, "suning"), (False, ""))
        settings_store.pause(self.engine, "suning", reason="触发风控", manual=False)
        paused, reason = settings_store.is_paused(self.engine, "suning")
        self.assertTrue(paused)
        self.assertEqual(reason, "触发风控")
        self.assertFalse(settings_store.paused_map(self.engine)["suning"]["manual"])
        self.assertTrue(settings_store.resume(self.engine, "suning"))
        self.assertEqual(settings_store.is_paused(self.engine, "suning"), (False, ""))
        self.assertFalse(settings_store.resume(self.engine, "suning"))

    def test_prime_caches_limits_for_imagegen(self):
        settings_store.save(self.engine, {"image_qps": 4.5})
        cached = settings_store.prime(self.engine)
        self.assertEqual(cached["image_qps"], 4.5)
        self.assertEqual(settings_store.cached_limits()["image_qps"], 4.5)

    def test_save_returns_written_keys(self):
        written = settings_store.save(self.engine, {"daily_limit": 9, "nope": 1})
        self.assertIn("daily_limit", written)
        self.assertNotIn("nope", written)


if __name__ == "__main__":
    unittest.main()

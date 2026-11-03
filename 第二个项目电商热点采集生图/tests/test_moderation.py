# -*- coding: utf-8 -*-
"""内容安全：敏感词命中判定；提示词拦截、标题只告警。"""
import unittest

from hotshot import moderation, settings_store
from tests.support import TempEnvMixin


class ModerationTest(TempEnvMixin, unittest.TestCase):

    def test_hits_dedupes_and_ignores_empty(self):
        words = ["禁词", "禁", ""]
        self.assertEqual(moderation.hits("这里有禁词", words), ["禁词", "禁"])
        self.assertEqual(moderation.hits("", words), [])
        self.assertEqual(moderation.hits(None, words), [])

    def test_check_prompt_uses_builtin_words(self):
        ok, found = moderation.check_prompt(self.engine, "普通文案，没有问题")
        self.assertTrue(ok)
        self.assertEqual(found, [])
        ok, found = moderation.check_prompt(self.engine, "含有毒品的描述")
        self.assertFalse(ok)
        self.assertIn("毒品", found)

    def test_check_prompt_uses_custom_words(self):
        settings_store.save(self.engine, {"sensitive_words": ["公司禁词"]})
        ok, found = moderation.check_prompt(self.engine, "文案里带公司禁词")
        self.assertFalse(ok)
        self.assertEqual(found, ["公司禁词"])

    def test_check_title_returns_hits_without_raising(self):
        settings_store.save(self.engine, {"sensitive_words": ["违规"]})
        self.assertEqual(moderation.check_title(self.engine, "正常商品标题"), [])
        self.assertEqual(moderation.check_title(self.engine, "违规商品"), ["违规"])

    def test_check_title_tolerates_read_failure(self):
        broken = type("Broken", (), {})
        self.assertEqual(moderation.check_title(broken, "标题"), [])


if __name__ == "__main__":
    unittest.main()
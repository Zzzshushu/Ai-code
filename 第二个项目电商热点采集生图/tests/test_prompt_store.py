# -*- coding: utf-8 -*-
"""提示词模板仓库：命中优先级、内置回退、增删改校验。"""
import unittest

from hotshot import prompt_store
from tests.support import TempEnvMixin


class PromptStoreTest(TempEnvMixin, unittest.TestCase):

    def test_resolve_returns_none_without_templates(self):
        self.assertIsNone(prompt_store.resolve(self.engine, "scene", "女鞋", "home"))

    def test_ensure_seed_is_idempotent(self):
        self.assertEqual(prompt_store.ensure_seed(self.engine), 3)
        self.assertEqual(prompt_store.ensure_seed(self.engine), 0)
        self.assertEqual(len(prompt_store.list_templates(self.engine)), 3)

    def test_create_validation(self):
        with self.assertRaises(ValueError):
            prompt_store.create_template(self.engine, name="", kind="scene", content="x")
        with self.assertRaises(ValueError):
            prompt_store.create_template(self.engine, name="n1", kind="nope", content="x")
        with self.assertRaises(ValueError):
            prompt_store.create_template(self.engine, name="n1", kind="scene", content="  ")
        prompt_store.create_template(self.engine, name="n1", kind="scene", content="A")
        with self.assertRaises(ValueError):
            prompt_store.create_template(self.engine, name="n1", kind="scene", content="B")

    def test_resolve_priority(self):
        generic = prompt_store.create_template(
            self.engine, name="通用", kind="scene", content="通用模板")
        by_scene = prompt_store.create_template(
            self.engine, name="仅场景", kind="scene", content="场景模板", scene="home")
        by_category = prompt_store.create_template(
            self.engine, name="仅类目", kind="scene", content="类目模板", category="女鞋")
        both = prompt_store.create_template(
            self.engine, name="类目+场景", kind="scene", content="最具体",
            category="女鞋", scene="home")

        self.assertEqual(prompt_store.resolve(self.engine, "scene", "女鞋", "home")["id"], both)
        self.assertEqual(prompt_store.resolve(self.engine, "scene", "女鞋", "outdoor")["id"], by_category)
        self.assertEqual(prompt_store.resolve(self.engine, "scene", "男鞋", "home")["id"], by_scene)
        self.assertEqual(prompt_store.resolve(self.engine, "scene", "男鞋", "outdoor")["id"], generic)

    def test_resolve_skips_disabled(self):
        generic = prompt_store.create_template(
            self.engine, name="通用", kind="scene", content="通用模板")
        specific = prompt_store.create_template(
            self.engine, name="具体", kind="scene", content="具体模板",
            category="女鞋", scene="home")
        prompt_store.update_template(self.engine, specific, enabled=False)
        self.assertEqual(prompt_store.resolve(self.engine, "scene", "女鞋", "home")["id"], generic)

    def test_resolve_is_kind_scoped(self):
        prompt_store.create_template(
            self.engine, name="brief 专用", kind="brief", content="简报模板", scene="brief")
        self.assertIsNone(prompt_store.resolve(self.engine, "scene", "女鞋", "home"))
        self.assertIsNotNone(prompt_store.resolve(self.engine, "brief", "女鞋", "brief"))

    def test_update_and_delete(self):
        template_id = prompt_store.create_template(
            self.engine, name="旧名", kind="scene", content="旧内容")
        self.assertTrue(prompt_store.update_template(self.engine, template_id, name="新名"))
        row = prompt_store.get_template(self.engine, template_id)
        self.assertEqual(row["name"], "新名")
        self.assertFalse(prompt_store.update_template(self.engine, template_id))
        self.assertTrue(prompt_store.delete_template(self.engine, template_id))
        self.assertFalse(prompt_store.delete_template(self.engine, template_id))

    def test_update_rejects_bad_kind_and_empty_name(self):
        template_id = prompt_store.create_template(
            self.engine, name="模板", kind="scene", content="内容")
        with self.assertRaises(ValueError):
            prompt_store.update_template(self.engine, template_id, kind="bad")
        with self.assertRaises(ValueError):
            prompt_store.update_template(self.engine, template_id, name="  ")

    def test_preview_renders_sample_values(self):
        text = prompt_store.preview("scene", "场景：{label} / {scene} / {subject}")
        self.assertIn("高级影棚", text)
        self.assertIn("浅灰渐变影棚背景", text)
        self.assertNotIn("{label}", text)

    def test_preview_keeps_unknown_placeholder(self):
        self.assertIn("{没写对的占位符}", prompt_store.preview("brief", "{没写对的占位符}"))


if __name__ == "__main__":
    unittest.main()

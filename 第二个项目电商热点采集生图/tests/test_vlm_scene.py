# -*- coding: utf-8 -*-
"""场景自动选择：提示词模板里的字面 JSON 不能被当成占位符。

回归背景：`SCENE_CHOICE_PROMPT` 带一个 JSON 示例，早前对它调 `str.format()`，
花括号被解析成字段名 -> `KeyError: '\n  "scenes"'`。这行当时还在 `try` 之外，
兜底逻辑（回退默认场景）根本没机会跑，于是**整个 genimage 阶段直接失败、一张图都产不出来**
（场景自动选择是默认路径）。这里既测渲染，也测兜底真的兜得住。
"""
import json
import unittest
from unittest import mock

from hotshot import vlm
from tests.support import TempEnvMixin, make_png


class RenderTemplateTest(unittest.TestCase):

    def test_literal_json_braces_survive(self):
        text = vlm._render_template('{"scenes": ["a"]} limit={limit}', limit=3)
        self.assertIn('{"scenes": ["a"]}', text)
        self.assertIn("limit=3", text)

    def test_scene_prompt_keeps_its_json_example(self):
        text = vlm._render_template(vlm.SCENE_CHOICE_PROMPT, limit=2, menu="- home: 家居",
                                    desc_suffix="")
        self.assertIn('"scenes"', text)
        self.assertIn("2 个拍摄场景", text)
        self.assertIn("- home: 家居", text)

    def test_str_format_is_what_used_to_break(self):
        # 护栏：一旦有人把 _render_template 换回 str.format()，这条立刻红
        with self.assertRaises(KeyError):
            vlm.SCENE_CHOICE_PROMPT.format(limit=2, menu="x", desc_suffix="")


class ChooseScenesTest(TempEnvMixin, unittest.TestCase):

    def setUp(self):
        super().setUp()
        self.image = self.tmp / "ref.jpg"
        make_png(self.image)

    def _response(self, payload):
        response = mock.Mock()
        response.raise_for_status = mock.Mock()
        response.json.return_value = {"choices": [{"message": {"content": json.dumps(payload)}}]}
        return response

    def test_picks_only_menu_keys_and_sends_intact_json(self):
        captured = {}

        def fake_post(url, headers=None, json=None, timeout=None):
            captured.update(json)
            return self._response({"scenes": ["home", "自造场景", "studio"]})

        with mock.patch.object(vlm.settings, "api_key", "test-key"), \
                mock.patch.object(vlm.requests, "post", side_effect=fake_post):
            picked = vlm.choose_scenes(self.image, {"home": {}, "studio": {}},
                                       limit=2, description="女鞋")
        self.assertEqual(picked, ["home", "studio"])
        prompt = captured["messages"][1]["content"][1]["text"]
        self.assertIn('"scenes"', prompt)          # JSON 示例没被吃掉
        self.assertIn("女鞋", prompt)

    def test_template_failure_degrades_to_empty(self):
        with mock.patch.object(vlm.settings, "api_key", "test-key"), \
                mock.patch.object(vlm, "_render_template", side_effect=ValueError("boom")), \
                mock.patch.object(vlm.requests, "post") as post:
            self.assertEqual(vlm.choose_scenes(self.image, {"home": {}}), [])
        post.assert_not_called()

    def test_without_api_key_no_request_is_made(self):
        with mock.patch.object(vlm.settings, "api_key", ""), \
                mock.patch.object(vlm.requests, "post") as post:
            self.assertEqual(vlm.choose_scenes(self.image, {"home": {}}), [])
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""生图模型能力判定：参考图白名单、不可用模型过滤、参考图只在支持时发出。

2026-10-08 事故背景：Qwen-Image-Edit 系列在网关上完全无响应（120/240/300s 全超时），
整轮生图空转 19 分钟、0 张产出；同时文生图模型会静默忽略 image 参数，报告里却把
ref_variant 标成「原图」，读起来像是模型看过采集图。
"""
import base64
import unittest
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from hotshot import assets, imagegen, pipeline, pricing, report
from hotshot.config import settings
from tests.support import TempEnvMixin, add_image, add_product, make_png


def _png_bytes(path) -> bytes:
    make_png(path)
    return path.read_bytes()


class SupportsReferenceTest(unittest.TestCase):

    def test_edit_models_accept_reference(self):
        for model in ("Qwen/Qwen-Image-Edit", "Qwen/Qwen-Image-Edit-2509"):
            self.assertTrue(imagegen.supports_reference(model), model)

    def test_text_to_image_models_reject_reference(self):
        for model in ("Qwen/Qwen-Image", "Tongyi-MAI/Z-Image-Turbo", "Kwai-Kolors/Kolors"):
            self.assertFalse(imagegen.supports_reference(model), model)

    def test_blank_model_is_safe(self):
        self.assertFalse(imagegen.supports_reference(""))
        self.assertFalse(imagegen.supports_reference(None))


class PriceTableTest(unittest.TestCase):

    def test_available_only_hides_unavailable_models(self):
        shown = {model for model, _ in pricing.price_table(available_only=True)}
        for model in imagegen.UNAVAILABLE_MODELS:
            self.assertNotIn(model, shown)
        self.assertIn("Qwen/Qwen-Image", shown)

    def test_unavailable_models_keep_price_for_history(self):
        # 历史产物的成本显示依赖这些价格；过滤下拉不能把价格一起删掉
        for model in imagegen.UNAVAILABLE_MODELS:
            self.assertIn(model, pricing.IMAGE_PRICES)
        self.assertEqual(pricing.image_price("Qwen/Qwen-Image-Edit-2509"), 0.30)

    def test_default_table_keeps_every_model(self):
        self.assertEqual(set(pricing.IMAGE_PRICES), {m for m, _ in pricing.price_table()})


class GeneratePayloadTest(TempEnvMixin, unittest.TestCase):

    def setUp(self):
        super().setUp()
        original_qps = settings.image_qps
        settings.image_qps = 0                      # 关掉 1 次/秒全局限流，别让用例白等
        self.addCleanup(lambda: setattr(settings, "image_qps", original_qps))
        self.ref = self.tmp / "ref.jpg"
        Image.new("RGB", (64, 64), (200, 200, 200)).save(self.ref, "JPEG")

    def _request_body(self, model):
        captured = {}

        class _Response:
            status_code = 200

            @staticmethod
            def json():
                return {"images": [{"b64_json": base64.b64encode(b"png").decode()}]}

        def fake_post(url, headers=None, json=None, timeout=None):
            captured["url"] = url
            captured["body"] = json
            return _Response()

        with mock.patch.object(imagegen.requests, "post", side_effect=fake_post):
            result = imagegen.generate("测试提示词", self.ref, model=model,
                                       use_cache=False, ref_phash="ph-1")
        self.assertTrue(result.ok, result.error)
        return captured["body"]

    def test_reference_is_attached_for_edit_model(self):
        body = self._request_body("Qwen/Qwen-Image-Edit")
        self.assertIn("image", body)
        self.assertTrue(body["image"].startswith("data:image/jpeg;base64,"))

    def test_reference_is_dropped_for_text_to_image_model(self):
        body = self._request_body("Qwen/Qwen-Image")
        self.assertNotIn("image", body)
        self.assertEqual(body["model"], "Qwen/Qwen-Image")


class RefVariantTest(TempEnvMixin, unittest.TestCase):
    """产物上的 ref_variant 必须如实反映「参考图到底有没有进模型」。"""

    def _run(self, model):
        product_id = add_product(self.engine, origin_id="rv1", title="测试女鞋", match_score=90)
        rel = f"output/products/{product_id}/a.png"
        make_png(self.tmp / rel)
        image_id = add_image(self.engine, product_id, rel)
        entry = {"id": product_id, "item": SimpleNamespace(title="测试女鞋")}
        image = {"id": image_id, "product_id": product_id, "status": "ok",
                 "local_path": rel, "phash": "ph-rv"}
        ctx = {"trace_id": "t-rv", "products": [entry], "images": [image],
               "analysis": {}, "assets": [], "trend": {}, "params": {}}
        blob = _png_bytes(self.tmp / "output" / "seed.png")
        with mock.patch.object(pipeline, "_generate_with_retry",
                               side_effect=lambda *a, **k: imagegen.GenResult(images=[blob])):
            outcome = pipeline.stage_genimage(self.engine, ctx, scenes=["home"], use_cache=True,
                                              variants=1, creative=False, auto_scene=False,
                                              model=model)
        self.assertEqual(outcome["created"], 1, outcome)
        return dict(assets.fetch_assets(self.engine)[0])

    def test_text_to_image_product_is_marked_prompt_only(self):
        row = self._run("Qwen/Qwen-Image")
        self.assertEqual(row["ref_variant"], "prompt")

    def test_edit_model_product_is_marked_raw_reference(self):
        row = self._run("Qwen/Qwen-Image-Edit")
        self.assertEqual(row["ref_variant"], "raw")

    def test_prompt_only_asset_regenerates_without_reference(self):
        row = self._run("Qwen/Qwen-Image")
        path, phash = pipeline._regen_reference(self.engine, row)
        self.assertIsNone(path)
        self.assertEqual(phash, "")

    def test_raw_reference_asset_regenerates_with_reference(self):
        row = self._run("Qwen/Qwen-Image-Edit")
        path, _ = pipeline._regen_reference(self.engine, row)
        self.assertIsNotNone(path)


class ReportLabelTest(unittest.TestCase):

    def test_every_ref_variant_has_a_label(self):
        for variant in ("clean", "raw", "brief", "prompt"):
            self.assertIn(variant, report.REF_LABEL)

    def test_no_reference_variants_are_not_labelled_as_original(self):
        # 曾经的 bug：只有 clean 特判，brief / prompt 都落进「原图」分支
        self.assertNotIn("原图", report.REF_LABEL["brief"])
        self.assertNotIn("原图", report.REF_LABEL["prompt"])

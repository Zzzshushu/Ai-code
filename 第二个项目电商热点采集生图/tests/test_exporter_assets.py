# -*- coding: utf-8 -*-
"""产物查询与导出：superseded 过滤、打包清单、缺文件处理。"""
import json
import unittest
import zipfile

from hotshot import assets, exporter
from tests.support import TempEnvMixin, add_asset, add_product, make_png


class AssetsQueryTest(TempEnvMixin, unittest.TestCase):

    def setUp(self):
        super().setUp()
        self.product_id = add_product(self.engine)

    def test_superseded_assets_hidden_by_default(self):
        visible = add_asset(self.engine, self.product_id, scene="home")
        add_asset(self.engine, self.product_id, scene="studio", status="superseded")
        rows = assets.fetch_assets(self.engine)
        self.assertEqual([row["asset_id"] for row in rows], [visible])

    def test_explicit_status_can_include_superseded(self):
        add_asset(self.engine, self.product_id, scene="studio", status="superseded")
        rows = assets.fetch_assets(self.engine, status="superseded")
        self.assertEqual(len(rows), 1)

    def test_filters_by_review_and_pick(self):
        picked = add_asset(self.engine, self.product_id, scene="home", pick=1,
                           review_status="approved")
        add_asset(self.engine, self.product_id, scene="studio", review_status="pending")
        self.assertEqual([r["asset_id"] for r in assets.fetch_assets(self.engine, picked=True)],
                         [picked])
        self.assertEqual(len(assets.fetch_assets(self.engine, review_status="approved")), 1)
        self.assertEqual(len(assets.fetch_assets(self.engine, product_title_like="测试")), 2)


class ExporterTest(TempEnvMixin, unittest.TestCase):

    def setUp(self):
        super().setUp()
        self.product_id = add_product(self.engine, title="导出用商品")

    def _row(self, rel_path, **extra):
        values = {
            "asset_id": 1, "product_id": self.product_id, "title": "导出用商品",
            "url": "http://example.test/p/1", "platform": "suning", "site": "测试站",
            "category": "女鞋", "scene": "home", "scene_label": "家居场景",
            "variant": "default", "model": "Qwen/Qwen-Image-Edit-2509",
            "size": "1024x1024", "quality_score": 88, "cost": 0.3,
            "review_status": "approved", "review_note": "", "prompt": "prompt text",
            "local_path": rel_path,
        }
        values.update(extra)
        return values

    def test_export_zip_writes_manifest_and_images(self):
        rel = "output/gen/a_home.png"
        make_png(self.tmp / rel)
        out_path, count = exporter.export_zip([self._row(rel)], prefix="单测")
        self.assertEqual(count, 1)
        self.assertTrue(out_path.exists())
        self.assertTrue(str(out_path).startswith(str(self.tmp / "output" / "exports")))
        with zipfile.ZipFile(out_path) as zf:
            names = zf.namelist()
            self.assertIn(exporter.MANIFEST_NAME, names)
            image_names = [name for name in names if name.startswith("images/")]
            self.assertEqual(len(image_names), 1)
            manifest = json.loads(zf.read(exporter.MANIFEST_NAME).decode("utf-8"))
        self.assertEqual(manifest["count"], 1)
        self.assertEqual(manifest["items"][0]["product_title"], "导出用商品")
        self.assertEqual(manifest["items"][0]["file"], image_names[0])

    def test_export_zip_skips_missing_files(self):
        make_png(self.tmp / "output/gen/ok.png")
        rows = [self._row("output/gen/ok.png"), self._row("output/gen/missing.png", asset_id=2)]
        out_path, count = exporter.export_zip(rows)
        self.assertEqual(count, 1)

    def test_export_zip_raises_without_files(self):
        with self.assertRaises(ValueError):
            exporter.export_zip([self._row("output/gen/nope.png")])

    def test_build_manifest_keeps_trace_fields(self):
        item = exporter.build_manifest([self._row("output/gen/x.png")])[0]
        for key in ("asset_id", "product_url", "prompt", "cost", "review_status", "exported_at"):
            self.assertIn(key, item)


class AssetApiSerializerTest(TempEnvMixin, unittest.TestCase):
    """产物接口字段：缩略图与提示词模板要能带出去（前端用它加速加载 / 溯源）。"""

    def setUp(self):
        super().setUp()
        # hotshot.api 在导入时会把 web/ 挂成静态目录，临时根目录里得先有它
        (self.tmp / "web").mkdir(parents=True, exist_ok=True)

    def test_thumb_and_template_are_exposed(self):
        from hotshot.api import _asset_row_out

        product_id = add_product(self.engine)
        add_asset(self.engine, product_id,
                  local_path="output/gen/a.png",
                  thumb_path="output/gen/thumbs/a_thumb.jpg", template_id=7)
        row = assets.fetch_assets(self.engine)[0]
        out = _asset_row_out(row)
        self.assertEqual(out["template_id"], 7)
        self.assertTrue(out["thumb_url"].endswith("gen/thumbs/a_thumb.jpg"))
        self.assertEqual(out["url"], "/files/gen/a.png")

    def test_missing_thumb_is_none(self):
        from hotshot.api import _asset_row_out

        product_id = add_product(self.engine)
        add_asset(self.engine, product_id)
        out = _asset_row_out(assets.fetch_assets(self.engine)[0])
        self.assertIsNone(out["thumb_url"])
        self.assertIsNone(out["template_id"])


if __name__ == "__main__":
    unittest.main()

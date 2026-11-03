# -*- coding: utf-8 -*-
"""竞品调研台账：列映射、CSV 落盘（utf-8-sig）、同源分组与指标口径。"""
import csv
import json
import unittest
from datetime import datetime, timedelta

from hotshot import exporter
from mini import build_ledger
from tests.support import TempEnvMixin, make_png

ZERO = "0" * 16
FULL = "f" * 16


def raw(product_id, image_id, phash, role="main", status="ok", **extra):
    row = {
        "product_id": product_id, "platform": "suning", "site": "苏宁",
        "origin_id": f"p{product_id}", "title": f"商品{product_id}", "price": 99.0,
        "sales": 12, "shop": "自营", "category": "女鞋",
        "url": f"https://example.test/{product_id}", "collection_date": "2026-10-07",
        "image_id": image_id, "role": role, "phash": phash, "width": 800, "height": 800,
        "hash_value": phash,
        "bytes": 102400, "status": status,
        "local_path": f"output/products/{product_id}/main_{image_id}.jpg",
        "source_url": f"https://img.test/{image_id}.jpg",
    }
    row.update(extra)
    return row


class LedgerBuildTest(unittest.TestCase):

    def test_shared_asset_across_products_marks_source_group(self):
        rows = [raw(1, 1, ZERO), raw(2, 2, ZERO)]
        products, images, groups = build_ledger.build(rows, threshold=6, min_group=2)
        self.assertEqual({row["source_group_ids"] for row in products}, {"G01"})
        self.assertTrue(all(row["source_group_peers"] == 2 for row in products))
        self.assertTrue(all("同源铺货" in row["source_note"] for row in products))
        self.assertEqual({row["source_group_id"] for row in images}, {"G01"})

    def test_repeat_within_one_product_is_not_same_source(self):
        rows = [raw(1, 1, ZERO), raw(1, 2, ZERO)]
        products, images, groups = build_ledger.build(rows, threshold=6, min_group=2)
        self.assertEqual(products[0]["source_group_ids"], "G01")
        self.assertEqual(products[0]["source_group_peers"], "")
        self.assertIn("同商品内重复图", images[0]["source_note"])

    def test_different_hashes_stay_unmatched(self):
        rows = [raw(1, 1, ZERO), raw(2, 2, FULL)]
        products, images, groups = build_ledger.build(rows, threshold=6, min_group=2)
        self.assertEqual(products[0]["source_group_ids"], "")
        self.assertEqual(products[1]["source_group_ids"], "")
        self.assertTrue(all(row["source_note"] == exporter.UNMATCHED_NOTE for row in products))
        self.assertTrue(all(row["source_group_id"] == "" for row in images))

    def test_product_without_images_counts_but_is_ungrouped(self):
        rows = [raw(1, None, None), raw(2, 1, ZERO)]
        products, images, groups = build_ledger.build(rows, threshold=6, min_group=2)
        self.assertEqual(products[0]["image_count"], 0)
        self.assertEqual(products[0]["main_image_count"], 0)
        # 没图 -> 「无主图可算」，不能塌成「未命中」
        self.assertEqual(products[0]["source_note"], build_ledger.NOTE_NO_IMAGE)
        self.assertEqual(len(images), 1)

    def test_rows_carry_threshold_version(self):
        rows = [raw(1, 1, ZERO)]
        products, images, _ = build_ledger.build(rows, threshold=17, min_group=2)
        self.assertEqual(products[0]["hash_spec"], "DCT-pHash t=17")
        self.assertEqual(images[0]["hash_spec"], "DCT-pHash t=17")


class ThreeStateTest(unittest.TestCase):
    """「同源组ID」三态：命中 / 未命中（算过了没组）/ 未计算（文件缺失）。"""

    def test_missing_file_is_not_reported_as_unmatched(self):
        row = raw(1, 1, "")
        row["hash_state"] = "missing_file"
        products, images, groups = build_ledger.build([row], threshold=17, min_group=2)
        self.assertEqual(products[0]["source_note"], build_ledger.NOTE_NOT_COMPUTED)
        self.assertEqual(images[0]["source_note"], build_ledger.NOTE_NOT_COMPUTED)
        self.assertEqual(groups, {})

    def test_computed_but_ungrouped_is_unmatched(self):
        row = raw(1, 1, FULL)
        row["hash_state"] = "ok"
        products, images, _ = build_ledger.build([row], threshold=17, min_group=2)
        self.assertEqual(products[0]["source_note"], build_ledger.NOTE_UNMATCHED)
        self.assertEqual(images[0]["source_note"], build_ledger.NOTE_UNMATCHED)

    def test_non_main_image_says_why_it_was_not_clustered(self):
        row = raw(1, 1, ZERO, role="detail")
        row["hash_state"] = "ok"
        _, images, _ = build_ledger.build([row], threshold=17, min_group=2)
        self.assertIn("不参与聚类", images[0]["source_note"])

    def test_state_falls_back_to_presence_of_value(self):
        self.assertEqual(build_ledger.hash_state({"hash_value": ZERO}), "ok")
        self.assertEqual(build_ledger.hash_state({"hash_value": ""}), "missing_file")
        self.assertEqual(build_ledger.hash_state({"hash_state": "failed", "hash_value": ""}),
                         "failed")

    def test_non_main_or_failed_images_do_not_join_clusters(self):
        rows = [raw(1, 1, ZERO), raw(2, 2, ZERO, role="detail"),
                raw(3, 3, ZERO, status="failed")]
        products, images, groups = build_ledger.build(rows, threshold=6, min_group=2)
        self.assertEqual(groups, {})
        self.assertEqual({row["source_group_ids"] for row in products}, {""})


class AttachHashTest(TempEnvMixin, unittest.TestCase):
    """指纹来源：aHash 直接取库里的列，DCT 从本地文件现算（不改库、不做迁移）。"""

    def _row(self, image_id=1, local_path="output/products/1/main_1.jpg", stored=ZERO):
        return {"image_id": image_id, "local_path": local_path, "phash": stored}

    def test_ahash_uses_stored_column_without_touching_disk(self):
        rows = [self._row(local_path="not/on/disk.jpg")]
        stats = build_ledger.attach_hash(rows, "ahash", use_cache=False)
        self.assertEqual(stats["computed"], 0)
        self.assertEqual(rows[0]["hash_value"], ZERO)
        self.assertEqual(rows[0]["hash_state"], "ok")

    def test_dct_is_computed_from_local_file(self):
        make_png(self.tmp / "output/products/1/main_1.jpg")
        rows = [self._row()]
        stats = build_ledger.attach_hash(rows, "dct", use_cache=False)
        self.assertEqual(stats["computed"], 1)
        self.assertEqual(len(rows[0]["hash_value"]), 16)
        self.assertNotEqual(rows[0]["hash_value"], ZERO)
        self.assertEqual(rows[0]["hash_state"], "ok")

    def test_missing_file_leaves_hash_empty(self):
        rows = [self._row(local_path="output/products/1/nope.jpg")]
        stats = build_ledger.attach_hash(rows, "dct", use_cache=False)
        self.assertEqual(stats["missing_file"], 1)
        self.assertEqual(rows[0]["hash_value"], "")
        self.assertEqual(rows[0]["hash_state"], "missing_file")

    def test_rows_without_image_id_are_skipped(self):
        rows = [{"image_id": None, "local_path": "", "phash": ""}]
        build_ledger.attach_hash(rows, "dct", use_cache=False)
        self.assertNotIn("hash_value", rows[0])

    def test_second_run_hits_the_sidecar_cache(self):
        make_png(self.tmp / "output/products/1/main_1.jpg")
        cache = {}
        first = build_ledger.attach_hash([self._row()], "dct", cache=cache, use_cache=False)
        self.assertEqual((first["computed"], first["cached"]), (1, 0))
        rows = [self._row()]
        second = build_ledger.attach_hash(rows, "dct", cache=cache, use_cache=False)
        self.assertEqual((second["computed"], second["cached"]), (0, 1))
        self.assertEqual(len(rows[0]["hash_value"]), 16)

    def test_cache_invalidates_when_file_changes(self):
        path = self.tmp / "output/products/1/main_1.jpg"
        make_png(path, color=(10, 20, 30))
        cache = {}
        build_ledger.attach_hash([self._row()], "dct", cache=cache, use_cache=False)
        make_png(path, color=(200, 30, 30), size=(640, 640))
        stats = build_ledger.attach_hash([self._row()], "dct", cache=cache, use_cache=False)
        self.assertEqual(stats["computed"], 1)


class LedgerExportTest(TempEnvMixin, unittest.TestCase):

    def _rows(self):
        return ([{"platform": "suning", "site": "苏宁", "origin_id": "p1", "title": "商品1",
                  "source_group_ids": "G01", "source_group_peers": 2,
                  "source_note": "指纹命中"}],
                [{"platform": "suning", "origin_id": "p1", "image_id": 1, "role": "main",
                  "phash": ZERO, "source_group_id": "G01",
                  "source_note": "同源素材（组内 2 个商品）"}])

    def test_writes_two_csv_with_chinese_headers(self):
        product_rows, image_rows = self._rows()
        products_path, images_path = exporter.export_ledger(product_rows, image_rows)
        self.assertEqual(products_path.parent, self.tmp / "output" / "ledger")
        self.assertTrue(products_path.exists() and images_path.exists())

        with products_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[0][:4], ["平台", "站点", "商品ID", "标题"])
        self.assertEqual(rows[1][3], "商品1")
        self.assertIn("同源组ID", rows[0])
        # utf-8-sig：Excel 双击打开不乱码
        self.assertTrue(products_path.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_missing_keys_become_empty_cells(self):
        products_path, _ = exporter.export_ledger([{"title": "只有标题"}], [])
        with products_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(rows[1][rows[0].index("标题")], "只有标题")
        self.assertEqual(rows[1][rows[0].index("同源组ID")], "")

    def _export_products(self, product_row):
        """只导一个商品行，返回 (表头, 数据行) 便于按列名取值。"""
        _, image_rows = self._rows()
        products_path, _ = exporter.export_ledger([product_row], image_rows)
        with products_path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        return rows[0], rows[1]

    def test_commission_columns_come_from_heat_metrics(self):
        """佣金列由 build_ledger_rows 从 heat_metrics 自动摊平，调用方只负责把列查出来。"""
        cases = {
            "京东（评论数是代理口径）": (
                {"commission": 8.18, "comments": 1000, "commission_share": 2.0},
                {"单件佣金(元)": "8.18", "佣金率(%)": "2.0", "销量代理": "1000",
                 "销量口径": "累计评论数", "佣金规模(元)": "8180.0",
                 "佣金规模口径": "代理估计（该源不返回销量）"}),
            "淘宝客（年销量是真销量口径）": (
                {"commission_amount": 4.24, "annual_vol_num": 4000, "commission_rate": 135.0},
                {"单件佣金(元)": "4.24", "佣金率(%)": "1.35", "销量代理": "4000",
                 "销量口径": "年销量", "佣金规模(元)": "16960.0",
                 "佣金规模口径": "真实销量口径"}),
        }
        for name, (heat_metrics, expected) in cases.items():
            with self.subTest(name=name):
                header, row = self._export_products(
                    {"platform": "jd", "origin_id": "p1", "title": "商品1",
                     "heat_metrics": heat_metrics})
                for column, value in expected.items():
                    self.assertEqual(row[header.index(column)], value)

    def test_commission_columns_blank_without_metrics(self):
        """没有 heat_metrics 就留空：不报错，也不编个 0 出来冒充「零佣金」。"""
        for heat_metrics in (None, {}, "意外类型"):
            with self.subTest(heat_metrics=heat_metrics):
                header, row = self._export_products(
                    {"platform": "jd", "origin_id": "p1", "title": "商品1",
                     "heat_metrics": heat_metrics})
                self.assertEqual(row[header.index("单件佣金(元)")], "")
                self.assertEqual(row[header.index("佣金规模(元)")], "")
                self.assertEqual(row[header.index("佣金规模口径")], "")

    def test_commission_columns_accept_json_text(self):
        """裸 SQL 查出来的 heat_metrics 是 JSON 文本（`mini/build_ledger.py` 就是），两种都得认。

        2026-10-12 之前只认 dict，于是台账的佣金列一直是空的（数字全落 Excel 空白）。
        """
        heat = {"commission_amount": 4.24, "annual_vol_num": 4000, "commission_rate": 135.0}
        header, as_text = self._export_products(
            {"platform": "taobao", "origin_id": "p1", "title": "商品1",
             "heat_metrics": json.dumps(heat, ensure_ascii=False)})
        _, as_dict = self._export_products(
            {"platform": "taobao", "origin_id": "p1", "title": "商品1", "heat_metrics": heat})
        self.assertEqual(as_text, as_dict)                      # 文本与 dict 必须同结果
        self.assertEqual(as_text[header.index("单件佣金(元)")], "4.24")
        self.assertEqual(as_text[header.index("佣金规模(元)")], "16960.0")

    def test_selection_columns_come_from_score_and_analysis(self):
        """选品分与口径说明也要落到台账：分析师按分排序才知道先做哪件。"""
        detail = {"version": 2, "score": 41.5, "note": ""}
        header, row = self._export_products(
            {"platform": "taobao", "origin_id": "p1", "title": "商品1", "match_score": 41.5,
             "selection_detail": json.dumps(detail, ensure_ascii=False)})
        self.assertEqual(row[header.index("选品分")], "41.5")
        self.assertEqual(row[header.index("选品分说明")], "算式 v2")

    def test_selection_note_is_carried_through(self):
        """缺佣金那种「分数只由部分因子算出」的情况，说明必须跟着分一起走。"""
        detail = {"version": 2, "score": 12.0, "note": "该源未返回单件佣金"}
        header, row = self._export_products(
            {"platform": "taobao", "origin_id": "p1", "title": "商品1", "match_score": 12.0,
             "selection_detail": detail})
        self.assertEqual(row[header.index("选品分说明")], "该源未返回单件佣金")

    def test_selection_columns_blank_when_not_analyzed(self):
        """没跑过分析是空值不是 0 分：空着才看得出「这件还没打分」。"""
        header, row = self._export_products(
            {"platform": "taobao", "origin_id": "p1", "title": "商品1"})
        self.assertEqual(row[header.index("选品分")], "")
        self.assertEqual(row[header.index("选品分说明")], "未算过选品分（点页面「重算选品分」可回填）")

    def test_selection_columns_survive_unexpected_types(self):
        """脏数据不能让整份台账导不出来：明细是乱码时仍要出分，说明列退化成版本号。"""
        header, row = self._export_products(
            {"platform": "taobao", "origin_id": "p1", "title": "商品1",
             "match_score": 20.0, "selection_detail": "不是 JSON"})
        self.assertEqual(row[header.index("选品分")], "20.0")
        self.assertEqual(row[header.index("选品分说明")], "算式 v?")

    def test_raises_when_nothing_to_export(self):
        with self.assertRaises(ValueError):
            exporter.export_ledger([], [])


class SinceParseTest(unittest.TestCase):
    """增量导出的时间窗解析：绝对日期与相对天数，非法输入要报错而不是静默全量。"""

    def test_empty_means_full_export(self):
        self.assertIsNone(build_ledger.parse_since(""))
        self.assertIsNone(build_ledger.parse_since(None))
        self.assertIsNone(build_ledger.parse_since("   "))

    def test_absolute_date(self):
        self.assertEqual(build_ledger.parse_since("2026-10-01"), datetime(2026, 10, 1))

    def test_relative_days(self):
        parsed = build_ledger.parse_since("7d")
        self.assertAlmostEqual((datetime.now() - parsed).total_seconds(),
                               timedelta(days=7).total_seconds(), delta=60)

    def test_invalid_input_raises(self):
        for bad in ("7", "2026/10/01", "yesterday", "-3d"):
            with self.assertRaises(ValueError, msg=bad):
                build_ledger.parse_since(bad)


if __name__ == "__main__":
    unittest.main()

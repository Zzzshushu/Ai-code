# -*- coding: utf-8 -*-
"""同源聚类哈希标定：变换集合、AUC/ROC、两个工作点与待确认带。"""
import unittest

from PIL import Image, ImageDraw

from hotshot import clustering
from hotshot.imageops import phash, phash_dct
from mini import calibrate_phash as cal


def sample_image(size=(512, 512)) -> Image.Image:
    image = Image.new("RGB", size, (250, 250, 250))
    draw = ImageDraw.Draw(image)
    draw.ellipse((size[0] * 0.2, size[1] * 0.2, size[0] * 0.8, size[1] * 0.8), fill=(40, 60, 90))
    return image


class VariantsTest(unittest.TestCase):

    def test_base_first_then_nine_transforms(self):
        items = cal.variants(sample_image())
        self.assertEqual(len(items), 10)
        self.assertEqual(items[0][0], "原图")
        self.assertEqual([label for label, _ in items],
                         ["原图", "JPEG q75", "亮度 +8%", "亮度 -8%", "缩放 0.9x",
                          "缩放 1.1x", "WebP q80", "裁剪 10%", "裁剪 10% + 水印",
                          "加白边重排版"])

    def test_hard_positives_are_present(self):
        labels = [label for label, _ in cal.variants(sample_image())]
        for label in ("裁剪 10%", "裁剪 10% + 水印", "加白边重排版"):
            self.assertIn(label, labels)

    def test_crop_shrinks_and_reflow_keeps_size(self):
        image = sample_image((500, 400))
        self.assertEqual(cal._crop(image).size, (450, 360))
        self.assertEqual(cal._reflow(image).size, (500, 400))

    def test_every_variant_is_rgb(self):
        for label, image in cal.variants(sample_image()):
            self.assertEqual(image.mode, "RGB", label)

    def test_scaling_variants_change_size(self):
        sizes = {label: item.size for label, item in cal.variants(sample_image((500, 400)))}
        self.assertEqual(sizes["缩放 0.9x"], (450, 360))
        self.assertEqual(sizes["缩放 1.1x"], (550, 440))


class HashTest(unittest.TestCase):

    def test_both_hashes_are_16_hex_chars(self):
        result = cal.hashes_of(sample_image())
        self.assertEqual(set(result), set(cal.HASH_NAMES))
        for value in result.values():
            self.assertEqual(len(value), 16)

    def test_dct_hash_differs_from_ahash_somewhere(self):
        image = sample_image()
        self.assertNotEqual(phash(image), phash_dct(image))

    def test_dct_is_comparable_by_clustering_distance(self):
        image = sample_image()
        self.assertEqual(clustering.distance(phash_dct(image), phash_dct(image)), 0)

    def test_dct_method_mean_and_median_are_supported(self):
        image = sample_image()
        for method in ("mean", "median"):
            self.assertEqual(len(phash_dct(image, method=method)), 16)


class MedianAndAucTest(unittest.TestCase):

    def test_median_odd_and_even(self):
        self.assertEqual(cal._median([3, 1, 2]), 2)
        self.assertEqual(cal._median([1, 2, 3, 4]), 2.5)
        self.assertIsNone(cal._median([]))

    def test_auc_perfect_separation(self):
        self.assertEqual(cal.auc([0, 1, 2], [10, 20, 30]), 1.0)

    def test_auc_reversed(self):
        self.assertEqual(cal.auc([10, 20, 30], [0, 1, 2]), 0.0)

    def test_auc_with_all_ties_is_half(self):
        self.assertEqual(cal.auc([5, 5], [5, 5]), 0.5)

    def test_auc_needs_both_sides(self):
        self.assertIsNone(cal.auc([], [1]))
        self.assertIsNone(cal.auc([1], []))


class RocTest(unittest.TestCase):

    def test_threshold_raises_both_recall_and_fpr(self):
        rows = cal.roc_table([0, 4, 8, 12], [10, 20, 30, 40], limit=20, step=4)
        self.assertEqual([row["threshold"] for row in rows], [0, 4, 8, 12, 16, 20])
        self.assertEqual(rows[0]["recall"], 0.25)
        self.assertEqual(rows[0]["fpr"], 0.0)
        self.assertEqual(rows[-1]["recall"], 1.0)
        self.assertEqual(rows[-1]["fpr"], 0.5)

    def test_monotonic(self):
        rows = cal.roc_table([1, 5, 9], [12, 20], limit=30, step=2)
        recalls = [row["recall"] for row in rows]
        fprs = [row["fpr"] for row in rows]
        self.assertEqual(recalls, sorted(recalls))
        self.assertEqual(fprs, sorted(fprs))


class OperatingPointsTest(unittest.TestCase):

    def test_band_sits_between_the_two_points(self):
        positives = [0, 1, 2, 3, 4] * 4
        # 负例 10..109：误判 1% 上限 -> t=10（1 个），5% 上限 -> t=14（5 个）
        negatives = list(range(10, 110))
        points = cal.operating_points(positives, negatives)
        self.assertEqual(points["tight"], 10)
        self.assertEqual(points["loose"], 14)
        # 待确认带 = 两个口径结论不同的那段（松会并、紧不会）
        self.assertEqual(points["band"], (11, 13))
        self.assertFalse(points["conflict"])

    def test_no_band_when_points_overlap(self):
        positives = [0, 20]
        negatives = [1, 40]
        points = cal.operating_points(positives, negatives)
        self.assertIsNone(points["band"])

    def test_empty_input(self):
        points = cal.operating_points([], [])
        self.assertIsNone(points["loose"])
        self.assertIsNone(points["tight"])
        self.assertIsNone(points["band"])
        self.assertIsNone(points["loose_ci"])
        self.assertIsNone(points["tight_ci"])

    def test_points_carry_wilson_ci(self):
        positives = [0, 1, 2, 3, 4] * 4
        negatives = list(range(10, 110))
        points = cal.operating_points(positives, negatives)
        self.assertEqual(points["tight_ci"], cal.wilson(1, 100))
        self.assertEqual(points["loose_ci"], cal.wilson(5, 100))
        self.assertEqual(points["tight_recall_ci"], cal.wilson(20, 20))

    def test_conflict_when_budget_cannot_reach_recall_floor(self):
        # 正例长尾很重：召回 95% 要阈值 >= 40，但负例从 20 起就密集，预算撑不到
        positives = [0] * 18 + [40, 40]
        negatives = list(range(0, 100))
        points = cal.operating_points(positives, negatives)
        self.assertEqual(points["floor"], 40)
        self.assertLess(points["tight"], points["floor"])
        self.assertTrue(points["conflict"])


class WilsonTest(unittest.TestCase):

    def test_interval_brackets_the_point_estimate(self):
        low, high = cal.wilson(4, 780)
        self.assertLess(low, 4 / 780)
        self.assertGreater(high, 4 / 780)

    def test_zero_successes_has_nonzero_upper_bound(self):
        low, high = cal.wilson(0, 100)
        self.assertEqual(low, 0.0)
        self.assertGreater(high, 0.0)

    def test_full_successes_has_upper_bound_at_one(self):
        low, high = cal.wilson(50, 50)
        self.assertEqual(high, 1.0)
        self.assertLess(low, 1.0)

    def test_empty_sample_is_maximally_uncertain(self):
        self.assertEqual(cal.wilson(0, 0), [0.0, 1.0])

    def test_interval_narrows_as_sample_grows(self):
        narrow = cal.wilson(400, 400)
        wide = cal.wilson(10, 10)
        self.assertLess(1 - narrow[0], 1 - wide[0])


class EvaluateAtTest(unittest.TestCase):

    def test_counts_hits_on_both_sides(self):
        row = cal.evaluate_at([0, 2, 30], [1, 40, 50], threshold=2)
        self.assertEqual(row["threshold"], 2)
        self.assertAlmostEqual(row["recall"], 2 / 3, places=4)
        self.assertAlmostEqual(row["fpr"], 1 / 3, places=4)
        self.assertEqual(row["recall_ci"], cal.wilson(2, 3))
        self.assertEqual(row["fpr_ci"], cal.wilson(1, 3))

    def test_empty_sides_yield_none(self):
        row = cal.evaluate_at([], [], threshold=6)
        self.assertIsNone(row["recall"])
        self.assertIsNone(row["recall_ci"])
        self.assertIsNone(row["fpr"])
        self.assertIsNone(row["fpr_ci"])


class SummarizeTest(unittest.TestCase):

    def test_fields(self):
        row = cal.summarize("aHash", [0, 2], [20, 30])
        for key in ("name", "positives", "negatives", "pos_median", "neg_median",
                    "pos_max", "neg_min", "auc", "points"):
            self.assertIn(key, row)
        self.assertEqual(row["pos_max"], 2)
        self.assertEqual(row["neg_min"], 20)


class ReportTest(unittest.TestCase):

    def test_report_has_auc_table_and_caveat(self):
        positives = {"aHash": [0, 1], "DCT-pHash": [0, 1]}
        negatives = {"aHash": [20, 30], "DCT-pHash": [25, 35]}
        stats = [cal.summarize(name, positives[name], negatives[name]) for name in cal.HASH_NAMES]
        text = cal.render_report(stats, positives, negatives, "单测")
        self.assertIn("判别力（AUC）", text)
        self.assertIn("待确认带", text)
        self.assertIn("DCT-pHash", text)
        self.assertIn("合成的", text)

    def test_report_shows_confidence_intervals(self):
        positives = {"aHash": [0, 1], "DCT-pHash": [0, 1]}
        negatives = {"aHash": [20, 30], "DCT-pHash": [25, 35]}
        stats = [cal.summarize(name, positives[name], negatives[name]) for name in cal.HASH_NAMES]
        text = cal.render_report(stats, positives, negatives, "单测")
        self.assertIn("95%CI", text)
        self.assertIn("in-sample", text)

    def test_holdout_section_renders_when_supplied(self):
        positives = {"aHash": [0, 1], "DCT-pHash": [0, 1]}
        negatives = {"aHash": [20, 30], "DCT-pHash": [25, 35]}
        stats = [cal.summarize(name, positives[name], negatives[name]) for name in cal.HASH_NAMES]
        holdout = {"source": "男鞋 2 张", "sizes": (18, 1), "rows": {
            "aHash": {"tight": cal.evaluate_at([0, 1], [20], 6),
                      "loose": cal.evaluate_at([0, 1], [20], 8)}}}
        text = cal.render_report(stats, positives, negatives, "单测", holdout=holdout)
        self.assertIn("跨域验证", text)
        self.assertIn("只验证不参与拟合", text)
        self.assertIn("aHash", text)


if __name__ == "__main__":
    unittest.main()

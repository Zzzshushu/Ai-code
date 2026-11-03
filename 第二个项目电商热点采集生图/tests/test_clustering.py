# -*- coding: utf-8 -*-
"""同源聚类：距离计算、阈值边界、传递合并、缺失指纹与成组门槛。"""
import types
import unittest

from hotshot import clustering

ZERO = "0" * 16
ONE_BIT = "0" * 15 + "f"          # 与 ZERO 距离 4
TWO_BITS = "0" * 14 + "ff"        # 与 ZERO 距离 8，与 ONE_BIT 距离 4
FULL = "f" * 16                   # 与上面全都距离 >= 56


def rec(image_id, phash, **extra):
    return {"id": image_id, "phash": phash, **extra}


class DistanceTest(unittest.TestCase):

    def test_identical_is_zero(self):
        self.assertEqual(clustering.distance(ZERO, ZERO), 0)

    def test_counts_differing_bits(self):
        self.assertEqual(clustering.distance(ZERO, ONE_BIT), 4)
        self.assertEqual(clustering.distance(ZERO, TWO_BITS), 8)
        self.assertEqual(clustering.distance(ZERO, FULL), 64)
        self.assertEqual(clustering.distance(ONE_BIT, TWO_BITS), 4)

    def test_order_does_not_matter(self):
        self.assertEqual(clustering.distance(ONE_BIT, FULL),
                         clustering.distance(FULL, ONE_BIT))

    def test_unusable_values_return_none(self):
        for left, right in ((None, ZERO), ("", ZERO), ("zzzz", ZERO), (ZERO, None),
                            ("1234", ZERO), (ZERO, "1234")):
            self.assertIsNone(clustering.distance(left, right), (left, right))

    def test_to_bits_accepts_upper_and_spaces(self):
        self.assertEqual(clustering.to_bits(" 00FF "), clustering.to_bits("00ff"))


class AssignGroupsTest(unittest.TestCase):

    def test_identical_hashes_share_a_group(self):
        groups = clustering.assign_groups([rec(1, ZERO), rec(2, ZERO)])
        self.assertEqual(groups, {1: "G01", 2: "G01"})

    def test_far_hashes_stay_ungrouped(self):
        self.assertEqual(clustering.assign_groups([rec(1, ZERO), rec(2, FULL)]), {})

    def test_threshold_is_inclusive(self):
        rows = [rec(1, ZERO), rec(2, ONE_BIT)]
        self.assertEqual(clustering.assign_groups(rows, threshold=3), {})
        self.assertEqual(clustering.assign_groups(rows, threshold=4), {1: "G01", 2: "G01"})

    def test_chain_merges_transitively(self):
        # 首尾距离 8 超过阈值 5，但中间有一张把它们连起来
        rows = [rec(1, ZERO), rec(2, ONE_BIT), rec(3, TWO_BITS)]
        groups = clustering.assign_groups(rows, threshold=5)
        self.assertEqual(groups, {1: "G01", 2: "G01", 3: "G01"})

    def test_missing_phash_never_joins_a_group(self):
        rows = [rec(1, ZERO), rec(2, ZERO), rec(3, None), rec(4, "")]
        self.assertEqual(clustering.assign_groups(rows), {1: "G01", 2: "G01"})

    def test_length_mismatch_is_not_compared(self):
        rows = [rec(1, ZERO), rec(2, "00")]
        self.assertEqual(clustering.assign_groups(rows), {})

    def test_min_size_filters_small_groups(self):
        rows = [rec(1, ZERO), rec(2, ZERO)]
        self.assertEqual(clustering.assign_groups(rows, min_size=3), {})
        self.assertEqual(clustering.assign_groups(rows, min_size=2), {1: "G01", 2: "G01"})

    def test_bigger_group_gets_lower_label(self):
        rows = [rec(1, FULL), rec(2, FULL), rec(3, FULL), rec(4, ZERO), rec(5, ZERO)]
        groups = clustering.assign_groups(rows)
        self.assertEqual({groups[1], groups[2], groups[3]}, {"G01"})
        self.assertEqual({groups[4], groups[5]}, {"G02"})

    def test_custom_keys(self):
        rows = [{"id": 1, "phash": ZERO}, {"id": 2, "phash": ZERO}]
        self.assertEqual(clustering.assign_groups(rows), {1: "G01", 2: "G01"})

    def test_accepts_objects_with_attributes(self):
        rows = [types.SimpleNamespace(id=1, phash=ZERO),
                types.SimpleNamespace(id=2, phash=ZERO),
                types.SimpleNamespace(id=3, phash=FULL)]
        self.assertEqual(clustering.assign_groups(rows), {1: "G01", 2: "G01"})

    def test_empty_input(self):
        self.assertEqual(clustering.assign_groups([]), {})


class SummarizeTest(unittest.TestCase):

    def test_counts(self):
        rows = [rec(1, ZERO), rec(2, ZERO), rec(3, FULL), rec(4, None)]
        groups = clustering.assign_groups(rows)
        stats = clustering.summarize(rows, groups)
        self.assertEqual(stats["total_images"], 4)
        self.assertEqual(stats["comparable_images"], 3)
        self.assertEqual(stats["groups"], 1)
        self.assertEqual(stats["grouped_images"], 2)
        self.assertEqual(stats["largest_group"], 2)

    def test_empty(self):
        stats = clustering.summarize([], {})
        self.assertEqual(stats["groups"], 0)
        self.assertEqual(stats["largest_group"], 0)


class CollapseTest(unittest.TestCase):
    """参考图池塌缩：未命中要原样保留，组内只留 medoid 代表图。"""

    def test_unmatched_images_are_kept(self):
        # 与 assign_groups 相反：参考池宁可多留一张，也不能因为算不出指纹就丢掉
        entries = clustering.collapse([rec(1, ZERO), rec(2, FULL), rec(3, None)])
        self.assertEqual([entry["id"] for entry in entries], [1, 2, 3])
        self.assertEqual([entry["size"] for entry in entries], [1, 1, 1])
        self.assertEqual([entry["group"] for entry in entries], [None, None, None])

    def test_group_collapses_to_medoid(self):
        # 距离：1-2 为 4，1-3 为 8，2-3 为 4 -> 到其余点距离和 2 最小
        entries = clustering.collapse([rec(1, ZERO), rec(2, ONE_BIT), rec(3, TWO_BITS)],
                                      threshold=8)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["id"], 2)
        self.assertEqual(entries[0]["members"], [1, 2, 3])
        self.assertEqual(entries[0]["size"], 3)
        self.assertEqual(entries[0]["group"], "G01")

    def test_representative_sits_at_its_original_position(self):
        entries = clustering.collapse(
            [rec(1, ZERO), rec(9, FULL), rec(2, ONE_BIT), rec(3, TWO_BITS)], threshold=8)
        self.assertEqual([entry["id"] for entry in entries], [9, 2])

    def test_min_size_two_keeps_singletons_separate(self):
        entries = clustering.collapse([rec(1, ZERO), rec(2, ONE_BIT)], threshold=8, min_size=3)
        self.assertEqual([entry["id"] for entry in entries], [1, 2])

    def test_empty_input(self):
        self.assertEqual(clustering.collapse([]), [])

    def test_loose_budget_is_looser_than_tight(self):
        self.assertGreater(clustering.THRESHOLD_DCT_LOOSE, clustering.THRESHOLD_DCT_TIGHT)


if __name__ == "__main__":
    unittest.main()

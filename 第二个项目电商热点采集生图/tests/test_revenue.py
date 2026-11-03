# -*- coding: utf-8 -*-
"""佣金接入（hotshot/revenue.py）：heat_metrics -> 选品指标。

字段口径直接取自两个联盟源的真实 fixture（见 tests/test_union_sources.py），
所以这里的期望值同时也是「采集层写进去的字段名没被改过」的守卫。
"""
import json
import unittest

from hotshot import report, revenue

TAOBAO = {"source": "taobao_tbk_upgrade", "commission_rate": 45, "commission_amount": 1.57,
          "annual_vol": "6万+", "annual_vol_num": 60000, "tk_total_sales": "5000"}
JD = {"source": "jd_union_rank", "commission": 8.18, "commission_share": 2.0,
      "comments": 1000, "good_comments_share": 98}


class MetricsTest(unittest.TestCase):

    def test_taobao_fields(self):
        """淘客：单件佣金取 commission_amount，销量代理取年销量（tk_total_sales 是分档值）。"""
        result = revenue.metrics(TAOBAO)
        self.assertEqual(result["commission_yuan"], 1.57)
        self.assertEqual(result["rate_raw"], 45)
        self.assertEqual(result["rate_field"], "commission_rate")
        self.assertEqual(result["rate_pct"], 0.45)           # 45 ÷ 100
        self.assertEqual(result["volume"], 60000)
        self.assertEqual(result["volume_basis"], "年销量")
        self.assertEqual(result["scale_yuan"], 94200.0)      # 1.57 × 60000
        self.assertFalse(result["scale_is_proxy"])            # 年销量是真销量口径
        self.assertEqual(result["note"], "")

    def test_jd_fields(self):
        """京东：单件佣金取 commission，销量代理取累计评论数。"""
        result = revenue.metrics(JD)
        self.assertEqual(result["commission_yuan"], 8.18)
        self.assertEqual(result["rate_raw"], 2.0)
        self.assertEqual(result["rate_field"], "commission_share")
        self.assertEqual(result["rate_pct"], 2.0)             # 本身就是百分比
        self.assertEqual(result["volume"], 1000)
        self.assertEqual(result["volume_basis"], "累计评论数")
        self.assertEqual(result["scale_yuan"], 8180.0)        # 8.18 × 1000
        self.assertTrue(result["scale_is_proxy"])             # 评论数只是代理，不是销量

    def test_annual_vol_wins_over_comments(self):
        """两个口径都在时年销量优先：它是销量，评论数是代理。"""
        both = {"annual_vol_num": 300, "comments": 99999}
        self.assertEqual(revenue.volume(both), (300, "年销量"))

    def test_missing_is_none_not_zero(self):
        """缺失必须是 None——算成 0 会跟「真的有 0 佣金」混成一样。"""
        result = revenue.metrics({"source": "jd_union_rank"})
        self.assertIsNone(result["commission_yuan"])
        self.assertIsNone(result["rate_raw"])
        self.assertIsNone(result["volume"])
        self.assertIsNone(result["scale_yuan"])
        self.assertFalse(result["scale_is_proxy"])            # 算不出来就谈不上代理
        self.assertEqual(result["volume_basis"], "")
        self.assertTrue(result["note"])

    def test_scale_needs_both_factors(self):
        self.assertIsNone(revenue.metrics({"commission_amount": 2.0})["scale_yuan"])
        self.assertIsNone(revenue.metrics({"comments": 100})["scale_yuan"])

    def test_accepts_json_text(self):
        """ORM 给的是 dict，裸 SQL 给的是 JSON 文本（台账就是裸 SQL）——两种必须同结果。

        2026-10-12 之前只认 dict，导致台账的佣金列整列落空。
        """
        self.assertEqual(revenue.metrics(json.dumps(TAOBAO, ensure_ascii=False)),
                         revenue.metrics(TAOBAO))
        self.assertEqual(revenue.commission_yuan(json.dumps(JD, ensure_ascii=False)), 8.18)
        self.assertIsNone(revenue.commission_yuan("不是 JSON"))       # 解析失败当空，不抛
        self.assertIsNone(revenue.commission_yuan("[1, 2]"))          # 不是对象也当空

    def test_taobao_rate_divisor_matches_real_rows(self):
        """淘客 commission_rate 要 ÷100 才是百分比。

        2026-10-12 用库里全部商品反算验证过：26/26 条满足 金额/价格×100 == rate/100。
        这里锁一条真实行的数值，免得以后有人把 ÷100 当多余删掉。
        """
        row = {"commission_amount": 4.24, "commission_rate": 135.0}   # Kappa 女鞋真实行（价格 314.00）
        result = revenue.metrics(row)
        self.assertEqual(result["rate_pct"], 1.35)
        self.assertAlmostEqual(result["commission_yuan"] / 314.0 * 100,
                               result["rate_pct"], places=2)

    def test_jd_rate_matches_real_row(self):
        """京东 commission_share 本身就是百分比：409.00 × 2% = 8.18。"""
        result = revenue.metrics({"commission": 8.18, "commission_share": 2.0})
        self.assertEqual(result["rate_pct"], 2.0)
        self.assertAlmostEqual(result["commission_yuan"] / 409.0 * 100,
                               result["rate_pct"], places=2)

    def test_broken_input_does_not_crash(self):
        """heat_metrics 是 JSON 列，历史行可能是 None / 空 / 意外类型。"""
        for bad in (None, {}, [], "x", 0, {"commission_amount": "abc", "comments": ""}):
            with self.subTest(bad=bad):
                self.assertIsNone(revenue.metrics(bad)["scale_yuan"])

    def test_note_says_what_is_missing(self):
        self.assertEqual(revenue.metrics({"commission": 1.0, "comments": 2})["note"], "")
        self.assertIn("单件佣金", revenue.metrics({"comments": 2})["note"])
        self.assertIn("销量", revenue.metrics({"commission": 1.0})["note"])


class SortTest(unittest.TestCase):

    def test_higher_scale_first_and_unknown_last(self):
        ordered = sorted([JD, {}, TAOBAO], key=revenue.sort_value)
        self.assertEqual(ordered, [TAOBAO, JD, {}])

    def test_unknown_does_not_beat_a_real_zero_scale(self):
        """算不出来 ≠ 规模为 0，但也不能因此排到算得出来之前。"""
        zero = {"commission_amount": 0, "annual_vol_num": 0}
        self.assertLess(revenue.sort_value(zero), revenue.sort_value({}))

    def test_rate_sort_needs_no_volume(self):
        """按佣金率排只需要佣金率字段，不需要销量——所以能排的商品更多。"""
        only_rate = {"commission_rate": 270.0}          # 没有销量，规模算不出来
        self.assertTrue(revenue.sort_value(only_rate)[0])              # 规模排序里沉底
        self.assertEqual(revenue.sort_value(only_rate, by="rate"), (False, -2.7))
        self.assertLess(revenue.sort_value(only_rate, by="rate"),
                        revenue.sort_value({"commission_rate": 90.0}, by="rate"))


class ReportLineTest(unittest.TestCase):
    """报告商品卡上的佣金一行。代理口径必须就地标明——报告是给运营看的，最容易被误读。"""

    def test_taobao_line_has_no_proxy_warning(self):
        text = report._commission_text({"heat_metrics": TAOBAO})
        self.assertIn("单件佣金 ¥1.57", text)
        self.assertIn("0.45%", text)
        self.assertIn("年销量 60000", text)
        self.assertNotIn("代理", text)

    def test_jd_line_marks_proxy(self):
        text = report._commission_text({"heat_metrics": JD})
        self.assertIn("单件佣金 ¥8.18", text)
        self.assertIn("累计评论数 1000", text)
        self.assertIn("代理口径", text)

    def test_no_commission_renders_nothing(self):
        for product in ({}, {"heat_metrics": {}}, {"heat_metrics": None}):
            with self.subTest(product=product):
                self.assertEqual(report._commission_text(product), "")

    def test_selection_line_shows_score_and_note(self):
        """选品分要进报告：运营看报告时得知道「为什么先做这件」。"""
        line = report._selection_text({"match_score": 41.5, "selection_detail": {}})
        self.assertEqual(line, " · 选品分 41.5")
        with_note = report._selection_text({
            "match_score": 12.0,
            "selection_detail": {"version": 2, "note": "该源未返回单件佣金"}})
        self.assertIn("选品分 12.0", with_note)
        self.assertIn("该源未返回单件佣金", with_note)

    def test_unscored_product_renders_nothing(self):
        """没跑过分析是空串不是 0 分——报告里空着才看得出「这件还没打分」。"""
        for product in ({}, {"match_score": None}, {"match_score": None, "selection_detail": None}):
            with self.subTest(product=product):
                self.assertEqual(report._selection_text(product), "")


if __name__ == "__main__":
    unittest.main()

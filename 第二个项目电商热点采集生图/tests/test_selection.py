# -*- coding: utf-8 -*-
"""选品打分（hotshot/selection.py）：佣金/卖点 -> 可复现的 0-100 分。

这一组用例守的是「换算式」这件事本身：
旧算式 `60 + 8 × 卖点数` 只数卖点、不看钱，而且跟着模型输出漂；
新算式必须只吃确定性字段，且卖点数相同、佣金不同的两件货要得到不同的分。
"""
import unittest
from datetime import date
from unittest import mock

from sqlalchemy import select

from hotshot import pipeline, selection
from hotshot.models import product_item
from hotshot.sources import NormalizedProduct
from tests.support import TempEnvMixin, add_image, add_product, make_png

# 取自 tests/test_revenue.py 的真实字段口径：淘客 commission_amount + annual_vol_num
RICH = {"source": "taobao_tbk_upgrade", "commission_amount": 5.0,
        "commission_rate": 200, "annual_vol_num": 20000}          # 规模 10 万、佣金率 2%
POOR = {"source": "taobao_tbk_upgrade", "commission_amount": 0.5,
        "commission_rate": 200, "annual_vol_num": 100}             # 规模 50、佣金率 2%
JD = {"source": "jd_union_rank", "commission": 8.18, "commission_share": 2.0,
      "comments": 1000}                                            # 京东：评论数当销量代理


class ScoreTest(unittest.TestCase):

    def test_factors_and_version_are_returned(self):
        result = selection.score(RICH, ["a", "b", "c"], crowding=1)
        self.assertEqual(result["version"], selection.VERSION)
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["factors"]["scale"], 1.0)          # 10 万 = 规模满分
        self.assertEqual(result["factors"]["points"], 0.6)         # 3 / 5
        self.assertEqual(result["crowding_factor"], 1.0)           # 库里只有这一件
        self.assertEqual(result["inputs"]["scale_yuan"], 100000.0)
        self.assertEqual(result["inputs"]["selling_points"], 3)
        self.assertEqual(result["note"], "")
        self.assertTrue(0 < result["score"] <= 100)

    def test_same_selling_points_different_pay_differ(self):
        """旧算法的死穴：卖点一样多分数就一样，哪怕一件能赚 10 万、一件只能赚 50。"""
        rich = selection.score(RICH, ["a", "b", "c"], crowding=1)
        poor = selection.score(POOR, ["a", "b", "c"], crowding=1)
        self.assertGreater(rich["score"], poor["score"])
        self.assertEqual(poor["factors"]["points"], rich["factors"]["points"])  # 卖点因子确实相同

    def test_money_beats_a_pile_of_selling_points(self):
        """主因子的含义：佣金好的款，卖点少也该排在佣金差的「卖点王」前面。"""
        rich = selection.score(RICH, ["a"], crowding=1)
        poor = selection.score(POOR, ["a", "b", "c", "d", "e"], crowding=1)
        self.assertGreater(rich["score"], poor["score"])

    def test_reproducible(self):
        """同一份输入重算必须一样——这是取代旧算式（跟模型漂移）的全部理由。"""
        first = selection.score(RICH, ["a", "b"], crowding=7)
        second = selection.score(RICH, ["a", "b"], crowding=7)
        self.assertEqual(first, second)

    def test_missing_commission_is_dropped_not_zeroed(self):
        """缺佣金是「数据缺失」不是「货不好」：该项剔除、权重摊回，不能被判 0 分。"""
        result = selection.score({"source": "jd_union_rank"}, ["a", "b", "c"], crowding=1)
        self.assertIsNone(result["factors"]["scale"])
        self.assertIsNone(result["factors"]["rate"])
        self.assertEqual(result["missing"], ["rate", "scale"])
        self.assertEqual(result["weights"]["points"], 0.15)        # 权重表本身不动
        self.assertAlmostEqual(result["score"], 100 * 0.6, places=2)   # 权重摊回卖点因子
        self.assertIn("卖点", result["note"])

    def test_selling_points_none_and_empty_are_different(self):
        """None = 还没分析过（缺数据）；[] = 分析过但没提炼出卖点（真 0 分）。"""
        self.assertIsNone(selection.score(RICH, None, crowding=1)["factors"]["points"])
        self.assertEqual(selection.score(RICH, [], crowding=1)["factors"]["points"], 0.0)
        not_analyzed = selection.score(RICH, None, crowding=1)
        analyzed_empty = selection.score(RICH, [], crowding=1)
        self.assertIn("points", not_analyzed["missing"])
        self.assertNotIn("points", analyzed_empty["missing"])
        self.assertGreater(not_analyzed["score"], analyzed_empty["score"])

    def test_note_says_what_is_missing_and_what_the_score_uses(self):
        """提示要同时讲清「缺什么」与「这个分是按什么算的」，否则会被当成废分直接丢掉。"""
        only_points = selection.score({"source": "jd_union_rank"}, ["a", "b"], crowding=1)
        self.assertIn("佣金规模、佣金率", only_points["note"])
        self.assertIn("卖点丰富度", only_points["note"])
        nothing = selection.score({}, None, crowding=1)
        self.assertEqual(nothing["score"], 0.0)
        self.assertEqual(nothing["note"], "佣金、销量与卖点全缺，无法算分")

    def test_crowding_discounts_the_whole_score(self):
        lone = selection.score(RICH, ["a"], crowding=1)
        crowded = selection.score(RICH, ["a"], crowding=10)
        self.assertEqual(selection.crowding_factor(1), 1.0)
        self.assertEqual(selection.crowding_factor(10), 0.5)
        self.assertEqual(selection.crowding_factor(100), 0.3333)
        self.assertAlmostEqual(crowded["score"], round(lone["score"] / 2, 2), places=1)
        self.assertEqual(crowded["inputs"]["candidates"], 10)

    def test_score_is_clamped(self):
        huge = {"commission_amount": 99999.0, "commission_rate": 100000, "annual_vol_num": 10 ** 9}
        result = selection.score(huge, ["a"] * 99, crowding=1)
        self.assertLessEqual(result["score"], 100.0)
        self.assertGreaterEqual(result["score"], 0.0)


class ApplyTest(TempEnvMixin, unittest.TestCase):
    """`selection.apply()`：唯一的落库入口，不联网不调模型，幂等可自愈。"""

    def _row(self, pid):
        with self.engine.connect() as conn:
            return dict(conn.execute(select(product_item).where(
                product_item.c.id == pid)).mappings().first())

    def test_scores_without_any_analysis(self):
        """没跑过分析也要有分：卖点因子剔除、权重摊回佣金口径，这正是采集阶段该给的分。"""
        pid = add_product(self.engine, origin_id="a", title="佣金好的鞋",
                          platform="taobao", category="女鞋", heat_metrics=RICH)
        self.assertEqual(selection.apply(self.engine, [pid])["changed"], 1)
        row = self._row(pid)
        self.assertGreater(float(row["match_score"]), 0)
        self.assertEqual(row["selection_detail"]["missing"], ["points"])
        self.assertIn("卖点丰富度", row["selection_detail"]["note"])

    def test_uses_stored_selling_points(self):
        """分析过的商品：卖点因子要算进来（分比只有佣金口径时高）。"""
        pid = add_product(self.engine, origin_id="a", title="分析过的鞋",
                          platform="taobao", category="女鞋", heat_metrics=RICH,
                          analysis_detail={"desc": "白色", "selling_points": ["a"] * 5})
        selection.apply(self.engine, [pid])
        row = self._row(pid)
        self.assertEqual(row["selection_detail"]["missing"], [])
        self.assertEqual(row["selection_detail"]["inputs"]["selling_points"], 5)
        self.assertGreater(float(row["match_score"]), 60)

    def test_idempotent_and_heals_missing_detail(self):
        """幂等：重跑不写库；但明细缺失（老数据）时即使分数没变也要补写。"""
        pid = add_product(self.engine, origin_id="a", title="鞋", platform="taobao",
                          category="女鞋", heat_metrics=RICH)
        self.assertEqual(selection.apply(self.engine, [pid])["changed"], 1)
        first = self._row(pid)
        again = selection.apply(self.engine, [pid])
        self.assertEqual((again["scored"], again["changed"]), (1, 0))
        self.assertEqual(self._row(pid)["updated_at"], first["updated_at"])
        with self.engine.begin() as conn:              # 模拟「分在、依据丢了」的老数据
            conn.execute(product_item.update().where(product_item.c.id == pid)
                         .values(selection_detail=None))
        healed = selection.apply(self.engine, [pid])
        self.assertEqual(healed["changed"], 1)
        self.assertIsNotNone(self._row(pid)["selection_detail"])

    def test_whole_table_and_empty_ids(self):
        add_product(self.engine, origin_id="a", title="甲", platform="taobao",
                    category="女鞋", heat_metrics=RICH)
        add_product(self.engine, origin_id="b", title="乙", platform="jd",
                    category="女鞋", heat_metrics=JD)
        outcome = selection.apply(self.engine)
        self.assertEqual(outcome, {"scored": 2, "changed": 2})
        self.assertEqual(selection.apply(self.engine, []), {"scored": 0, "changed": 0})

    def test_stale_version_breakdown_is_rewritten(self):
        """换过算式 / 折扣口径后，旧版本明细即使分数没变也要重写，否则 version 字段形同虚设。"""
        pid = add_product(self.engine, origin_id="a", title="鞋", platform="taobao",
                          category="女鞋", heat_metrics=RICH)
        selection.apply(self.engine, [pid])
        stale = dict(self._row(pid)["selection_detail"])
        stale["version"] = selection.VERSION - 1
        with self.engine.begin() as conn:
            conn.execute(product_item.update().where(product_item.c.id == pid)
                         .values(selection_detail=stale))
        self.assertEqual(selection.apply(self.engine, [pid])["changed"], 1)
        self.assertEqual(self._row(pid)["selection_detail"]["version"], selection.VERSION)

    def test_crowding_counts_dedupe_and_price_band(self):
        """同一件货跨天重采只算一件；竞品按价格带数，不按整个品类数。"""
        for day in ("2026-10-11", "2026-10-12"):
            add_product(self.engine, origin_id="same", title="同一件货", platform="taobao",
                        category="女鞋", price=300, collection_date=date.fromisoformat(day))
        add_product(self.engine, origin_id="near", title="同价位", platform="taobao",
                    category="女鞋", price=350)
        add_product(self.engine, origin_id="far", title="另一价位", platform="taobao",
                    category="女鞋", price=1200)
        counts = selection.crowding_counts(self.engine)
        # same 有两行（跨天重采）只算一件：同价位 {same, near} = 2 件
        self.assertEqual(counts[("taobao", "女鞋", "same")]["candidates"], 2)
        self.assertEqual(counts[("taobao", "女鞋", "near")]["candidates"], 2)
        self.assertEqual(counts[("taobao", "女鞋", "far")]["candidates"], 1)     # 1200 自成一档
        self.assertEqual(counts[("taobao", "女鞋", "far")]["category_candidates"], 3)
        self.assertEqual(counts[("taobao", "女鞋", "far")]["basis"], "price_band")

    def test_missing_price_falls_back_to_category_count(self):
        """缺价的候选退回品类口径：信息更粗，但不会因为没价格就免折扣。"""
        add_product(self.engine, origin_id="noprice", title="没记价", platform="taobao",
                    category="女鞋")
        add_product(self.engine, origin_id="priced", title="有价", platform="taobao",
                    category="女鞋", price=300)
        counts = selection.crowding_counts(self.engine)
        self.assertEqual(counts[("taobao", "女鞋", "noprice")]["basis"], "category")
        self.assertEqual(counts[("taobao", "女鞋", "noprice")]["candidates"], 2)

    def test_same_category_different_price_band_is_not_discounted(self):
        """真实工作流是一次跑一个品类：价格带必须把同品类内的商品区分开，否则折扣形同虚设。"""
        cheap = add_product(self.engine, origin_id="cheap", title="99 元的鞋", platform="taobao",
                            category="女鞋", price=99, heat_metrics=RICH)
        for index in range(5):                       # 五件 ¥100 的低价对手（与 cheap 同带）
            add_product(self.engine, origin_id=f"low{index}", title="低价对手", platform="taobao",
                        category="女鞋", price=100)
        premium = add_product(self.engine, origin_id="premium", title="1299 元的鞋", platform="taobao",
                              category="女鞋", price=1299, heat_metrics=RICH)
        selection.apply(self.engine)
        cheap_detail = self._row(cheap)["selection_detail"]
        premium_detail = self._row(premium)["selection_detail"]
        self.assertEqual(cheap_detail["inputs"]["candidates"], 6)          # cheap + 5 个同带对手
        self.assertEqual(premium_detail["inputs"]["candidates"], 1)        # 高价带只有它自己
        self.assertEqual(premium_detail["inputs"]["category_candidates"], 7)
        self.assertGreater(float(self._row(premium)["match_score"]),
                           float(self._row(cheap)["match_score"]))



class DistributionTest(TempEnvMixin, unittest.TestCase):
    """选品分分布 + 阈值预览：设置页的 min_match_score 不再是盲设。"""

    def test_percentiles_histogram_and_threshold_preview(self):
        for index, score in enumerate((0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 90.0)):
            add_product(self.engine, origin_id=f"p{index}", title=f"鞋{index}",
                        platform="taobao", category="女鞋", match_score=score)
        add_product(self.engine, origin_id="noscore", title="没打分", platform="taobao",
                    category="女鞋")
        data = selection.distribution(self.engine, threshold=30)
        self.assertEqual((data["total"], data["scored"], data["unscored"]), (9, 8, 1))
        self.assertEqual((data["min"], data["max"]), (0.0, 90.0))
        self.assertAlmostEqual(data["median"], 35.0, places=2)          # (30 + 40) / 2
        self.assertEqual(len(data["histogram"]), len(selection.SCORE_BUCKETS) + 1)
        self.assertEqual(sum(b["count"] for b in data["histogram"]), 8)  # 直方图只数打过分的
        self.assertEqual(data["threshold"]["kept"], 5)                   # >= 30 的有 5 件
        self.assertEqual(data["threshold"]["total"], 9)
        self.assertEqual(data["version"], selection.VERSION)

    def test_dedupes_recollect_and_zero_threshold_keeps_all(self):
        """同一件货跨天重采只算一件（取最新一行）；阈值 0 = 不筛，保留全部。"""
        add_product(self.engine, origin_id="same", title="同一件", platform="taobao",
                    match_score=5.0, collection_date=date.fromisoformat("2026-10-11"))
        add_product(self.engine, origin_id="same", title="同一件", platform="taobao",
                    match_score=55.0, collection_date=date.fromisoformat("2026-10-12"))
        data = selection.distribution(self.engine, threshold=0)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["max"], 55.0)                              # 最新那一行
        self.assertEqual(data["threshold"]["kept"], 1)
        self.assertEqual(data["threshold"]["ratio"], 1.0)

    def test_empty_database_does_not_blow_up(self):
        data = selection.distribution(self.engine, threshold=20)
        self.assertEqual((data["total"], data["scored"], data["median"]), (0, 0, None))
        self.assertEqual(data["threshold"]["kept"], 0)


class CollectScoringTest(TempEnvMixin, unittest.TestCase):
    """采集阶段就要出分：选品结论不能挂在「下载图片 / 调模型看图」后面。"""

    def test_collect_scores_without_touching_models(self):
        item = NormalizedProduct(platform="taobao_union", origin_id="tb1", title="回力女鞋",
                                 category="女鞋", image_urls=["http://img/1.jpg"],
                                 heat_metrics=RICH)
        ctx = {"trace_id": "t-collect-score"}
        with mock.patch.object(pipeline, "fetch_items", return_value=[item]), \
                mock.patch.object(pipeline.vlm, "analyze",
                                  side_effect=AssertionError("采集阶段不该调视觉模型")):
            outcome = pipeline.stage_collect(self.engine, ctx, "taobao_union", 3, "女鞋")
        self.assertEqual((outcome["rows"], outcome["scored"], outcome["flagged"]), (1, 1, 0))
        with self.engine.connect() as conn:
            row = dict(conn.execute(select(product_item).where(
                product_item.c.id == ctx["products"][0]["id"])).mappings().first())
        self.assertIsNotNone(row["match_score"])                   # 没图没分析也有分
        self.assertEqual(row["selection_detail"]["version"], selection.VERSION)
        self.assertEqual(row["selection_detail"]["missing"], ["points"])


class StageAnalyzeScoringTest(TempEnvMixin, unittest.TestCase):

    def _ctx(self, entries, images):
        return {"trace_id": "t-score", "products": entries, "images": images,
                "analysis": {}, "assets": [], "trend": {}, "params": {}}

    def _product(self, origin_id, title, heat=None, match_score=None, platform="taobao",
                 category="女鞋"):
        pid = add_product(self.engine, origin_id=origin_id, title=title, platform=platform,
                          category=category, heat_metrics=heat, match_score=match_score)
        rel = f"output/products/{pid}/main.png"
        make_png(self.tmp / rel)
        image_id = add_image(self.engine, pid, rel, phash=f"ph-{origin_id}")
        entry = {"id": pid, "item": NormalizedProduct(
            platform=platform, origin_id=origin_id, title=title)}
        image = {"id": image_id, "product_id": pid, "status": "ok",
                 "local_path": rel, "phash": f"ph-{origin_id}"}
        return pid, entry, image

    def _row(self, pid):
        with self.engine.connect() as conn:
            return dict(conn.execute(select(product_item).where(
                product_item.c.id == pid)).mappings().first())

    def test_writes_score_and_breakdown(self):
        pid, entry, image = self._product("rich", "佣金好的鞋", heat=RICH)
        with mock.patch.object(pipeline.vlm, "analyze",
                               return_value={"desc": "白色厚底", "selling_points": ["a"] * 5}):
            outcome = pipeline.stage_analyze(self.engine, self._ctx([entry], [image]))
        self.assertEqual(outcome["analyzed"], 1)
        self.assertEqual(outcome["rescored"], 1)
        row = self._row(pid)
        detail = row["selection_detail"]
        self.assertEqual(detail["version"], selection.VERSION)
        self.assertEqual(detail["missing"], [])
        self.assertAlmostEqual(float(row["match_score"]), detail["score"], places=2)
        # 分项明细要一起落库，否则前端拿不到「为什么是这个分」
        self.assertIn("scale", detail["factors"])
        self.assertEqual(detail["inputs"]["candidates"], 1)

    def test_reuse_recomputes_score_without_calling_model(self):
        """分析结果复用，但佣金后来补齐了 -> 分数要跟着涨，且不能再花钱调模型。"""
        pid, entry, image = self._product("poor", "先没佣金后补上", heat=POOR)
        with mock.patch.object(pipeline.vlm, "analyze",
                               return_value={"desc": "素色", "selling_points": ["a", "b"]}):
            pipeline.stage_analyze(self.engine, self._ctx([entry], [image]))
        before = float(self._row(pid)["match_score"])
        with self.engine.begin() as conn:
            conn.execute(product_item.update().where(product_item.c.id == pid)
                         .values(heat_metrics=RICH))
        with mock.patch.object(pipeline.vlm, "analyze",
                               side_effect=AssertionError("复用分支不该再调视觉模型")):
            outcome = pipeline.stage_analyze(self.engine, self._ctx([entry], [image]))
        self.assertEqual(outcome["reused"], 1)
        self.assertEqual(outcome["analyzed"], 0)
        self.assertEqual(outcome["rescored"], 1)
        self.assertGreater(float(self._row(pid)["match_score"]), before)

    def test_unchanged_score_does_not_rewrite_row(self):
        """分数没变就不写库：避免每轮跑管线都把 updated_at 抖一遍。"""
        pid, entry, image = self._product("stable", "分数稳定", heat=RICH)
        with mock.patch.object(pipeline.vlm, "analyze",
                               return_value={"desc": "白色", "selling_points": ["a", "b"]}):
            pipeline.stage_analyze(self.engine, self._ctx([entry], [image]))
        first = self._row(pid)["updated_at"]
        with mock.patch.object(pipeline.vlm, "analyze",
                               side_effect=AssertionError("复用分支不该再调视觉模型")):
            outcome = pipeline.stage_analyze(self.engine, self._ctx([entry], [image]))
        self.assertEqual(outcome["rescored"], 0)
        self.assertEqual(self._row(pid)["updated_at"], first)

    def test_crowding_is_per_source_and_price_band(self):
        """竞品密度只在同源、同品类、同价位内累积：别家平台/别的价格带不该压低这一件。"""
        for index in range(3):
            add_product(self.engine, origin_id=f"filler{index}", title=f"凑数鞋{index}",
                        platform="taobao", category="女鞋", price=300)
        pid, entry, image = self._product("lonely", "别人的邻居", heat=RICH, platform="jd")
        with mock.patch.object(pipeline.vlm, "analyze",
                               return_value={"desc": "白色", "selling_points": ["a"]}):
            pipeline.stage_analyze(self.engine, self._ctx([entry], [image]))
        detail = self._row(pid)["selection_detail"]
        self.assertEqual(detail["inputs"]["candidates"], 1)        # 京东这批只有它自己，不跟淘宝混算
        self.assertEqual(detail["crowding_factor"], 1.0)


if __name__ == "__main__":
    unittest.main()

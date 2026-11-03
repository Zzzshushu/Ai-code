# -*- coding: utf-8 -*-
"""选品推荐（hotshot/recommend.py）：先过硬门槛，再在组内排序，给「今天做哪几件」。

这一组用例守的是「别把不可比的分数排到前面」：
未评分 / 佣金口径缺 / 规模小到主因子记 0 / 评论数代理口径 / 零卖点 都不能进推荐清单，
而它们恰恰都是 `ORDER BY match_score DESC` 会顶到前面的那几类。
"""
import unittest
from datetime import date

from sqlalchemy import select

from hotshot import api, recommend, selection
from hotshot.models import product_item
from tests.support import TempEnvMixin, add_product

# 淘客口径：单件佣金 ¥5 × 年销量 20000 = 规模 10 万（算式里记满分）
RICH = {"source": "taobao_tbk_upgrade", "commission_amount": 5.0,
        "commission_rate": 200, "annual_vol_num": 20000}
# 仍然能赚，但规模只有 ¥2500，主因子拿不到满分
OK = {"source": "taobao_tbk_upgrade", "commission_amount": 0.5,
      "commission_rate": 200, "annual_vol_num": 5000}
# 规模 ¥50 < SCALE_FLOOR(100)：主因子按定义记 0 分
TINY = {"source": "taobao_tbk_upgrade", "commission_amount": 0.5,
        "commission_rate": 200, "annual_vol_num": 100}
# 京东：累计评论数当销量代理
JD = {"source": "jd_union_rank", "commission": 6.38, "commission_share": 2.0,
      "comments": 50000}


class RecommendTest(TempEnvMixin, unittest.TestCase):

    def seed(self, origin_id, metrics=RICH, platform="taobao", category="女鞋",
             title=None, **extra):
        return add_product(self.engine, origin_id=origin_id,
                           title=title or f"{origin_id}鞋", platform=platform,
                           category=category, heat_metrics=metrics, **extra)

    def reasons_of(self, data, group_index=0):
        return {entry["product_id"]: entry["reason"]
                for entry in data["groups"][group_index]["excluded"]}

    # ---------------------------------------------------------- 排序与理由

    def test_ranks_by_score_and_explains_each_pick(self):
        """推荐清单按选品分降序，且每一件都给出「分从哪来」的人话理由。"""
        rich = self.seed("rich", price=199)
        ok = self.seed("ok", OK, price=189)      # 记了价才走「同价位」口径，缺价会退回品类口径
        selection.apply(self.engine)
        data = recommend.recommend(self.engine, category="女鞋", platform="taobao")
        self.assertTrue(data["scoped"])
        self.assertEqual([item["product_id"] for item in data["items"]], [rich, ok])
        top = data["items"][0]
        self.assertGreater(top["score"], data["items"][1]["score"])
        self.assertTrue(any("佣金规模约" in line for line in top["reasons"]))
        self.assertTrue(any("佣金率" in line for line in top["reasons"]))
        self.assertTrue(any("同价位" in line for line in top["reasons"]))
        self.assertEqual(top["title"], "rich鞋")          # 展示要用的字段都在
        self.assertEqual(top["revenue"]["volume_basis"], "年销量")

    def test_repeated_calls_are_identical(self):
        """同一份库重跑必须一样：推荐里的排序不能带随机性（同分时按佣金率/规模/id 定位）。"""
        for index, metrics in enumerate((RICH, OK, TINY)):
            self.seed(f"p{index}", metrics)
        selection.apply(self.engine)
        first = recommend.recommend(self.engine, limit=2, category="女鞋", platform="taobao")
        second = recommend.recommend(self.engine, limit=2, category="女鞋", platform="taobao")
        self.assertEqual(first, second)

    def test_does_not_write_to_database(self):
        """推荐是读：跑一次不能改分、不能动 updated_at（页面每次打开都会调它）。"""
        pid = self.seed("a")
        selection.apply(self.engine)
        with self.engine.connect() as conn:
            before = dict(conn.execute(select(product_item).where(
                product_item.c.id == pid)).mappings().first())
        recommend.recommend(self.engine, category="女鞋", platform="taobao")
        with self.engine.connect() as conn:
            after = dict(conn.execute(select(product_item).where(
                product_item.c.id == pid)).mappings().first())
        self.assertEqual(before, after)

    # ---------------------------------------------------------- 硬门槛

    def test_unscored_is_excluded_not_treated_as_zero(self):
        """没算过分是「缺数据」不是 0 分：要提示去重算，不能当低分排在末尾。"""
        scored = self.seed("scored", match_score=50.0)
        never = self.seed("never", title="没算过分的鞋")
        data = recommend.recommend(self.engine, category="女鞋", platform="taobao")
        self.assertEqual(self.reasons_of(data), {never: "unscored"})
        self.assertEqual([item["product_id"] for item in data["items"]], [scored])
        self.assertTrue(any("重算选品分" in note for note in data["notes"]))

    def test_missing_commission_is_excluded(self):
        """两个源都没给佣金 -> 规模算不出来 -> 剩下的分只由卖点撑，不能拿来挑货。"""
        self.seed("nofee", metrics={"source": "taobao_tbk_upgrade"})
        selection.apply(self.engine)
        data = recommend.recommend(self.engine, category="女鞋", platform="taobao")
        self.assertIn("no_commission", set(self.reasons_of(data).values()))
        self.assertEqual(data["groups"][0]["items"], [])

    def test_tiny_scale_is_excluded(self):
        """规模低于 SCALE_FLOOR 时主因子记 0 分，分数只剩佣金率撑——不能算选品分。"""
        self.seed("tiny", TINY)
        selection.apply(self.engine)
        data = recommend.recommend(self.engine, category="女鞋", platform="taobao")
        self.assertEqual(list(self.reasons_of(data).values()), ["scale_too_small"])
        self.assertGreater(data["groups"][0]["excluded"][0]["score"], 0)   # 分数不低，但主因子是 0

    def test_proxy_volume_excluded_unless_opted_in(self):
        self.seed("jd", JD, platform="jd")
        selection.apply(self.engine)
        default = recommend.recommend(self.engine, category="女鞋", platform="jd")
        self.assertEqual(list(self.reasons_of(default).values()), ["proxy_volume"])
        self.assertTrue(any("代理" in note for note in default["notes"]))
        opted = recommend.recommend(self.engine, category="女鞋", platform="jd",
                                    include_proxy=True)
        self.assertEqual(len(opted["items"]), 1)
        self.assertTrue(any("代理值" in line for line in opted["items"][0]["warnings"]))
        self.assertEqual(opted["items"][0]["revenue"]["scale_is_proxy"], True)

    def test_below_floor_excluded_and_min_score_overrides_setting(self):
        """门槛默认跟生图阶段的跳过阈值一致，传 min_score 就按传的来。"""
        self.seed("rich")
        self.seed("ok", OK)
        selection.apply(self.engine)
        loose = recommend.recommend(self.engine, category="女鞋", platform="taobao")
        self.assertEqual(len(loose["items"]), 2)
        strict = recommend.recommend(self.engine, category="女鞋", platform="taobao",
                                     min_score=40)
        self.assertEqual([item["product_id"] for item in strict["items"]],
                         [loose["items"][0]["product_id"]])
        self.assertEqual(list(self.reasons_of(strict).values()), ["below_floor"])
        self.assertIn("below_floor", strict["groups"][0]["excluded_counts"])

    def test_analyzed_but_no_selling_points_is_excluded(self):
        """[] = 分析过但一个卖点都没提炼出来（写不出文案）；None = 还没分析（缺数据，不算）。"""
        blank = self.seed("blank", analysis_detail={"desc": "白鞋", "selling_points": []})
        never = self.seed("never", title="还没分析的鞋")
        selection.apply(self.engine)
        data = recommend.recommend(self.engine, category="女鞋", platform="taobao")
        self.assertEqual(self.reasons_of(data), {blank: "no_selling_points"})
        self.assertEqual([item["product_id"] for item in data["items"]], [never])
        self.assertTrue(any("还没跑过分析" in line for line in data["items"][0]["reasons"]))

    # ---------------------------------------------------------- 落选与分组

    def test_dropped_carries_gap_to_the_cut_off(self):
        """落选的要能直接回答「换下一件差多少」：带分差，按分排。"""
        first = self.seed("first")
        second = self.seed("second", OK)
        third = self.seed("third", {**OK, "annual_vol_num": 4000})
        selection.apply(self.engine)
        data = recommend.recommend(self.engine, limit=1, category="女鞋", platform="taobao")
        group = data["groups"][0]
        self.assertEqual([item["product_id"] for item in group["items"]], [first])
        self.assertEqual([row["product_id"] for row in group["dropped"]], [second, third])
        cut = group["items"][0]["score"]
        self.assertEqual(group["dropped"][0]["gap_to_cut"], round(cut - group["dropped"][0]["score"], 2))

    def test_limit_is_per_group_so_groups_never_mix(self):
        """各组各自取 limit 件：跨源销量口径不同、跨品类价格带不同，混排没有意义。"""
        self.seed("tb1")
        self.seed("tb2", OK)
        self.seed("jd1", JD, platform="jd")
        selection.apply(self.engine)
        data = recommend.recommend(self.engine, limit=1, category="女鞋", include_proxy=True)
        self.assertFalse(data["scoped"])
        self.assertEqual(data["items"], [])                     # 多组时不给扁平清单
        by_platform = {group["platform"]: group for group in data["groups"]}
        self.assertEqual(len(by_platform["taobao"]["items"]), 1)
        self.assertEqual(len(by_platform["jd"]["items"]), 1)
        self.assertIn("跨组比总分没有意义", data["notes"][0])

    def test_same_category_other_platform_is_a_separate_group(self):
        """同品类不同平台也分组：一边是年销量、一边是累计评论数，不能比。"""
        self.seed("tb")
        self.seed("jd", JD, platform="jd")
        selection.apply(self.engine)
        data = recommend.recommend(self.engine, category="女鞋", include_proxy=True)
        self.assertEqual({group["platform"] for group in data["groups"]}, {"taobao", "jd"})

    def test_dedupes_recollect_to_latest_row(self):
        """同一件货跨天重采只算一件（取最新），跟分布/拥挤度计数同一口径。"""
        self.seed("same", title="旧", collection_date=date(2026, 10, 11))
        self.seed("same", title="新", collection_date=date(2026, 10, 12))
        selection.apply(self.engine)
        data = recommend.recommend(self.engine, category="女鞋", platform="taobao")
        self.assertEqual(data["groups"][0]["candidates"], 1)
        self.assertEqual(data["items"][0]["title"], "新")

    def test_empty_database_gives_notes_not_crash(self):
        data = recommend.recommend(self.engine, category="女鞋")
        self.assertEqual((data["status"], data["groups"], data["items"]), ("ok", [], []))
        self.assertTrue(data["notes"])
        self.assertIn("no_commission", data["excluded_labels"])
        self.assertEqual(data["filters"]["min_score"], 0.0)

    def test_bad_limit_falls_back_to_default(self):
        self.seed("a")
        selection.apply(self.engine)
        self.assertEqual(recommend.recommend(self.engine, limit="x")["limit"], 10)
        self.assertEqual(recommend.recommend(self.engine, limit=0)["limit"], 1)


class RecommendApiTest(TempEnvMixin, unittest.TestCase):

    def test_endpoint_returns_grouped_recommendations(self):
        rich = add_product(self.engine, origin_id="rich", title="高佣鞋", platform="taobao",
                           heat_metrics=RICH)
        add_product(self.engine, origin_id="nofee", title="没佣金", platform="taobao",
                    heat_metrics={"source": "taobao_tbk_upgrade"})
        selection.apply(self.engine)
        data = api.api_recommendations(limit=5, category="女鞋", platform="taobao")
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["version"], selection.VERSION)
        self.assertEqual([item["product_id"] for item in data["items"]], [rich])
        self.assertEqual(data["groups"][0]["excluded_counts"], {"no_commission": 1})
        self.assertEqual(data["filters"]["include_proxy"], False)


if __name__ == "__main__":
    unittest.main()

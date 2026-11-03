# -*- coding: utf-8 -*-
"""原图页列表：默认只给真有图可看的商品。

背景（2026-10-09 线上实际发生）：快照任务持续新增「只有榜单数据、没下载图片」的
商品行，`/api/products` 只按 id 倒序取最新 100 个，于是有图的商品被挤出窗口，
页面整屏「无图片」；修好排序后，末尾仍会混进少量无图行，用户反馈「有一些没有商品图」。
所以默认直接挡掉无图商品，需要全量时用 with_images=false。
"""
import unittest

from hotshot import api, selection
from tests.support import TempEnvMixin, add_image, add_product


class ProductsOrderingTest(TempEnvMixin, unittest.TestCase):

    def _seed(self, images=3, image_less=10):
        with_img = [add_product(self.engine, origin_id=f"with{i}", title=f"有图鞋{i}",
                                platform="suning", rank=i)
                    for i in range(images)]
        for pid in with_img:
            add_image(self.engine, pid, f"output/products/{pid}/main.jpg",
                      phash=f"ph-{pid}")
        for i in range(image_less):
            add_product(self.engine, origin_id=f"noimg{i}", title=f"无图鞋{i}",
                        platform="suning", rank=100 + i)
        return with_img

    def test_default_hides_image_less_products(self):
        """默认只给有图的：页面不该出现「无图片」卡片。"""
        with_img = self._seed()
        rows = api.api_products(limit=100)
        self.assertEqual({row["id"] for row in rows}, set(with_img))
        self.assertTrue(all(row["images"] and row["images"][0]["url"] for row in rows))

    def test_with_images_false_returns_full_list_images_first(self):
        with_img = self._seed()
        rows = api.api_products(limit=5, with_images=False)
        self.assertEqual(len(rows), 5)
        self.assertEqual({row["id"] for row in rows[:3]}, set(with_img))
        self.assertTrue(all(row["images"] for row in rows[:3]))

    def test_failed_image_does_not_count_as_viewable(self):
        failed = add_product(self.engine, origin_id="failed", title="图挂了",
                             platform="suning")
        add_image(self.engine, failed, None, status="failed")
        self.assertEqual(api.api_products(limit=5), [])
        # 全量口径下仍能看到它，只是不算「有图」
        rows = api.api_products(limit=5, with_images=False)
        self.assertEqual([row["id"] for row in rows], [failed])
        self.assertIsNone(rows[0]["images"][0]["url"])

    def test_limit_still_respected(self):
        for i in range(8):
            add_product(self.engine, origin_id=f"p{i}", title=f"商品{i}", platform="suning")
        self.assertEqual(len(api.api_products(limit=3, with_images=False)), 3)

    def test_small_limit_still_finds_image_products(self):
        """极限情况：一批无图新商品压在上面，limit=1 也必须给到有图的。"""
        with_img = add_product(self.engine, origin_id="old", title="有图", platform="suning")
        add_image(self.engine, with_img, "output/products/old/main.jpg")
        for i in range(20):
            add_product(self.engine, origin_id=f"pile{i}", title=f"无图{i}", platform="suning")
        rows = api.api_products(limit=1)
        self.assertEqual([row["id"] for row in rows], [with_img])
        self.assertTrue(rows[0]["images"][0]["url"])

    def test_dedupes_same_platform_and_origin_id(self):
        add_product(self.engine, origin_id="dup", title="旧标题", platform="suning")
        add_product(self.engine, origin_id="dup", title="新标题", platform="suning")
        rows = api.api_products(limit=10, with_images=False)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "新标题")

    def test_sort_by_revenue_desc_puts_unknown_last(self):
        """佣金规模排序：算不出来的商品沉底，且 payload 里带上算账明细。"""
        rich = add_product(self.engine, origin_id="rich", title="高佣鞋", platform="jd",
                           heat_metrics={"commission": 8.18, "comments": 1000})
        poor = add_product(self.engine, origin_id="poor", title="低佣鞋", platform="jd",
                           heat_metrics={"commission": 1.0, "comments": 1000})
        unknown = add_product(self.engine, origin_id="nofee", title="无佣金鞋", platform="jd")
        for pid in (rich, poor, unknown):
            add_image(self.engine, pid, f"output/products/{pid}/main.jpg", phash=f"ph-{pid}")
        rows = api.api_products(limit=10, sort="revenue_desc")
        self.assertEqual([row["id"] for row in rows], [rich, poor, unknown])
        self.assertEqual(rows[0]["revenue"]["commission_yuan"], 8.18)
        self.assertEqual(rows[0]["revenue"]["scale_yuan"], 8180.0)
        self.assertEqual(rows[2]["revenue"]["scale_yuan"], None)
        self.assertTrue(rows[2]["revenue"]["note"])

    def test_platform_filter_keeps_only_that_source(self):
        """平台筛选：佣金规模只适合同源内比较，所以这是用对那个排序的前提。"""
        jd_id = add_product(self.engine, origin_id="jd1", title="京东鞋", platform="jd")
        tb_id = add_product(self.engine, origin_id="tb1", title="淘宝鞋", platform="taobao")
        filtered = api.api_products(limit=10, with_images=False, platform="jd")
        self.assertEqual([row["id"] for row in filtered], [jd_id])
        everything = api.api_products(limit=10, with_images=False)
        self.assertEqual({row["id"] for row in everything}, {jd_id, tb_id})

    def test_platform_distribution_counts_by_source(self):
        add_product(self.engine, origin_id="jd1", title="京东鞋", platform="jd")
        add_product(self.engine, origin_id="tb1", title="淘宝鞋", platform="taobao")
        add_product(self.engine, origin_id="tb2", title="淘宝鞋2", platform="taobao")
        counts = {row["name"]: row["count"] for row in api.api_product_platforms()}
        self.assertEqual(counts, {"taobao": 2, "jd": 1})

    def test_payload_exposes_selection_score_and_breakdown(self):
        """选品分与打分依据要一起给前端：设置页那个阈值本来只能盲设。"""
        breakdown = {"version": 2, "score": 41.5, "factors": {"scale": 1.0},
                     "weights": {"scale": 0.65}, "crowding_factor": 0.5,
                     "inputs": {"candidates": 10}, "missing": [], "note": ""}
        scored = add_product(self.engine, origin_id="scored", title="已评分鞋", platform="taobao",
                             match_score=41.5, selection_detail=breakdown)
        unscored = add_product(self.engine, origin_id="unscored", title="未评分鞋", platform="taobao")
        for pid in (scored, unscored):
            add_image(self.engine, pid, f"output/products/{pid}/main.jpg", phash=f"ph-{pid}")
        rows = {row["id"]: row for row in api.api_products(limit=10)}
        self.assertEqual(rows[scored]["match_score"], 41.5)
        self.assertEqual(rows[scored]["selection"]["crowding_factor"], 0.5)
        self.assertIsNone(rows[unscored]["match_score"])       # 未评分是 None，不是 0
        self.assertIsNone(rows[unscored]["selection"])

    def test_sort_by_score_desc_puts_unscored_last(self):
        """没跑过分析的商品没有分，不能拿 0 分冒充低分挤在列表中间。"""
        best = add_product(self.engine, origin_id="best", title="高分鞋", platform="taobao",
                           match_score=88.0)
        worst = add_product(self.engine, origin_id="worst", title="低分鞋", platform="taobao",
                            match_score=3.0)
        unscored = add_product(self.engine, origin_id="none", title="未评分鞋", platform="taobao")
        for pid in (best, worst, unscored):
            add_image(self.engine, pid, f"output/products/{pid}/main.jpg", phash=f"ph-{pid}")
        rows = api.api_products(limit=10, sort="score_desc")
        self.assertEqual([row["id"] for row in rows], [best, worst, unscored])

    def test_min_score_filter_drops_unscored(self):
        """按分筛选：没算过分的不算达标（跟生图阶段的跳过判定一致），0 = 不筛。"""
        high = add_product(self.engine, origin_id="hi", title="高分鞋", platform="taobao",
                           match_score=40.0)
        low = add_product(self.engine, origin_id="lo", title="低分鞋", platform="taobao",
                          match_score=5.0)
        none = add_product(self.engine, origin_id="no", title="未评分鞋", platform="taobao")
        for pid in (high, low, none):
            add_image(self.engine, pid, f"output/products/{pid}/main.jpg", phash=f"ph-{pid}")
        self.assertEqual([r["id"] for r in api.api_products(limit=10, min_score=20)], [high])
        self.assertEqual(len(api.api_products(limit=10, min_score=0)), 3)

    def test_distribution_endpoint_reports_threshold_preview(self):
        """分布接口要能回答「阈值设多少会保留几件」——设置页靠它把阈值从盲设变成可估。"""
        add_product(self.engine, origin_id="a", title="鞋A", platform="taobao", match_score=10.0)
        add_product(self.engine, origin_id="b", title="鞋B", platform="taobao", match_score=30.0)
        add_product(self.engine, origin_id="c", title="未评分", platform="taobao")
        plain = api.api_selection_distribution()
        self.assertEqual((plain["total"], plain["scored"], plain["unscored"]), (3, 2, 1))
        self.assertNotIn("threshold", plain)
        preview = api.api_selection_distribution(threshold=20)
        self.assertEqual(preview["threshold"]["kept"], 1)
        self.assertEqual(preview["threshold"]["total"], 3)

    def test_rescore_endpoint_backfills_scores(self):
        """回填入口：老数据（改算式前入库的）一键补分，不调模型、幂等。"""
        rich = add_product(self.engine, origin_id="rich", title="高佣鞋", platform="taobao",
                           heat_metrics={"commission_amount": 5.0, "annual_vol_num": 20000,
                                         "commission_rate": 200})
        poor = add_product(self.engine, origin_id="poor", title="低佣鞋", platform="taobao",
                           heat_metrics={"commission_amount": 0.5, "annual_vol_num": 100,
                                         "commission_rate": 200})
        self.assertEqual(api.api_selection_rescore(), {"status": "ok", "scored": 2, "changed": 2})
        self.assertEqual(api.api_selection_rescore(), {"status": "ok", "scored": 2, "changed": 0})
        rows = {row["id"]: row for row in api.api_products(limit=10, with_images=False)}
        self.assertIsNotNone(rows[rich]["match_score"])
        self.assertGreater(rows[rich]["match_score"], rows[poor]["match_score"])
        self.assertEqual(rows[rich]["selection"]["version"], selection.VERSION)   # 依据也一起给到前端


if __name__ == "__main__":
    unittest.main()

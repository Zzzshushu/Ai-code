# -*- coding: utf-8 -*-
"""热度拐点 + 品类爆款共性：序列点计算、升温信号、curves 聚合、分析结果落盘。"""
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from hotshot import clock, trend
from hotshot.models import product_snapshot
from tests.support import TempEnvMixin, add_product

BASE = datetime(2026, 10, 8, 10, 0, 0)


def snap(product_id, minutes=0, price=None, sales=None, rank=None, extra=None):
    return {
        "product_id": product_id,
        "snapshot_at": BASE + timedelta(minutes=minutes),
        "price": price,
        "sales": sales,
        "rank": rank,
        "extra": extra,
    }


class MakePointsTest(unittest.TestCase):

    def test_delta_and_drop(self):
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=100),
            snap(1, 60, price=90.0, sales=120),
        ])
        self.assertIsNone(points[0]["delta_sales"])
        self.assertEqual(points[0]["price_drop"], 0.0)
        self.assertEqual(points[1]["delta_sales"], 20)
        self.assertEqual(points[1]["price_drop"], 10.0)

    def test_none_sales_keeps_delta_none(self):
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=None),
            snap(1, 60, price=100.0, sales=5),
        ])
        self.assertIsNone(points[1]["delta_sales"])

    def test_rank_gain_positive_when_moving_up(self):
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=0, rank=30, extra={"rank_basis": "sales"}),
            snap(1, 60, price=100.0, sales=0, rank=12, extra={"rank_basis": "sales"}),
        ])
        self.assertIsNone(points[0]["rank_gain"])
        self.assertEqual(points[1]["rank_gain"], 18)

    def test_rank_gain_negative_when_sliding_down(self):
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=0, rank=5, extra={"rank_basis": "sales"}),
            snap(1, 60, price=100.0, sales=0, rank=9, extra={"rank_basis": "sales"}),
        ])
        self.assertEqual(points[1]["rank_gain"], -4)

    def test_rank_not_compared_when_basis_unknown_or_changed(self):
        """综合序会被广告位/个性化打乱；口径不明或中途换序，都不能比位次。"""
        unknown = trend.make_points([
            snap(1, 0, price=100.0, sales=0, rank=30),
            snap(1, 60, price=100.0, sales=0, rank=12),
        ])
        self.assertIsNone(unknown[1]["rank_gain"])

        switched = trend.make_points([
            snap(1, 0, price=100.0, sales=0, rank=30, extra={"rank_basis": "default"}),
            snap(1, 60, price=100.0, sales=0, rank=12, extra={"rank_basis": "sales"}),
        ])
        self.assertIsNone(switched[1]["rank_gain"])


class DetectInflectionsTest(unittest.TestCase):

    def test_rank_climb_fires_even_without_sales_or_price_change(self):
        """页面没有销量数字、评价数常年为 0，位次前进是唯一可用信号。"""
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=0, rank=30, extra={"rank_basis": "sales"}),
            snap(1, 60, price=100.0, sales=0, rank=12, extra={"rank_basis": "sales"}),
        ])
        fire = trend.detect_inflections(points)
        self.assertIsNotNone(fire["at"])
        self.assertIn("位次 ↑18", fire["reasons"])

    def test_rank_slide_does_not_fire(self):
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=0, rank=5, extra={"rank_basis": "sales"}),
            snap(1, 60, price=100.0, sales=0, rank=9, extra={"rank_basis": "sales"}),
        ])
        fire = trend.detect_inflections(points)
        self.assertIsNone(fire["at"])
        self.assertEqual(fire["reasons"], [])

    def test_tiny_rank_bump_is_not_a_signal(self):
        """±1 位是有商品进出 Top100 导致的整段位移（实测一轮里 16 个），不是单品变热。"""
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=0, rank=31, extra={"rank_basis": "sales"}),
            snap(1, 60, price=100.0, sales=0, rank=30, extra={"rank_basis": "sales"}),
        ])
        fire = trend.detect_inflections(points)
        self.assertIsNone(fire["at"])
        self.assertEqual(fire["reasons"], [])
        self.assertEqual(trend.MIN_RANK_GAIN, 3)

    def test_sales_rise(self):
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=10),
            snap(1, 60, price=100.0, sales=15),
        ])
        fire = trend.detect_inflections(points)
        self.assertIsNotNone(fire["at"])
        self.assertIn("评价数 +5", fire["reasons"])

    def test_price_drop(self):
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=10),
            snap(1, 60, price=88.0, sales=10),
        ])
        fire = trend.detect_inflections(points)
        self.assertIn("降价 ¥12.00", fire["reasons"])

    def test_no_change(self):
        points = trend.make_points([
            snap(1, 0, price=100.0, sales=10),
            snap(1, 60, price=100.0, sales=10),
        ])
        fire = trend.detect_inflections(points)
        self.assertIsNone(fire["at"])
        self.assertEqual(fire["reasons"], [])


class CurvesTest(TempEnvMixin, unittest.TestCase):

    def test_curves_groups_and_orders_fired_first(self):
        pid_fire = add_product(self.engine, origin_id="fire", title="升温鞋", platform="suning")
        pid_calm = add_product(self.engine, origin_id="calm", title="平稳鞋", platform="suning")
        with self.engine.begin() as conn:
            conn.execute(product_snapshot.insert().values(
                product_id=pid_fire, snapshot_at=BASE, price=100.0, sales=10,
                rank=1, category="女鞋", source="suning"))
            conn.execute(product_snapshot.insert().values(
                product_id=pid_fire, snapshot_at=BASE + timedelta(days=1),
                price=88.0, sales=15, rank=1, category="女鞋", source="suning"))
            conn.execute(product_snapshot.insert().values(
                product_id=pid_calm, snapshot_at=BASE, price=200.0, sales=20,
                rank=2, category="女鞋", source="suning"))
            conn.execute(product_snapshot.insert().values(
                product_id=pid_calm, snapshot_at=BASE + timedelta(days=1),
                price=200.0, sales=20, rank=2, category="女鞋", source="suning"))

        data = trend.curves(self.engine, category="女鞋")
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["fired"], 1)
        self.assertEqual(data["items"][0]["product_id"], pid_fire)
        self.assertTrue(data["items"][0]["fire"]["at"])
        self.assertEqual(len(data["items"][0]["points"]), 2)

    def test_category_filter(self):
        add_product(self.engine, origin_id="x", title="男鞋商品", platform="suning")
        data = trend.curves(self.engine, category="男鞋")
        self.assertEqual(data["total"], 0)

    def test_curve_points_are_local_time(self):
        """快照时间库里存 UTC，曲线上的时间点要显示本地时间。"""
        pid = add_product(self.engine, origin_id="tz", title="时区鞋", platform="suning")
        stored = datetime(2026, 1, 1, 2, 0)
        with self.engine.begin() as conn:
            conn.execute(product_snapshot.insert().values(
                product_id=pid, snapshot_at=stored, price=100.0, sales=10,
                rank=1, category="男鞋", source="suning"))
        data = trend.curves(self.engine, category="男鞋")
        self.assertEqual(data["items"][0]["points"][0]["at"],
                         (stored + clock.offset()).isoformat(timespec="seconds"))


class CategoryTrendTest(TempEnvMixin, unittest.TestCase):
    """品类爆款共性（load / analyze_and_save）。

    2026-10-09 trend.py 被改写成「热度曲线」时，这两个函数被整段冲掉，
    pipeline.stage_trend 与 GET /api/trend 直接抛 AttributeError、且没有用例兜住。
    这里把「函数得在」和「空结果不能落盘」都钉死。
    """

    def test_path_sanitizes_category(self):
        path = trend.trend_path("女鞋/凉鞋")
        self.assertEqual(path.name, "trend_女鞋_凉鞋.json")
        self.assertEqual(path.parent, self.tmp / "data" / "trends")

    def test_load_missing_returns_empty(self):
        self.assertEqual(trend.load("没算过的品类"), {})

    def test_load_broken_file_returns_empty(self):
        path = trend.trend_path("女鞋")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{ 这不是 JSON", encoding="utf-8")
        self.assertEqual(trend.load("女鞋"), {})

    def test_analyze_and_save_roundtrip(self):
        result = {"category": "女鞋", "summary": "百搭实用",
                  "common_style": ["休闲", "百搭"]}
        with patch.object(trend.vlm, "analyze_trend", return_value=result) as fake:
            saved = trend.analyze_and_save("女鞋", ["a.jpg"], ["标题"])
        fake.assert_called_once()
        self.assertEqual(saved, result)
        self.assertEqual(trend.load("女鞋")["summary"], "百搭实用")

    def test_empty_result_is_not_saved(self):
        """模型不可用时降级为空结构，不能落盘——否则会被当成「已分析」挡住重试。"""
        empty = {"category": "女鞋", "summary": "", "common_style": []}
        with patch.object(trend.vlm, "analyze_trend", return_value=empty):
            trend.analyze_and_save("女鞋", ["a.jpg"])
        self.assertFalse(trend.trend_path("女鞋").exists())
        self.assertEqual(trend.load("女鞋"), {})

    def test_stage_trend_reuses_saved_analysis(self):
        """管线走「已有结果直接复用」这条路，不再碰模型。"""
        from hotshot import pipeline

        path = trend.trend_path("女鞋")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"category": "女鞋", "summary": "已算过"}', encoding="utf-8")

        ctx = {"products": [], "images": [], "trend": {}}
        outcome = pipeline.stage_trend(self.engine, ctx, "女鞋")
        self.assertEqual(outcome["status"], "reused")
        self.assertEqual(ctx["trend"]["summary"], "已算过")


if __name__ == "__main__":
    unittest.main()

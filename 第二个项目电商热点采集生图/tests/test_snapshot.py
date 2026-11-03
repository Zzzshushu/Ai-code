# -*- coding: utf-8 -*-
"""热度/价格快照：价格解析映射、capture 落库、定时任务 action。"""
import unittest
from unittest import mock

from sqlalchemy import select

from hotshot import clock, scheduler, snapshot
from hotshot.models import product_item, product_snapshot
from hotshot.sources import NormalizedProduct
from hotshot.sources import suning_source
from tests.support import TempEnvMixin

PRICE_URL = "https://product.suning.com/0010257466/12448984252.html"
PRICE_ID = "12448984252"


class PriceParseTest(unittest.TestCase):

    def test_single_price(self):
        self.assertEqual(suning_source.parse_price_text("¥199.00"), 199.0)

    def test_range_takes_min(self):
        self.assertEqual(suning_source.parse_price_text("199.00-299.00"), 199.0)

    def test_qty_prefix(self):
        self.assertEqual(suning_source.parse_price_text("¥38.00起"), 38.0)

    def test_empty_and_no_sale(self):
        self.assertIsNone(suning_source.parse_price_text(""))
        self.assertIsNone(suning_source.parse_price_text("暂不销售"))
        self.assertIsNone(suning_source.parse_price_text(None))


class ApplyPricesTest(unittest.TestCase):

    def _item(self, url):
        return NormalizedProduct(platform="suning", origin_id="o1", title="测试鞋",
                                 url=url, heat_metrics={"source": "suning_search"})

    def test_fills_price_by_url_product_id(self):
        item = self._item(PRICE_URL)
        priced = suning_source.apply_prices([item], {PRICE_ID: "¥199.00-299.00"})
        self.assertEqual(priced, 1)
        self.assertEqual(item.price, 199.0)
        self.assertEqual(item.heat_metrics["price_raw"], "¥199.00-299.00")

    def test_unmatched_url_keeps_none(self):
        item = self._item("https://product.suning.com/0000000000/99999999999.html")
        priced = suning_source.apply_prices([item], {PRICE_ID: "¥199.00"})
        self.assertEqual(priced, 0)
        self.assertIsNone(item.price)


class SchedulerActionTest(TempEnvMixin, unittest.TestCase):

    def test_create_snapshot_job_stores_action_and_params(self):
        job_id = scheduler.create_job(
            self.engine, name="测试快照", action="snapshot", every_minutes=0,
            daily_at="10:00,22:00", params={"source": "taobao_union", "limit": 100,
                                            "category": "女鞋", "with_price": True})
        job = scheduler.get_job(self.engine, job_id)
        self.assertEqual(job["action"], "snapshot")
        self.assertEqual(job["params"]["limit"], 100)
        self.assertIn("with_price", job["params"])

    def test_invalid_action_rejected(self):
        with self.assertRaises(ValueError):
            scheduler.create_job(self.engine, name="坏任务", action="x", daily_at="10:00")

    def test_update_job_changes_action(self):
        job_id = scheduler.create_job(
            self.engine, name="改类型", action="pipeline", daily_at="10:00")
        scheduler.update_job(self.engine, job_id, action="snapshot")
        self.assertEqual(scheduler.get_job(self.engine, job_id)["action"], "snapshot")

    def test_ensure_default_snapshot_job_is_idempotent(self):
        first = scheduler.ensure_default_snapshot_job(self.engine)
        self.assertIsInstance(first, int)
        again = scheduler.ensure_default_snapshot_job(self.engine)
        self.assertIsNone(again)
        jobs = [j for j in scheduler.list_jobs(self.engine) if j["action"] == "snapshot"]
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["daily_at"], "10:00,22:00")

    def test_existing_snapshot_job_blocks_the_default(self):
        """已有任意快照任务就不该再建默认的——否则启动一次就多一个重复任务，两个都去采女鞋。"""
        mine = scheduler.create_job(self.engine, name="我自己的快照", action="snapshot",
                                    daily_at="09:00", params={"source": "taobao_union"})
        self.assertIsNone(scheduler.ensure_default_snapshot_job(self.engine))
        jobs = {j["id"]: j for j in scheduler.list_jobs(self.engine)}
        self.assertEqual(list(jobs), [mine])


class CaptureTest(TempEnvMixin, unittest.TestCase):

    def _items(self, with_price=False):
        return [
            NormalizedProduct(platform="suning", origin_id="snap-a", title="快照鞋A",
                              site="苏宁易购", price=199.0 if with_price else None,
                              sales=1200, rank=1, rank_type="hot", url=PRICE_URL,
                              category="女鞋", heat_metrics={"source": "suning_search"}),
            NormalizedProduct(platform="suning", origin_id="snap-b", title="快照鞋B",
                              site="苏宁易购", price=None, sales=800, rank=2,
                              rank_type="hot", category="女鞋",
                              heat_metrics={"source": "suning_search"}),
        ]

    def _capture(self, items, with_price=False):
        with mock.patch("hotshot.snapshot.fetch_items", return_value=items), \
                mock.patch("hotshot.snapshot.fill_prices", side_effect=lambda *a, **k: items):
            return snapshot.capture(
                self.engine, source="suning", limit=10, category="女鞋",
                with_price=with_price)

    def test_capture_writes_products_and_snapshots(self):
        result = self._capture(self._items(), with_price=False)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["rows"], 2)
        self.assertEqual(result["priced"], 0)
        with self.engine.connect() as conn:
            self.assertEqual(conn.execute(product_item.select()).fetchall().__len__(), 2)
            self.assertEqual(conn.execute(product_snapshot.select()).fetchall().__len__(), 2)
        recent = snapshot.recent(self.engine, limit=10)
        self.assertEqual(len(recent), 2)
        titles = [row["title"] for row in recent]
        self.assertIn("快照鞋A", titles)
        self.assertEqual({row["sales"] for row in recent}, {1200, 800})

    def test_recent_snapshot_times_are_local(self):
        """快照时间库里存 UTC，列表上要显示本地时间（差 8 小时用户一眼就看出来）。"""
        self._capture(self._items(), with_price=False)
        with self.engine.connect() as conn:
            stored = conn.execute(select(product_snapshot.c.snapshot_at)).scalars().first()
        recent = snapshot.recent(self.engine, limit=1)
        self.assertEqual(recent[0]["snapshot_at"], stored + clock.offset())

    def test_capture_with_price_counts_priced(self):
        result = self._capture(self._items(with_price=True), with_price=True)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["priced"], 1)

    def test_paused_source_returns_paused(self):
        from hotshot import settings_store
        settings_store.pause(self.engine, "suning", reason="测试暂停", manual=False)
        result = self._capture(self._items(), with_price=False)
        self.assertEqual(result["status"], "paused")
        self.assertEqual(result["rows"], 0)

    def test_snapshot_records_rank_basis_from_rank_type(self):
        """位次口径必须落进快照：趋势只在两轮口径一致时比位次，缺了它位次信号永不触发。"""
        self._capture(self._items(), with_price=False)
        with self.engine.connect() as conn:
            rows = conn.execute(product_snapshot.select()).mappings().all()
        self.assertEqual({row["extra"].get("rank_basis") for row in rows}, {"hot"})

    def test_existing_rank_basis_is_not_overwritten(self):
        """源自己给了 rank_basis 就不要被 rank_type 盖掉（历史上苏宁就是这么写的）。"""
        items = [NormalizedProduct(platform="suning", origin_id="s1", title="鞋", rank=1,
                                   rank_type="hot", category="女鞋",
                                   heat_metrics={"rank_basis": "sales"})]
        self._capture(items, with_price=False)
        with self.engine.connect() as conn:
            row = conn.execute(product_snapshot.select()).mappings().first()
        self.assertEqual(row["extra"]["rank_basis"], "sales")


class SnapshotFeedsTrendTest(TempEnvMixin, unittest.TestCase):
    """闭环：两轮快照的位次前进，必须在热度曲线上表现为「升温」。

    2026-10-12 之前做不到——快照不记 rank_basis，trend 拒绝比较位次，
    于是整条「什么在火」只能靠降价/评价数，最可靠的那个信号是死的。
    """

    def _round(self, rank):
        items = [NormalizedProduct(platform="taobao", origin_id="hot-1", title="升温鞋",
                                   price=199.0, sales=500, rank=rank, rank_type="union_hot",
                                   category="女鞋",
                                   heat_metrics={"source": "taobao_tbk_upgrade"})]
        with mock.patch("hotshot.snapshot.fetch_items", return_value=items), \
                mock.patch("hotshot.snapshot.fill_prices", side_effect=lambda *a, **k: a[1]):
            return snapshot.capture(self.engine, source="taobao_union", limit=10, category="女鞋")

    def test_two_rounds_produce_rank_gain_signal(self):
        from hotshot import trend
        self.assertEqual(self._round(30)["snapshot_rows"], 1)
        self.assertEqual(self._round(12)["snapshot_rows"], 1)     # 前进 18 位
        data = trend.curves(self.engine, category="女鞋")
        self.assertEqual(data["total"], 1)
        item = data["items"][0]
        self.assertTrue(item["enough"])
        self.assertEqual(item["points"][-1]["rank_gain"], 18)
        self.assertEqual(item["points"][-1]["rank_basis"], "union_hot")
        self.assertIn("位次 ↑18", item["fire"]["reasons"])
        self.assertEqual(item["fire"]["at"], item["points"][-1]["at"])


class CaptureSortTest(TempEnvMixin, unittest.TestCase):
    """快照默认按销量排序采集，且排序要同时传给补价（否则渲染页对不上商品）。"""

    def test_sort_forwarded_to_fetch_and_fill(self):
        seen = {}
        items = [NormalizedProduct(platform="suning", origin_id="s1", title="排序鞋",
                                   price=99.0, sales=None, rank=1, rank_type="hot",
                                   category="女鞋", heat_metrics={})]

        def fake_fetch(name, *, limit, category=None, sort=None):
            seen["fetch_sort"] = sort
            return items

        def fake_fill(name, rows, *, sort=None):
            seen["fill_sort"] = sort
            return rows

        with mock.patch("hotshot.snapshot.fetch_items", side_effect=fake_fetch), \
                mock.patch("hotshot.snapshot.fill_prices", side_effect=fake_fill):
            result = snapshot.capture(self.engine, source="suning", limit=5,
                                      category="女鞋", sort="sales")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["sort"], "sales")
        self.assertEqual(seen["fetch_sort"], "sales")
        self.assertEqual(seen["fill_sort"], "sales")

    def test_capture_survives_price_fill_failure(self):
        """补价失败（浏览器跑不起来等）不能拖垮快照：商品和快照照常落库。"""
        items = [NormalizedProduct(platform="suning", origin_id="s1", title="排序鞋",
                                  price=None, sales=None, rank=1, rank_type="hot",
                                  category="女鞋", heat_metrics={})]
        with mock.patch("hotshot.snapshot.fetch_items", return_value=items), \
                mock.patch("hotshot.snapshot.fill_prices",
                           side_effect=RuntimeError("浏览器起不来")):
            result = snapshot.capture(self.engine, source="suning", limit=5, category="女鞋")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["rows"], 1)
        self.assertEqual(result["snapshot_rows"], 1)

    def test_missing_price_does_not_wipe_existing_one(self):
        """补价拿不到时，不能用 None 覆盖商品上已有的价格。"""
        from tests.support import add_product
        pid = add_product(self.engine, origin_id="s1", title="排序鞋", platform="suning",
                          price=199.0)
        items = [NormalizedProduct(platform="suning", origin_id="s1", title="排序鞋",
                                   price=None, sales=None, rank=1, rank_type="hot",
                                   category="女鞋", heat_metrics={})]
        with mock.patch("hotshot.snapshot.fetch_items", return_value=items), \
                mock.patch("hotshot.snapshot.fill_prices", side_effect=lambda *a, **k: a[1]):
            snapshot.capture(self.engine, source="suning", limit=5, category="女鞋")
        with self.engine.connect() as conn:
            row = conn.execute(product_item.select().where(
                product_item.c.id == pid)).mappings().first()
        self.assertEqual(float(row["price"]), 199.0)


if __name__ == "__main__":
    unittest.main()

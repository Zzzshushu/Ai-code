# -*- coding: utf-8 -*-
"""管线防护：风控自动暂停、暂停源拒绝、标题敏感词告警、提示词拦截、选品阈值。"""
import unittest
from types import SimpleNamespace
from unittest import mock

from hotshot import assets, guard, imagegen, pipeline, prompt_store, settings_store
from hotshot.models import product_item
from hotshot.sources import NormalizedProduct
from sqlalchemy import select
from tests.support import (TempEnvMixin, add_image, add_product, make_png)


def _png_bytes(path) -> bytes:
    make_png(path)
    return path.read_bytes()


class RiskPauseTest(TempEnvMixin, unittest.TestCase):

    def test_risk_error_pauses_source_and_alerts(self):
        triggered = pipeline._maybe_pause_on_risk(
            self.engine, "suning", RuntimeError("访问频繁，请稍后再试"))
        self.assertTrue(triggered)
        paused, reason = settings_store.is_paused(self.engine, "suning")
        self.assertTrue(paused)
        self.assertIn("风控", reason)
        entry = settings_store.paused_map(self.engine)["suning"]
        self.assertFalse(entry["manual"])          # 风控暂停，不是人工停用
        alerts = guard.list_alerts(self.engine)
        self.assertEqual(alerts[0]["kind"], "risk")
        self.assertEqual(alerts[0]["level"], "error")

    def test_captcha_and_429_also_pause(self):
        self.assertTrue(pipeline._maybe_pause_on_risk(self.engine, "jd_union", "HTTP 429"))
        self.assertTrue(pipeline._maybe_pause_on_risk(self.engine, "dangdang", "出现验证码"))

    def test_ordinary_error_does_not_pause(self):
        self.assertFalse(pipeline._maybe_pause_on_risk(
            self.engine, "suning", RuntimeError("解析页面结构失败")))
        self.assertFalse(settings_store.is_paused(self.engine, "suning")[0])
        self.assertEqual(guard.list_alerts(self.engine), [])


class CollectStageTest(TempEnvMixin, unittest.TestCase):

    def _fake_source(self, items=None, error=None):
        def fetch_items(name, *, limit, category=None, sort=None):
            if error:
                raise error
            return items or []
        return fetch_items

    def test_paused_source_is_rejected(self):
        settings_store.pause(self.engine, "suning", reason="人工停用")
        ctx = {"trace_id": "t-paused"}
        with self.assertRaises(RuntimeError) as caught:
            pipeline.stage_collect(self.engine, ctx, "suning", 3, "女鞋")
        self.assertIn("已暂停", str(caught.exception))

    def test_sensitive_title_is_flagged_but_kept(self):
        item = NormalizedProduct(platform="suning", origin_id="x1",
                                 title="毒品测试商品", image_urls=["http://img/1.jpg"])
        ctx = {"trace_id": "t-flag"}
        with mock.patch.object(pipeline, "fetch_items",
                               side_effect=self._fake_source([item])):
            outcome = pipeline.stage_collect(self.engine, ctx, "suning", 3, "女鞋")
        self.assertEqual(outcome["rows"], 1)
        self.assertEqual(outcome["flagged"], 1)
        self.assertEqual(len(ctx["products"]), 1)      # 商品不丢
        alerts = guard.list_alerts(self.engine)
        self.assertEqual(alerts[0]["kind"], "content")
        self.assertEqual(alerts[0]["level"], "warning")

    def test_clean_title_is_not_flagged(self):
        item = NormalizedProduct(platform="suning", origin_id="x2",
                                 title="白色厚底休闲女鞋", image_urls=["http://img/2.jpg"])
        ctx = {"trace_id": "t-clean"}
        with mock.patch.object(pipeline, "fetch_items",
                               side_effect=self._fake_source([item])):
            outcome = pipeline.stage_collect(self.engine, ctx, "suning", 3, "女鞋")
        self.assertEqual(outcome["flagged"], 0)
        self.assertEqual(guard.list_alerts(self.engine), [])

    def test_fetch_error_pauses_source_and_reraises(self):
        ctx = {"trace_id": "t-risk"}
        with mock.patch.object(pipeline, "fetch_items",
                               side_effect=self._fake_source(error=RuntimeError("访问频繁"))):
            with self.assertRaises(RuntimeError):
                pipeline.stage_collect(self.engine, ctx, "suning", 3, "女鞋")
        self.assertTrue(settings_store.is_paused(self.engine, "suning")[0])


class GenImageGuardTest(TempEnvMixin, unittest.TestCase):

    def _ctx(self, products, images):
        return {
            "trace_id": "t-gen", "products": products, "images": images,
            "analysis": {}, "assets": [], "trend": {}, "params": {},
        }

    def _product_ctx(self, *, title="测试商品", score=90, origin_id="p1", stem="a"):
        product_id = add_product(self.engine, origin_id=origin_id, title=title,
                                 match_score=score)
        rel = f"output/products/{product_id}/{stem}.png"
        make_png(self.tmp / rel)
        image_id = add_image(self.engine, product_id, rel)
        entry = {"id": product_id, "item": SimpleNamespace(title=title)}
        image = {"id": image_id, "product_id": product_id, "status": "ok",
                 "local_path": rel, "phash": f"ph-{stem}"}
        return product_id, entry, image

    def test_sensitive_prompt_is_filtered_without_calling_model(self):
        settings_store.save(self.engine, {"sensitive_words": ["绝不能出现的词"]})
        prompt_store.create_template(
            self.engine, name="单测场景模板", kind="scene", category="", scene="home",
            content="摄影提示：{label} 绝不能出现的词 {scene}")
        product_id, entry, image = self._product_ctx()
        called = []
        with mock.patch.object(pipeline, "_generate_with_retry",
                               side_effect=lambda *a, **k: called.append(a)):
            outcome = pipeline.stage_genimage(
                self.engine, self._ctx([entry], [image]), scenes=["home"],
                use_cache=True, variants=1, creative=False, auto_scene=False)
        self.assertEqual(outcome["filtered"], 1)
        self.assertEqual(called, [])
        self.assertEqual(assets.fetch_assets(self.engine), [])
        alerts = guard.list_alerts(self.engine)
        self.assertEqual(alerts[0]["kind"], "content")

    def test_min_match_score_skips_low_score_product(self):
        settings_store.save(self.engine, {"min_match_score": 50})
        high_id, high_entry, high_image = self._product_ctx(
            title="高分商品", score=90, origin_id="high", stem="high")
        low_id, low_entry, low_image = self._product_ctx(
            title="低分商品", score=10, origin_id="low", stem="low")
        blob = _png_bytes(self.tmp / "output" / "seed.png")

        def fake_generate(engine, prompt, ref_path, *, model, use_cache, ref_phash,
                          seed=None, attempts=2):
            return imagegen.GenResult(images=[blob])

        with mock.patch.object(pipeline, "_generate_with_retry", side_effect=fake_generate):
            outcome = pipeline.stage_genimage(
                self.engine, self._ctx([high_entry, low_entry], [high_image, low_image]),
                scenes=["home"], use_cache=True, variants=1, creative=False, auto_scene=False)
        self.assertEqual(outcome["created"], 1)
        self.assertEqual(outcome["skipped"], 1)
        rows = assets.fetch_assets(self.engine)
        self.assertEqual([row["product_id"] for row in rows], [high_id])
        self.assertIsNotNone(rows[0]["thumb_path"])      # 产物缩略图已落库

    def test_breaker_blocks_generation(self):
        _, entry, image = self._product_ctx()
        guard.open_breaker(self.engine, "单测熔断")
        called = []
        with mock.patch.object(pipeline, "_generate_with_retry",
                               side_effect=lambda *a, **k: called.append(a)):
            outcome = pipeline.stage_genimage(
                self.engine, self._ctx([entry], [image]), scenes=["home"],
                use_cache=True, variants=1, creative=False, auto_scene=False)
        self.assertEqual(outcome["blocked"], 1)
        self.assertEqual(called, [])
        self.assertEqual(assets.fetch_assets(self.engine), [])


class ReferencePoolCollapseTest(TempEnvMixin, unittest.TestCase):
    """参考图池去同源：一家店的一套素材不该在参考位里占 20 个位置。"""

    def _pick(self, name, color=(210, 200, 190), size=(512, 512)):
        path = self.tmp / name
        make_png(path, size=size, color=color)
        return (path, f"标题-{name}")

    def test_same_asset_collapses_and_keeps_group_size(self):
        picks = [self._pick("a.jpg"), self._pick("b.jpg"), self._pick("c.jpg",
                                                                     color=(10, 90, 40))]
        merged, images, titles = pipeline._collapse_reference_pool(picks)
        self.assertEqual(merged, 1)                       # 两张同源合并掉一张
        self.assertEqual([path.name for path in images], ["a.jpg", "c.jpg"])
        self.assertIn("此图代表 2 个在售商品", titles[0])
        self.assertEqual(titles[1], "标题-c.jpg")          # 未命中不加注

    def test_unreadable_image_is_kept_not_dropped(self):
        # 参考池宁可多留一张，也不能因为算不出指纹就丢掉
        picks = [self._pick("a.jpg"), (self.tmp / "missing.jpg", "标题-缺失")]
        merged, images, titles = pipeline._collapse_reference_pool(picks)
        self.assertEqual(merged, 0)
        self.assertEqual([path.name for path in images], ["a.jpg", "missing.jpg"])

    def test_distinct_assets_are_untouched(self):
        picks = [self._pick("a.jpg"), self._pick("b.jpg", color=(20, 30, 200))]
        merged, images, titles = pipeline._collapse_reference_pool(picks)
        self.assertEqual(merged, 0)
        self.assertEqual(titles, ["标题-a.jpg", "标题-b.jpg"])


class StoreProductsNoClobberTest(TempEnvMixin, unittest.TestCase):
    """重复采集不能拿 None 覆盖已有字段。

    背景（2026-10-09 线上实际发生）：苏宁列表页价格是 JS 异步填充的，采集阶段拿不到，
    用 None 覆盖后把「热度快照」补好的价格全抹了——原图页整页没价。
    """

    def _stored(self, product_id):
        with self.engine.connect() as conn:
            return conn.execute(select(product_item).where(
                product_item.c.id == product_id)).mappings().first()

    def test_none_values_do_not_overwrite_existing(self):
        pid = add_product(self.engine, origin_id="keep", title="有价鞋", platform="suning",
                          price=199.0, sales=88, shop="老店")
        item = NormalizedProduct(platform="suning", origin_id="keep", title="有价鞋",
                                 price=None, sales=None, shop="")
        pipeline._store_products(self.engine, {"trace_id": "t"}, [item])
        row = self._stored(pid)
        self.assertEqual(float(row["price"]), 199.0)
        self.assertEqual(row["sales"], 88)
        self.assertEqual(row["shop"], "老店")

    def test_real_values_still_update(self):
        pid = add_product(self.engine, origin_id="upd", title="旧标题", platform="suning",
                          price=199.0)
        item = NormalizedProduct(platform="suning", origin_id="upd", title="新标题",
                                 price=88.5)
        pipeline._store_products(self.engine, {"trace_id": "t"}, [item])
        row = self._stored(pid)
        self.assertEqual(float(row["price"]), 88.5)
        self.assertEqual(row["title"], "新标题")

    def test_new_product_without_price_is_inserted(self):
        item = NormalizedProduct(platform="suning", origin_id="fresh", title="新鞋",
                                 price=None, rank=3)
        pipeline._store_products(self.engine, {"trace_id": "t"}, [item])
        with self.engine.connect() as conn:
            row = conn.execute(select(product_item).where(
                product_item.c.origin_id == "fresh")).mappings().first()
        self.assertIsNone(row["price"])
        self.assertEqual(row["rank"], 3)


class StaleCheckpointTest(TempEnvMixin, unittest.TestCase):
    """陈旧断点不能在首页挂出「续跑」按钮。

    线上实际发生（2026-10-10）：首页拿的是「最新一条断点」不看状态，一堆昨天遗留的 running 断点
    一直挂着按钮，点一下就从旧断点继续跑 analyze/trend/**genimage**（真花钱）。
    """

    def _save(self, trace, stage="images", status="running"):
        from hotshot import checkpoint
        return checkpoint.save(self.engine, {"trace_id": trace}, stage,
                               status=status, params={})

    def test_latest_resumable_only_accepts_running(self):
        from hotshot import checkpoint
        self.assertIsNone(checkpoint.latest_resumable(self.engine))
        self._save("old-running")
        self.assertIsNotNone(checkpoint.latest_resumable(self.engine))
        checkpoint.abandon(self.engine)
        self.assertIsNone(checkpoint.latest_resumable(self.engine))

    def test_abandon_marks_all_but_keeps_given_one(self):
        from hotshot import checkpoint
        self._save("t1")
        self._save("t2")
        done = checkpoint.abandon(self.engine, keep_running="t2")
        self.assertEqual(done, ["t1"])
        self.assertEqual(checkpoint.latest_resumable(self.engine)["trace_id"], "t2")

    def test_abandon_is_idempotent(self):
        from hotshot import checkpoint
        self._save("t1")
        self.assertEqual(checkpoint.abandon(self.engine), ["t1"])
        self.assertEqual(checkpoint.abandon(self.engine), [])



class CancellationTest(TempEnvMixin, unittest.TestCase):
    """取消是“协作式”的：当前这一件做完就停，不强杀线程。

    线上需求（2026-10-10）：跑到一半想停（比如采集了不想要的数据），需要一个能关掉采集/生图的按钮。
    已下的图、已生成的图都不删，断点保留所以还能续跑。
    """

    def tearDown(self):
        from hotshot import cancellation
        cancellation.reset()
        super().tearDown()

    def test_check_raises_only_after_request(self):
        from hotshot import cancellation
        cancellation.reset()
        cancellation.check()                      # 未请求：不抛
        cancellation.request("测试取消")
        with self.assertRaises(cancellation.Cancelled):
            cancellation.check()
        cancellation.reset()
        cancellation.check()

    def test_cancelled_stage_marks_ctx_and_stops_chain(self):
        """阶段内抛 Cancelled 时，_run_stage 不当失败处理，而是标 cancelled。"""
        from hotshot import cancellation
        cancellation.reset()
        ctx = {"trace_id": "t-cancel", "errors": {}}

        def fake_stage():
            cancellation.request("用户取消")
            cancellation.check()
            return {"status": "ok"}

        outcome = pipeline._run_stage(self.engine, ctx, "images", fake_stage, "测试")
        self.assertEqual(outcome.get("status"), "cancelled")
        self.assertTrue(ctx.get("cancelled"))
        self.assertIn("已取消", ctx["errors"]["images"])

    def test_cancel_keeps_checkpoint_resumable(self):
        """取消后断点仍为 running —— 这正是「取消」而不是「作废」的意义。"""
        from hotshot import cancellation, checkpoint
        cancellation.reset()
        ctx = {"trace_id": "t-cancel2", "errors": {}}

        def fake_stage():
            cancellation.request()
            cancellation.check()

        pipeline._run_stage(self.engine, ctx, "genimage", fake_stage, "测试")
        row = checkpoint.load(self.engine, "t-cancel2")
        self.assertEqual(row["status"], "running")
        self.assertIsNotNone(checkpoint.latest_resumable(self.engine))



if __name__ == "__main__":
    unittest.main()

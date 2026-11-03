# -*- coding: utf-8 -*-
"""爆款元素：词表归一、看板聚合、抽取跳过已分析。"""
import unittest
from types import SimpleNamespace
from unittest import mock

from hotshot import elements
from hotshot.models import product_element
from tests.support import TempEnvMixin, add_image, add_product, make_png


class NormalizeExtractTest(unittest.TestCase):

    def test_unknown_value_maps_and_confidence_clamped(self):
        out = elements._normalize_extract({
            "color_scheme": {"value": "纯色", "confidence": 1.7},
            "toe_shape": {"value": "方头款", "confidence": 0.66},
            "style": "简约",
        })
        self.assertEqual(out["color_scheme"]["value"], "纯色")
        self.assertEqual(out["color_scheme"]["confidence"], 1.0)
        self.assertEqual(out["toe_shape"]["value"], "方头")
        self.assertEqual(out["style"]["value"], "简约")
        self.assertEqual(out["style"]["confidence"], 0.0)

    def test_garbage_value_falls_back_to_other(self):
        out = elements._normalize_extract({"material": {"value": "完全没见过的词"}})
        self.assertEqual(out["material"]["value"], "其他")

    def test_non_dict_input_is_empty(self):
        self.assertEqual(elements._normalize_extract("nope"), {})


class CatalogTest(unittest.TestCase):

    def test_catalog_shape_and_uniqueness(self):
        cat = elements.catalog()
        keys = [dim["key"] for dim in cat]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn("color_scheme", keys)
        for dim in cat:
            self.assertTrue(dim["label"])
            self.assertIn("其他", dim["values"])


class SummaryTextTest(unittest.TestCase):

    def test_empty_sample_has_hint(self):
        self.assertIn("还没有分析样本", elements._summary_text([], 0))


class SuitabilityParseTest(unittest.TestCase):

    def test_canonical_maps_label_to_key_and_filters(self):
        element_list = [
            {"dimension": "color_scheme", "label": "配色方案", "value": "纯色"},
            {"dimension": "sole", "label": "鞋底/跟型", "value": "厚底"},
        ]
        data = {
            "items": [
                {"dimension": "配色方案", "value": "纯色", "score": 95,
                 "fit": True, "reason": "契合"},
                {"dimension": "sole", "value": "厚底", "score": 55,
                 "fit": False, "reason": "不搭"},
                {"dimension": "颜色", "value": "粉色", "score": 10,
                 "fit": False, "reason": "不在清单里"},
            ],
            "overall": "整体建议：保留通勤风。",
        }
        items, overall = elements._canonical_suit(data, element_list)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["dimension"], "color_scheme")
        self.assertEqual(items[0]["label"], "配色方案")
        self.assertEqual(items[1]["dimension"], "sole")
        self.assertFalse(items[1]["fit"])
        self.assertIn("整体建议", overall)

    def test_repair_json_trailing_comma(self):
        from hotshot import vlm

        repaired = vlm._repair_json('{"a": 1, "b": [2, 3,],}')
        self.assertEqual(repaired["b"], [2, 3])


class AggregateTest(TempEnvMixin, unittest.TestCase):

    def _seed(self):
        p1 = add_product(self.engine, origin_id="a1", title="纯色厚底鞋", rank=1)
        p2 = add_product(self.engine, origin_id="a2", title="拼色厚底鞋", rank=2)
        p3 = add_product(self.engine, origin_id="a3", title="纯色平底鞋", rank=3)
        rows = [
            (p1, "color_scheme", "纯色", 0.9), (p2, "color_scheme", "拼色", 0.8),
            (p3, "color_scheme", "纯色", 0.7),
            (p1, "sole", "厚底", 0.9), (p2, "sole", "厚底", 0.6), (p3, "sole", "平底", 0.9),
        ]
        with self.engine.begin() as conn:
            for product_id, dim, value, confidence in rows:
                conn.execute(product_element.insert().values(
                    product_id=product_id, dimension=dim, value=value, confidence=confidence))
        return p1, p2, p3

    def test_aggregate_counts_shares_and_summary(self):
        self._seed()
        board = elements.aggregate(self.engine, limit=100, category=None)
        self.assertEqual(board["sample"], 3)
        dims = {dim["key"]: dim for dim in board["dimensions"]}
        colors = dims["color_scheme"]["values"]
        self.assertEqual(colors[0]["value"], "纯色")
        self.assertEqual(colors[0]["count"], 2)
        self.assertAlmostEqual(colors[0]["share"], 0.6667, places=3)
        self.assertEqual(dims["sole"]["values"][0]["value"], "厚底")
        self.assertIn("配色方案以「纯色」为主", board["summary"])


class AnalyzeProductsTest(TempEnvMixin, unittest.TestCase):

    def test_skips_existing_and_analyzes_new(self):
        p1 = add_product(self.engine, origin_id="a1", rank=1)
        p2 = add_product(self.engine, origin_id="a2", rank=2)
        img1 = make_png(self.tmp / "output" / "products" / str(p1) / "main_1.png")
        add_image(self.engine, p1, str(img1.relative_to(self.tmp)))
        img2 = make_png(self.tmp / "output" / "products" / str(p2) / "main_1.png")
        add_image(self.engine, p2, str(img2.relative_to(self.tmp)))
        with self.engine.begin() as conn:
            conn.execute(product_element.insert().values(
                product_id=p1, dimension="color_scheme", value="纯色", confidence=0.5))

        fake = {"color_scheme": {"value": "拼色", "confidence": 0.8}}
        with mock.patch("hotshot.elements.extract_from_image", return_value=fake) as extract:
            outcome = elements.analyze_products(self.engine, limit=100)

        self.assertEqual(outcome["skipped"], 1)
        self.assertEqual(outcome["analyzed"], 1)
        self.assertEqual(extract.call_count, 1)
        with self.engine.connect() as conn:
            row = conn.execute(product_element.select().where(
                product_element.c.product_id == p2)).mappings().first()
        self.assertEqual(row["value"], "拼色")


class ProfileTest(unittest.TestCase):
    """分析模板：鞋类 / 奢侈品，各自一套维度词表且不互相串味。"""

    def test_default_profile_is_shoes_and_unknown_falls_back(self):
        self.assertEqual(elements.DEFAULT_PROFILE, "shoes")
        self.assertEqual(elements.resolve_profile(None), "shoes")
        self.assertEqual(elements.resolve_profile("nope"), "shoes")
        self.assertEqual(elements.resolve_profile("luxury"), "luxury")

    def test_luxury_presets_stack_on_category(self):
        """奢侈品是「在当前品类上叠奢侈属性」，不能脱离品类搜泛奢侈品。"""
        # 限定词只用实测能搜到千元级的（奢侈品/古驰/普拉达/设计师）
        self.assertEqual(elements.preset_keywords("luxury", "女鞋")[0], "奢侈品女鞋")
        self.assertIn("古驰女鞋", elements.preset_keywords("luxury", "女鞋"))
        self.assertIn("奢侈品男鞋", elements.preset_keywords("luxury", "男鞋"))
        # 鞋类模板不叠限定词
        self.assertEqual(elements.preset_keywords("shoes", "女鞋"), ["女鞋", "运动鞋", "单鞋", "靴子"])

    def test_luxury_presets_do_not_double_prefix(self):
        """品类已经是「轻奢女鞋」时，不能算出「轻奢轻奢女鞋」。"""
        words = elements.preset_keywords("luxury", "奢侈品女鞋")
        self.assertEqual(words[0], "奢侈品女鞋")
        self.assertNotIn("奢侈品奢侈品女鞋", words)

    def test_base_category_strips_qualifier(self):
        self.assertEqual(elements.base_category("奢侈品女鞋"), "女鞋")
        self.assertEqual(elements.base_category("古驰男鞋"), "男鞋")
        self.assertEqual(elements.base_category("女鞋"), "女鞋")
        self.assertEqual(elements.base_category(""), "")

    def test_match_terms_include_base_category(self):
        """用「轻奢女鞋」采的看板，也要能覆盖「名牌女鞋」那批。"""
        self.assertEqual(elements.match_terms("奢侈品女鞋"), ("奢侈品女鞋", "女鞋"))
        self.assertEqual(elements.match_terms("女鞋"), ("女鞋",))
        self.assertEqual(elements.match_terms(""), ())

    def test_luxury_catalog_has_luxury_dimensions(self):
        keys = [dim["key"] for dim in elements.catalog("luxury")]
        self.assertEqual(len(keys), len(set(keys)))
        for key in ("lux_brand_marking", "lux_hardware", "lux_silhouette", "lux_material"):
            self.assertIn(key, keys)
        for dim in elements.catalog("luxury"):
            self.assertTrue(dim["label"])
            self.assertIn("其他", dim["values"])

    def test_luxury_keys_do_not_collide_with_shoe_keys(self):
        """product_element 是 (商品, 维度) 唯一，两套词表的 key 不能撞。"""
        shoe = {dim["key"] for dim in elements.catalog("shoes")}
        lux = {dim["key"] for dim in elements.catalog("luxury")}
        self.assertFalse(shoe & lux, "重名会互相覆盖：%s" % (shoe & lux))

    def test_profiles_payload_for_ui(self):
        data = {p["key"]: p for p in elements.profiles()}
        self.assertEqual(set(data), {"shoes", "luxury"})
        self.assertTrue(data["luxury"]["qualifiers"])      # 奢侈品模板给的是限定词，不是品类词
        self.assertTrue(data["luxury"]["scoped"])
        self.assertIn("下沉", data["luxury"]["hint"])

    def test_luxury_extract_normalizes_against_luxury_vocab(self):
        out = elements._normalize_extract({
            "lux_brand_marking": {"value": "大logo满印", "confidence": 0.9},
            "lux_hardware": {"value": "金色五金"},
            "color_scheme": {"value": "纯色"},          # 鞋类维度，奢侈品模板里应被忽略
            "lux_material": {"value": "没见过的材质"},
        }, "luxury")
        self.assertEqual(out["lux_brand_marking"]["value"], "大logo满印")
        self.assertEqual(out["lux_hardware"]["value"], "金色五金")
        self.assertEqual(out["lux_hardware"]["confidence"], 0.0)
        self.assertEqual(out["lux_material"]["value"], "其他")   # 未知取值收敛为「其他」
        self.assertNotIn("color_scheme", out)                    # 鞋类维度不在奢侈品词表内

    def test_shoe_extract_ignores_luxury_keys(self):
        out = elements._normalize_extract({
            "color_scheme": {"value": "纯色", "confidence": 0.8},
            "lux_brand_marking": {"value": "大logo满印"},
        })
        self.assertEqual(list(out), ["color_scheme"])

    def test_summary_mentions_downgrade_for_luxury(self):
        dims = [{"key": "lux_brand_marking", "label": "品牌印记",
                 "values": [{"value": "小logo点缀", "share": 0.6, "count": 6}]}]
        text = elements._summary_text(dims, 10, "luxury")
        self.assertIn("小logo点缀", text)
        self.assertIn("下沉", text)

    def test_empty_summary_for_luxury_still_hints(self):
        self.assertIn("还没有分析样本", elements._summary_text([], 0, "luxury"))


class NoiseFilterTest(TempEnvMixin, unittest.TestCase):
    """服务类条目过滤：关键词搜出的「维修/翻新/租赁」不是卖货，会污染爆款统计。"""

    def _seed(self):
        for i, title in enumerate(["MCM 菜篮子托特包奢侈品礼物",
                                   "鞋子维修补漆染色翻新补色运动鞋修复改色",
                                   "翻新镀金改色奢侈品项链修复作旧",
                                   "皮尔卡丹真皮钱包奢侈品"]):
            add_product(self.engine, origin_id=f"lux{i}", title=title,
                        platform="taobao", category="奢侈品", rank=i + 1)

    def test_is_noise_title(self):
        self.assertTrue(elements.is_noise_title("鞋子维修补漆翻新"))
        self.assertTrue(elements.is_noise_title("名表租赁服务"))
        self.assertFalse(elements.is_noise_title("MCM 菜篮子托特包"))
        self.assertFalse(elements.is_noise_title(""))
        self.assertFalse(elements.is_noise_title(None))

    def test_board_excludes_noise_by_default(self):
        self._seed()
        board = elements.aggregate(self.engine, limit=10, category="奢侈品")
        self.assertTrue(board["exclude_noise"])
        self.assertEqual(board["candidates"], 2)          # 4 条里剔掉 2 条服务类
        self.assertEqual(board["skipped_noise"], 2)

    def test_board_can_keep_noise_when_toggle_off(self):
        self._seed()
        board = elements.aggregate(self.engine, limit=10, category="奢侈品",
                                   exclude_noise=False)
        self.assertFalse(board["exclude_noise"])
        self.assertEqual(board["candidates"], 4)
        self.assertEqual(board["skipped_noise"], 0)

    def test_noise_filter_runs_before_limit(self):
        """先剔掉服务类再取 limit，否则剔完就不够数了。"""
        self._seed()
        board = elements.aggregate(self.engine, limit=2, category="奢侈品")
        self.assertEqual(board["candidates"], 2)
        self.assertEqual(board["skipped_noise"], 2)


class FilterCollectedTest(unittest.TestCase):
    """采集后、下图前先筛一遍：不给注定被剔掉的商品白下图片。"""

    def _entry(self, title, price):
        return {"id": 1, "item": SimpleNamespace(title=title, price=price)}

    def test_drops_cheap_and_noise(self):
        entries = [self._entry("奢侈品女鞋", 3000.0),
                   self._entry("莆田平替脏脏鞋", 10.0),
                   self._entry("鞋子维修翻新", 5000.0)]
        kept, dropped = elements.filter_collected(entries, exclude_noise=True, min_price=1000)
        self.assertEqual([e["item"].title for e in kept], ["奢侈品女鞋"])
        self.assertEqual(dropped, {"dropped_noise": 1, "dropped_price": 1})

    def test_unknown_price_is_kept(self):
        entries = [self._entry("价格未知的鞋", None)]
        kept, dropped = elements.filter_collected(entries, min_price=1000)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped["dropped_price"], 0)


class SuitabilityCacheTest(TempEnvMixin, unittest.TestCase):
    """适配性缓存只按商品存，必须校验维度归属，否则换模板会返回旧结果。"""

    def _seed_suit(self, product_id, dimension):
        from hotshot.models import element_suitability
        with self.engine.begin() as conn:
            conn.execute(element_suitability.insert().values(
                product_id=product_id, dimension=dimension, value="x",
                fit=1, score=90, reason="旧缓存"))

    def test_shoe_cache_not_reused_for_luxury(self):
        pid = add_product(self.engine, origin_id="p1", title="测试鞋",
                          platform="taobao", category="女鞋")
        self._seed_suit(pid, "color_scheme")          # 鞋类维度的缓存
        self.assertIsNone(elements._load_suitability(self.engine, pid, "luxury"))
        self.assertIsNotNone(elements._load_suitability(self.engine, pid, "shoes"))

    def test_luxury_cache_not_reused_for_shoes(self):
        pid = add_product(self.engine, origin_id="p2", title="测试包",
                          platform="taobao", category="奢侈品")
        self._seed_suit(pid, "lux_brand_marking")
        self.assertIsNone(elements._load_suitability(self.engine, pid, "shoes"))
        self.assertIsNotNone(elements._load_suitability(self.engine, pid, "luxury"))


class PriceFilterTest(TempEnvMixin, unittest.TestCase):
    """价格区间过滤：奢侈品模板靠它挡掉莆田平替那种 ¥10 级仿款。"""

    def _seed(self):
        rows = [("MCM 托特包", 3182.6), ("轻奢女鞋", 600.0),
                ("莆田平替脏脏鞋", 10.0), ("价格未填", None),
                ("超贵限量款", 99999.0)]
        for i, (title, price) in enumerate(rows):
            add_product(self.engine, origin_id=f"p{i}", title=title, platform="taobao",
                        category="奢侈品", rank=i + 1, price=price)

    def test_helpers(self):
        self.assertTrue(elements.is_below_floor(10, 500))
        self.assertFalse(elements.is_below_floor(600, 500))
        self.assertFalse(elements.is_below_floor(None, 500))       # 价格未知不排除
        self.assertFalse(elements.is_below_floor(10, None))
        self.assertTrue(elements.is_above_ceiling(600, 500))
        self.assertFalse(elements.is_above_ceiling(None, 500))

    def test_min_price_drops_cheap_knockoffs(self):
        self._seed()
        board = elements.aggregate(self.engine, limit=10, category="奢侈品",
                                   min_price=500)
        self.assertEqual(board["min_price"], 500)
        self.assertEqual(board["skipped_price"], 1)      # ¥10 那条
        self.assertEqual(board["unknown_price"], 1)      # 价格未知那条不参与筛选
        self.assertEqual(board["candidates"], 4)         # 5 - 1

    def test_price_range_both_ends(self):
        self._seed()
        board = elements.aggregate(self.engine, limit=10, category="奢侈品",
                                   min_price=500, max_price=5000)
        # 600 和 3182.6 通过，99999 超上限被剔，价格未知的不参与筛选（保留）
        self.assertEqual(board["candidates"], 3)
        self.assertEqual(board["skipped_price"], 2)      # ¥10 低于下限 + ¥99999 高于上限

    def test_no_price_filter_keeps_everything(self):
        self._seed()
        board = elements.aggregate(self.engine, limit=10, category="奢侈品")
        self.assertIsNone(board["min_price"])
        self.assertEqual(board["candidates"], 5)
        self.assertEqual(board["skipped_price"], 0)

    def test_luxury_profile_ships_default_floor(self):
        meta = {p["key"]: p for p in elements.profiles()}["luxury"]
        self.assertEqual(meta["min_price"], 1000)  # 业务定义：>¥1000 才算奢侈品
        self.assertIsNone({p["key"]: p for p in elements.profiles()}["shoes"]["min_price"])


if __name__ == "__main__":
    unittest.main()

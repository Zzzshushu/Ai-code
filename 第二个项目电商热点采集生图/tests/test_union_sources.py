# -*- coding: utf-8 -*-
"""官方联盟数据源（淘宝客 / 多多进宝）：签名、大图还原、字段映射、凭证门禁。

全部离线：只测纯函数与 available()，不产生网络请求。
"""
import os
import json
import unittest
from unittest import mock

from hotshot.sources import pdd_union_source as pdd
from hotshot.sources import taobao_union_source as taobao
from hotshot.sources import jd_union_source as jd

# 升级版接口返回的是嵌套结构：item_basic_info / price_promotion_info / publish_info
TAOBAO_ROW = {
    "item_id": "jGAGPDbwF0tJg05KpGzUKjesJte-MPy8PjKyIVOnK9xqJuRw",
    "item_basic_info": {
        "title": "真皮女鞋休闲鞋",
        "pict_url": "https://img.alicdn.com/imgextra/i1/a.jpg_430x430q90.jpg",
        "small_images": {"string": ["https://img.alicdn.com/i1/b.jpg_200x200.jpg"]},
        "tk_total_sales": "5000",
        "volume": "3200",
        "annual_vol": "6000+",
        "shop_title": "某旗舰店",
        "category_name": "跑步鞋",
        "brand_name": "361°",
    },
    "price_promotion_info": {"final_promotion_price": "129.90", "zk_final_price": "199.00"},
    "publish_info": {
        "click_url": "//s.click.taobao.com/t?e=abc",
        "coupon_share_url": "//uland.taobao.com/coupon/edetail?e=xyz",
        "income_info": {"commission_rate": 45, "commission_amount": 1.57},
    },
}

PDD_ROW = {
    "goods_id": 998877,
    "goods_name": "厚底老爹鞋女",
    "goods_image_url": "https://img.pddpic.com/a/b_200x200.jpg",
    "min_group_price": 5990,
    "sold_quantity": 12000,
    "sales_tip": "1.2万",
    "mall_name": "某某店",
    "coupon_discount": 1000,
}


class SignTest(unittest.TestCase):
    def test_taobao_sign_is_sorted_uppercase_and_ignores_sign(self):
        params = {"b": "2", "a": "1"}
        sign = taobao._sign(params, "secret")
        self.assertEqual(sign, taobao._sign({"a": "1", "b": "2"}, "secret"))
        self.assertEqual(sign, sign.upper())
        self.assertEqual(len(sign), 32)
        # sign 参数本身不参与计算，带上它结果不变
        self.assertEqual(sign, taobao._sign({**params, "sign": "x"}, "secret"))
        self.assertNotEqual(sign, taobao._sign({"a": "1", "b": "3"}, "secret"))

    def test_taobao_sign_matches_documented_rule(self):
        import hashlib
        params = {"method": "m", "app_key": "k", "v": "2.0"}
        expected = hashlib.md5(b"sec" + b"app_keyk" + b"methodm" + b"v2.0" + b"sec").hexdigest().upper()
        self.assertEqual(taobao._sign(params, "sec"), expected)

    def test_pdd_sign_same_rule(self):
        import hashlib
        params = {"type": "t", "client_id": "c"}
        expected = hashlib.md5(b"s" + b"client_idc" + b"typet" + b"s").hexdigest().upper()
        self.assertEqual(pdd._sign(params, "s"), expected)
        self.assertNotEqual(pdd._sign({"a": "1"}, "s"), pdd._sign({"a": "1"}, "s2"))


class TaobaoSourceTest(unittest.TestCase):
    def test_big_image_strips_compression_suffix(self):
        cases = {
            "https://img.alicdn.com/i1/a.jpg_430x430q90.jpg": "https://img.alicdn.com/i1/a.jpg",
            "https://img.alicdn.com/i1/a.jpg_200x200.jpg": "https://img.alicdn.com/i1/a.jpg",
            "https://img.alicdn.com/i1/a.jpg_q50.jpg": "https://img.alicdn.com/i1/a.jpg",
            "https://img.alicdn.com/i1/a.jpg_.webp": "https://img.alicdn.com/i1/a.jpg",
            "//img.alicdn.com/i1/a.jpg": "https://img.alicdn.com/i1/a.jpg",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(taobao.big_image(raw), expected)

    def test_to_product_maps_nested_fields(self):
        product = taobao._to_product(dict(TAOBAO_ROW), 3, "女鞋")
        self.assertEqual(product.platform, "taobao")
        self.assertEqual(product.title, "真皮女鞋休闲鞋")
        self.assertEqual(product.price, 129.9)          # 券后价优先
        self.assertEqual(product.sales, 5000)           # 淘客总销量优先
        self.assertEqual(product.rank, 3)
        self.assertEqual(product.shop, "某旗舰店")
        self.assertEqual(product.category, "女鞋")
        self.assertEqual(product.url, "https://s.click.taobao.com/t?e=abc")
        self.assertEqual(product.image_urls[0], "https://img.alicdn.com/imgextra/i1/a.jpg")
        self.assertEqual(product.image_urls[1], "https://img.alicdn.com/i1/b.jpg")
        self.assertEqual(product.heat_metrics["source"], "taobao_tbk_upgrade")
        self.assertEqual(product.heat_metrics["commission_rate"], 45)

    def test_parse_annual_vol(self):
        cases = {"6万+": 60000, "1万": 10000, "3000+": 3000, "1.5万": 15000,
                 "": None, None: None, "暂无": None}
        for raw, expect in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(taobao.parse_annual_vol(raw), expect)

    def test_identity_is_stable_across_calls(self):
        """item_id 每次调用都变，去重主键绝不能带它。"""
        a = taobao._to_product(dict(TAOBAO_ROW, item_id="tokenAAA"), 1, "女鞋")
        b = taobao._to_product(dict(TAOBAO_ROW, item_id="tokenBBB"), 2, "女鞋")
        self.assertEqual(a.origin_id, b.origin_id)
        self.assertTrue(a.origin_id.startswith("tb-"))
        self.assertNotIn("tokenAAA", a.origin_id)

    def test_to_product_skips_incomplete_rows(self):
        self.assertIsNone(taobao._to_product({"item_id": "1"}, 1, "女鞋"))
        self.assertIsNone(taobao._to_product(
            {"item_basic_info": {"title": "x"}}, 1, "女鞋"))   # 无主图

    def test_available_requires_all_credentials(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in ("TAOBAO_UNION_APP_KEY", "TAOBAO_UNION_APP_SECRET", "TAOBAO_UNION_ADZONE_ID"):
                os.environ.pop(key, None)
            ok, reason = taobao.available()
            self.assertFalse(ok)
            self.assertIn("TAOBAO_UNION_APP_KEY", reason)
        with mock.patch.dict(os.environ, {"TAOBAO_UNION_APP_KEY": "k",
                                          "TAOBAO_UNION_APP_SECRET": "s",
                                          "TAOBAO_UNION_ADZONE_ID": "1"}):
            self.assertEqual(taobao.available(), (True, ""))

    def test_fetch_rejects_without_credentials(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in ("TAOBAO_UNION_APP_KEY", "TAOBAO_UNION_APP_SECRET", "TAOBAO_UNION_ADZONE_ID"):
                os.environ.pop(key, None)
            with self.assertRaises(RuntimeError) as ctx:
                taobao.fetch(limit=2, category="女鞋")
        self.assertIn("未配置淘宝客", str(ctx.exception))

    def test_normalize_adzone_id_accepts_full_pid(self):
        full = "mm_10817147945_3438000371_116324550399"
        self.assertEqual(taobao.normalize_adzone_id(full), "116324550399")
        self.assertEqual(taobao.normalize_adzone_id("116324550399"), "116324550399")
        self.assertEqual(taobao.normalize_adzone_id("  116324550399  "), "116324550399")
        self.assertEqual(taobao.normalize_adzone_id(""), "")

    def test_available_accepts_full_pid(self):
        env = {"TAOBAO_UNION_APP_KEY": "k", "TAOBAO_UNION_APP_SECRET": "s",
               "TAOBAO_UNION_ADZONE_ID": "mm_10817147945_3438000371_116324550399"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(taobao.available(), (True, ""))

    def test_available_rejects_non_numeric_adzone_id(self):
        env = {"TAOBAO_UNION_APP_KEY": "k", "TAOBAO_UNION_APP_SECRET": "s",
               "TAOBAO_UNION_ADZONE_ID": "mm_abc"}
        with mock.patch.dict(os.environ, env):
            ok, reason = taobao.available()
        self.assertFalse(ok)
        self.assertIn("TAOBAO_UNION_ADZONE_ID", reason)

    def test_fetch_sends_normalized_adzone_id(self):
        captured = {}

        def fake_fetch(url, **kwargs):
            captured.update(kwargs)

            class _Resp:
                @staticmethod
                def json():
                    return {"tbk_dg_material_optional_upgrade_response": {
                        "result_list": {"map_data": []}}}
            return _Resp()

        env = {"TAOBAO_UNION_APP_KEY": "k", "TAOBAO_UNION_APP_SECRET": "s",
               "TAOBAO_UNION_ADZONE_ID": "mm_10817147945_3438000371_116324550399"}
        with mock.patch.dict(os.environ, env), mock.patch.object(taobao.crawler, "fetch", fake_fetch):
            taobao.fetch(limit=1, category="女鞋")
        self.assertEqual(captured["params"]["adzone_id"], "116324550399")


class PddSourceTest(unittest.TestCase):
    def test_big_image(self):
        cases = {
            "https://img.pddpic.com/a/b_200x200.jpg": "https://img.pddpic.com/a/b.jpg",
            "https://img.pddpic.com/a/b.jpg_400x400": "https://img.pddpic.com/a/b.jpg",
            "https://img.pddpic.com/a/b.jpg_200x200.jpg": "https://img.pddpic.com/a/b.jpg",
            "//img.pddpic.com/a/b.jpg": "https://img.pddpic.com/a/b.jpg",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(pdd.big_image(raw), expected)

    def test_parse_sales(self):
        self.assertEqual(pdd.parse_sales("已拼1.2万件"), 12000)
        self.assertEqual(pdd.parse_sales("2000+人付款"), 2000)
        self.assertEqual(pdd.parse_sales("3k"), 3000)
        self.assertIsNone(pdd.parse_sales(""))
        self.assertIsNone(pdd.parse_sales("暂无"))

    def test_to_product_price_is_yuan(self):
        product = pdd._to_product(dict(PDD_ROW), 1, "女鞋")
        self.assertEqual(product.platform, "pdd")
        self.assertEqual(product.price, 59.9)
        self.assertEqual(product.sales, 12000)
        self.assertEqual(product.image_urls, ["https://img.pddpic.com/a/b.jpg"])
        self.assertIn("goods_id=998877", product.url)
        self.assertEqual(product.heat_metrics["source"], "pdd_ddk")

    def test_to_product_falls_back_to_sales_tip(self):
        row = dict(PDD_ROW, sold_quantity=None, sales_tip="1.5万")
        self.assertEqual(pdd._to_product(row, 1, "女鞋").sales, 15000)

    def test_available_requires_credentials(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for key in ("PDD_UNION_CLIENT_ID", "PDD_UNION_CLIENT_SECRET"):
                os.environ.pop(key, None)
            ok, reason = pdd.available()
            self.assertFalse(ok)
            self.assertIn("PDD_UNION_CLIENT_ID", reason)
        with mock.patch.dict(os.environ, {"PDD_UNION_CLIENT_ID": "c",
                                          "PDD_UNION_CLIENT_SECRET": "s"}):
            self.assertEqual(pdd.available(), (True, ""))


class RegistryTest(unittest.TestCase):
    def test_only_taobao_and_jd_registered(self):
        from hotshot import sources

        for name in ("taobao_union", "jd_union"):
            with self.subTest(name=name):
                self.assertIn(name, sources.REGISTRY)
                self.assertTrue(callable(sources.get_source(name).fetch))
        rows = {row["name"]: row for row in sources.registry_status()}
        self.assertEqual(set(rows), {"taobao_union", "jd_union"})
        self.assertNotIn("pdd_union", sources.REGISTRY)
    def test_query_page_shape(self):
        """请求参数形状：method/签名/业务字段齐全（用假网关拦截，不发真请求）。"""
        captured = {}

        def fake_fetch(url, **kwargs):
            captured.update(kwargs)
            class _Resp:
                @staticmethod
                def json():
                    return {"tbk_dg_material_optional_upgrade_response": {
                        "result_list": {"map_data": []}}}
            return _Resp()

        with mock.patch.object(taobao.crawler, "fetch", fake_fetch):
            taobao._query_page("appkey", "secret", "123", taobao.DEFAULT_GATEWAY, "女鞋", 1, 20)
        params = captured["params"]
        self.assertEqual(params["method"], taobao.METHOD)
        self.assertEqual(params["adzone_id"], "123")
        self.assertEqual(params["page_size"], "20")
        self.assertEqual(params["sign"], taobao._sign(params, "secret"))
        self.assertFalse(captured["respect_robots"])

    def test_pdd_query_page_shape(self):
        captured = {}

        def fake_fetch(url, **kwargs):
            captured.update(kwargs)
            class _Resp:
                @staticmethod
                def json():
                    return {"goods_search_response": {"goods_list": []}}
            return _Resp()

        with mock.patch.object(pdd.crawler, "fetch", fake_fetch):
            pdd._query_page("cid", "secret", pdd.DEFAULT_GATEWAY, "女鞋", 1, 20, pid="999")
        params = captured["params"]
        self.assertEqual(params["type"], pdd.METHOD)
        self.assertEqual(params["client_id"], "cid")
        self.assertEqual(params["pid"], "999")
        self.assertEqual(params["sign"], pdd._sign(params, "secret"))


if __name__ == "__main__":
    unittest.main()


JD_RANK_ROW = {
    "itemId": "ra4PatdO8U9EcTs3CvQZEcTs3CvQZ4_3df4TuvYFFtFosuGvC",
    "skuName": "adidas「闪回鞋」经典贴合老爹鞋男女",
    "imageUrl": "https://img14.360buyimg.com/pop/jfs/t1/528985/27/6178/x/n1/abc.png",
    "wlprice": 617.0,
    "comments": 1000,
    "commission": 8.18,
    "commissionShare": 2.0,
    "goodCommentsShare": 98,
    "purchasePriceInfo": {"purchasePrice": 409.0},
    "skuTagList": [{"index": 1, "name": "自营", "type": 11}],
}
JD_BIG_ROW = {
    "itemId": JD_RANK_ROW["itemId"],
    "mainSkuId": 10210702603148,
    "productId": 10033934746195,
    "categoryInfo": {"cid1": 1318, "cid1Name": "运动户外",
                     "cid2": 12099, "cid2Name": "运动鞋", "cid3Name": "运动老爹鞋"},
}


def _rank_envelope(rows):
    return {"jd_union_open_goods_rank_query_responce": {
        "code": "0", "queryResult": json.dumps({"code": "200", "data": rows},
                                               ensure_ascii=False)}}


def _big_envelope(rows):
    return {"jd_union_open_goods_bigfield_query_responce": {
        "code": "0", "queryResult": json.dumps({"code": "200", "data": rows},
                                               ensure_ascii=False)}}


class JdUnionSourceTest(unittest.TestCase):
    """京东联盟：走热销榜 + 大字段补充。

    背景（2026-10-09 真网关复核）：
    - `jd.union.open.goods.query` 返回 403 无访问权限（控制台列表里也没有它）；
    - `jd.union.open.selling.goods.query` 返回 code=28 **该接口已停用**；
    - 可用的是 `goods.rank.query`（包装键必须首字母大写 `RankGoodsReq`，小写会 400）；
    - 榜单的 `itemId` **每次调用都会变**，不能当去重主键；`bigfield` 的 `mainSkuId` 才稳定。
    """

    def test_methods(self):
        self.assertEqual(jd.METHOD, "jd.union.open.goods.rank.query")
        self.assertEqual(jd.BIGFIELD_METHOD, "jd.union.open.goods.bigfield.query")

    def test_sign_is_sorted_uppercase(self):
        sign = jd._sign({"a": "1", "b": "2"}, "sec")
        self.assertEqual(sign, jd._sign({"b": "2", "a": "1"}, "sec"))
        self.assertEqual(sign, sign.upper())

    def test_big_image_replaces_size_variant(self):
        raw = "https://img14.360buyimg.com/pop/jfs/t1/a/n1/abc.png"
        self.assertEqual(jd._big_image(raw),
                         "https://img14.360buyimg.com/pop/jfs/t1/a/n0/abc.png")

    def test_matches_category_by_title(self):
        self.assertTrue(jd.matches_category("男女板鞋小白鞋", "女鞋"))
        self.assertFalse(jd.matches_category("雪中飞羽绒服", "女鞋"))
        self.assertTrue(jd.matches_category("任何东西", None))

    def test_matches_category_prefers_real_category_names(self):
        """bigfield 给了真实三级类目就用它，比标题粗筛准。"""
        info = {"cid1Name": "运动户外", "cid2Name": "运动鞋", "cid3Name": "跑步鞋"}
        self.assertTrue(jd.matches_category("某某型号 42 码 灰色", "女鞋", info))
        info2 = {"cid1Name": "运动户外", "cid2Name": "骑行装备", "cid3Name": "码表"}
        self.assertFalse(jd.matches_category("某某型号 42 码 灰色", "女鞋", info2))

    def test_to_product_identity_is_independent_of_optional_enrichment(self):
        """身份只用标题+主图推导：bigfield 挂了也不能换身份，否则会重复入库。"""
        product = jd._to_product(dict(JD_RANK_ROW), 3, "女鞋", dict(JD_BIG_ROW))
        plain = jd._to_product(dict(JD_RANK_ROW), 3, "女鞋")
        self.assertEqual(product.origin_id, plain.origin_id)
        self.assertTrue(product.origin_id.startswith("jd-"))
        # mainSkuId 只用于拼详情链接
        self.assertEqual(product.url, "https://item.jd.com/10210702603148.html")
        self.assertEqual(product.heat_metrics["sku_id"], "10210702603148")
        self.assertEqual(product.price, 409.0)          # 优先到手价
        self.assertEqual(product.sales, 1000)            # 评论总数
        self.assertEqual(product.rank, 3)
        self.assertEqual(product.rank_type, "union_rank")
        self.assertIn("/n0/", product.image_urls[0])
        self.assertEqual(product.heat_metrics["commission_share"], 2.0)
        self.assertEqual(product.heat_metrics["tags"], ["自营"])
        self.assertEqual(product.heat_metrics["category"], "运动户外运动鞋运动老爹鞋")

    def test_same_product_with_different_item_id_maps_to_same_origin(self):
        """itemId 每次调用都变（内嵌单次 token），去重主键绝不能带上它。"""
        first = dict(JD_RANK_ROW, itemId="tokenAAA")
        second = dict(JD_RANK_ROW, itemId="tokenBBB")
        a = jd._to_product(first, 1, "女鞋", {"mainSkuId": 10210702603148})
        b = jd._to_product(second, 2, "女鞋", {"mainSkuId": 10210702603148})
        self.assertEqual(a.origin_id, b.origin_id)
        self.assertNotIn("tokenAAA", a.origin_id)

    def test_to_product_falls_back_to_title_hash_without_bigfield(self):
        product = jd._to_product(dict(JD_RANK_ROW), 1, "女鞋")
        self.assertTrue(product.origin_id.startswith("jd-"))
        self.assertEqual(product.url, "")
        # 兜底身份也必须跨调用稳定（标题+主图哈希，不含变化的 itemId）
        again = jd._to_product(dict(JD_RANK_ROW, itemId="另一个token"), 1, "女鞋")
        self.assertEqual(product.origin_id, again.origin_id)

    def test_to_product_rejects_incomplete_row(self):
        self.assertIsNone(jd._to_product({"skuName": "只有名字"}, 1, "女鞋"))

    def test_falls_back_to_wlprice_when_no_purchase_price(self):
        row = dict(JD_RANK_ROW, purchasePriceInfo={})
        self.assertEqual(jd._to_product(row, 1, "女鞋").price, 617.0)

    def test_fetch_sends_capitalized_rank_goods_req_wrapper(self):
        captured = {"rank": [], "big": []}

        def fake_call(params, gateway, timeout=20.0):
            body = json.loads(params["360buy_param_json"])
            if params["method"] == jd.BIGFIELD_METHOD:
                captured["big"].append(body)
                return _big_envelope([dict(JD_BIG_ROW, itemId=body["goodsReq"]["itemIds"][0])])
            captured["rank"].append(body)
            rows = [dict(JD_RANK_ROW, itemId=f"token{i}", skuName=f"女鞋第{i}款",
                         imageUrl=f"https://img14.360buyimg.com/pop/jfs/t1/{i}/n1/a.png")
                    for i in range(3)]
            return _rank_envelope(rows)

        env = {"JD_UNION_APP_KEY": "k", "JD_UNION_APP_SECRET": "s"}
        with mock.patch.dict(os.environ, env), mock.patch.object(jd, "_call", fake_call), \
                mock.patch.object(jd.time, "sleep", lambda *_: None):
            items = jd.fetch(limit=2, category="女鞋")
        # 小写 rankGoodsReq 会被网关判 400，这里锁死大写包装键
        self.assertIn("RankGoodsReq", captured["rank"][0])
        self.assertNotIn("rankGoodsReq", captured["rank"][0])
        self.assertEqual(captured["rank"][0]["RankGoodsReq"]["rankId"], jd.DEFAULT_RANK_ID)
        self.assertEqual(captured["rank"][0]["RankGoodsReq"]["sortType"], jd.DEFAULT_SORT_TYPE)
        self.assertTrue(captured["big"], "应调用 bigfield 补 mainSkuId")
        self.assertEqual(len(items), 2)

    def test_fetch_filters_out_non_matching_category(self):
        rows = [dict(JD_RANK_ROW, itemId=f"t{i}", skuName=name) for i, name in
                enumerate(["羽绒服外套", "女鞋小白鞋", "夹克上衣"])]
        big_rows = [{"itemId": r["itemId"], "mainSkuId": 1000 + i}
                    for i, r in enumerate(rows)]

        def fake_call(params, gateway, timeout=20.0):
            if params["method"] == jd.BIGFIELD_METHOD:
                return _big_envelope(big_rows)
            return _rank_envelope(rows)

        env = {"JD_UNION_APP_KEY": "k", "JD_UNION_APP_SECRET": "s"}
        with mock.patch.dict(os.environ, env), mock.patch.object(jd, "_call", fake_call), \
                mock.patch.object(jd.time, "sleep", lambda *_: None):
            items = jd.fetch(limit=10, category="女鞋")
        self.assertEqual([item.title for item in items], ["女鞋小白鞋"])

    def test_fetch_survives_bigfield_failure(self):
        def fake_call(params, gateway, timeout=20.0):
            if params["method"] == jd.BIGFIELD_METHOD:
                raise RuntimeError("大字段挂了")
            return _rank_envelope([dict(JD_RANK_ROW)])

        env = {"JD_UNION_APP_KEY": "k", "JD_UNION_APP_SECRET": "s"}
        with mock.patch.dict(os.environ, env), mock.patch.object(jd, "_call", fake_call), \
                mock.patch.object(jd.time, "sleep", lambda *_: None):
            items = jd.fetch(limit=1, category="女鞋")
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].origin_id.startswith("jd-"))   # 退回哈希身份

    def test_fetch_raises_clear_error_when_permission_denied(self):
        def fake_call(params, gateway, timeout=20.0):
            return {"jd_union_open_goods_rank_query_responce": {
                "code": "0", "queryResult": json.dumps({"code": "403", "message": "无访问权限"})}}

        env = {"JD_UNION_APP_KEY": "k", "JD_UNION_APP_SECRET": "s"}
        with mock.patch.dict(os.environ, env), mock.patch.object(jd, "_call", fake_call):
            with self.assertRaises(RuntimeError) as caught:
                jd.fetch(limit=1, category="女鞋")
        self.assertIn("goods.rank.query", str(caught.exception))

    def test_available_requires_both_credentials(self):
        with mock.patch.dict(os.environ, {"JD_UNION_APP_KEY": "k"}, clear=True):
            ok, reason = jd.available()
        self.assertFalse(ok)
        self.assertIn("JD_UNION_APP_SECRET", reason)
        with mock.patch.dict(os.environ, {"JD_UNION_APP_KEY": "k",
                                          "JD_UNION_APP_SECRET": "s"}, clear=True):
            self.assertEqual(jd.available(), (True, ""))


    def test_sort_string_maps_to_sort_type(self):
        """统一采集层只透传 sort，所以用数字字符串选榜单口径（1/2/3）。"""
        captured = {}

        def fake_call(params, gateway, timeout=20.0):
            body = json.loads(params["360buy_param_json"])
            if params["method"] == jd.BIGFIELD_METHOD:
                return _big_envelope([])
            captured.update(body)
            return _rank_envelope([dict(JD_RANK_ROW)])

        env = {"JD_UNION_APP_KEY": "k", "JD_UNION_APP_SECRET": "s"}
        for value, expect in (("1", 1), ("3", 3)):
            with mock.patch.dict(os.environ, env), mock.patch.object(jd, "_call", fake_call), \
                    mock.patch.object(jd.time, "sleep", lambda *_: None):
                jd.fetch(limit=1, category="女鞋", sort=value)
            self.assertEqual(captured["RankGoodsReq"]["sortType"], expect)

    def test_non_numeric_sort_falls_back_to_default(self):
        captured = {}

        def fake_call(params, gateway, timeout=20.0):
            body = json.loads(params["360buy_param_json"])
            if params["method"] == jd.BIGFIELD_METHOD:
                return _big_envelope([])
            captured.update(body)
            return _rank_envelope([dict(JD_RANK_ROW)])

        env = {"JD_UNION_APP_KEY": "k", "JD_UNION_APP_SECRET": "s"}
        with mock.patch.dict(os.environ, env), mock.patch.object(jd, "_call", fake_call), \
                mock.patch.object(jd.time, "sleep", lambda *_: None):
            jd.fetch(limit=1, category="女鞋", sort="sales")   # 苏宁口径，京东应忽略
        self.assertEqual(captured["RankGoodsReq"]["sortType"], jd.DEFAULT_SORT_TYPE)


    def test_last_page_is_not_an_error(self):
        """code=2003202 是「已达最后一页」（榜单只有 5 页），必须正常收工而不是报错。

        线上真实事故：默认翻 10 页，第 6 页撞到该码，被当成权限问题抛出去，
        用户看到「确认应用已开通 goods.rank.query」这种误导提示。
        """
        calls = {"n": 0}

        def fake_call(params, gateway, timeout=20.0):
            body = json.loads(params["360buy_param_json"])
            if params["method"] == jd.BIGFIELD_METHOD:
                return _big_envelope([])
            calls["n"] += 1
            if calls["n"] > 1:
                return {"jd_union_open_goods_rank_query_responce": {
                    "code": "0", "queryResult": json.dumps(
                        {"code": "2003202", "message": "已达到最后一页"},
                        ensure_ascii=False)}}
            return _rank_envelope([dict(JD_RANK_ROW, skuName="女鞋测试款",
                                        imageUrl="https://img14.360buyimg.com/pop/jfs/t1/x/n1/a.png")])

        env = {"JD_UNION_APP_KEY": "k", "JD_UNION_APP_SECRET": "s"}
        with mock.patch.dict(os.environ, env), mock.patch.object(jd, "_call", fake_call), \
                mock.patch.object(jd.time, "sleep", lambda *_: None):
            items = jd.fetch(limit=50, category="女鞋")     # 需求 50，实际只够 1
        self.assertEqual(len(items), 1)                            # 不抛异常，拿到多少算多少
        self.assertIn("2003202", jd.NO_MORE_RESULT_CODES)

    def test_permission_error_keeps_actionable_hint(self):
        def fake_call(params, gateway, timeout=20.0):
            if params["method"] == jd.BIGFIELD_METHOD:
                return _big_envelope([])
            return {"jd_union_open_goods_rank_query_responce": {
                "code": "0", "queryResult": json.dumps({"code": "403", "message": "无访问权限"})}}

        env = {"JD_UNION_APP_KEY": "k", "JD_UNION_APP_SECRET": "s"}
        with mock.patch.dict(os.environ, env), mock.patch.object(jd, "_call", fake_call), \
                mock.patch.object(jd.time, "sleep", lambda *_: None):
            with self.assertRaises(RuntimeError) as caught:
                jd.fetch(limit=1, category="女鞋")
        self.assertIn("403", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

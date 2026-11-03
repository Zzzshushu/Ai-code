# -*- coding: utf-8 -*-
"""苏宁搜索页解析与「空页面」闸门。

关键口径：判定「页面异常」的依据是**解析不到商品块**，不是「页面含登录/扫码字样」——
苏宁搜索页导航栏本来就有登录/扫码/passport，按特征词判会把正常页面误杀（实测搜索页里
「登录」出现 7 次、「login」9 次、「passport」8 次）。
"""
import unittest
from unittest import mock

from hotshot import crawler
from hotshot import sources
from hotshot.sources import suning_source

PAGE = (
    '<html><body>'
    '<div class="product-box">'
    '<img alt="测试女鞋" src="//imgservice4.suning.cn/uimg1/b2c/image/abc.jpg_400w_400h_4e.jpg">'
    '<div class="title-selling-point"><a href="#">'
    '<em>活动</em>测试女鞋标题</a></div>'
    '<a href="//product.suning.com/0010257466/12448984252.html">详情</a>'
    '</div>'
    '</div></div><div class="page">'
    '</body></html>'
)

LOGIN_PAGE = '<html><body><div>请登录</div><div>扫码登录</div>passport</body></html>'


def _product_page(img_src: str, title: str) -> str:
    """造一个单商品搜索页（图片与标题可定制，用于翻页用例）。"""
    return (
        '<html><body>'
        f'<div class="product-box">'
        f'<img alt="{title}" src="{img_src}">'
        f'<div class="title-selling-point"><a href="#">{title}标题</a></div>'
        '<a href="//product.suning.com/0010257466/12448984252.html">详情</a>'
        '</div>'
        '</div></div><div class="page">'
        '</body></html>'
    )


class EmptyPageGateTest(unittest.TestCase):

    def _fetch(self, html, **kwargs):
        with mock.patch.object(suning_source.crawler, "fetch_text", return_value=html):
            return suning_source.fetch(**kwargs)

    def test_zero_product_blocks_raises_instead_of_silent_empty_list(self):
        with self.assertRaises(crawler.CrawlBlocked) as ctx:
            self._fetch("<html><body>什么都没有</body></html>", limit=5, category="女鞋")
        self.assertIn("0 个商品块", str(ctx.exception))

    def test_login_page_without_product_blocks_also_raises(self):
        with self.assertRaises(crawler.CrawlBlocked):
            self._fetch(LOGIN_PAGE, limit=5, category="女鞋")

    def test_normal_page_still_parses(self):
        rows = self._fetch(PAGE, limit=5, category="女鞋")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.title, "测试女鞋标题")
        self.assertEqual(row.platform, "suning")
        # origin_id 用商品 ID（稳定），不用标题哈希（改标题就断档、同标题会撞车）
        self.assertEqual(row.origin_id, "12448984252")
        self.assertEqual(row.url, "https://product.suning.com/0010257466/12448984252.html")
        self.assertEqual(row.image_urls[0],
                         "https://imgservice4.suning.cn/uimg1/b2c/image/abc.jpg")
        self.assertEqual(row.category, "女鞋")

    def test_limit_is_respected(self):
        page = PAGE.replace("</body>", PAGE.split('<div class="product-box">')[1] + "</body>")
        self.assertLessEqual(len(self._fetch(page, limit=1, category="女鞋")), 1)

    def test_fetch_paginates_across_pages(self):
        page1 = _product_page(
            "//imgservice4.suning.cn/uimg1/b2c/image/a.jpg_400w_400h_4e.jpg", "测试女鞋一号")
        page2 = _product_page(
            "//imgservice4.suning.cn/uimg1/b2c/image/b.jpg_400w_400h_4e.jpg", "测试女鞋二号")
        calls = []

        def fake_fetch(url, **kwargs):
            calls.append(url)
            return page2 if "?cp=2" in url else page1

        with mock.patch.object(suning_source.crawler, "fetch_text", side_effect=fake_fetch):
            rows = suning_source.fetch(limit=2, category="女鞋")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].title, "测试女鞋一号标题")
        self.assertEqual(rows[1].title, "测试女鞋二号标题")
        self.assertEqual(rows[1].rank, 2)
        self.assertTrue(any("?cp=2" in url for url in calls))

    def test_page_url_appends_sort_before_pagination(self):
        base = "https://search.suning.com/%E5%A5%B3%E9%9E%8B/"
        self.assertEqual(suning_source._page_url(base, 1, "sales"), base + "&st=8")
        self.assertEqual(suning_source._page_url(base, 2, "sales"), base + "&st=8&cp=2")
        self.assertEqual(suning_source._page_url(base, 1, "default"), base)
        self.assertEqual(suning_source._page_url(base, 3, "default"), base + "?cp=3")

    def test_fetch_sales_sort_hits_sorted_listing(self):
        page1 = _product_page(
            "//imgservice4.suning.cn/uimg1/b2c/image/s1.jpg_400w_400h_4e.jpg", "销量榜一号")
        calls = []

        def fake_fetch(url, **kwargs):
            calls.append(url)
            return page1

        with mock.patch.object(suning_source.crawler, "fetch_text", side_effect=fake_fetch):
            rows = suning_source.fetch(limit=1, category="女鞋", sort="sales")
        self.assertEqual(len(rows), 1)
        self.assertTrue(all("&st=8" in url for url in calls))
        self.assertEqual(rows[0].heat_metrics["rank_basis"], "sales")

    def test_same_title_products_are_not_merged(self):
        """两个同名商品必须保留成两条：按标题哈希会合并成一条，快照就丢数据。"""
        def two_blocks(pid_a, pid_b):
            return (
                '<html><body>'
                f'<div class="product-box"><img alt="同名女鞋" '
                f'src="//imgservice4.suning.cn/uimg1/b2c/image/{pid_a}.jpg">'
                f'<div class="title-selling-point"><a href="#">同名女鞋</a></div>'
                f'<a href="//product.suning.com/0010257466/{pid_a}.html">详情</a></div>'
                f'<div class="product-box"><img alt="同名女鞋" '
                f'src="//imgservice4.suning.cn/uimg1/b2c/image/{pid_b}.jpg">'
                f'<div class="title-selling-point"><a href="#">同名女鞋</a></div>'
                f'<a href="//product.suning.com/0010257466/{pid_b}.html">详情</a></div>'
                '</div></div><div class="page">'
                '</body></html>'
            )

        with mock.patch.object(suning_source.crawler, "fetch_text",
                               return_value=two_blocks("12448984252", "12452435572")):
            rows = suning_source.fetch(limit=5, category="女鞋")
        self.assertEqual(len(rows), 2)
        self.assertEqual({row.origin_id for row in rows}, {"12448984252", "12452435572"})

    def test_fill_prices_renders_urls_matching_sort(self):
        """补价的渲染页必须与采集用同一排序，否则商品集合对不上、补价会大面积落空。"""
        default_urls = suning_source._search_page_urls(100, "女鞋", "default")
        sales_urls = suning_source._search_page_urls(100, "女鞋", "sales")
        self.assertEqual(len(default_urls), len(sales_urls))
        self.assertTrue(all("&st=8" not in url for url in default_urls))
        self.assertTrue(all("&st=8" in url for url in sales_urls))


class FetchItemsHelperTest(unittest.TestCase):
    """sources.fetch_items / fill_prices：只有支持 sort 的适配器才收 sort 参数。"""

    def test_sort_forwarded_when_adapter_supports_it(self):
        """sort 只在该适配器签名里有 sort 时才透传（苏宁已下架，这里用假适配器验证转发逻辑）。"""
        sent = {}

        def fake_fetch(limit=10, category=None, sort=None):
            sent["sort"] = sort
            return []

        with mock.patch.object(sources, "get_source",
                               return_value=mock.Mock(fetch=fake_fetch)):
            sources.fetch_items("fake", limit=1, category="女鞋", sort="sales")
        self.assertEqual(sent["sort"], "sales")
    def test_sort_ignored_for_adapter_without_sort(self):
        """csv 这类适配器不收 sort，传了也不能炸。"""
        seen = {}

        def fake_fetch(limit=10, category=None):
            seen["limit"] = limit
            return []

        with mock.patch.object(sources, "get_source",
                               return_value=mock.Mock(fetch=fake_fetch)):
            rows = sources.fetch_items("csv", limit=7, category="女鞋", sort="sales")
        self.assertEqual(rows, [])
        self.assertEqual(seen["limit"], 7)

    def test_fill_prices_noop_when_adapter_lacks_it(self):
        items = [object()]
        with mock.patch.object(sources, "get_source", return_value=mock.Mock(spec=[])):
            self.assertIs(sources.fill_prices("csv", items, sort="sales"), items)


if __name__ == "__main__":
    unittest.main()

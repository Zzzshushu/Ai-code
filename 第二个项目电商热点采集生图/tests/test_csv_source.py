# -*- coding: utf-8 -*-
"""商品清单数据源（csv 兜底通道）：注册、可用性判断、字段映射。"""
import unittest

from hotshot.sources import REGISTRY, get_source
from hotshot.sources import csv_source
from tests.support import TempEnvMixin

HEADER = "category,title,price,image_url,url,shop,site\n"


class CsvSourceTest(TempEnvMixin, unittest.TestCase):
    @property
    def path(self):
        return self.tmp / "data" / "products.csv"

    def write(self, text):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text, encoding="utf-8")

    def test_csv_is_unregistered_but_module_still_works(self):
        """csv 数据源已下架（不再出现在注册表/下拉框），但模块解析逻辑保留可测。"""
        self.assertNotIn("csv", REGISTRY)
        with self.assertRaises(KeyError):
            get_source("csv")
    def test_available_false_without_file(self):
        ok, reason = csv_source.available()
        self.assertFalse(ok)
        self.assertIn("products.csv", reason)

    def test_available_false_with_header_only(self):
        self.write(HEADER)
        ok, reason = csv_source.available()
        self.assertFalse(ok)
        self.assertIn("还没有商品行", reason)

    def test_available_true_with_rows(self):
        self.write(HEADER + "女鞋,测试鞋,199,http://img.test/a.jpg,http://item.test/1,某店,淘宝\n")
        self.assertEqual(csv_source.available(), (True, ""))

    def test_fetch_maps_fields_and_skips_incomplete(self):
        self.write(HEADER
                   + "女鞋,好鞋,199.5,http://img.test/a.jpg,http://item.test/1,某店,淘宝\n"
                   + "女鞋,,9,http://img.test/b.jpg,http://item.test/2,某店,淘宝\n"
                   + "男鞋,没图商品,10,,http://item.test/3,某店,淘宝\n")
        items = csv_source.fetch(limit=10)
        self.assertEqual(len(items), 1)
        product = items[0]
        self.assertEqual(product.title, "好鞋")
        self.assertEqual(product.price, 199.5)
        self.assertEqual(product.image_urls, ["http://img.test/a.jpg"])
        self.assertEqual(product.shop, "某店")
        self.assertEqual(product.site, "淘宝")
        self.assertEqual(product.platform, "csv")
        self.assertEqual(product.rank_type, "manual")

    def test_fetch_filters_by_category(self):
        self.write(HEADER
                   + "女鞋,A,1,http://img.test/a.jpg,http://item.test/1,,淘宝\n"
                   + "男鞋,B,2,http://img.test/b.jpg,http://item.test/2,,淘宝\n")
        titles = [p.title for p in csv_source.fetch(limit=10, category="男鞋")]
        self.assertEqual(titles, ["B"])

    def test_fetch_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            csv_source.fetch(limit=1)


if __name__ == "__main__":
    unittest.main()
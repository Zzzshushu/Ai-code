# -*- coding: utf-8 -*-
"""把复制文本转成商品清单（mini/text_to_csv.py）：解析各输入形态 + 落盘去重。"""
import contextlib
import csv
import io
import tempfile
import unittest
from pathlib import Path

from mini import text_to_csv as t2c


class ParsePriceTest(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(t2c._parse_price("¥129.90"), 129.9)
        self.assertEqual(t2c._parse_price("￥ 89"), 89.0)
        self.assertEqual(t2c._parse_price("到手价 89.00 元"), 89.0)
        self.assertEqual(t2c._parse_price("199"), 199.0)
        self.assertEqual(t2c._parse_price("199.5"), 199.5)

    def test_rejects_non_price(self):
        self.assertIsNone(t2c._parse_price("真皮女鞋"))
        self.assertIsNone(t2c._parse_price("https://item.taobao.com/item.htm?id=1"))
        self.assertIsNone(t2c._parse_price(""))


class IsImageTest(unittest.TestCase):
    def test_image_and_page(self):
        self.assertTrue(t2c._is_image("https://img.alicdn.com/a.jpg_430x430q90.jpg"))
        self.assertTrue(t2c._is_image("https://img.alicdn.com/a.png"))
        self.assertTrue(t2c._is_image("//img.alicdn.com/a"))
        self.assertFalse(t2c._is_image("https://item.taobao.com/item.htm?id=1"))


class GuessTest(unittest.TestCase):
    def test_site(self):
        self.assertEqual(t2c.guess_site("https://item.taobao.com/item.htm?id=1"), "淘宝")
        self.assertEqual(t2c.guess_site("https://item.jd.com/1.html"), "京东")
        self.assertEqual(t2c.guess_site("https://mobile.yangkeduo.com/goods.html?goods_id=1"), "拼多多")
        self.assertEqual(t2c.guess_site(""), "")

    def test_category(self):
        self.assertEqual(t2c.guess_category("真皮女鞋"), "女鞋")
        self.assertEqual(t2c.guess_category("男鞋 商务"), "男鞋")
        self.assertEqual(t2c.guess_category("儿童鞋"), "童鞋")
        self.assertEqual(t2c.guess_category("拖鞋"), "")


class ParseTextTest(unittest.TestCase):
    def test_blocks_split_by_blank_line(self):
        text = ("真皮女鞋春秋新款百搭休闲鞋\n¥129.90\n"
                "https://item.taobao.com/item.htm?id=654321\n"
                "https://img.alicdn.com/imgextra/i1/a.jpg_430x430q90.jpg\n\n"
                "厚底老爹鞋女 网面透气\n到手价 89.00 元\n"
                "https://detail.tmall.com/item.htm?id=998877\n"
                "https://img.alicdn.com/imgextra/i2/b.jpg_200x200.jpg\n")
        records = t2c.parse_text(text)
        self.assertEqual(len(records), 2)
        first = records[0]
        self.assertEqual(first["title"], "真皮女鞋春秋新款百搭休闲鞋")
        self.assertEqual(first["price"], 129.9)
        self.assertEqual(first["image_url"], "https://img.alicdn.com/imgextra/i1/a.jpg")
        self.assertEqual(first["url"], "https://item.taobao.com/item.htm?id=654321")
        self.assertEqual(first["site"], "淘宝")
        self.assertEqual(records[1]["site"], "天猫")

    def test_blocks_split_by_title_without_blank_lines(self):
        text = ("真皮女鞋春秋新款百搭休闲鞋\n¥129.90\nhttps://item.taobao.com/item.htm?id=1\n"
                "https://img.alicdn.com/a.jpg\n"
                "厚底老爹鞋女 网面透气\n¥89\nhttps://item.taobao.com/item.htm?id=2\n"
                "https://img.alicdn.com/b.jpg\n")
        records = t2c.parse_text(text)
        self.assertEqual([r["title"] for r in records],
                         ["真皮女鞋春秋新款百搭休闲鞋", "厚底老爹鞋女 网面透气"])
        self.assertEqual([r["price"] for r in records], [129.9, 89.0])

    def test_pure_image_list_one_record_per_line(self):
        text = ("https://img.alicdn.com/i1/d.jpg\n"
                "https://img.alicdn.com/i2/e.jpg_300x300.jpg\n")
        records = t2c.parse_text(text)
        self.assertEqual(len(records), 2)
        self.assertEqual(records[1]["image_url"], "https://img.alicdn.com/i2/e.jpg")
        self.assertEqual(records[1]["url"], "https://img.alicdn.com/i2/e.jpg")

    def test_tab_table_with_header(self):
        text = ("商品标题\t价格\t主图链接\t商品链接\n"
                "真皮女鞋春秋新款\t129.90\thttps://img.alicdn.com/a.jpg_430x430q90.jpg\t"
                "https://item.taobao.com/item.htm?id=1\n")
        records = t2c.parse_text(text)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["title"], "真皮女鞋春秋新款")
        self.assertEqual(records[0]["price"], 129.9)
        self.assertEqual(records[0]["image_url"], "https://img.alicdn.com/a.jpg")
        self.assertEqual(records[0]["url"], "https://item.taobao.com/item.htm?id=1")

    def test_tab_table_without_header(self):
        text = ("真皮女鞋春秋新款\t129.90\thttps://item.taobao.com/item.htm?id=1\t"
                "https://img.alicdn.com/a.jpg\n")
        records = t2c.parse_text(text)
        self.assertEqual(records[0]["title"], "真皮女鞋春秋新款")
        self.assertEqual(records[0]["price"], 129.9)
        self.assertEqual(records[0]["image_url"], "https://img.alicdn.com/a.jpg")
        self.assertEqual(records[0]["url"], "https://item.taobao.com/item.htm?id=1")

    def test_empty_input(self):
        self.assertEqual(t2c.parse_text(""), [])
        self.assertEqual(t2c.parse_text("   \n\n  "), [])


class FinalizeTest(unittest.TestCase):
    def test_skips_records_without_image(self):
        good, bad, count = t2c._finalize([{"title": "t", "image_url": ""}], "")
        self.assertEqual((good, count), ([], 1))
        self.assertEqual(len(bad), 1)

    def test_placeholder_title_and_url_fallback(self):
        good, _, _ = t2c._finalize([{"title": "", "image_url": "https://img.alicdn.com/a.jpg"}], "")
        self.assertEqual(good[0]["title"], "图片-1")
        self.assertEqual(good[0]["url"], "https://img.alicdn.com/a.jpg")

    def test_explicit_category_wins(self):
        good, _, _ = t2c._finalize(
            [{"title": "真皮女鞋", "image_url": "https://img.alicdn.com/a.jpg"}], "休闲鞋")
        self.assertEqual(good[0]["category"], "休闲鞋")


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="t2c_test_"))
        self.path = self.tmp / "products.csv"

    def run_main(self, argv):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = t2c.main(argv)
        return code, buffer.getvalue()

    def read_rows(self):
        with self.path.open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_preview_does_not_write(self):
        code, output = self.run_main(["--text", "真皮女鞋春秋新款\n¥129.9\nhttps://img.alicdn.com/a.jpg",
                                      "--out", str(self.path)])
        self.assertEqual(code, 0)
        self.assertIn("预览模式", output)
        self.assertFalse(self.path.exists())

    def test_write_then_dedupe(self):
        text = "真皮女鞋春秋新款\n¥129.9\nhttps://img.alicdn.com/a.jpg_430x430q90.jpg"
        code, _ = self.run_main(["--text", text, "--out", str(self.path), "--write"])
        self.assertEqual(code, 0)
        rows = self.read_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["image_url"], "https://img.alicdn.com/a.jpg")
        self.assertEqual(rows[0]["category"], "女鞋")
        self.assertEqual(rows[0]["site"], "淘宝")

        code, output = self.run_main(["--text", text, "--out", str(self.path), "--write"])
        self.assertEqual(code, 0)
        self.assertIn("重复跳过 1 条", output)
        self.assertEqual(len(self.read_rows()), 1)

    def test_write_keeps_single_header(self):
        self.run_main(["--text", "真皮女鞋春秋新款\n¥129.9\nhttps://img.alicdn.com/a.jpg",
                       "--out", str(self.path), "--write"])
        self.run_main(["--text", "男鞋 商务皮鞋\n199\nhttps://img.alicdn.com/b.jpg",
                       "--out", str(self.path), "--write"])
        self.assertEqual(len(self.read_rows()), 2)
        raw = self.path.read_text(encoding="utf-8-sig")
        self.assertEqual(raw.count("category,title,price,image_url,url,shop,site"), 1)

    def test_empty_text_returns_error_code(self):
        code, output = self.run_main(["--text", "   ", "--out", str(self.path)])
        self.assertEqual(code, 1)
        self.assertIn("没解析出内容", output)


if __name__ == "__main__":
    unittest.main()
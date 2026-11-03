# -*- coding: utf-8 -*-
"""部署自检（hotshot/selftest.py）：返回码是部署脚本起不起服务的闸门。

守的是「闸门不能漏」：数据源不通 / key 没配 / 时区是 UTC 时必须返回非 0，
而且一项失败不能把其他项的结果一起吞掉，否则线上才会暴露问题。
"""
import contextlib
import io
import unittest
from datetime import timedelta
from unittest import mock

from hotshot import selftest
from hotshot.sources import NormalizedProduct
from tests.support import TempEnvMixin, add_product


class TimezoneCheckTest(unittest.TestCase):
    def test_utc_fails_with_actionable_hint(self):
        with mock.patch.object(selftest.guard, "utc_offset", return_value=timedelta(0)):
            item = selftest.check_timezone()
        self.assertFalse(item.ok)
        self.assertIn("Asia/Shanghai", item.detail)

    def test_east_eight_passes(self):
        with mock.patch.object(selftest.guard, "utc_offset", return_value=timedelta(hours=8)):
            item = selftest.check_timezone()
        self.assertTrue(item.ok)
        self.assertIn("UTC+8", item.detail)


class DbCheckTest(TempEnvMixin, unittest.TestCase):
    def test_counts_existing_products(self):
        add_product(self.engine, origin_id="p1")
        add_product(self.engine, origin_id="p2")
        item = selftest.check_db()
        self.assertTrue(item.ok)
        self.assertIn("2 件商品", item.detail)

    def test_empty_db_still_passes(self):
        item = selftest.check_db()
        self.assertTrue(item.ok)
        self.assertIn("0 件商品", item.detail)


class SourceCheckTest(unittest.TestCase):
    def _patched(self, status, fetch):
        return (mock.patch.object(selftest.sources, "source_status",
                                  side_effect=lambda name: status[name]),
                mock.patch.object(selftest.sources, "fetch_items", side_effect=fetch))

    def test_live_source_passes_and_unconfigured_is_noted(self):
        item = NormalizedProduct(platform="taobao", origin_id="1", title="女鞋 测试款")
        patch_status, patch_fetch = self._patched(
            {"taobao_union": (True, ""), "jd_union": (False, "未配置 AppKey")},
            lambda *a, **k: [item])
        with patch_status, patch_fetch:
            result = selftest.check_sources()
        self.assertTrue(result.ok)
        self.assertIn("taobao_union 取到 1 条", result.detail)
        self.assertIn("jd_union 未配置（未配置 AppKey）", result.detail)

    def test_fetch_error_fails(self):
        def boom(*a, **k):
            raise RuntimeError("风控/访问频繁")

        patch_status, patch_fetch = self._patched(
            {"taobao_union": (True, ""), "jd_union": (True, "")}, boom)
        with patch_status, patch_fetch:
            result = selftest.check_sources()
        self.assertFalse(result.ok)
        self.assertIn("RuntimeError", result.detail)

    def test_empty_result_fails(self):
        patch_status, patch_fetch = self._patched(
            {"taobao_union": (True, ""), "jd_union": (True, "")}, lambda *a, **k: [])
        with patch_status, patch_fetch:
            result = selftest.check_sources()
        self.assertFalse(result.ok)
        self.assertIn("接口通但没返回结果", result.detail)

    def test_all_unconfigured_fails(self):
        patch_status, patch_fetch = self._patched(
            {"taobao_union": (False, "未配置 AppKey"), "jd_union": (False, "未配置 AppKey")},
            lambda *a, **k: [])
        with patch_status, patch_fetch:
            result = selftest.check_sources()
        self.assertFalse(result.ok)
        self.assertIn("没有任何数据源取到数据", result.detail)


class ModelCheckTest(unittest.TestCase):
    def test_missing_key_fails(self):
        with mock.patch.object(selftest.imagegen, "available", return_value=False), \
             mock.patch.object(selftest.vlm, "available", return_value=True):
            item = selftest.check_deps()
        self.assertFalse(item.ok)
        self.assertIn("生图未配置", item.detail)

    def test_image_call_reports_failure(self):
        failed = selftest.imagegen.GenResult(error="HTTP 402 余额不足")
        with mock.patch.object(selftest.imagegen, "generate", return_value=failed):
            item = selftest.check_image_model()
        self.assertFalse(item.ok)
        self.assertIn("HTTP 402", item.detail)

    def test_image_call_reports_cache_hit(self):
        cached = selftest.imagegen.GenResult(images=[b"x"], cached=True)
        with mock.patch.object(selftest.imagegen, "generate", return_value=cached):
            item = selftest.check_image_model()
        self.assertTrue(item.ok)
        self.assertIn("命中缓存", item.detail)


class RunAndMainTest(unittest.TestCase):
    def test_run_isolates_exception(self):
        def boom():
            raise ValueError("炸了")

        def fine():
            return selftest.Check("好项", True, "没事")

        results = selftest.run([boom, fine])
        self.assertEqual(2, len(results))
        self.assertFalse(results[0].ok)
        self.assertIn("ValueError", results[0].detail)
        self.assertTrue(results[1].ok)

    def _main(self, argv):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = selftest.main(argv)
        return code, out.getvalue()

    def test_main_fails_when_any_check_fails(self):
        with mock.patch.object(selftest, "check_timezone",
                               lambda: selftest.Check("时区", False, "UTC，补 TZ")), \
             mock.patch.object(selftest, "check_deps", lambda: selftest.Check("依赖与模型", True, "")), \
             mock.patch.object(selftest, "check_db", lambda: selftest.Check("数据库", True, "")):
            code, printed = self._main(["--skip-sources"])
        self.assertEqual(1, code)
        self.assertIn("1 项未通过", printed)
        self.assertIn("[✗] 时区", printed)

    def test_main_passes_when_all_green(self):
        with mock.patch.object(selftest, "check_timezone", lambda: selftest.Check("时区", True, "UTC+8")), \
             mock.patch.object(selftest, "check_deps", lambda: selftest.Check("依赖与模型", True, "")), \
             mock.patch.object(selftest, "check_db", lambda: selftest.Check("数据库", True, "")):
            code, printed = self._main(["--skip-sources"])
        self.assertEqual(0, code)
        self.assertIn("全部通过", printed)

    def test_skip_sources_omits_the_probe(self):
        calls = []

        def fake_sources():
            calls.append("sources")
            return selftest.Check("数据源", False, "不该被调用")

        with mock.patch.object(selftest, "check_timezone", lambda: selftest.Check("时区", True, "")), \
             mock.patch.object(selftest, "check_deps", lambda: selftest.Check("依赖与模型", True, "")), \
             mock.patch.object(selftest, "check_db", lambda: selftest.Check("数据库", True, "")), \
             mock.patch.object(selftest, "check_sources", fake_sources):
            code, _ = self._main(["--skip-sources"])
        self.assertEqual(0, code)
        self.assertEqual([], calls)


if __name__ == "__main__":
    unittest.main()

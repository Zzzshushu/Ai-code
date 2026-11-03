# -*- coding: utf-8 -*-
"""登录态导出工具（mini/export_cookies.py）的纯函数：域过滤 / Cookie 头 / 登录态判定。"""
import importlib.util
import unittest
from pathlib import Path

_PATH = Path(__file__).resolve().parent.parent / "mini" / "export_cookies.py"
_spec = importlib.util.spec_from_file_location("export_cookies", _PATH)
export_cookies = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(export_cookies)


class ExportCookiesTest(unittest.TestCase):
    COOKIES = [
        {"name": "pt_key", "value": "AA", "domain": ".jd.com", "path": "/", "expiry": 1},
        {"name": "other", "value": "x", "domain": ".taobao.com"},
        {"name": "pt_pin", "value": "me", "domain": ".jd.com", "path": "/", "secure": True},
        {"name": "", "value": "no-name", "domain": ".jd.com"},
    ]

    def test_filter_keeps_target_domain_and_drops_webdriver_fields(self):
        kept = export_cookies.filter_cookies(self.COOKIES, ".jd.com")
        self.assertEqual([c["name"] for c in kept], ["pt_key", "pt_pin"])
        self.assertNotIn("sameSite", kept[0])
        self.assertTrue(kept[1]["secure"])

    def test_filter_without_domain_keeps_all_named(self):
        kept = export_cookies.filter_cookies(self.COOKIES, "")
        self.assertEqual([c["name"] for c in kept], ["pt_key", "other", "pt_pin"])

    def test_cookie_header(self):
        self.assertEqual(
            export_cookies.cookie_header(export_cookies.filter_cookies(self.COOKIES, ".jd.com")),
            "pt_key=AA; pt_pin=me",
        )
        self.assertEqual(export_cookies.cookie_header([]), "")

    def test_session_names(self):
        kept = export_cookies.filter_cookies(self.COOKIES, ".jd.com")
        self.assertEqual(export_cookies.session_names(kept, "jd"), ["pt_key", "pt_pin"])
        self.assertEqual(export_cookies.session_names(kept, "pdd"), [])

    def test_default_out_path(self):
        path = export_cookies._default_out("jd")
        self.assertEqual(path.name, "jd.json")
        self.assertEqual(path.parent.name, "cookies")


if __name__ == "__main__":
    unittest.main()
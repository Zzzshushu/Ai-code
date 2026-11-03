import unittest

import requests

from hotpress.errors import humanize_exception, platform_error_message
from hotpress.collectors.runner import ScrapyRunError


class HumanizeErrorTest(unittest.TestCase):
    def test_sandbox_network_error(self):
        exc = requests.ConnectionError(
            "Failed to establish a new connection: [WinError 10013] access denied"
        )
        message = humanize_exception(exc, "数据加载")
        self.assertIn("禁止访问外网", message)
        self.assertIn("网络代理", message)

    def test_timeout_error(self):
        message = platform_error_message("github", requests.Timeout("timed out"))
        self.assertIn("GitHub", message)
        self.assertIn("采集失败", message)
        self.assertIn("连接超时", message)

    def test_http_permission_error(self):
        response = requests.Response()
        response.status_code = 403
        exc = requests.HTTPError("forbidden", response=response)
        message = humanize_exception(exc, "文章生成")
        self.assertIn("凭证无效或权限不足", message)

    def test_scrapy_http_status_is_humanized(self):
        message = platform_error_message("zhihu", ScrapyRunError("403 Forbidden", 403))
        self.assertIn("知乎", message)
        self.assertIn("凭证无效或权限不足", message)

    def test_scrapy_timeout_is_humanized(self):
        message = platform_error_message("github", ScrapyRunError("TCPTimedOutError"))
        self.assertIn("连接超时", message)

    def test_existing_friendly_message_is_kept(self):
        original = "出口 IP 1.2.3.4 未加入公众号 IP 白名单，请先在基本配置中添加。"
        self.assertEqual(humanize_exception(RuntimeError(original), "微信连接测试"), original)


if __name__ == "__main__":
    unittest.main()

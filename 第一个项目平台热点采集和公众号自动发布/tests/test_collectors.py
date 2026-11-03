import json
import os
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urlparse

from scrapy.http import TextResponse

from hotpress import COLLECTORS
from hotpress.collectors import runner
from hotpress.collectors.github import GitHubCollector
from hotpress.collectors.runner import ScrapyRunError
from hotpress.collectors.spiders import BilibiliSpider, GitHubSpider
from hotpress.collectors.v2ex import V2exCollector


def _response(payload):
    return TextResponse(
        url="https://example.test/api",
        body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        encoding="utf-8",
    )


class ScrapyRunnerTest(unittest.TestCase):
    def _run_with_items(self, items, returncode=0, stderr=""):
        def fake_run(command, **kwargs):
            output_uri = command[command.index("-O") + 1]
            output_path = Path(unquote(urlparse(output_uri).path.lstrip("/")))
            output_path.write_text(
                "\n".join(json.dumps(item, ensure_ascii=False) for item in items),
                encoding="utf-8",
            )
            return subprocess.CompletedProcess(command, returncode, "", stderr)

        return patch.object(runner.subprocess, "run", side_effect=fake_run)

    def test_run_spider_reads_items_and_passes_limit(self):
        with self._run_with_items([{"id": 1, "title": "测试"}]) as mocked:
            items = runner.run_spider("github", limit=7)

        self.assertEqual(items, [{"id": 1, "title": "测试"}])
        command = mocked.call_args.args[0]
        self.assertIn("scrapy.cmdline", command)
        self.assertIn("limit=7", command)
        env = mocked.call_args.kwargs["env"]
        self.assertEqual(env["SCRAPY_SETTINGS_MODULE"], "hotpress.collectors.scrapy_settings")

    def test_run_spider_raises_on_spider_error_item(self):
        error = {runner.ERROR_KEY: "403 Forbidden", runner.STATUS_KEY: 403}
        with self._run_with_items([error]):
            with self.assertRaises(ScrapyRunError) as ctx:
                runner.run_spider("zhihu", limit=1)

        self.assertEqual(ctx.exception.response.status_code, 403)
        self.assertIn("403", str(ctx.exception))

    def test_run_spider_reports_nonzero_exit(self):
        with self._run_with_items([], returncode=2, stderr="boom"):
            with self.assertRaises(ScrapyRunError) as ctx:
                runner.run_spider("github", limit=1)

        self.assertIn("退出码 2", str(ctx.exception))


class CollectorAdapterTest(unittest.TestCase):
    def test_all_platforms_point_to_their_spider(self):
        expected = {
            "github": "github",
            "v2ex": "v2ex",
            "bilibili": "bilibili",
            "zhihu": "zhihu",
        }
        self.assertEqual(
            {name: cls.spider_name for name, cls in COLLECTORS.items()},
            expected,
        )

    def test_collect_passes_configured_limit_to_runner(self):
        with patch("hotpress.collectors.base.run_spider", return_value=[]) as mocked:
            GitHubCollector(limit=3).collect()

        mocked.assert_called_once_with("github", limit=3)

    def test_github_parse_caps_items(self):
        spider = GitHubSpider(limit=1)
        items = list(spider.parse(_response({"items": [{"id": 1}, {"id": 2}]})))

        self.assertEqual(items, [{"id": 1}])

    def test_invalid_json_returns_error_item(self):
        response = TextResponse(
            url="https://example.test/api",
            body=b"not json",
            encoding="utf-8",
        )
        items = list(GitHubSpider(limit=1).parse(response))

        self.assertIn(runner.ERROR_KEY, items[0])

    def test_bilibili_combines_popular_and_hot_search(self):
        spider = BilibiliSpider(limit=2)
        popular = _response({"data": {"list": [{"bvid": "BV1"}]}})
        requests = list(spider.parse_popular(popular))
        self.assertEqual(len(requests), 1)

        hot = _response({"data": {"trending": {"list": [{"keyword": "AI"}]}}})
        items = list(spider.parse_hot_search(hot))
        self.assertEqual(items[0].get("bvid"), "BV1")
        self.assertEqual(items[1], {"keyword": "AI"})


class ScrapyEndToEndTest(unittest.TestCase):
    def test_v2ex_spider_runs_in_scrapy_subprocess(self):
        payload = [
            {"id": 1, "title": "本地测试一"},
            {"id": 2, "title": "本地测试二"},
        ]

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/hot.json"
            with patch.dict(os.environ, {"V2EX_API_URL": url}):
                items = V2exCollector(limit=2).collect()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual([item["id"] for item in items], [1, 2])

    def test_scrapy_http_error_preserves_status(self):
        class ForbiddenHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b"forbidden"
                self.send_response(403)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), ForbiddenHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/hot.json"
            with patch.dict(os.environ, {"V2EX_API_URL": url}):
                with self.assertRaises(ScrapyRunError) as ctx:
                    V2exCollector(limit=1).collect()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        self.assertEqual(ctx.exception.response.status_code, 403)


if __name__ == "__main__":
    unittest.main()

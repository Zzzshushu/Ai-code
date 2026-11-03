# -*- coding: utf-8 -*-
"""通用爬虫模块：伪装 / Cookie / 代理池 / 限速 / 重试 / 风控识别 / robots 校验。

全部用例离线跑：HTTP 会话用假对象注入，不产生真实网络请求。
"""
import os
import time
import unittest
from unittest import mock

import requests

from hotshot import crawler, net


class _FakeResponse:
    def __init__(self, status_code=200, text="", headers=None, url="https://site.test/list"):
        self.status_code = status_code
        self.text = text
        self.content = text.encode("utf-8")
        self.headers = headers or {}
        self.url = url
        self.encoding = "utf-8"


class _FakeSession:
    """按队列返回响应或抛异常，并记录调用参数。"""

    def __init__(self, queue):
        self.queue = list(queue)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append(dict(kwargs, method=method, url=url))
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class _DenyParser:
    """假 robots 解析器：一律禁止。"""

    def can_fetch(self, user_agent, url):
        return False


class CrawlerTestCase(unittest.TestCase):
    def setUp(self):
        self._saved_env = dict(os.environ)
        for key in [k for k in os.environ if k.startswith(("CRAWLER_", "SELENIUM_"))]:
            os.environ.pop(key, None)
        self.addCleanup(self._restore)
        crawler._robots_cache.clear()
        crawler._blocks.clear()
        crawler._cookie_cache = None
        crawler.refresh_pool()

    def _restore(self):
        os.environ.clear()
        os.environ.update(self._saved_env)
        crawler._robots_cache.clear()
        crawler._blocks.clear()
        crawler._cookie_cache = None
        crawler.refresh_pool()

    def _fetch(self, session, url="https://site.test/list", **kwargs):
        kwargs.setdefault("min_interval", 0.0)
        kwargs.setdefault("jitter", 0.0)
        kwargs.setdefault("respect_robots", False)
        kwargs.setdefault("retries", 0)
        return crawler.fetch(url, session=session, **kwargs)


class HeaderTest(CrawlerTestCase):
    def test_default_ua_comes_from_pool(self):
        self.assertIn(crawler.build_headers()["User-Agent"], crawler.UA_POOL)

    def test_ua_override_and_referer(self):
        headers = crawler.build_headers(referer="https://ref.test/a", user_agent="UA-X",
                                        extra={"Accept": "text/plain", "X-Extra": "1"})
        self.assertEqual(headers["User-Agent"], "UA-X")
        self.assertEqual(headers["Referer"], "https://ref.test/a")
        self.assertEqual(headers["Accept"], "text/plain")
        self.assertEqual(headers["X-Extra"], "1")

    def test_no_referer_by_default(self):
        self.assertNotIn("Referer", crawler.build_headers())

    def test_env_can_fix_ua(self):
        with mock.patch.dict(os.environ, {"CRAWLER_UA": "固定UA"}):
            self.assertEqual(crawler.random_user_agent(), "固定UA")
            self.assertEqual(crawler.build_headers()["User-Agent"], "固定UA")

    def test_selenium_ua_alias(self):
        with mock.patch.dict(os.environ, {"SELENIUM_UA": "旧配置UA"}):
            self.assertEqual(crawler.random_user_agent(), "旧配置UA")


class CookieTest(CrawlerTestCase):
    def test_parse_string_form(self):
        self.assertEqual(crawler.parse_cookie_items("a=1; b=2", ".jd.com"),
                         [{"name": "a", "value": "1", "domain": ".jd.com"},
                          {"name": "b", "value": "2", "domain": ".jd.com"}])

    def test_parse_json_object_and_array(self):
        self.assertEqual(
            crawler._cookie_records('{"pt_key": "k", "pt_pin": "p"}'),
            [("pt_key", "k"), ("pt_pin", "p")],
        )
        self.assertEqual(
            crawler._cookie_records('[{"name": "pt_key", "value": "k"}]'),
            [("pt_key", "k")],
        )

    def test_parse_cookie_dicts_keeps_extra_fields(self):
        items = crawler.parse_cookie_dicts(
            '[{"name": "pt_key", "value": "k", "path": "/", "secure": true}]', ".jd.com")
        self.assertEqual(items[0]["path"], "/")
        self.assertTrue(items[0]["secure"])
        self.assertEqual(items[0]["domain"], ".jd.com")

    def test_cookie_pairs_from_env(self):
        with mock.patch.dict(os.environ, {"CRAWLER_COOKIES": "a=1; b=2"}):
            self.assertEqual(crawler.cookie_pairs(refresh=True), {"a": "1", "b": "2"})

    def test_bad_json_is_skipped(self):
        self.assertEqual(crawler.parse_cookie_items("[not json"), [])


class ProxyPoolTest(CrawlerTestCase):
    def test_rotation_and_normalize(self):
        pool = crawler.ProxyPool(["1.1.1.1:80", "socks5://2.2.2.2:1080"])
        self.assertEqual(len(pool), 2)
        seen = {pool.next(), pool.next()}
        self.assertEqual(seen, {"http://1.1.1.1:80", "socks5://2.2.2.2:1080"})

    def test_failed_proxy_skipped_then_reset(self):
        pool = crawler.ProxyPool(["1.1.1.1:80", "2.2.2.2:80"])
        first = pool.next()
        pool.report_failure(first)
        self.assertNotEqual(pool.next(), first)
        # 全部失败后自动重置，避免永久不可用
        pool.report_failure(pool.entries[0])
        pool.report_failure(pool.entries[1])
        self.assertEqual(pool.alive, 0)
        self.assertIsNotNone(pool.next())
        self.assertEqual(pool.alive, 2)

    def test_empty_pool_returns_none(self):
        self.assertIsNone(crawler.ProxyPool([]).next())
        self.assertIsNone(crawler.pool().next())

    def test_from_env_list_and_file(self):
        with mock.patch.dict(os.environ, {"CRAWLER_PROXY_LIST": "1.1.1.1:1,\n2.2.2.2:2"}):
            self.assertEqual(sorted(crawler.env_proxy_entries()),
                             ["1.1.1.1:1", "2.2.2.2:2"])

    def test_selenium_proxy_fallback(self):
        with mock.patch.dict(os.environ, {"SELENIUM_PROXY": "3.3.3.3:3"}):
            self.assertEqual(crawler.env_proxy_entries(), ["3.3.3.3:3"])


class RateLimitTest(CrawlerTestCase):
    def test_same_host_is_spaced(self):
        limiter = crawler.RateLimiter()
        limiter.wait("a.test", 0.15, 0.0)
        start = time.monotonic()
        limiter.wait("a.test", 0.15, 0.0)
        self.assertGreaterEqual(time.monotonic() - start, 0.12)

    def test_different_host_not_blocked(self):
        limiter = crawler.RateLimiter()
        limiter.wait("a.test", 0.5, 0.0)
        start = time.monotonic()
        limiter.wait("b.test", 0.5, 0.0)
        self.assertLess(time.monotonic() - start, 0.2)


class RobotsTest(CrawlerTestCase):
    def test_denied_is_cached(self):
        calls = []

        def loader(host, scheme="https"):
            calls.append(host)
            return _DenyParser()

        with mock.patch.object(crawler, "_load_robots", loader):
            self.assertFalse(crawler.robots_allowed("https://x.test/a", "ua"))
            self.assertFalse(crawler.robots_allowed("https://x.test/b", "ua"))
        self.assertEqual(calls, ["x.test"])

    def test_static_asset_skips_robots(self):
        self.assertTrue(crawler.is_static_asset("https://cdn.test/a.jpg?x=1"))
        self.assertTrue(crawler.is_static_asset("https://cdn.test/a.webp"))
        self.assertFalse(crawler.is_static_asset("https://cdn.test/list"))
        self.assertFalse(crawler.is_static_asset("https://cdn.test/detail.html"))
        with mock.patch.object(crawler, "_load_robots",
                              lambda host, scheme="https": _DenyParser()):
            self.assertFalse(crawler.robots_allowed("https://cdn.test/list"))
            # 图片直链不做 robots 校验，公开大图仍可下载
            self.assertTrue(crawler.robots_allowed("https://cdn.test/a.jpg"))

    def test_fetch_image_not_blocked_by_cdn_robots(self):
        session = _FakeSession([_FakeResponse(200, "img", url="https://cdn.test/a.jpg")])
        with mock.patch.object(crawler, "_load_robots",
                              lambda host, scheme="https": _DenyParser()):
            resp = crawler.fetch("https://cdn.test/a.jpg", session=session,
                                 min_interval=0.0, jitter=0.0, retries=0)
        self.assertEqual(resp.status_code, 200)

    def test_fetch_raises_when_robots_denied(self):
        session = _FakeSession([_FakeResponse()])
        with mock.patch.object(crawler, "robots_allowed", lambda url, ua=None: False):
            with self.assertRaises(crawler.CrawlRobotsDenied):
                crawler.fetch("https://x.test/a", session=session)
        self.assertEqual(session.calls, [])


class FetchTest(CrawlerTestCase):
    def test_ok_response(self):
        session = _FakeSession([_FakeResponse(200, "<html>商品</html>")])
        resp = self._fetch(session)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("商品", resp.text)

    def test_block_page_raises_blocked(self):
        session = _FakeSession([_FakeResponse(200, "您的访问过于频繁，请稍后再试")])
        with mock.patch.object(crawler, "_sleep_backoff", lambda *a, **k: None):
            with self.assertRaises(crawler.CrawlBlocked) as ctx:
                self._fetch(session)
        self.assertIn("访问过于频繁", ctx.exception.reason)
        self.assertTrue(crawler.crawl_status()["recent_blocks"])

    def test_403_and_429_are_blocked(self):
        for status in (403, 429):
            with self.subTest(status=status):
                crawler._blocks.clear()
                session = _FakeSession([_FakeResponse(status, "")])
                with mock.patch.object(crawler, "_sleep_backoff", lambda *a, **k: None):
                    with self.assertRaises(crawler.CrawlBlocked):
                        self._fetch(session)

    def test_retry_after_is_honoured(self):
        slept = []
        session = _FakeSession([
            _FakeResponse(429, "", headers={"Retry-After": "3"}),
            _FakeResponse(200, "<html>ok</html>"),
        ])
        with mock.patch.object(crawler.time, "sleep", lambda s: slept.append(s)), \
                mock.patch.object(crawler.random, "uniform", lambda a, b: 0.0):
            resp = self._fetch(session, retries=1)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(3.0, slept)

    def test_server_error_retries_then_succeeds(self):
        session = _FakeSession([_FakeResponse(503, ""), _FakeResponse(200, "ok")])
        with mock.patch.object(crawler, "_sleep_backoff", lambda *a, **k: None):
            resp = self._fetch(session, retries=1)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(session.calls), 2)

    def test_client_error_raises_http_error(self):
        session = _FakeSession([_FakeResponse(404, "not found")])
        with self.assertRaises(crawler.CrawlHttpError) as ctx:
            self._fetch(session)
        self.assertEqual(ctx.exception.status_code, 404)

    def test_network_error_is_classified(self):
        session = _FakeSession([requests.ConnectionError("boom")])
        with mock.patch.object(crawler, "_sleep_backoff", lambda *a, **k: None):
            with self.assertRaises(crawler.CrawlNetworkError):
                self._fetch(session)

    def test_allow_block_returns_raw_page(self):
        session = _FakeSession([_FakeResponse(403, "风控页")])
        resp = self._fetch(session, allow_block=True)
        self.assertEqual(resp.status_code, 403)

    def test_proxy_from_pool_is_used_and_reported(self):
        os.environ["CRAWLER_PROXY_LIST"] = "5.5.5.5:80"
        crawler.refresh_pool()
        session = _FakeSession([_FakeResponse(200, "ok")])
        self._fetch(session)
        self.assertEqual(session.calls[0]["proxies"],
                         {"http": "http://5.5.5.5:80", "https": "http://5.5.5.5:80"})

    def test_min_interval_is_applied(self):
        session = _FakeSession([_FakeResponse(200, "ok"), _FakeResponse(200, "ok")])
        start = time.monotonic()
        crawler.fetch("https://slow.test/a", session=session, min_interval=0.12,
                      jitter=0.0, respect_robots=False, retries=0)
        crawler.fetch("https://slow.test/b", session=session, min_interval=0.12,
                      jitter=0.0, respect_robots=False, retries=0)
        self.assertGreaterEqual(time.monotonic() - start, 0.1)

    def test_json_and_bytes_helpers(self):
        self.assertEqual(crawler.CrawlResponse("u", 200, b'{"a": 1}').json(), {"a": 1})
        self.assertEqual(crawler.CrawlResponse("u", 200, b"abc").content, b"abc")


class StatusTest(CrawlerTestCase):
    def test_status_shape(self):
        status = crawler.crawl_status()
        for key in ("user_agents", "proxies", "proxies_configured", "cookies",
                    "min_interval", "jitter", "retries", "respect_robots", "recent_blocks"):
            self.assertIn(key, status)
        self.assertEqual(status["proxies_configured"], 0)

    def test_status_reflects_env(self):
        with mock.patch.dict(os.environ, {"CRAWLER_MIN_INTERVAL": "5", "CRAWLER_ROBOTS": "0"}):
            status = crawler.crawl_status()
            self.assertEqual(status["min_interval"], 5.0)
            self.assertFalse(status["respect_robots"])


class NetCompatTest(CrawlerTestCase):
    def test_net_get_delegates(self):
        self.assertEqual(net.UA, crawler.DEFAULT_UA)
        self.assertEqual(net.MIN_INTERVAL_SEC, crawler.MIN_INTERVAL_SEC)


class RegistryTest(unittest.TestCase):
    def test_registry_is_trimmed_to_two_union_sources(self):
        """2026-10-10 按需求收窄：只保留京东联盟 / 淘宝客（苏宁、当当、多多、selenium、csv 都已下架）。"""
        from hotshot import sources

        self.assertEqual(set(sources.REGISTRY), {"jd_union", "taobao_union"})
        for gone in ("suning", "dangdang", "pdd_union", "selenium", "csv"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, sources.REGISTRY)
                with self.assertRaises(KeyError):
                    sources.get_source(gone)

    def test_registry_status_rows_lists_remaining(self):
        from hotshot import sources

        rows = {row["name"]: row for row in sources.registry_status()}
        self.assertEqual(set(rows), {"jd_union", "taobao_union"})
        for name in rows:
            self.assertIn("available", rows[name])
            self.assertIn("reason", rows[name])

    def test_no_module_defaults_to_a_retired_source(self):
        """苏宁下线后：所有 source 默认值都必须收敛到 sources.DEFAULT_SOURCE。"""
        import inspect

        from hotshot import api, pipeline, scheduler, settings_store, snapshot, sources

        self.assertEqual(sources.DEFAULT_SOURCE, "taobao_union")
        self.assertNotIn("suning", sources.REGISTRY)
        targets = [pipeline.run, snapshot.capture]
        from hotshot.agents.supervisor import run_agents

        targets.append(run_agents)
        try:
            from hotshot import graph
        except ImportError:
            graph = None      # LangGraph 是可选依赖，装不上就跳过这条路径
        else:
            targets.append(graph.run_graph)
        for func in targets:
            with self.subTest(func=func.__qualname__):
                self.assertEqual(inspect.signature(func).parameters["source"].default,
                                 sources.DEFAULT_SOURCE)
        self.assertEqual(scheduler.DEFAULT_SNAPSHOT_JOB["params"]["source"],
                         sources.DEFAULT_SOURCE)
        self.assertEqual(settings_store.DEFAULT_KEYS["default_source"][1],
                         sources.DEFAULT_SOURCE)
        for model in (api.RunRequest, api.ElementPipelineRequest):
            with self.subTest(model=model.__name__):
                self.assertEqual(model.model_fields["source"].default, sources.DEFAULT_SOURCE)

    def test_taobao_pdd_are_denied_by_robots(self):
        from hotshot.sources import selenium_source

        for site in ("taobao", "pdd"):
            with self.subTest(site=site), mock.patch.dict(os.environ, {"SELENIUM_SITE": site}):
                ok, reason = selenium_source.available()
                self.assertFalse(ok)
                self.assertIn("robots", reason)


class SuningParseTest(unittest.TestCase):
    def test_full_image_strips_thumbnail_suffix(self):
        from hotshot.sources import suning_source as suning

        self.assertEqual(
            suning._full_img("//img.suning.cn/uimg1/b2c/a.jpg_400w_400h_4e"),
            "https://img.suning.cn/uimg1/b2c/a.jpg",
        )
        self.assertEqual(
            suning._full_img("//img.suning.cn/uimg1/b2c/a.jpg_400w_400h_4e.jpg"),
            "https://img.suning.cn/uimg1/b2c/a.jpg",
        )

    def test_parse_block(self):
        from hotshot.sources import suning_source as suning

        html = ('<div class="product-box"><img alt="测试商品" '
                'src="//img.suning.cn/uimg1/b2c/a.jpg_400w_400h_4e"></div>')
        parsed = suning._parse_block(html)
        self.assertEqual(parsed["title"], "测试商品")
        self.assertEqual(parsed["image_url"], "https://img.suning.cn/uimg1/b2c/a.jpg")

    def test_available_is_true(self):
        from hotshot.sources import suning_source as suning

        self.assertEqual(suning.available(), (True, ""))


if __name__ == "__main__":
    unittest.main()

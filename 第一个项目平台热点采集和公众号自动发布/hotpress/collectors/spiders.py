"""四个平台的 Scrapy Spider；只负责拉取原始 JSON，标准化仍由 normalize.py 完成。"""
from urllib.parse import urlencode

import scrapy

from hotpress.collectors.runner import ERROR_KEY, STATUS_KEY
from hotpress.config import settings


class HotPressSpider(scrapy.Spider):
    """统一参数、错误回传和 JSON 解析逻辑。"""

    is_official = True

    def __init__(self, limit=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.limit = int(limit) if limit not in (None, "") else settings.default_limit

    def error_item(self, exc, response=None):
        status = getattr(response, "status", None)
        if status is None:
            status = getattr(getattr(exc, "response", None), "status", None)
        message = str(exc) or exc.__class__.__name__
        return {ERROR_KEY: message, STATUS_KEY: status}

    def errback(self, failure):
        yield self.error_item(failure.value, getattr(failure.value, "response", None))

    async def start(self):
        """Scrapy 2.13+ 入口；旧版仍通过 start_requests 启动。"""
        for request in self.start_requests():
            yield request

    def load_json(self, response):
        try:
            return response.json(), None
        except Exception as exc:  # noqa: BLE001 - 原始响应异常需回传给运行器
            return None, exc


class GitHubSpider(HotPressSpider):
    name = "github"

    def start_requests(self):
        params = {
            "q": "language:python created:>2025-08-01",
            "sort": "stars",
            "order": "desc",
            "per_page": self.limit,
        }
        headers = {"Accept": "application/vnd.github+json"}
        if settings.github_token:
            headers["Authorization"] = f"Bearer {settings.github_token}"
        yield scrapy.Request(
            "https://api.github.com/search/repositories?" + urlencode(params),
            headers=headers,
            callback=self.parse,
            errback=self.errback,
        )

    def parse(self, response):
        data, exc = self.load_json(response)
        if exc:
            yield self.error_item(exc, response)
            return
        for item in (data.get("items") or [])[: self.limit]:
            yield item


class V2exSpider(HotPressSpider):
    name = "v2ex"

    def start_requests(self):
        yield scrapy.Request(
            settings.v2ex_api_url,
            callback=self.parse,
            errback=self.errback,
        )

    def parse(self, response):
        data, exc = self.load_json(response)
        if exc:
            yield self.error_item(exc, response)
            return
        for item in (data or [])[: self.limit]:
            yield item


class BilibiliSpider(HotPressSpider):
    name = "bilibili"
    is_official = False
    custom_settings = {
        "DOWNLOAD_DELAY": settings.min_interval_sec,
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._popular_items = []

    @property
    def headers(self):
        return {
            "Accept": "application/json",
            "Referer": "https://www.bilibili.com/",
        }

    def start_requests(self):
        params = urlencode({"ps": self.limit, "pn": 1})
        yield scrapy.Request(
            "https://api.bilibili.com/x/web-interface/popular?" + params,
            headers=self.headers,
            callback=self.parse_popular,
            errback=self.errback,
        )

    def parse_popular(self, response):
        data, exc = self.load_json(response)
        if exc:
            yield self.error_item(exc, response)
            return
        self._popular_items = (data.get("data") or {}).get("list") or []
        params = urlencode({"limit": self.limit})
        yield scrapy.Request(
            "https://api.bilibili.com/x/web-interface/search/square?" + params,
            headers=self.headers,
            callback=self.parse_hot_search,
            errback=self.errback,
        )

    def parse_hot_search(self, response):
        data, exc = self.load_json(response)
        if exc:
            yield self.error_item(exc, response)
            return
        hot_items = ((data.get("data") or {}).get("trending") or {}).get("list") or []
        for item in self._popular_items + hot_items:
            yield item


class ZhihuSpider(HotPressSpider):
    name = "zhihu"
    is_official = False
    custom_settings = {
        "DOWNLOAD_DELAY": settings.min_interval_sec,
    }

    def start_requests(self):
        yield scrapy.Request(
            "https://api.zhihu.com/topstory/hot-list?limit=%d" % self.limit,
            headers={
                "Accept": "application/json",
                "Referer": "https://www.zhihu.com/",
            },
            callback=self.parse,
            errback=self.errback,
        )

    def parse(self, response):
        data, exc = self.load_json(response)
        if exc:
            yield self.error_item(exc, response)
            return
        for item in (data.get("data") or [])[: self.limit]:
            yield item

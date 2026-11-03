"""Scrapy 运行配置：超时、重试、并发与代理统一由 HotPress 配置驱动。"""
import scrapy

from hotpress.collectors.base import UA
from hotpress.config import settings


BOT_NAME = "hotpress"
SPIDER_MODULES = ["hotpress.collectors.spiders"]
NEWSPIDER_MODULE = "hotpress.collectors.spiders"

USER_AGENT = UA
DEFAULT_REQUEST_HEADERS = {"Accept": "application/json"}
ROBOTSTXT_OBEY = False

CONCURRENT_REQUESTS = 1
CONCURRENT_REQUESTS_PER_DOMAIN = 1
DOWNLOAD_DELAY = 0
DOWNLOAD_DELAY_JITTER = 0
AUTOTHROTTLE_ENABLED = False
DOWNLOAD_TIMEOUT = settings.timeout

_scrapy_version = tuple(int(part) for part in scrapy.__version__.split(".")[:2])
if _scrapy_version < (2, 13):
    RANDOMIZE_DOWNLOAD_DELAY = False

RETRY_ENABLED = True
RETRY_TIMES = settings.retries
RETRY_HTTP_CODES = [408, 429, 500, 502, 503, 504, 522, 524]

COOKIES_ENABLED = True
HTTPPROXY_ENABLED = bool(settings.collector_proxy)
TELNETCONSOLE_ENABLED = False
EXTENSIONS = {
    "scrapy.extensions.remote_control.RemoteControl": None,
}
LOG_LEVEL = "ERROR"
FEED_EXPORT_ENCODING = "utf-8"

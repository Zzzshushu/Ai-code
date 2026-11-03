"""采集器统一入口：平台适配器委托 Scrapy 运行器执行。"""
import logging

from hotpress.collectors.runner import run_spider
from hotpress.config import settings


logger = logging.getLogger("hotpress.collector")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36 HotPress/0.1")


class BaseCollector:
    """平台采集器基类；每个平台只声明对应的 Scrapy Spider 名称。"""

    platform = ""
    spider_name = ""

    def __init__(self, limit: int | None = None):
        self.limit = limit

    def collect(self, limit: int | None = None):
        effective_limit = limit if limit is not None else self.limit
        if effective_limit is None:
            effective_limit = settings.default_limit
        try:
            return run_spider(self.spider_name, limit=effective_limit)
        except Exception:
            logger.exception("[%s] Scrapy 采集失败", self.platform)
            raise

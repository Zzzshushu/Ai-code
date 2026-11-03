"""HTTP 基础能力：转发到通用爬虫模块 hotshot.crawler。

历史用途：图片下载（imageops）与当当榜单源（dangdang）的简单 GET。
保留 `net.get` 旧签名（返回带 .content / .text / .encoding 的响应对象），
行为对齐方案 3.2：伪装 UA、按域名低频限速、失败重试。

需要更完整的能力（代理 IP 池、Cookie 注入、风控识别、robots 校验、错误分类）时
直接用 `hotshot.crawler.fetch`。
"""
from hotshot.crawler import DEFAULT_UA, MIN_INTERVAL_SEC, get

UA = DEFAULT_UA

__all__ = ["UA", "DEFAULT_UA", "MIN_INTERVAL_SEC", "get"]

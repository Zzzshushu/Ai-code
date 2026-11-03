# -*- coding: utf-8 -*-
"""通用爬虫模块：反爬对抗 + 合规约束的统一请求层。

对齐方案第 3.2 节（合规硬约束）与第 6 节（采集模块）。把与平台无关的能力集中在这里，
数据源只负责解析页面，不再各自造轮子：

    伪装 User-Agent  内置真实浏览器 UA 池随机轮换（CRAWLER_UA / SELENIUM_UA 可固定）
    Cookie           CRAWLER_COOKIES / CRAWLER_COOKIE_FILE（"k=v; k=v" 或 JSON），兼容 SELENIUM_*
    代理 IP 池       CRAWLER_PROXY / CRAWLER_PROXY_LIST / CRAWLER_PROXY_FILE，失败自动换 IP
    限速             按域名独立最小间隔 + 随机抖动，模拟人工节奏而不是固定节拍
    重试             指数退避；429/503 先按 Retry-After 等待再试
    错误分类         CrawlNetworkError / CrawlHttpError / CrawlBlocked / CrawlRobotsDenied
    风控识别         响应命中「访问频繁 / 安全验证 / 验证码」等特征时判为被拦截，
                     抛 CrawlBlocked，管线据此自动暂停该数据源并写 risk 告警
    robots.txt       默认校验并按域名缓存；站点未声明规则时按可访问处理（与苏宁一致）；
                     图片等静态直链跳过校验（CDN 的 robots.txt 常返回 403，会把公开大图误挡）

合规红线（不做）：
- 不绕过验证码 / 滑块，命中风控即失败返回并给人工处理建议；
- 不伪造防盗链 Referer（只在调用方显式传入时使用）；
- 登录态 Cookie 只由使用者主动提供，不做撞库、不做签名破解。

用法::

    from hotshot.crawler import fetch, fetch_json, CrawlBlocked

    resp = fetch("https://example.com/list", referer="https://example.com/")
    html = resp.text

    try:
        data = fetch_json("https://example.com/api")
    except CrawlBlocked as exc:
        print("被风控：", exc.reason)
"""
import json
import logging
import random
import re
import threading
import time
import urllib.parse
from collections import deque
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib import robotparser

import requests

from hotshot.config import get as env_get

logger = logging.getLogger("hotshot.crawler")

# ---------------------------------------------------------------- 默认策略

# 真实浏览器 UA 池：默认随机轮换，避免固定 UA 被指纹识别
UA_POOL = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
)
DEFAULT_UA = UA_POOL[0]

MIN_INTERVAL_SEC = 2.0        # 同域名两次请求的最小间隔（方案 3.2：非官方源低频）
DEFAULT_JITTER_SEC = 0.8      # 间隔抖动，避免固定节拍
DEFAULT_TIMEOUT_SEC = 25.0
DEFAULT_RETRIES = 2

# 命中这些特征说明拿到的不是商品页，而是风控/验证页
_BLOCK_MARKERS = (
    "访问频繁", "访问过于频繁", "操作频繁", "请求过于频繁", "系统繁忙", "请稍后再试",
    "安全验证", "滑动验证", "请输入验证码", "验证码校验", "人机验证", "安全检测",
    "captcha", "risk.jd.com", "verify.jd.com", "wpass",
)

# 静态资源直链（图片等）：不做 robots 校验
# 方案 6.3 只要求「按公开给出的 URL 正常 UA 下载、不绕过防盗链」，
# 而图片 CDN 的 robots.txt 常返回 401/403（按规范等于全站禁止），
# 会把这些公开直链一并挡掉；页面请求仍严格校验 robots.txt。
_STATIC_ASSET_RE = re.compile(
    r"\.(?:jpe?g|png|webp|gif|bmp|avif|svg|ico|css|js)$", re.I)

_blocks: deque = deque(maxlen=10)


# ---------------------------------------------------------------- 错误分类

class CrawlError(RuntimeError):
    """爬虫层错误基类。"""


class CrawlNetworkError(CrawlError):
    """连接 / 超时 / DNS 等网络层失败。"""


class CrawlHttpError(CrawlError):
    """非风控类 HTTP 错误（4xx/5xx）。"""

    def __init__(self, status_code: int, url: str, retry_after: float | None = None):
        super().__init__(f"HTTP {status_code}：{url}")
        self.status_code = status_code
        self.url = url
        self.retry_after = retry_after


class CrawlBlocked(CrawlError):
    """命中站点风控（403/429/验证页），与普通 HTTP 错误区分开。"""

    def __init__(self, url: str, reason: str, status_code: int | None = None):
        super().__init__(f"{reason}（{url}）")
        self.url = url
        self.reason = reason
        self.status_code = status_code


class CrawlRobotsDenied(CrawlError):
    """robots.txt 明确禁止采集该地址。"""

    def __init__(self, url: str):
        super().__init__(
            f"robots.txt 禁止采集 {url}；如已获站点授权，请显式传 respect_robots=False"
        )
        self.url = url


# ---------------------------------------------------------------- 配置读取

def _env(*names: str, default: str = "") -> str:
    """按顺序取第一个非空环境变量，便于 CRAWLER_* 与旧 SELENIUM_* 兼容。"""
    for name in names:
        value = (env_get(name) or "").strip()
        if value:
            return value
    return default


def _env_flag(names: tuple, default: bool) -> bool:
    value = _env(*names, default="").lower()
    if not value:
        return default
    return value not in ("0", "false", "no", "off")


def default_min_interval() -> float:
    try:
        return max(0.0, float(_env("CRAWLER_MIN_INTERVAL", default=str(MIN_INTERVAL_SEC))))
    except ValueError:
        return MIN_INTERVAL_SEC


def default_jitter() -> float:
    try:
        return max(0.0, float(_env("CRAWLER_JITTER", default=str(DEFAULT_JITTER_SEC))))
    except ValueError:
        return DEFAULT_JITTER_SEC


def default_timeout() -> float:
    try:
        return max(1.0, float(_env("CRAWLER_TIMEOUT", default=str(DEFAULT_TIMEOUT_SEC))))
    except ValueError:
        return DEFAULT_TIMEOUT_SEC


def default_retries() -> int:
    try:
        return max(0, int(_env("CRAWLER_RETRIES", default=str(DEFAULT_RETRIES))))
    except ValueError:
        return DEFAULT_RETRIES


def default_respect_robots() -> bool:
    return _env_flag(("CRAWLER_ROBOTS",), True)


def random_user_agent() -> str:
    """UA 池随机取一个；CRAWLER_UA / SELENIUM_UA 配置后固定使用。"""
    configured = _env("CRAWLER_UA", "SELENIUM_UA")
    return configured or random.choice(UA_POOL)


def build_headers(referer: str | None = None, extra: dict | None = None,
                  user_agent: str | None = None) -> dict:
    """构造接近真实浏览器的请求头；Referer 只在显式传入时才带（不伪造防盗链）。"""
    headers = {
        "User-Agent": user_agent or random_user_agent(),
        "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                   "image/avif,image/webp,*/*;q=0.8"),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Connection": "keep-alive",
    }
    if referer:
        headers["Referer"] = referer
    if extra:
        headers.update({key: value for key, value in extra.items() if value})
    return headers


# ---------------------------------------------------------------- Cookie

_cookie_cache: dict[str, str] | None = None


def cookie_raw() -> str:
    """Cookie 原始串：优先文件，其次环境变量；兼容 SELENIUM_* 旧配置。"""
    path = _env("CRAWLER_COOKIE_FILE", "SELENIUM_COOKIE_FILE")
    if path:
        file_path = Path(path)
        if file_path.exists():
            return file_path.read_text(encoding="utf-8")
        logger.warning("Cookie 文件不存在：%s", file_path)
    return _env("CRAWLER_COOKIES", "SELENIUM_COOKIES")


def _cookie_records(raw: str) -> list[tuple[str, str]]:
    """把 Cookie 解析成 [(name, value)]：支持 JSON 数组 / JSON 对象 / "k=v; k=v"。"""
    if not raw or not raw.strip():
        return []
    raw = raw.strip()
    if raw.startswith(("[", "{")):
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            logger.warning("Cookie 不是合法 JSON，已跳过")
            return []
        if isinstance(data, list):
            return [
                (str(item["name"]), str(item.get("value", "")))
                for item in data
                if isinstance(item, dict) and item.get("name")
            ]
        if isinstance(data, dict):
            return [
                (str(key), str(value))
                for key, value in data.items()
                if not isinstance(value, (dict, list))
            ]
        logger.warning("Cookie JSON 结构无法识别，已跳过")
        return []
    pairs: list[tuple[str, str]] = []
    for part in re.split(r"[;\n]", raw):
        part = part.strip()
        if "=" in part:
            key, value = part.split("=", 1)
            if key.strip():
                pairs.append((key.strip(), value.strip()))
    return pairs


def cookie_pairs(refresh: bool = False) -> dict[str, str]:
    """requests 可用的 {name: value}；结果缓存，refresh=True 重新读取。"""
    global _cookie_cache
    if _cookie_cache is None or refresh:
        _cookie_cache = dict(_cookie_records(cookie_raw()))
    return dict(_cookie_cache)


def parse_cookie_items(raw: str | None, domain: str | None = None) -> list[dict]:
    """Selenium add_cookie 用的字典列表（可挂 domain）。"""
    items = []
    for name, value in _cookie_records(raw or ""):
        item = {"name": name, "value": value}
        if domain:
            item["domain"] = domain
        items.append(item)
    return items


def parse_cookie_dicts(raw: str | None, domain: str | None = None) -> list[dict]:
    """add_cookie 用的完整字典列表：JSON 数组保留原有字段（path/expiry/secure），
    其余写法（JSON 对象 / "k=v; k=v"）转成 {name, value, domain}。"""
    if not raw or not raw.strip():
        return []
    text = raw.strip()
    if text.startswith("["):
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            logger.warning("Cookie 不是合法 JSON，已跳过")
            return []
        items = [dict(item) for item in data if isinstance(item, dict) and item.get("name")]
        if domain:
            for item in items:
                item.setdefault("domain", domain)
        return items
    return parse_cookie_items(text, domain)


# ---------------------------------------------------------------- 代理池

def normalize_proxy(value: str) -> str:
    """host:port -> http://host:port；socks5:// / https:// 原样保留。"""
    value = (value or "").strip()
    if value and "://" not in value:
        value = "http://" + value
    return value


def env_proxy_entries() -> list[str]:
    """代理池配置：CRAWLER_PROXY(_LIST/_FILE)，回退 SELENIUM_PROXY(_LIST/_FILE)。"""
    entries: list[str] = []

    def _append(value: str):
        value = (value or "").strip()
        if value and value not in entries:
            entries.append(value)

    _append(_env("CRAWLER_PROXY", "SELENIUM_PROXY"))
    for item in re.split(r"[,\n]", _env("CRAWLER_PROXY_LIST", "SELENIUM_PROXY_LIST")):
        _append(item)
    proxy_file = _env("CRAWLER_PROXY_FILE", "SELENIUM_PROXY_FILE")
    if proxy_file:
        file_path = Path(proxy_file)
        if file_path.exists():
            for line in file_path.read_text(encoding="utf-8").splitlines():
                _append(line.split("#")[0])
        else:
            logger.warning("代理列表文件不存在：%s", file_path)
    return entries


class ProxyPool:
    """代理 IP 池：轮换取用，失败标记为不可用，全部失败后重置再试一轮。"""

    def __init__(self, entries: list[str] | None = None):
        self._entries = [normalize_proxy(item) for item in (entries or []) if item and item.strip()]
        self._dead: set[str] = set()
        self._cursor = 0
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "ProxyPool":
        entries = env_proxy_entries()
        random.shuffle(entries)  # 打散顺序，避免每次都先打同一个 IP
        return cls(entries)

    def __len__(self) -> int:
        return len(self._entries)

    def __bool__(self) -> bool:
        return bool(self._entries)

    @property
    def entries(self) -> list[str]:
        return list(self._entries)

    @property
    def alive(self) -> int:
        return len(self._entries) - len(self._dead)

    def next(self) -> str | None:
        """轮换下一个可用代理；没有配置代理或全部失败时返回 None（直连）。"""
        with self._lock:
            if not self._entries:
                return None
            if len(self._dead) >= len(self._entries):
                logger.info("代理池已全部失败，重置后再试一轮")
                self._dead.clear()
            for _ in range(len(self._entries)):
                entry = self._entries[self._cursor % len(self._entries)]
                self._cursor += 1
                if entry not in self._dead:
                    return entry
            return None

    def report_failure(self, proxy: str | None) -> None:
        if not proxy:
            return
        with self._lock:
            self._dead.add(proxy)

    def reset(self) -> None:
        with self._lock:
            self._dead.clear()
            self._cursor = 0


_pool_lock = threading.Lock()
_pool: ProxyPool | None = None


def pool() -> ProxyPool:
    """全局代理池（进程内单例，首次使用时按环境变量构建）。"""
    global _pool
    with _pool_lock:
        if _pool is None:
            _pool = ProxyPool.from_env()
        return _pool


def refresh_pool() -> ProxyPool:
    """重新按环境变量构建代理池（配置变更 / 测试用）。"""
    global _pool
    with _pool_lock:
        _pool = ProxyPool.from_env()
        return _pool


# ---------------------------------------------------------------- 限速

class RateLimiter:
    """按域名独立限速：最小间隔 + 随机抖动；并发调用会预占时间片。"""

    def __init__(self):
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def wait(self, host: str, interval: float, jitter_sec: float = 0.0) -> float:
        """必要时 sleep，返回实际等待秒数。"""
        delay = 0.0
        with self._lock:
            target = interval + (random.uniform(0, jitter_sec) if jitter_sec > 0 else 0.0)
            now = time.monotonic()
            last = self._last.get(host)
            if last is not None and now - last < target:
                delay = target - (now - last)
            self._last[host] = now + delay
        if delay > 0:
            logger.debug("限速等待 %.2fs（%s）", delay, host)
            time.sleep(delay)
        return delay


_limiter = RateLimiter()


# ---------------------------------------------------------------- robots

_robots_cache: dict[str, robotparser.RobotFileParser] = {}
_robots_lock = threading.Lock()


def _load_robots(host: str, scheme: str = "https") -> robotparser.RobotFileParser:
    parser = robotparser.RobotFileParser()
    parser.parse([])
    parser.last_checked = time.time()
    try:
        resp = _session().get(
            f"{scheme}://{host}/robots.txt", timeout=5.0,
            headers=build_headers(), allow_redirects=True,
        )
    except Exception as exc:  # noqa: BLE001 - 读不到按未声明规则处理
        logger.info("读取 %s/robots.txt 失败，按未声明规则处理：%s", host, exc)
        parser.allow_all = True
        return parser
    if resp.status_code >= 400:
        # 4xx（含 404）= 站点未声明规则；401/403 视为全站禁止
        parser.disallow_all = resp.status_code in (401, 403)
        parser.allow_all = not parser.disallow_all
        if parser.allow_all:
            logger.debug("%s/robots.txt 返回 %d，按未声明规则处理", host, resp.status_code)
        return parser
    parser.parse((resp.text or "").splitlines())
    parser.last_checked = time.time()
    return parser


def robots_allowed(url: str, user_agent: str | None = None) -> bool:
    """robots 合规校验（按域名缓存）；站点未声明规则时按可访问处理。"""
    if is_static_asset(url):
        return True
    parts = urllib.parse.urlsplit(url)
    host = parts.netloc
    if not host:
        return True
    with _robots_lock:
        parser = _robots_cache.get(host)
    if parser is None:
        parser = _load_robots(host, parts.scheme or "https")
        with _robots_lock:
            _robots_cache[host] = parser
    try:
        return bool(parser.can_fetch(user_agent or random_user_agent(), url))
    except Exception:  # noqa: BLE001
        return True


def is_static_asset(url: str) -> bool:
    """图片/CSS/JS 这类静态直链：不做 robots 校验（见 _STATIC_ASSET_RE 说明）。"""
    return bool(_STATIC_ASSET_RE.search(urllib.parse.urlsplit(url).path or ""))


# ---------------------------------------------------------------- 会话

_session_lock = threading.Lock()
_session_obj: requests.Session | None = None


def _session() -> requests.Session:
    global _session_obj
    with _session_lock:
        if _session_obj is None:
            session = requests.Session()
            session.headers.update(build_headers())
            _session_obj = session
        return _session_obj


# ---------------------------------------------------------------- 响应

@dataclass
class CrawlResponse:
    """统一响应对象：兼容旧 requests.Response 的常用属性。"""

    url: str
    status_code: int
    content: bytes
    headers: dict = field(default_factory=dict)
    encoding: str = "utf-8"
    proxy: str | None = None

    @property
    def text(self) -> str:
        return self.content.decode(self.encoding or "utf-8", errors="replace")

    @property
    def apparent_encoding(self) -> str:
        """按内容里出现的字符集声明粗判编码（保留 requests 的用法）。"""
        match = re.search(rb'charset=["\']?([\w-]+)', self.content[:4096], re.I)
        if match:
            return match.group(1).decode("ascii", "ignore")
        return self.encoding or "utf-8"

    def json(self):
        return json.loads(self.text)

    def raise_for_status(self) -> "CrawlResponse":
        if self.status_code >= 400:
            raise CrawlHttpError(self.status_code, self.url)
        return self


# ---------------------------------------------------------------- 主流程

def _looks_blocked(text: str) -> bool:
    if not text:
        return False
    sample = text[:6000]
    low = sample.lower()
    return any(marker in low or marker in sample for marker in _BLOCK_MARKERS)


def _block_reason(status_code: int | None, text: str) -> str:
    if status_code == 429:
        return "HTTP 429 请求过于频繁（被限流）"
    if status_code == 403:
        return "HTTP 403 被拒绝（疑似风控 / 防盗链）"
    hit = next((m for m in _BLOCK_MARKERS if m in (text or "").lower() or m in (text or "")), "")
    if hit:
        return f"页面命中风控特征「{hit}」"
    return f"HTTP {status_code} 疑似风控"


def _retry_after(response) -> float | None:
    raw = (response.headers or {}).get("Retry-After")
    if not raw:
        return None
    raw = str(raw).strip()
    if raw.isdigit():
        return float(raw)
    try:
        delta = (parsedate_to_datetime(raw) - parsedate_to_datetime(
            time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime()))).total_seconds()
        return delta if delta > 0 else None
    except Exception:  # noqa: BLE001
        return None


def _sleep_backoff(attempt: int, retry_after: float | None = None) -> None:
    delay = retry_after if retry_after else min(1.5 * (2 ** attempt), 10.0)
    time.sleep(delay + random.uniform(0, 0.4))


def _record_block(url: str, reason: str) -> None:
    _blocks.append({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "url": url, "reason": reason})


def fetch(url: str, *, params=None, headers=None, referer=None, method: str = "GET",
          data=None, json_body=None, timeout: float | None = None, retries: int | None = None,
          min_interval: float | None = None, jitter: float | None = None,
          respect_robots: bool | None = None, allow_block: bool = False,
          proxy: str | None = None, session=None) -> CrawlResponse:
    """带伪装 / 限速 / 重试 / 风控识别的请求。

    - `min_interval` 为该域名两次请求的最小间隔，默认 2s（方案 3.2 低频要求）；
    - 命中风控（403/429/验证页）抛 `CrawlBlocked`，可被管线识别并自动暂停数据源；
    - robots 校验对页面请求默认开启，图片等静态直链自动跳过（见 `is_static_asset`）；
    - `allow_block=True` 时不判定风控，直接返回原始响应（排查问题用）。
    """
    interval = default_min_interval() if min_interval is None else min_interval
    jitter_sec = default_jitter() if jitter is None else jitter
    max_attempts = default_retries() if retries is None else retries
    req_timeout = default_timeout() if timeout is None else timeout
    check_robots = default_respect_robots() if respect_robots is None else respect_robots

    if check_robots and not robots_allowed(url, _env("CRAWLER_UA", "SELENIUM_UA", default="") or None):
        raise CrawlRobotsDenied(url)

    host = urllib.parse.urlsplit(url).netloc
    proxies_pool = pool()
    client = session or _session()
    cookies = cookie_pairs()
    last_error: Exception | None = None

    for attempt in range(max_attempts + 1):
        _limiter.wait(host, interval, jitter_sec)
        used_proxy = proxy if proxy is not None else proxies_pool.next()
        proxies = {"http": used_proxy, "https": used_proxy} if used_proxy else None
        try:
            response = client.request(
                method, url, params=params, data=data, json=json_body,
                headers=build_headers(referer=referer, extra=headers),
                cookies=cookies or None, timeout=req_timeout,
                proxies=proxies, allow_redirects=True,
            )
        except requests.RequestException as exc:
            last_error = CrawlNetworkError(f"请求失败：{exc}")
            logger.warning("网络错误（第 %d/%d 次）：%s", attempt + 1, max_attempts + 1, exc)
            _sleep_backoff(attempt)
            continue

        status = int(getattr(response, "status_code", 0) or 0)
        body = getattr(response, "text", "") or ""
        retry_after = _retry_after(response)

        if not allow_block:
            if status in (401, 403, 429) or _looks_blocked(body):
                reason = _block_reason(status, body)
                _record_block(url, reason)
                logger.warning("命中风控（第 %d/%d 次）：%s", attempt + 1, max_attempts + 1, reason)
                proxies_pool.report_failure(used_proxy)
                last_error = CrawlBlocked(url, reason, status or None)
                _sleep_backoff(attempt, retry_after)
                continue

            if status in (500, 502, 503, 504):
                last_error = CrawlHttpError(status, url, retry_after)
                logger.warning("服务端错误 %d（第 %d/%d 次）", status, attempt + 1, max_attempts + 1)
                _sleep_backoff(attempt, retry_after)
                continue

            if status >= 400:
                raise CrawlHttpError(status, url, retry_after)

        return CrawlResponse(
            url=getattr(response, "url", url) or url,
            status_code=status,
            content=response.content,
            headers=dict(getattr(response, "headers", {}) or {}),
            encoding=(getattr(response, "encoding", None) or "utf-8"),
            proxy=used_proxy,
        )

    raise last_error or CrawlError(f"请求失败：{url}")


def get(url: str, *, retries: int | None = None, timeout: float | None = None,
        min_interval: float | None = None, **kwargs) -> CrawlResponse:
    """兼容旧 `hotshot.net.get` 的入口（返回 CrawlResponse，带 .content/.text/.json()）。"""
    return fetch(url, retries=retries, timeout=timeout, min_interval=min_interval, **kwargs)


def fetch_text(url: str, **kwargs) -> str:
    return fetch(url, **kwargs).text


def fetch_json(url: str, **kwargs):
    return fetch(url, **kwargs).json()


def fetch_bytes(url: str, **kwargs) -> bytes:
    return fetch(url, **kwargs).content


# ---------------------------------------------------------------- 状态上报

def crawl_status() -> dict:
    """爬虫模块当前配置与最近风控记录（API / 设置页排障用）。"""
    proxy_pool = pool()
    return {
        "user_agents": len(UA_POOL),
        "ua_fixed": bool(_env("CRAWLER_UA", "SELENIUM_UA")),
        "proxies": proxy_pool.alive,
        "proxies_configured": len(proxy_pool),
        "cookies": bool(cookie_pairs()),
        "min_interval": default_min_interval(),
        "jitter": default_jitter(),
        "timeout": default_timeout(),
        "retries": default_retries(),
        "respect_robots": default_respect_robots(),
        "recent_blocks": list(_blocks),
    }

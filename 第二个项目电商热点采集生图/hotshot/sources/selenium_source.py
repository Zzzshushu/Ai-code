# -*- coding: utf-8 -*-
"""Selenium 浏览器数据源：渲染 JS 商品页并抓取商品大图直链（默认京东搜索）。

背景（2026-09-29 实测）：
- 京东搜索页对纯 HTTP 请求返回风控验证页（响应只有约 2.7KB、无商品数据）；
  用真实浏览器驱动可以正常渲染出商品列表。
- 京东 robots.txt 路径实际返回首页 HTML，属于「站点未声明规则」，
  与项目里苏宁的处理一致：视为可访问；运行时仍会先尝试读 robots 并校验。
- 列表图是懒加载：img 先用 data-lazy-img 占位，滚到可视区才填真 src，
  需要模拟滚动触发加载；解析时优先取已加载的 src。
- 图片 CDN 的 /n1/ 是 350x350 缩略图，替换成 /n0/ 前缀即为商品大图。

反爬对抗（只做正常浏览器伪装，不做验证码绕过）：
- User-Agent：ChromeOptions --user-agent 伪装 Chrome，每次新建浏览器从 UA 池随机取，
  可用 SELENIUM_UA / CRAWLER_UA 固定；
- Cookie：SELENIUM_COOKIES / SELENIUM_COOKIE_FILE（也认 CRAWLER_COOKIES*）注入登录态；
- 代理 IP 池：CRAWLER_PROXY* / SELENIUM_PROXY*，失败自动换 IP 重试；
- 懒加载：按视口分步滚动 + scrollIntoView 触发图片加载；
- 显式等待：WebDriverWait 等商品容器出现、图片 src 就绪后再解析。

伪装 / 代理 / Cookie / robots 这些通用能力统一由 hotshot.crawler 提供，本文件只保留
浏览器驱动与页面解析（不再各自维护一套实现）。

使用（先 pip install selenium，Selenium Manager 会自动下载匹配的浏览器驱动）：

    python -X utf8 -m hotshot.cli --source selenium --limit 5 --scenes white

目标站点与选择器集中在文件底部，便于后续扩展其它站点。
"""
import hashlib
import logging
import random
import re
import time
import urllib.parse
from pathlib import Path

from hotshot import crawler
from hotshot.config import get as env_get
from hotshot.sources import NormalizedProduct

logger = logging.getLogger("hotshot.selenium_source")

PLATFORM = "selenium"
SITE_NAME = "京东"
SEARCH_URL = "https://search.jd.com/Search?keyword={keyword}&enc=utf-8"

# 兼容旧引用；实际每次新建浏览器时从 crawler 的浏览器 UA 池随机取（见 _ua）
DEFAULT_UA = crawler.DEFAULT_UA

# 京东搜索页选择器（2026-09-29 实测页面结构）
LIST_SELECTOR = "#J_goodsList li.gl-item"
IMG_SELECTOR = "#J_goodsList li.gl-item .p-img img"

# 站点配置：jd 用专用选择器；淘宝/拼多多走移动端页 + CDN 图片扫描（结构经常变）
SITE_CONFIGS = {
    "jd": {
        "name": "京东",
        "root": "https://www.jd.com/",
        "cookie_domain": ".jd.com",
        "search_url": "https://search.jd.com/Search?keyword={kw}&enc=utf-8",
        "login_markers": ("passport.jd.com",),
        "img_domains": ("360buyimg.com",),
    },
    "taobao": {
        "name": "淘宝",
        "root": "https://www.taobao.com/",
        "cookie_domain": ".taobao.com",
        "search_url": "https://s.m.taobao.com/h5?q={kw}",
        "login_markers": ("login.taobao.com", "login.m.taobao.com", "login.tmall.com"),
        "img_domains": ("alicdn.com",),
    },
    "pdd": {
        "name": "拼多多",
        "root": "https://mobile.yangkeduo.com/",
        "cookie_domain": ".yangkeduo.com",
        "search_url": "https://mobile.yangkeduo.com/search_result.html?search_key={kw}",
        "login_markers": (
            "passport.yangkeduo.com", "login.yangkeduo.com", "yangkeduo.com/login", "login.html",
        ),
        "img_domains": ("pddpic.com", "yangkeduo.com", "pinduoduo.com"),
    },
}


def _site_big_image(url: str, img_domains: tuple) -> str:
    """把缩略图 URL 还原成大图：京东 n1->n0；淘宝去 _q50/_60x60 后缀；拼多多去 _200x200 后缀。"""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    if "360buyimg.com" in url:
        return re.sub(r"/n\d/", "/n0/", url)
    if any(d in url for d in img_domains):
        if any(d in url for d in ("alicdn.com",)):
            # img.alicdn.com/...xxx.jpg_430x430q90.jpg_.webp / ..._q50.jpg_ / ..._60x60.jpg_
            url = re.sub(r"\.webp$", "", url)
            url = url.rstrip("_")
            url = re.sub(r"_\d+x\d+q\d+\.(jpe?g|png)$", "", url)
            url = re.sub(r"_\d+x\d+\.(jpe?g|png)$", "", url)
            url = re.sub(r"_q\d+\.(jpe?g|png)$", "", url)
        elif any(d in url for d in ("pddpic.com", "yangkeduo.com", "pinduoduo.com")):
            # ...jpg_200x200.jpg / ..._200x200. / ...webp
            url = re.sub(r"\.webp$", "", url)
            url = url.rstrip("_")
            url = re.sub(r"_\d+x\d+\.(jpe?g|png|webp)$", "", url)
            url = re.sub(r"_\d+x\d+\.$", "", url)
            url = re.sub(r"_\d+x\d+$", "", url)
            url = re.sub(r"_+$", "", url)
    return url

_CHROME_PATHS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)
_EDGE_PATHS = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


# ---------------------------------------------------------------- 工具函数

def _img_src(img) -> str:
    """取图片真实地址：优先已加载的 src/data-lazy-img 等，跳过占位图。"""
    for attr in ("src", "data-src", "data-lazy-img", "data-lazy-src", "data-original"):
        value = (img.get_attribute(attr) or "").strip()
        if value and not value.startswith("data:"):
            return value
    return ""


_UI_ALT_WORDS = {"商品", "搜索", "综合", "销量", "筛选", "首页", "购物车", "我的", "登录", "logo", "icon"}


def _is_icon_image(url: str, alt_title: str = "") -> bool:
    """过滤站点 UI 图标：小尺寸静态资源路径 / 短 UI 文案 alt。"""
    low = url.lower()
    if "-tps-" in low or "/tfs/" in low:
        return True
    if re.search(r"-\d{1,3}x\d{1,3}\.(?:png|jpe?g|webp)$", low):
        return True
    if re.search(r"-\d{1,3}-\d{1,3}\.(?:png|jpe?g|webp)$", low):
        return True
    alt = (alt_title or "").strip()
    return bool(alt) and (alt in _UI_ALT_WORDS or len(alt) <= 2)


def _is_product_link(href: str) -> bool:
    """淘宝 item 详情页 / 拼多多 goods 详情页才当商品链接。"""
    return any(k in href for k in (
        "item.taobao.com", "detail.tmall.com", "item.htm", "goods.html", "goods_id",
    ))


def _product_href(img) -> str:
    """向上找商品详情链接；找到返回 href，找不到返回空串。"""
    node = img
    for _ in range(6):
        try:
            node = node.find_element("xpath", "..")
        except Exception:  # noqa: BLE001
            break
        if node.tag_name == "a":
            href = (node.get_attribute("href") or "").strip()
            if _is_product_link(href):
                return href
    return ""


def _product_links_ready(driver) -> bool:
    """通用站点（淘宝/拼多多）就绪判定：页面出现商品详情链接。"""
    try:
        count = driver.execute_script(
            "var hs=[];"
            "Array.prototype.forEach.call(document.querySelectorAll('a[href]'),"
            "function(a){hs.push(a.href||'');});"
            "return hs.filter(function(h){return /item\\.taobao\\.com|detail\\.tmall\\.com|"
            "item\\.htm|goods\\.html|goods_id/.test(h);}).length;"
        )
        return bool(count)
    except Exception:  # noqa: BLE001
        return False


def _big_image(url: str) -> str:
    """京东 /n1/(350x350 缩略) -> /n0/(原图)。"""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    return re.sub(r"/n1/", "/n0/", url)


def _parse_cookies(raw: str | None, domain: str = ".jd.com") -> list[dict]:
    """Cookie 解析（转交 crawler）：JSON 数组 / JSON 对象 / "k1=v1; k2=v2"。"""
    return crawler.parse_cookie_dicts(raw, domain)


def _cookies_from_file(path: str) -> list[dict]:
    file_path = Path(path)
    if not file_path.exists():
        logger.warning("SELENIUM_COOKIE_FILE 不存在：%s", file_path)
        return []
    return _parse_cookies(file_path.read_text(encoding="utf-8"))


# 兼容旧引用
_normalize_proxy = crawler.normalize_proxy


def _proxy_list() -> list[str | None]:
    """代理池：CRAWLER_PROXY* 优先，兼容 SELENIUM_PROXY*；未配置时 [None]（直连）。"""
    entries = crawler.env_proxy_entries()
    if not entries:
        return [None]
    random.shuffle(entries)  # 轮换顺序，避免每次都打同一个代理
    return [crawler.normalize_proxy(item) for item in entries]


def _robots_allowed(url: str, ua: str) -> bool:
    """robots 合规校验（转交 crawler，按域名缓存；未声明规则按可访问处理）。"""
    return crawler.robots_allowed(url, ua)


def _ua() -> str:
    """UA：SELENIUM_UA / CRAWLER_UA 固定；未配置时从 crawler 的 UA 池随机取。"""
    return env_get("SELENIUM_UA", "").strip() or crawler.random_user_agent()


# ---------------------------------------------------------------- 浏览器管理

def _ensure_selenium():
    try:
        import selenium  # noqa: F401
    except ImportError as exc:
        raise RuntimeError(
            "缺少 selenium：请先 pip install selenium（Selenium Manager 会自动下载"
            "与浏览器匹配的驱动，也可用 SELENIUM_DRIVER_PATH 指定）"
        ) from exc


def _pick_browser() -> str:
    """SELENIUM_BROWSER 指定，未指定时自动探测本机浏览器。"""
    browser = env_get("SELENIUM_BROWSER", "").strip().lower()
    if browser in ("chrome", "edge"):
        return browser
    for path in _CHROME_PATHS:
        if Path(path).exists():
            return "chrome"
    for path in _EDGE_PATHS:
        if Path(path).exists():
            return "edge"
    return "chrome"


def _new_driver(proxy: str | None):
    """按配置创建浏览器实例：UA、无头、反自动化检测、代理。Cookie 后续单独注入。"""
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service as ChromeService
    from selenium.webdriver.edge.service import Service as EdgeService

    browser = _pick_browser()
    headless = env_get("SELENIUM_HEADLESS", "1").lower() not in ("0", "false", "no")
    ua = _ua()
    driver_path = env_get("SELENIUM_DRIVER_PATH").strip()
    binary_path = env_get("SELENIUM_BINARY_PATH").strip()
    user_data_dir = env_get("SELENIUM_USER_DATA_DIR").strip()

    common_args = [
        f"--user-agent={ua}",
        "--lang=zh-CN",
        "--window-size=1280,900",
        "--disable-gpu",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-blink-features=AutomationControlled",
        "--disable-infobars",
    ]
    if headless:
        common_args.append("--headless=new")
    if proxy:
        common_args.append(f"--proxy-server={proxy}")
    if user_data_dir:
        # 必须是绝对路径：相对路径会让 Edge 起不来（DevToolsActivePort file doesn't exist）
        user_data_dir = str(Path(user_data_dir).expanduser().resolve())
        common_args.append(f"--user-data-dir={user_data_dir}")
        common_args.extend(["--no-first-run", "--no-default-browser-check",
                            "--disable-session-crashed-bubble"])

    if browser == "edge":
        options = webdriver.EdgeOptions()
        service = EdgeService(executable_path=driver_path) if driver_path else None
        driver_cls = webdriver.Edge
    else:
        options = webdriver.ChromeOptions()
        service = ChromeService(executable_path=driver_path) if driver_path else None
        driver_cls = webdriver.Chrome

    for arg in common_args:
        options.add_argument(arg)
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    if binary_path:
        options.binary_location = binary_path
    driver = driver_cls(options=options, service=service)
    _apply_stealth(driver)
    return driver


# 只去掉最容易被识别的自动化特征（正常浏览器伪装），不做验证码/风控绕过
_STEALTH_JS = (
    "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
    "window.chrome=window.chrome||{runtime:{}};"
)


def _apply_stealth(driver) -> None:
    """导航前注入：抹掉 navigator.webdriver 这类自动化指纹。"""
    try:
        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument",
                               {"source": _STEALTH_JS})
    except Exception as exc:  # noqa: BLE001 - 注入失败不影响主流程
        logger.debug("注入反自动化特征脚本失败：%s", exc)


def _add_cookies(driver, cookies: list[dict], root: str = "https://www.jd.com/") -> None:
    """先落在目标站点域，再逐个 add_cookie（顺序：先打开站点页）。"""
    if not cookies:
        return
    driver.get(root)
    for cookie in cookies:
        try:
            driver.add_cookie(cookie)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Cookie %s 注入失败（可能域不匹配）：%s", cookie.get("name"), exc)


# ---------------------------------------------------------------- 页面采集

def _challenge_hint(driver, site_name: str = "京东") -> str:
    """命中站点风控/登录页时的可操作提示。"""
    try:
        url = driver.current_url or ""
        if "passport" in url or "login" in url or "plogin" in url:
            return (
                f"{site_name}要求登录（被重定向到登录页）。建议：先在本机浏览器登录{site_name}，"
                "导出 Cookie 填入 SELENIUM_COOKIES / SELENIUM_COOKIE_FILE，"
                "或配置住宅代理 SELENIUM_PROXY_LIST 后重试。"
            )
        if driver.find_elements("css selector", "#wpass"):
            return (
                f"{site_name}返回风控验证页（#wpass）。建议：把登录态 Cookie 填到 "
                "SELENIUM_COOKIES / SELENIUM_COOKIE_FILE；或换非数据中心 IP "
                "的代理（SELENIUM_PROXY_LIST）；还不行就关掉无头 SELENIUM_HEADLESS=0 手动过验证。"
            )
    except Exception:  # noqa: BLE001
        pass
    return f"等待{site_name}商品列表超时（当前 URL={driver.current_url}）。请检查网络/代理/UA 配置。"


def _ensure_logged_in(
    driver,
    target: str,
    wait_seconds: float,
    login_markers: tuple = ("passport.jd.com",),
    site_name: str = "京东",
    ready_check=None,
    recovery_url: str = "",
) -> None:
    """碰到登录墙时的处理：

    - wait_seconds <= 0：直接抛异常（提示配置 Cookie/代理）；
    - wait_seconds > 0：打开真实浏览器窗口，等用户手动完成登录后继续抓取。
      登录会在本站域写入完整会话（含设备绑定），比复制 Cookie 可靠。

    ready_check：判定“商品列表已出现”的可调用对象；默认按京东选择器，
    淘宝/拼多多传 _product_links_ready（等商品详情链接出现）。
    """
    from selenium.webdriver.common.by import By
    from selenium.common.exceptions import WebDriverException

    if ready_check is None:
        def ready_check(driver_):
            return bool(driver_.find_elements(By.CSS_SELECTOR, LIST_SELECTOR))

    # 1) driver.get() 返回时登录重定向可能还没落地，先等导航稳定（最长 10 秒）
    settle_deadline = time.monotonic() + 10
    while time.monotonic() < settle_deadline:
        url = driver.current_url or ""
        if any(marker in url for marker in login_markers):
            break
        if ready_check(driver):
            return  # 商品列表已出现，无需登录
        time.sleep(1)

    if wait_seconds <= 0:
        if any(marker in (driver.current_url or "") for marker in login_markers):
            raise RuntimeError(_challenge_hint(driver, site_name))
        return  # 非登录墙场景，交给后续显式等待判断

    logger.warning(
        f"{site_name}要求登录/风控验证：请在弹出窗口完成登录；若出现滑块/图形验证码请手动滑过。"
        "若没有自动跳转登录页，请手动打开本站登录页（淘宝 https://login.taobao.com/ ；"
        "拼多多会自动跳转 login.html）。脚本最多等待 %s 秒，商品列表一出现就自动继续……",
        int(wait_seconds),
    )
    if site_name != "京东":
        try:
            cookie_snapshot = driver.execute_script("return document.cookie||'';")
            has_session = (
                "PDDAccessToken" in cookie_snapshot
                or "cookie2" in cookie_snapshot
                or "_tb_token_" in cookie_snapshot
            )
            if not has_session:
                logger.warning(
                    "当前浏览器还没有%s登录态（Cookie 未写入访问令牌）。"
                    "请在弹出的窗口完成登录（手机版用扫码/验证码），登录成功后【不要关闭窗口】。",
                    site_name,
                )
        except WebDriverException:
            pass

    # 2) 只要商品列表没出现就一直等：登录页（passport）等用户登录，
    #    非登录页等列表渲染（可能正在过滑块验证）；搜索页长时间不出列表则缓慢重试
    deadline = time.monotonic() + wait_seconds
    last_log = 0.0
    stuck_since: float | None = None
    while time.monotonic() < deadline:
        try:
            if ready_check(driver):
                logger.info("检测到商品列表，继续抓取")
                return
            if any(marker in (driver.current_url or "") for marker in login_markers):
                time.sleep(4)
                continue
            url = driver.current_url or ""
            title = driver.title or ""
        except WebDriverException:
            raise RuntimeError("浏览器窗口已关闭，请重新运行") from None

        now = time.monotonic()
        if "search.jd.com" in url and "passport" not in url and "wpass" not in url:
            if stuck_since is None:
                stuck_since = now
            elif now - stuck_since >= random.uniform(45, 75):
                page = ""
                try:
                    page = driver.page_source
                except WebDriverException:
                    page = ""
                if "访问频繁" in page or "频繁" in page:
                    # 访问频繁是 IP 级临时限流：静置较长时间再试，避免触发更严风控
                    logger.warning(
                        "检测到『访问频繁』限流：停止请求，静置 300 秒后自动重试"
                        "（若页面有滑块/验证按钮，可在窗口里手动完成）……"
                    )
                    time.sleep(300)
                    stuck_since = now
                    continue
                logger.warning("搜索页长时间未出商品列表（标题=%s），缓慢刷新一次……", title[:40])
                try:
                    driver.refresh()
                except WebDriverException:
                    pass
                stuck_since = None
                time.sleep(random.uniform(5, 9))
                continue
        else:
            # 淘宝/拼多多登录后可能停在旧标签/壳页：静置较久后低频重进搜索页一次
            if recovery_url and site_name != "京东":
                if stuck_since is None:
                    stuck_since = now
                elif now - stuck_since >= 75:
                    logger.warning(
                        "登录后仍未出现商品列表，重新进入搜索页一次（低频，避免触发风控）……"
                    )
                    try:
                        driver.get(recovery_url)
                    except WebDriverException:
                        pass
                    stuck_since = now
                    time.sleep(3)
                    continue
            else:
                stuck_since = None

        if now - last_log >= 15:
            last_log = now
            if site_name != "京东":
                try:
                    cookie_names = [c.get("name", "") for c in driver.get_cookies()]
                except WebDriverException:
                    cookie_names = []
                has_session = any(
                    n in cookie_names
                    for n in ("PDDAccessToken", "pdd_user_uin", "cookie2", "_tb_token_")
                )
                logger.warning(
                    "仍在等待%s商品列表（当前 URL=%s，标题=%s）。登录态：%s。"
                    "请在窗口里用『手机号+验证码』或『APP扫码』完成登录，登录成功后不要关闭窗口……",
                    site_name, url, title[:40], "已写入" if has_session else "未写入",
                )
            else:
                logger.warning("仍在等待登录/验证完成（当前 URL=%s，标题=%s）……", url, title[:40])
        time.sleep(4)
    raise RuntimeError(
        f"等待手动登录超时（{int(wait_seconds)} 秒）。可调大 SELENIUM_WAIT_LOGIN 后重试。"
    )


def _scroll_to_load(driver, selector: str, steps: int) -> None:
    """懒加载处理：把未加载的图片逐个 scrollIntoView，并分段下滚页面。"""
    for _ in range(steps):
        driver.execute_script(
            "var imgs=document.querySelectorAll(arguments[0]);"
            "imgs.forEach(function(img){try{img.scrollIntoView({block:'center',behavior:'instant'});}"
            "catch(e){}});",
            selector,
        )
        driver.execute_script("window.scrollBy(0, window.innerHeight);")
        time.sleep(0.6)
        at_bottom = driver.execute_script(
            "return (window.innerHeight + window.scrollY) >= document.body.scrollHeight - 200;"
        )
        if at_bottom:
            break


def _wait_images_ready(driver, selector: str, min_count: int, timeout: float) -> list:
    """显式等待：等到足够多图片 src 已加载；期间继续小步滚动触发懒加载。"""
    deadline = time.monotonic() + timeout
    loaded: list = []
    while time.monotonic() < deadline:
        loaded = [img for img in driver.find_elements("css selector", selector) if _img_src(img)]
        if len(loaded) >= min_count:
            return loaded
        driver.execute_script("window.scrollBy(0, window.innerHeight / 2);")
        time.sleep(0.5)
    if loaded:
        logger.warning("图片加载不足（已加载 %d/%d），按已加载数据继续", len(loaded), min_count)
    return loaded


def _parse_item(li) -> NormalizedProduct | None:
    """把一个商品卡片解析成 NormalizedProduct；缺图片/标题就跳过。"""
    try:
        sku = (li.get_attribute("data-sku") or "").strip()
        img = li.find_element("css selector", ".p-img img")
        image_url = _big_image(_img_src(img))
        if not image_url:
            return None

        try:
            title = li.find_element("css selector", ".p-name em").text
        except Exception:  # noqa: BLE001
            title = li.find_element("css selector", ".p-name").text
        title = re.sub(r"\s+", " ", title or "").strip()
        if not title:
            return None

        link = ""
        try:
            link = li.find_element("css selector", ".p-img a").get_attribute("href") or ""
        except Exception:  # noqa: BLE001
            pass
        if not link and sku:
            link = f"https://item.jd.com/{sku}.html"

        price: float | None = None
        try:
            price_text = li.find_element("css selector", ".p-price i").text.strip()
            if not price_text:
                price_text = (li.get_attribute("data-price") or "").strip()
            if price_text:
                price = float(re.sub(r"[^\d.]", "", price_text))
        except Exception:  # noqa: BLE001 - 列表页价格异步渲染，缺失/解析失败都按无价格处理
            price = None

        sales: int | None = None
        try:
            sales_text = li.find_element("css selector", ".p-commit strong").text
            match = re.search(r"\d[\d,]*", sales_text or "")
            if match:
                sales = int(match.group(0).replace(",", ""))
        except Exception:  # noqa: BLE001
            sales = None

        shop = ""
        try:
            shop = re.sub(r"\s+", " ", li.find_element("css selector", ".p-shop a").text).strip()
        except Exception:  # noqa: BLE001
            shop = ""

        origin_id = sku or hashlib.sha256(f"{title}|{image_url}".encode("utf-8")).hexdigest()[:16]
        return NormalizedProduct(
            platform=PLATFORM,
            site=SITE_NAME,
            origin_id=origin_id,
            title=title,
            image_urls=[image_url],
            price=price,
            sales=sales,
            shop=shop,
            rank=0,
            rank_type="hot",
            url=link,
            heat_metrics={"source": "jd_selenium", "image_raw": _img_src(img)},
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("跳过无法解析的商品卡片：%s", exc)
        return None


def _collect_jd(driver, keyword: str, limit: int) -> list[NormalizedProduct]:
    """核心流程：打开搜索页 -> 显式等待商品容器 -> 滚动触发懒加载 -> 解析大图直链。"""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    timeout = float(env_get("SELENIUM_TIMEOUT", "20"))
    scroll_steps = int(env_get("SELENIUM_SCROLL_STEPS", "10"))
    target = SEARCH_URL.format(keyword=urllib.parse.quote(keyword))
    wait_login = float(env_get("SELENIUM_WAIT_LOGIN", "0"))
    # 预热：先像真人一样打开京东首页停留几秒，再进搜索页（降低“访问频繁”风控概率）
    try:
        driver.get("https://www.jd.com/")
        time.sleep(random.uniform(2.0, 4.0))
    except Exception:  # noqa: BLE001
        pass
    driver.get(target)
    _ensure_logged_in(driver, target, wait_login)

    # 1) 显式等待：商品容器真实出现在 DOM 中（判定到底是商品页还是风控页）
    try:
        WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, LIST_SELECTOR))
        )
    except Exception:  # noqa: BLE001 - TimeoutException
        raise RuntimeError(_challenge_hint(driver)) from None

    # 2) 懒加载：分段滚动 + scrollIntoView，触发 data-lazy-img 填 src
    _scroll_to_load(driver, IMG_SELECTOR, scroll_steps)

    # 3) 显式等待：图片 src 就绪（边等边补滚）
    _wait_images_ready(driver, IMG_SELECTOR, min(max(limit, 2) * 2, 30), timeout)

    # 4) 解析并去重、截断
    items: list[NormalizedProduct] = []
    seen: set[str] = set()
    for li in driver.find_elements(By.CSS_SELECTOR, LIST_SELECTOR):
        item = _parse_item(li)
        if not item or not item.image_urls or item.image_urls[0] in seen:
            continue
        seen.add(item.image_urls[0])
        item.rank = len(items) + 1
        items.append(item)
        if len(items) >= limit:
            break

    if not items:
        raise RuntimeError(_challenge_hint(driver))
    return items


# ---------------------------------------------------------------- 对外接口

def _collect_generic(driver, cfg: dict, keyword: str, limit: int) -> list[NormalizedProduct]:
    """通用采集（淘宝/拼多多移动端页）。

    模拟真人：进页后低频率慢速滚动、随机停留；靠站点图片 CDN 扫描兜底，
    只认带商品详情链接/价格的图片，UI 图标一律过滤；解析不出来就报错返回，不快速重试。
    """
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    timeout = float(env_get("SELENIUM_TIMEOUT", "20"))
    target = cfg["search_url"].format(kw=urllib.parse.quote(keyword))
    driver.get(target)

    probes = []
    for domain in cfg["img_domains"]:
        probes.append(
            f"img[src*='{domain}'], img[data-src*='{domain}'], img[data-lazy-src*='{domain}']"
        )
    selector = ", ".join(probes)
    _ensure_logged_in(
        driver, target, float(env_get("SELENIUM_WAIT_LOGIN", "0")),
        cfg["login_markers"], cfg["name"], ready_check=_product_links_ready,
        recovery_url=target,
    )
    try:
        WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, selector))
        )
    except Exception:  # noqa: BLE001
        raise RuntimeError(_challenge_hint(driver, cfg["name"])) from None

    # 慢速滚动触发懒加载：小步幅 + 随机停留，模拟真人浏览
    steps = int(env_get("SELENIUM_SCROLL_STEPS", "8"))
    for _ in range(steps):
        time.sleep(random.uniform(1.0, 2.4))
        driver.execute_script("window.scrollBy(0, window.innerHeight / 2);")
        at_bottom = driver.execute_script(
            "return (window.innerHeight + window.scrollY) >= document.body.scrollHeight - 200;"
        )
        if at_bottom:
            break

    # 再来一小段低频率等待：商品卡片/图片可能还在异步渲染，不补滚不乱刷
    deadline = time.monotonic() + min(timeout, 15.0)
    while time.monotonic() < deadline and not _product_links_ready(driver):
        time.sleep(1.0)

    items: list[NormalizedProduct] = []
    seen: set[str] = set()
    price_re = re.compile(r"([¥￥]\s?[\d.]+)")
    # 两种常见写法都要支持：数字在前（1.2万已拼/2000+人付款）与动词在前（已拼1.2万件）
    sales_re = re.compile(
        r"(?:已拼|人付款|人购买|条评价|评价)[\s:：]*(\d+(?:\.\d+)?)[万]?\+?"
        r"|(\d+(?:\.\d+)?)[万]?\+?[\s:：]*(?:已拼|人付款|人购买|条评价|评价)"
    )
    for img in driver.find_elements(By.CSS_SELECTOR, selector):
        raw = _img_src(img)
        if not raw or not any(d in raw for d in cfg["img_domains"]):
            continue
        image_url = _site_big_image(raw, cfg["img_domains"])
        if image_url in seen:
            continue
        if _is_icon_image(image_url):
            continue

        title = (img.get_attribute("alt") or "").strip()
        link = ""
        anchor_title = ""
        context = ""
        node = img
        for _ in range(6):
            try:
                node = node.find_element(By.XPATH, "..")
            except Exception:  # noqa: BLE001
                break
            tag = node.tag_name
            if tag == "a" and not link:
                href = (node.get_attribute("href") or "").strip()
                if _is_product_link(href):
                    link = href
            if tag == "a" and not anchor_title:
                anchor_title = (node.get_attribute("title") or "").strip()
            text = (node.text or "").strip()
            if len(text) > len(context):
                context = text
            if tag in ("a", "li", "div") and (title or context or anchor_title):
                break
        if not title:
            title = anchor_title or re.sub(r"\s+", " ", context)[:80]
        title = re.sub(r"\s+", " ", title or "").strip()
        if not title:
            continue
        if _is_icon_image(image_url, title):
            continue

        price: float | None = None
        price_match = price_re.search(context)
        if price_match:
            try:
                price = float(price_match.group(1).replace("¥", "").replace("￥", ""))
            except ValueError:
                price = None
        sales: int | None = None
        sales_match = sales_re.search(context)
        if sales_match:
            try:
                raw_num = sales_match.group(1) or sales_match.group(2)
                value = float(raw_num)
                if "万" in sales_match.group(0):
                    value *= 10000
                sales = int(value)
            except (TypeError, ValueError):
                sales = None

        # 商品判定：没有详情链接、也没有价格、标题又很短 -> 大概率是 UI 图标/占位
        if not link and not price and len(title) < 6:
            continue

        seen.add(image_url)
        origin_id = hashlib.sha256(f"{title}|{image_url}".encode("utf-8")).hexdigest()[:16]
        items.append(
            NormalizedProduct(
                platform=PLATFORM,
                site=cfg["name"],
                origin_id=origin_id,
                title=title,
                image_urls=[image_url],
                price=price,
                sales=sales,
                category=keyword,
                rank=len(items) + 1,
                rank_type="hot",
                url=link,
                heat_metrics={"source": "selenium_" + cfg["name"], "image_raw": raw},
            )
        )
        if len(items) >= limit:
            break
    if not items:
        raise RuntimeError(
            f"{cfg['name']}页面未解析出商品（候选图全为图标或未登录空壳，当前 URL={driver.current_url}）。"
            "淘宝/拼多多搜索需要登录态：设置 SELENIUM_HEADLESS=0、SELENIUM_WAIT_LOGIN=180"
            "（建议配 SELENIUM_USER_DATA_DIR 持久化登录），在弹出窗口登录后自动继续。"
        )
    return items


def _browser_available() -> bool:
    """本机是否装了可驱动的 Chrome / Edge。"""
    return any(Path(path).exists() for path in (_CHROME_PATHS + _EDGE_PATHS))


def available() -> tuple[bool, str]:
    """数据源可用性：站点配置 / robots 合规结论 -> selenium 依赖 -> 本机浏览器。

    站点不支持、robots 禁止属策略判断，先于依赖探测返回，
    免得没装 selenium 时把「robots 禁止」误报成「未安装 selenium」。
    """
    site = (env_get("SELENIUM_SITE", "jd") or "jd").strip().lower()
    cfg = SITE_CONFIGS.get(site)
    if cfg is None:
        return False, f"SELENIUM_SITE={site} 不支持（可选：{'/'.join(SITE_CONFIGS)}）"
    if site in ("taobao", "pdd"):
        return False, f"{cfg['name']} robots.txt 禁止采集（合规约束：不做登录态抓取）"
    try:
        import selenium  # noqa: F401
    except ImportError:
        return False, "未安装 selenium：先 pip install selenium"
    if not _browser_available():
        return False, "未找到 Chrome / Edge 浏览器，无法驱动采集"
    if site == "jd":
        return True, ("京东搜索页对自动化浏览器会强制登录（2026-10-06 实测：导出登录 Cookie、"
                      "复用登录用户目录都被弹回登录页）——建议改用 jd_union 官方接口，或配住宅代理再试")
    return True, f"站点={cfg['name']}；robots 校验默认开启；风控较强，建议配 Cookie / 代理池"


def fetch(limit: int = 10, category: str | None = None) -> list[NormalizedProduct]:
    """Selenium 抓取站点搜索页商品大图直链，返回标准化商品列表。

    代理池配置了多个 IP 时，逐个尝试，直到拿到数据或全部失败。
    站点用 SELENIUM_SITE 选择：jd（默认）/ taobao / pdd。
    robots 校验默认开启；明确授权后可用 SELENIUM_SKIP_ROBOTS=1 关闭。
    """
    _ensure_selenium()
    site = env_get("SELENIUM_SITE", "jd").strip().lower()
    cfg = SITE_CONFIGS.get(site)
    if cfg is None:
        raise KeyError(f"Selenium 数据源可选站点：{', '.join(SITE_CONFIGS)}（SELENIUM_SITE=jd|taobao|pdd）")
    keyword = (category or "女鞋").strip()
    ua = _ua()
    target = cfg["search_url"].format(kw=urllib.parse.quote(keyword))

    skip_robots = env_get("SELENIUM_SKIP_ROBOTS", "0").lower() in ("1", "true", "yes")
    if skip_robots:
        logger.warning("SELENIUM_SKIP_ROBOTS=1：已跳过 robots 校验（请自行确认采集合规性）")
    elif not _robots_allowed(target, ua):
        raise RuntimeError(
            f"{target} 被 robots.txt 禁止采集；如已获授权，请显式设置 SELENIUM_SKIP_ROBOTS=1"
        )

    cookie_file = env_get("SELENIUM_COOKIE_FILE")
    cookies = _cookies_from_file(cookie_file) if cookie_file else []
    cookies = cookies or _parse_cookies(env_get("SELENIUM_COOKIES"), cfg["cookie_domain"])

    proxies = _proxy_list()
    last_error: Exception | None = None
    for index, proxy in enumerate(proxies, 1):
        driver = None
        try:
            driver = _new_driver(proxy)
            _add_cookies(driver, cookies, cfg["root"])
            if site == "jd":
                items = _collect_jd(driver, keyword, limit)
            else:
                items = _collect_generic(driver, cfg, keyword, limit)
            if items:
                logger.info("Selenium 采集成功：%d 个商品（代理 %s）", len(items), proxy or "直连")
                return items
            raise RuntimeError(f"未解析出商品，代理 {proxy or '直连'} 疑似被风控")
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            logger.warning("代理 %s 采集失败（第 %d/%d 次）：%s", proxy or "直连", index, len(proxies), exc)
        finally:
            if driver is not None:
                try:
                    driver.quit()
                except Exception:  # noqa: BLE001
                    pass
    raise RuntimeError(f"Selenium 采集失败，已尝试 {len(proxies)} 个代理：{last_error}")

# -*- coding: utf-8 -*-
"""交互式导出登录态 Cookie（京东 pt_key / pt_pin 等），供 Selenium 数据源复用。

用法::

    # 1) 先看支持哪些站点
    python -X utf8 mini/export_cookies.py --list

    # 2) 弹出真实浏览器，手动登录（手机号+验证码 / APP 扫码），回到终端按回车
    python -X utf8 mini/export_cookies.py --site jd

    # 3) 按提示把 .env 改成：
    #    SELENIUM_COOKIE_FILE=data/cookies/jd.json
    #    （或把脚本打印的 "k1=v1; k2=v2" 整行贴给 SELENIUM_COOKIES）

说明：
- 浏览器默认不是无头模式；登录态同时会留在 `--profile` 指定的用户目录里，
  之后可以直接 `SELENIUM_USER_DATA_DIR=.selenium_profile` 复用，不必再导 Cookie。
- 只导出该站点域下的 Cookie，不碰其它站点；
- 京东现在多数账号登录后只发 `pt_key`（可能没有 `pt_pin`），脚本会如实报告导出了哪些。
- 导出的 Cookie 等同于登录凭证，别外传、别提交到仓库。
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hotshot.sources import selenium_source as sel  # noqa: E402

LOGIN_URLS = {
    "jd": "https://passport.jd.com/new/login.aspx",
    "taobao": "https://login.taobao.com/member/login.jhtml",
    "pdd": "https://mobile.yangkeduo.com/login.html",
}
# 登录成功才会出现的会话 Cookie 名（用于提示是否真的登上了）
SESSION_COOKIES = {
    # 京东 2024 起的新登录态是 thor / flash / light_key / pin（老账号才发 pt_key / pt_pin）
    "jd": ("pt_key", "pt_pin", "thor", "flash", "light_key", "pin", "pinId"),
    "taobao": ("cookie2", "_tb_token_", "unb"),
    "pdd": ("PDDAccessToken", "pdd_user_uin", "pdd_user_id"),
}
_KEEP_KEYS = ("name", "value", "domain", "path", "secure", "httpOnly", "expiry")


def filter_cookies(cookies: list[dict], domain: str) -> list[dict]:
    """只保留目标站点域下的 Cookie，并裁掉 WebDriver 专用字段。"""
    key = (domain or "").lstrip(".")
    kept = []
    for cookie in cookies or []:
        if key and key not in (cookie.get("domain") or ""):
            continue
        item = {k: cookie[k] for k in _KEEP_KEYS if cookie.get(k) not in (None, "")}
        if item.get("name"):
            kept.append(item)
    return kept


def cookie_header(cookies: list[dict]) -> str:
    """渲染成浏览器里复制的 "k1=v1; k2=v2" 形式。"""
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies if c.get("name"))


def session_names(cookies: list[dict], site: str) -> list[str]:
    """导出结果里命中的登录态 Cookie 名。"""
    names = {c.get("name") for c in cookies}
    return [n for n in SESSION_COOKIES.get(site, ()) if n in names]


def _default_out(site: str) -> Path:
    return ROOT / "data" / "cookies" / f"{site}.json"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="导出电商站点登录态 Cookie（Selenium）")
    parser.add_argument("--site", default="jd", choices=sorted(sel.SITE_CONFIGS),
                        help="站点：jd（默认）/ taobao / pdd")
    parser.add_argument("--profile", default=".selenium_profile",
                        help="持久化浏览器用户目录（登录一次后复用），默认 .selenium_profile")
    parser.add_argument("--out", default="", help="输出文件，默认 data/cookies/<site>.json")
    parser.add_argument("--browser", default="", help="chrome / edge（缺省自动探测）")
    parser.add_argument("--no-pause", action="store_true",
                        help="不等回车，直接导出（配合已登录的 --profile 用）")
    parser.add_argument("--wait", type=int, default=180,
                        help="非交互模式（stdin 不是终端）下自动等待登录的秒数，默认 180")
    parser.add_argument("--list", action="store_true", help="列出支持的站点后退出")
    args = parser.parse_args(argv)

    if args.list:
        for name in sorted(sel.SITE_CONFIGS):
            cfg = sel.SITE_CONFIGS[name]
            note = "robots 全站禁止（合规拦截）" if name in ("taobao", "pdd") else "robots 未声明规则"
            print(f"  {name:8s} {cfg['name']}  {note}")
        print("\n用法：python -X utf8 mini/export_cookies.py --site jd")
        return 0

    try:
        import selenium  # noqa: F401
    except ImportError:
        print("缺少 selenium：先执行 pip install selenium")
        return 2
    if not sel._browser_available():
        print("未找到 Chrome / Edge 浏览器，无法打开登录页")
        return 2

    cfg = sel.SITE_CONFIGS[args.site]
    profile = Path(args.profile)
    if not profile.is_absolute():
        profile = ROOT / profile
    profile.mkdir(parents=True, exist_ok=True)

    # 覆盖环境变量：必须可见（能手动登录）+ 持久化用户目录
    os.environ["SELENIUM_HEADLESS"] = "0"
    os.environ["SELENIUM_USER_DATA_DIR"] = str(profile)
    if args.browser:
        os.environ["SELENIUM_BROWSER"] = args.browser

    driver = sel._new_driver(None)
    try:
        driver.get(LOGIN_URLS[args.site])
        print(f"已打开 {cfg['name']} 登录页，请在浏览器窗口里完成登录"
              "（手机号+验证码 / APP 扫码，按站点要求走）。")
        if sys.stdin.isatty() and not args.no_pause:
            input("登录完成后回到这里按回车，开始导出 Cookie…")
        else:
            # 非交互（助手/脚本代跑）：自动轮询，检测到登录态就收工
            deadline = time.monotonic() + max(10, args.wait)
            last_report = 0.0
            while time.monotonic() < deadline:
                if session_names(filter_cookies(driver.get_cookies(), cfg["cookie_domain"]),
                                 args.site):
                    break
                if time.monotonic() - last_report >= 15:
                    last_report = time.monotonic()
                    print("等待登录中…（自动检测，剩余约 %d 秒）"
                          % int(deadline - time.monotonic()), flush=True)
                time.sleep(3)
            time.sleep(3)
        cookies = filter_cookies(driver.get_cookies(), cfg["cookie_domain"])
    finally:
        try:
            driver.quit()
        except Exception:  # noqa: BLE001
            pass

    if not cookies:
        print(f"没有导出到 {cfg['cookie_domain']} 域下的 Cookie —— 多半还没登录成功，重跑一次并完成登录。")
        return 1

    out = Path(args.out) if args.out else _default_out(args.site)
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")

    hit = session_names(cookies, args.site)
    print(f"导出 {len(cookies)} 个 Cookie → {out}")
    if hit:
        print(f"包含登录态：{', '.join(hit)}")
    else:
        print(f"注意：没看到 {cfg['name']} 的登录态 Cookie（{', '.join(SESSION_COOKIES[args.site])}），"
              "可能没登录成功，或该站点换了 Cookie 名。")
    print("\n下一步（.env 里选一种）：")
    print(f"  SELENIUM_COOKIE_FILE={out.relative_to(ROOT).as_posix()}")
    print("  # 或直接粘贴下面这一行到 SELENIUM_COOKIES=（Cookie 等同登录凭证，注意别外传）")
    print(f"  {cookie_header(cookies)}")
    print(f"\n登录态也已留在浏览器用户目录 {profile}；"
          "若不想导 Cookie，可设 SELENIUM_USER_DATA_DIR 指向它直接复用。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

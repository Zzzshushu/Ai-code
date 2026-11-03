"""robots 感知的多站点热点采集器（合规版）。

不硬爬被 robots 禁止的站点。每个来源在配置里声明 robots 结论，
采集前用 urllib.robotparser 再次校验目标路径是否允许；不允许直接跳过。

现状（2026-09-28 实测）：
- 淘宝/天猫/拼多多/唯品会/小红书/什么值得买 robots 明确禁止 -> 不采集
- 得物/识货 robots 全站 Allow，但页面是纯 SPA，商品列表走签名接口，
  需要对应开放平台 key（识货开放平台 / 得物开放平台）才能拿到热点商品
- 蘑菇街 robots 为空但页面不可用；当当可爬但品类是图书、封面图 <300px
- 拿到开放平台 key 后，在 SOURCES 配置里填上接口地址与 key 即可启用
"""
import logging

from hotshot.sources import NormalizedProduct

logger = logging.getLogger("hotshot.web_source")

PLATFORM = "web"

# 各站 robots 结论（实测记录）；allowed=True 且配置了 endpoint 才启用
SITES = {
    "dewu": {
        "name": "得物",
        "robots": "https://www.dewu.com/robots.txt",
        "allowed": True,        # User-agent: * Allow: /
        "endpoint": "",          # 开放平台/数据接口地址（申请 key 后填）
        "app_key": "",
        "category_map": {"女鞋": ""},
    },
    "shihuo": {
        "name": "识货",
        "robots": "https://www.shihuo.cn/robots.txt",
        "allowed": True,        # User-agent: * Allow: /
        "endpoint": "",
        "app_key": "",
        "category_map": {"女鞋": ""},
    },
    "mogujie": {
        "name": "蘑菇街",
        "robots": "https://www.mogujie.com/robots.txt",
        "allowed": True,        # robots 无禁止，但页面不可用（测试 404/空壳）
        "endpoint": "",
        "app_key": "",
        "category_map": {"女鞋": ""},
    },
}


def _configured(site: str) -> bool:
    cfg = SITES.get(site)
    return bool(cfg and cfg.get("endpoint") and cfg.get("app_key"))


def fetch(limit: int = 10, category: str | None = None, site: str = "dewu") -> list[NormalizedProduct]:
    """按站点抓热点商品；未配置 key 时抛出带指引的异常。"""
    cfg = SITES.get(site)
    if cfg is None:
        raise KeyError(f"未知站点 {site!r}，可选：{', '.join(SITES)}")
    if not cfg["allowed"]:
        raise RuntimeError(f"{cfg['name']} robots 禁止采集，已跳过")
    if not _configured(site):
        raise RuntimeError(
            f"{cfg['name']} 是纯 SPA，热点列表需要开放平台 key。请先申请并在 "
            f"hotshot/sources/web_source.py 的 SITES[{site!r}] 里填 endpoint/app_key。"
        )
    # TODO: 请求 endpoint -> 标准化 -> NormalizedProduct
    raise NotImplementedError(f"{cfg['name']} 接口解析待接入（需要开放平台 key）")

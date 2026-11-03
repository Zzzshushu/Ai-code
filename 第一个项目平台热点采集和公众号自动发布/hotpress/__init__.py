"""HotPress 素材采集包。"""
from hotpress.collectors.github import GitHubCollector
from hotpress.collectors.v2ex import V2exCollector
from hotpress.collectors.bilibili import BilibiliCollector
from hotpress.collectors.zhihu import ZhihuCollector

COLLECTORS = {
    "github": GitHubCollector,
    "v2ex": V2exCollector,
    "bilibili": BilibiliCollector,
    "zhihu": ZhihuCollector,
}

__all__ = ["COLLECTORS"]

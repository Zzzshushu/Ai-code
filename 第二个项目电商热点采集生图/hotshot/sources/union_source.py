"""官方联盟数据源（占位）：淘宝客 / 多多客。

为什么要单独留一个文件：主流电商站点要么 JS 渲染、要么 robots 明确禁止抓取，
合规且稳定的「热门商品榜单」只能来自官方开放平台，而它需要资质：

    淘宝客   https://pub.alimama.com/          taobao.tbk.dg.material.optional 等
    多多客   https://jinbao.pinduoduo.com/     pdd.ddk.goods.search 等

接入时把 fetch() 换成官方接口调用，返回 NormalizedProduct 列表即可，上层流程无需改动。

京东联盟已按此思路落地到 sources/jd_union_source.py（注册名 jd_union），可直接参考其实现。
"""
from hotshot.sources import NormalizedProduct


def fetch(limit: int = 10, category: str | None = None) -> list[NormalizedProduct]:
    raise NotImplementedError(
        "官方联盟数据源尚未接入：需要先申请淘宝客/京东联盟资质并配置 AppKey。"
        "在此之前请使用 --source csv（商品清单）驱动流程。"
    )

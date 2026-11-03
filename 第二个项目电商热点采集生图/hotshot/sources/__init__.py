"""数据源注册表：新增数据源只需实现 fetch() 并注册进来。

对齐方案第 4 节的采集器抽象：主流程不感知平台差异，只拿到标准化商品。
"""
import inspect
from dataclasses import dataclass, field


@dataclass
class NormalizedProduct:
    """标准化商品：采集阶段的统一输出。"""

    platform: str
    origin_id: str
    title: str
    site: str = ""
    image_urls: list[str] = field(default_factory=list)
    price: float | None = None
    sales: int | None = None
    shop: str = ""
    category: str = ""
    rank: int | None = None
    rank_type: str = "hot"
    url: str = ""
    heat_metrics: dict = field(default_factory=dict)


# 已注册的数据源。苏宁易购 2026-10-10 移出注册表、2026-10-12 彻底下线
# （默认值 / 借鉴式创作 / 调度任务 / 前端引用一并清理），适配器文件保留但整体不可达。
REGISTRY = ("jd_union", "taobao_union")

# 调用方没显式指定 source 时的兜底值。选淘宝客是因为它是注册表里唯一能按关键词
# 出量的源（京东联盟在本应用只开通了 goods.rank.query 榜单接口，品类靠标题粗筛）。
DEFAULT_SOURCE = "taobao_union"


def get_source(name: str):
    """按名称取数据源模块，模块需提供 fetch(limit, category=None)。"""
    if name == "jd_union":
        from hotshot.sources import jd_union_source as module
    elif name == "taobao_union":
        from hotshot.sources import taobao_union_source as module
    else:
        raise KeyError(f"未知或已下架数据源 {name!r}，当前可用：{', '.join(REGISTRY)}")
    return module


def accepts_kwarg(func, name: str) -> bool:
    """适配器签名不统一，按签名决定传不传。

    历史上只有苏宁的 fetch/fill_prices 收 sort，而苏宁已下线，因此当前两个注册源
    都不收 sort——`sort` 参数暂时是空转，保留是为了将来接入支持排序的源。
    """
    try:
        return name in inspect.signature(func).parameters
    except (TypeError, ValueError):
        return False


def fetch_items(name: str, *, limit, category=None, sort=None) -> list:
    """统一取数：sort 只在该适配器支持时传入，其余数据源行为不变。"""
    fetch = get_source(name).fetch
    if sort and accepts_kwarg(fetch, "sort"):
        return fetch(limit=limit, category=category, sort=sort)
    return fetch(limit=limit, category=category)


def fill_prices(name: str, items: list, *, sort=None) -> list:
    """可选补价：适配器没实现 fill_prices 就原样返回。"""
    fill = getattr(get_source(name), "fill_prices", None)
    if fill is None:
        return items
    if sort and accepts_kwarg(fill, "sort"):
        return fill(items, sort=sort)
    return fill(items)


def source_status(name: str) -> tuple[bool, str]:
    """数据源是否可用：模块可选实现 available() -> (bool, reason)。

    没有凭证/权限要求的数据源默认可用；京东联盟这类需要 AppKey 的会返回原因，
    供 CLI 报错与 Web 下拉框提示使用。
    """
    try:
        module = get_source(name)
    except KeyError as exc:
        return False, str(exc)
    probe = getattr(module, "available", None)
    if callable(probe):
        return probe()
    return True, ""


def registry_status() -> list[dict]:
    """全部数据源的可用状态（API / 前端下拉框用）。"""
    result = []
    for name in REGISTRY:
        available, reason = source_status(name)
        result.append({"name": name, "available": available, "reason": reason})
    return result

"""部署自检：起服务前确认这台机器能不能跑通，而且默认不花生图的钱。

    python -X utf8 -m hotshot.selftest                 # 时区 / 依赖与模型 / 库 / 数据源连通
    python -X utf8 -m hotshot.selftest --skip-sources  # 离线环境只看本机
    python -X utf8 -m hotshot.selftest --image         # 额外真调一次生图（会计费）

数据源探活只调采集接口，不写库、不调模型、不生图，所以免费；生图一定要花钱，
所以只在显式加 `--image` 时才调。每项检查互相独立（一项炸掉不掩盖其他项），
全过返回 0、有失败返回 1 —— `deploy/bootstrap.sh` 拿这个返回码当闸门，
避免「key 没填 / 权限包没开通」的机器被常驻起来后线上才报错。
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
import time
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from hotshot import guard, imagegen, sources, vlm
from hotshot.config import get as env_get
from hotshot.config import settings, timezone_hint
from hotshot.db import get_engine
from hotshot.models import product_item

# 可选增强：缺了不影响运行，只在结论里提示一句
_OPTIONAL = (
    ("cv2", "包装文字擦除退回插值填充"),
    ("langgraph", "管线退回顺序执行"),
)


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


def check_timezone() -> Check:
    """时区：调度按「本地时间」算每天 10:00 / 22:00，额度按「本地零点」切天。"""
    hours = guard.utc_offset().total_seconds() / 3600
    zone = env_get("TZ", "") or time.strftime("%Z")
    detail = f"UTC{hours:+g}（{zone}），现在 {datetime.now():%Y-%m-%d %H:%M}"
    hint = timezone_hint(hours)
    return Check("时区", hint is None, detail if hint is None else f"{detail}；{hint}")


def check_deps() -> Check:
    """依赖与模型配置：生图/视觉 key 没配就别起服务；可选增强缺了只提示。"""
    unconfigured = []
    if not imagegen.available():
        unconfigured.append("生图未配置（IMAGE_API_KEY / IMAGE_MODEL）")
    if not vlm.available():
        unconfigured.append("视觉未配置（IMAGE_API_KEY / VLM_MODEL）")
    optional = [f"{mod} 缺失（{note}）" for mod, note in _OPTIONAL
                if importlib.util.find_spec(mod) is None]
    detail = (f"Python {sys.version.split()[0]}；生图 {settings.image_model}；"
              f"视觉 {settings.vlm_model}")
    for note in unconfigured + optional:
        detail += f"；{note}"
    return Check("依赖与模型", not unconfigured, detail)


def check_db() -> Check:
    """库能连、能数出商品：库是从本机带过来的还是一台空机器，这里看得出来。"""
    engine = get_engine()
    with engine.connect() as conn:
        products = conn.execute(select(func.count()).select_from(product_item)).scalar_one()
    return Check("数据库", True, f"{settings.db_url} 读到 {products} 件商品；产物根 {settings.out_dir}")


def check_sources() -> Check:
    """注册源逐个探活：只调采集接口，不写库、不调模型、不生图，所以不花钱。"""
    parts, ok, live = [], True, 0
    for name in sources.REGISTRY:
        available, reason = sources.source_status(name)
        if not available:
            parts.append(f"{name} 未配置（{reason}）")
            continue
        started = time.monotonic()
        try:
            items = sources.fetch_items(name, limit=1, category="女鞋")
        except Exception as exc:      # noqa: BLE001 —— 探活要把任何异常变成一句可读结论
            ok = False
            parts.append(f"{name} 取数失败：{type(exc).__name__}: {exc}")
            continue
        cost = time.monotonic() - started
        if not items:
            ok = False
            parts.append(f"{name} 接口通但没返回结果（查密钥 / 权限包 / 关键词）")
            continue
        live += 1
        parts.append(f"{name} 取到 {len(items)} 条（{cost:.1f}s）：{items[0].title[:24]}")
    if not live:
        ok = False
        parts.append("没有任何数据源取到数据")
    return Check("数据源", ok, "；".join(parts))


def check_image_model() -> Check:
    """真调一次生图：会产生费用（约几分钱一张），只在 `--image` 时跑。"""
    started = time.monotonic()
    result = imagegen.generate("白色背景上一只透明玻璃水杯，电商主图，简洁干净")
    cost = time.monotonic() - started
    if not result.ok:
        return Check("生图模型", False, f"调用失败：{result.error}")
    if result.cached:
        return Check("生图模型", True, f"命中缓存（{len(result.images)} 张，{cost:.1f}s），未真实调用")
    return Check("生图模型", True, f"出图 {len(result.images)} 张，{cost:.1f}s（本次会计费）")


def run(checks) -> list[Check]:
    """逐项跑；单项异常转成失败项，不影响后面的检查。"""
    results = []
    for check in checks:
        try:
            results.append(check())
        except Exception as exc:      # noqa: BLE001
            results.append(Check(check.__name__, False, f"异常：{type(exc).__name__}: {exc}"))
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -X utf8 -m hotshot.selftest",
        description="部署自检：确认这台机器能不能跑通（默认不生图、不花钱）")
    parser.add_argument("--skip-sources", action="store_true", help="跳过数据源探活（离线环境用）")
    parser.add_argument("--image", action="store_true", help="额外真调一次生图（会产生费用）")
    args = parser.parse_args(argv)

    checks = [check_timezone, check_deps, check_db]
    if not args.skip_sources:
        checks.append(check_sources)
    if args.image:
        checks.append(check_image_model)

    results = run(checks)
    print(f"HotShot 部署自检 · {datetime.now():%Y-%m-%d %H:%M} · {settings.root}")
    for item in results:
        print(f"[{'✓' if item.ok else '✗'}] {item.name}：{item.detail}")
    failed = [item for item in results if not item.ok]
    if failed:
        print(f"结论：{len(failed)} 项未通过（{'、'.join(i.name for i in failed)}），修好后再起服务")
        return 1
    print("结论：全部通过，可以起服务（systemctl start hotshot）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

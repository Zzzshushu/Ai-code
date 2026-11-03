# -*- coding: utf-8 -*-
"""一条命令看淘宝客现在能不能跑（真网关实测，会发一次请求）。

用法
----
    python -X utf8 mini/check_taobao_union.py
    python -X utf8 mini/check_taobao_union.py --keyword 运动鞋

结论分三种：配置不全 / 权限包未授予（打印当前 scope 列表并标出目标包是否下发）/ 可以跑。

2026-10-09 实测结论（重要）：
    权限包 27939 已下发，但覆盖的是**升级版**接口；旧版
    `taobao.tbk.dg.material.optional` 依旧返回 `code=11 isv.permission-api-package-limit`。
    本数据源用的是 `...optional.upgrade`，所以这里也测升级版。
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hotshot.sources import taobao_union_source as t  # noqa: E402

# 27939「淘宝客【推广者】商品物料获取」——2026-10-09 已下发（scope 从 20 个变 21 个）
EXPECTED_PACKAGE = "27939"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="检测淘宝客数据源现在能不能真实跑通")
    parser.add_argument("--keyword", default="女鞋", help="测试用的关键词，默认「女鞋」")
    parser.add_argument("--page-size", type=int, default=5, help="取几条，默认 5")
    args = parser.parse_args(argv)

    ok, reason = t.available()
    if not ok:
        print("[不能跑] 凭证没配全：" + reason)
        return 2

    app_key = t.env_get("TAOBAO_UNION_APP_KEY")
    adzone = t.normalize_adzone_id(t.env_get("TAOBAO_UNION_ADZONE_ID"))
    print(f"app_key={app_key}  adzone_id={adzone}  关键词={args.keyword}  接口={t.METHOD}")

    try:
        rows = t._query_page(app_key, t.env_get("TAOBAO_UNION_APP_SECRET"), adzone,
                             t.DEFAULT_GATEWAY, args.keyword, 1, args.page_size)
    except Exception as exc:  # noqa: BLE001
        message = str(exc)
        print("[不能跑] " + message)
        match = re.search(r"scope ids is ([0-9 ]+)", message)
        if match:
            scopes = match.group(1).split()
            print(f"  当前应用已授权 scope 共 {len(scopes)} 个：{' '.join(scopes)}")
            print(f"  权限包 {EXPECTED_PACKAGE} 是否已下发："
                  f"{'是（若仍报此错，说明调的是旧版接口，本脚本已改用 .upgrade）' if EXPECTED_PACKAGE in scopes else '否，继续等审核'}")
        return 1

    print(f"[可以跑] 返回 {len(rows)} 条商品")
    for row in rows:
        basic = row.get("item_basic_info") or {}
        price = (row.get("price_promotion_info") or {}).get("final_promotion_price")
        print("  -", str(basic.get("title"))[:36], "| ¥", price,
              "| 淘客销量", basic.get("tk_total_sales"), "| 年销", basic.get("annual_vol"),
              "| 店", str(basic.get("shop_title"))[:10])
    print("下一步：Web 数据源选「淘宝客」，或 python -m hotshot.cli --source taobao_union --limit 5")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
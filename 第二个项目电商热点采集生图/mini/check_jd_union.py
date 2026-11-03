# -*- coding: utf-8 -*-
"""一条命令看京东联盟现在能不能跑（真网关实测，会发一次请求）。

用法
----
    python -X utf8 mini/check_jd_union.py
    python -X utf8 mini/check_jd_union.py --category 女鞋 --rank 200008 --sort 1

走的接口是 `jd.union.open.goods.rank.query`（联盟实时热销榜）——
`jd.union.open.goods.query`（按关键词搜）在本应用**未开通**，调用会返回 403。
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hotshot.sources import jd_union_source as j  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="检测京东联盟数据源现在能不能真实跑通")
    parser.add_argument("--category", default="女鞋", help="要粗筛的品类，默认「女鞋」")
    parser.add_argument("--rank", type=int, default=j.DEFAULT_RANK_ID,
                        help="榜单ID，默认 200008（时尚生活）")
    parser.add_argument("--sort", type=int, default=j.DEFAULT_SORT_TYPE,
                        help="1=2小时榜 2=高佣榜 3=24小时榜，默认 1")
    parser.add_argument("--size", type=int, default=10, help="取几条，默认 10")
    args = parser.parse_args(argv)

    ok, reason = j.available()
    if not ok:
        print("[不能跑] 凭证没配全：" + reason)
        return 2

    app_key = j.env_get("JD_UNION_APP_KEY")
    print(f"app_key={app_key}  接口={j.METHOD}")
    print(f"榜单={args.rank}（{j.RANK_NAMES.get(args.rank, '未知')}）  "
          f"排序={args.sort}（{j.SORT_TYPES.get(args.sort, '未知')}）  品类={args.category}")

    try:
        rows = j._query_rank(app_key, j.env_get("JD_UNION_APP_SECRET"),
                             j.env_get("JD_UNION_GATEWAY") or j.DEFAULT_GATEWAY,
                             args.rank, args.sort, 1, max(1, min(20, args.size)))
    except Exception as exc:  # noqa: BLE001
        print("[不能跑] " + str(exc))
        return 1

    hit = [r for r in rows if j.matches_category(str(r.get("skuName") or ""), args.category)]
    print(f"[可以跑] 本页返回 {len(rows)} 条，其中匹配「{args.category}」{len(hit)} 条")
    for row in rows:
        pp = row.get("purchasePriceInfo") or {}
        mark = "✓" if j.matches_category(str(row.get("skuName") or ""), args.category) else " "
        print(" %s %-34s | 到手价 %-8s 基准价 %-8s 佣金 %-5s%% 评论 %s" % (
            mark, str(row.get("skuName"))[:34], pp.get("purchasePrice"), row.get("wlprice"),
            row.get("commissionShare"), row.get("comments")))
    print("下一步：Web 数据源选「京东联盟」，或 python -m hotshot.cli --source jd_union --limit 5")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
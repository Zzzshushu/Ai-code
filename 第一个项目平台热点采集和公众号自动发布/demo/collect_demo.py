"""HotPress 素材采集 Demo —— 从四个平台拉热点并打印字段，供对照建表。

仅作采集合规性/字段探针用途：
- GitHub: 官方 Search API（可选 GITHUB_TOKEN 环境变量提高额度）
- V2EX:   官方 /topics/hot.json
- B 站:   公开热门接口（非官方）
- 知乎:   公开热榜接口（非官方）

运行:  python collect_demo.py [--platform github,v2ex,bilibili,zhihu] [--limit N]
"""

import argparse
import json
import os
import sys
import time
import argparse

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0.0.0 Safari/537.36 HotPress/0.1 (+demo)")

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept": "application/json"})


def pprint_fields(label, items, sample_first):
    print("=" * 70)
    print(f"[{label}] 共 {len(items)} 条")
    if not items:
        print("  (空)")
        return items
    # 汇总所有顶层字段键
    keys = []
    for it in items:
        if isinstance(it, dict):
            for k in it.keys():
                if k not in keys:
                    keys.append(k)
    print(f"  顶层字段({len(keys)}): {keys}")
    print("-" * 70)
    # 打印前 sample_first 条的完整 JSON
    for i, it in enumerate(items[:sample_first], 1):
        print(f"--- 第 {i} 条原始 JSON ---")
        print(json.dumps(it, ensure_ascii=False, indent=2, default=str))
    return items


# ---------------- GitHub ----------------
def collect_github(limit):
    token = os.environ.get("GITHUB_TOKEN", "")
    h = SESSION.headers.copy()
    if token:
        h["Authorization"] = f"Bearer {token}"
    # 关键词订阅示例：热门技术仓库，按星数排序
    url = "https://api.github.com/search/repositories"
    params = {
        "q": "language:python created:>2025-08-01",
        "sort": "stars",
        "order": "desc",
        "per_page": limit,
    }
    r = requests.get(url, params=params, headers=h, timeout=30)
    r.raise_for_status()
    data = r.json()
    items = data.get("items", [])
    pprint_fields("GitHub Search API", items, sample_first=2)
    return items


# ---------------- V2EX ----------------
def collect_v2ex(limit):
    # 官方 API，返回热门话题
    r = requests.get("https://www.v2ex.com/api/topics/hot.json", timeout=30)
    r.raise_for_status()
    items = r.json()[:limit]
    pprint_fields("V2EX /topics/hot.json", items, sample_first=2)
    return items


# ---------------- Bilibili ----------------
def collect_bilibili(limit):
    # 公开热门视频接口（非官方）。字段可能随平台调整。
    url = "https://api.bilibili.com/x/web-interface/popular"
    params = {"ps": limit, "pn": 1}
    r = requests.get(url, params=params, headers={"User-Agent": UA}, timeout=30)
    r.raise_for_status()
    data = r.json()
    items = (data.get("data") or {}).get("list") or []
    pprint_fields("Bilibili /x/web-interface/popular", items, sample_first=2)
    return items


# ---------------- Zhihu ----------------
def collect_zhihu(limit):
    # 公开热榜接口（非官方）。字段可能随平台调整。
    url = "https://api.zhihu.com/topstory/hot-list"
    headers = {"User-Agent": UA, "Referer": "https://www.zhihu.com/"}
    r = requests.get(url, params={"limit": limit}, headers=headers, timeout=30)
    r.raise_for_status()
    data = r.json()
    items = (data.get("data") or [])[:limit]
    pprint_fields("Zhihu /topstory/hot-list", items, sample_first=2)
    return items


COLLECTORS = {
    "github": collect_github,
    "v2ex": collect_v2ex,
    "bilibili": collect_bilibili,
    "zhihu": collect_zhihu,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", default="github,v2ex,bilibili,zhihu",
                    help="逗号分隔平台: github,v2ex,bilibili,zhihu")
    ap.add_argument("--limit", type=int, default=10)
    args = ap.parse_args()

    plats = [p.strip().lower() for p in args.platform.split(",") if p.strip()]
    for p in plats:
        if p not in COLLECTORS:
            print(f"未知平台: {p}")
            sys.exit(2)

    for p in plats:
        print("\n>>> 开始采集:", p)
        try:
            COLLECTORS[p](args.limit)
        except Exception as e:
            print(f"[{p}] 采集失败: {type(e).__name__}: {e}")
        time.sleep(1.2)  # 简单限速


if __name__ == "__main__":
    main()

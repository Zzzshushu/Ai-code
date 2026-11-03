# -*- coding: utf-8 -*-
"""把库里的商品 + 主图导成「竞品调研台账」（CSV），并打上同源组 ID。

用法
----
    python -X utf8 mini/build_ledger.py
    python -X utf8 mini/build_ledger.py --threshold 4      # 聚类阈值调严
    python -X utf8 mini/build_ledger.py --role main        # 只聚主图（默认）

产出（`output/ledger/`）：
    hotshot_ledger_{时间}_products.csv   一行一商品
    hotshot_ledger_{时间}_images.csv     一行一图

指标语义（别读错）：
- 「同源组ID」有值 = 指纹命中，这些图是同一套素材。组内**跨了 2 个以上商品**时
  才算「同源铺货」——同一商品自己的重复图不算同源。
- 「未命中（不代表不同源）」= 算过了，确实没组。同款各自拍摄本来就不会命中，
  那是「同款不同图」，要靠标题/属性文本聚类，不在本期范围。
- 「未计算（文件缺失）」= 本地文件没了/打不开，指纹压根没算。**别把它读成未命中**：
  一个是「算过没组」，一个是「没算」，混在一起会让排查白花时间。
  这两态 + 「无主图可算」是三种不同的空值，列里都写明。

性能：DCT 指纹要读本地文件现算，随库增长线性变慢；结果缓存在
`output/ledger/hash_cache.json`（失效判据：文件 mtime + size），`--no-cache` 可强制重算。
"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import text
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hotshot import clustering, db, exporter  # noqa: E402
from hotshot.config import settings  # noqa: E402
from hotshot.imageops import phash_dct  # noqa: E402

ALGORITHM_LABELS = {"dct": "DCT-pHash", "ahash": "aHash"}

# 「同源组ID」是**三态**，别把第三态并进「未命中」——
# 那会把「算过了确实没组」和「压根没算」混成一个值，几百条记录之后会浪费排查时间。
NOTE_NO_IMAGE = "无主图可算"
NOTE_NOT_COMPUTED = exporter.NOT_COMPUTED_NOTE
NOTE_UNMATCHED = exporter.UNMATCHED_NOTE

# DCT 指纹要读本地文件现算（库里只有 aHash），随库增长会线性变慢。
# 加一层 sidecar 缓存：key 用「相对路径」，失效判据用 mtime + size，
# 不动库、不做迁移。文件被替换/重导 -> mtime 或 size 变 -> 自动重算。
HASH_CACHE_NAME = "hash_cache.json"

QUERY = text("""
    select p.id as product_id, p.platform, p.site, p.origin_id, p.title, p.price,
           p.sales, p.shop, p.category, p.url, p.collection_date, p.heat_metrics,
           p.match_score, p.analysis_detail,
           p.selection_detail,
           i.id as image_id, i.role, i.phash, i.local_path, i.source_url,
           i.width, i.height, i.bytes, i.status
      from product_item p
      left join product_image i on i.product_id = p.id
     order by p.id, i.id
""")

QUERY_SINCE = text("""
    select p.id as product_id, p.platform, p.site, p.origin_id, p.title, p.price,
           p.sales, p.shop, p.category, p.url, p.collection_date, p.heat_metrics,
           p.match_score, p.analysis_detail,
           p.selection_detail,
           i.id as image_id, i.role, i.phash, i.local_path, i.source_url,
           i.width, i.height, i.bytes, i.status
      from product_item p
      left join product_image i on i.product_id = p.id
     where p.collected_at >= :since
     order by p.id, i.id
""")


def parse_since(text) -> datetime | None:
    """`2026-10-01` 或相对天数 `7d` -> naive datetime；空值返回 None。

    增量导出用：每天跑只出新增，不必重建全量。
    """
    raw = (text or "").strip()
    if not raw:
        return None
    relative = re.fullmatch(r"(\d+)d", raw)
    if relative:
        return datetime.now() - timedelta(days=int(relative.group(1)))
    try:
        return datetime.strptime(raw, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"--since 只接受 YYYY-MM-DD 或 Nd（如 7d），收到 {raw!r}") from exc


def load_rows(engine, since: datetime | None = None) -> list[dict]:
    with engine.connect() as conn:
        if since is None:
            return [dict(row._mapping) for row in conn.execute(QUERY)]
        return [dict(row._mapping) for row in conn.execute(QUERY_SINCE, {"since": since})]


def hash_cache_path():
    return exporter.ledger_dir() / HASH_CACHE_NAME


def load_cache(path=None) -> dict:
    path = path or hash_cache_path()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - 缓存坏了不该拖垮导出，重算即可
        return {}


def save_cache(cache: dict, path=None) -> None:
    path = Path(path or hash_cache_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


def attach_hash(rows, algorithm: str, *, cache=None, use_cache: bool = True) -> dict:
    """按所选算法给每条图片行填 `hash_value`，并记 `hash_state`（三态判据）。

    `product_image.phash` 存的是 aHash，库里没有 DCT 指纹，所以 DCT 只能从本地文件现算——
    不改库、不做迁移。行的状态必须是三种之一，不能都塌成「空字符串」：
      - `ok`          有指纹，能参与聚类
      - `missing_file` 本地文件找不到（清理/换路径后很常见）
      - `failed`      文件在但打不开/解码失败
    返回各状态计数，供调用方如实汇报，而不是只报一个「算了 N 张」。
    """
    stats = {"computed": 0, "cached": 0, "missing_file": 0, "failed": 0}
    if use_cache and cache is None:
        cache = load_cache()
    cache = cache if cache is not None else {}
    for row in rows:
        if row.get("image_id") is None:
            continue
        if algorithm == "ahash":
            # aHash 直接取库里的列，不碰磁盘；库里没指纹就没有可比性
            value = row.get("phash") or ""
            row["hash_value"] = value
            row["hash_state"] = "ok" if value else "failed"
            continue
        rel = row.get("local_path") or ""
        path = (settings.root / rel) if rel else None
        if path is None or not path.exists():
            row["hash_value"] = ""
            row["hash_state"] = "missing_file"
            stats["missing_file"] += 1
            continue
        try:
            stat = path.stat()
        except OSError:
            row["hash_value"] = ""
            row["hash_state"] = "missing_file"
            stats["missing_file"] += 1
            continue
        entry = cache.get(rel)
        if entry and entry.get("mtime") == stat.st_mtime \
                and entry.get("size") == stat.st_size and entry.get("dct"):
            row["hash_value"] = entry["dct"]
            row["hash_state"] = "ok"
            stats["cached"] += 1
            continue
        try:
            value = phash_dct(Image.open(path).convert("RGB"))
        except Exception:  # noqa: BLE001 - 单张坏图不该拖垮整次导出
            row["hash_value"] = ""
            row["hash_state"] = "failed"
            stats["failed"] += 1
            continue
        cache[rel] = {"mtime": stat.st_mtime, "size": stat.st_size, "dct": value}
        row["hash_value"] = value
        row["hash_state"] = "ok"
        stats["computed"] += 1
    if use_cache:
        save_cache(cache)
    return stats


def hash_state(row) -> str:
    """行的指纹状态；旧调用方没带 `hash_state` 时按有没有指纹回推。"""
    state = row.get("hash_state")
    if state:
        return state
    return "ok" if row.get("hash_value") else "missing_file"


def build(rows, threshold: int, min_group: int, algorithm: str = "dct"):
    products: dict = {}
    images: list[dict] = []
    for row in rows:
        product_id = row["product_id"]
        products.setdefault(product_id, {"product_id": product_id, "images": 0,
                                         "mains": [], "base": row})
        if row.get("image_id") is None:
            continue
        products[product_id]["images"] += 1
        images.append(row)
        if (row.get("role") or "main") == "main" and (row.get("status") or "ok") == "ok" \
                and row.get("hash_value"):
            products[product_id]["mains"].append(row["image_id"])
        if (row.get("role") or "main") == "main" and (row.get("status") or "ok") == "ok":
            # 主图数量（不管指纹算没算出来）——用来区分「没图」和「有图但没算出来」
            products[product_id].setdefault("main_total", 0)
            products[product_id]["main_total"] += 1

    # 只把主图里状态正常的图送进聚类：详情图多为长条拼图，会被 phash 的 resize((8,8)) 压扁，
    # 失败图/缺指纹图没有可比性，硬塞进去只会制造假组。
    clusterable = [row for row in images
                   if (row.get("role") or "main") == "main"
                   and (row.get("status") or "ok") == "ok" and row.get("hash_value")]
    groups = clustering.assign_groups(clusterable, id_key="image_id", phash_key="hash_value",
                                      threshold=threshold, min_size=min_group)

    # 组 -> 涉及的商品集合（判断「同源铺货」要跨商品）
    group_products: dict = {}
    image_product = {row["image_id"]: row["product_id"] for row in images}
    for image_id, label in groups.items():
        group_products.setdefault(label, set()).add(image_product.get(image_id))
    group_peers = {label: len(members) for label, members in group_products.items()}

    spec = f"{ALGORITHM_LABELS.get(algorithm, algorithm)} t={threshold}"
    product_rows, image_rows = [], []
    for product_id, info in products.items():
        labels = sorted({groups[image_id] for image_id in info["mains"] if image_id in groups})
        peers = max((group_peers[label] for label in labels), default=1)
        source = any(group_peers[label] >= 2 for label in labels)
        if source:
            note = f"指纹命中：与另外 {peers - 1} 个商品共用同一套素材（同源铺货，非竞品）"
        elif not info.get("main_total"):
            note = NOTE_NO_IMAGE
        elif not info["mains"]:
            note = NOTE_NOT_COMPUTED
        else:
            note = NOTE_UNMATCHED
        product_rows.append({**info["base"],
                             "main_image_count": len(info["mains"]),
                             "image_count": info["images"],
                             "source_group_ids": "|".join(labels),
                             "source_group_peers": peers if source else "",
                             "hash_spec": spec,
                             "source_note": note})

    for row in images:
        label = groups.get(row["image_id"], "")
        peers = group_peers.get(label, 0)
        clusterable = (row.get("role") or "main") == "main" \
            and (row.get("status") or "ok") == "ok"
        if not clusterable:
            note = "非主图/失败图（不参与聚类）"
        elif label:
            note = f"同源素材（组内 {peers} 个商品）" if peers >= 2 else "同商品内重复图"
        elif hash_state(row) == "ok":
            note = NOTE_UNMATCHED
        else:
            note = NOTE_NOT_COMPUTED
        image_rows.append({**row, "hash_algorithm": ALGORITHM_LABELS.get(algorithm, algorithm),
                           "hash_value": row.get("hash_value") or "",
                           "hash_spec": spec,
                           "source_group_id": label, "source_note": note})
    return product_rows, image_rows, groups


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="导出带同源组 ID 的竞品调研台账")
    parser.add_argument("--hash", choices=("dct", "ahash"), default="dct",
                        help="指纹算法：dct 用 phash_dct（2026-10-07 标定 AUC 0.9991，默认）；"
                             "ahash 用库里存的 phash（AUC 0.9846，正例长尾差）")
    parser.add_argument("--threshold", type=int, default=None,
                        help="汉明距离阈值，默认按算法取标定值："
                             f"dct={clustering.THRESHOLD_DCT_TIGHT}（台账用紧点）、"
                             f"ahash={clustering.DEFAULT_THRESHOLD}；越大并组越激进")
    parser.add_argument("--min-group", type=int, default=2, help="成组最小图片数，默认 2")
    parser.add_argument("--since", default="",
                        help="增量导出：只导该时间之后采集的（YYYY-MM-DD 或 7d 这类相对天数）")
    parser.add_argument("--no-cache", action="store_true",
                        help="忽略 DCT 指纹 sidecar 缓存，全部重新计算")
    args = parser.parse_args(argv)

    try:
        since = parse_since(args.since)
    except ValueError as exc:
        print(f"[参数错误] {exc}")
        return 2

    rows = load_rows(db.get_engine(), since)
    if not rows:
        print(f"[空] {since} 之后没有采集到商品。" if since
              else "[空] 库里没有商品，先跑一次采集再导台账。")
        return 0

    threshold = args.threshold if args.threshold is not None else (
        clustering.THRESHOLD_DCT_TIGHT if args.hash == "dct" else clustering.DEFAULT_THRESHOLD)
    hash_stats = attach_hash(rows, args.hash, use_cache=not args.no_cache)

    product_rows, image_rows, groups = build(rows, threshold, args.min_group,
                                             algorithm=args.hash)
    prefix = "ledger" if since is None else f"ledger_since_{args.since}"
    products_csv, images_csv = exporter.export_ledger(product_rows, image_rows, prefix=prefix)

    stats = clustering.summarize(image_rows, groups, id_key="image_id")
    cross = sum(1 for group in {groups[i] for i in groups}
                if len({r["product_id"] for r in image_rows
                        if groups.get(r["image_id"]) == group}) >= 2)
    print(f"商品 {len(product_rows)} 个，图片 {stats['total_images']} 张"
          f"（可聚类 {stats['comparable_images']} 张）")
    if since is not None:
        print(f"增量窗口：collected_at >= {since:%Y-%m-%d %H:%M:%S}")
    print(f"同源组 {stats['groups']} 个，覆盖 {stats['grouped_images']} 张，"
          f"最大组 {stats['largest_group']} 张；其中**跨商品**同源组 {cross} 个")
    basis = ("标定紧点：误判 0.0064（95%CI 0.0027~0.0149，in-sample）"
             if args.hash == "dct" else "未标定兜底，别当指标引用")
    print(f"指纹 {ALGORITHM_LABELS.get(args.hash, args.hash)}，阈值 {threshold}（{basis}），"
          f"成组最小 {args.min_group} 张")
    if args.hash == "dct":
        print(f"DCT 指纹：现算 {hash_stats['computed']} 张，缓存命中 {hash_stats['cached']} 张"
              f"（库表只存 aHash，未改库）")
    if hash_stats["missing_file"] or hash_stats["failed"]:
        print(f"[注意] 本地文件缺失 {hash_stats['missing_file']} 张、打不开 "
              f"{hash_stats['failed']} 张，已标为「{NOTE_NOT_COMPUTED}」"
              "（与「未命中」不是一回事）")
    print("商品台账:", products_csv)
    print("图片台账:", images_csv)
    print("提示：留空只代表「指纹未命中」，不代表不同源；同款不同拍要靠文本聚类。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

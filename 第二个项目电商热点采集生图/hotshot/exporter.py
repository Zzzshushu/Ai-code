"""导出：把产物（默认仅人工审核通过的）打包成 zip，内含清单与溯源信息。

方案第 8/9 节的 export 节点 / `/assets/export` 落地实现：
- 产物文件放 `images/`，文件名 `{asset_id}_{scene}_{variant}.png`
- 根目录 `manifest.json` 记录每张图的商品标题、来源链接、模型、提示词、成本、审核状态

注意：图片只写本地文件，不改变数据库。
"""
import json
import csv
import zipfile
from datetime import datetime
from pathlib import Path

from hotshot.config import settings
from hotshot import revenue

MANIFEST_NAME = "manifest.json"

# ---------------------------------------------------------------- 竞品调研台账
#
# 与 zip 导出并列的第二条产物：**可分析的台账**而不只是一堆图。
# 列名用中文，直接给 Excel / 分析师看；数据来源由调用方拼好（见 mini/build_ledger.py）。
#
# 「同源组ID」是**三态**，不是两态。把第三态并进「未命中」会把「算过了没组」
# 和「压根没算」混成一个值，几百条记录之后（清理/路径变更）会浪费排查时间：
#   - `G01` 这类 = 指纹命中，两店共用同一套素材 → 同一供应链 / 分销体系
#   - 未命中     = **算过了，确实没组；不等于不同源**（同款各自拍摄本来就不会命中）
#   - 未计算     = 本地文件缺失/打不开，指纹根本没算出来
# 列名一旦被读成「同款」，结论就会系统性偏，所以注释必须跟着列一起留。
# 佣金列：由 build_ledger_rows 从行的 heat_metrics 自动摊平（见 _revenue_fields），
# 调用方不用自己算，免得台账与页面两处口径不一致。
REVENUE_LEDGER_COLUMNS = (
    ("revenue_commission_yuan", "单件佣金(元)"),
    ("revenue_rate_pct", "佣金率(%)"),
    ("revenue_volume", "销量代理"),
    ("revenue_volume_basis", "销量口径"),
    ("revenue_scale_yuan", "佣金规模(元)"),
    ("revenue_scale_note", "佣金规模口径"),
)

# 选品分列：同样由 build_ledger_rows 从行里自动摊平（见 _selection_fields）。
# 空值 = 还没跑过分析，**不是 0 分**——台账里空着才看得出「这件还没打分」。
SELECTION_LEDGER_COLUMNS = (
    ("match_score", "选品分"),
    ("selection_note", "选品分说明"),
)

LEDGER_PRODUCT_COLUMNS = (
    ("platform", "平台"),
    ("site", "站点"),
    ("origin_id", "商品ID"),
    ("title", "标题"),
    ("price", "价格"),
    ("sales", "销量"),
    *REVENUE_LEDGER_COLUMNS,
    *SELECTION_LEDGER_COLUMNS,
    ("shop", "店铺"),
    ("category", "类目"),
    ("url", "商品链接"),
    ("collection_date", "采集日期"),
    ("image_count", "图片总数"),
    ("main_image_count", "主图数"),
    ("source_group_ids", "同源组ID"),
    ("source_group_peers", "同源组内商品数"),
    ("hash_spec", "阈值版本"),
    ("source_note", "同源说明"),
)

LEDGER_IMAGE_COLUMNS = (
    ("platform", "平台"),
    ("origin_id", "商品ID"),
    ("image_id", "图片ID"),
    ("role", "角色"),
    ("width", "宽"),
    ("height", "高"),
    ("bytes", "字节"),
    ("hash_algorithm", "哈希算法"),
    ("hash_value", "指纹"),
    ("hash_spec", "阈值版本"),
    ("source_group_id", "同源组ID"),
    ("source_note", "同源说明"),
    ("local_path", "本地路径"),
    ("source_url", "源图URL"),
)

# 三态：命中 -> 组 ID；未命中 -> UNMATCHED_NOTE；未计算 -> NOT_COMPUTED_NOTE
UNMATCHED_NOTE = "未命中（不代表不同源）"
NOT_COMPUTED_NOTE = "未计算（文件缺失）"


def exports_dir() -> Path:
    path = settings.out_dir / "exports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _safe(value, fallback: str = "x") -> str:
    text = "".join(ch for ch in str(value or "") if ch.isalnum() or ch in "-_")
    return text[:40] or fallback


def build_manifest(rows) -> list[dict]:
    """产物行（含商品字段）-> 清单条目。"""
    stamp = datetime.now().isoformat(timespec="seconds")
    items = []
    for row in rows:
        items.append({
            "asset_id": row.get("asset_id"),
            "product_id": row.get("product_id"),
            "product_title": row.get("title"),
            "product_url": row.get("url"),
            "platform": row.get("platform"),
            "site": row.get("site"),
            "category": row.get("category"),
            "scene": row.get("scene"),
            "scene_label": row.get("scene_label"),
            "variant": row.get("variant"),
            "model": row.get("model"),
            "ref_variant": row.get("ref_variant"),
            "size": row.get("size"),
            "quality_score": float(row["quality_score"]) if row.get("quality_score") is not None else None,
            "cost": float(row["cost"]) if row.get("cost") is not None else None,
            "review_status": row.get("review_status"),
            "review_note": row.get("review_note"),
            "prompt": row.get("prompt"),
            "file": None,
            "exported_at": stamp,
        })
    return items


def export_zip(rows, prefix: str = "batch") -> tuple[Path, int]:
    """把产物行打包成 zip，返回 (zip 路径, 实际张数)。缺文件的条目自动跳过。"""
    entries = []
    for row in rows:
        rel = row.get("local_path")
        if not rel:
            continue
        src = settings.root / rel
        if not src.exists():
            continue
        entries.append((row, src))
    if not entries:
        raise ValueError("没有可导出的产物文件")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = exports_dir() / f"hotshot_{_safe(prefix, 'batch')}_{ts}.zip"
    manifest = build_manifest([row for row, _ in entries])

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for item, (row, src) in zip(manifest, entries):
            name = f"images/{row['asset_id']}_{_safe(row.get('scene'))}_{_safe(row.get('variant'))}{src.suffix or '.png'}"
            zf.write(src, arcname=name)
            item["file"] = name
        zf.writestr(MANIFEST_NAME, json.dumps(
            {"exported_at": datetime.now().isoformat(timespec="seconds"),
             "count": len(manifest), "items": manifest},
            ensure_ascii=False, indent=2))
    return out_path, len(manifest)


def ledger_dir() -> Path:
    path = settings.out_dir / "ledger"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _pick(row, key):
    get = row.get if isinstance(row, dict) else (lambda k, r=row: getattr(r, k, None))
    value = get(key)
    return "" if value is None else value


def _revenue_fields(row) -> dict:
    """把 heat_metrics 里的佣金口径摊平成台账列（口径说明见 hotshot/revenue.py）。

    `revenue_scale_note` 不是多余的：京东不返回销量，只有累计评论数，
    乘出来的规模是代理估计值——不标出来就会被当成「一年赚这么多」。
    """
    metrics = revenue.metrics(row.get("heat_metrics"))
    if metrics["scale_yuan"] is None:
        note = ""
    else:
        note = "代理估计（该源不返回销量）" if metrics["scale_is_proxy"] else "真实销量口径"
    return {
        "revenue_commission_yuan": metrics["commission_yuan"],
        "revenue_rate_pct": metrics["rate_pct"],
        "revenue_volume": metrics["volume"],
        "revenue_volume_basis": metrics["volume_basis"],
        "revenue_scale_yuan": metrics["scale_yuan"],
        "revenue_scale_note": note,
    }


def _selection_fields(row) -> dict:
    """把选品分与它的口径说明摊平成台账列（算式见 hotshot/selection.py）。

    说明列优先透传打分时记的 `note`：缺佣金 / 没卖点这类「分数只由部分因子算出来」的情况
    必须跟着分一起走，否则分析师会把一个只由卖点算出的分当成完整口径去比佣金。
    """
    score = row.get("match_score")
    detail = row.get("selection_detail")
    if isinstance(detail, (str, bytes, bytearray)):     # 裸 SQL 查出来是 JSON 文本
        try:
            detail = json.loads(detail)
        except (TypeError, ValueError):
            detail = None
    if not isinstance(detail, dict):
        detail = {}
    if score is None:
        note = "未算过选品分（点页面「重算选品分」可回填）"
    else:
        note = detail.get("note") or f"算式 v{detail.get('version', '?')}"
    try:
        value = float(score) if score is not None else None
    except (TypeError, ValueError):
        value = None
    return {"match_score": value, "selection_note": note}


def build_ledger_rows(rows, columns) -> list[dict]:
    """把调用方拼好的行按 `columns`(english_key, 中文表头) 映射成台账行。

    行里带 `heat_metrics` / `match_score` / `analysis_detail` 时会自动补上佣金列与选品分列；
    调用方只负责把这几列查出来。裸 SQL 查出来的 JSON 列是文本，`revenue._as_dict` 与下面的
    `_selection_fields` 都认（2026-10-12 之前没认，台账的佣金列一直是空的）。
    """
    result = []
    for row in rows:
        if isinstance(row, dict):
            row = {**row, **_revenue_fields(row), **_selection_fields(row)}
        result.append({header: _pick(row, key) for key, header in columns})
    return result


def _write_csv(path: Path, columns, rows) -> Path:
    # utf-8-sig：Excel 直接双击打开不乱码
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([header for _, header in columns])
        for row in rows:
            writer.writerow([row.get(header, "") for _, header in columns])
    return path


def export_ledger(product_rows, image_rows, prefix: str = "ledger") -> tuple[Path, Path]:
    """导出竞品调研台账（商品级 + 图片级各一份 CSV），返回两个路径。

    故意不写 xlsx：项目当前不依赖 openpyxl，而 CSV 已能被 Excel 直接打开。
    真正需要多 sheet 时再引入 openpyxl，别为一个格式把主流程卡住。
    """
    products = build_ledger_rows(product_rows, LEDGER_PRODUCT_COLUMNS)
    images = build_ledger_rows(image_rows, LEDGER_IMAGE_COLUMNS)
    if not products and not images:
        raise ValueError("没有可导出的台账数据")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    stem = f"hotshot_{_safe(prefix, 'ledger')}_{ts}"
    products_path = _write_csv(ledger_dir() / f"{stem}_products.csv",
                               LEDGER_PRODUCT_COLUMNS, products)
    images_path = _write_csv(ledger_dir() / f"{stem}_images.csv",
                             LEDGER_IMAGE_COLUMNS, images)
    return products_path, images_path

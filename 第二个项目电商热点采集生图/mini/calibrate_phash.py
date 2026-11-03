# -*- coding: utf-8 -*-
"""同源聚类哈希标定：真图负例 + 合成正例，用 AUC / ROC 给出**按用途定的**工作点。

为什么不是「推荐阈值：X」
------------------------
同一个哈希服务两个代价结构相反的用途，阈值不一样：

| 用途 | 漏判(FN)代价 | 误判(FP)代价 | 误判预算 |
|------|--------------|--------------|----------|
| 参考图池塌缩（给 VLM 的参考图去同源） | **高**：同源素材占满参考位 → VLM 总结出的是某一家供应商的修图风格 | 低：少一个参考位 | 松，5% |
| 台账「同源组ID」 | 低 | **高**：把两家独立竞品标成同源 → 竞品阵列判断错误 | 紧，1% |

**误判预算才是把两个工作点分开的旋钮**，不是召回目标。上一版两个点都按「召回 >= 95%」
推，结果两个值挤在紧端（14/16），参考图池等于没放松。改成各报预算后差距才出来。

脚本输出 AUC + ROC 表 + 两个工作点，以及**两个口径结论不同的那段**（待确认带），
不做强行二分类；另外体检一条召回下限，够不到就报冲突，不静默略过。

统计口径（容易被低报，务必照抄）
--------------------------------
- 误判率/召回一律给 **Wilson 95% 置信区间**。40 张基准图只有 780 对负例，
  「误判 4/780 = 0.51%」的真实上界是 1.31%——点估计会低报到 CI 上界的 1/2.6。
- 阈值是**在同一批数据上拟合又评估**的（in-sample），CI 不含拟合偏差。
- 负例只来自单一数据源单一类目（苏宁女鞋），跨源/跨类目会整体平移，
  所以必须用 `--holdout` 换类目只验证不拟合，否则阈值等于绑定在这一个域上。

样本口径
--------
- **负例必须是真图、且同类目**：跨类目负例太容易，会把结论做乐观。默认从苏宁搜索页
  现采（`--harvest`，只写 `output/calibration_samples/`，**不写库**）。
- **正例是合成的**：原图 + JPEG q75 / 亮度 ±8% / 缩放 0.9·1.1 / WebP q80 /
  裁剪 10% / 裁剪+水印 / 加白边重排版。后三种是「难正例」——同源素材在平台之间
  流转时被再加工，正是这些变换让 aHash 失效。
- 口径提醒：合成正例仍无法覆盖真实的重设计/换背景，所以正例召回是**下界参考**，
  不能当成「真实同源一定命中」的证明。

用法
----
    python -X utf8 mini/calibrate_phash.py --harvest 40
    python -X utf8 mini/calibrate_phash.py --images "output/products/*/main_*.jpg"
    python -X utf8 mini/calibrate_phash.py --harvest 40 --keywords "女鞋,单鞋"
"""
import argparse
import glob
import io
import sys
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from hotshot import clustering, db, imageops  # noqa: E402
from hotshot.config import settings  # noqa: E402
from hotshot.imageops import phash, phash_dct  # noqa: E402

MIN_SIDE = 200
HASH_NAMES = ("aHash", "DCT-pHash")
ROC_MAX = 40
ROC_STEP = 2

# 两个用途各自能承受的**误判预算**（这才是把两个工作点分开的旋钮），
# 外加一条召回下限做体检：预算放宽后如果连下限都够不到，说明这个哈希在这批数据上不行。
#
# 上一版把两个点都按「召回 >= 95%」推，结果两个值挤在紧端（14/16）——
# 参考图池本该更激进却没激进，等于没分开。改成各自报预算后：
#   台账（误判代价高）：1%  -> DCT t=17，召回 0.980
#   参考图池（漏判代价高）：5% -> DCT t=22，召回 0.998
TIGHT_FPR = 0.01
LOOSE_FPR = 0.05
RECALL_FLOOR = 0.95

SAMPLE_CAVEAT = ("正例是合成的（未覆盖真实重设计/换背景），召回只是下界参考；"
                 "负例若来自单一数据源，也只代表该源的商品分布。")


# ---------------------------------------------------------------- 正例构造

def _watermark(image: Image.Image) -> Image.Image:
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    width, height = image.size
    draw.text((width * 0.05, height * 0.88), "SAMPLE", fill=(255, 255, 255, 110))
    draw.rectangle((width * 0.6, height * 0.05, width * 0.95, height * 0.12),
                   fill=(255, 255, 255, 60))
    return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")


def _crop(image: Image.Image, ratio: float = 0.10) -> Image.Image:
    width, height = image.size
    dx, dy = int(width * ratio / 2), int(height * ratio / 2)
    return image.crop((dx, dy, width - dx, height - dy))


def _reflow(image: Image.Image, ratio: float = 0.06) -> Image.Image:
    """平台常见「加白边重排版」。"""
    width, height = image.size
    inner = image.resize((max(1, int(width * (1 - 2 * ratio))),
                          max(1, int(height * (1 - 2 * ratio)))), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    canvas.paste(inner, ((width - inner.width) // 2, (height - inner.height) // 2))
    return canvas


def variants(image: Image.Image) -> list[tuple[str, Image.Image]]:
    """一张基准图的变换集合：前六种是「易正例」，后三种是「难正例」。"""
    out: list[tuple[str, Image.Image]] = [("原图", image)]

    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=75)
    buffer.seek(0)
    out.append(("JPEG q75", Image.open(buffer).convert("RGB")))

    for label, factor in (("亮度 +8%", 1.08), ("亮度 -8%", 0.92)):
        out.append((label, ImageEnhance.Brightness(image).enhance(factor)))

    for label, scale in (("缩放 0.9x", 0.9), ("缩放 1.1x", 1.1)):
        size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
        out.append((label, image.resize(size, Image.Resampling.LANCZOS)))

    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=80)
    buffer.seek(0)
    out.append(("WebP q80", Image.open(buffer).convert("RGB")))

    cropped = _crop(image)
    out.append(("裁剪 10%", cropped))
    out.append(("裁剪 10% + 水印", _watermark(cropped)))
    out.append(("加白边重排版", _reflow(image)))
    return out


def hashes_of(image: Image.Image, dct_method: str = "median") -> dict:
    return {"aHash": phash(image), "DCT-pHash": phash_dct(image, method=dct_method)}


# ---------------------------------------------------------------- 统计

def _average_ranks(values) -> list[float]:
    """带并列的平均秩（AUC 用 Mann-Whitney U 口径，必须处理并列）。"""
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    index = 0
    while index < len(order):
        end = index
        while end + 1 < len(order) and values[order[end + 1]] == values[order[index]]:
            end += 1
        average = (index + end) / 2 + 1
        for position in range(index, end + 1):
            ranks[order[position]] = average
        index = end + 1
    return ranks


def auc(positives, negatives):
    """同源距离比非同源更小的概率；1.0 完美可分，0.5 等于瞎猜。"""
    if not positives or not negatives:
        return None
    ranks = _average_ranks(list(positives) + list(negatives))
    n_pos, n_neg = len(positives), len(negatives)
    rank_sum = sum(ranks[:n_pos])
    # Mann-Whitney U 的原式算的是 P(正例 > 负例)，这里要的是 P(正例 < 负例)，取补
    greater = (rank_sum - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)
    return round(1 - greater, 4)


def _median(values):
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return round((ordered[middle - 1] + ordered[middle]) / 2, 1)


def roc_table(positives, negatives, limit: int = ROC_MAX, step: int = ROC_STEP) -> list[dict]:
    """阈值 -> (召回, 误判率)。阈值越大越松：召回升、误判也升。"""
    rows = []
    for threshold in range(0, limit + 1, step):
        recall = sum(1 for value in positives if value <= threshold) / len(positives) \
            if positives else 0.0
        fpr = sum(1 for value in negatives if value <= threshold) / len(negatives) \
            if negatives else 0.0
        rows.append({"threshold": threshold, "recall": round(recall, 3),
                     "fpr": round(fpr, 3)})
    return rows


def wilson(successes: int, total: int, z: float = 1.96) -> list:
    """Wilson 95% 置信区间。

    小样本必须用它：400 正例 / 780 负例这种量级下，点估计 0.5% 的真实上界可能到 1.3%。
    把点估计当硬指标写进文档就是过度承诺——写「≤X%（95%CI 上界）」才算数。
    """
    if total <= 0:
        return [0.0, 1.0]
    p = successes / total
    denom = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denom
    half = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def evaluate_at(positives, negatives, threshold: int) -> dict:
    """在（另一批）数据上评估给定阈值：召回 / 误判率 + 置信区间。"""
    pos = [value for value in positives if value <= threshold]
    neg = [value for value in negatives if value <= threshold]
    return {
        "threshold": threshold,
        "recall": round(len(pos) / len(positives), 4) if positives else None,
        "recall_ci": wilson(len(pos), len(positives)) if positives else None,
        "fpr": round(len(neg) / len(negatives), 4) if negatives else None,
        "fpr_ci": wilson(len(neg), len(negatives)) if negatives else None,
    }


def operating_points(positives, negatives) -> dict:
    """按两个用途各自的误判预算定工作点，并给出两者口径不一致的「待确认带」。

    阈值越大越松（距离 <= 阈值 才并组），所以**预算越宽、阈值越高、召回越高**：
    - `tight`：台账口径（误判 <= `TIGHT_FPR`）。控的是假组，值是满足预算的最大阈值。
    - `loose`：参考图池口径（误判 <= `LOOSE_FPR`）。怕的是漏并，值同样是满足预算的最大阈值。
    正常情况下 `loose > tight`，中间 `(tight, loose)` 就是**两个用途会给出不同结论的区间**：
    参考图池会把它当同源合并，台账不会。这段不强行二分类，标成「待确认」让人自己看。

    同时给出 `floor`：满足召回下限的最小阈值。若 `floor > tight`，说明连台账预算都撑不到
    召回下限——那是真冲突，要报告，不能静默按 `band=None` 糊过去。
    """
    result = {"loose": None, "tight": None, "floor": None, "band": None, "conflict": None,
              "loose_recall": None, "loose_ci": None, "loose_fpr": None, "loose_recall_ci": None,
              "tight_recall": None, "tight_recall_ci": None,
              "tight_fpr": None, "tight_ci": None}
    if not positives or not negatives:
        return result

    def max_threshold_within(fpr_budget: float):
        for threshold in range(64, -1, -1):
            fpr = sum(1 for value in negatives if value <= threshold) / len(negatives)
            if fpr <= fpr_budget:
                return threshold
        return None

    result["tight"] = max_threshold_within(TIGHT_FPR)
    result["loose"] = max_threshold_within(LOOSE_FPR)
    for threshold in range(0, 65):
        recall = sum(1 for value in positives if value <= threshold) / len(positives)
        if recall >= RECALL_FLOOR:
            result["floor"] = threshold
            break

    for label in ("tight", "loose"):
        threshold = result[label]
        if threshold is None:
            continue
        hits = sum(1 for value in positives if value <= threshold)
        misses = sum(1 for value in negatives if value <= threshold)
        result[f"{label}_recall"] = round(hits / len(positives), 4)
        result[f"{label}_fpr"] = round(misses / len(negatives), 4)
        result[f"{label}_recall_ci"] = wilson(hits, len(positives))
        result[f"{label}_ci"] = wilson(misses, len(negatives))

    if result["tight"] is not None and result["loose"] is not None \
            and result["tight"] + 2 <= result["loose"]:
        result["band"] = (result["tight"] + 1, result["loose"] - 1)
    if result["floor"] is not None and result["tight"] is not None:
        result["conflict"] = result["floor"] > result["tight"]
    return result


def summarize(name, positives, negatives) -> dict:
    return {"name": name, "positives": len(positives), "negatives": len(negatives),
            "pos_median": _median(positives), "neg_median": _median(negatives),
            "pos_max": max(positives) if positives else None,
            "neg_min": min(negatives) if negatives else None,
            "auc": auc(positives, negatives),
            "points": operating_points(positives, negatives)}


# ---------------------------------------------------------------- 采样

def harvest(count: int, keywords: list[str], out_dir: Path) -> list[Path]:
    """从苏宁搜索页现采同类目主图（只落盘，不写库），当负例样本。"""
    from hotshot.sources import suning_source

    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    seen: set = set()
    for keyword in keywords:
        if len(saved) >= count:
            break
        try:
            rows = suning_source.fetch(limit=min(24, count), category=keyword)
        except Exception as exc:  # noqa: BLE001
            print(f"  [跳过] {keyword} 搜索失败：{exc}")
            continue
        for row in rows:
            if len(saved) >= count:
                break
            url = row.image_urls[0]
            if url in seen:
                continue
            seen.add(url)
            try:
                image = imageops.load_image(imageops.fetch_bytes(url), min_side=MIN_SIDE)
            except Exception as exc:  # noqa: BLE001
                print(f"  [跳过] 下载失败 {exc}")
                continue
            path = out_dir / f"{keyword}_{len(saved) + 1:03d}.jpg"
            image.save(path, "JPEG", quality=95)
            saved.append(path)
            print(f"  [{len(saved):>3}/{count}] {image.size[0]}x{image.size[1]}  {keyword}")
    return saved


def images_from_db() -> list[Path]:
    from sqlalchemy import text

    sql = text("""
        select local_path from product_image
         where status = 'ok' and coalesce(role, 'main') = 'main'
           and local_path is not null and local_path <> ''
         order by id
    """)
    with db.get_engine().connect() as conn:
        return [settings.root / row[0] for row in conn.execute(sql)]


def load_images(paths) -> list[tuple[Path, Image.Image]]:
    loaded = []
    for path in paths:
        path = Path(path)
        if not path.exists():
            continue
        try:
            image = Image.open(path).convert("RGB")
        except Exception as exc:  # noqa: BLE001
            print(f"  [跳过] 打不开 {path}: {exc}")
            continue
        if min(image.size) < MIN_SIDE:
            print(f"  [跳过] 短边 < {MIN_SIDE}px：{path}")
            continue
        loaded.append((path, image))
    return loaded


def collect(loaded, dct_method: str = "median"):
    positives = {name: [] for name in HASH_NAMES}
    negatives = {name: [] for name in HASH_NAMES}
    detail = []
    base_hashes = []
    for path, image in loaded:
        base = hashes_of(image, dct_method)
        base_hashes.append(base)
        for label, variant in variants(image):
            variant_hash = hashes_of(variant, dct_method)
            for name in HASH_NAMES:
                gap = clustering.distance(base[name], variant_hash[name])
                if gap is not None:
                    positives[name].append(gap)
                    detail.append((path.name, label, name, gap))
    for index, left in enumerate(base_hashes):
        for right in base_hashes[index + 1:]:
            for name in HASH_NAMES:
                gap = clustering.distance(left[name], right[name])
                if gap is not None:
                    negatives[name].append(gap)
    return positives, negatives, detail


# ---------------------------------------------------------------- 报告

def render_report(stats, positives, negatives, source: str, holdout=None) -> str:
    lines = [f"# 同源聚类哈希标定报告（{datetime.now().isoformat(timespec='seconds')}）", "",
             f"- 样本来源：{source}",
             f"- 正例口径：原图 + 8 种变换（JPEG/亮度/缩放/WebP/裁剪/裁剪+水印/加白边重排版）", ""]
    lines += ["## 判别力（AUC）", "",
              "| 哈希 | 正例中位 | 负例中位 | 正例最大 | 负例最小 | AUC |", "|---|---|---|---|---|---|"]
    for row in stats:
        lines.append(f"| {row['name']} | {row['pos_median']} | {row['neg_median']} | "
                     f"{row['pos_max']} | {row['neg_min']} | **{row['auc']}** |")
    for row in stats:
        label = row["name"]
        points = row["points"]
        band = points["band"] or "无（两个口径给出同一阈值，无需人工判）"
        ci = lambda pair, digits: f"（95%CI {pair[0]:.{digits}f}~{pair[1]:.{digits}f}）" if pair else ""
        lines += ["", f"## {label} 工作点", "",
                  f"- 紧（台账同源组ID，误判预算 <= {TIGHT_FPR:.1%}）：阈值 {points['tight']}，"
                  f"误判 {points['tight_fpr']}{ci(points['tight_ci'], 4)}，"
                  f"召回 {points['tight_recall']}",
                  f"- 松（参考图池塌缩，误判预算 <= {LOOSE_FPR:.0%}）：阈值 {points['loose']}，"
                  f"误判 {points['loose_fpr']}，召回 {points['loose_recall']}"
                  f"{ci(points['loose_recall_ci'], 3)}",
                  f"- 召回下限 {RECALL_FLOOR:.0%} 需阈值 >= {points['floor']}，"
                  + ("**与台账预算冲突**（台账阈值够不到召回下限，须放宽其一）"
                     if points["conflict"] else "在台账预算内可达"),
                  f"- 待确认带（两个口径结论不同）：{band}", "",
                  "| 阈值 | 召回 | 误判率 |", "|---|---|---|"]
        for point in roc_table(positives[label], negatives[label], limit=32):
            lines.append(f"| {point['threshold']} | {point['recall']:.3f} | {point['fpr']:.3f} |")
    lines += ["", "## 统计限度", "",
              "- 阈值是在**同一批**数据上拟合又评估的（in-sample），上面的 CI 只覆盖抽样误差、"
              "不含拟合偏差；真实误判率上界可能到 CI 上端。**不要把 CI 下端当指标写进文档。**",
              "- 负例来自单一数据源单一类目，跨源/跨类目分布会整体平移，用 `--holdout` 验。",
              f"- 阈值只在「{source}」这个域上成立；换源/换类目要重标定，"
              "台账里的「阈值版本」列用来回溯每行是按哪一版阈值分组的。"]
    if holdout:
        lines += ["", f"## 跨域验证（holdout：{holdout['source']}，只验证不参与拟合）", "",
                  "| 哈希 | 工作点 | 阈值 | 召回 | 召回 95%CI | 误判 | 误判 95%CI |",
                  "|---|---|---|---|---|---|---|"]
        for name, entry in holdout["rows"].items():
            for kind, label in (("tight", "紧"), ("loose", "松")):
                item = entry.get(kind)
                if not item:
                    continue
                lines.append(f"| {name} | {label} | {item['threshold']} | "
                             f"{item['recall']:.3f} | {item['recall_ci'][0]:.3f}~{item['recall_ci'][1]:.3f} | "
                             f"{item['fpr']:.3f} | {item['fpr_ci'][0]:.3f}~{item['fpr_ci'][1]:.3f} |")
        lines += ["",
                  f"- 验证集规模：正例 {holdout['sizes'][0]} 对 / 负例 {holdout['sizes'][1]} 对。"]
    best = max(stats, key=lambda row: row["auc"] or 0)
    lines += ["", "## 结论", "",
              f"- AUC 更高的是 **{best['name']}**（{best['auc']}）；"
              f"存量 `clustering.DEFAULT_THRESHOLD = {clustering.DEFAULT_THRESHOLD}` 是 aHash 口径，"
              "换哈希后必须重新标定。", f"- 口径：{SAMPLE_CAVEAT}"]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="标定同源聚类哈希（aHash vs DCT-pHash）")
    parser.add_argument("--harvest", type=int, default=0,
                        help="先从苏宁搜索页现采 N 张同类目主图当负例（只落盘，不写库）")
    parser.add_argument("--keywords", default="女鞋,单鞋",
                        help="采样关键词，逗号分隔（默认 女鞋,单鞋）")
    parser.add_argument("--images", default="", help="图片 glob（默认取库里已落盘的主图）")
    parser.add_argument("--dct-method", choices=("median", "mean"), default="median",
                        help="DCT 指纹的阈值方式（默认 median）")
    parser.add_argument("--holdout", type=int, default=0,
                        help="第二批验证样本数：**只验证不参与拟合**，用来测阈值能否跨域迁移")
    parser.add_argument("--holdout-keywords", default="男鞋",
                        help="验证样本关键词，默认 男鞋（换类目才测得出迁移性）")
    parser.add_argument("--no-report", action="store_true", help="只打印，不写报告文件")
    args = parser.parse_args(argv)

    if args.harvest:
        out_dir = settings.out_dir / "calibration_samples"
        print(f"从苏宁现采 {args.harvest} 张同类目主图 -> {out_dir}")
        paths = harvest(args.harvest, [k.strip() for k in args.keywords.split(",") if k.strip()],
                        out_dir)
        source = f"苏宁现采 {len(paths)} 张（关键词 {args.keywords}）"
    elif args.images:
        pattern = args.images if Path(args.images).is_absolute() \
            else str(settings.root / args.images)
        paths = [Path(item) for item in sorted(glob.glob(pattern, recursive=True))]
        source = f"glob {args.images}"
    else:
        paths = images_from_db()
        source = "库中已落盘主图"

    print(f"\n基准图候选 {len(paths)} 张（来源：{source}）")
    loaded = load_images(paths)
    if len(loaded) < 2:
        print("[样本不足] 至少需要 2 张基准图才能统计负例。加 --harvest 40 采一批。")
        return 1

    positives, negatives, detail = collect(loaded, args.dct_method)
    stats = [summarize(name, positives[name], negatives[name]) for name in HASH_NAMES]

    print(f"基准图 {len(loaded)} 张 → 正例 {len(positives['aHash'])} 对，"
          f"负例 {len(negatives['aHash'])} 对")
    print(f"{'哈希':<12}{'正例中位':>9}{'负例中位':>9}{'正例max':>8}{'负例min':>8}{'AUC':>8}")
    for row in stats:
        print(f"{row['name']:<12}{row['pos_median']:>9}{row['neg_median']:>9}"
              f"{row['pos_max']:>8}{row['neg_min']:>8}{row['auc']:>8}")
    for row in stats:
        points = row["points"]
        print(f"\n[{row['name']}] 紧(误判<={TIGHT_FPR:.1%})={points['tight']}  "
              f"松(误判<={LOOSE_FPR:.0%})={points['loose']}  待确认带={points['band']}")
        if points["tight_ci"]:
            print(f"    紧点误判 {points['tight_fpr']:.4f}"
                  f"（95%CI {points['tight_ci'][0]:.4f}~{points['tight_ci'][1]:.4f}）"
                  f"  召回 {points['tight_recall']:.3f}")
        if points["loose_ci"]:
            print(f"    松点误判 {points['loose_fpr']:.4f}"
                  f"（95%CI {points['loose_ci'][0]:.3f}~{points['loose_ci'][1]:.3f}）"
                  f"  召回 {points['loose_recall']:.3f}"
                  f"（95%CI {points['loose_recall_ci'][0]:.3f}~{points['loose_recall_ci'][1]:.3f}）")
        print(f"    召回下限 {RECALL_FLOOR:.0%} 需阈值 >= {points['floor']}"
              + ("  ← 与台账预算冲突，须放宽其一"
                 if points["conflict"] else "  （台账预算内可达）"))
        for point in roc_table(positives[row["name"]], negatives[row["name"]]):
            if point["threshold"] > 32:
                break
            bar = "#" * int(point["recall"] * 20)
            print(f"    t={point['threshold']:>2}  召回 {point['recall']:.3f} {bar:<20} "
                  f"误判 {point['fpr']:.3f}")

    best = max(stats, key=lambda row: row["auc"] or 0)
    print("\n注意：阈值是在**同一批**数据上拟合又评估的（in-sample），上面的 CI 不含拟合偏差，"
          "真实误判率上界可能到 CI 上端；要测跨域迁移请加 --holdout 40。")
    print(f"\n结论：AUC 更高的是 {best['name']}（{best['auc']}）")
    print(f"[口径] {SAMPLE_CAVEAT}")
    if len(negatives["aHash"]) < 200:
        print(f"[提醒] 负例只有 {len(negatives['aHash'])} 对，统计意义偏弱；"
              "建议 --harvest 40 以上。")

    holdout = None
    if args.holdout:
        h_dir = settings.out_dir / "calibration_samples_holdout"
        print(f"\n[跨域验证] 现采 {args.holdout} 张「{args.holdout_keywords}」-> {h_dir}")
        h_paths = harvest(args.holdout,
                          [k.strip() for k in args.holdout_keywords.split(",") if k.strip()],
                          h_dir)
        h_loaded = load_images(h_paths)
        if len(h_loaded) < 2:
            print("[跨域验证] 样本不足，跳过。")
        else:
            h_pos, h_neg, _ = collect(h_loaded, args.dct_method)
            holdout = {"source": f"{args.holdout_keywords} {len(h_loaded)} 张",
                       "rows": {}, "sizes": (len(h_pos["aHash"]), len(h_neg["aHash"]))}
            for row in stats:
                entry = {}
                for kind in ("tight", "loose"):
                    threshold = row["points"][kind]
                    if threshold is not None:
                        entry[kind] = evaluate_at(h_pos[row["name"]], h_neg[row["name"]],
                                                  threshold)
                holdout["rows"][row["name"]] = entry
            for name, entry in holdout["rows"].items():
                for kind, label in (("tight", "紧点"), ("loose", "松点")):
                    item = entry.get(kind)
                    if not item:
                        continue
                    print(f"  {name} {label} t={item['threshold']:<3}"
                          f" 召回 {item['recall']:.3f}"
                          f"（CI {item['recall_ci'][0]:.3f}~{item['recall_ci'][1]:.3f}）"
                          f" 误判 {item['fpr']:.3f}"
                          f"（CI {item['fpr_ci'][0]:.3f}~{item['fpr_ci'][1]:.3f}）")
            print(f"  （验证集：正例 {holdout['sizes'][0]} 对 / 负例 {holdout['sizes'][1]} 对；"
                  "样本越小 CI 越宽，别拿单点下结论）")

    if not args.no_report:
        out_dir = settings.out_dir / "ledger"
        out_dir.mkdir(parents=True, exist_ok=True)
        report = out_dir / f"hash_calibration_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
        report.write_text(render_report(stats, positives, negatives, source, holdout=holdout),
                          encoding="utf-8")
        print("报告:", report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

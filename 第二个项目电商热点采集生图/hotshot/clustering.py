# -*- coding: utf-8 -*-
"""图片同源聚类：把「同一套素材被多店复用」的图自动归组。

概念边界（别被误读，命名一律用「同源」不用「同款」）
--------------------------------------------------
- 指纹命中 = **同源**：两家店共用一套图 → 同一供应链 / 分销体系，
  商业信号是「价格战风险高、无差异化」。
- 指纹不命中 **不等于** 不同款：同一款商品各自拍摄本来就不会命中，
  那种「同款不同图」才是真竞品，得靠标题 / 属性等文本聚类去关联（本期不做）。
  所以本模块只输出**命中的同源组**，未命中一律留空，调用方不得把
  「留空」解释成「不同源」。
- 组 ID 每次运行临时生成（`G01` / `G02`…），**不落库**，避免一次误判污染长期数据。

指纹与阈值
----------
- 指纹默认用 `hotshot.imageops.phash_dct()`：32×32 DCT 取左上 8×8 低频（去掉 DC），
  63 bit / 16 位十六进制。`phash()`（8×8 aHash）保留给旧调用方，聚类不再用它。
- 为什么换：2026-10-07 用 40 张真图（400 正例 / 780 负例，正例含裁剪/水印/重排版）
  实测，两者 AUC 分别为 0.9846 / 0.9991；差距在**正例长尾**——aHash 的难正例距离能到
  37（≈瞎猜），DCT 最高 24。aHash 拿全图均值当阈值，白底商品图会被大面积高亮拉高均值，
  难正例直接判丢。这不是调参能救的，是阈值机制的问题。
- 标定是 **in-sample**（同一批 40 张既拟合又评估），且负例只来自苏宁女鞋一个域，
  跨源/跨类目分布会整体平移；换源或换类目后请重跑 `mini/calibrate_phash.py --holdout`。
  文档里引用误判率必须带 Wilson 置信区间（`mini/calibrate_phash.py wilson()`），
  小样本下点估计会低报到 CI 上界的 1/2.6。
- 长条详情图会被 `phash()` 内部的 `resize((8, 8))` 压扁，宽高比信息全丢，
  所以聚类**只对主图做**；详情图要先按宽度切片再逐段算指纹（本期不做）。

复杂度：两两比对 O(n²)。本项目量级（几百到几千张主图）可接受；
若上到几万张，需要先按指纹前若干位分桶再做组内比对。
"""
import logging

logger = logging.getLogger("hotshot.clustering")

# aHash 64bit 的保守阈值（未标定时的兜底）
DEFAULT_THRESHOLD = 6
#
# 2026-10-07 用真实数据标定（40 张苏宁女鞋主图 → 400 正例 / 780 负例，
# 正例含裁剪/水印/重排版，见 mini/calibrate_phash.py）：
#   aHash     AUC 0.9846，紧点(误判<=1%) 召回仅 92.2%
#   DCT-pHash AUC 0.9991，紧点(误判<=1%) 召回 98.0%
# 差距主要在**正例长尾**：aHash 的难正例距离能到 37（等于瞎猜），DCT 最高 24。
# 所以聚类改用 `imageops.phash_dct()`，并按用途分两个工作点（阈值是用途决定的）：
#
# 两个工作点按**各自可承受的误判预算**定，而不是按同一个召回目标取两端——
# 上一版把两者都按「召回 >= 95%」推，结果两个值挤在紧端（14/16），
# 参考图池本该更激进却没激进，等于没分开。
#
# 紧：台账「同源组ID」。误判代价高（把两家独立竞品标成同源 → 竞品阵列判断错误），
#     预算 误判 <= 1%。实测 17：召回 0.980，误判 0.0064（95%CI 0.0027~0.0149）。
THRESHOLD_DCT_TIGHT = 17
# 松：参考图池塌缩。漏判代价高（同源素材占满参考位 → VLM 只学到一家供应商的修图风格），
#     预算放宽到 误判 <= 5%。实测 23：召回 0.998，误判 0.0462。
#     多并进 ~4% 的无关配对，换来正例长尾少漏 4 个百分点，对参考池是划算的。
# 两个口径结论不同的那段是 (18, 22)——参考池会并、台账不会，不强行二分类。
THRESHOLD_DCT_LOOSE = 23
GROUP_PREFIX = "G"


def to_bits(value: str | None) -> int | None:
    """十六进制指纹 -> 整数；空值/非法值返回 None（视为不可比）。"""
    text = (value or "").strip()
    if not text:
        return None
    try:
        return int(text, 16)
    except ValueError:
        return None


def distance(left: str | None, right: str | None) -> int | None:
    """两个指纹的汉明距离；长度不一致或任一非法时返回 None。"""
    left_bits, right_bits = to_bits(left), to_bits(right)
    if left_bits is None or right_bits is None:
        return None
    if len((left or "").strip()) != len((right or "").strip()):
        return None
    return bin(left_bits ^ right_bits).count("1")


class _UnionFind:
    """并查集（路径压缩）：把距离达标的图连成连通分量。"""

    def __init__(self, keys):
        self._parent = {key: key for key in keys}

    def find(self, key):
        root = key
        while self._parent[root] != root:
            root = self._parent[root]
        while self._parent[key] != root:
            self._parent[key], key = root, self._parent[key]
        return root

    def union(self, left, right):
        left_root, right_root = self.find(left), self.find(right)
        if left_root != right_root:
            self._parent[right_root] = left_root


def assign_groups(records, *, phash_key: str = "phash", id_key: str = "id",
                  threshold: int = DEFAULT_THRESHOLD, min_size: int = 2) -> dict:
    """给一批图记录打「同源组 ID」。

    - `records`：可迭代的 dict / 行对象，需含 `id_key`（唯一标识）与 `phash_key`。
    - 指纹缺失、非法、长度不一致的图**不参与**聚类，也不会被并进任何组。
    - 只返回**规模 >= `min_size`** 的组（默认 2，即「至少两张图同源」才叫同源），
      未命中的图不出现在返回值里。
    - 组 ID 稳定规则：按组内图片数降序，同样多则按该组首张图的出现顺序，编号 `G01` 起。
    """
    items = []
    for record in records:
        get = record.get if isinstance(record, dict) else (lambda key, r=record: getattr(r, key, None))
        record_id = get(id_key)
        phash = get(phash_key)
        if record_id is None or to_bits(phash) is None:
            continue
        items.append((record_id, str(phash).strip()))

    if len(items) < max(2, min_size):
        return {}

    finder = _UnionFind([record_id for record_id, _ in items])
    for index, (left_id, left_hash) in enumerate(items):
        for right_id, right_hash in items[index + 1:]:
            gap = distance(left_hash, right_hash)
            if gap is not None and gap <= threshold:
                finder.union(left_id, right_id)

    buckets: dict = {}
    for order, (record_id, _) in enumerate(items):
        buckets.setdefault(finder.find(record_id), []).append((order, record_id))

    sizes = [(len(members), min(order for order, _ in members), root)
             for root, members in buckets.items()]
    sizes.sort(key=lambda item: (-item[0], item[1]))

    groups: dict = {}
    label_index = 0
    for size, _, root in sizes:
        if size < max(2, min_size):
            continue
        label_index += 1
        label = f"{GROUP_PREFIX}{label_index:02d}"
        for _, record_id in sorted(buckets[root]):
            groups[record_id] = label
    return groups


def summarize(records, groups: dict, *, id_key: str = "id") -> dict:
    """给台账 / 日志用的汇总：总图数、参与聚类的图数、组数、最大组规模。"""
    total = 0
    comparable = 0
    for record in records:
        total += 1
        get = record.get if isinstance(record, dict) else (lambda key, r=record: getattr(r, key, None))
        if to_bits(get("phash")) is not None:
            comparable += 1
    counters: dict = {}
    for label in groups.values():
        counters[label] = counters.get(label, 0) + 1
    return {
        "total_images": total,
        "comparable_images": comparable,
        "groups": len(counters),
        "grouped_images": len(groups),
        "largest_group": max(counters.values()) if counters else 0,
    }


def _medoid(members, hashes) -> object:
    """组内到其余成员距离之和最小的那张；并列取先出现的（members 保序）。"""
    best, best_cost = members[0], None
    for left in members:
        cost = 0
        for right in members:
            if right is left:
                continue
            gap = distance(hashes[left], hashes[right])
            # 长度不一致/非法按最大距离算：宁可不当代表，也别赌它是中心
            cost += 64 if gap is None else gap
        if best_cost is None or cost < best_cost:
            best, best_cost = left, cost
    return best


def collapse(records, *, phash_key: str = "phash", id_key: str = "id",
             threshold: int = THRESHOLD_DCT_LOOSE, min_size: int = 2) -> list[dict]:
    """参考图池塌缩：一组同源图只留**一张代表图**，并带上组规模。

    与 `assign_groups` 的差别在**未命中怎么处理**：
    - `assign_groups` 服务台账，未命中不进返回值（宁可漏标，不可乱标）。
    - `collapse` 服务「喂给 VLM 的参考池」，未命中/指纹缺失的图**原样保留**——
      参考池宁可多留一张，也不能因为算不出指纹就把有效参考图丢掉。

    代表图取 **medoid**（组内到其余成员距离之和最小），不取销量最高：
    销量最高的那张往往恰恰是促销叠字最狠、水印最大、裁剪最激进的版本，
    把它送进参考池，VLM 学到的会是「爆款要加满促销字」——那是这家店的选择，
    不是市场规律。medoid 更接近这套素材的规范形态。

    返回按输入顺序排列的 `[{"id", "members", "size", "group"}]`，
    组内代表图的位置就是它原本出现的位置；`size` 是给调用方做元数据用的
    （「此图代表 N 个在售商品」本身就是热度信号，塌缩时不该连信号一起丢掉）。
    """
    items = []
    for record in records:
        get = record.get if isinstance(record, dict) else (lambda key, r=record: getattr(r, key, None))
        record_id = get(id_key)
        if record_id is None:
            continue
        items.append((record_id, str(get(phash_key) or "").strip()))

    groups = assign_groups([{"id": record_id, "phash": fingerprint}
                            for record_id, fingerprint in items
                            if to_bits(fingerprint) is not None],
                           phash_key="phash", id_key="id",
                           threshold=threshold, min_size=min_size)
    hashes = {record_id: fingerprint for record_id, fingerprint in items}
    buckets: dict = {}
    for record_id, _ in items:
        label = groups.get(record_id)
        if label is not None:
            buckets.setdefault(label, []).append(record_id)

    entries = []
    for record_id, _ in items:
        label = groups.get(record_id)
        if label is None:
            entries.append({"id": record_id, "members": [record_id], "size": 1, "group": None})
            continue
        members = buckets[label]
        if record_id != _medoid(members, hashes):
            continue                      # 组内非代表图：不进参考池
        entries.append({"id": record_id, "members": members,
                        "size": len(members), "group": label})
    return entries

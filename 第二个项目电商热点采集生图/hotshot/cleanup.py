# -*- coding: utf-8 -*-
"""删除采集数据：商品及其图片、快照、元素、生图产物（含磁盘文件）。

这是「用户后悔采集」的出口，所以：
- 数据库行与磁盘文件一起删（否则会留下孤儿文件，越积越多）；
- 删之前先把要删的东西统计出来（返回 counts），页面能先告诉用户会删多少；
- 文件路径一律校验落在 settings.root 内，避免误删工作区外的文件。
"""
import logging
from pathlib import Path

from sqlalchemy import delete, select

from hotshot.config import settings
from hotshot.models import (element_suitability, generated_asset, product_element,
                            product_image, product_item, product_snapshot)

logger = logging.getLogger("hotshot.cleanup")

# 子表：都挂 product_id
CHILD_TABLES = (product_image, product_element, element_suitability,
                product_snapshot, generated_asset)
# 带文件路径的列（删行前先收集）
FILE_COLUMNS = {
    product_image: ("local_path", "thumb_path", "clean_path", "cutout_path"),
    generated_asset: ("local_path", "thumb_path"),
}


def _resolve(rel_path: str) -> Path | None:
    """把相对路径解析成绝对路径；不在工作区内就拒绝（不删）。"""
    text = str(rel_path or "").strip()
    if not text:
        return None
    root = Path(settings.root).resolve()
    path = Path(text)
    if not path.is_absolute():
        path = root / text
    try:
        resolved = path.resolve()
    except OSError:
        return None
    if root != resolved and root not in resolved.parents:
        logger.warning("拒绝删除工作区外的文件：%s", resolved)
        return None
    return resolved


def _collect_files(conn, table, ids) -> list[Path]:
    if not ids:
        return []
    columns = [table.c[name] for name in FILE_COLUMNS.get(table, ())]
    if not columns:
        return []
    rows = conn.execute(select(*columns).where(table.c.product_id.in_(tuple(ids)))).all()
    paths = []
    for row in rows:
        for value in row:
            resolved = _resolve(value)
            if resolved is not None:
                paths.append(resolved)
    return paths


def preview(engine, ids=None, *, category=None, only_without_image=False) -> dict:
    """统计将要删除的数据量（不删）。ids 为空时按 category/条件筛。"""
    targets = _target_products(engine, ids=ids, category=category,
                               only_without_image=only_without_image)
    if not targets:
        return {"products": 0, "images": 0, "elements": 0, "snapshots": 0, "generated": 0}
    with engine.connect() as conn:
        inlist = tuple(targets)
        def count(table):
            return conn.execute(select(table.c.id).where(
                table.c.product_id.in_(inlist))).fetchall().__len__()
        return {"products": len(targets), "images": count(product_image),
                "elements": count(product_element) + count(element_suitability),
                "snapshots": count(product_snapshot), "generated": count(generated_asset)}


def _target_products(engine, *, ids=None, category=None, only_without_image=False) -> list[int]:
    with engine.connect() as conn:
        if ids:
            rows = conn.execute(select(product_item.c.id).where(
                product_item.c.id.in_(tuple(ids)))).fetchall()
            return [row[0] for row in rows]
        stmt = select(product_item.c.id)
        if category:
            stmt = stmt.where(product_item.c.category == category)
        if only_without_image:
            have = select(product_image.c.product_id).where(product_image.c.status == "ok")
            stmt = stmt.where(product_item.c.id.not_in(have))
        return [row[0] for row in conn.execute(stmt).fetchall()]


def delete_products(engine, ids=None, *, category=None, only_without_image=False,
                    remove_files=True) -> dict:
    """删除商品及其关联数据（含磁盘文件）。返回删除计数与文件数。"""
    targets = _target_products(engine, ids=ids, category=category,
                               only_without_image=only_without_image)
    result = {"products": 0, "images": 0, "elements": 0, "snapshots": 0,
              "generated": 0, "files": 0, "file_missing": 0}
    if not targets:
        return result
    inlist = tuple(targets)
    with engine.connect() as conn:
        files = []
        if remove_files:
            for table in CHILD_TABLES:
                files += _collect_files(conn, table, inlist)
    # 先删行再删文件：删行成功但文件删除失败，最多留个孤儿文件，
    # 反过来会留下「有行无文件」的坏数据。
    with engine.begin() as conn:
        for table in CHILD_TABLES:
            count = conn.execute(delete(table).where(
                table.c.product_id.in_(inlist))).rowcount or 0
            key = {product_image: "images", product_element: "elements",
                   element_suitability: "elements", product_snapshot: "snapshots",
                   generated_asset: "generated"}[table]
            result[key] += count
        result["products"] = conn.execute(delete(product_item).where(
            product_item.c.id.in_(inlist))).rowcount or 0
    for path in dict.fromkeys(files):                    # 去重
        try:
            if path.is_file():
                path.unlink()
                result["files"] += 1
            else:
                result["file_missing"] += 1
        except OSError as exc:
            logger.warning("删除文件失败 %s：%s", path, exc)
            result["file_missing"] += 1
    _prune_empty_dirs(files)
    logger.info("删除采集数据：%s", result)
    return result


def _prune_empty_dirs(files: list[Path]) -> None:
    """删掉因此变空的商品目录（output/products/<id>/）。"""
    for parent in {path.parent for path in files}:
        try:
            if parent.is_dir() and not any(parent.iterdir()):
                parent.rmdir()
        except OSError:
            pass
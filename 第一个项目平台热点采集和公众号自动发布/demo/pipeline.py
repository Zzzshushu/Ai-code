"""抓取 → 标准化 → 入库 source_item（sqlite 本地验证，可切 MySQL）。

用法:
  python pipeline.py --db sqlite:///hotpress_demo.db --platform github,v2ex --limit 3
  python pipeline.py --db mysql+pymysql://user:pwd@host/db --platform github --limit 5
"""

import argparse
import json
from datetime import datetime

from sqlalchemy import (Integer, DateTime, select, MetaData, String, Text, JSON, UniqueConstraint,
                        Table, Column, create_engine)
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

import collect_demo as collect
import normalize


def _serialize(row):
    """collected_at 字符串转 datetime；JSON 字段交给 SQLAlchemy JSON 类型自动序列化。"""
    row = dict(row)
    row["collected_at"] = datetime.strptime(row["collected_at"], "%Y-%m-%d %H:%M:%S")
    return row


def build_table(metadata):
    return Table(
        "source_item", metadata,
        Column("id", Integer, primary_key=True, autoincrement=True),
        Column("platform", String(20), nullable=False),
        Column("origin_id", String(64), nullable=False),
        Column("title", String(512), nullable=False),
        Column("url", String(1024), nullable=False),
        Column("author", String(255)),
        Column("heat_metrics", JSON, nullable=False),
        Column("summary", Text),
        Column("topic_tags", JSON),
        Column("domain", String(64)),
        Column("confidence", String(10)),
        Column("match_score", String(10)),
        Column("match_detail", JSON),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint("platform", "origin_id", name="uk_platform_origin"),
    )


def upsert(engine, table, rows):
    """(platform, origin_id) 唯一键 upsert，热度指标取最新值更新。"""
    if engine.dialect.name == "mysql":
        stmt = mysql_insert(table)
        upd = {
            "title": stmt.inserted.title,
            "url": stmt.inserted.url,
            "author": stmt.inserted.author,
            "heat_metrics": stmt.inserted.heat_metrics,
            "summary": stmt.inserted.summary,
            "topic_tags": stmt.inserted.topic_tags,
            "collected_at": stmt.inserted.collected_at,
        }
        stmt = stmt.on_duplicate_key_update(**upd)
    else:
        stmt = sqlite_insert(table)
        upd = {
            "title": stmt.excluded.title,
            "url": stmt.excluded.url,
            "author": stmt.excluded.author,
            "heat_metrics": stmt.excluded.heat_metrics,
            "summary": stmt.excluded.summary,
            "topic_tags": stmt.excluded.topic_tags,
            "collected_at": stmt.excluded.collected_at,
        }
        stmt = stmt.on_conflict_do_update(
            index_elements=["platform", "origin_id"], set_=upd)

    with engine.begin() as conn:
        conn.execute(stmt, rows)


def run(db_url, platforms, limit):
    engine = create_engine(db_url, future=True)
    metadata = MetaData()
    table = build_table(metadata)
    metadata.create_all(engine)

    for p in platforms:
        print(f"\n>>> 采集: {p}")
        try:
            raw = collect.COLLECTORS[p](limit)
        except Exception as e:
            print(f"[{p}] 采集失败: {type(e).__name__}: {e}")
            continue

        norm = normalize.NORMALIZERS[p]
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        rows = [_serialize(norm(r, stamp)) for r in raw]
        upsert(engine, table, rows)
        print(f"[{p}] 标准化并入库 {len(rows)} 条")
        if rows:
            print("  样例:", json.dumps(norm(raw[0], stamp), ensure_ascii=False))

    from sqlalchemy import func
    with engine.connect() as conn:
        total = conn.execute(select(func.count()).select_from(table)).scalar()
        print(f"\n== source_item 当前总数: {total} 条 ==")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="sqlite:///hotpress_demo.db")
    ap.add_argument("--platform", default="github,v2ex,bilibili,zhihu")
    ap.add_argument("--limit", type=int, default=5)
    args = ap.parse_args()
    plats = [p.strip() for p in args.platform.split(",") if p.strip()]
    run(args.db, plats, args.limit)


if __name__ == "__main__":
    main()



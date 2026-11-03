# -*- coding: utf-8 -*-
"""从数据库复用已下载的商品图，跑 images -> analyze -> trend -> genimage -> review -> report。

不重新采集、不重新下载图片：直接拿 hotshot.db 里已有的商品与图片记录，
上一轮（苏宁清单）下载的商品大图接着跑后面的 AI 阶段。

用法：
    python -X utf8 mini/run_from_db.py --products 13,14,15,16,17 --scenes home,studio
"""
import argparse
import logging
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select

from hotshot import pipeline, prompts
from hotshot.config import settings
from hotshot.db import get_engine
from hotshot.models import product_image, product_item
from hotshot.sources import NormalizedProduct


def main() -> int:
    parser = argparse.ArgumentParser(description="复用数据库旧图跑 AI 阶段")
    parser.add_argument("--products", default="", help="商品 id 列表，逗号分隔；缺省取最近 5 个")
    parser.add_argument("--limit", type=int, default=5, help="从最新商品往前取几个")
    parser.add_argument("--scenes", default="home,studio",
                        help=f"场景，逗号分隔，可选：{', '.join(prompts.SCENE_LIBRARY)}")
    parser.add_argument("--scene-limit", type=int, default=2)
    parser.add_argument("--variants", type=int, default=1)
    parser.add_argument("--no-clean-text", action="store_true", help="关掉包装文字擦除")
    parser.add_argument("--reclean", action="store_true")
    parser.add_argument("--clean-only", action="store_true",
                        help="只重跑图片阶段（重新检测+擦字），不调用生图/分析 API")
    parser.add_argument("--model", default="")
    parser.add_argument("--trend", default="", help="品类（如 女鞋），复用 data/trends 已有结果")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s | %(message)s",
    )

    engine = get_engine()
    wanted = [int(x) for x in args.products.split(",") if x.strip().isdigit()]

    with engine.connect() as conn:
        query = select(product_item)
        if wanted:
            query = query.where(product_item.c.id.in_(tuple(wanted)))
        else:
            query = query.order_by(product_item.c.id.desc()).limit(args.limit)
        products = [dict(row) for row in conn.execute(query).mappings()]

    if not products:
        print("数据库里没有商品可复用")
        return 1
    wanted = [p["id"] for p in products]

    with engine.connect() as conn:
        images = [dict(row) for row in conn.execute(
            select(product_image).where(product_image.c.product_id.in_(tuple(wanted)))
        ).mappings()]
    images_by_product = {pid: [i for i in images if i["product_id"] == pid] for pid in wanted}

    ctx = {
        "trace_id": uuid.uuid4().hex[:12],
        "products": [], "images": [], "assets": [], "analysis": {}, "trend": {}, "errors": {},
    }
    for p in products:
        imgs = images_by_product.get(p["id"], [])
        item = NormalizedProduct(
            platform=p.get("platform") or "db",
            site=p.get("site") or "",
            origin_id=p.get("origin_id") or str(p["id"]),
            title=p.get("title") or "",
            image_urls=[i["source_url"] for i in imgs if i.get("source_url")],
            price=p.get("price"),
            sales=p.get("sales"),
            shop=p.get("shop") or "",
            category=p.get("category") or "",
            rank=p.get("rank") or 0,
            rank_type=p.get("rank_type") or "manual",
            url=p.get("url") or "",
            heat_metrics={},
        )
        ctx["products"].append({"id": p["id"], "item": item})

    scene_keys = [s.strip() for s in args.scenes.split(",") if s.strip()][: args.scene_limit]
    print(f"复用商品：{[e['id'] for e in ctx['products']]} · 场景 {scene_keys}")

    def report_stage(stage, outcome):
        print(f"  [{stage}] {outcome}")

    def run_stage(stage, fn, summary=""):
        outcome = pipeline._run_stage(engine, ctx, stage, fn, summary)
        report_stage(stage, outcome)
        return outcome

    run_stage("images", lambda: pipeline.stage_images(
        engine, ctx, clean_text=not args.no_clean_text, reclean=args.reclean), "复用已有图片")
    if args.clean_only:
        print("clean-only：已跳过 analyze/trend/genimage/review/report")
        return 0
    run_stage("analyze", lambda: pipeline.stage_analyze(engine, ctx), "视觉模型分析")
    run_stage("trend", lambda: pipeline.stage_trend(
        engine, ctx, args.trend or None), f"品类={args.trend or '-'}")
    run_stage("genimage", lambda: pipeline.stage_genimage(
        engine, ctx, scene_keys, use_cache=True, model=args.model or None, variants=args.variants),
        f"场景={','.join(scene_keys)} 模型={args.model or settings.image_model}")
    run_stage("review", lambda: pipeline.stage_review(engine, ctx), "质量闸门")
    run_stage("report", lambda: pipeline.stage_report(engine, ctx), "生成对比页")

    print(f"\ntrace = {ctx['trace_id']}")
    for stage, error in (ctx.get("errors") or {}).items():
        print(f"  阶段 {stage} 出错：{error}")
    print(f"数据库：{settings.db_path}")
    print(f"报告：  {settings.report_path}")
    return 1 if ctx.get("errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())

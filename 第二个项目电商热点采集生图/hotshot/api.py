"""HotShot Web API：读库展示 + 后台线程跑管线。

    python -m hotshot.api            # 启动 http://127.0.0.1:8787

只读端点读 SQLite；运行端点用后台线程跑 pipeline.run（与 CLI 同一个管线），
前端轮询 /api/status 拿实时阶段进度。图片经 /files/<path> 提供（映射到 output/）。
"""
import json
import logging
import threading
import time
from datetime import date, datetime, timedelta

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import func, select

from hotshot import assets as assets_mod
from hotshot import categories
from hotshot import cleanup
from hotshot import cancellation
from hotshot import clock
from hotshot import (checkpoint, elements, exporter, guard, pipeline, pricing, prompt_store,
                     prompts, recommend, revenue, scheduler, selection, settings_store,
                     snapshot, trend, vlm)
from hotshot.config import get as env_get
from hotshot.config import settings
from hotshot.config import timezone_hint
from hotshot.db import get_engine
from hotshot.models import generated_asset, product_image, product_item, task_run
from hotshot.sources import DEFAULT_SOURCE, REGISTRY

logger = logging.getLogger("hotshot.api")
# 快照任务没有 RUN_STATE（不走管线），单独记一个“正在跑”供页面展示
SNAPSHOT_STATE: dict = {"job_id": None, "name": None, "started_at": None}
# 上面这几个 STATE 里的时间只进内存、只给人看，所以用本地时间；
# 写库的时间一律走 clock.utcnow()，读出来要给人看时走 clock.to_local()。
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

app = FastAPI(title="HotShot", docs_url=None, redoc_url=None)

@app.middleware("http")
async def _no_cache(request, call_next):
    """工作台数据随时重跑，所有页面/图片/接口统一禁用浏览器缓存。"""
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response

WEB_DIR = settings.root / "web"
OUT_DIR = settings.out_dir

RUN_STATE: dict = {
    "running": False,
    "stage": None,
    "stages": {},
    "trace_id": None,
    "started_at": None,
    "finished_at": None,
    "error": None,
}

# 爆款元素分析（后台任务）进度：逐图抽取耗时长，用独立状态给前端轮询。
ELEMENTS_STATE: dict = {
    "running": False, "done": 0, "total": 0, "current": None,
    "analyzed": 0, "skipped": 0, "failed": 0, "error": None,
    "category": None, "limit": 0, "phase": None, "source": None,
    "started_at": None, "finished_at": None,
}


# ---------------------------------------------------------------- 工具

def _url(local_path: str | None) -> str | None:
    """output 相对路径 -> /files/ 下的浏览器 URL。"""
    if not local_path:
        return None
    return "/files/" + str(local_path).replace("\\", "/").removeprefix("output/")


def _asset_out(row: dict) -> dict:
    return {
        "id": row["id"],
        "scene": row["scene"],
        "scene_label": row["scene_label"] or row["scene"],
        "model": row["model"],
        "status": row["status"],
        "review_status": (row["review_status"] or "pending"),
        "review_note": row["review_note"],
        "quality_score": float(row["quality_score"]) if row["quality_score"] is not None else None,
        "cost": float(row["cost"]) if row["cost"] is not None else None,
        "ref_variant": row["ref_variant"],
        "variant": row["variant"],
        "pick": int(row["pick"] or 0) if row["pick"] is not None else 0,
        "template_id": row.get("template_id"),
        "url": _url(row["local_path"]),
        "thumb_url": _url(row.get("thumb_path")),
        "prompt": row["prompt"],
        "error": row["error"],
        "created_at": (clock.to_local(row["created_at"]).isoformat()
                       if row["created_at"] else None),
    }


def _product_out(row: dict, images: list[dict], assets: list[dict]) -> dict:
    analysis = row.get("analysis_detail") or {}
    return {
        "id": row["id"],
        "platform": row["platform"],
        "site": row["site"] or "",
        "title": row["title"],
        "price": float(row["price"]) if row["price"] is not None else None,
        "sales": row["sales"],
        "shop": row["shop"],
        "category": row["category"],
        "rank": row["rank"],
        "url": row["url"],
        "collection_date": row["collection_date"].isoformat() if row["collection_date"] else None,
        # 佣金/销量口径归一化（hotshot/revenue.py）：采集层早就采到了，这里只是第一次读它
        "revenue": revenue.metrics(row.get("heat_metrics")),
        # 选品分（分析阶段按 hotshot/selection.py 的算式回填）。selection 是算式的分项明细，
        # 前端用它展示「为什么是这个分」；没分析过的商品 match_score 为 None，不要当成 0 分。
        "match_score": float(row["match_score"]) if row.get("match_score") is not None else None,
        # 选品分依据（分项明细）在 product_item.selection_detail：采集阶段就有，
        # 不挂在 analysis_detail 下面（那时还没有视觉分析）
        "selection": row.get("selection_detail"),
        "analysis": {
            "desc": analysis.get("desc", ""),
            "selling_points": analysis.get("selling_points") or [],
            "scene_hints": analysis.get("scene_hints") or [],
        },
        "images": [{
            "local_path": row2["local_path"],
            "source_url": row2["source_url"],
            "url": _url(row2["local_path"]),
            "clean_url": _url(row2["clean_path"]),
            "thumb_url": _url(row2["thumb_path"]),
            "width": row2["width"],
            "height": row2["height"],
            "status": row2["status"],
        } for row2 in images],
        "assets": [_asset_out(a) for a in assets],
        "stats": {
            "ok": sum(1 for a in assets if a["status"] == "ok"),
            "blocked": sum(1 for a in assets if a["status"] == "blocked"),
            "failed": sum(1 for a in assets if a["status"] == "failed"),
            "cost": round(sum(float(a["cost"] or 0) for a in assets), 4),
        },
    }


# ---------------------------------------------------------------- 只读端点

@app.get("/api/summary")
def api_summary():
    engine = get_engine()
    with engine.connect() as conn:
        product_rows = conn.execute(select(product_item).order_by(product_item.c.id)).mappings().all()
        image_count = conn.execute(select(func.count()).select_from(product_image)).scalar()
        assets = conn.execute(select(generated_asset.c.status, generated_asset.c.cost)).mappings().all()
    ok = sum(1 for a in assets if a["status"] == "ok")
    blocked = sum(1 for a in assets if a["status"] == "blocked")
    failed = sum(1 for a in assets if a["status"] == "failed")
    cost = round(sum(float(a["cost"] or 0) for a in assets), 4)
    usage = guard.daily_usage(engine)
    breaker = guard.breaker_state(engine)
    # 只认 status=running 的断点：陈旧断点不再挂出「续跑」按钮（点一下会跑到生图阶段烧钱）
    _cp = checkpoint.latest_resumable(engine)
    last_checkpoint = ({"trace_id": _cp["trace_id"], "stage": _cp["stage"],
                        "status": _cp["status"],
                        "updated_at": clock.local_iso(_cp["updated_at"])} if _cp else None)
    return {
        "products": len(product_rows),
        "images": image_count,
        "assets": len(assets),
        "asset_ok": ok,
        "asset_blocked": blocked,
        "asset_failed": failed,
        "total_cost": cost,
        "today_count": usage["count"],
        "today_cost": usage["cost"],
        "daily_limit": usage["limit_count"],
        "daily_cost_limit": usage["limit_cost"],
        "breaker": breaker["state"],
        "breaker_reason": breaker["reason"],
        "alerts_unacknowledged": guard.unacknowledged_count(engine),
        "last_checkpoint": last_checkpoint,
        "running": RUN_STATE["running"],
        "cancelling": bool(RUN_STATE["running"] and cancellation.requested()),
        "stage": RUN_STATE["stage"],
        "trace_id": RUN_STATE["trace_id"],
        "started_at": RUN_STATE["started_at"],
        "models_used": sorted({str(a["status"]) for a in assets}),
    }


@app.get("/api/products")
def api_products(limit: int = 100, with_images: bool = True, sort: str = "default",
                 category: str = "", sub: str = "", gender: str = "", platform: str = "",
                 min_score: float = 0):
    """原图页列表。with_images=True（默认）只给真有图可看的商品。

    快照任务会不断新增「只有榜单数据、没下载过图片」的商品行。这些行一旦进列表，
    页面就会出现「无图片」卡片（2026-10-09 用户反馈的就是这个）。原图页的用途是
    挑原图去生图，所以默认把它们挡掉；需要看全量时传 with_images=false。

    min_score>0 时只留选品分不低于它的商品（0 = 不筛）；没算过分的商品算「不达标」，
    跟生图阶段的跳过判定一致（那里把空的 match_score 当成 0）。
    """
    engine = get_engine()
    limit = max(1, int(limit))
    if gender:
        with engine.connect() as _c:
            keep_g = {row[0] for row in _c.execute(
                select(product_item.c.id, product_item.c.title))
                if categories.classify_gender(row[1]) == gender}
    if sub:
        with engine.connect() as _c:
            keep_sub = {row[0] for row in _c.execute(
                select(product_item.c.id, product_item.c.title))
                if categories.classify(row[1]) == sub}
    if category:
        with engine.connect() as _c:
            keep = {r[0] for r in _c.execute(select(product_item.c.id).where(
                product_item.c.category == category))}

    with engine.connect() as conn:
        # 有图商品直接从图片表定位（不能靠"多捞几倍"猜：无图行可能连续一大片，
        # limit 小时会一条都捞不到）。
        viewable_ids = [r[0] for r in conn.execute(
            select(product_image.c.product_id)
            .where((product_image.c.status == "ok")
                   & product_image.c.local_path.is_not(None))
            .group_by(product_image.c.product_id)
            .order_by(product_image.c.product_id.desc()))]
        viewable = set(viewable_ids)
        if with_images:
            ordered_ids = viewable_ids
        else:
            newest_ids = [r[0] for r in conn.execute(
                select(product_item.c.id).order_by(product_item.c.id.desc())
                .limit(limit * 20))]
            ordered_ids = viewable_ids + [i for i in newest_ids if i not in viewable]
        rows = conn.execute(
            select(product_item).where(
                product_item.c.id.in_(tuple(ordered_ids[:limit * 4] or [0])))
        ).mappings().all()
        rank_of = {pid: pos for pos, pid in enumerate(ordered_ids)}
        rows.sort(key=lambda r: rank_of.get(r["id"], 10 ** 9))
        # 同一商品（platform+origin_id）历史可能重复入库，只保留最新一行，避免 UI 重复展示
        seen = {}
        for r in rows:
            key = (r["platform"], r["origin_id"])
            seen.setdefault(key, r)
        rows = [r for r in seen.values() if r["id"] in viewable] if with_images \
            else list(seen.values())
        if category:
            rows = [r for r in rows if r["id"] in keep]
        if sub:
            rows = [r for r in rows if r["id"] in keep_sub]
        if gender:
            rows = [r for r in rows if r["id"] in keep_g]
        if platform:
            # 佣金规模只适合同源内比较（京东只有累计评论数、淘宝客才有年销量），
            # 所以要看这个排序，得先能筛出单一平台
            rows = [r for r in rows if (r["platform"] or "") == platform]
        if min_score and min_score > 0:
            rows = [r for r in rows if r["match_score"] is not None
                    and float(r["match_score"]) >= min_score]
        ids = [r["id"] for r in rows]
        images = []
        assets = []
        if ids:
            images = conn.execute(select(product_image).where(
                product_image.c.product_id.in_(tuple(ids)))).mappings().all()
            assets = conn.execute(select(generated_asset).where(
                generated_asset.c.product_id.in_(tuple(ids))
            ).order_by(generated_asset.c.id.desc())).mappings().all()
    by_image, by_asset = {}, {}
    for img in images:
        by_image.setdefault(img["product_id"], []).append(img)
    for ast in assets:
        by_asset.setdefault(ast["product_id"], []).append(ast)
    # 排序：空值一律排到最后，避免“没有价格的商品”顶在第一页
    def _num(value):
        return float(value) if value is not None else None

    def _key_nullish(key, reverse):
        return lambda r: (r[key] is None, -(r[key] or 0) if reverse else (r[key] or 0))

    if sort == "price_asc":
        rows.sort(key=_key_nullish("price", False))
    elif sort == "price_desc":
        rows.sort(key=lambda r: (r["price"] is None, -_num(r["price"]) if r["price"] is not None else 0))
    elif sort == "sales_desc":
        rows.sort(key=lambda r: (r["sales"] is None, -(r["sales"] or 0)))
    elif sort == "rank_asc":
        rows.sort(key=lambda r: (r["rank"] is None, r["rank"] or 0))
    elif sort == "revenue_desc":
        # 佣金规模：该源没返回佣金或销量的，一律沉底，不当成 0 参与排序
        rows.sort(key=lambda r: revenue.sort_value(r["heat_metrics"]))
    elif sort == "rate_desc":
        # 佣金率：不依赖销量字段，所以能排的商品比佣金规模更多（口径说明见 revenue.py）
        rows.sort(key=lambda r: revenue.sort_value(r["heat_metrics"], by="rate"))
    elif sort == "score_desc":
        # 选品分：还没分析过的商品没有分，一律沉底（别拿 0 分冒充分数低）
        rows.sort(key=lambda r: (r["match_score"] is None, -(r["match_score"] or 0)))
    rows = rows[:limit]
    return [_product_out(dict(r), by_image.get(r["id"], []), by_asset.get(r["id"], [])) for r in rows]


class PurgeRequest(BaseModel):
    scope: str = "all"            # all=全部采集数据 / no_image=只删没图的
    category: str | None = None   # 只删某个品类（如“女鞋”）
    confirm: bool = False         # 必须显式确认，防误触


@app.get("/api/products/{product_id}/delete-preview")
def api_product_delete_preview(product_id: int):
    """删一个商品前先看看会删掉多少东西（含已生成图）。"""
    return cleanup.preview(get_engine(), ids=[product_id])


@app.delete("/api/products/{product_id}")
def api_product_delete(product_id: int):
    """删单个商品及其图片（含磁盘文件）、快照、元素。"""
    result = cleanup.delete_products(get_engine(), ids=[product_id])
    if not result["products"]:
        raise HTTPException(404, "商品不存在")
    return {"deleted": result}


@app.post("/api/products/purge")
def api_products_purge(body: PurgeRequest):
    """一键删除采集数据。必须 confirm=true（前端弹确认框）。"""
    if not body.confirm:
        return {"deleted": None, "preview": cleanup.preview(
            get_engine(), category=body.category,
            only_without_image=body.scope == "no_image")}
    result = cleanup.delete_products(
        get_engine(), category=body.category,
        only_without_image=body.scope == "no_image")
    return {"deleted": result}


@app.get("/api/genders")
def api_genders(category: str = ""):
    """按标题识别的适用性别分布（用于发现“女鞋里混进男鞋”）。"""
    from collections import Counter
    with get_engine().connect() as conn:
        stmt = select(product_item.c.title)
        if category:
            stmt = stmt.where(product_item.c.category == category)
        counter = Counter(categories.classify_gender(r[0]) for r in conn.execute(stmt).fetchall())
    return [{"name": n, "count": c} for n, c in counter.most_common()]


@app.get("/api/subcategories")
def api_subcategories(category: str = ""):
    """细分品类（从标题识别：洞洞鞋/老爹鞋/乐福鞋…）。"""
    from collections import Counter
    with get_engine().connect() as conn:
        stmt = select(product_item.c.title)
        if category:
            stmt = stmt.where(product_item.c.category == category)
        counter = Counter(categories.classify(r[0]) for r in conn.execute(stmt).fetchall())
    return [{"name": name, "count": n} for name, n in counter.most_common()]


@app.get("/api/categories")
def api_categories():
    """已采集商品的品类分类（供页面下拉筛选）。"""
    with get_engine().connect() as conn:
        rows = conn.execute(select(product_item.c.category, func.count(product_item.c.id))
                            .group_by(product_item.c.category)
                            .order_by(func.count(product_item.c.id).desc())).fetchall()
    return [{"category": r[0] or "(未分类)", "count": r[1]} for r in rows]


@app.get("/api/platforms")
def api_product_platforms():
    """已采集商品的平台分布（供原图页按平台筛选）。

    函数名故意不叫 `api_platforms`：`/pipeline/platforms`（数据源开关）已经占用了那个名字，
    同名会把前一个定义覆盖掉（路由不受影响，但直接调用就串了）。
    """
    with get_engine().connect() as conn:
        rows = conn.execute(select(product_item.c.platform, func.count(product_item.c.id))
                            .group_by(product_item.c.platform)
                            .order_by(func.count(product_item.c.id).desc())).fetchall()
    return [{"name": r[0] or "(未知)", "count": r[1]} for r in rows]


@app.post("/api/selection/rescore")
def api_selection_rescore():
    """重算全部商品的选品分（回填入口）：不联网、不调模型、不碰图片。

    采集阶段已经会自动算分，这个端点是为两种情况准备的：老数据（改算式之前入库的）
    与「佣金后来才补齐」的数据。幂等：分数没变的行不写库。
    """
    outcome = selection.apply(get_engine())
    return {"status": "ok", **outcome}


@app.get("/api/selection/distribution")
def api_selection_distribution(threshold: float | None = None):
    """选品分分布与阈值预览（设置页用：让 min_match_score 不再是盲设）。

    传 threshold 就多返回一段「这个阈值会保留几件 / 占比多少」。
    """
    return selection.distribution(get_engine(), threshold=threshold)


@app.get("/api/recommendations")
def api_recommendations(limit: int = 10, category: str = "", platform: str = "",
                        min_score: float | None = None, include_proxy: bool = False):
    """选品推荐：今天先做哪几件（详见 hotshot/recommend.py）。

    先过硬门槛（未评分 / 佣金口径缺 / 评论数代理 / 低于门槛 / 零卖点）再排序，每条带
    入选理由，落选的带理由或与推荐线的分差。纯读库，不联网、不调模型。
    min_score 不传时跟生图阶段的跳过阈值一致（设置页 min_match_score）。
    """
    return recommend.recommend(get_engine(), limit=limit, category=category,
                               platform=platform, min_score=min_score,
                               include_proxy=include_proxy)


@app.get("/api/pricing")
def api_pricing():
    return {
        "table": [{"model": m, "price": float(p)} for m, p in pricing.price_table(available_only=True)],
        "image_model": settings.image_model,
        "vlm_model": settings.vlm_model,
        "image_size": settings.image_size,
        "scenes": [{"key": k, "label": v["label"]} for k, v in prompts.SCENE_LIBRARY.items()],
        "sources": _sources_with_state(get_engine()),
    }


@app.get("/api/tasks")
def api_tasks(limit: int = 40):
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.execute(
            select(task_run).order_by(task_run.c.id.desc()).limit(limit)
        ).mappings().all()
    return [{
        "id": r["id"],
        "stage": r["stage"],
        "trace_id": r["trace_id"],
        "status": r["status"],
        # task_run 里存的是 UTC，页面显示本地时间
        "started_at": clock.to_local(r["started_at"]).isoformat() if r["started_at"] else None,
        "finished_at": clock.to_local(r["finished_at"]).isoformat() if r["finished_at"] else None,
        "input_summary": r["input_summary"],
        "output_summary": (r["output_summary"] or "")[:200],
        "error": (r["error"] or "")[:300],
    } for r in rows]


@app.get("/api/guard")
def api_guard():
    """预算用量 + 熔断状态 + 未确认告警数（供页面顶部状态条使用）。"""
    engine = get_engine()
    return {
        "usage": guard.daily_usage(engine),
        "budget": guard.budget_check(engine, planned=0),
        "breaker": guard.breaker_state(engine),
        "alerts_unacknowledged": guard.unacknowledged_count(engine),
    }


@app.get("/api/alerts")
def api_alerts(limit: int = 30, only_unacknowledged: bool = False):
    return guard.list_alerts(get_engine(), limit=limit, only_unacknowledged=only_unacknowledged)


@app.get("/api/checkpoints")
def api_checkpoints(limit: int = 10):
    return checkpoint.list_checkpoints(get_engine(), limit=limit)


@app.post("/api/alerts/{alert_id}/ack")
def api_alert_ack(alert_id: int):
    if not guard.acknowledge(get_engine(), alert_id):
        raise HTTPException(404, "告警不存在")
    return {"id": alert_id, "acknowledged": True}


@app.post("/api/breaker/reset")
def api_breaker_reset():
    """人工重置生图熔断（余额充值 / 网关恢复后）。"""
    return {"breaker": guard.reset_breaker(get_engine())}


@app.get("/api/status")
def api_status():
    return RUN_STATE


@app.get("/files/{path:path}")
def api_files(path: str):
    target = (OUT_DIR / path).resolve()
    if not str(target).startswith(str(OUT_DIR.resolve())) or not target.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(
        target,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


# ---------------------------------------------------------------- 运行端点

class RunRequest(BaseModel):
    source: str = DEFAULT_SOURCE
    limit: int = 3
    category: str | None = None
    style_desc: str | None = None
    creative: bool = True
    auto_scene: bool = True
    brief: bool = True
    gate: bool = True
    orchestrator: str = "auto"
    scenes: list[str] = ["home", "studio"]
    scene_limit: int | None = None
    model: str | None = None
    clean_text: bool = False
    reclean: bool = False
    reanalyze: bool = False
    use_cache: bool = True
    variants: int = 1
    trend_category: str | None = None
    trend_force: bool = False
    max_rewind: int = 1


def _run_job(body: RunRequest):
    RUN_STATE.update(running=True, stage=None, stages={}, trace_id=None,
                     started_at=clock.now().isoformat(timespec="seconds"),
                     finished_at=None, error=None, cancelled=False)

    def on_stage(stage: str, outcome):
        RUN_STATE["stage"] = stage
        RUN_STATE["stages"][stage] = {k: v for k, v in (outcome or {}).items() if isinstance(v, (int, float, str, bool))} | {"status": "ok"}

    try:
        ctx = pipeline.run(
            source=body.source,
            limit=body.limit,
            category=body.category,
            scenes=list(body.scenes),
            scene_limit=body.scene_limit,
            use_cache=body.use_cache,
            on_stage=on_stage,
            reanalyze=body.reanalyze,
            clean_text=body.clean_text,
            reclean=body.reclean,
            model=body.model,
            variants=body.variants,
            trend_category=body.trend_category,
            trend_force=body.trend_force,
            style_desc=body.style_desc,
            creative=body.creative,
            auto_scene=body.auto_scene,
            brief=body.brief,
            gate=body.gate,
            orchestrator=body.orchestrator,
            max_rewind=body.max_rewind,
        )
        RUN_STATE.update(trace_id=ctx["trace_id"], error=None)
        for stage, err in (ctx["errors"] or {}).items():
            cancelled_stage = str(err).startswith("已取消")
            RUN_STATE["stages"][stage] = {
                "status": "cancelled" if cancelled_stage else "failed",
                "error": str(err)[:200],
            }
        if ctx.get("cancelled"):
            RUN_STATE["cancelled"] = True
            RUN_STATE["error"] = "用户已停止（已产出的内容保留，断点保留可续跑）"
    except Exception as exc:  # noqa: BLE001
        logger.exception("后台管线失败")
        RUN_STATE["error"] = str(exc)[:400]
    finally:
        RUN_STATE.update(running=False, finished_at=clock.now().isoformat(timespec="seconds"))
        cancellation.reset()          # 令牌只在一轮运行内有效，结束后复位


@app.post("/api/run")
def api_run(body: RunRequest):
    if RUN_STATE["running"]:
        raise HTTPException(409, "已有任务在运行")
    from hotshot.sources import source_status

    ok, reason = source_status(body.source)
    if not ok:
        raise HTTPException(400, f"数据源 {body.source} 不可用：{reason}")
    engine = get_engine()
    paused, pause_reason = settings_store.is_paused(engine, body.source)
    if paused:
        raise HTTPException(
            409, f"数据源 {body.source} 已暂停：{pause_reason or '人工停用'}"
                 "（在「设置」页的数据源里恢复后再跑）")
    if guard.is_open(engine):
        state = guard.breaker_state(engine)
        raise HTTPException(
            409, f"生图已熔断：{state.get('reason') or '生图连续失败'}；请先重置熔断再运行")
    check = guard.budget_check(engine, planned=1, model=body.model or settings.image_model)
    if not check["allowed"]:
        guard.alert(engine, "budget", check["reason"], level="error", payload=check)
        raise HTTPException(409, f"预算已到上限：{check['reason']}")
    thread = threading.Thread(target=_run_job, args=(body,), daemon=True)
    thread.start()
    return {"started": True, "stage": RUN_STATE["stage"]}


def _resume_job(trace_id: str | None):
    RUN_STATE.update(running=True, stage=None, stages={}, trace_id=trace_id,
                     started_at=clock.now().isoformat(timespec="seconds"),
                     finished_at=None, error=None)

    def on_stage(stage: str, outcome):
        RUN_STATE["stage"] = stage
        RUN_STATE["stages"][stage] = {
            k: v for k, v in (outcome or {}).items() if isinstance(v, (int, float, str, bool))
        } | {"status": "ok"}

    try:
        ctx = pipeline.resume(trace_id, on_stage=on_stage)
        RUN_STATE.update(trace_id=ctx["trace_id"], error=None)
        for stage, err in (ctx["errors"] or {}).items():
            RUN_STATE["stages"][stage] = {"status": "failed", "error": str(err)[:200]}
    except Exception as exc:  # noqa: BLE001
        logger.exception("断点续跑失败")
        RUN_STATE["error"] = str(exc)[:400]
    finally:
        RUN_STATE.update(running=False, finished_at=clock.now().isoformat(timespec="seconds"))


@app.post("/pipeline/resume/{trace_id}")
def api_pipeline_resume(trace_id: str):
    """从断点续跑剩余阶段；trace_id 传 last 用最近一个未跑完的任务。"""
    if RUN_STATE["running"]:
        raise HTTPException(409, "已有任务在运行")
    engine = get_engine()
    target = None if trace_id in ("last", "-") else trace_id
    row = checkpoint.load(engine, target)
    if not row:
        raise HTTPException(404, "没有找到可续跑的断点")
    if row.get("status") != "running":
        raise HTTPException(409, f"任务 {row['trace_id']} 状态为 {row['status']}，不可续跑")
    if guard.is_open(engine):
        state = guard.breaker_state(engine)
        raise HTTPException(409, f"生图已熔断：{state.get('reason') or '生图连续失败'}；请先重置熔断")
    thread = threading.Thread(target=_resume_job, args=(row["trace_id"],), daemon=True)
    thread.start()
    return {"started": True, "trace_id": row["trace_id"],
            "from_stage": row["stage"], "resumed": True}


@app.get("/api/trends")
def api_trends():
    """列出已落盘的品类爆款分析（卡片名 + 摘要）。"""
    items = []
    for path in sorted(settings.data_dir.glob("trends/trend_*.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            items.append({
                "category": data.get("category") or path.stem[6:],
                "summary": data.get("summary", ""),
                "styles": (data.get("common_style") or [])[:5],
                "colors": (data.get("colors") or [])[:4],
                "selling": (data.get("selling_patterns") or [])[:4],
                "file": path.name,
            })
        except Exception:  # noqa: BLE001
            continue
    return items


@app.get("/api/trend")
def api_trend(category: str = ""):
    """返回某品类的爆款分析 JSON；不存在返回空对象。"""
    return trend.load(category)


class ElementAnalyzeRequest(BaseModel):
    category: str | None = None
    limit: int = 100
    force: bool = False
    profile: str = "shoes"
    exclude_noise: bool = True
    min_price: float | None = None
    max_price: float | None = None


def _run_elements_job(body: "ElementAnalyzeRequest"):
    cancellation.reset()
    ELEMENTS_STATE.update(running=True, done=0, total=0, current=None,
                          analyzed=0, skipped=0, failed=0, error=None, cancelled=False,
                          category=body.category, limit=body.limit, phase="analyzing",
                          source=None,
                          started_at=clock.now().isoformat(timespec="seconds"),
                          finished_at=None)

    def on_progress(index, total, row, action):
        ELEMENTS_STATE.update(done=index, total=total,
                              current=(row["title"] or "")[:60])

    try:
        outcome = elements.analyze_products(
            get_engine(), limit=body.limit, category=body.category,
            force=body.force, on_progress=on_progress, profile=body.profile,
            exclude_noise=body.exclude_noise, min_price=body.min_price,
            max_price=body.max_price)
        # 服务类条目被剔掉多少，回填到进度状态里让页面显示
        ELEMENTS_STATE["skipped_noise"] = outcome.get("skipped_noise", 0)
        ELEMENTS_STATE.update(analyzed=outcome["analyzed"], skipped=outcome["skipped"],
                              failed=outcome["failed"])
    except cancellation.Cancelled as exc:
        logger.info("爆款元素分析被用户取消：%s", exc)
        ELEMENTS_STATE["cancelled"] = True
        ELEMENTS_STATE["error"] = "用户已停止（已抽到的元素保留）"
    except Exception as exc:  # noqa: BLE001
        logger.exception("爆款元素分析失败")
        ELEMENTS_STATE["error"] = str(exc)[:400]
    finally:
        ELEMENTS_STATE.update(running=False, phase="done",
                              finished_at=clock.now().isoformat(timespec="seconds"))


def _cancel_targets() -> list[str]:
    """当前正在跑的目标（管线 / 元素任务），用于告诉用户「停的是哪个」。"""
    targets = []
    if RUN_STATE["running"]:
        targets.append(RUN_STATE.get("stage") or "pipeline")
    if ELEMENTS_STATE["running"]:
        targets.append("elements:" + str(ELEMENTS_STATE.get("phase") or ""))
    return targets


@app.post("/api/cancel")
def api_cancel():
    """取消当前任务（采集 / 生图 / 元素分析）。

    协作式：不强杀线程，当前这一件做完就停，不再开新的（已下的图、已生成的图都保留）。
    """
    targets = _cancel_targets()
    if not targets:
        return {"ok": False, "reason": "当前没有在跑的任务", "targets": []}
    cancellation.request("用户点击停止")
    logger.info("收到取消请求，目标：%s", ",".join(targets))
    return {"ok": True, "targets": targets,
            "reason": "已请求停止：当前这一件做完就停"}


@app.get("/api/cancel")
def api_cancel_status():
    """取消状态（前端轮询时用于显示「正在停止…」）。"""
    return {"requested": cancellation.requested(), "reason": cancellation.reason(),
            "targets": _cancel_targets()}


@app.get("/api/elements/catalog")
def api_elements_catalog(profile: str = "shoes", category: str = ""):
    """元素维度词表 + 模板列表 + 当前品类下的常用词 + 模型是否可用。

    奢侈品模板的常用词是「限定词 + 品类」（女鞋 -> 轻奢女鞋），所以需要带上当前品类。
    """
    return {"profile": elements.resolve_profile(profile),
            "dimensions": elements.catalog(profile),
            "profiles": elements.profiles(),
            "keywords": elements.preset_keywords(profile, category),
            "base_category": elements.base_category(category),
            "vlm_available": vlm.available()}


@app.get("/api/elements/board")
def api_elements_board(limit: int = 100, category: str = "", profile: str = "shoes",
                       exclude_noise: bool = True, min_price: float | None = None,
                       max_price: float | None = None):
    """爆款元素聚合看板（不调用模型，读已抽取结果）。"""
    return elements.aggregate(get_engine(), limit=limit, category=category or None,
                              profile=profile, exclude_noise=exclude_noise,
                              min_price=min_price, max_price=max_price)


@app.get("/api/elements/products")
def api_elements_products(limit: int = 300):
    """已抽取过元素的商品（适配性评估下拉框用）。"""
    return elements.analyzed_products(get_engine(), limit=limit)


@app.get("/api/elements/status")
def api_elements_status():
    return ELEMENTS_STATE


@app.post("/api/elements/analyze")
def api_elements_analyze(body: ElementAnalyzeRequest):
    """后台逐图抽取爆款元素；已分析过的商品默认跳过。"""
    if ELEMENTS_STATE["running"]:
        raise HTTPException(409, "已有爆款元素分析在运行")
    threading.Thread(target=_run_elements_job, args=(body,), daemon=True,
                     name="hotshot-elements").start()
    return {"started": True, "category": body.category, "limit": body.limit}


class ElementPipelineRequest(BaseModel):
    source: str = DEFAULT_SOURCE
    limit: int = 100
    category: str | None = None
    # 与「热度快照」保持同一采集口径，两张看板才指向同一批商品
    sort: str = "sales"
    profile: str = "shoes"
    exclude_noise: bool = True
    min_price: float | None = None
    max_price: float | None = None


def _run_elements_pipeline(body: "ElementPipelineRequest"):
    """一键链路：采集 N 个商品 -> 下载图片 -> 逐图抽取爆款元素，进度进 ELEMENTS_STATE。"""
    cancellation.reset()
    engine = get_engine()
    ctx = {
        "trace_id": f"elem-{int(time.time())}",
        "products": [], "images": [], "assets": [], "analysis": {}, "trend": {},
        "errors": {},
    }
    ELEMENTS_STATE.update(running=True, done=0, total=0, current=None,
                          analyzed=0, skipped=0, failed=0, error=None, cancelled=False,
                          category=body.category, limit=body.limit, phase="collecting",
                          source=body.source, collected=0, dropped=None,
                          started_at=clock.now().isoformat(timespec="seconds"),
                          finished_at=None)

    def on_progress(index, total, row, action):
        ELEMENTS_STATE.update(done=index, total=total,
                              current=(row["title"] or "")[:60])

    try:
        ELEMENTS_STATE["phase"] = "collecting"
        pipeline._run_stage(
            engine, ctx, "collect",
            lambda: pipeline.stage_collect(engine, ctx, body.source, body.limit, body.category,
                                           sort=body.sort),
            "爆款元素一键链路：采集")
        ELEMENTS_STATE["phase"] = "images"
        # 下图是最贵的一步（每张都要联网下载）：先用同一套规则筛一遍，
        # 别给注定被剔掉的商品（低于价格下限、服务类）白下载。
        kept, dropped = elements.filter_collected(
            ctx["products"], exclude_noise=body.exclude_noise,
            min_price=body.min_price, max_price=body.max_price)
        ctx["products"] = kept
        total_collected = len(kept) + dropped["dropped_noise"] + dropped["dropped_price"]
        ELEMENTS_STATE.update(total=len(kept), dropped=dropped, collected=total_collected)
        logger.info("爆款元素一键链路：采集 %d 个，筛掉 %d 个（服务类 %d / 价格 %d）",
                    total_collected, total_collected - len(kept),
                    dropped["dropped_noise"], dropped["dropped_price"])
        if not kept:
            # 全被筛掉时必须说清楚原因：否则页面只会显示“完成：新增 0”，
            # 用户看不出是价格门槛还是服务类过滤把商品全剔了。
            ELEMENTS_STATE["error"] = _empty_filter_reason(body, dropped, total_collected)
            logger.warning("爆款元素一键链路：%s", ELEMENTS_STATE["error"])
            return
        pipeline._run_stage(
            engine, ctx, "images",
            lambda: pipeline.stage_images(engine, ctx), "爆款元素一键链路：图片")
        ELEMENTS_STATE["phase"] = "analyzing"
        outcome = elements.analyze_products(
            engine, limit=body.limit, category=body.category,
            force=False, on_progress=on_progress, profile=body.profile,
            exclude_noise=body.exclude_noise, min_price=body.min_price,
            max_price=body.max_price)
        ELEMENTS_STATE.update(analyzed=outcome["analyzed"], skipped=outcome["skipped"],
                              failed=outcome["failed"])
        if ctx["errors"]:
            ELEMENTS_STATE["error"] = "；".join(
                f"{stage}: {err}" for stage, err in ctx["errors"].items())
    except cancellation.Cancelled as exc:
        logger.info("爆款元素一键链路被用户取消：%s", exc)
        ELEMENTS_STATE["cancelled"] = True
        ELEMENTS_STATE["error"] = "用户已停止（已采集的商品与已下载的图片都保留）"
    except Exception as exc:  # noqa: BLE001
        logger.exception("爆款元素一键链路失败")
        ELEMENTS_STATE["error"] = str(exc)[:400]
    finally:
        ELEMENTS_STATE.update(running=False, phase="done",
                              finished_at=clock.now().isoformat(timespec="seconds"))
        cancellation.reset()


def _empty_filter_reason(body, dropped: dict, collected: int) -> str:
    """采集到了但全被筛掉时，告诉用户为什么以及怎么办。"""
    parts = []
    if dropped.get("dropped_price"):
        parts.append("价格门槛剔掉 %d 个" % dropped["dropped_price"])
    if dropped.get("dropped_noise"):
        parts.append("服务类剔掉 %d 个" % dropped["dropped_noise"])
    why = "、".join(parts) or "无匹配结果"
    need = []
    if body.min_price is not None:
        need.append("价格 ≥ ¥%s" % body.min_price)
    if body.exclude_noise:
        need.append("排除服务类")
    cond = ("（当前条件：" + "、".join(need) + "）") if need else ""
    tips = []
    if body.profile == "luxury" and (body.min_price or 0) >= 1000:
        tips.append("奢侈品模板请用「奢侈品女鞋 / 古驰女鞋」这类关键词"
                    "（普通「女鞋」多在 ¥100~¥999）")
        tips.append("或把价格下限调低")
    elif body.min_price:
        tips.append("把价格下限调低，或换个关键词")
    else:
        tips.append("换个关键词或关掉部分过滤条件")
    return ("采集到 %d 个商品，但没有一个通过筛选（%s）%s。建议：%s。"
            % (collected, why, cond, "；".join(tips)))


@app.post("/api/elements/pipeline")
def api_elements_pipeline(body: ElementPipelineRequest):
    """一键链路：采集 N 个商品 -> 下载图片 -> 逐图抽取 -> 落看板。"""
    if ELEMENTS_STATE["running"]:
        raise HTTPException(409, "已有爆款元素分析在运行")
    threading.Thread(target=_run_elements_pipeline, args=(body,), daemon=True,
                     name="hotshot-elements-pipeline").start()
    return {"started": True, "source": body.source, "limit": body.limit,
            "category": body.category}


@app.get("/api/elements/suitability")
def api_elements_suitability(product_id: int, limit: int = 100, category: str = "",
                             force: bool = False, profile: str = "shoes",
                             exclude_noise: bool = True, min_price: float | None = None,
                             max_price: float | None = None):
    """评估热门爆款元素对某商品原图的适配性（默认命中缓存，force=1 重算）。"""
    try:
        return elements.evaluate_suitability(
            get_engine(), product_id, limit=limit, category=category or None, force=force,
            profile=profile, exclude_noise=exclude_noise, min_price=min_price,
            max_price=max_price)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class PickRequest(BaseModel):
    pick: int = 1


class ReviewRequest(BaseModel):
    action: str = "approve"          # approve / reject / reset
    note: str | None = None


class ExportRequest(BaseModel):
    ids: list[int] | None = None
    review_status: str = "approved"  # approved / pending / all
    status: str | None = None
    scene: str | None = None
    model: str | None = None


_REVIEW_ACTIONS = {"approve": "approved", "reject": "rejected", "reset": "pending"}


def _asset_row_out(row: dict) -> dict:
    return {
        "id": row["asset_id"],
        "product_id": row["product_id"],
        "scene": row["scene"],
        "scene_label": row["scene_label"] or row["scene"],
        "model": row["model"],
        "variant": row["variant"],
        "ref_variant": row["ref_variant"],
        "mode": row["mode"],
        "status": row["status"],
        "review_status": row["review_status"] or "pending",
        "review_note": row["review_note"],
        "pick": int(row["pick"] or 0),
        "quality_score": float(row["quality_score"]) if row["quality_score"] is not None else None,
        "cost": float(row["cost"]) if row["cost"] is not None else None,
        "prompt": row["prompt"],
        "size": row["size"],
        "created_at": (clock.to_local(row["created_at"]).isoformat()
                       if row["created_at"] else None),
        "url": _url(row["local_path"]),
        # 缩略图与命中的提示词模板（老产物为 NULL，前端自动回退原图）
        "thumb_url": _url(row.get("thumb_path")),
        "template_id": row.get("template_id"),
        "product": {
            "id": row["product_id"], "rank": row["rank"], "title": row["title"],
            "url": row["url"], "platform": row["platform"], "site": row["site"],
            "category": row["category"],
        },
    }


@app.get("/api/assets")
def api_assets(status: str = "", review_status: str = "", scene: str = "", model: str = "",
               picked: int = 0, product_id: int | None = None, q: str = "", limit: int = 500):
    """产物列表（状态/审核状态/场景/模型/挑选/商品/标题筛选）。"""
    rows = assets_mod.fetch_assets(
        get_engine(), limit=limit,
        status=status or None, review_status=review_status or None,
        scene=scene or None, model=model or None, picked=bool(picked),
        product_ids=[product_id] if product_id else None,
        product_title_like=q or None)
    return [_asset_row_out(r) for r in rows]


@app.post("/api/assets/{asset_id}/review")
def api_asset_review(asset_id: int, body: ReviewRequest):
    """人工审核：通过 / 驳回 / 重置为待审（可带备注）。"""
    if body.action not in _REVIEW_ACTIONS:
        raise HTTPException(400, "action 仅支持 approve / reject / reset")
    values = {"review_status": _REVIEW_ACTIONS[body.action]}
    if body.action == "reset":
        values["review_note"] = None
    elif body.note is not None:
        values["review_note"] = body.note[:250]
    engine = get_engine()
    with engine.begin() as conn:
        exists = conn.execute(select(generated_asset.c.id).where(
            generated_asset.c.id == asset_id)).scalar()
        if exists is None:
            raise HTTPException(404, "产物不存在")
        conn.execute(generated_asset.update().where(
            generated_asset.c.id == asset_id).values(**values))
        row = conn.execute(select(generated_asset.c.review_status, generated_asset.c.review_note)
                           .where(generated_asset.c.id == asset_id)).mappings().first()
    return {"id": asset_id, "review_status": row["review_status"], "review_note": row["review_note"]}


@app.get("/api/assets/{asset_id}/download")
def api_asset_download(asset_id: int):
    """下载单张产物（原图大小，带文件名）。"""
    with get_engine().connect() as conn:
        row = conn.execute(select(generated_asset.c.local_path, generated_asset.c.scene,
                                  generated_asset.c.variant)
                           .where(generated_asset.c.id == asset_id)).mappings().first()
    if not row or not row["local_path"]:
        raise HTTPException(404, "产物不存在")
    rel = str(row["local_path"]).replace("\\", "/").removeprefix("output/")
    target = (OUT_DIR / rel).resolve()
    if not str(target).startswith(str(OUT_DIR.resolve())) or not target.is_file():
        raise HTTPException(404, "产物文件不存在")
    name = "_".join(part for part in ("hotshot", str(asset_id),
                                      row["scene"] or "asset", row["variant"] or "") if part)
    return FileResponse(target, filename=f"{name}{target.suffix or '.png'}")


@app.post("/api/assets/export")
def api_assets_export(body: ExportRequest):
    """按条件打包导出 zip（默认只导出已审核通过的产物，含清单与溯源链接）。"""
    review = None if body.review_status in ("all", "") else body.review_status
    rows = assets_mod.fetch_assets(
        get_engine(), limit=1000, ids=body.ids or None,
        review_status=review, status=body.status or None,
        scene=body.scene or None, model=body.model or None)
    if not rows:
        raise HTTPException(400, "没有符合条件的产物可导出")
    try:
        package, count = exporter.export_zip(rows, prefix="api")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "count": count,
        "file": str(package.relative_to(settings.root)).replace("\\", "/"),
        "url": "/files/" + str(package.relative_to(OUT_DIR)).replace("\\", "/"),
        "bytes": package.stat().st_size,
    }


@app.post("/api/asset/{asset_id}/pick")
def api_asset_pick(asset_id: int, body: PickRequest):
    """用户挑选/取消挑选某张产物。"""
    engine = get_engine()
    with engine.connect() as conn:
        row = conn.execute(select(generated_asset.c.id).where(generated_asset.c.id == asset_id)).scalar()
    if row is None:
        raise HTTPException(404, "产物不存在")
    with engine.begin() as conn:
        conn.execute(generated_asset.update().where(generated_asset.c.id == asset_id).values(pick=1 if body.pick else 0))
    return {"id": asset_id, "pick": 1 if body.pick else 0}

# ---------------------------------------------------------------- 提示词模板

_SEEDED = {"done": False}


class TemplateRequest(BaseModel):
    name: str
    kind: str = "brief"
    content: str
    category: str = ""
    scene: str = ""
    note: str = ""
    enabled: bool = True


class TemplatePatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    content: str | None = None
    category: str | None = None
    scene: str | None = None
    note: str | None = None
    enabled: bool | None = None


class TemplatePreview(BaseModel):
    kind: str = "brief"
    content: str = ""


def _ensure_templates():
    if not _SEEDED["done"]:
        prompt_store.ensure_seed(get_engine())
        _SEEDED["done"] = True


@app.get("/api/prompts")
def api_prompts(kind: str | None = None):
    """提示词模板列表；首次访问会把内置模板落库，用户可直接编辑。"""
    _ensure_templates()
    engine = get_engine()
    return {
        "kinds": prompt_store.KINDS,
        "placeholders": prompt_store.PLACEHOLDERS,
        "scenes": [{"key": k, "label": v["label"]} for k, v in prompts.SCENE_LIBRARY.items()],
        "items": [{**row, "builtin": bool(row["name"].startswith("内置 · "))}
                  for row in prompt_store.list_templates(engine, kind=kind)],
    }


@app.post("/api/prompts")
def api_prompt_create(body: TemplateRequest):
    _ensure_templates()
    try:
        template_id = prompt_store.create_template(
            get_engine(), name=body.name, kind=body.kind, content=body.content,
            category=body.category, scene=body.scene, note=body.note, enabled=body.enabled)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"id": template_id}


@app.put("/api/prompts/{template_id}")
def api_prompt_update(template_id: int, body: TemplatePatch):
    try:
        ok = prompt_store.update_template(get_engine(), template_id,
                                          **body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not ok:
        raise HTTPException(404, "模板不存在或没有可更新的字段")
    return {"id": template_id, "updated": True}


@app.delete("/api/prompts/{template_id}")
def api_prompt_delete(template_id: int):
    if not prompt_store.delete_template(get_engine(), template_id):
        raise HTTPException(404, "模板不存在")
    return {"id": template_id, "deleted": True}


@app.post("/api/prompts/preview")
def api_prompt_preview(body: TemplatePreview):
    """用示例取值渲染模板，方便在页面上确认占位符效果（不落库、不调模型）。"""
    return {"text": prompt_store.preview(body.kind, body.content)}


# ---------------------------------------------------------------- 设置 / 平台开关

class SettingsPayload(BaseModel):
    daily_limit: int | None = None
    daily_cost_limit: float | None = None
    image_qps: float | None = None
    breaker_threshold: int | None = None
    min_match_score: float | None = None
    default_source: str | None = None
    default_category: str | None = None
    default_limit: int | None = None
    default_model: str | None = None
    default_variants: int | None = None
    auto_scene: bool | None = None
    default_scenes: list[str] | None = None
    sensitive_words: list[str] | None = None


class PlatformRequest(BaseModel):
    name: str
    action: str = "pause"      # pause / resume
    reason: str = ""


def _sources_with_state(engine):
    """数据源可用性 + 暂停状态（下拉框与「设置」页共用）。"""
    from hotshot.sources import registry_status

    paused = settings_store.paused_map(engine)
    rows = registry_status()
    for row in rows:
        entry = paused.get(row["name"]) or {}
        row["paused"] = bool(entry.get("paused"))
        row["pause_reason"] = str(entry.get("reason") or "")
        if row["paused"] and row["available"]:
            row["available"] = False
            row["reason"] = f"已暂停：{row['pause_reason'] or '人工停用'}"
    return rows


@app.get("/api/settings")
def api_settings():
    engine = get_engine()
    settings_store.prime(engine)
    return settings_store.editable(engine) | {
        "models": [{"model": m, "price": float(p)} for m, p in pricing.price_table(available_only=True)],
        "image_model": settings.image_model,
        "scenes": [{"key": k, "label": v["label"]} for k, v in prompts.SCENE_LIBRARY.items()],
        "sources": _sources_with_state(engine),
        "builtin_sensitive_count": len(settings_store.BUILTIN_SENSITIVE),
    }


@app.put("/api/settings")
def api_settings_update(body: SettingsPayload):
    engine = get_engine()
    written = settings_store.save(engine, body.model_dump(exclude_unset=True))
    return {"updated": written, "settings": settings_store.editable(engine)}


@app.get("/pipeline/platforms")
def api_platforms():
    """平台（数据源）暂停状态；风控自动暂停与人工停用都在这里恢复。"""
    from hotshot.sources import REGISTRY

    engine = get_engine()
    paused = settings_store.paused_map(engine)
    return {"items": [{"name": name,
                       "paused": bool((paused.get(name) or {}).get("paused")),
                       "reason": str((paused.get(name) or {}).get("reason") or ""),
                       "manual": bool((paused.get(name) or {}).get("manual", True)),
                       "at": (paused.get(name) or {}).get("at")}
                      for name in REGISTRY]}


@app.get("/api/crawler/status")
def api_crawler_status():
    """爬虫模块当前策略（UA 池 / 代理池 / 限速 / robots / 最近风控），设置页排障用。"""
    from hotshot.crawler import crawl_status

    return crawl_status()


@app.post("/pipeline/platforms")
def api_platform_switch(body: PlatformRequest):
    engine = get_engine()
    if body.action == "resume":
        changed = settings_store.resume(engine, body.name)
        return {"name": body.name, "paused": False, "changed": changed}
    settings_store.pause(engine, body.name, reason=body.reason or "人工停用", manual=True)
    return {"name": body.name, "paused": True}


# ---------------------------------------------------------------- 成本与缓存指标

@app.get("/api/costs")
def api_costs(days: int = 7):
    """Dashboard 指标：累计/今日花费、缓存命中率、按模型与场景的花费、近 N 日走势。

    口径：缓存命中的产物 cost 写 0（见 imagegen/管线），所以
    「命中」= cost 为 0 且未失败；失败/被拦截的产物不计入命中率分母。
    """
    engine = get_engine()
    with engine.connect() as conn:
        rows = [dict(row) for row in conn.execute(select(
            generated_asset.c.model, generated_asset.c.scene, generated_asset.c.status,
            generated_asset.c.review_status, generated_asset.c.cost,
            generated_asset.c.created_at)).mappings()]
    rows = [row for row in rows if row["status"] != "superseded"]
    offset = guard.utc_offset()

    def is_hit(row):
        return row["status"] in ("ok", "pending") and float(row["cost"] or 0) == 0

    def local_day(row):
        created = row["created_at"]
        return (created + offset).date() if isinstance(created, datetime) else None

    finished = [row for row in rows if row["status"] in ("ok", "pending", "blocked")]
    cached = sum(1 for row in finished if is_hit(row))
    today = date.today()
    today_rows = [row for row in finished if local_day(row) == today]

    def bucket(key_fn):
        out: dict = {}
        for row in finished:
            key = key_fn(row) or "-"
            item = out.setdefault(key, {"assets": 0, "cached": 0, "cost": 0.0})
            item["assets"] += 1
            item["cost"] = round(item["cost"] + float(row["cost"] or 0), 4)
            if is_hit(row):
                item["cached"] += 1
        return out

    model_bucket = [{"model": key, **value}
                    for key, value in sorted(bucket(lambda r: r["model"]).items(),
                                             key=lambda kv: -kv[1]["cost"])]
    scene_bucket = [{"scene": key,
                     "label": "爆款再创作" if key == "brief" else prompts.scene_label(key),
                     **value}
                    for key, value in sorted(bucket(lambda r: r["scene"]).items(),
                                             key=lambda kv: -kv[1]["assets"])]

    window = max(1, min(int(days or 7), 60))
    daily = []
    for back in range(window - 1, -1, -1):
        day = today - timedelta(days=back)
        day_rows = [row for row in finished if local_day(row) == day]
        daily.append({
            "date": day.strftime("%m-%d"),
            "assets": len(day_rows),
            "cached": sum(1 for row in day_rows if is_hit(row)),
            "cost": round(sum(float(row["cost"] or 0) for row in day_rows), 4),
        })

    review = {key: sum(1 for row in rows if row["review_status"] == key)
              for key in ("pending", "approved", "rejected")}
    billed = len(finished) - cached
    return {
        "total": {"assets": len(finished), "cached": cached, "billed": billed,
                  "hit_rate": round(cached / len(finished), 3) if finished else 0.0,
                  "cost": round(sum(float(row["cost"] or 0) for row in finished), 4)},
        "today": {"assets": len(today_rows), "cached": sum(1 for row in today_rows if is_hit(row)),
                  "cost": round(sum(float(row["cost"] or 0) for row in today_rows), 4)},
        "daily": daily,
        "by_model": model_bucket,
        "by_scene": scene_bucket,
        "review": review,
    }


# ---------------------------------------------------------------- 定时任务

class ScheduleRequest(BaseModel):
    name: str
    every_minutes: int = 60
    daily_at: str = ""
    enabled: bool = True
    params: dict = {}
    action: str = "pipeline"


class SchedulePatch(BaseModel):
    name: str | None = None
    every_minutes: int | None = None
    daily_at: str | None = None
    enabled: bool | None = None
    params: dict | None = None
    action: str | None = None


def _job_public(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != "params"} | {
        "params": row.get("params") or {},
        # 指向已下线数据源的任务（如苏宁下线前建的）要能在列表里一眼看出来，
        # 否则只有到「启用后按排期失败」才被发现
        "retired_source": scheduler.retired_source(row.get("params")),
        "running": bool(
            (RUN_STATE["running"] and RUN_STATE.get("schedule_job") == row["id"])
            or SNAPSHOT_STATE.get("job_id") == row["id"]),
    }


@app.get("/api/schedules")
def api_schedules():
    engine = get_engine()
    return {
        "items": [_job_public(row) for row in scheduler.list_jobs(engine)],
        "params_hint": list(scheduler.PARAM_KEYS),
        "sources": [row["name"] for row in _sources_with_state(engine) if row["available"]],
        "min_interval": scheduler.MIN_INTERVAL_MINUTES,
        "actions": list(scheduler.ACTIONS),
    }


@app.post("/api/schedules")
def api_schedule_create(body: ScheduleRequest):
    try:
        job_id = scheduler.create_job(
            get_engine(), name=body.name, every_minutes=body.every_minutes,
            daily_at=body.daily_at, params=body.params, enabled=body.enabled,
            action=body.action)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"id": job_id}


@app.put("/api/schedules/{job_id}")
def api_schedule_update(job_id: int, body: SchedulePatch):
    try:
        ok = scheduler.update_job(get_engine(), job_id, **body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not ok:
        raise HTTPException(404, "定时任务不存在")
    return {"id": job_id, "updated": True}


@app.delete("/api/schedules/{job_id}")
def api_schedule_delete(job_id: int):
    if not scheduler.delete_job(get_engine(), job_id):
        raise HTTPException(404, "定时任务不存在")
    return {"id": job_id, "deleted": True}


@app.post("/api/schedules/{job_id}/run")
def api_schedule_run(job_id: int):
    """立即执行一次（不等排期）。"""
    job = scheduler.get_job(get_engine(), job_id)
    if not job:
        raise HTTPException(404, "定时任务不存在")
    retired = scheduler.retired_source(job.get("params"))
    if retired:
        # 直接拦住：让它跑只会烧一次请求再记一条失败（源已下线，重试没有意义）
        raise HTTPException(409, f"数据源 {retired} 已下线，任务跑不了："
                                 f"请先改成本轮在用的源（{'/'.join(REGISTRY)}）")
    if RUN_STATE["running"]:
        raise HTTPException(409, "已有任务在运行")
    threading.Thread(target=_run_scheduled, args=(job,), daemon=True).start()
    return {"started": True, "id": job_id}


def _run_scheduled(job: dict):
    """跑一个定时任务：把 params 转成管线参数并复用 /api/run 的后台执行逻辑。"""
    engine = get_engine()
    if RUN_STATE["running"]:
        scheduler.record_skip(engine, job["id"], "已有任务在运行，本轮顺延")
        return
    if job.get("action") == "snapshot":
        _run_snapshot_job(job)
        return
    params = dict(job.get("params") or {})
    fields = set(getattr(RunRequest, "model_fields", None) or RunRequest.__fields__)
    body = RunRequest(**{key: value for key, value in params.items() if key in fields})
    RUN_STATE["schedule_job"] = job["id"]
    try:
        _run_job(body)
        # 阶段失败不会抛异常（异常隔离），所以还要看 stages 里的 failed
        failed = [name for name, row in (RUN_STATE.get("stages") or {}).items()
                  if (row or {}).get("status") == "failed"]
        error = RUN_STATE.get("error") or "；".join(f"{name} 阶段失败" for name in failed)
        scheduler.record_run(engine, job["id"], trace_id=RUN_STATE.get("trace_id") or "",
                             status="failed" if error else "ok", error=error)
    finally:
        RUN_STATE["schedule_job"] = None


def _run_snapshot_job(job: dict):
    """跑快照任务：采集+补价+落 product_snapshot（不分析、不生图）。"""
    engine = get_engine()
    params = dict(job.get("params") or {})
    SNAPSHOT_STATE.update(job_id=job["id"], name=job.get("name"),
                          started_at=clock.now().isoformat(timespec="seconds"))
    try:
        result = snapshot.capture(
            engine,
            source=params.get("source") or DEFAULT_SOURCE,
            limit=int(params.get("limit") or 100),
            category=params.get("category") or "女鞋",
            with_price=params.get("with_price", True) not in (False, "false", "0"),
            sort=params.get("sort") or "sales",
        )
        status = "ok" if result.get("status") == "ok" else "failed"
        error = "" if status == "ok" else (result.get("reason") or "快照失败")
        summary = _snapshot_summary(result)
        scheduler.record_run(engine, job["id"], trace_id="", status=status, error=error,
                             summary=summary)
        logger.info("快照任务完成：#%s %s（%s）", job["id"], job["name"], summary)
    except Exception as exc:  # noqa: BLE001
        logger.exception("快照任务执行失败：#%s %s", job["id"], job["name"])
        scheduler.record_run(engine, job["id"], status="failed",
                             error=str(exc)[:255], summary="执行失败：" + str(exc)[:80])
    finally:
        SNAPSHOT_STATE.update(job_id=None, name=None, started_at=None)


def _snapshot_summary(result: dict) -> str:
    """把快照结果转成一句人话，直接显示在任务列表里。"""
    if result.get("status") != "ok":
        return result.get("reason") or "未执行"
    rows = result.get("rows")
    snaps = result.get("snapshot_rows")
    priced = result.get("priced")
    text = "采集 %s 个商品 · 落 %s 条快照" % (rows, snaps)
    if priced is not None and rows:
        text += " · %s 条有价" % priced
    return text


@app.get("/api/snapshots")
def api_snapshots(limit: int = 60, category: str = ""):
    """最近快照明细（时间倒序），供前端验证定时快照与后续拐点/曲线看板。"""
    return {"items": snapshot.recent(get_engine(), limit=limit, category=category or None)}


@app.get("/api/trend/curves")
def api_trend_curves(category: str = "女鞋", limit: int = 100):
    """热度/价格时间序列与升温拐点，给看板画曲线。"""
    return trend.curves(get_engine(), category=category or None, limit=limit)


def _scheduler_loop(poll_seconds: float = 20.0):
    """后台轮询：到点就跑。停机会错过的时间点，重启后会补跑一次。"""
    logger.info("定时任务调度线程已启动（每 %s 秒检查一次）", poll_seconds)
    while True:
        try:
            for job in scheduler.due_jobs(get_engine()):
                if RUN_STATE["running"]:
                    scheduler.record_skip(get_engine(), job["id"], "已有任务在运行，本轮顺延")
                    continue
                logger.info("定时任务到点执行：#%s %s", job["id"], job["name"])
                _run_scheduled(job)
        except Exception:  # noqa: BLE001
            logger.exception("定时任务调度出错（不影响其他功能）")
        time.sleep(max(5.0, float(poll_seconds)))


def start_scheduler(poll_seconds: float = 20.0) -> None:
    if env_get("SCHEDULER_ENABLED", "1") == "0":
        logger.info("SCHEDULER_ENABLED=0，定时任务调度不启动")
        return
    threading.Thread(target=_scheduler_loop, args=(poll_seconds,), daemon=True,
                     name="hotshot-scheduler").start()


def _log_timezone() -> None:
    """启动时打印生效时区：调度与每日额度都按进程本地时区算，云主机默认 UTC 会错 8 小时。"""
    hours = guard.utc_offset().total_seconds() / 3600
    zone = env_get("TZ", "")
    logger.info("业务时区：UTC%+g（TZ=%s，本地时区 %s）", hours,
                zone or "系统默认", time.strftime("%Z"))
    hint = timezone_hint(hours)
    if hint:
        logger.warning(hint)


app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")


if __name__ == "__main__":
    import uvicorn

    _log_timezone()
    settings_store.prime(get_engine())      # 限流值缓存，供 imagegen 读取
    scheduler.ensure_default_snapshot_job(get_engine())   # 首次启动建默认快照任务
    start_scheduler(float(env_get("SCHEDULER_POLL", "20")))
    # 无登录鉴权：默认 0.0.0.0 是为了本机 + 局域网（手机）都能开；要收窄改成 WEB_HOST=127.0.0.1
    uvicorn.run(app, host=env_get("WEB_HOST", "0.0.0.0"),
                port=int(env_get("WEB_PORT", "8787")))

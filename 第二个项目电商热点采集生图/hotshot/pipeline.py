"""管线编排：collect -> images -> analyze -> trend -> genimage -> review -> report -> export。

阶段名与方案第 8 节一致。当前用顺序执行 + 落库记录，
各阶段已拆成独立函数，后续可原样搬进 LangGraph 节点（不需要改业务逻辑）。
"""
import logging
import uuid
from datetime import date
from pathlib import Path

from PIL import Image
from sqlalchemy import select

from hotshot import assets as assets_mod
from hotshot import cancellation
from hotshot import clock
from hotshot import (checkpoint, clustering, exporter, guard, imagegen, imageops, moderation, pricing,
                     prompt_store, prompts, report, selection, settings_store, textclean, trend, vlm)
from hotshot.config import settings
from hotshot.db import get_engine
from hotshot.models import generated_asset, product_image, product_item, task_run
from hotshot.sources import DEFAULT_SOURCE, fetch_items


logger = logging.getLogger("hotshot.pipeline")

STAGES = ("collect", "images", "analyze", "trend", "genimage", "review", "report", "export")

# 质量闸门阈值
MIN_BRIGHTNESS = 25.0
MAX_BRIGHTNESS = 250.0


def _record(engine, trace_id, stage, started_at, outcome, input_summary="", error=None):
    with engine.begin() as conn:
        conn.execute(
            task_run.insert().values(
                stage=stage,
                trace_id=trace_id,
                started_at=started_at,
                finished_at=clock.utcnow(),
                status=outcome.get("status", "ok"),
                input_summary=input_summary,
                output_summary=str(outcome)[:900],
                error=error,
            )
        )


def _checkpoint(engine, ctx, stage, status="running"):
    """阶段级断点：只有 STAGES 里的阶段会推进断点位置（regen 等补充阶段不改变断点）。"""
    if stage in STAGES:
        ctx["stage"] = stage
        status = "done" if stage == STAGES[-1] else status
    try:
        checkpoint.save(engine, ctx, ctx.get("stage") or stage, status=status)
    except Exception as exc:  # noqa: BLE001
        logger.warning("写断点失败（不影响主流程）：%s", exc)


def _run_stage(engine, ctx, stage, func, input_summary=""):
    """执行一个阶段：统一计时、落 task_run、写断点、异常隔离（单阶段失败不中断整条链）。"""
    started_at = clock.utcnow()
    try:
        outcome = func() or {}
        _record(engine, ctx["trace_id"], stage, started_at, outcome, input_summary)
        _checkpoint(engine, ctx, stage)
        return outcome
    except cancellation.Cancelled as exc:
        # 用户主动取消：记成 cancelled，并把 ctx 标上 cancelled 让整条链停下来。
        # 断点仍保持 running —— 取消后还能续跑，这正是「取消」而不是「作废」的意义。
        logger.info("阶段 %s 被用户取消：%s", stage, exc)
        ctx["cancelled"] = True
        ctx["errors"][stage] = f"已取消：{exc}"
        _record(engine, ctx["trace_id"], stage, started_at, {"status": "cancelled"},
                input_summary, error=str(exc)[:200])
        _checkpoint(engine, ctx, stage)
        return {"status": "cancelled"}
    except Exception as exc:  # noqa: BLE001
        logger.exception("阶段 %s 失败", stage)
        ctx["errors"][stage] = str(exc)[:300]
        _record(engine, ctx["trace_id"], stage, started_at, {"status": "failed"},
                input_summary, error=str(exc)[:900])
        _checkpoint(engine, ctx, stage, status="failed")
        return {}


def _store_products(engine, ctx, items):
    """把标准化商品写入 product_item（按 platform+origin_id 全局去重，返回条目列表）。"""
    # collection_date 是「哪天的榜」，按本地日期算；collected_at / updated_at 落库统一走 UTC
    today, now = date.today(), clock.utcnow()
    entries = []
    with engine.begin() as conn:
        for item in items:
            values = {
                "platform": item.platform, "site": item.site, "origin_id": item.origin_id, "title": item.title,
                "price": item.price, "sales": item.sales, "shop": item.shop,
                "category": item.category, "rank": item.rank, "rank_type": item.rank_type,
                "url": item.url, "heat_metrics": item.heat_metrics,
                "collection_date": today, "collected_at": now, "updated_at": now,
            }
            existing = conn.execute(
                select(product_item.c.id).where(
                    (product_item.c.platform == item.platform)
                    & (product_item.c.origin_id == item.origin_id)
                )
            ).scalar()
            if existing:
                # 不能用 None 覆盖已有值：有的源（如历史上的苏宁列表页）价格是异步填充的，采集阶段拿不到，
                # 直接写 None 会把「热度快照」补好的价格抹掉（2026-10-09 实际发生过）。
                patch = {key: value for key, value in values.items()
                         if value is not None and value != ""}
                conn.execute(product_item.update().where(
                    product_item.c.id == existing).values(**patch))
                product_id = existing
            else:
                product_id = conn.execute(product_item.insert().values(**values)).inserted_primary_key[0]
            entries.append({"id": product_id, "item": item})
    ctx["products"] = entries
    # 选品分落完库立刻算一次：选品结论不能挂在「下载图片 / 调模型看图」后面
    # （算式与依据见 hotshot/selection.py，这里不联网、不花钱）
    return {"status": "ok", "rows": len(entries),
            "scored": selection.apply(engine, [entry["id"] for entry in entries])["changed"]}


def _budget_gate(engine, model):
    """生图前的熔断 + 额度检查。返回 (allowed, reason)。"""
    if guard.is_open(engine):
        state = guard.breaker_state(engine)
        return False, f"生图已熔断（{state.get('reason') or '生图连续失败'}），人工重置后才会继续调用模型"
    check = guard.budget_check(engine, planned=1, model=model)
    if not check["allowed"]:
        return False, check["reason"]
    return True, ""


def _make_thumb_rel(out_path, stem):
    """给生图产物补一张缩略图，返回相对 settings.root 的路径（失败返回 None）。"""
    thumb = imageops.thumb_from_file(out_path, settings.gen_dir / "thumbs" / f"{stem}_thumb.jpg")
    return str(thumb.relative_to(settings.root)).replace("\\", "/") if thumb else None


def _generate_with_retry(engine, prompt, ref_path, *, model, use_cache, ref_phash,
                         seed=None, attempts=2):
    """生图调用：瞬时错误（超时/5xx/429）重试一次；最终失败计入熔断计数。"""
    result = None
    for attempt in range(max(1, attempts)):
        result = imagegen.generate(prompt, ref_path, use_cache=use_cache, model=model,
                                   ref_phash=ref_phash, seed=seed)
        if result.ok:
            guard.record_success(engine)
            return result
        if attempt + 1 < attempts and guard.classify_error(result.error) == "transient":
            logger.warning("生图瞬时失败，重试一次：%s", result.error)
            continue
        break
    guard.record_failure(engine, result.error)
    return result


_RISK_MARKERS = ("风控", "访问频繁", "验证码", "滑块", "机器人", "robot", "403", "429",
                 "too many", "频繁")


def _maybe_pause_on_risk(engine, source, exc):
    """采集报错疑似风控时自动暂停该数据源并写告警（设置页可人工恢复）。"""
    text = str(exc)
    if not any(marker in text.lower() or marker in text for marker in _RISK_MARKERS):
        return False
    settings_store.pause(engine, source, reason=f"疑似风控：{text[:120]}", manual=False)
    guard.alert(engine, "risk", f"数据源 {source} 疑似触发风控，已自动暂停：{text[:120]}",
                level="error", payload={"source": source})
    logger.warning("数据源 %s 疑似风控，已自动暂停", source)
    return True


def stage_collect(engine, ctx, source, limit, category, sort=None):
    """采集：调用数据源适配器并入库；被暂停的数据源直接拒绝并说明原因。

    sort 只在适配器支持时生效；当前两个注册源都不收 sort（历史上只有苏宁支持 'sales'），
    所以实际排序由各源默认口径决定，这个参数目前是空转。
    """
    paused, reason = settings_store.is_paused(engine, source)
    if paused:
        raise RuntimeError(
            f"数据源 {source} 已暂停：{reason or '人工停用'}"
            "（在「设置」页的数据源里恢复后再跑）")
    try:
        items = fetch_items(source, limit=limit, category=category, sort=sort)
    except Exception as exc:  # noqa: BLE001
        _maybe_pause_on_risk(engine, source, exc)
        raise
    # 标题命中敏感词只告警不丢商品（标题来自平台，不是我们的文案）
    flagged = 0
    for item in items:
        found = moderation.check_title(engine, item.title)
        if found:
            flagged += 1
            guard.alert(engine, "content",
                        f"商品标题命中敏感词 {','.join(found)}：{item.title[:40]}",
                        level="warning",
                        payload={"source": source, "origin_id": item.origin_id, "words": found})
    outcome = _store_products(engine, ctx, items)
    outcome["flagged"] = flagged
    return outcome


def stage_images(engine, ctx, per_product=1, clean_text=False, reclean=False):
    """图片：下载 -> 校验 -> 归一化 -> 落盘 -> 擦除包装文字，写 product_image。"""
    downloaded = failed = reused = cleaned = clean_failed = 0
    for entry in ctx["products"]:
        cancellation.check()          # 取消后不再下新的图（已下的保留）
        product_id, item = entry["id"], entry["item"]
        for index, url in enumerate(item.image_urls[:per_product], 1):
            with engine.connect() as conn:
                row = conn.execute(
                    select(product_image).where(
                        (product_image.c.product_id == product_id)
                        & (product_image.c.source_url == url)
                    )
                ).mappings().first()
            if row and row["status"] == "ok" and (settings.root / row["local_path"]).exists():
                record = dict(row)
                outcome = _clean_image(engine, record, clean_text, reclean)
                if outcome == "clean":
                    cleaned += 1
                elif outcome == "fail":
                    clean_failed += 1
                ctx["images"].append(record)
                reused += 1
                continue
            try:
                meta = imageops.ingest(url, settings.product_image_dir / str(product_id), f"main_{index}")
                with engine.begin() as conn:
                    if row:
                        conn.execute(product_image.update().where(product_image.c.id == row["id"]).values(
                            **meta, status="ok", error=None))
                        image_id = row["id"]
                    else:
                        image_id = conn.execute(product_image.insert().values(
                            product_id=product_id, role="main", source_url=url,
                            status="ok", **meta)).inserted_primary_key[0]
                    conn.execute(product_item.update().where(product_item.c.id == product_id).values(
                        image_count=index))
                record = {"id": image_id, "product_id": product_id, "status": "ok", **meta}
                outcome = _clean_image(engine, record, clean_text, reclean)
                if outcome == "clean":
                    cleaned += 1
                elif outcome == "fail":
                    clean_failed += 1
                ctx["images"].append(record)
                downloaded += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("图片处理失败 %s：%s", url[:80], exc)
                with engine.begin() as conn:
                    if row:
                        conn.execute(product_image.update().where(product_image.c.id == row["id"]).values(
                            status="failed", error=str(exc)[:250]))
                    else:
                        conn.execute(product_image.insert().values(
                            product_id=product_id, role="main", source_url=url,
                            status="failed", error=str(exc)[:250]))
                failed += 1
    return {"status": "ok", "downloaded": downloaded, "reused": reused,
            "cleaned": cleaned, "clean_failed": clean_failed, "failed": failed}
def _clean_image(engine, record, enabled=True, force=False):
    """擦掉参考图上的包装文字，结果写回 product_image（已处理过则跳过）。

    实测参考图上的文字会被生图模型重绘且出错（「精华霜」->「框华霜」），
    提示词禁止无效（文字本来就在输入图里），所以生成前先擦掉。
    擦除是本地算力，只有检测要调视觉模型（每张 2 次调用）。
    返回 "clean" / "skip" / "fail"。
    """
    if not enabled or not settings.api_key:
        return "skip"
    if not force and record.get("clean_path") and (settings.root / record["clean_path"]).exists():
        return "skip"
    path = settings.root / (record.get("local_path") or "")
    if not path.exists():
        return "skip"
    try:
        result = textclean.clean_reference(path, path.with_name(f"{path.stem}_clean.jpg"))
        if not result:
            # 检测不到文字 / 擦字被质量闸门否决：清掉旧的 clean 引用，让生图用原图
            with engine.begin() as conn:
                conn.execute(product_image.update().where(product_image.c.id == record["id"]).values(
                    clean_path=None, clean_phash=None, text_boxes=None))
            return "skip"
        with engine.begin() as conn:
            conn.execute(product_image.update().where(product_image.c.id == record["id"]).values(**result))
        record.update(result)
        return "clean"
    except Exception as exc:  # noqa: BLE001
        logger.warning("文字擦除失败 %s：%s", record.get("local_path"), exc)
        return "fail"


def stage_analyze(engine, ctx, force=False):
    """分析：视觉模型看商品图 -> 卖点 + 外观描述，写入 analysis_detail；再刷新选品分。

    已有分析结果默认复用：视觉模型输出每次都会漂移，若每轮重跑会导致提示词变化，
    进而让生图缓存全部失效（实测重跑一次多花了 10 张图的钱）。--reanalyze 可强制刷新。

    选品分不依赖模型的措辞（算式与依据见 hotshot/selection.py），采集阶段已经先算过一遍，
    这里只是把卖点因子加进来；复用分支同样会重算（佣金或候选池变了分数就该跟着变），
    分数没变则不写库，避免无谓的 updated_at 抖动。
    """
    analyzed = reused = rescored = 0
    for entry in ctx["products"]:
        cancellation.check()
        product_id = entry["id"]
        with engine.connect() as conn:
            cached = conn.execute(
                select(product_item.c.analysis_detail).where(product_item.c.id == product_id)
            ).scalar()
        analysis = cached if (not force and isinstance(cached, dict) and cached.get("desc")) else None
        if analysis is not None:
            ctx["analysis"][product_id] = analysis
            reused += 1
        else:
            image = next((row2 for row2 in ctx["images"]
                          if row2["product_id"] == product_id and row2["status"] == "ok"), None)
            if not image:
                continue
            path = settings.root / image["local_path"]
            if not path.exists():
                continue
            analysis = vlm.analyze(path, entry["item"].title)
            ctx["analysis"][product_id] = analysis
            with engine.begin() as conn:
                conn.execute(product_item.update().where(product_item.c.id == product_id).values(
                    analysis_detail=analysis, updated_at=clock.utcnow()))
            analyzed += 1
        rescored += selection.apply(engine, [product_id])["changed"]
    return {"status": "ok", "analyzed": analyzed, "reused": reused, "rescored": rescored}


def stage_trend(engine, ctx, category=None, force=False):
    """品类爆款分析：同品类多张图一次交给视觉模型，提炼共性并落盘 data/trends/。

    结果会被生图阶段注入提示词（融入爆款元素），也供 UI 展示。
    已有分析结果默认复用，force=True 强制重跑。
    """
    if not category:
        ctx["trend"] = {}
        return {"status": "skip"}
    loaded = trend.load(category)
    if loaded.get("summary") and not force:
        ctx["trend"] = loaded
        return {"status": "reused", "category": category}
    picks = []
    for entry in ctx["products"]:
        cancellation.check()
        image = next((row for row in ctx["images"]
                      if row["product_id"] == entry["id"] and row["status"] == "ok"), None)
        if image:
            picks.append((settings.root / image["local_path"], entry["item"].title))
    if not picks:
        ctx["trend"] = {}
        return {"status": "skip", "reason": "本批无可用图片"}

    # 同源塌缩：20 家店用同一套素材时全量丢给 VLM，它会把「某一家供应商的修图风格」
    # 总结成市场规律——这正是参考池最大的偏差来源。按指纹合并，每组只留 medoid 代表图。
    # 组规模转成元数据带给模型：被广泛复制本身就是热度信号，塌缩时不该连信号一起丢。
    merged, images, titles = _collapse_reference_pool(picks)
    result = trend.analyze_and_save(category, images, titles)
    ctx["trend"] = result
    return {"status": "ok", "category": category, "images": len(images),
            "collapsed": merged, "has_summary": bool(result.get("summary"))}


def _collapse_reference_pool(picks, threshold=None) -> tuple[int, list, list]:
    """参考图池去同源：返回 (合并掉的张数, 代表图路径, 带组规模的标题)。

    指纹算不出来/文件打不开的图**原样保留**——参考池宁可多留一张，
    也不能因为算不出指纹就把有效参考图丢掉（这是 `clustering.collapse` 与
    台账用的 `assign_groups` 的关键差别：台账宁可漏标，参考池宁可多留）。
    """
    threshold = clustering.THRESHOLD_DCT_LOOSE if threshold is None else threshold
    items = []
    for index, (path, _) in enumerate(picks):
        try:
            fingerprint = imageops.phash_dct(Image.open(path).convert("RGB"))
        except Exception as exc:  # noqa: BLE001 - 单张读不了不该拖垮整条趋势分析
            logger.warning("参考图指纹计算失败，原样保留：%s（%s）", path, exc)
            fingerprint = ""
        items.append({"id": index, "phash": fingerprint})

    collapsed = clustering.collapse(items, threshold=threshold)
    images, titles = [], []
    for entry in collapsed:
        path, title = picks[entry["id"]]
        images.append(path)
        titles.append(f"{title}（此图代表 {entry['size']} 个在售商品，同一素材被多家店铺复用）"
                      if entry["size"] > 1 else title)
    return len(picks) - len(collapsed), images, titles

def stage_genimage(engine, ctx, scenes, use_cache=True, model=None, variants=1,
                   creative=False, style_desc=None, auto_scene=True, brief=True, gate=True):
    """生图：按 商品 × 场景 × 变体 调用生图模型，产物落盘并写 generated_asset。

    variants 控制在同一 商品×场景 下出几版图：第 1 版默认构图，第 2..N 版
    用不同的镜头/视角提示词（见 prompts.VARIANT_LIBRARY）。缓存键含提示词，
    换变体不会覆盖旧产物，报告里能同屏对比挑选。
    trend 分析结果（品类爆款共性）会注入提示词；model 为空时用配置默认。
    creative=True 且给 style_desc 时进入借鉴式创作：参考图只借鉴风格/材质/配色、
    构图，不复刻原图；提示词由「用户需求描述 + 爆款共性」合成。
    auto_scene=True 时由视觉模型按商品图（+用户描述）自动挑选拍摄场景，不受人为指定约束；
    此时 variants 表示每商品总出图数（模型挑几个场景就配几个构图）。
    """
    explicit_model = model
    model = model or settings.image_model
    settings_store.prime(engine)          # 设置页改过的预算/QPS 立即生效
    trend_data = ctx.get("trend") or {}
    # 用户自定义提示词模板：按 类目/场景 命中则覆盖内置模板；同一 stage 内只查一次库
    tpl_params = ctx.get("params") or {}
    tpl_category = (tpl_params.get("category") or tpl_params.get("trend_category") or "").strip()
    tpl_cache: dict[tuple[str, str], dict | None] = {}

    def tpl_row(kind: str, scene: str = "") -> dict | None:
        key = (kind, scene)
        if key not in tpl_cache:
            tpl_cache[key] = prompt_store.resolve(engine, kind, tpl_category, scene)
        return tpl_cache[key]

    def tpl(kind: str, scene: str = "") -> str | None:
        return ((tpl_row(kind, scene) or {}).get("content") or "").strip() or None

    def tpl_id(kind: str, scene: str = ""):
        return (tpl_row(kind, scene) or {}).get("id")

    def tpl_used() -> list[str]:
        return sorted({row["name"] for row in tpl_cache.values() if row})

    # 选品阈值：分析阶段给的 match_score 低于阈值就跳过（0 = 不筛）
    min_score = float(settings_store.limits(engine).get("min_match_score") or 0)
    scores: dict[int, float] = {}
    if min_score > 0 and ctx["products"]:
        with engine.connect() as conn:
            scores = {row["id"]: float(row["match_score"] or 0) for row in conn.execute(
                select(product_item.c.id, product_item.c.match_score).where(
                    product_item.c.id.in_(tuple(entry["id"] for entry in ctx["products"]))
                )).mappings()}

    variant_keys = prompts.variant_choices(max(1, variants))
    fallback_scenes = list(scenes) or list(prompts.DEFAULT_SCENES)[:1]
    mode = "creative" if creative else "i2i"
    created = cached = reused = failed = skipped = blocked = filtered = 0
    # 借鉴式创作（brief）：整批采集图只作参考——自动拼成一张参考网格，
    # 用「爆火共性 + 用户描述」写一条再创作提示词，每轮按 variants 出总图数，
    # 不再按商品逐个出图
    if creative and style_desc and brief:
        brief_images = [row for row in ctx["images"] if row.get("status") == "ok"
                        and (min_score <= 0 or scores.get(row["product_id"], 0) >= min_score)]
        if brief_images:
            product_id = brief_images[0]["product_id"]
            image = brief_images[0]
            # 参考网格仅作人工查看/报告展示用；不喂给生图模型——
            # 编辑型模型（如 Qwen-Image-Edit）会把输入图原样吐回，导致“三张原图拼起来”
            grid = imageops.make_reference_grid(
                [settings.root / row["local_path"] for row in brief_images[:4]],
                settings.gen_dir / f"brief_{ctx['trace_id']}.png",
            )
            analysis = ctx["analysis"].get(product_id) or {}
            desc = style_desc or analysis.get("desc") or ""
            # 爆款再创作 = 文生图：只喂「用户描述 + 爆火共性」提示词；
            # 默认换用文生图模型 Qwen-Image（用户显式指定模型时尊重其选择）
            brief_model = model if explicit_model else "Qwen/Qwen-Image"
            for variant in variant_keys:
                prompt = prompts.build_brief_prompt(
                    desc, trend_data, variant,
                    override_template=tpl("brief", "brief"))
                brief_seed = imagegen.seed_for(prompt)
                safe, found = moderation.check_prompt(engine, prompt)
                if not safe:
                    guard.alert(engine, "content",
                                f"提示词命中敏感词 {','.join(found)}，已跳过本次生图",
                                level="warning", payload={"scene": "brief", "variant": variant})
                    filtered += 1
                    continue
                key = imagegen.cache_key(prompt, None, settings.image_size, brief_model, "", brief_seed)
                with engine.connect() as conn:
                    existing = conn.execute(
                        select(generated_asset).where(generated_asset.c.cache_key == key)
                    ).mappings().first()
                if existing:
                    ctx["assets"].append(dict(existing))
                    reused += 1
                    continue

                allowed, reason = _budget_gate(engine, brief_model)
                if not allowed:
                    guard.alert(engine, "budget", reason, level="error",
                                payload={"stage": "genimage", "scene": "brief", "variant": variant})
                    logger.warning("生图被拦截：%s", reason)
                    blocked += 1
                    break

                def mark_failed(cache_key, prompt_text, error):
                    with engine.begin() as conn:
                        conn.execute(generated_asset.insert().values(
                            product_id=product_id, source_image_id=image.get("id"),
                            mode="creative", ref_variant="brief", model=brief_model,
                            scene="brief", variant=variant, scene_label="爆款再创作",
                            template_id=tpl_id("brief", "brief"),
                            prompt=prompt_text, size=settings.image_size, status="failed",
                            cost=0, review_status="pending", cache_key=cache_key, error=error))

                result = _generate_with_retry(engine, prompt, None, model=brief_model,
                                              use_cache=use_cache, ref_phash="",
                                              seed=brief_seed)
                if not result.ok:
                    logger.warning("再创作生图失败：%s", result.error)
                    mark_failed(key, prompt, result.error)
                    failed += 1
                    continue

                out_path = settings.gen_dir / f"brief_{variant}_{key[:8]}.png"
                out_path.parent.mkdir(parents=True, exist_ok=True)
                if not out_path.exists():
                    out_path.write_bytes(result.images[0])
                thumb_rel = _make_thumb_rel(out_path, f"brief_{variant}_{key[:8]}")

                # AI 合规质检：无人物/脚部、单双同款纯色、无男鞋、无文字；
                # 不合规则用强化提示词最多重试 2 次，仍不合规标记失败不产出
                verdict = vlm.verify_brief_image(out_path) if gate else {"ok": True, "issues": []}
                retry_prompt, retry_key, retry_path, retry_result = prompt, key, out_path, result
                attempt = 0
                while gate and not verdict.get("ok") and attempt < 2:
                    attempt += 1
                    reasons = "、".join(verdict.get("issues") or [])
                    logger.warning("brief 产物不合规（%s），强化提示词重试第 %d 次", reasons, attempt)
                    retry_prompt = prompt + prompts.BRIEF_HARD_OVERRIDE + f" (STRICT ATTEMPT {attempt})"
                    retry_seed = imagegen.seed_for(retry_prompt)
                    retry_key = imagegen.cache_key(retry_prompt, None, settings.image_size, brief_model, "", retry_seed)
                    allowed, reason = _budget_gate(engine, brief_model)
                    if not allowed:
                        guard.alert(engine, "budget", reason, level="error",
                                    payload={"stage": "genimage", "scene": "brief", "retry": True})
                        logger.warning("强化重试被拦截：%s", reason)
                        blocked += 1
                        retry_result = None
                        break
                    retry_result = _generate_with_retry(engine, retry_prompt, None, model=brief_model,
                                                        use_cache=False, ref_phash="",
                                                        seed=retry_seed)
                    if not retry_result.ok:
                        mark_failed(retry_key, retry_prompt, retry_result.error)
                        failed += 1
                        retry_result = None
                        break
                    retry_path = settings.gen_dir / f"brief_{variant}_{retry_key[:8]}.png"
                    if not retry_path.exists():
                        retry_path.write_bytes(retry_result.images[0])
                    verdict = vlm.verify_brief_image(retry_path)
                    if verdict.get("ok"):
                        key, prompt, out_path, result = retry_key, retry_prompt, retry_path, retry_result
                        break
                if gate and not verdict.get("ok"):
                    if retry_result is not None:
                        mark_failed(retry_key, retry_prompt,
                                    f"AI质检不合格：{'、'.join(verdict.get('issues') or [])}（强化重试后仍不合规）")
                        failed += 1
                    continue

                with engine.begin() as conn:
                    asset_id = conn.execute(generated_asset.insert().values(
                        product_id=product_id, source_image_id=image.get("id"),
                        mode="creative", ref_variant="brief", model=brief_model,
                        scene="brief", variant=variant, scene_label="爆款再创作",
                        template_id=tpl_id("brief", "brief"), thumb_path=thumb_rel,
                        prompt=prompt, size=settings.image_size,
                        local_path=str(out_path.relative_to(settings.root)),
                        cost=0 if result.cached else pricing.image_price(brief_model),
                        status="pending", review_status="pending", cache_key=key)).inserted_primary_key[0]
                ctx["assets"].append({"id": asset_id, "product_id": product_id,
                                      "scene": "brief", "variant": variant,
                                      "scene_label": "爆款再创作", "prompt": prompt,
                                      "local_path": str(out_path.relative_to(settings.root)),
                                      "ref_variant": "brief", "status": "pending"})
                if result.cached:
                    cached += 1
                else:
                    created += 1
        else:
            skipped = len(ctx["products"])
        return {"status": "ok", "created": created, "cached": cached,
                "reused": reused, "failed": failed, "skipped": skipped, "blocked": blocked,
                "filtered": filtered, "templates": tpl_used()}
    for entry in ctx["products"]:
        cancellation.check()          # 生图最贵：先查取消，别再多花一次钱
        product_id = entry["id"]
        if min_score > 0 and scores.get(product_id, 0) < min_score:
            logger.info("商品 %s match_score %.1f 低于阈值 %.1f，跳过生图",
                        product_id, scores.get(product_id, 0), min_score)
            skipped += 1
            continue
        image = next((row for row in ctx["images"]
                      if row["product_id"] == product_id and row["status"] == "ok"), None)
        if not image:
            skipped += 1
            continue
        ref_path = settings.root / image["local_path"]
        ref_phash = image.get("phash") or ""
        clean = image.get("clean_path")
        blank_surface = False
        if clean and (settings.root / clean).exists():   # 有擦除版就优先用它
            ref_path = settings.root / clean
            blank_surface = True
            # 感知哈希对小块文字不敏感（实测擦除前后 phash 相同），加前缀区分两种参考图
            ref_phash = "clean:" + (image.get("clean_phash") or ref_phash)
        ref_variant = "clean" if blank_surface else "raw"
        if not imagegen.supports_reference(model):
            # 文生图模型不读参考图，产物完全由提示词决定——标成「原图/已擦字」会让人
            # 以为模型看过采集图，报告里就会得出「参考图起作用了」这种错结论
            ref_variant = "prompt"
        analysis = ctx["analysis"].get(product_id) or {}
        if imagegen.supports_reference(model):
            subject = analysis.get("desc") or entry["item"].title
        else:
            # 文生图不读参考图：把 VLM 外观描述 + 爆款鞋型/材质/配色拼成完整主体描述，
            # 否则只剩一句模糊 desc（甚至原始标题），模型只能凭空捏造型
            subject = prompts.text_subject(analysis, entry["item"].title, trend_data)
        if auto_scene:
            # 模型挑场景：挑出几个场景就配几个构图，总出图数封顶 variants
            desc = style_desc or subject
            scene_plan = vlm.choose_scenes(ref_path, prompts.SCENE_LIBRARY,
                                           limit=max(1, variants), description=desc)
            if not scene_plan:
                scene_plan = fallback_scenes[:1]
            pairings = [(scene_plan[i % len(scene_plan)], variant_keys[i])
                        for i in range(len(variant_keys))]
        else:
            scene_plan = scenes
            pairings = [(scene, variant) for variant in variant_keys for scene in scene_plan]
        for scene, variant in pairings:
            allowed, reason = _budget_gate(engine, model)
            if not allowed:
                guard.alert(engine, "budget", reason, level="error",
                            payload={"stage": "genimage", "scene": scene, "product_id": product_id})
                logger.warning("生图被拦截：%s", reason)
                blocked += 1
                break
            if creative and style_desc:
                prompt = prompts.build_creative_prompt(
                    description=style_desc, scene_key=scene,
                    blank_surface=blank_surface, trend=trend_data, variant=variant,
                    override_template=tpl("creative", scene))
                used_template = tpl_id("creative", scene)
            else:
                prompt = prompts.build_prompt(scene, subject, blank_surface=blank_surface,
                                              trend=trend_data, variant=variant,
                                              override_template=tpl("scene", scene),
                                              has_reference=imagegen.supports_reference(model))
                used_template = tpl_id("scene", scene)
            safe, found = moderation.check_prompt(engine, prompt)
            if not safe:
                guard.alert(engine, "content",
                            f"提示词命中敏感词 {','.join(found)}，已跳过本次生图",
                            level="warning",
                            payload={"scene": scene, "product_id": product_id})
                filtered += 1
                continue
            seed = imagegen.seed_for(prompt)
            key = imagegen.cache_key(prompt, ref_path, settings.image_size, model, ref_phash, seed)
            with engine.connect() as conn:
                existing = conn.execute(
                    select(generated_asset).where(generated_asset.c.cache_key == key)
                ).mappings().first()
            if existing:
                ctx["assets"].append(dict(existing))
                reused += 1
                continue

            result = _generate_with_retry(engine, prompt, ref_path, model=model,
                                          use_cache=use_cache, ref_phash=ref_phash,
                                          seed=seed)
            if not result.ok:
                logger.warning("生图失败 %s/%s/%s：%s", product_id, scene, variant, result.error)
                with engine.begin() as conn:
                    conn.execute(generated_asset.insert().values(
                        product_id=product_id, source_image_id=image["id"], mode=mode,
                        ref_variant=ref_variant, model=model, scene=scene, variant=variant,
                        scene_label=prompts.scene_label(scene), prompt=prompt,
                        size=settings.image_size, status="failed", cost=0,
                        review_status="pending", cache_key=key, error=result.error))
                failed += 1
                continue

            out_path = settings.gen_dir / f"{product_id}_{scene}_{key[:8]}.png"
            out_path.parent.mkdir(parents=True, exist_ok=True)
            if not out_path.exists():
                out_path.write_bytes(result.images[0])
            thumb_rel = _make_thumb_rel(out_path, f"{product_id}_{scene}_{key[:8]}")
            with engine.begin() as conn:
                asset_id = conn.execute(generated_asset.insert().values(
                    product_id=product_id, source_image_id=image["id"], mode=mode,
                    ref_variant=ref_variant, model=model, scene=scene, variant=variant,
                    scene_label=prompts.scene_label(scene), prompt=prompt,
                    template_id=used_template, thumb_path=thumb_rel,
                    size=settings.image_size, local_path=str(out_path.relative_to(settings.root)),
                    cost=0 if result.cached else pricing.image_price(model),
                    status="pending", review_status="pending", cache_key=key)).inserted_primary_key[0]
            ctx["assets"].append({"id": asset_id, "product_id": product_id, "scene": scene,
                                  "variant": variant,
                                  "scene_label": prompts.scene_label(scene), "prompt": prompt,
                                  "local_path": str(out_path.relative_to(settings.root)),
                                  "ref_variant": ref_variant, "status": "pending"})
            if result.cached:
                cached += 1
            else:
                created += 1

    return {"status": "ok", "created": created, "cached": cached,
            "reused": reused, "failed": failed, "skipped": skipped, "blocked": blocked,
            "filtered": filtered, "templates": tpl_used()}


def stage_review(engine, ctx):
    """质量闸门：文件可用性 + 尺寸 + 亮度 + 纯色/黑图检测，给出质量分。"""
    passed = blocked = failed = 0
    for asset in ctx["assets"]:
        if asset.get("status") in ("failed", "superseded"):
            continue
        path = settings.root / (asset.get("local_path") or "")
        if not path.exists():
            with engine.begin() as conn:
                conn.execute(generated_asset.update().where(generated_asset.c.id == asset["id"]).values(
                    status="failed", error="产物文件不存在"))
            failed += 1
            continue
        try:
            image = imageops.load_image(path.read_bytes(), min_side=200)
        except Exception as exc:  # noqa: BLE001
            with engine.begin() as conn:
                conn.execute(generated_asset.update().where(generated_asset.c.id == asset["id"]).values(
                    status="failed", error=f"产物无法解析：{exc}"[:250]))
            failed += 1
            continue

        score, notes = 95.0, []
        level = imageops.brightness(image)
        if imageops.is_near_solid(image):
            score -= 60
            notes.append("画面接近纯色")
        if level < 60:
            score -= 20
            notes.append(f"整体偏暗({level:.0f})")
        elif level > 245:
            score -= 15
            notes.append("疑似过曝")
        status = "ok" if score >= 80 else "blocked"
        with engine.begin() as conn:
            conn.execute(generated_asset.update().where(generated_asset.c.id == asset["id"]).values(
                status=status, quality_score=score, review_note="；".join(notes)[:250]))
        asset["status"] = status
        asset["quality_score"] = score
        asset["review_note"] = "；".join(notes)
        passed += 1 if status == "ok" else 0
        blocked += 1 if status == "blocked" else 0
    return {"status": "ok", "passed": passed, "blocked": blocked, "failed": failed}


def stage_report(engine, ctx):
    """报告：把本轮商品与产物渲染成左右对比页。"""
    product_ids = [entry["id"] for entry in ctx["products"]]
    if not product_ids:
        return {"status": "ok", "products": 0, "assets": 0}
    with engine.connect() as conn:
        products = [dict(row) for row in conn.execute(
            select(product_item).where(product_item.c.id.in_(tuple(product_ids)))).mappings()]
        assets = [dict(row) for row in conn.execute(
            select(generated_asset).where(generated_asset.c.product_id.in_(tuple(product_ids)),
                                          generated_asset.c.status != "superseded")
            .order_by(generated_asset.c.id)).mappings()]
        images = [dict(row) for row in conn.execute(
            select(product_image).where(product_image.c.product_id.in_(tuple(product_ids)))).mappings()]
    path = report.render(products, assets, images, ctx["trace_id"])
    return {"status": "ok", "products": len(products), "assets": len(assets), "report": str(path)}


def stage_export(engine, ctx):
    """导出：把本轮商品下「已人工审核通过」的产物打包 zip（含清单与溯源链接）。"""
    product_ids = [entry["id"] for entry in ctx["products"]]
    if not product_ids:
        return {"status": "skip", "reason": "本轮无商品"}
    rows = assets_mod.fetch_assets(engine, product_ids=product_ids, review_status="approved")
    if not rows:
        return {"status": "skip", "reason": "暂无审核通过的产物（在产图页点「通过」后重跑本阶段）"}
    package, count = exporter.export_zip(rows, prefix=ctx["trace_id"])
    return {"status": "ok", "exported": count,
            "package": str(package.relative_to(settings.root)).replace("\\", "/")}


def run(*, source=DEFAULT_SOURCE, limit=3, category=None, scenes=None, scene_limit=2,
        use_cache=True, trace_id=None, source_path=None, on_stage=None, reanalyze=False,
        clean_text=False, reclean=False, model=None, variants=1,
        trend_category=None, trend_force=False, style_desc=None, creative=True,
        auto_scene=True, brief=True, gate=True, orchestrator="auto", max_rewind=1):
    """跑一整条管线。返回上下文（含各阶段结果与错误）。

    creative + style_desc 进入借鉴式创作：用户给需求描述后，自动从平台采集
    爆款参考图并提炼共性，再按「描述 + 爆款共性」合成提示词、结合参考图生成新图。
    orchestrator：auto(默认，优先 LangGraph，不可用回退顺序) / langgraph(强制) /
    sequential(旧顺序) / agents(SupervisorAgent + 专职 worker agent 编排)。
    """
    if orchestrator == "agents":
        try:
            from hotshot.agents import run_agents
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"多 agent 编排不可用：{exc}") from exc
        return run_agents(source=source, limit=limit, category=category, scenes=scenes,
                          scene_limit=scene_limit, use_cache=use_cache, trace_id=trace_id,
                          source_path=source_path, on_stage=on_stage, reanalyze=reanalyze,
                          clean_text=clean_text, reclean=reclean, model=model, variants=variants,
                          trend_category=trend_category, trend_force=trend_force,
                          style_desc=style_desc, creative=creative, auto_scene=auto_scene,
                          brief=brief, gate=gate, max_rewind=max_rewind)
    # 每轮开始清掉上一轮的取消标志
    cancellation.reset()
    # LangGraph 编排：图在 hotshot/graph.py 模块加载时就已编译；
    # 这里只做「能否导入」判断，避免运行中途失败再回退导致整条链重复执行
    if orchestrator in ("auto", "langgraph"):
        try:
            from hotshot.graph import run_graph
        except Exception as exc:  # noqa: BLE001
            if orchestrator == "langgraph":
                raise RuntimeError(f"LangGraph 编排不可用：{exc}") from exc
            logger.warning("LangGraph 不可用，回退顺序编排：%s", exc)
        else:
            return run_graph(source=source, limit=limit, category=category, scenes=scenes,
                             scene_limit=scene_limit, use_cache=use_cache, trace_id=trace_id,
                             source_path=source_path, on_stage=on_stage, reanalyze=reanalyze,
                             clean_text=clean_text, reclean=reclean, model=model, variants=variants,
                             trend_category=trend_category, trend_force=trend_force,
                             style_desc=style_desc, creative=creative, auto_scene=auto_scene,
                             brief=brief, gate=gate, max_rewind=max_rewind)
    engine = get_engine()
    ctx = {
        "trace_id": trace_id or uuid.uuid4().hex[:12],
        "products": [], "images": [], "assets": [], "analysis": {}, "trend": {}, "errors": {},
    }
    # 借鉴式创作：参考图就取自本轮选中的数据源，不再像以前那样固定换成某个平台
    # （2026-10-12 苏宁下线后去掉这处强制改源），每次都用本轮爆款图重新提炼共性。
    creative = bool(creative and style_desc)
    if creative:
        trend_category = trend_category or category
        if trend_category:
            trend_force = True
    scene_keys = list(scenes or prompts.DEFAULT_SCENES)[:scene_limit]
    # 续跑所需参数（断点落库时一起存）
    ctx["params"] = {
        "source": source, "limit": limit, "category": category, "scenes": scene_keys,
        "scene_limit": scene_limit, "use_cache": use_cache, "reanalyze": reanalyze,
        "clean_text": clean_text, "reclean": reclean, "model": model, "variants": variants,
        "trend_category": trend_category, "trend_force": trend_force, "style_desc": style_desc,
        "creative": creative, "auto_scene": auto_scene, "brief": brief, "gate": gate,
        "max_rewind": max_rewind,
    }

    def report_stage(stage, outcome):
        if on_stage:
            on_stage(stage, outcome)

    def collect():
        return stage_collect(engine, ctx, source, limit, category)

    def stage(name, func, summary=""):
        """跑一个阶段并回报；一旦已取消就直接返回 None，调用方据此停止后续阶段。"""
        if ctx.get("cancelled"):
            return None
        outcome = _run_stage(engine, ctx, name, func, summary)
        report_stage(name, outcome)
        return outcome

    stage("collect", collect, f"source={source} limit={limit}")
    stage("images", lambda: stage_images(engine, ctx, clean_text=clean_text, reclean=reclean),
          "下载商品图")
    stage("analyze", lambda: stage_analyze(engine, ctx, reanalyze), "视觉模型分析")
    stage("trend", lambda: stage_trend(engine, ctx, trend_category, trend_force),
          f"品类={trend_category or '-'}")
    stage("genimage", lambda: stage_genimage(engine, ctx, scene_keys, use_cache, model, variants,
                                             creative=creative, style_desc=style_desc,
                                             auto_scene=auto_scene, brief=brief, gate=gate),
          f"场景={'自动选择' if auto_scene else ','.join(scene_keys)} 模型={model or settings.image_model}")
    # 到这里如果被取消，后续（含回绕重生、报告、导出）全部跳过
    if ctx.get("cancelled"):
        logger.info("用户已取消，停止后续阶段（已产出的图保留，断点保留可续跑）")
        return ctx

    review_outcome = stage("review", lambda: stage_review(engine, ctx), "质量闸门") or {}
    for round_no in range(1, max(0, int(max_rewind or 0)) + 1):
        if int(review_outcome.get("blocked") or 0) <= 0:
            break
        regen_outcome = stage("regen",
                              lambda r=round_no: stage_regen_blocked(engine, ctx, attempt=r),
                              f"闸门回绕第 {round_no} 轮")
        if not regen_outcome or not regen_outcome.get("regenerated"):
            break
        review_outcome = stage("review", lambda: stage_review(engine, ctx),
                               f"质量闸门（第 {round_no} 轮重生后）") or {}
    if ctx.get("cancelled"):
        logger.info("用户已取消，跳过报告与导出")
        return ctx
    stage("report", lambda: stage_report(engine, ctx), "生成对比页")
    stage("export", lambda: stage_export(engine, ctx), "打包已审核产物")
    return ctx


# ---------------------------------------------------------------- 闸门回绕重生

_REGEN_HINTS = (
    ("纯色", "补上真实场景、道具与材质细节，避免整幅画面只有单一颜色"),
    ("偏暗", "整体提亮，主体受光均匀，暗部保留层次"),
    ("过曝", "降低曝光，保留高光与白色区域的细节"),
)


def _regen_clause(note: str) -> str:
    hits = [hint for keyword, hint in _REGEN_HINTS if keyword in (note or "")]
    body = "；".join(hits) or "提升画面清晰度与真实感，避免模糊、纯色与过暗"
    return f"（重生版修正）上一版的问题：{note or '质量分偏低'}。请在此基础上：{body}。"


def _regen_reference(engine, row) -> tuple[Path | None, str]:
    """重生用的参考图与指纹：沿用原产物的参考图；纯提示词产物（brief/prompt）不加参考图。"""
    if (row.get("ref_variant") or "") in ("brief", "prompt"):
        return None, ""
    image = None
    if row.get("source_image_id"):
        with engine.connect() as conn:
            image = conn.execute(select(product_image).where(
                product_image.c.id == row["source_image_id"])).mappings().first()
    if not image:
        return None, ""
    image = dict(image)
    clean = image.get("clean_path")
    if clean and (settings.root / clean).exists():
        return (settings.root / clean,
                "clean:" + (image.get("clean_phash") or image.get("phash") or ""))
    return settings.root / image["local_path"], (image.get("phash") or "")


def stage_regen_blocked(engine, ctx, attempt=1, use_cache=True):
    """闸门回绕重生：把质量闸门拦截（status='blocked'）的产物换提示词重出一版。

    只针对本地质量闸门拦截的产物（AI 质检不合格的在生图阶段已强化重试过并标 failed）。
    旧产物保留、状态改为 superseded（不再出现在报告与产图页），新旧可追溯。
    """
    blocked = [asset for asset in ctx["assets"] if asset.get("status") == "blocked"]
    if not blocked:
        return {"status": "skip", "reason": "本轮没有待重生的产物"}
    regenerated = skipped = failed = 0
    for asset in blocked:
        with engine.connect() as conn:
            row = conn.execute(select(generated_asset).where(
                generated_asset.c.id == asset["id"])).mappings().first()
        if not row:
            skipped += 1
            continue
        row = dict(row)
        model = row.get("model") or settings.image_model
        allowed, reason = _budget_gate(engine, model)
        if not allowed:
            guard.alert(engine, "budget", reason, level="error",
                        payload={"stage": "regen", "asset_id": row.get("id")})
            logger.warning("闸门重生被拦截：%s", reason)
            break
        ref_path, ref_phash = _regen_reference(engine, row)
        prompt = (row.get("prompt") or "") + "\n" + _regen_clause(
            row.get("review_note") or "") + f" (REWIND {attempt})"
        seed = imagegen.seed_for(prompt)
        key = imagegen.cache_key(prompt, ref_path, settings.image_size, model, ref_phash, seed)
        if key == row.get("cache_key"):
            skipped += 1
            continue
        with engine.connect() as conn:
            existing = conn.execute(select(generated_asset).where(
                generated_asset.c.cache_key == key)).mappings().first()
        if existing:
            ctx["assets"].append(dict(existing))
            skipped += 1
            continue
        result = _generate_with_retry(engine, prompt, ref_path, model=model,
                                      use_cache=use_cache, ref_phash=ref_phash,
                                      seed=seed)
        if not result.ok:
            logger.warning("闸门重生失败 asset=%s：%s", row.get("id"), result.error)
            failed += 1
            continue
        scene = row.get("scene") or "brief"
        label = (row.get("scene_label") or "") + "·重生"
        variant = f"{row.get('variant') or 'v1'}r{attempt}"
        out_path = settings.gen_dir / f"regen_{row['id']}_{key[:8]}.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if not out_path.exists():
            out_path.write_bytes(result.images[0])
        with engine.begin() as conn:
            new_id = conn.execute(generated_asset.insert().values(
                product_id=row["product_id"], source_image_id=row.get("source_image_id"),
                mode=row.get("mode") or "i2i", ref_variant=row.get("ref_variant") or "raw",
                model=model, scene=scene, variant=variant, scene_label=label,
                prompt=prompt, size=settings.image_size,
                local_path=str(out_path.relative_to(settings.root)),
                cost=0 if result.cached else pricing.image_price(model),
                status="pending", review_status="pending", cache_key=key,
            )).inserted_primary_key[0]
            conn.execute(generated_asset.update().where(
                generated_asset.c.id == row["id"]).values(status="superseded"))
        asset["status"] = "superseded"
        ctx["assets"].append({
            "id": new_id, "product_id": row["product_id"], "scene": scene, "variant": variant,
            "scene_label": label, "prompt": prompt,
            "local_path": str(out_path.relative_to(settings.root)),
            "ref_variant": row.get("ref_variant") or "raw", "status": "pending",
        })
        regenerated += 1
    return {"status": "ok", "blocked_seen": len(blocked), "regenerated": regenerated,
            "skipped": skipped, "failed": failed}


# ---------------------------------------------------------------- 断点续跑

def _resume_stage_fn(stage: str, engine, ctx, params: dict):
    """按阶段名构造续跑用的调用（参数取自断点里存的 params）。"""
    if stage == "collect":
        return lambda: stage_collect(engine, ctx, params.get("source", DEFAULT_SOURCE),
                                     params.get("limit", 3), params.get("category"))
    if stage == "images":
        return lambda: stage_images(engine, ctx, clean_text=bool(params.get("clean_text")),
                                    reclean=bool(params.get("reclean")))
    if stage == "analyze":
        return lambda: stage_analyze(engine, ctx, bool(params.get("reanalyze")))
    if stage == "trend":
        return lambda: stage_trend(engine, ctx, params.get("trend_category"),
                                   bool(params.get("trend_force")))
    if stage == "genimage":
        return lambda: stage_genimage(
            engine, ctx, list(params.get("scenes") or []), params.get("use_cache", True),
            params.get("model"), int(params.get("variants") or 1),
            creative=bool(params.get("creative")), style_desc=params.get("style_desc"),
            auto_scene=bool(params.get("auto_scene", True)),
            brief=bool(params.get("brief", True)), gate=bool(params.get("gate", True)))
    if stage == "review":
        return lambda: stage_review(engine, ctx)
    if stage == "report":
        return lambda: stage_report(engine, ctx)
    if stage == "export":
        return lambda: stage_export(engine, ctx)
    raise ValueError(f"未知阶段 {stage!r}")


def resume(trace_id=None, on_stage=None, force=False):
    """从断点续跑剩余阶段（顺序执行同名阶段函数，语义与 LangGraph 一致）。

    trace_id 为空时取最近一个未跑完的断点；已跑完的任务需要 force=True 才会重跑。
    """
    engine = get_engine()
    row = checkpoint.load(engine, trace_id)
    if not row:
        raise ValueError("没有找到可续跑的断点")
    if row.get("status") == "done" and not force:
        raise ValueError(f"任务 {row['trace_id']} 已跑完，无需续跑")
    ctx = checkpoint.restore(row)
    params = dict(row.get("params") or {})
    ctx["params"] = params
    done = row.get("stage") or ""
    start = STAGES.index(done) + 1 if done in STAGES else 0
    remaining = list(STAGES[start:])
    logger.info("断点续跑 trace=%s：已完成 %s，剩余 %s", ctx["trace_id"], done or "-",
                ",".join(remaining) or "无")
    if not remaining:
        checkpoint.save(engine, ctx, done, status="done")
        return ctx
    ctx["resumed_from"] = done

    def report_stage(stage, outcome):
        if on_stage:
            on_stage(stage, outcome)

    for stage in remaining:
        func = _resume_stage_fn(stage, engine, ctx, params)
        report_stage(stage, _run_stage(engine, ctx, stage, func, f"续跑：{stage}"))
    return ctx

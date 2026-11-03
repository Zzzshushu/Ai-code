"""采集 Service：并行采集 → 标准化 → upsert 入库 → 写 task_run。

阶段一"搬移不改逻辑"：逻辑原样自 `hotpress/pipeline.py` 迁入；
`pipeline.py` 保留为薄适配器并在其中解析 engine（供测试注入临时库）。
"""
import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from hotpress import COLLECTORS, normalize
from hotpress.config import settings
from hotpress.db import migrate_schema
from hotpress.errors import platform_error_message
from hotpress.models import metadata, source_item
from hotpress.repositories import config_repo, source_repo, task_repo
from hotpress.repositories.base import get_engine

logger = logging.getLogger("hotpress.collect_service")


def _serialize(row):
    row = dict(row)
    collected_at = datetime.strptime(row["collected_at"], "%Y-%m-%d %H:%M:%S")
    row["collection_date"] = collected_at.date()
    row["collected_at"] = collected_at
    return row


def _run_platform(platform, collector_cls, limit, stamp):
    collector = collector_cls()
    collector.limit = limit
    try:
        raw = collector.collect()
        rows = [normalize.NORMALIZERS[platform](r, stamp) for r in raw]
        return platform, {"status": "ok", "rows": len(rows), "data": rows}
    except Exception as exc:  # noqa: BLE001
        return platform, {
            "status": "failed",
            "error": platform_error_message(platform, exc),
            "rows": 0,
        }


def _load_platform_states(engine, platforms):
    """读取各平台持久化的连续失败状态（存于 platform_config.extra）。"""
    states = {
        platform: {"consecutive_failures": 0, "paused": False, "extra": {}}
        for platform in platforms
    }
    if not platforms:
        return states
    with engine.connect() as conn:
        rows = config_repo.load_platform_extras(conn, list(platforms))
    for platform, extra in rows:
        payload = dict(extra or {})
        states[platform] = {
            "consecutive_failures": int(payload.get("consecutive_failures") or 0),
            "paused": bool(payload.get("paused")),
            "extra": payload,
        }
    return states


def _save_platform_state(engine, platform, failures, paused, error=None, base_extra=None):
    """写入某平台的连续失败计数与暂停标记，保留 extra 中的其他字段。"""
    payload = dict(base_extra or {})
    payload.update({
        "consecutive_failures": int(failures),
        "paused": bool(paused),
        "last_error": error,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })
    with engine.begin() as conn:
        existing_id = config_repo.get_platform_config_id(conn, platform)
        if existing_id:
            config_repo.update_platform_extra(conn, existing_id, payload)
        else:
            config_repo.insert_platform_config(conn, platform, enabled=1, extra=payload)


def reset_platform_pause(platform, engine):
    """人工恢复被自动暂停的平台：清零连续失败计数并解除暂停。"""
    states = _load_platform_states(engine, [platform])
    _save_platform_state(engine, platform, 0, False, None, states[platform]["extra"])
    logger.info("[%s] 已人工恢复采集", platform)
    return {"platform": platform, "consecutive_failures": 0, "paused": False}


def get_platform_states(platforms=None, engine=None):
    """查询各采集平台的连续失败次数与暂停状态。"""
    if platforms is None:
        platforms = [p.strip() for p in settings.platforms.split(",") if p.strip()]
    states = _load_platform_states(engine, list(platforms))
    return [
        {
            "platform": platform,
            "consecutive_failures": state["consecutive_failures"],
            "paused": state["paused"],
            "last_error": state["extra"].get("last_error"),
            "updated_at": state["extra"].get("updated_at"),
        }
        for platform, state in states.items()
    ]


def run_once(platforms=None, limit=None, engine=None, trace_id=None):
    """执行一轮采集。返回各平台结果汇总。"""
    engine = engine or get_engine()
    platforms = platforms or [p.strip() for p in settings.platforms.split(",") if p.strip()]
    limit = limit or settings.default_limit
    trace_id = trace_id or uuid.uuid4().hex
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    started = datetime.now()

    metadata.create_all(engine)
    migrate_schema(engine)

    results = {}
    states = _load_platform_states(engine, platforms)
    active = []
    for platform in platforms:
        if states[platform]["paused"]:
            logger.warning("[%s] 连续失败已达阈值，本轮跳过采集", platform)
            results[platform] = {"status": "paused", "rows": 0}
        else:
            active.append(platform)

    if active:
        with ThreadPoolExecutor(max_workers=len(active)) as pool:
            futures = {
                pool.submit(_run_platform, p, COLLECTORS[p], limit, stamp): p
                for p in active
            }
            for fut in futures:
                p = futures[fut]
                try:
                    key, res = fut.result()
                    results[key] = res
                except Exception as exc:  # noqa: BLE001
                    results[p] = {
                        "status": "failed",
                        "error": platform_error_message(p, exc),
                        "rows": 0,
                    }

    # 持久化连续失败状态：成功清零，失败累计，达到阈值自动暂停该平台
    for platform in active:
        outcome = results.get(platform) or {}
        previous = states[platform]
        if outcome.get("status") == "ok":
            if previous["consecutive_failures"] or previous["paused"]:
                _save_platform_state(
                    engine, platform, 0, False, None, previous["extra"]
                )
        else:
            failures = previous["consecutive_failures"] + 1
            paused = failures >= settings.max_consecutive_failures
            _save_platform_state(
                engine, platform, failures, paused,
                outcome.get("error"), previous["extra"],
            )
            if paused:
                logger.error(
                    "[%s] 连续失败 %d 次，已自动暂停该平台采集",
                    platform, failures,
                )

    # 落库
    total = 0
    with engine.begin() as conn:
        for p, res in results.items():
            if res.get("data"):
                rows = []
                for r in res["data"]:
                    if not r.get("title") or not r.get("url"):
                        continue  # 跳过缺必要字段的条目
                    rows.append(_serialize(r))
                if rows:
                    source_repo.upsert_rows(conn, source_item, rows)
                    total += len(rows)
                    logger.info("[%s] 入库 %d 条", p, len(rows))

    # 写 task_run
    finished = datetime.now()
    summary = json.dumps(
        {p: {"status": r["status"], "rows": r["rows"]} for p, r in results.items()},
        ensure_ascii=False, default=str)
    with engine.begin() as conn:
        task_repo.insert_task_run(
            conn,
            stage="collect",
            trace_id=trace_id,
            started_at=started,
            finished_at=finished,
            status="success",
            input_summary=f"platforms={platforms}",
            output_summary=summary,
        )

    # 汇总返回
    with engine.connect() as conn:
        total_count = source_repo.count_source_items(conn)
    logger.info("一轮采集完成：%s，新增/更新 %d 条，素材总数 %d",
                summary, total, total_count)
    return results

"""内容 Service：生成 / 闸门 / 发布。

阶段四：逻辑主体从 `hotpress/content.py` 迁入，SQL 全部走 Repository；
`hotpress/content.py` 降为薄适配器（保留既有 import 与测试 patch 锚点）。
"""
import logging
import uuid
from datetime import datetime

from hotpress import circuit, imagegen, llm, wechat
from hotpress.config import settings
from hotpress.repositories import (
    article_repo,
    prompt_template_repo,
    publish_repo,
    sensitive_word_repo,
    source_repo,
    task_repo,
    topic_repo,
)
from hotpress.repositories.base import get_engine

logger = logging.getLogger("hotpress.content_service")

PLACEHOLDER_MARKERS = ("AI 生成占位正文", "待接入 LLM 模块替换")


def _write_task_run(conn, stage, started, trace_id, input_summary, output_summary, status="success"):
    """写一条 task_run；trace_id 由调用方（图状态或本地生成）传入，跨阶段统一。"""
    task_repo.insert_task_run(
        conn,
        stage=stage,
        started_at=started,
        trace_id=trace_id,
        status=status,
        input_summary=input_summary,
        output_summary=output_summary,
    )


def _load_extra_system(conn):
    """读取启用中的 prompt_template（style/column）；读取失败时用硬编码提示词兜底。"""
    try:
        return prompt_template_repo.list_enabled_contents(conn)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 prompt_template 失败，改用硬编码提示词兜底：%s", exc)
        return None


def _article_needs_regeneration(item) -> bool:
    content_md = (item.get("content_md") or "").strip()
    content_html = (item.get("content_html") or "").strip()
    if not content_md or not content_html:
        return True
    combined = f"{content_md}\n{content_html}"
    return any(marker in combined for marker in PLACEHOLDER_MARKERS)


def _generate_article_payload(conn, topic):
    title = topic["title"] or "未命名选题"
    source_rows = source_repo.list_by_ids(conn, topic.get("source_item_ids") or [])

    context_parts = []
    for source in source_rows:
        summary = (source.get("summary") or "").strip()
        context_parts.append(
            f"标题：{source.get('title') or title}\n"
            f"摘要：{summary or '暂无摘要'}\n"
            f"链接：{source.get('url') or ''}"
        )
    context = "\n\n".join(context_parts) or topic.get("recommend_reason")

    # 启用模板拼进 system（名存实亡的 prompt_template 在此生效）；llm 内硬编码提示词兜底
    generated = llm.generate_article(
        title,
        topic.get("recommend_reason"),
        context,
        extra_system=_load_extra_system(conn),
    )
    if not generated:
        return None

    content_md = (generated.get("content_md") or "").strip()
    if not content_md:
        return None
    content_html = llm.markdown_to_wechat_html(content_md, omit_title=title)
    if "**" in content_html or "__" in content_html:
        raise RuntimeError("生成文章格式检查失败：正文仍包含 Markdown 标记")
    unsupported = ("<h1", "<h2", "<h3", "<ul", "<ol", "<li", "<blockquote", "<pre", "<hr")
    if any(tag in content_html for tag in unsupported):
        raise RuntimeError("生成文章格式检查失败：正文包含微信不兼容标签")

    return {
        "title": generated.get("titles") or [title],
        "content_md": content_md,
        "content_html": content_html,
        "cover_text": title,
    }


def _store_generated_article(conn, topic, existing=None):
    payload = _generate_article_payload(conn, topic)
    if not payload:
        return None

    values = {
        **payload,
        "quality_score": None,
        "gate_status": "pending",
    }
    if existing:
        article_repo.update_article(
            conn,
            existing["id"],
            {**values, "version": (existing.get("version") or 1) + 1},
        )
    else:
        article_repo.insert_article(
            conn,
            {"hot_topic_id": topic["id"], "version": 1, **values},
        )
    topic_repo.update_status(conn, topic["id"], "generated")
    return payload


def run_generation(engine=None, trace_id=None):
    engine = engine or get_engine()
    trace_id = trace_id or uuid.uuid4().hex
    started = datetime.now()
    with engine.begin() as conn:
        topics = topic_repo.list_by_statuses(
            conn, ["candidate", "selected", "generated"]
        )

        created = 0
        repaired = 0
        failed = 0
        candidate_topics = 0
        for topic in topics:
            if topic["status"] in {"candidate", "selected"}:
                candidate_topics += 1
            existing = article_repo.latest_by_hot_topic(conn, topic["id"])
            if existing and not _article_needs_regeneration(existing):
                continue

            try:
                payload = _store_generated_article(conn, topic, existing=existing)
            except RuntimeError as exc:
                logger.warning("选题 %s 生成失败：%s", topic["id"], exc)
                payload = None
            if not payload:
                failed += 1
                continue
            if existing:
                repaired += 1
            else:
                created += 1

        _write_task_run(
            conn, "generate", started, trace_id,
            input_summary=f"candidate_topics={candidate_topics}",
            output_summary=(
                f"created_articles={created} repaired_articles={repaired} "
                f"failed_articles={failed}"
            ),
            status="failed" if failed else "success",
        )

    summary = {
        "candidate_topics": candidate_topics,
        "created_articles": created,
        "repaired_articles": repaired,
        "failed_articles": failed,
    }
    logger.info("生成阶段完成：%s", summary)
    if failed:
        raise RuntimeError(f"有 {failed} 个选题未能生成有效正文，请检查 AI 配置后重试")
    return summary


def repair_placeholder_articles(engine=None, trace_id=None) -> dict:
    engine = engine or get_engine()
    trace_id = trace_id or uuid.uuid4().hex
    started = datetime.now()
    with engine.begin() as conn:
        articles = article_repo.list_all(conn)
        repaired = 0
        failed = 0
        checked = 0
        for existing in articles:
            if not _article_needs_regeneration(existing):
                continue
            checked += 1
            topic = topic_repo.get_by_id(conn, existing["hot_topic_id"])
            if not topic:
                failed += 1
                continue
            try:
                payload = _store_generated_article(conn, topic, existing=existing)
            except RuntimeError as exc:
                logger.warning("文章 %s 修复失败：%s", existing["id"], exc)
                payload = None
            if payload:
                repaired += 1
            else:
                failed += 1

        _write_task_run(
            conn, "generate", started, trace_id,
            input_summary=f"placeholder_articles={checked}",
            output_summary=f"repaired_articles={repaired} failed_articles={failed}",
            status="failed" if failed else "success",
        )

    summary = {
        "checked_articles": checked,
        "repaired_articles": repaired,
        "failed_articles": failed,
    }
    logger.info("占位文章修复完成：%s", summary)
    if failed:
        raise RuntimeError(f"有 {failed} 篇文章修复失败，请检查 AI 配置后重试")
    return summary


def refresh_article_html(engine=None) -> dict:
    engine = engine or get_engine()
    updated = 0
    with engine.begin() as conn:
        for row in article_repo.list_html_rows(conn):
            content_md = row["content_md"] or ""
            title = (row.get("title") or ["未命名文章"])[0]
            content_html = llm.markdown_to_wechat_html(content_md, omit_title=title)
            if content_html == (row["content_html"] or ""):
                continue
            article_repo.update_article(conn, row["id"], {"content_html": content_html})
            updated += 1
    return {"updated": updated}


def run_gate(engine=None, trace_id=None):
    engine = engine or get_engine()
    trace_id = trace_id or uuid.uuid4().hex
    started = datetime.now()
    with engine.begin() as conn:
        articles = article_repo.list_by_gate_status(conn, "pending")
        hit_words = sensitive_word_repo.list_enabled_words(conn)

        blocked = 0
        passed = 0
        for item in articles:
            content = f"{item.get('content_md') or ''} {item.get('content_html') or ''}"
            matched = [word for word in hit_words if word and word in content]
            if matched:
                article_repo.update_article(
                    conn,
                    item["id"],
                    {"gate_status": "blocked", "quality_score": 0},
                )
                blocked += 1
                continue

            article_repo.update_article(
                conn,
                item["id"],
                {
                    "gate_status": "passed",
                    "quality_score": 85.0,
                    "content_md": item.get("content_md") or "",
                    "content_html": item.get("content_html") or "",
                },
            )
            passed += 1

        _write_task_run(
            conn, "gate", started, trace_id,
            input_summary=f"pending_articles={len(articles)}",
            output_summary=f"passed={passed} blocked={blocked}",
        )

    circuit.check_automatic_conditions(engine)
    logger.info("闸门阶段完成：passed=%s blocked=%s", passed, blocked)
    return {"pending_articles": len(articles), "passed": passed, "blocked": blocked}


def run_publish(engine=None, generate_cover=True, trace_id=None):
    engine = engine or get_engine()
    trace_id = trace_id or uuid.uuid4().hex
    started = datetime.now()

    if not circuit.ensure_publish_allowed(engine):
        with engine.begin() as conn:
            _write_task_run(
                conn, "publish", started, trace_id,
                input_summary="blocked",
                output_summary="publish_circuit_open",
                status="failed",
            )
        return {"blocked": True, "created_publish_records": 0}

    # 是否已配置微信凭证：未配置时不计入熔断，保持本地调试可重试
    configured = wechat.available()

    with engine.begin() as conn:
        articles = article_repo.list_by_gate_status(conn, "passed")

        created = 0
        retried = 0
        skipped = 0
        for item in articles:
            existing = publish_repo.latest_by_article(conn, item["id"])
            if existing and existing["result"] == "success":
                skipped += 1
                continue

            title = (item.get("title") or ["未命名文章"])[0]
            content_html = item.get("content_html") or f"<h1>{title}</h1>"
            cover_image = imagegen.generate_cover(title) if generate_cover else None
            result = wechat.submit(title, content_html, cover_image)

            ok = bool(result.get("ok"))
            if ok:
                outcome = "success"
            elif configured:
                outcome = "failed"
            else:
                outcome = "pending"

            values = {
                "publish_type": wechat.get_config().get("publish_mode") or settings.wechat_publish_mode,
                "scheduled_at": datetime.now(),
                "published_at": datetime.now() if ok else None,
                "msg_id": result.get("msg_id"),
                "result": outcome,
                "error_detail": None if ok else result.get("reason"),
            }
            if existing:
                publish_repo.update_publish_record(conn, existing["id"], values)
                retried += 1
            else:
                publish_repo.insert_publish_record(
                    conn, {"article_id": item["id"], **values}
                )
                created += 1

        _write_task_run(
            conn, "publish", started, trace_id,
            input_summary=f"passed_articles={len(articles)}",
            output_summary=(
                f"created_publish_records={created} "
                f"retried_publish_records={retried} "
                f"skipped_publish_records={skipped}"
            ),
        )

    logger.info(
        "发布阶段完成：created=%s retried=%s skipped=%s",
        created,
        retried,
        skipped,
    )
    circuit_state = circuit.check_automatic_conditions(engine)
    if circuit_state.get("tripped"):
        logger.error("发布失败已触发熔断：%s", circuit_state)
    return {
        "passed_articles": len(articles),
        "created_publish_records": created,
        "retried_publish_records": retried,
        "skipped_publish_records": skipped,
    }
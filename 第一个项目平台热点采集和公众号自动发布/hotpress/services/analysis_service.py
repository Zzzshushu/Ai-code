"""分析 Service：热点筛选与选题生成。

阶段四：逻辑主体从 `hotpress/analysis.py` 迁入，SQL 全部走 Repository；
`hotpress/analysis.py` 降为薄适配器（保留既有 import 与测试 patch 锚点）。
"""
import difflib
import logging
import math
import re
import uuid
from datetime import datetime, timedelta

from hotpress import llm
from hotpress.repositories import (
    filter_log_repo,
    profile_repo,
    source_repo,
    task_repo,
    topic_repo,
    topic_taxonomy_repo,
)
from hotpress.repositories.base import get_engine

logger = logging.getLogger("hotpress.analysis_service")

DEFAULT_WEIGHTS = {"domain": 0.5, "keyword": 0.3, "audience": 0.2}
DUP_TITLE_THRESHOLD = 0.85
HISTORY_DAYS = 180

PLATFORM_LABELS = {
    "github": "开源项目",
    "v2ex": "社区热点",
    "bilibili": "视频热点",
    "zhihu": "知乎热议",
}


def _has_chinese(value: str | None) -> bool:
    return bool(value and re.search(r"[\u4e00-\u9fff]", value))


def _chinese_topic_title(
    title: str,
    summary: str | None = None,
    domain: str | None = None,
    platform: str | None = None,
) -> str:
    if _has_chinese(title):
        return title

    generated = llm.generate_topic_title(title, summary, domain, platform)
    if generated:
        return generated

    if _has_chinese(summary):
        first_sentence = re.split(r"[。！？!?]\s*", summary or "", maxsplit=1)[0].strip()
        if first_sentence:
            return first_sentence[:42]

    label = PLATFORM_LABELS.get(platform or "", f"{domain or '科技'}热点")
    return f"{label}：{title}"[:64]


def _active_profile(conn):
    row = profile_repo.active_profile_row(conn)
    if row:
        return row
    return {
        "mission": None,
        "audience": None,
        "domain_weights": {},
        "include_keywords": [],
        "exclude_keywords": [],
        "match_weights": DEFAULT_WEIGHTS,
        "min_match_score": 60.0,
    }


def _taxonomies(conn):
    return topic_taxonomy_repo.list_rows(conn)


def _flat_tags(topic_tags):
    tags = topic_tags or {}
    values = []
    for value in tags.values():
        if isinstance(value, list):
            values.extend(str(item).lower() for item in value)
        elif value is not None:
            values.append(str(value).lower())
    return values


def _classify(item, taxonomy_rows):
    platform = item.get("platform")
    tags = _flat_tags(item.get("topic_tags"))
    text = f"{item.get('title') or ''} {item.get('summary') or ''}".lower()
    candidates = {}

    for taxonomy in taxonomy_rows:
        domain = taxonomy["domain"]
        platform_tags = taxonomy.get("platform_tags") or {}
        platform_values = [str(x).lower() for x in platform_tags.get(platform, [])]
        tag_hit = any(tag in tags for tag in platform_values if tag)

        keywords = taxonomy.get("keywords") or []
        keyword_hit = any(str(keyword).lower() in text for keyword in keywords if keyword)

        if tag_hit or keyword_hit:
            candidates[domain] = 0.9 if tag_hit else 0.7

    if not candidates:
        return "其他", 0.3, {"method": "fallback"}

    domain = max(candidates, key=lambda key: (candidates[key], key))
    return domain, candidates[domain], {"method": "rule", "candidates": candidates}


def _heat_norm(platform, metrics):
    metrics = metrics or {}
    if platform == "github":
        value = metrics.get("stargazers_count") or 0
        cap = 1_000_000
    elif platform == "v2ex":
        value = metrics.get("replies") or 0
        cap = 1_000
    elif platform == "bilibili":
        value = metrics.get("view") or 0
        cap = 10_000_000
    elif platform == "zhihu":
        value = metrics.get("answer_count") or metrics.get("follower_count") or 0
        cap = 100_000
    else:
        value, cap = 0, 1

    if value <= 0:
        return 0.0
    return min(1.0, math.log10(value + 1) / math.log10(cap + 1))


def _keyword_fit(text, include_keywords, exclude_keywords):
    include_keywords = include_keywords or []
    exclude_keywords = exclude_keywords or []
    positive = [kw for kw in include_keywords if str(kw).lower() in text]
    negative = [kw for kw in exclude_keywords if str(kw).lower() in text]

    score = len(positive) / len(include_keywords) if include_keywords else 0.0
    if negative:
        score = max(0.0, score - 0.5 * len(negative))
    return min(1.0, score), negative


def _match_score(domain, item, profile):
    weights = profile.get("match_weights") or DEFAULT_WEIGHTS
    domain_weights = profile.get("domain_weights") or {}
    domain_fit = float(domain_weights.get(domain, 0.0))

    text = f"{item.get('title') or ''} {item.get('summary') or ''}".lower()
    keyword_fit, negative_hits = _keyword_fit(
        text, profile.get("include_keywords"), profile.get("exclude_keywords")
    )
    audience_fit = llm.audience_fit(profile, item)

    score = 100 * (
        float(weights.get("domain", 0.5)) * domain_fit
        + float(weights.get("keyword", 0.3)) * keyword_fit
        + float(weights.get("audience", 0.2)) * audience_fit
    )

    return {
        "score": round(score, 2),
        "domain_fit": round(domain_fit, 4),
        "keyword_fit": round(keyword_fit, 4),
        "audience_fit": audience_fit,
        "negative_hits": negative_hits,
    }


def _title_similarity(left, right):
    if not left or not right:
        return 0.0
    return difflib.SequenceMatcher(None, str(left).lower(), str(right).lower()).ratio()


def _history_titles(conn):
    cutoff = datetime.now() - timedelta(days=HISTORY_DAYS)
    return topic_repo.list_titles_since(conn, cutoff)


def _find_history_duplicate(title, history_titles):
    for history_title in history_titles:
        if _title_similarity(title, history_title) >= DUP_TITLE_THRESHOLD:
            return history_title
    return None


def _find_seen_duplicate(title, seen_items):
    for seen in seen_items:
        if _title_similarity(title, seen["title"]) >= DUP_TITLE_THRESHOLD:
            return seen
    return None


def run_analysis(engine=None, top_n=3, min_match_score=None, trace_id=None):
    engine = engine or get_engine()
    trace_id = trace_id or uuid.uuid4().hex
    started = datetime.now()

    with engine.begin() as conn:
        profile = _active_profile(conn)
        taxonomy_rows = _taxonomies(conn)
        if min_match_score is None:
            min_match_score = float(profile.get("min_match_score") or 60.0)

        topic_source_ids = set()
        for source_ids in topic_repo.list_source_item_ids(conn):
            topic_source_ids.update(source_ids or [])

        all_materials = source_repo.list_all(conn)
        rows = []
        for item in all_materials:
            match_detail = item.get("match_detail") or {}
            never_analyzed = item.get("domain") is None
            passed_not_selected = (
                match_detail.get("filter") == "pass"
                and item["id"] not in topic_source_ids
            )
            if never_analyzed or passed_not_selected:
                rows.append(item)
        rows.sort(
            key=lambda row: _heat_norm(row.get("platform"), row.get("heat_metrics")),
            reverse=True,
        )
        history_titles = _history_titles(conn)
        seen_items = []
        eligible = []

        for item in rows:
            domain, confidence, classifier = _classify(item, taxonomy_rows)
            scoring = _match_score(domain, item, profile)
            match_score = scoring["score"]
            heat_norm = _heat_norm(item.get("platform"), item.get("heat_metrics"))
            heat_score = round(0.6 * heat_norm * 100 + 0.4 * match_score, 2)

            filter_type = None
            reason = None

            history_duplicate = _find_history_duplicate(item.get("title"), history_titles)
            if history_duplicate:
                filter_type = "hard"
                reason = f"[硬过滤] 与180天内选题相似：{history_duplicate}"
            else:
                seen_duplicate = _find_seen_duplicate(item.get("title"), seen_items)
                if seen_duplicate:
                    filter_type = "hard"
                    reason = f"[硬过滤] 跨平台语义近似重复：{seen_duplicate['title']}"
                else:
                    seen_items.append({"title": item.get("title"), "id": item["id"]})

            if filter_type is None and scoring["domain_fit"] <= 0:
                filter_type = "hard"
                reason = f"[硬过滤] 领域={domain}，不在白名单"
            elif filter_type is None and scoring["negative_hits"]:
                filter_type = "hard"
                reason = f"[硬过滤] 命中排除词={scoring['negative_hits']}"
            elif filter_type is None and match_score < min_match_score:
                filter_type = "soft"
                reason = f"[软过滤] 匹配分 {match_score} < 阈值 {min_match_score}"

            match_detail = {
                "domain": domain,
                "confidence": confidence,
                "classifier": classifier,
                "domain_fit": scoring["domain_fit"],
                "keyword_fit": scoring["keyword_fit"],
                "audience_fit": scoring["audience_fit"],
                "match_score": match_score,
                "filter": filter_type or "pass",
                "reason": reason,
            }

            source_repo.update_analysis_result(
                conn,
                item["id"],
                domain=domain,
                confidence=confidence,
                match_score=match_score,
                match_detail=match_detail,
            )

            if filter_type:
                filter_log_repo.insert_filter_log(
                    conn,
                    source_item_id=item["id"],
                    filter_type=filter_type,
                    domain=domain,
                    reason=reason,
                    match_score=match_score,
                )
            else:
                eligible.append({
                    "id": item["id"],
                    "title": item["title"],
                    "url": item["url"],
                    "summary": item.get("summary"),
                    "platform": item.get("platform"),
                    "domain": domain,
                    "match_score": match_score,
                    "heat_score": heat_score,
                    "heat_norm": round(heat_norm, 4),
                    "recommend_reason": (
                        f"领域={domain}，匹配分={match_score}，"
                        f"平台热度归一化={round(heat_norm, 4)}"
                    ),
                })

        eligible.sort(key=lambda item: (item["heat_score"], item["match_score"]), reverse=True)
        created = 0
        for candidate in eligible[:top_n]:
            exists = topic_repo.find_id_by_title(conn, candidate["title"])
            if exists:
                continue
            topic_title = _chinese_topic_title(
                candidate["title"],
                candidate.get("summary"),
                candidate.get("domain"),
                candidate.get("platform"),
            )
            history_duplicate = _find_history_duplicate(topic_title, history_titles)
            if history_duplicate:
                continue
            topic_repo.insert_topic(conn, {
                "title": topic_title,
                "heat_score": candidate["heat_score"],
                "match_score": candidate["match_score"],
                "match_detail": {
                    "source_url": candidate["url"],
                    "domain": candidate["domain"],
                    "heat_norm": candidate["heat_norm"],
                },
                "recommend_reason": candidate["recommend_reason"],
                "source_item_ids": [candidate["id"]],
                "status": "candidate",
            })
            history_titles.append(topic_title)
            created += 1

        task_repo.insert_task_run(
            conn,
            stage="analyze",
            started_at=started,
            trace_id=trace_id,
            status="success",
            input_summary=f"pending={len(rows)}",
            output_summary=f"eligible={len(eligible)} created={created}",
        )

    summary = {
        "trace_id": trace_id,
        "processed": len(rows),
        "eligible": len(eligible),
        "created_topics": created,
    }
    logger.info("分析完成：%s", summary)
    return summary


def refresh_topic_titles(engine=None, limit: int = 100) -> dict:
    engine = engine or get_engine()
    updated = 0
    skipped = 0
    with engine.begin() as conn:
        for topic in topic_repo.list_latest(conn, limit):
            if _has_chinese(topic.get("title")):
                skipped += 1
                continue

            source_rows = source_repo.list_by_ids(conn, topic.get("source_item_ids") or [])
            source = source_rows[0] if source_rows else {}
            new_title = _chinese_topic_title(
                topic.get("title") or "",
                source.get("summary"),
                source.get("domain") or (topic.get("match_detail") or {}).get("domain"),
                source.get("platform"),
            )
            if not new_title or new_title == topic.get("title"):
                skipped += 1
                continue
            topic_repo.update_title(conn, topic["id"], new_title)
            updated += 1

    summary = {"updated": updated, "skipped": skipped}
    logger.info("候选选题中文标题回填完成：%s", summary)
    return summary
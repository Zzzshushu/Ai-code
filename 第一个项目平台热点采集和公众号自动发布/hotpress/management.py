"""素材与文章删除操作。"""
from sqlalchemy import delete, select, update

from hotpress.models import article, filter_log, hot_topic, publish_record, source_item


def delete_material(engine, material_id: int) -> dict:
    with engine.begin() as conn:
        exists = conn.execute(
            select(source_item.c.id).where(source_item.c.id == material_id)
        ).scalar()
        if not exists:
            return {"deleted": 0, "filter_logs": 0}

        topics = conn.execute(
            select(hot_topic.c.id, hot_topic.c.source_item_ids)
        ).mappings().all()
        for topic in topics:
            source_ids = list(topic["source_item_ids"] or [])
            if material_id not in source_ids:
                continue
            conn.execute(
                hot_topic.update()
                .where(hot_topic.c.id == topic["id"])
                .values(source_item_ids=[item_id for item_id in source_ids if item_id != material_id])
            )

        filter_logs = conn.execute(
            delete(filter_log).where(filter_log.c.source_item_id == material_id)
        ).rowcount or 0
        deleted = conn.execute(
            delete(source_item).where(source_item.c.id == material_id)
        ).rowcount or 0
    return {"deleted": deleted, "filter_logs": filter_logs}


def delete_all_materials(engine) -> dict:
    with engine.begin() as conn:
        conn.execute(update(hot_topic).values(source_item_ids=[]))
        filter_logs = conn.execute(delete(filter_log)).rowcount or 0
        deleted = conn.execute(delete(source_item)).rowcount or 0
    return {"deleted": deleted, "filter_logs": filter_logs}


def delete_article(engine, article_id: int) -> dict:
    with engine.begin() as conn:
        row = conn.execute(
            select(article.c.id, article.c.hot_topic_id)
            .where(article.c.id == article_id)
        ).mappings().first()
        if not row:
            return {"deleted": 0, "publish_records": 0, "topic_reset": False}

        publish_records = conn.execute(
            delete(publish_record).where(publish_record.c.article_id == article_id)
        ).rowcount or 0
        deleted = conn.execute(
            delete(article).where(article.c.id == article_id)
        ).rowcount or 0
        topic_reset = False
        if row["hot_topic_id"]:
            result = conn.execute(
                update(hot_topic)
                .where(
                    hot_topic.c.id == row["hot_topic_id"],
                    hot_topic.c.status == "generated",
                )
                .values(status="candidate")
            )
            topic_reset = bool(result.rowcount)
    return {
        "deleted": deleted,
        "publish_records": publish_records,
        "topic_reset": topic_reset,
    }


def delete_all_articles(engine) -> dict:
    with engine.begin() as conn:
        publish_records = conn.execute(delete(publish_record)).rowcount or 0
        deleted = conn.execute(delete(article)).rowcount or 0
        topics_reset = conn.execute(
            update(hot_topic)
            .where(hot_topic.c.status == "generated")
            .values(status="candidate")
        ).rowcount or 0
    return {
        "deleted": deleted,
        "publish_records": publish_records,
        "topics_reset": topics_reset,
    }


def reconcile_generated_topics(engine) -> int:
    """把已经没有文章的已生成选题恢复为候选，防止外部删除后状态残留。"""
    with engine.begin() as conn:
        article_topic_ids = select(article.c.hot_topic_id).where(
            article.c.hot_topic_id.is_not(None)
        )
        result = conn.execute(
            update(hot_topic)
            .where(
                hot_topic.c.status == "generated",
                ~hot_topic.c.id.in_(article_topic_ids),
            )
            .values(status="candidate")
        )
    return result.rowcount or 0


def delete_topic(engine, topic_id: int) -> dict:
    with engine.begin() as conn:
        exists = conn.execute(
            select(hot_topic.c.id).where(hot_topic.c.id == topic_id)
        ).scalar()
        if not exists:
            return {"deleted": 0, "articles": 0, "publish_records": 0}

        article_ids = select(article.c.id).where(article.c.hot_topic_id == topic_id)
        publish_records = conn.execute(
            delete(publish_record).where(publish_record.c.article_id.in_(article_ids))
        ).rowcount or 0
        articles = conn.execute(
            delete(article).where(article.c.hot_topic_id == topic_id)
        ).rowcount or 0
        deleted = conn.execute(
            delete(hot_topic).where(hot_topic.c.id == topic_id)
        ).rowcount or 0
    return {
        "deleted": deleted,
        "articles": articles,
        "publish_records": publish_records,
    }


def delete_all_topics(engine) -> dict:
    with engine.begin() as conn:
        publish_records = conn.execute(delete(publish_record)).rowcount or 0
        articles = conn.execute(delete(article)).rowcount or 0
        deleted = conn.execute(delete(hot_topic)).rowcount or 0
    return {
        "deleted": deleted,
        "articles": articles,
        "publish_records": publish_records,
    }

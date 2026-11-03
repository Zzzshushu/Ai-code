"""管理类操作 Service：删除素材/选题/文章、状态校正（薄转发，不含业务规则）。"""
from hotpress import management
from hotpress.repositories.base import get_engine


def delete_material(material_id: int) -> dict:
    return management.delete_material(get_engine(), material_id)


def delete_all_materials() -> dict:
    return management.delete_all_materials(get_engine())


def delete_article(article_id: int) -> dict:
    return management.delete_article(get_engine(), article_id)


def delete_all_articles() -> dict:
    return management.delete_all_articles(get_engine())


def delete_topic(topic_id: int) -> dict:
    return management.delete_topic(get_engine(), topic_id)


def delete_all_topics() -> dict:
    return management.delete_all_topics(get_engine())


def reconcile_generated_topics() -> int:
    return management.reconcile_generated_topics(get_engine())
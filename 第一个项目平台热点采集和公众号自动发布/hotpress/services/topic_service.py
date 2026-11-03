"""选题 Service：列表、反馈状态流转与分类字典。"""
from hotpress.repositories import topic_repo, topic_taxonomy_repo
from hotpress.services import management_service
from hotpress.services.errors import NotFoundError, ServiceError


def list_topics(status=None, page=1, size=20) -> dict:
    """列表前先校正"已生成但无文章"的残留状态。"""
    management_service.reconcile_generated_topics()
    return topic_repo.list_topics(status, page, size)


def delete_all() -> dict:
    return management_service.delete_all_topics()


def delete(topic_id: int) -> dict:
    result = management_service.delete_topic(topic_id)
    if not result["deleted"]:
        raise NotFoundError("选题不存在或已经被删除")
    return result


def feedback(topic_id: int, feedback: str) -> dict:
    """收录/不感兴趣/回退为候选的状态流转。"""
    row = topic_repo.get_topic(topic_id)
    if row is None:
        raise NotFoundError("选题不存在")

    match_detail = dict(row["match_detail"] or {})
    match_detail["feedback"] = feedback
    status = row["status"]
    if feedback == "collect":
        status = "selected"
    elif feedback == "dislike":
        status = "rejected"
    elif feedback == "reset":
        if row["status"] not in {"selected", "rejected"}:
            raise ServiceError("只有已收录或不感兴趣的选题可以回退为候选")
        status = "candidate"
        match_detail.pop("feedback", None)
    else:
        raise ServiceError("反馈类型不正确，请刷新页面后重试")

    topic_repo.update_topic_feedback(topic_id, status, match_detail)
    return {
        "ok": True,
        "topic_id": topic_id,
        "feedback": feedback,
        "status": status,
    }


def taxonomy() -> dict:
    return topic_taxonomy_repo.list_taxonomy()
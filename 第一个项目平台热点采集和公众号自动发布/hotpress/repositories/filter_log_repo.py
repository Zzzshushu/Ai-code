"""过滤日志数据访问。"""
from hotpress.models import filter_log


def insert_filter_log(conn, *, source_item_id, filter_type, domain, reason, match_score):
    """记录一条素材过滤原因（硬过滤/软过滤）。"""
    conn.execute(
        filter_log.insert().values(
            source_item_id=source_item_id,
            filter_type=filter_type,
            domain=domain,
            reason=reason,
            match_score=match_score,
        )
    )
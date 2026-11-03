"""敏感词数据访问。"""
from sqlalchemy import select

from hotpress.models import sensitive_word


def list_enabled_words(conn) -> list[str]:
    """返回全部启用的敏感词文本（闸门命中判定用）。"""
    return list(conn.execute(
        select(sensitive_word.c.word).where(sensitive_word.c.enabled == 1)
    ).scalars().all())
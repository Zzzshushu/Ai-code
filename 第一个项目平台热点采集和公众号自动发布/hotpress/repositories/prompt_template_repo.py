"""提示词模板数据访问。"""
from sqlalchemy import select

from hotpress.models import prompt_template

# 参与文章生成 system 提示词的模板类型（score 供质量评分用，暂未接入）
ARTICLE_TEMPLATE_TYPES = ("style", "column")


def list_enabled_contents(conn, types=ARTICLE_TEMPLATE_TYPES) -> list[str]:
    """取启用模板的正文（按 id 升序），供 Service 拼进 system 提示词。"""
    rows = conn.execute(
        select(prompt_template.c.content)
        .where(
            prompt_template.c.enabled == 1,
            prompt_template.c.type.in_(tuple(types)),
        )
        .order_by(prompt_template.c.id)
    ).scalars().all()
    return [row for row in rows if row and row.strip()]
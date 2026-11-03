"""LLM Service：在 `hotpress.llm` 适配层之上接入 prompt_template。

阶段四：按 `type`（style / column）读取启用模板并拼进文章生成的 system 提示词，
模板缺失或读取失败时由 `hotpress.llm` 内的硬编码提示词兜底。
"""
from hotpress import llm
from hotpress.repositories import prompt_template_repo


def generate_topic_title(title, summary=None, domain=None, platform=None):
    return llm.generate_topic_title(title, summary, domain, platform)


def audience_fit(profile, text):
    return llm.audience_fit(profile, text)


def load_article_templates(conn):
    """读取启用中的文章类模板正文（生成阶段拼进 system 用）。"""
    return prompt_template_repo.list_enabled_contents(conn)


def generate_article(title, recommend_reason, context, extra_system=None):
    return llm.generate_article(
        title, recommend_reason, context, extra_system=extra_system
    )


def markdown_to_wechat_html(content_md, omit_title=None):
    return llm.markdown_to_wechat_html(content_md, omit_title=omit_title)


def suggest_profile(description):
    return llm.suggest_profile(description)
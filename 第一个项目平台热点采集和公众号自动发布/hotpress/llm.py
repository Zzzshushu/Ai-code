"""LLM 适配层：OpenAI 兼容接口，未配置 key 时自动降级。"""
import html
import json
import logging
import re
import uuid

import requests

from hotpress.config import settings

logger = logging.getLogger("hotpress.llm")

_LLM_SESSION_ID = uuid.uuid4().hex
_LLM_USER_AGENT = "HotPress/0.3"

WECHAT_P_STYLE = (
    "margin:0 0 22px;line-height:1.9;color:#333;font-size:16px;"
    "text-align:justify;word-break:break-word;"
)
WECHAT_HEADING_STYLE = (
    "margin:30px 0 16px;line-height:1.6;color:#111;font-size:19px;"
    "font-weight:700;text-align:left;"
)
WECHAT_LIST_STYLE = (
    "margin:0 0 12px;line-height:1.85;color:#333;font-size:16px;"
    "text-align:left;word-break:break-word;"
)
WECHAT_QUOTE_STYLE = (
    "margin:0 0 22px;padding:12px 14px;border-left:3px solid #2563eb;"
    "background:#f8fafc;line-height:1.85;color:#475569;font-size:15px;"
)
WECHAT_CODE_STYLE = (
    "margin:0 0 22px;padding:12px 14px;background:#f6f8fa;"
    "border-radius:6px;line-height:1.75;color:#334155;font-size:14px;"
    "word-break:break-word;"
)


def available() -> bool:
    return bool(settings.llm_api_key)


def _chat_json(messages):
    if not available():
        return None
    url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": settings.llm_model,
        "messages": messages,
        "response_format": {"type": "json_object"},
        "max_tokens": 4096,
    }
    try:
        response = requests.post(
            url,
            headers={"Authorization": f"Bearer {settings.llm_api_key}", "x-opencode-session": _LLM_SESSION_ID, "User-Agent": _LLM_USER_AGENT},
            json=payload,
            timeout=settings.llm_timeout,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return _parse_json_content(content)
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM 调用失败，降级到规则/占位实现：%s", exc)
        return None


def _parse_json_content(content: str):
    if not content:
        return None
    text = content.strip()
    if text.startswith("```"):
        text = text.lstrip("`")
        if text.startswith("json"):
            text = text[4:]
        text = text.strip("`").strip()
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate, strict=False)
        except Exception:
            continue
    return None


def suggest_profile(description: str) -> dict:
    system = (
        "你是公众号定位助手。请把用户描述转换为 JSON，只返回 JSON，字段："
        "mission(一句话定位), audience(受众), domain_weights(领域权重对象), "
        "include_keywords(正向关键词数组), exclude_keywords(排除词数组), "
        "match_weights(领域/关键词/受众三个权重对象), min_match_score(0-100)。"
    )
    data = _chat_json([
        {"role": "system", "content": system},
        {"role": "user", "content": description},
    ])
    if data:
        return {
            "mission": data.get("mission", description),
            "audience": data.get("audience"),
            "domain_weights": data.get("domain_weights") or {},
            "include_keywords": data.get("include_keywords") or [],
            "exclude_keywords": data.get("exclude_keywords") or [],
            "match_weights": data.get("match_weights") or {"domain": 0.5, "keyword": 0.3, "audience": 0.2},
            "min_match_score": float(data.get("min_match_score", 60)),
        }

    known_keywords = ["大模型", "架构", "源码", "性能优化", "LLM", "Agent", "Java"]
    return {
        "mission": description,
        "audience": None,
        "domain_weights": {},
        "include_keywords": [word for word in known_keywords if word in description],
        "exclude_keywords": [],
        "match_weights": {"domain": 0.5, "keyword": 0.3, "audience": 0.2},
        "min_match_score": 60.0,
    }


def audience_fit(profile: dict, item: dict) -> float:
    """本地规则估算受众匹配度，避免热点分析对每条素材发起 LLM 调用。"""
    keywords = [str(kw).lower() for kw in (profile.get("include_keywords") or []) if kw]
    if not keywords:
        return 0.6

    text = f"{item.get('title') or ''} {item.get('summary') or ''}".lower()
    hit_count = sum(1 for keyword in keywords if keyword in text)
    if hit_count == 0:
        return 0.6
    return round(min(1.0, 0.6 + 0.4 * hit_count / len(keywords)), 4)


def _chat_text(messages):
    if not available():
        return None
    url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": settings.llm_model,
        "messages": messages,
        "max_tokens": 4096,
    }
    try:
        response = requests.post(
            url,
            headers={"Authorization": f"Bearer {settings.llm_api_key}", "x-opencode-session": _LLM_SESSION_ID, "User-Agent": _LLM_USER_AGENT},
            json=payload,
            timeout=settings.llm_timeout,
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]
    except Exception as exc:  # noqa: BLE001
        logger.warning("LLM 文本生成失败：%s", exc)
        return None


def _inline_markdown(value: str) -> str:
    text = html.escape(value)
    placeholders = {}

    def save_code(match):
        key = f"\x00CODE{len(placeholders)}\x00"
        placeholders[key] = f"<code>{match.group(1)}</code>"
        return key

    text = re.sub(r"`([^`\n]+)`", save_code, text)
    text = re.sub(
        r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
        r'<a href="\2">\1</a>',
        text,
    )
    text = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"__([^_\n]+)__", r"<strong>\1</strong>", text)
    text = re.sub(r"~~([^~\n]+)~~", r"<del>\1</del>", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", text)
    text = text.replace("**", "").replace("__", "")
    for key, replacement in placeholders.items():
        text = text.replace(key, replacement)
    return text


def markdown_to_html(md: str) -> str:
    lines = (md or "").splitlines()
    out = []
    list_type = None
    in_code = False
    code_lines = []

    def close_list():
        nonlocal list_type
        if list_type:
            out.append(f"</{list_type}>")
            list_type = None

    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()

        if stripped.startswith("```"):
            close_list()
            if in_code:
                out.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
                code_lines = []
                in_code = False
            else:
                in_code = True
            continue

        if in_code:
            code_lines.append(raw)
            continue

        if not stripped:
            close_list()
            continue

        if stripped in {"---", "***", "___"}:
            close_list()
            out.append("<hr>")
        elif stripped.startswith("### "):
            close_list()
            out.append(f"<h3>{_inline_markdown(stripped[4:])}</h3>")
        elif stripped.startswith("## "):
            close_list()
            out.append(f"<h2>{_inline_markdown(stripped[3:])}</h2>")
        elif stripped.startswith("# "):
            close_list()
            out.append(f"<h1>{_inline_markdown(stripped[2:])}</h1>")
        elif stripped.startswith("> "):
            close_list()
            out.append(f"<blockquote>{_inline_markdown(stripped[2:])}</blockquote>")
        elif re.match(r"^[-*+]\s+", stripped):
            if list_type != "ul":
                close_list()
                list_type = "ul"
                out.append("<ul>")
            item_text = re.sub(r"^[-*+]\s+", "", stripped)
            out.append(f"<li>{_inline_markdown(item_text)}</li>")
        elif re.match(r"^\d+\.\s+", stripped):
            if list_type != "ol":
                close_list()
                list_type = "ol"
                out.append("<ol>")
            item_text = re.sub(r"^\d+\.\s+", "", stripped)
            out.append(f"<li>{_inline_markdown(item_text)}</li>")
        else:
            close_list()
            out.append(f"<p>{_inline_markdown(stripped)}</p>")

    if in_code:
        out.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
    close_list()
    return "\n".join(out)


def _markdown_to_html(md: str) -> str:
    return markdown_to_html(md)


def markdown_to_wechat_html(md: str, omit_title: str | None = None) -> str:
    lines = (md or "").splitlines()
    out = []
    in_code = False
    code_lines = []
    omitted_title = False

    for raw in lines:
        stripped = raw.strip()

        if stripped.startswith("```"):
            if in_code:
                code = html.escape("\n".join(code_lines)).replace("\n", "<br>")
                out.append(
                    f'<p style="{WECHAT_CODE_STYLE}"><code>{code}</code></p>'
                )
                code_lines = []
                in_code = False
            else:
                in_code = True
            continue

        if in_code:
            code_lines.append(raw)
            continue
        if not stripped:
            continue

        heading = re.match(r"^#{1,6}\s+(.+)$", stripped)
        if heading:
            text = heading.group(1).strip()
            if (
                not omitted_title
                and omit_title
                and text == omit_title.strip()
            ):
                omitted_title = True
                continue
            out.append(
                f'<p style="{WECHAT_HEADING_STYLE}">'
                f"<strong>{_inline_markdown(text)}</strong></p>"
            )
            continue

        if stripped in {"---", "***", "___"}:
            out.append(
                f'<p style="{WECHAT_P_STYLE}text-align:center;'
                'letter-spacing:6px;color:#94a3b8;">────────</p>'
            )
        elif stripped.startswith("> "):
            out.append(
                f'<p style="{WECHAT_QUOTE_STYLE}">'
                f"<strong>引用：</strong>{_inline_markdown(stripped[2:])}</p>"
            )
        elif re.match(r"^[-*+]\s+", stripped):
            text = re.sub(r"^[-*+]\s+", "", stripped)
            out.append(
                f'<p style="{WECHAT_LIST_STYLE}">• {_inline_markdown(text)}</p>'
            )
        elif re.match(r"^\d+\.\s+", stripped):
            number = re.match(r"^(\d+)\.", stripped).group(1)
            text = re.sub(r"^\d+\.\s+", "", stripped)
            out.append(
                f'<p style="{WECHAT_LIST_STYLE}">'
                f"{number}. {_inline_markdown(text)}</p>"
            )
        else:
            out.append(
                f'<p style="{WECHAT_P_STYLE}">{_inline_markdown(stripped)}</p>'
            )

    if in_code:
        code = html.escape("\n".join(code_lines)).replace("\n", "<br>")
        out.append(
            f'<p style="{WECHAT_CODE_STYLE}"><code>{code}</code></p>'
        )
    return "\n".join(out)


def generate_article(
    title: str,
    reason: str | None = None,
    context: str | None = None,
    extra_system: list[str] | None = None,
) -> dict | None:
    """按素材生成文章。

    `extra_system` 为启用中的 prompt_template 内容（style/column），由 Service 读库传入并
    追加在硬编码基础提示词之后；为空时仅用硬编码基础提示词兜底。
    """
    if not available():
        return None

    system = (
        "你是资深公众号主笔。请根据给定素材撰写一篇面向普通读者的中文公众号文章。\n"
        "要求：\n"
        "1. 正文不少于 1500 字，尽量写到 2000 字左右，内容完整，有开头、主体和结尾；\n"
        "2. 用通俗语言讲清楚：这是什么、为什么值得关注、适合谁看、可能带来什么影响；\n"
        "3. 禁止出现匹配分、热度、平台热度归一化、stargazers_count、view、replies 等平台原始数据或技术指标；\n"
        "4. 不要把素材链接、平台名称生硬地写进正文；\n"
        "5. 直接输出 Markdown 正文，不要输出 JSON，不要输出任何解释性文字。"
    )
    if extra_system:
        hints = [line.strip() for line in extra_system if line and line.strip()]
        if hints:
            system += "\n\n补充写作要求：\n" + "\n".join(f"- {hint}" for hint in hints)
    background = context or reason or ''
    user = f"选题：{title}\n背景素材：\n{background}"
    content_md = _chat_text([
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])
    if not content_md:
        return None
    content_md = content_md.strip()
    titles = [title, f"热点解读｜{title}", f"一文看懂：{title}"]
    return {
        "titles": titles,
        "content_md": content_md,
        "content_html": markdown_to_wechat_html(content_md, omit_title=title),
        "cover_text": title,
    }


def generate_topic_title(
    title: str,
    summary: str | None = None,
    domain: str | None = None,
    platform: str | None = None,
) -> str | None:
    if not available():
        return None

    system = (
        "你是公众号选题编辑。请把素材标题改写成适合中文公众号读者阅读的候选选题。"
        "要求：必须有中文字符，优先使用自然、具体的中文表达；"
        "必要的产品名、公司名或开源项目名可保留英文；"
        "不要夸张营销，不要添加书名号，不要写编号，长度控制在 16 到 32 个汉字。"
        "只返回 JSON：{\"title\":\"中文选题标题\"}。"
    )
    user = (
        f"平台：{platform or '未知'}\n"
        f"领域：{domain or '科技'}\n"
        f"原始标题：{title}\n"
        f"素材摘要：{summary or '无'}"
    )
    data = _chat_json([
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ])
    candidate = (data or {}).get("title")
    if not isinstance(candidate, str):
        return None
    candidate = candidate.strip()
    if not candidate or not any("\u4e00" <= char <= "\u9fff" for char in candidate):
        return None
    return candidate

# -*- coding: utf-8 -*-
"""内容安全校验（方案第 11 节「内容安全」）。

两类动作分开处理，避免误伤平台真实数据：

- 提示词命中敏感词 → **拦截这次生图**（不调用模型、不花钱），写 alert_log。
  提示词是我们自己要产出的东西，命中就该拦。
- 商品标题命中 → 只写告警、**保留商品**。标题来自平台，不是我们的文案，
  直接丢商品会让采集结果莫名变少。

词表 = 内置违禁词 + 设置页维护的 `sensitive_words`（见 settings_store）。
"""
import logging

from hotshot import settings_store

logger = logging.getLogger("hotshot.moderation")


def hits(text, words):
    """返回命中的词（去重、按词表顺序）。"""
    text = str(text or "")
    if not text:
        return []
    return [word for word in words if word and word in text]


def check_prompt(engine, prompt):
    """校验生图提示词。返回 (ok, 命中词列表)。"""
    try:
        words = settings_store.sensitive_words(engine)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取敏感词失败，跳过校验：%s", exc)
        return True, []
    found = hits(prompt, words)
    return (not found), found


def check_title(engine, title):
    """校验商品标题（不拦截，只用于告警）。返回命中词列表。"""
    try:
        words = settings_store.sensitive_words(engine)
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取敏感词失败，跳过校验：%s", exc)
        return []
    return hits(title, words)
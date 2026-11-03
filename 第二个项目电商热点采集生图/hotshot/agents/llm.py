"""多 agent 编排用的文本对话客户端（OpenAI 兼容 /chat/completions）。

与视觉理解(vlm)和生图(imagegen)解耦：规划、协调与阶段摘要走 AGENT_*/LLM_*
配置的文本模型。未配置 key 或调用失败时 available() 返回 False，上层据此
自动降级为确定性默认计划与摘要，保证「多 agent 不可用也能跑通管线」。
"""
import logging

import requests

from hotshot.config import settings

logger = logging.getLogger("hotshot.agents.llm")


class ChatClient:
    """极简 OpenAI 兼容对话客户端，只封装多 agent 需要的能力。"""

    def __init__(self, model=None, base_url=None, api_key=None, timeout=None):
        self.model = model or settings.agent_model
        self.base_url = (base_url or settings.agent_base_url).rstrip("/")
        self.api_key = api_key or settings.agent_api_key
        self.timeout = float(timeout or settings.agent_timeout)

    def available(self) -> bool:
        return bool(self.api_key and self.model and self.base_url)

    def chat(self, messages, tools=None, tool_choice="auto", temperature=0.2,
             max_tokens=1400) -> dict:
        """一次对话补全，返回 {content, tool_calls, finish_reason}。"""
        body = {"model": self.model, "messages": messages, "temperature": temperature}
        if max_tokens:
            body["max_tokens"] = max_tokens
        if tools:
            body["tools"] = tools
            body["tool_choice"] = tool_choice
        response = requests.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json=body,
            timeout=self.timeout,
        )
        response.raise_for_status()
        choice = response.json()["choices"][0]
        message = choice.get("message") or {}
        return {
            "content": message.get("content"),
            "tool_calls": message.get("tool_calls") or [],
            "finish_reason": choice.get("finish_reason"),
        }

    def complete(self, system, user, temperature=0.2, max_tokens=1400) -> str:
        """无工具补全，返回纯文本（异常时返回空串，由上层降级）。"""
        try:
            result = self.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                temperature=temperature, max_tokens=max_tokens)
        except Exception as exc:  # noqa: BLE001
            logger.warning("文本模型补全失败：%s", exc)
            return ""
        return (result.get("content") or "").strip()
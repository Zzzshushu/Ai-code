"""Agent 基类：系统提示 + 工具集 + 有界工具调用循环（OpenAI function calling）。

Worker agent 只持有与自身职责匹配的工具；SupervisorAgent 通过工具把任务委托给
下游。任何一步调用失败都返回可读信息而非抛异常，整条链可降级继续。
"""
import json
import logging
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger("hotshot.agents.base")


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable

    def spec(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class Agent:
    def __init__(self, name, system, tools=None, llm=None):
        self.name = name
        self.system = system
        self.tools = list(tools or [])
        self.llm = llm
        self._by_name = {tool.name: tool for tool in self.tools}

    def tool_specs(self):
        return [tool.spec() for tool in self.tools]

    def _call_tool(self, call) -> dict:
        fn = call.get("function") or {}
        name = fn.get("name")
        tool = self._by_name.get(name)
        if tool is None:
            return {"error": f"未知工具 {name!r}"}
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except Exception:
            args = {}
        if not isinstance(args, dict):
            args = {}
        try:
            result = tool.func(**args)
        except Exception as exc:  # noqa: BLE001
            logger.exception("工具 %s 执行失败", name)
            return {"error": str(exc)[:400]}
        return result if isinstance(result, dict) else {"result": result}

    def run(self, user_message, max_steps=6) -> str:
        """跑一轮工具循环，返回最终文本；不可用时走 fallback。"""
        if not (self.llm and self.llm.available()):
            return self.fallback(user_message)
        messages = [
            {"role": "system", "content": self.system},
            {"role": "user", "content": user_message},
        ]
        final = ""
        for _ in range(max_steps):
            try:
                resp = self.llm.chat(messages, tools=self.tool_specs() or None)
            except Exception as exc:  # noqa: BLE001
                logger.warning("agent %s 调用失败：%s", self.name, exc)
                return self.fallback(user_message)
            assistant = {"role": "assistant", "content": resp.get("content")}
            if resp.get("tool_calls"):
                assistant["tool_calls"] = resp["tool_calls"]
            messages.append(assistant)
            final = resp.get("content") or ""
            if not resp.get("tool_calls"):
                return final
            for call in resp["tool_calls"]:
                result = self._call_tool(call)
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id"),
                    "content": json.dumps(result, ensure_ascii=False),
                })
        return final

    def fallback(self, user_message) -> str:
        return ""


def parse_json(text):
    """从模型输出里尽量抠出 JSON 对象（容忍代码块/前后说明文字）。"""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start:end + 1]
    return json.loads(text)
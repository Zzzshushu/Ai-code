"""把技术异常转换成用户可以理解的操作提示。"""
import re

import requests


PLATFORM_LABELS = {
    "github": "GitHub",
    "v2ex": "V2EX",
    "bilibili": "B 站",
    "zhihu": "知乎",
}


def _response_status(exc: Exception) -> int | None:
    response = getattr(exc, "response", None)
    return getattr(response, "status_code", None)


def humanize_exception(exc: Exception, action: str) -> str:
    message = str(exc)
    status = _response_status(exc)

    if "10013" in message or "访问权限不允许" in message:
        return (
            f"{action}失败：当前运行环境禁止访问外网。"
            "请从普通终端启动后端，或配置网络代理后重试。"
        )
    if isinstance(exc, requests.Timeout) or re.search(
        r"timed out|timeout|timedout|超时", message, flags=re.IGNORECASE
    ):
        return f"{action}失败：连接超时，请检查网络或代理后重试。"
    if isinstance(exc, requests.ConnectionError) or re.search(
        r"max retries exceeded|failed to establish|newconnectionerror|"
        r"connection refused|connection reset|dns lookup|tunnelerror|"
        r"远程主机|无法连接",
        message,
        flags=re.IGNORECASE,
    ):
        return f"{action}失败：暂时无法连接外部服务，请检查网络或代理后重试。"
    if status in {401, 403}:
        return f"{action}失败：访问凭证无效或权限不足，请检查配置后重试。"
    if status == 429:
        return f"{action}失败：请求过于频繁，请稍后重试。"
    if status and status >= 500:
        return f"{action}失败：外部服务暂时不可用，请稍后重试。"
    if re.search(r"traceback|https?connectionpool|jsondecodeerror|stack trace", message, flags=re.IGNORECASE):
        return f"{action}失败：网络或数据服务异常，请稍后重试。"
    if "OperationalError" in message:
        return f"{action}失败：数据库连接异常，请检查数据库服务和配置。"
    if re.search(r"[\u4e00-\u9fff]", message):
        return message

    return f"{action}失败，请稍后重试。"


def platform_error_message(platform: str, exc: Exception) -> str:
    label = PLATFORM_LABELS.get(platform, platform)
    return humanize_exception(exc, f"{label}采集")

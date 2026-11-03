"""全局熔断与告警模块。

持久化 publish 熔断状态到 circuit_breaker_state，并写入 alert_log；
SQL 已下沉到 `repositories/circuit_repo.py`，`send_alert` 等公共入口保留在原处供外部调用。
"""
import logging
from datetime import datetime

import requests
from sqlalchemy import create_engine

from hotpress.config import settings
from hotpress.repositories import circuit_repo

logger = logging.getLogger("hotpress.circuit")


def _engine(engine=None):
    return engine or create_engine(settings.db_url, future=True)


def get_state(name: str = "publish", engine=None) -> dict:
    return circuit_repo.get_circuit_state(name, _engine(engine))


def set_state(name: str, status: str, reason: str | None = None, engine=None) -> dict:
    return circuit_repo.set_circuit_state(name, status, reason, _engine(engine))


def is_publish_blocked(engine=None) -> bool:
    return get_state("publish", engine).get("status") == "open"


def trip(name: str, reason: str, engine=None) -> dict:
    logger.warning("熔断触发：%s，原因：%s", name, reason)
    return set_state(name, "open", reason, engine)


def recover(name: str, engine=None) -> dict:
    logger.info("人工恢复熔断：%s", name)
    return set_state(name, "closed", None, engine)


def send_alert(title: str, content: str, level: str = "warning", engine=None) -> str:
    engine = _engine(engine)
    channel = "serverchan" if settings.serverchan_send_key else (
        "wecom" if settings.wecom_webhook else "none"
    )
    status = "skipped"
    try:
        if settings.serverchan_send_key:
            requests.post(
                f"https://sctapi.ftqq.com/{settings.serverchan_send_key}.send",
                data={"title": title, "desp": content},
                timeout=10,
            )
            status = "sent"
        elif settings.wecom_webhook:
            requests.post(
                settings.wecom_webhook,
                json={"msgtype": "text", "text": {"content": f"{title}\n{content}"}},
                timeout=10,
            )
            status = "sent"
    except Exception as exc:  # noqa: BLE001
        logger.warning("告警发送失败：%s", exc)
        status = "failed"

    circuit_repo.insert_alert(channel, level, title, content, status, engine)
    return status


def check_automatic_conditions(engine=None) -> dict:
    engine = _engine(engine)
    result = {"gate_block_rate": 0.0, "consecutive_publish_failures": 0, "tripped": False}
    today = datetime.now().strftime("%Y-%m-%d 00:00:00")

    with engine.connect() as conn:
        blocked = circuit_repo.count_gated_articles(conn, ["blocked"], today)
        gated = circuit_repo.count_gated_articles(conn, ["blocked", "passed"], today)
        gate_block_rate = blocked / gated if gated else 0.0
        result["gate_block_rate"] = round(gate_block_rate, 4)

    if gated > 0 and gate_block_rate > 0.5:
        trip("publish", f"今日闸门拦截率 {gate_block_rate:.0%} 超过 50%", engine)
        send_alert(
            "HotPress 熔断：闸门拦截率过高",
            f"今日闸门拦截率 {gate_block_rate:.0%}，发布已暂停，需人工确认恢复。",
            "block",
            engine,
        )
        result["tripped"] = True
        return result

    with engine.connect() as conn:
        recent = circuit_repo.recent_publish_results(conn)
        consecutive = 0
        for item in recent:
            if item == "failed":
                consecutive += 1
            else:
                break
        result["consecutive_publish_failures"] = consecutive

    if consecutive >= 2:
        trip("publish", f"连续 {consecutive} 次发布未成功", engine)
        send_alert(
            "HotPress 熔断：连续发布失败",
            f"连续 {consecutive} 次发布未成功，发布已暂停，需人工确认恢复。",
            "block",
            engine,
        )
        result["tripped"] = True

    return result


def ensure_publish_allowed(engine=None) -> bool:
    engine = _engine(engine)
    if is_publish_blocked(engine):
        logger.warning("发布熔断开启，跳过发布")
        return False
    return True
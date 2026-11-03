"""熔断/告警 Service：薄转发 `hotpress.circuit`（逻辑主体仍在本模块）。"""
from hotpress import circuit


def get_state(name="publish") -> dict:
    return circuit.get_state(name)


def set_state(name, status, reason=None) -> dict:
    return circuit.set_state(name, status, reason)


def is_publish_blocked() -> bool:
    return circuit.is_publish_blocked()


def trip(name, reason) -> dict:
    return circuit.trip(name, reason)


def recover(name) -> dict:
    return circuit.recover(name)


def ensure_publish_allowed(engine=None) -> bool:
    return circuit.ensure_publish_allowed(engine)


def check_automatic_conditions(engine=None) -> dict:
    return circuit.check_automatic_conditions(engine)


def send_alert(title, content, level="warning") -> str:
    return circuit.send_alert(title, content, level)
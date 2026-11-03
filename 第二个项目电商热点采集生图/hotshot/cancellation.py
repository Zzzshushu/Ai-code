# -*- coding: utf-8 -*-
"""协作式取消：跑到一半「后悔了」可以停。

为什么不直接 kill 线程：生图/下载中间被强杀会留下半张图、写坏的库、以及说不清的
状态。这里只放一个标志，各阶段的循环**每处理完一件**检查一次，看到标志就抛
`Cancelled`，由上层把这一阶段标成 cancelled 并停止后续阶段。

语义：
- 已经下过的图、已经生成的图都保留（不删除，缓存也留着，下次跑能命中）；
- 断点仍写成 running，所以取消后**还能从断点续跑**（这正是取消而不是作废的意义）；
- 与「阶段失败」区分开：失败会写 errors 并继续下一阶段，取消则直接终止整条链。
"""
import threading


class Cancelled(RuntimeError):
    """用户主动取消，区别于阶段执行失败。"""


class _Token:
    def __init__(self) -> None:
        self._event = threading.Event()
        self._reason = ""
        self._lock = threading.Lock()

    def reset(self) -> None:
        with self._lock:
            self._event.clear()
            self._reason = ""

    def request(self, reason: str = "") -> None:
        with self._lock:
            self._reason = reason or "用户取消"
            self._event.set()

    @property
    def requested(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> str:
        return self._reason


TOKEN = _Token()


def reset() -> None:
    TOKEN.reset()


def request(reason: str = "") -> None:
    TOKEN.request(reason)


def requested() -> bool:
    return TOKEN.requested


def reason() -> str:
    return TOKEN.reason


def check() -> None:
    """在阶段内的循环里调用：已请求取消就抛 Cancelled。"""
    if TOKEN.requested:
        raise Cancelled(TOKEN.reason)
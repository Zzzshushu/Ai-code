"""检查点 saver 工厂：默认落盘 SqliteSaver（线程锁 + WAL）；MemorySaver 仅供内存演示。"""
import logging
import os
import sqlite3

from langgraph.checkpoint.memory import MemorySaver

from hotpress.config import settings

logger = logging.getLogger("hotpress.graph.checkpointer")

_SQLITE_IMPORT_ERROR = None
try:
    from langgraph.checkpoint.sqlite import SqliteSaver
except Exception as exc:  # pragma: no cover - 依赖缺失时降级
    _SQLITE_IMPORT_ERROR = exc
    SqliteSaver = None

# 同一进程内按路径复用 saver（SqliteSaver 持有 sqlite3 连接，随进程存活）
_SAVERS = {}


def memory_saver():
    """内存演示用 saver（非线程安全，仅测试/单进程短任务使用）。"""
    return MemorySaver()


def sqlite_saver(path: str | None = None) -> SqliteSaver:
    """落盘 saver：单文件 + WAL，自带线程锁；检查点表由 langgraph 自建。

    直接构造 `SqliteSaver(conn)` 而非 `from_conn_string`：后者是上下文管理器，
    退出即关闭连接，无法作为常驻检查点使用。
    """
    if SqliteSaver is None:
        logger.error("langgraph-checkpoint-sqlite 未安装：%s", _SQLITE_IMPORT_ERROR)
        raise ImportError("langgraph-checkpoint-sqlite 未安装") from _SQLITE_IMPORT_ERROR
    path = path or settings.graph_checkpoint_path
    if path in _SAVERS:
        return _SAVERS[path]
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    _SAVERS[path] = SqliteSaver(conn)
    return _SAVERS[path]


def default_saver() -> SqliteSaver:
    """阶段三起生产默认：SqliteSaver 落盘（多线程/多进程并发安全）。"""
    return sqlite_saver()
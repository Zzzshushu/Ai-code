"""热点分析与筛选模块（阶段四薄适配器：逻辑在 `services/analysis_service.py`）。

保留 `llm` 模块级引用与辅助函数导出：`tests/test_analysis.py` 通过
`hotpress.analysis.llm` 打补丁，并直接 import `_chinese_topic_title` / `run_analysis`。
"""
from hotpress import llm  # noqa: F401  兼容既有 patch 锚点
from hotpress.services.analysis_service import (  # noqa: F401
    DEFAULT_WEIGHTS,
    DUP_TITLE_THRESHOLD,
    HISTORY_DAYS,
    PLATFORM_LABELS,
    _chinese_topic_title,
    _has_chinese,
    _history_titles,
    refresh_topic_titles,
    run_analysis,
)

__all__ = [
    "DEFAULT_WEIGHTS",
    "DUP_TITLE_THRESHOLD",
    "HISTORY_DAYS",
    "PLATFORM_LABELS",
    "_chinese_topic_title",
    "_has_chinese",
    "_history_titles",
    "run_analysis",
    "refresh_topic_titles",
]


if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO)
    print(run_analysis())
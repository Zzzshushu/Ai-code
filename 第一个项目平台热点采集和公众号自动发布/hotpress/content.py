"""生成、闸门、发布管线（阶段四薄适配器：逻辑在 `services/content_service.py`）。

保留 `circuit` / `imagegen` / `llm` / `wechat` 的模块级引用与导出函数名：
`tests/test_content.py` 通过 `hotpress.content.llm`、`hotpress.content.wechat`、
`hotpress.content.imagegen` 打补丁——这些属性与 Service 内引用的是同一模块对象。
"""
import logging

from hotpress import circuit, imagegen, llm, wechat  # noqa: F401  兼容既有 patch 锚点
from hotpress.services.content_service import (  # noqa: F401
    PLACEHOLDER_MARKERS,
    refresh_article_html,
    repair_placeholder_articles,
    run_gate,
    run_generation,
    run_publish,
)

__all__ = [
    "PLACEHOLDER_MARKERS",
    "run_generation",
    "repair_placeholder_articles",
    "refresh_article_html",
    "run_gate",
    "run_publish",
    "run_content_pipeline",
]


def run_content_pipeline(engine=None, trace_id=None):
    result = {}
    result["generate"] = run_generation(engine, trace_id=trace_id)
    result["gate"] = run_gate(engine, trace_id=trace_id)
    result["publish"] = run_publish(engine, trace_id=trace_id)
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(run_content_pipeline())
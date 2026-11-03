"""阶段常量：固定线性拓扑与阶段显示名（nodes / edges / pipeline_service 共用）。

注意：阶段键沿用业务语义（`analysis`，与 `_expand_pipeline_steps` 一致），
节点命名用 `analyze_node`（LangGraph 图中习惯缩写）。
"""
CHAIN = ("collect", "analysis", "generate", "gate", "publish")

NODE_NAMES = {
    "collect": "collect_node",
    "analysis": "analyze_node",
    "generate": "generate_node",
    "gate": "gate_node",
    "publish": "publish_node",
}

STAGE_LABELS = {
    "collect": "采集素材",
    "analysis": "热点分析",
    "generate": "生成文章",
    "gate": "质量与合规闸门",
    "publish": "公众号发布",
}
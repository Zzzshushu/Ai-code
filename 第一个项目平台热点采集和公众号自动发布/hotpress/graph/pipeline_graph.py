"""图装配：固定线性拓扑构建一次，所有运行共享（方案 A：节点内 ensure_stage 跳过）。"""
from functools import partial

from langgraph.graph import END, START, StateGraph

from hotpress.graph import edges, nodes
from hotpress.graph.state import PipelineState
from hotpress.graph.stages import CHAIN, NODE_NAMES


def build_graph(checkpointer=None):
    """构建主链：START → collect → analyze → generate → gate → publish → END。"""
    graph = StateGraph(PipelineState)
    for stage in CHAIN:
        graph.add_node(NODE_NAMES[stage], getattr(nodes, NODE_NAMES[stage]))
    graph.add_node("fail_node", nodes.fail_node)

    graph.add_edge(START, "collect_node")
    # 前序节点（gate 之前）统一经 route_after_stage 推进（失败→fail_node；成功→下一节点）
    for index, stage in enumerate(CHAIN):
        if stage == "gate":
            break
        graph.add_conditional_edges(
            NODE_NAMES[stage],
            partial(edges.route_after_stage, next_stage=NODE_NAMES[CHAIN[index + 1]]),
        )
    # 闸门唯一出口：重生成回绕或进发布（不能与主链推进边并存，否则同一超步会并行分支）
    graph.add_conditional_edges("gate_node", edges.route_after_gate)
    # 发布节点出口：成功→END；失败→fail_node
    graph.add_conditional_edges(
        NODE_NAMES["publish"], partial(edges.route_after_stage, next_stage=END)
    )
    # 失败统一出口：continue_on_error 决定停止或沿主链续跑
    graph.add_conditional_edges("fail_node", edges.route_after_fail)
    return graph.compile(checkpointer=checkpointer)
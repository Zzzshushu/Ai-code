"""条件边：阶段后路由（fail_node 分叉）、闸门重生成分叉、失败续跑分叉。"""
from langgraph.graph import END

from hotpress.graph.stages import CHAIN, NODE_NAMES


def route_after_stage(state, next_stage):
    """普通节点出口：节点异常（failed=True）→ fail_node，否则进入下一节点。"""
    return "fail_node" if state.get("failed") else next_stage


def route_after_gate(state):
    """闸门出口：闸门自身失败→fail_node；拦截且允许重生成且未达轮数上限→generate_node；否则进发布。"""
    if "gate" in (state.get("errors") or {}):
        return "fail_node"
    gate_result = (state.get("results") or {}).get("gate") or {}
    blocked = int(gate_result.get("blocked") or 0)
    if (
        blocked > 0
        and state.get("allow_regenerate")
        and int(state.get("regenerate_count") or 0)
        < int(state.get("max_regenerate_rounds") or 2)
    ):
        return "generate_node"
    return "publish_node"


def route_after_fail(state):
    """失败出口：continue_on_error=False 直接 END；True 沿线性主链进入下一节点。"""
    if not state.get("continue_on_error"):
        return END
    stage = state.get("current_stage")
    try:
        index = CHAIN.index(stage)
    except ValueError:
        return END
    next_stage = CHAIN[index + 1] if index + 1 < len(CHAIN) else None
    return NODE_NAMES.get(next_stage, END)
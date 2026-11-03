# 业务实现详解：用 LangGraph 怎么实现「电商生图」这条链路

> 对应代码：`hotshot/graph.py`（编排）、`hotshot/pipeline.py`（阶段实现）、
> `hotshot/checkpoint.py`（断点）、`hotshot/cancellation.py`（取消）、`hotshot/api.py`（触发与进度）。
>
> 这份文档回答一个问题：**这条业务链路为什么需要编排，以及用 LangGraph 具体怎么写出来的**。
> 每个结论都对应仓库里的真实代码，面试时可以直接照这个思路讲。

---

## 0. 先讲清楚：这条业务链路为什么需要「编排」

### 0.1 业务上要做的事

输入是「平台 + 类目 + 数量」，输出是一批可以直接投广告的营销图。中间要做八件事：

| 序号 | 阶段 | 做什么 | 花不花钱 |
|------|------|--------|----------|
| 1 | collect | 从联盟数据源抓商品，标准化后入库，顺手算选品分 | 不花钱（花请求） |
| 2 | images | 下载商品主图、归一化、按需擦掉包装文字 | 不花钱（花请求 + 磁盘） |
| 3 | analyze | 让视觉模型逐张看图，提炼卖点和拍摄场景 | **花钱**（视觉模型） |
| 4 | trend | 从这一批图里提炼品类共性（配色、卖点、风格） | **花钱**（视觉模型） |
| 5 | genimage | 按「商品 × 场景 × 变体」批量生图 | **最花钱** |
| 6 | review | 自动质检：文件可用性、亮度、是否接近纯色 | 不花钱（本地计算） |
| 7 | report | 生成原图/生成图左右对比页，交人工审核 | 不花钱 |
| 8 | export | 打包人工审核通过的产物，出清单和台账 | 不花钱 |

### 0.2 三个麻烦，决定了必须要编排

**麻烦一：贵。** 第 5 步是本项目最大的成本项，跑一次可能几十上百次模型调用。
所以「跑到一半断了」的代价很高——不能从头再跑一遍。

**麻烦二：慢。** 一次完整运行几分钟到几十分钟。HTTP 请求不能一直挂着等，
前端必须能轮询进度。

**麻烦三：脆弱。** 外部依赖有四个：电商接口、图片 CDN、视觉模型、生图模型。
任何一个抖动，都不应该让整条链路死掉。

### 0.3 于是有三条硬需求

1. **中断能续跑**：断了以后从断点继续，已经生成的图不能重花钱。
2. **单点失败不能拖垮整条链**：某个阶段失败，记下来继续往下走。
3. **进度要能看见**：每一步都要实时上报给前端。

这三条就是编排要解决的问题。**不要一上来就说"我们用 LangGraph 因为它是 SOTA"**，
正确的说法是：「我们有三条硬需求，LangGraph 的状态机和条件边正好能表达，
而且它自带检查点的概念，所以我们用它来串这八个阶段。」

---

## 1. 状态设计：什么放进图状态

### 1.1 真实的状态定义（`hotshot/graph.py`）

```python
class PipelineState(TypedDict, total=False):
    ctx: dict                    # 全部业务上下文（商品、图片、产物、分析结果、错误）
    outcomes: dict               # 各阶段结果，key = 阶段名
    on_stage: Optional[Callable] # 进度回调，由 API 层注入

    source: str                  # 下面是运行参数
    limit: int
    category: Optional[str]
    scenes: list[str]
    use_cache: bool
    model: Optional[str]
    variants: int
    max_rewind: int              # 允许回绕重生的次数上限
    rewind: int                  # 已经回绕了几轮
```

### 1.2 四个设计决策（这些才是面试要讲的东西）

**决策一：只放一个 `ctx` dict，不把商品、图片、产物拆成独立字段。**

理由：这些数据在阶段之间是**累积增长**的——collect 产出 `products`、
images 追加 `images`、genimage 追加 `assets`。如果拆成独立字段，
每个节点返回时都要返回完整列表，LangGraph 默认是覆盖式合并（last-write-wins），
很容易写出「后一个节点把前一个节点的数据覆盖掉」的 bug。
把它们放进一个 dict 里、节点之间**共享同一个对象引用**，就绕过了这个问题。

> 代价要主动说出来：这是**可变状态**，图的重放（replay）能力被削弱了，
> 可读性也不如显式字段。我们接受它，是因为断点恢复自己实现了（第 5 节），
> 不依赖框架的 state 重放。

**决策二：`outcomes` 单独放一层，用于条件边判断。**

`route_after_review` 需要知道「质检拦了几张」，这个信息不能塞在 ctx 里——
因为边函数只拿到 state。所以每次节点执行完，用 `_notify()` 把结果同时写进
`outcomes` 和回调：

```python
def _notify(state, stage, outcome):
    state["outcomes"][stage] = outcome
    if state.get("on_stage"):
        on_stage(stage, outcome)
```

**决策三：运行参数既放图状态、又放 `ctx["params"]`。**

图状态里的参数是给节点读的（节点里 `state["limit"]`、`state["scenes"]`）；
`ctx["params"]` 是给**断点落库**读的——续跑时要按原参数重建每个阶段的调用，
所以参数必须跟着 ctx 一起存进去。同一份信息存两处，是刻意的冗余。

**决策四：`rewind` / `max_rewind` 放在 state 里而不是 ctx 里。**

因为它是**图自己的控制变量**（用来判断回绕次数），不是业务数据。
把它放在 state 里，条件边和节点都能直接读到，也不会被写进业务快照。

---

## 2. 节点设计：9 个节点，每个只做三件事

### 2.1 一个节点的完整实现（`node_genimage`，最能代表整体风格）

```python
def node_genimage(state: PipelineState) -> dict:
    engine = get_engine()                       # 1. 拿数据库连接和上下文
    ctx = state["ctx"]
    model = state.get("model") or settings.image_model
    outcome = _run_stage(                      # 2. 调业务函数，包一层统一执行器
        engine, ctx, "genimage",
        lambda: pipeline.stage_genimage(
            engine, ctx, state["scenes"], state["use_cache"], state["model"],
            state["variants"], creative=bool(state["creative"]),
            style_desc=state["style_desc"], auto_scene=state.get("auto_scene", True),
            brief=state.get("brief", True), gate=state.get("gate", True),
        ),
        f"场景={','.join(state['scenes'])} 模型={model}",   # 3. 写人类可读的输入摘要
    )
    _notify(state, "genimage", outcome)
    return {"ctx": ctx}
```

**三件事：取上下文 → 调业务函数 → 上报结果。** 九个节点全是这个形状。

### 2.2 关键决策：业务逻辑不写在节点里

节点是个**适配器**：把图状态解包成函数参数，再把结果塞回状态。
真正的业务（下载、调模型、写库）都在 `pipeline.stage_*` 里。

这么做的直接好处是**顺序编排和 LangGraph 编排共用同一套业务函数**：

```python
# 顺序版（pipeline.run）
stage("genimage", lambda: stage_genimage(engine, ctx, scene_keys, use_cache, model, variants, ...))

# LangGraph 版（graph.node_genimage）
_run_stage(engine, ctx, "genimage", lambda: pipeline.stage_genimage(engine, ctx, ...))
```

调的是同一个 `stage_genimage`。所以两种编排的行为能保持一致，
测试也只需要针对 `stage_*` 写一遍。

### 2.3 统一执行器 `_run_stage` 做了 5 件事

所有阶段（不管哪套编排）都必须经过它：

```python
def _run_stage(engine, ctx, stage, func, input_summary=""):
    started_at = clock.utcnow()
    try:
        outcome = func() or {}
        _record(engine, ctx["trace_id"], stage, started_at, outcome, input_summary)  # 1
        _checkpoint(engine, ctx, stage)                                              # 2
        return outcome
    except cancellation.Cancelled as exc:          # 3. 用户取消
        ctx["cancelled"] = True
        ctx["errors"][stage] = f"已取消：{exc}"
        _record(..., {"status": "cancelled"}, ...)
        _checkpoint(engine, ctx, stage)           #    断点仍是 running → 可续跑
        return {"status": "cancelled"}
    except Exception as exc:                       # 4. 阶段失败
        ctx["errors"][stage] = str(exc)[:300]
        _record(..., {"status": "failed"}, error=str(exc)[:900])
        _checkpoint(engine, ctx, stage, status="failed")
        return {}                                  # 5. 返回空而不抛出 → 不中断整条链
```

五个职责：**计时、写运行记录、写断点、隔离异常、区分取消与失败**。

注意最后那个 `return {}`——它不抛异常。这是「单阶段失败不中断整条链」的实现方式：
阶段失败了，错误记进 `ctx["errors"][stage]`，图继续往下走。

### 2.4 九个节点对照表

| 节点 | 调用的业务函数 | 备注 |
|------|----------------|------|
| collect | `stage_collect(engine, ctx, source, limit, category)` | 抓商品、入库、算选品分 |
| images | `stage_images(engine, ctx, clean_text, reclean)` | 下载 + 擦字 |
| analyze | `stage_analyze(engine, ctx, reanalyze)` | 视觉模型逐个看图 |
| trend | `stage_trend(engine, ctx, trend_category, trend_force)` | 品类共性 |
| genimage | `stage_genimage(...)` | 最贵的一步，有预算闸门 |
| review | `stage_review(engine, ctx)` | 质检，输出 blocked 数 |
| regen | `stage_regen_blocked(engine, ctx, attempt=n)` | **回绕专用**，只重出被拦的 |
| report | `stage_report(engine, ctx)` | 对比页 |
| export | `stage_export(engine, ctx)` | 打包已审核的 |

---

## 3. 边与分支：一条直线 + 一条回绕

### 3.1 图的装配（`build_graph()`）

```python
builder = StateGraph(PipelineState)
for name, node in [("collect", node_collect), ("images", node_images), ("analyze", node_analyze),
                   ("trend", node_trend), ("genimage", node_genimage), ("review", node_review),
                   ("regen", node_regen), ("report", node_report), ("export", node_export)]:
    builder.add_node(name, node)

builder.add_edge(START, "collect")
builder.add_edge("collect", "images")      # 主链：一条直线走到底
builder.add_edge("images", "analyze")
builder.add_edge("analyze", "trend")
builder.add_edge("trend", "genimage")
builder.add_edge("genimage", "review")     # 生图之后立刻质检

builder.add_conditional_edges("review", route_after_review,
                              {"regen": "regen", "report": "report"})   # 唯一的分叉
builder.add_edge("regen", "review")        # 回绕：重生之后再质检一次

builder.add_edge("report", "export")
builder.add_edge("export", END)
```

整个图就一条直线加一个回绕。**不要把它讲复杂**——它的价值不在于拓扑多花哨，
而在于「主线清晰 + 有一处受控回退 + 每步都有状态记录」。

### 3.2 条件边：判断要不要回绕

```python
def route_after_review(state) -> str:
    """回绕条件：闸门有拦截 且 还没用完回绕次数 → 重生；否则去报告。"""
    outcome = (state.get("outcomes") or {}).get("review") or {}
    blocked = int(outcome.get("blocked") or 0)     # 质检拦下了几张
    used = int(state.get("rewind") or 0)           # 已经回绕几轮
    limit = int(state.get("max_rewind") or 0)      # 上限（默认 1）
    return "regen" if blocked > 0 and used < limit else "report"
```

三个条件缺一不可：
- `blocked > 0`：没有不合格的图就不用重生，别白花钱；
- `used < limit`：**必须有次数上限**，否则质检一直拦、就一直重生，钱没了都不知道；
- 默认 `max_rewind = 1`：先给一次机会，不够再人工介入。

### 3.3 回绕轮数怎么累加的

在 `node_regen` 里，节点返回 `rewind` 字段，LangGraph 会把它合并回 state：

```python
def node_regen(state) -> dict:
    attempt = int(state.get("rewind") or 0) + 1     # 这一轮是第几次
    outcome = _run_stage(engine, ctx, "regen",
                         lambda: pipeline.stage_regen_blocked(engine, ctx, attempt=attempt),
                         f"闸门回绕第 {attempt} 轮")
    _notify(state, "regen", outcome)
    return {"ctx": ctx, "rewind": attempt}          # ← 计数写回 state
```

`attempt` 会传给 `stage_regen_blocked`，用来做两件事：
一是给提示词追加「第 N 轮修正」的说明，二是让产物带上轮次标记（不覆盖上一版，报告里能对比）。

### 3.4 和上一个项目的一个区别（值得知道）

项目一（HotPress）的闸门节点**只允许有一条出口边**，原因是：
LangGraph 同一个超步里如果有多条边同时成立，会**并行分支**，
那就会出现「既去发布又去重生」这种错。所以项目一把一个条件函数包办了所有分支判断。

项目二这里则是标准写法：`review` 后面只有一条条件边，
条件函数返回 `"regen"` 或 `"report"` 二选一，天然不会并行。

**面试加分点**：如果你能主动说出「为什么这里能用标准条件边，而有些地方必须收敛成一条边」，
说明你真的理解超步语义，而不是照着文档抄了一遍。

---

## 4. 一次完整运行的时序（用「女鞋 Top3、2 个场景」举例）

这一节建议你**能在白板上画出来**，因为面试官很可能会说「你从头跑一遍我看看」。

| 步 | 发生什么 | 写库 / 落盘 | 花钱 |
|----|----------|-------------|------|
| 0 | 前端 `POST /api/run`，四道前置校验（数据源可用 / 未暂停 / 未熔断 / 预算够） | —— | —— |
| 0.5 | 起后台线程，立即返回 `{"started": true}`；前端开始轮询 `/api/status` | —— | —— |
| 1 | `run_graph()` 建 ctx（trace_id 12 位 hex）、建初始 state、调 `APP.invoke(initial)` | —— | —— |
| 2 | collect：抓 3 件商品 → upsert 到 `product_item` → 立刻算选品分 → 写断点 | `product_item` / `task_run` / `pipeline_checkpoint` | 请求 |
| 3 | images：下载主图到 `data/images/`、算指纹、按需擦字 → 写断点 | 图片文件 / `product_image` | 请求 + 磁盘 |
| 4 | analyze：视觉模型逐张看图，产出卖点与场景 → 写断点 | `product_item.analysis_detail` | **视觉模型** |
| 5 | trend：把这批图拼给模型，提炼品类共性 → 写断点 | ctx + 断点 | **视觉模型** |
| 6 | genimage：按「商品 × 场景 × 变体」出图，**每张先查缓存** | `generated_asset` + 图片文件 | **生图模型（缓存命中则 0）** |
| 7 | review：逐张检查亮度/纯色/可解析性，给质量分 | `generated_asset.status / quality_score` | 本地计算 |
| 8 | 条件边：有 blocked 且没用完次数 → regen；否则 → report | —— | —— |
| 9 | （可选）regen：只对不合格的产物重出一版，然后**回到 review** 再检一次 | 新增 `generated_asset` 行 | 生图模型 |
| 10 | report：渲染左右对比 HTML | `output/reports/xxx.html` | —— |
| 11 | export：把「人工审核通过」的产物打包 zip | `output/exports/*.zip` | —— |
| 12 | END；`RUN_STATE.running = false`，前端停止轮询 | —— | —— |

**三个容易讲错的点**：

1. **选品分在 collect 就算完了**，不等 analyze。
   理由：佣金字段采集阶段就有，选品结论不该挂在最贵的看图步骤后面。
2. **第 11 步导出的是「人工审核通过」的产物**，所以刚跑完第一次通常导不出东西——
   要有人在产物页点「通过」再重跑 export 阶段。这不是 bug，是业务上必须有人把关。
3. **缓存命中发生在第 6 步内部**：命中就直接读本地文件，不调模型、不花钱、不占 QPS。
   所以「重跑一次」的真实成本往往远低于直觉。

---

## 5. 断点续跑怎么接进图（最容易讲不清的一段）

### 5.1 每跑完一个阶段就存一次快照

`_run_stage` 里调用的 `_checkpoint()` → `checkpoint.save()`：

```python
def _checkpoint(engine, ctx, stage, status="running"):
    """阶段级断点：只有 STAGES 里的阶段会推进断点位置（regen 等补充阶段不改变断点）。"""
    if stage in STAGES:
        ctx["stage"] = stage
        status = "done" if stage == STAGES[-1] else status
    try:
        checkpoint.save(engine, ctx, ctx.get("stage") or stage, status=status)
    except Exception as exc:
        logger.warning("写断点失败（不影响主流程）：%s", exc)
```

两个细节值得讲：
- **是「阶段级」断点，不是「节点级」**。regen 这种补充阶段不推进断点位置，
  续跑时仍然从主链的上一个正规阶段之后开始。
- **写断点失败不影响主流程**（只打 warning）——断点是保险，不是业务前提。

### 5.2 ctx 里有不能 JSON 化的东西怎么办

`ctx` 里有 dataclass（`NormalizedProduct`）、`datetime`、`Decimal`，
所以存之前统一转换、读回来再还原：

```python
def _jsonable(value):
    if isinstance(value, Decimal):   return float(value)
    if isinstance(value, datetime):  return value.isoformat(sep=" ", timespec="seconds")
    if dataclasses.is_dataclass(value): return _jsonable(dataclasses.asdict(value))
    ...  # dict / list 递归，其它类型 str() 兜底

def restore(row):
    ...
    for entry in state.get("products") or []:
        item = entry.get("item")
        if isinstance(item, dict):
            entry["item"] = NormalizedProduct(**{k: v for k, v in item.items() if k in known})
    return state
```

还原 `NormalizedProduct` 是必须的，因为阶段函数里到处是 `entry["item"].title`
这种属性访问，如果恢复成 dict 就会 AttributeError。

### 5.3 续跑时是「重放剩余阶段」，不是「重演图」

```python
def resume(trace_id=None, ...):
    row = checkpoint.load(engine, trace_id)
    ctx = checkpoint.restore(row)
    done = row.get("stage") or ""
    start = STAGES.index(done) + 1 if done in STAGES else 0     # 从断点的下一个阶段开始
    for stage in STAGES[start:]:
        func = _resume_stage_fn(stage, engine, ctx, params)     # 按存下来的 params 重建调用
        report_stage(stage, _run_stage(engine, ctx, stage, func, f"续跑：{stage}"))
    return ctx
```

**为什么不再走一遍图？** 这是这段最值得讲的取舍：

- 断点是**阶段级**的，信息量足够——知道做到哪一步就能算出剩下哪些；
- 走图的话要重建图状态（ctx、outcomes、rewind、回调），还要处理
  「检查点里的状态」和「图状态」两个副本的一致性，复杂度不值得；
- 最贵的那一步（生图）有缓存兜底，重放不会重复花钱。

所以选择是：**用 30 行顺序重放换掉图状态的双写风险。**

### 5.4 一个真实踩过的坑：陈旧断点会误花钱

```python
def latest_resumable(engine):
    """最近一个「还值得续跑」的断点：只有 status=running 才算。
    之前首页拿的是「最新一条断点」（不看状态），于是一堆昨天遗留的 running 断点
    一直在首页挂着『断点续跑』按钮——点一下就会从旧断点继续跑后面的 analyze/trend/
    genimage（真花钱）。所以这里收紧成只认 running，陈旧断点会被显式 abandon。
    """
```

这段注释是很好的面试素材：它说明「一个看起来无害的展示逻辑，
在会花钱的系统里会变成资金漏洞」。解决方案是显式的状态机
（`running` / `done` / `failed` / `abandoned`）+ 首页只认 `running`。

---

## 6. 取消怎么接进图

### 6.1 现状：图里没有「取消边」

图里只有一条回绕边，没有为取消单独建分支。取消靠的是**协作式标志 + 节点内提前返回**：

```python
# hotshot/cancellation.py
class _Token:
    def request(self, reason=""):  self._reason = reason or "用户取消"; self._event.set()
    @property
    def requested(self):           return self._event.is_set()

def check():
    """在阶段内的循环里调用：已请求取消就抛 Cancelled。"""
    if TOKEN.requested:
        raise Cancelled(TOKEN.reason)
```

然后在 `_run_stage` 里被捕获，标 `ctx["cancelled"] = True`，
后续节点执行前会看到这个标志（顺序版里是 `stage()` 包装器检查，
图版里每个节点做的第一件事就是拿 ctx，所以标志能被看到）。

### 6.2 为什么不用「直接杀线程」

因为生图和下载做到一半被强杀，会留下**半张图、写坏的库、说不清的状态**。
所以只在两件事之间（每个商品处理完）检查一次标志，让代码自己走到一个干净的边界。
代价是响应不是瞬时的——正在做的那个商品会做完。这个代价可以接受。

### 6.3 取消之后的语义（这三点很能体现设计水平）

1. **已产出的图保留**，缓存也留着，下次跑能命中；
2. **断点仍然是 `running`**，所以取消之后还能续跑——这是「取消」而不是「作废」；
3. **和「阶段失败」明确区分**：失败只记错误、继续下一阶段；取消直接终止整条链。

> 如果面试官问「你们怎么实现的暂停/继续」——
> 答：取消是协作式的（标志 + 边界检查），恢复是断点重放，两者共用同一套 ctx。

---

## 7. 进度怎么喂给前端

### 7.1 回调链

```
节点 → _notify(state, stage, outcome)
     → on_stage(stage, outcome)          # 由 API 层注入的回调
     → RUN_STATE["stages"][stage] = {...} # 进程内的实时状态
     → 前端轮询 GET /api/status
```

API 层注入的回调长这样（`api.py::_run_job`）：

```python
def on_stage(stage: str, outcome):
    RUN_STATE["stage"] = stage
    RUN_STATE["stages"][stage] = {
        k: v for k, v in (outcome or {}).items()
        if isinstance(v, (int, float, str, bool))          # 只留可序列化的标量
    } | {"status": "ok"}
```

只挑标量字段上报，是因为要直接返回给前端渲染；复杂对象（商品列表、产物详情）前端另外调接口拿。

### 7.2 三套记录的分工（别讲混）

| 记录 | 存哪 | 干什么 |
|------|------|--------|
| `task_run` | 数据库 | 每次阶段执行都写一条（含失败与取消），是**排障用的历史流水** |
| `pipeline_checkpoint` | 数据库 | 可续跑的断点，是**恢复用的快照** |
| `RUN_STATE` | 进程内存 | 当前这次运行的实时进度，是**给前端轮询用的** |

一句话总结：**流水、快照、进度，三种用途三种存法。**
流水要永久留、快照要能被恢复、进度只需要活到页面上。

---

## 8. 四种编排方式并存（这点面试官一定会追问）

`pipeline.run` 的 `orchestrator` 参数有四个值：

| 值 | 走哪条路 | 用途 |
|----|----------|------|
| `auto`（默认） | 优先 LangGraph，导入失败回退顺序 | 生产默认 |
| `langgraph` | 强制 LangGraph（不可用就报错） | 验证图版行为 |
| `sequential` | 强制顺序执行 | 对比排障、最小依赖环境 |
| `agents` | SupervisorAgent + 8 个专职 worker | 多 agent 实验 |

选择发生在入口处，而且**只判断一次**：

```python
if orchestrator in ("auto", "langgraph"):
    try:
        from hotshot.graph import run_graph
    except Exception as exc:
        if orchestrator == "langgraph":
            raise RuntimeError(f"LangGraph 编排不可用：{exc}") from exc
        logger.warning("LangGraph 不可用，回退顺序编排：%s", exc)
    else:
        return run_graph(...)     # 成功就整条走图版，不在中途切换
```

注释里写明了为什么只判断一次：**避免运行中途失败再回退，导致整条链重复执行**
（重复执行 = 重复花钱）。

**代价要主动承认**：两套编排要同步维护，改一个阶段的行为要保证两边一致。
我们靠「业务逻辑全在 `stage_*`，编排层只做组装」把风险压到最低。
如果重做，我会只保留一套（图版），顺序版只作为极端环境下的降级开关，不长期维护。

---

## 9. 如果要我从零写一遍：最小骨架

下面这段是这条链路的骨架（约 60 行），去掉真实项目的业务细节，
但结构和 `hotshot/graph.py` 一一对应。能默写出来，这道题就稳了。

```python
from typing import Callable, Optional, TypedDict
from langgraph.graph import END, START, StateGraph

STAGES = ("collect", "images", "analyze", "trend", "genimage", "review", "report", "export")

class State(TypedDict, total=False):
    ctx: dict                     # 业务上下文（累计增长，节点共享同一引用）
    outcomes: dict                # 各阶段结果（给条件边判断用）
    on_stage: Optional[Callable]  # 进度回调
    limit: int
    max_rewind: int               # 回绕上限
    rewind: int                   # 已回绕轮数

def notify(state, stage, outcome):
    state["outcomes"][stage] = outcome
    if state.get("on_stage"):
        state["on_stage"](stage, outcome)

def run_stage(engine, ctx, stage, func, summary=""):
    """统一执行器：计时 + 写流水 + 写断点 + 异常隔离 + 区分取消。"""
    try:
        outcome = func() or {}
        record(engine, ctx["trace_id"], stage, outcome, summary)   # 写 task_run
        save_checkpoint(engine, ctx, stage)                       # 写断点
        return outcome
    except Cancelled:
        ctx["cancelled"] = True
        return {"status": "cancelled"}                            # 断点保持 running
    except Exception as exc:
        ctx.setdefault("errors", {})[stage] = str(exc)[:300]
        record(engine, ctx["trace_id"], stage, {"status": "failed"}, summary, error=str(exc))
        save_checkpoint(engine, ctx, stage, status="failed")
        return {}                                                 # 不抛出 → 不中断整条链

def make_node(stage, call, summary=""):
    """节点工厂：真实项目里是 9 个手写节点，这里用闭包统一表达。"""
    def node(state):
        engine, ctx = get_engine(), state["ctx"]
        notify(state, stage, run_stage(engine, ctx, stage, lambda: call(state, ctx), summary))
        return {"ctx": ctx}
    return node

def route_after_review(state) -> str:
    blocked = int((state.get("outcomes", {}).get("review") or {}).get("blocked") or 0)
    used, limit = int(state.get("rewind") or 0), int(state.get("max_rewind") or 0)
    return "regen" if blocked > 0 and used < limit else "report"

def node_regen(state):
    engine, ctx = get_engine(), state["ctx"]
    attempt = int(state.get("rewind") or 0) + 1
    notify(state, "regen", run_stage(engine, ctx, "regen",
                                     lambda: regen_blocked(ctx, attempt), f"回绕第 {attempt} 轮"))
    return {"ctx": ctx, "rewind": attempt}          # 计数写回 state

def build_graph():
    b = StateGraph(State)
    for stage, call in [("collect", do_collect), ("images", do_images), ("analyze", do_analyze),
                        ("trend", do_trend), ("genimage", do_genimage), ("review", do_review),
                        ("report", do_report), ("export", do_export)]:
        b.add_node(stage, make_node(stage, call))
    b.add_node("regen", node_regen)
    b.add_edge(START, "collect")
    for a, z in zip(STAGES, STAGES[1:6]):          # collect→images→…→genimage→review
        b.add_edge(a, z)
    b.add_conditional_edges("review", route_after_review, {"regen": "regen", "report": "report"})
    b.add_edge("regen", "review")                  # 回绕
    b.add_edge("report", "export")
    b.add_edge("export", END)
    return b.compile()

APP = build_graph()

def run(**params):
    ctx = {"trace_id": new_trace_id(), "products": [], "images": [], "assets": [],
           "analysis": {}, "trend": {}, "errors": {}, "params": params}
    APP.invoke({"ctx": ctx, "outcomes": {}, "on_stage": params.get("on_stage"),
                "limit": params.get("limit", 3), "max_rewind": params.get("max_rewind", 1),
                "rewind": 0})
    return ctx
```

**每段对应真实项目的哪一部分**：

| 骨架里的东西 | 真实文件 |
|--------------|----------|
| `State` / `notify` / 节点函数 | `hotshot/graph.py` |
| `run_stage`（统一执行器） | `hotshot/pipeline.py::_run_stage` |
| `record` | `hotshot/pipeline.py::_record`（写 `task_run`） |
| `save_checkpoint` | `hotshot/checkpoint.py::save` |
| `Cancelled` | `hotshot/cancellation.py` |
| `do_*` 业务函数 | `hotshot/pipeline.py::stage_*` |
| `build_graph` / `APP` / `run` | `hotshot/graph.py::build_graph` / `run_graph` |

---

## 10. 面试怎么讲这段（两分钟口述稿）

> **（一句话总起）** 这条链路的编排我用 LangGraph 做，八个阶段串成一条直线，
> 中间加了一条受控的回绕边。
>
> **（讲结构）** 八个阶段是采集、图片、分析、趋势、生图、质检、报告、导出。
> 前面一条直线走到底，只有一个分叉在质检后面：如果质检拦下了不合格的图，
> 而且还没用完允许的轮数，就回到「重生」节点换提示词重出一版，再回去质检；
> 否则继续生成报告和导出。
>
> **（讲状态）** 图的状态我分成三块：一块 `ctx` 放业务数据——商品、图片、产物，
> 这些在阶段之间是累积增长的，所以放在一个 dict 里共享，避免用框架的合并逻辑去拼列表；
> 一块 `outcomes` 放各阶段结果，因为条件边只能读到状态，判断「拦了几张」得从这儿拿；
> 还有回绕轮数，放在状态里当控制变量。
>
> **（讲可靠性）** 最关键的其实是所有节点共用的一个执行器：它负责计时、
> 写运行流水、写断点、隔离异常。异常不往外抛，而是记到错误里然后继续往下走——
> 因为生图很贵，某一个环节失败不能让整条链作废。断点是阶段级的，
> 每跑完一个阶段存一次上下文快照，续跑的时候从断点的下一个阶段往后重放，
> 已经生成的图会命中缓存，不会重复花钱。
>
> **（讲取舍）** 有一点我会主动说：顺序编排和图编排两套都保留了，
> 行为一致靠「业务逻辑全在阶段函数里、编排层只做组装」保证。
> 代价是要同步维护两套，如果重做我会只留图版。

### 五个最可能的追问

**追问 1：为什么用 LangGraph，不用 if/else 串？**
> 因为有一条回绕边，而且每一步都要存状态。用 if/else 也能写，
> 但状态快照、条件分支、后续加节点这三件事都要自己实现一遍。
> 如果只是三步顺序流程，我不会引入这个依赖。

**追问 2：为什么业务逻辑不写在节点里？**
> 为了让顺序编排和图编排共用同一套业务函数，行为天然一致；
> 节点只做「解包参数 → 调函数 → 回填结果」，改业务只需要改一处。

**追问 3：断点续跑为什么是重放阶段，而不是接着跑图？**
> 因为断点是阶段级的，知道做到哪就能算出剩下哪些；
> 接着跑图要重建图状态，还要处理「库里的快照」和「图里的状态」两份数据的一致性，
> 复杂度不划算。而且最贵的生图有缓存，重放不会重复花钱。

**追问 4：回绕怎么防止死循环？**
> 两个条件：一是有拦截才回绕，二是回绕次数必须小于上限，默认上限是 1。
> 轮数存在图状态里，每次重生节点执行时加一。

**追问 5：如果某个阶段失败，整条链会怎样？**
> 不会中断。执行器捕获异常，把错误记到这个阶段的错误里、写一条失败的流水和断点，
> 然后返回空结果继续往下走。最后汇总的时候能看到哪个阶段失败了。
> 唯一的例外是用户主动取消——那个会终止整条链，但仍然保留断点可以续跑。

### 三个容易被问住的点，先准备好

1. **「你这不就是一个 for 循环吗？」**
   → 承认结构简单，但要讲出三个增量：受控回绕、阶段级断点、失败隔离。
   简单不是缺点，能用简单结构解决就别用复杂的。
2. **「八个阶段为什么不并行？」**
   → 有真实依赖：采集完才能下图片，图下完才能看图，看完才能对着图生图。
   能并行的只有「生图矩阵内部」（商品之间），那部分在阶段内部用循环 + 缓存控制。
3. **「状态里放可变 dict 会不会有并发问题？」**
   → 不会，因为同一个任务只在**一个线程**里顺序跑，而且系统限制同时只能跑一个任务。
   如果是并发跑多个任务，就应该每个任务一个独立的 ctx 和图实例。


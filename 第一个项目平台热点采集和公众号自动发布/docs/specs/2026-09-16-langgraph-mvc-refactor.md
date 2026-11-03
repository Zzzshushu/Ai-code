# 改造方案：LangGraph 编排 + MVC 分层（v2 优化版）

- 日期：2026-09-16（v2 修订）
- 状态：阶段一~四已实施（2026-09-16）
- 范围：后端 `hotpress/` 分层重构 + `pipeline` 改为 LangGraph 状态图；前端 `web/` 仅作为 View 层保持不动
- 总原则：**先分层、后上图、每步可验证**，不做一次性大爆炸重构。

> v2 修订说明：针对 v1 的问题补齐了状态字段与路由语义（steps 子集跳过、continue_on_error 分叉、
> 重生成计数、熔断出口）、明确了检查点恢复与线程安全、补充依赖变更/搬移清单/管理类 Service、
> 修正 `SqliteSaver` 命名等与真实代码不符之处。实施时以本版为准。

---

## 0. 术语约定

| 术语 | 含义 |
|------|------|
| 阶段（stage） | 业务语义阶段：`collect` / `analysis` / `generate` / `gate` / `publish` |
| 节点（node） | LangGraph 图中对应阶段的执行单元，本文统一以 `xxx_node` 命名 |
| `stages` | 用户原始输入（`PipelineRunIn.stages`，如 `["collect","analysis","content"]`） |
| `steps` | 一次运行实际执行的阶段序列，由 `stages` 经 `_expand_pipeline_steps` 展开得到，顺序固定 |
| `thread_id` | LangGraph 检查点线程 ID，本文约定等于 `job_id` |
| 快照 | 前端轮询的 `_PIPELINE_JOBS[job_id]` 运行状态（含各 step 的 status/progress） |

---

## 1. 背景与目标

### 1.1 现状问题

| 现状 | 问题 |
|------|------|
| `hotpress/api.py`（27KB）既是路由又是管线手工调度（`_run_pipeline_job` for 循环跑 5 个阶段） | Controller 过胖，业务编排混在 HTTP 层 |
| `content.py` / `analysis.py` / `pipeline.py` 内直接 `create_engine` + 裸 SQL | Model 访问与业务耦合，无 Repository 层 |
| `_run_pipeline_job` 是线性 for 循环 | 无状态、无检查点、无循环（闸门拦截后不能自动重生成）、无人工介入点 |
| `scheduler.py` 用 APScheduler 按 cron 调 5 个独立入口 | 调度与图引擎重复定义"阶段"概念 |
| `llm.py` 提示词硬编码，`prompt_template` 表名存实亡（`content.py:14` 仅 import 未使用） | 见专项问题，建议在重构中一并修复 |

### 1.2 目标

1. 引入 **MVC 分层**：Controller（薄路由）→ Service（业务）→ Repository（数据访问）+ Schemas（DTO）；前端 Vue 作为 View。
2. 引入 **LangGraph**：把 collect → analysis → generate → gate → publish 建成 StateGraph，获得状态、检查点、条件循环（闸门不过→重生成）、异常分支、人工审批能力。
3. **行为兼容**：现有 API 契约、数据库表、`task_run` 链路、前端页面不变或仅微调（详见第 6 章每阶段验证）。

### 1.3 现状 → 目标搬移清单

| 现状（搬移源） | 目标（落地位置） | 说明 |
|----------------|------------------|------|
| `api.py:180` `PipelineRunIn` 等 BaseModel | `schemas.py` | DTO 集中管理 |
| `api.py:259` `_run_pipeline_job` / `run_pipeline` | `services/pipeline_service.py` + `graph/*` | 编排逻辑进图，参数校验留 Controller |
| `api.py` 各 `@router` 函数 | `controllers/*` | 只做校验 + 鉴权 + 调 Service + 返回 |
| `pipeline.py` `run_once` 采集循环 | `services/collect_service.py` + `graph/nodes.py: collect_node` | 逻辑原样搬移 |
| `analysis.py` `run_analysis` 等 | `services/analysis_service.py` + `analyze_node` | 同上 |
| `content.py` 生成 / 闸门 / 发布函数 | `content_service.py` / `publish_service.py` + `generate_node` / `gate_node` / `publish_node` | 发布与生成拆开，与节点一一对应 |
| `llm.py` 硬编码提示词 | `services/llm_service.py`（阶段四改为读 `prompt_template` 启用模板） | 消除"表名存实亡" |
| `wechat.py` / `imagegen.py` / `circuit.py` | `services/wechat_service.py` / `image_service.py` / `circuit_service.py` | 薄封装，仅挪位置 |
| 各模块 `create_engine` + 裸 SQL | `repositories/*`（`base.py` 统一 engine/session） | SQL 全部收敛 |
| `scheduler.py` 5 个 cron job | 调用 `pipeline_service` / 全图入口 | cron 时间不变 |
| `tests/` 10 个文件 51 个用例 | 保留原样 + 新增 `graph` 用例 | 锁定行为 |

---

## 2. MVC 映射

### 2.1 分层职责

| 层 | 落地位置 | 内容 |
|----|----------|------|
| Model | `hotpress/models.py`（SQLAlchemy Table，不变）+ 新增 `hotpress/schemas.py`（Pydantic 请求/响应 DTO）+ 新增 `hotpress/repositories/*`（数据访问） | 表定义、出入参模型、所有 SQL 收敛到 Repository |
| View | `web/src/views/*`（Vue 页面，**不改**） | 前端展示；后端只出 JSON，响应结构由 `schemas.py` 定义 |
| Controller | 新增 `hotpress/controllers/*`（FastAPI Router，从 `api.py` 拆出） | 只做：参数校验（Pydantic）→ 鉴权依赖 → 调 Service → 序列化返回；不写业务逻辑、不直接访问 DB |
| Service | 新增 `hotpress/services/*` | 业务规则、调用外部能力（LLM/微信/生图/熔断）、驱动 LangGraph 图；管理类 Service 仅做参数整理与 Repo 组合 |
| 编排 | 新增 `hotpress/graph/*` | LangGraph 状态、节点、边、检查点、图构建 |

依赖方向（单向）：

```
Controller → Service → Repository
                  ↘ LangGraph 图 → Node → Service / Repository
Model(schemas/models) 被所有上层引用，但反向不引用。
```

### 2.2 路由 → Service → Repository 对应

| Controller | Service | Repository（主要） |
|------------|---------|--------------------|
| `auth.py` | `auth_service`（鉴权放 `hotpress/auth.py` 或薄 Service） | — |
| `dashboard.py` | `dashboard_service.py` | `source_repo` / `article_repo` / `task_repo` |
| `materials.py` | `material_service.py` | `source_repo` |
| `topics.py` | `topic_service.py` | `topic_repo` / `source_repo` |
| `articles.py` | `article_service.py` | `article_repo` / `publish_repo` |
| `publishes.py` | `publish_service.py` | `publish_repo` |
| `tasks.py` | `task_service.py` | `task_repo` |
| `pipeline.py` | `pipeline_service.py`（图装配 + invoke + 快照刷新） | `task_repo` / `circuit_repo` |
| `wechat.py` | `wechat_service.py` | `config_repo` |
| `profile.py` | `profile_service.py` | `profile_repo` / `topic_taxonomy_repo` |

---

## 3. LangGraph 图设计

### 3.1 状态 `PipelineState`

```python
class PipelineState(TypedDict):
    # 运行上下文
    trace_id: str
    job_id: str | None            # 任务 ID，同时作为 LangGraph thread_id

    # 用户输入（来自 PipelineRunIn，经 _expand_pipeline_steps 展开）
    stages: list[str]             # 原始输入，如 ["collect", "analysis", "content"]
    steps: list[str]              # 展开后的执行序列（按固定顺序的子集，默认全量 5 阶段）
    platforms: list[str] | None   # None = 全部平台
    limit: int
    top_n: int
    min_match_score: float | None
    generate_cover: bool
    continue_on_error: bool

    # 重生成控制（阶段三启用；阶段一/二固定 False/0，行为与现状一致）
    allow_regenerate: bool        # 默认 False；True 时闸门拦截可回 generate_node
    max_regenerate_rounds: int    # 上限，默认 2，防死循环
    regenerate_count: int         # 已重生成轮数，由 gate_node 维护

    # 运行结果
    results: dict[str, Any]       # 各阶段结果，key=阶段名（collect/analysis/generate/gate/publish）
    errors: dict[str, str]        # 各阶段失败信息，key=阶段名
    current_stage: str | None     # 正在执行的阶段名
    failed: bool                  # 任一阶段失败置 True（fail_node 维护）
    publish_blocked: bool         # 熔断置 True（publish_node 维护），统一走 END
```

`PipelineRunIn → PipelineState` 映射：

| `PipelineRunIn` 字段 | `PipelineState` 字段 | 说明 |
|----------------------|----------------------|------|
| `stages` | `stages` + `steps` | `steps` 由 `_expand_pipeline_steps` 展开 |
| `limit` / `top_n` / `platforms` / `min_match_score` / `generate_cover` / `continue_on_error` | 同名字段 | 原样透传 |
| `remark` | 不进图 | 仅用于任务快照展示 |
| （无） | `allow_regenerate` / `max_regenerate_rounds` | **阶段三新增可选入参**，默认 `False` / `2`，向后兼容 |

### 3.2 节点、边与路由规则

**主链拓扑（固定构建一次，所有运行共享）**：

```
START
  │
  ▼
collect_node ──► analyze_node ──► generate_node ──► gate_node ──► publish_node ──► END
```
（每个阶段节点异常统一走 fail_node，见下表；gate→generate 为唯一反向边）

**路由决策集中在条件边，全量列表**：

| 起点 | 条件 | 终点 |
|------|------|------|
| 任意阶段节点 | 节点内异常被 `safe_node` 包装器捕获并写入 `errors`（LangGraph 不会自动路由未捕获异常，必须由包装器拦截） | fail_node（统一失败处理） |
| `gate_node` | 全部文章通过 | `publish_node` |
| `gate_node` | 存在拦截 且 `allow_regenerate=True` 且 `regenerate_count < max_regenerate_rounds` | `generate_node` |
| `gate_node` | 存在拦截 且（不允许重生成 或 已达上限） | `publish_node`（只发布 passed，行为与现状兼容） |
| fail_node | `continue_on_error=False` | END |
| fail_node | `continue_on_error=True` | 主链下一节点 |
| `publish_node` | 熔断（`publish_blocked=True`），或正常/部分完成 | END |

**阶段子集（`steps`）的跳过约定**——两选一，本文推荐 A：

- **方案 A（推荐）**：图拓扑固定为上面 5 节点线性链；每个节点开头调用 `ensure_stage(state, "collect")`，若该阶段不在 `state["steps"]` 则直接返回空结果占位（no-op 跳过）。优点：拓扑稳定、检查点可恢复、调度与手动共用同一张图；"continue_on_error 继续下一阶段"由线性链 + no-op 自然实现，无需动态路由。
- 方案 B：构建时按 `steps` 动态连线（仅连选中节点）。缺点：每次运行图结构不同，检查点恢复与测试成本高，不建议。

**节点职责**：

- 普通节点 `collect_node` / `analyze_node` / `generate_node` / `publish_node`：内部调用对应 Service；只读写 `state`，不接触 HTTP 上下文与 `_PIPELINE_JOBS`。
- 条件节点 `gate_node`：
  - 结果写入 `results["gate"] = {"blocked": [...], "passed": [...], "passed_count": n}`；
  - **默认（`allow_regenerate=False`，阶段一/二）行为与现状完全一致**：拦截只标记 `blocked`，不中断管线，随后进入 `publish_node` 发布 `passed` 文章；
  - 仅当"有拦截 且 允许重生成 且 `regenerate_count < max_regenerate_rounds`"时自增 `regenerate_count`，条件边回 `generate_node`；
  - `generate_node` 重生成时只针对 `results["gate"]["blocked"]` 中的文章重跑，其余保留；同一篇文章连续被拦截达到上限后标记 `blocked` 不再重试（防抖动，与全局轮数上限双保险），随后仍发布 `passed` 文章。
- 统一失败节点 `fail_node`：服务于"节点异常"路径（非 gate 拦截）。节点一律经 `safe_node` 包装：异常被捕获并写入 `errors` 与 `task_run(stage=state["current_stage"], status="failed")`、置 `failed=True`；`after_fail` 条件边按 `continue_on_error` 分叉——False → END（job 终态 `failed`）；True → 线性链下一节点（后续节点对空输入幂等跳过），结尾 job 仍以 `completed` 收尾（与现状 `_run_pipeline_job` 的 try/except 语义一致）。
- 熔断：`publish_node` 先查 `circuit.ensure_publish_allowed`；熔断则写 `publish_blocked=True` + `task_run(status="blocked")`，随后统一走 END（与现状一致）。

（现状 `api.py:192` 已有锁）

### 3.3 检查点（Checkpointer）

- 本地/单机开发：`MemorySaver`（线程内，仅演示用）。
- 落盘/生产：`langgraph-checkpoint-sqlite` 的 `SqliteSaver`（注意类名，不是 `SQLiteSaver`），自带线程锁、单文件零配置；检查点表为 langgraph 自建（`checkpoint` / `checkpoint_blobs`），**不新增业务表**，`scripts/validate_schema.py` 只校验业务表，互不冲突。
- 不引入自定义 SQLAlchemy saver（维护成本高），留作后续扩展。
- 对接现有任务机制：worker 线程 `graph.invoke(input_state, config={"configurable": {"thread_id": job_id}})`；进程重启后用 `graph.invoke(None, config)` 按 `thread_id` 恢复未完成管线；前端轮询 `/pipeline/status/{job_id}` 逻辑不变。
- 线程安全：`MemorySaver` 非线程安全；scheduler（每小时全图）与手动 `/pipeline/run` 可能并发，**生产必须用 `SqliteSaver`**，且每个 job 使用唯一 `job_id` 作 `thread_id`，同一线程不并发写。

### 3.4 可选：人工审批发布

gate 通过后不直接发布，编译时指定 `graph.compile(checkpointer=..., interrupt_before=["publish_node"])`（LangGraph ≥ 0.2 支持 `interrupt`/`Command`），等用户在 `PipelineView` 点"确认发布"后以 `graph.invoke(Command(resume="approve"), config)` 恢复。本期可选做，默认不加，避免改变现有"自动发布"行为；`PipelineRunIn` 预留 `require_approval: bool = False` 字段即可，前端仅在开启时显示按钮。

---

## 4. 目录结构（目标）

```
hotpress/
  api.py                  # 只做 app 装配：CORS、异常处理器、挂载 routers
  schemas.py              # Pydantic 请求/响应 DTO（从 api.py 的 BaseModel 移出）
  models.py               # SQLAlchemy 表定义（不变）
  db.py                   # 建表/迁移/种子数据（不变）
  config.py  auth.py  errors.py
  controllers/
    auth.py               # login
    dashboard.py          # /dashboard/summary、/activity/dates
    materials.py          # materials CRUD
    topics.py             # topics CRUD、feedback
    articles.py           # articles CRUD/detail
    publishes.py          # publishes 列表
    tasks.py              # tasks 列表
    pipeline.py           # run/status/active/platforms（resume 仅阶段三可选启用）
    wechat.py             # config/test
    profile.py            # profile
  services/               # 管线类做业务；管理类做薄转发（组合 Repo，不放业务规则）
    pipeline_service.py   # 图装配 + invoke + 快照刷新回调（唯一入口）
    collect_service.py    # 采集（pipeline.run_once 迁入）
    analysis_service.py   # 分析（analysis.py 迁入）
    content_service.py    # 生成 + 闸门（content.py 迁入）
    publish_service.py    # 发布 + 熔断检查（content.publish 迁入）
    llm_service.py        # llm.py 封装；阶段四在此读 prompt_template 启用模板
    wechat_service.py     # wechat.py 封装
    image_service.py      # imagegen.py 封装
    circuit_service.py    # 熔断/告警
    dashboard_service.py  material_service.py  topic_service.py
    article_service.py    task_service.py  profile_service.py  # 管理类薄 Service
  graph/
    state.py              # PipelineState
    nodes.py              # 5 个阶段节点 + fail_node（含 ensure_stage no-op 跳过）
    edges.py              # after_stage（各阶段异常判定→fail_node）/ after_gate（重生成分叉）/ after_fail（continue_on_error 分叉）
    pipeline_graph.py     # build_graph(...) 单点构建，锁定 langgraph 版本
    checkpointer.py       # saver 工厂（sqlite/memory）
  repositories/
    base.py               # 统一 engine/session 生命周期
    source_repo.py  topic_repo.py  article_repo.py  publish_repo.py
    task_repo.py  config_repo.py  profile_repo.py  topic_taxonomy_repo.py
    prompt_repo.py  sensitive_repo.py  circuit_repo.py  alert_repo.py
  pipeline.py             # 保留：薄适配器（run_once 等旧入口 → collect_service）
  content.py  analysis.py # 迁移后删除，或保留同样式薄适配器（scheduler/tests 兼容）
  scheduler.py            # 改为调用 pipeline_service 全图入口（cron 不变）
tests/
  ...                     # 现有用例保留，新增 graph 用例
```

`api.py` 从 27KB 拆成 10 个约 2-4KB 的 controller 文件；每个 controller 只做"校验→调 Service→返回"。拆分后保证 `from hotpress.api import app` 与既有测试 import 路径不破坏（兼容入口保留）。

---

## 5. 依赖变更

`requirements.txt` 新增（实施前先做 pip 依赖预检，装完立即跑现有 51 个单测）：

| 包 | 用途 | 备注 |
|----|------|------|
| `langgraph` | StateGraph / 检查点 / interrupt | 锁定版本（如 `>=0.2,<0.4`），API 收敛在 `graph/pipeline_graph.py` 单点 |
| `langgraph-checkpoint-sqlite` | `SqliteSaver` 落盘检查点 | 生产/并发场景必用；自带线程锁 |

注意事项：
- 预检重点：与现有 `pydantic` / `sqlalchemy` 版本兼容；`install` 后跑 `python -m unittest discover -s tests -v`。
- 若与现有依赖冲突，锁定兼容版本并记录到 `hotpress/README.md`。
- 检查点不依赖 MySQL；`SqliteSaver` 使用独立文件（如 `data/graph_checkpoints.sqlite`），与 `hotpress.db` 分离。

---

## 6. 迁移步骤（四阶段，每阶段独立可验证）

### 阶段一：MVC 分层（行为 100% 不变）

1. 新增 `schemas.py`，把 `api.py` 里的 `LoginIn/ProfileIn/FeedbackIn/WechatConfigIn/PipelineRunIn` 等 BaseModel 迁入。
2. 新增 `repositories/base.py` + 各 repo：把 `api.py`/`content.py`/`analysis.py`/`pipeline.py` 里的裸 SQL（select/insert/update/delete）下沉。
3. 新增 `services/*`：先做"搬移不改逻辑"——把阶段函数收进 Service，逻辑原样；管理类 Controller 配薄 Service。
4. 拆分 `api.py` → `controllers/*`，按 2.2 表一一对应，签名与响应保持逐字节一致。
5. 验证：`python -m unittest discover -s tests -v` 全绿 + 手工跑通 5 个阶段与 6 组 API 冒烟。

> **实施记录（2026-09-16，阶段一已完成）**
>
> - 已落地：`schemas.py`（5 个 DTO）；`repositories/base.py`（`get_engine()` 懒加载单例 + `fetch_all` + `count_table`）
>   与 7 个 Repository（source / topic / article / publish / task / profile / topic_taxonomy）；
>   `services/` 10 个 Service（管线机制原样搬入 `pipeline_service.py`）；`controllers/` 10 个 Router；
>   `api.py` 收敛为装配层（CORS + 3 个异常处理器 + 挂载 routers + 兼容导出 `app` / `engine` / `_expand_pipeline_steps`）。
> - 验证：`python -m unittest discover -s tests -t . -v` 51/51 通过；`python scripts/validate_schema.py` 13 张业务表通过；
>   隔离库路由冒烟 42 项状态码全部符合预期。
> - 顺带修复：原 `api.py:381` 在 `run_pipeline` 中引用了未定义的裸变量 `remark`，导致 `POST /pipeline/run` 必然 `NameError`→500；
>   现改为 `body.remark`，接口恢复可用（响应新增字段为只读回显，前端契约不变）。
> - 新增 `scripts/check_layering.py`：机器校验分层纪律（Controller 无 SQL / Repository 无 HTTP / Service 无 FastAPI），当前通过。
> - 追加增量（同日）：`pipeline.py` / `wechat.py` / `circuit.py` 的裸 SQL 已下沉到
>   `repositories/{config,circuit,source,task}_repo.py`；新增 `services/` 全套阶段入口
>   （collect / analysis / content / circuit / llm / image），`pipeline_service` 的 runner 改走 Service。
>   适配器保留 `create_engine` / `COLLECTORS` / `_serialize` / `upsert` 与 `hotpress.content.{llm,wechat,imagegen}`
>   属性，既有的 `patch("hotpress.pipeline.create_engine")` 等测试注入点全部继续有效。
> - 阶段一剩余项：`content.py` / `analysis.py` 的约 20 处 SQL（与业务循环紧耦合）按文档节奏
>   在阶段四"清理与薄化"时一并下沉，避免本批一次性大爆炸。
> - 已知偏差：Repository 为保持响应逐字节一致，沿用 `fastapi.encoders.jsonable_encoder` 做序列化
>   （纯 JSON 工具、不触达 HTTP 上下文）；Service 层零 `fastapi` 依赖，符合分层纪律。
### 阶段二：接入 LangGraph 图（调度换引擎，行为不变）

1. 新增 `graph/state.py`、`graph/nodes.py`、`graph/edges.py`、`graph/pipeline_graph.py`、`graph/checkpointer.py`。
2. 节点内部复用阶段一的 Service；先线性边、`allow_regenerate=False`、`MemorySaver`，无循环。
3. `_run_pipeline_job` 改为 `pipeline_service.invoke(...)`（内部 `graph.invoke` + 节点结束回调刷新快照）；`_PIPELINE_JOBS` 快照仍由回调更新，保证前端轮询契约不变；写回持 `_PIPELINE_LOCK`。
4. `scheduler.py` 的 5 个 cron job 改为调用全图入口的"单阶段子集"（steps 只含对应阶段）或全图（cron 时间不变）。
5. 验证：`unittest` + `python scripts/validate_schema.py` + 手动 `/pipeline/run` 观察 `TasksView` 状态流转正常。

> **实施记录（2026-09-16，阶段二已完成）**
>
> - 已落地：`graph/` 五模块（state / stages / events / checkpointer / nodes / edges / pipeline_graph）+
>   `tests/test_graph.py` 7 用例；`pipeline_service._run_pipeline_job` 切到
>   `_get_graph().invoke(state, {"configurable": {"thread_id": job_id}})`，快照仍由 `_on_graph_event` 回调持
>   `_PIPELINE_LOCK` 更新，前端轮询契约与 `remark` 回显不变；`allow_regenerate=False` 时行为与现状一致。
> - 关键修复：
>   - `gate_node` 只能保留唯一条件边（`route_after_gate`）——与主链推进边并存会让 LangGraph 同一超步并行分支
>     （`publish` 被重复执行、`current_stage` LastValue 通道冲突报 `InvalidUpdateError`）。
>   - `regenerate_count` 由 `generate_node` 在 gate 拦截回绕（`current_stage=="gate"` 且 `allow_regenerate`）时递增，
>     `route_after_gate` 据此判上限，杜绝计数不增引发的死循环；`route_after_gate` 对闸门自身失败按
>     `errors["gate"]` 导向 `fail_node`，不误伤「前序失败 + `continue_on_error=True`」的续跑路径。
>   - `fail_node` 不再重复写 `current_stage`（失败阶段已由 `_failure` 写入）。
>   - 顺带修复现状 bug：旧 `_run_pipeline_job` 在 `continue_on_error=True` 时引用未定义 `result` 抛 NameError
>     （worker 线程静默死亡）；图实现按文档语义「错误 → 下一阶段继续 → 末尾 completed」。
>   - 测试隔离：graph 用例必须 mock 采集/分析等阶段服务，否则会真实请求 v2ex 等外网（30s×3 重试造成“挂起”假象）。
> - 验证：`python -m unittest discover -s tests -t . -u` 58/58 通过（51 旧 + 7 新）；`scripts/check_layering.py` 通过；
>   隔离库 + mock 阶段服务的管线冒烟 5 项全过（全流程 / steps 子集仅 analysis / `continue_on_error` 两种取值 /
>   HTTP `/pipeline/run` + `/pipeline/status/{job_id}` 的 remark 回显与 progress=100）。
> - 未动：`scheduler.py` 5 个 cron job 保持旧入口，cron 时间与行为不变（验收标准 6）；切全图入口留待
>   `SqliteSaver`（阶段三）落地后再统一，避免 `MemorySaver` 非线程安全下的调度与手动并发互踩。
> - 记录：`requirements.txt` 增补 `langgraph>=0.2,<0.4` 与 `langgraph-checkpoint-sqlite>=2,<3`；
>   `hotpress/README.md` 增补 `graph/*` 分层说明。
### 阶段三：启用图能力（行为增强，需人工确认）

1. 启用 `gate → generate` 条件循环：`PipelineRunIn` 新增 `allow_regenerate`（默认 False）、`max_regenerate_rounds`（默认 2）可选字段；`gate_node` 维护 `regenerate_count`，超限即停（不再重生成，保留 blocked 并继续发布 passed）；单文章连续拦截计次防抖。
2. 检查点切换 `SqliteSaver`：`thread_id=job_id`；崩溃恢复演示（kill 进程 → 重启按 `thread_id` resume）；验证 scheduler 与手动 `run` 并发不冲突。
3. （可选）`interrupt_before=["publish_node"]` + `require_approval` 字段 + 前端 `PipelineView` 加"确认发布"按钮（`Command(resume="approve")` 恢复）。
4. 验证：单测新增 `graph` 用例（见下）+ 端到端手工验证。

**阶段三 graph 用例清单（新增）**：

| 用例 | 断言 |
|------|------|
| 全流程正常 | 5 阶段依次执行，`task_run` 5 条 `trace_id` 一致 |
| steps 子集（仅 `["collect"]`） | 只跑 collect，其余节点 no-op 跳过 |
| steps 子集（仅 `["content"]` 展开） | 从 generate 开始，collect/analysis 跳过 |
| generate 失败 + `continue_on_error=True` | 后续阶段空输入幂等跳过，不报错 |
| generate 失败 + `continue_on_error=False` | 提前 END，`failed=True` |
| gate 拦截 + 允许重生成 | 回 generate 且只重生成 blocked 文章；轮数 < 上限 |
| gate 拦截 + `allow_regenerate=False` | 与现状一致：跳过拦截文章、继续发布通过文章 |
| gate 拦截 + 重生成达上限 | 发布 passed、blocked 保留不再重试（不中断管线） |
| 熔断 | `publish_blocked=True`，`task_run(status="blocked")` |
| 恢复 | 中断后 `graph.invoke(None, config)` 从断点续跑 |

> **实施记录（2026-09-16，阶段三已完成）**
>
> - 启用闸门重生成闭环：`PipelineRunIn` 新增 `allow_regenerate`（默认 False）/ `max_regenerate_rounds`（默认 2），
>   经 Controller → `start_job` → 图状态贯通；`generate_node` 回绕计数、`route_after_gate` 判上限，
>   达上限即停止重生成并继续发布 passed（blocked 保留，不中断管线）。默认 False 时行为与现状一致。
> - 检查点切 `SqliteSaver`：默认落盘 `data/graph_checkpoints.sqlite`（WAL + 线程锁），`thread_id = job_id`；
>   `MemorySaver` 退为测试/内存演示用。注意 `SqliteSaver.from_conn_string` 是上下文管理器（退出即关连接），
>   工厂改为显式 `sqlite3.connect(path, check_same_thread=False)` + `SqliteSaver(conn)`，并按路径进程内复用。
> - 新增 `pipeline_service.run_scheduled_stage(stage)`：`scheduler.py` 的 5 个 cron job 改为调用全图单阶段子集
>   （collect / analysis / generate / gate / publish），cron 时间不变；`thread_id = sched-<stage>-<uuid>`，
>   与手动 `/pipeline/run` 的 `job_id` 天然隔离，共用同一张图不冲突。
> - 新增 `resume_job(job_id)` + `POST /pipeline/resume/{job_id}`：同 `thread_id` 从检查点续跑（`invoke(None, config)`），
>   无检查点返回 404；进程重启后 `_PIPELINE_JOBS` 为空时按图终态尽力重建快照。恢复语义为「至少一次」：
>   崩溃时正在执行的节点会重跑（单测已验证 analyze 重跑后仍完整跑完）。
> - 验证：`unittest` 62/62 通过（+3 graph：collect 子集 / 重生成达上限 / SqliteSaver 崩溃续跑；+1 API：
>   `PipelineRunIn` 重生成字段默认值）；`scripts/check_layering.py` 通过；阶段三冒烟 5 项全过
>   （allow_regenerate 全链路 generate 跑 2 次并完成 / 达上限跑 3 次后仍发布 / `run_scheduled_stage('collect')` 只跑 collect /
>   未知 thread 的 resume 返回 None 且接口 404 / 默认检查点文件落盘）。
> - 已知偏差（留待阶段四）：`task_run` 的跨阶段 `trace_id` 尚未统一（各阶段 Service 内部自生成 trace_id，
>   图状态里的 `trace_id` 未下传）；单文章级「连续拦截计次」未实现，防死循环由全局轮数上限兜底。
> - 未做：`interrupt_before=["publish_node"]` 人工确认发布（阶段三可选项，待需要时再启用）。
### 阶段四：清理与文档

1. 删除/薄化 `content.py`、`analysis.py` 旧函数，迁移到 service 后清理重复入口。
2. 顺带修复 `prompt_template` 名存实亡：`llm_service` 按 `type` 读启用模板拼进 system，硬编码字符串作兜底；消除种子数据与硬编码的矛盾（"文末 AI 标识"）。
3. 更新 `hotpress/README.md`、前端接口文档，注明新架构。

> **实施记录（2026-09-16，阶段四已完成）**
>
> - 已落地：
>   - `content.py` / `analysis.py` 降为薄适配器：逻辑主体迁入 `services/content_service.py` /
>     `services/analysis_service.py`，两模块仅保留 `llm` / `wechat` / `imagegen` / `circuit` 的模块级引用与
>     `from ... import` 再导出（`tests/test_content.py`、`tests/test_analysis.py` 的 patch 锚点与 import 路径不变）。
>   - SQL 全部下沉 Repository：新增 `sensitive_word_repo` / `filter_log_repo` / `prompt_template_repo`；
>     `article_repo`（`latest_by_hot_topic` / `list_all` / `list_by_gate_status` / `list_html_rows` / `insert_article` /
>     `update_article`）、`topic_repo`（`list_by_statuses` / `get_by_id` / `update_status` / `list_source_item_ids` /
>     `find_id_by_title` / `insert_topic` / `update_title` / `list_latest` / `list_titles_since`）、
>     `source_repo`（`list_by_ids` / `list_all` / `update_analysis_result`）、`publish_repo`
>     （`latest_by_article` / `insert_publish_record` / `update_publish_record`）、
>     `profile_repo.active_profile_row`、`topic_taxonomy_repo.list_rows`。`content.py` / `analysis.py` 内已无裸 SQL。
>   - `prompt_template` 名存实亡已修复：`services/llm_service.py` 引入 `load_article_templates(conn)`，
>     生成阶段读取启用模板（`type ∈ {style, column}`，按 id 升序）追加进文章 system 提示词；
>     `llm.generate_article(..., extra_system=...)` 只负责拼接，模板缺失/读表异常时回落到硬编码基础提示词。
>     同时消除种子数据与硬编码的矛盾：删去基础提示词中原有的「不要标注由 AI 生成」，改由启用模板决定
>     （种子 `style` 模板即含「文末强制附加AI生成标识」），二者不再互相打架。
>   - 跨阶段 `trace_id` 统一：`run_analysis` / `run_generation` / `run_gate` / `run_publish` /
>     `repair_placeholder_articles` / `collect_service.run_once` 均新增可选 `trace_id`（缺省仍自生成 `uuid4().hex`，
>     保持独立调用兼容）；`graph/nodes.py` 五节点把 `state["trace_id"]`（`_make_state` 里等于 `job_id`）下传。
> - 设计权衡（记录偏差）：模板装载本应走 `llm_service`，但 `tests/test_content.py` 以
>   `hotpress.content.llm.generate_article` 为 patch 锚点，锁定了生成路径必须调用 `hotpress.llm` 模块属性；
>   故 `llm_service` 提供模板装载入口，`content_service` 读取模板后仍调用 `llm.generate_article`。
>   `hotpress.content.llm` 与 `hotpress.llm` 是同一模块对象，patch 语义与旧实现逐字节一致。
> - 验证：`unittest` 62/62 通过；`scripts/check_layering.py` 通过；`scripts/validate_schema.py` 通过（13 张表）；
>   `content.py` / `analysis.py` 内已无引擎创建与裸 SQL 语句。
>   阶段四冒烟 2 组全过：① 状态-失败 6 项（四阶段 trace_id 落 `task_run`、模板注入 style+column 且排除 score、
>   `generate_node` 下传 `state.trace_id`）；② 整图端到端 7 项（真实 Service 链路，`task_run` 五个阶段的
>   `trace_id` 全等于 `job_id`）。
> - 已知偏差（承阶段三，未在本期做）：单文章级「连续拦截计次」仍由全局轮数上限兜底；
>   `interrupt_before=["publish_node"]` 人工确认发布未启用（可选项）。

---

## 7. 兼容性与风险

| 风险 | 对策 |
|------|------|
| 拆 `api.py` 引入回归 | 阶段一保持响应逐字节一致；现有 51 个测试用例（含 `test_management.py`、鉴权/API 用例）锁住行为 |
| 每阶段函数都自己建 engine，Pool 混乱 | Repository 层统一连接生命周期，一次 `engine` 注入（`base.py`） |
| LangGraph 异步/同步混用（后台线程 + FastAPI async） | 节点一律用同步函数（`graph.invoke`），避免 `asyncio` 混用 |
| 循环重生成导致死循环 | `max_regenerate_rounds` 进 state，条件边计数超限即停；单文章连续拦截计次 |
| gate 拦截语义与现状偏差（重生成分支回绕） | 默认 `allow_regenerate=False` 保持现状兼容（拦截只标记、继续发布 passed）；重生成仅显式启用 |
| `steps` 子集 / `continue_on_error` 的"下一阶段"歧义 | 固定线性拓扑 + 节点内 `ensure_stage` no-op 跳过，语义单一明确 |
| 快照更新耦合 `_PIPELINE_JOBS` | 节点不写全局变量；worker 线程回调从 `task_run` 重建快照，持 `_PIPELINE_LOCK` |
| `MemorySaver` 非线程安全（调度 + 手动并发） | 生产/落盘用 `SqliteSaver`；`job_id` 唯一作 `thread_id`；演示才用 `MemorySaver` |
| langgraph API 变动（节点/条件边/checkpoint 签名） | 锁定版本；图构建收敛在 `pipeline_graph.py` 单点，便于升级隔离 |
| 检查点表与 `validate_schema.py` 冲突 | 直接用 langgraph 自带表，不新增业务表，DDL 校验不受影响 |
| 依赖兼容（langgraph 与现有 pydantic/sqlalchemy 版本） | 实施前 pip 预检，装包即跑现有单测；冲突则锁定版本并记录 |
| 前端契约漂移 | 响应字段不重命名；新增字段只增不改（`allow_regenerate` / `require_approval` 此类） |
| 恢复语义复杂 | 本期恢复仅支持"同一 `thread_id` 续跑未完成管线"，不承诺跨版本恢复 |

---

## 8. 验收标准

1. 现有 unittest 全绿，`validate_schema.py` 通过（业务表结构不变）。
2. 前端 11 个页面在改造前后行为一致（无视觉/交互/轮询回归）。
3. `/pipeline/run` 状态流转正确：全流程、steps 子集、失败 + `continue_on_error` 两种取值、闸门拦截重生成至上限、熔断跳过。
4. `task_run` 全链路 `trace_id` 记录完整；检查点可恢复（kill 进程 → 重启 resume）。
5. 分层纪律可机器校验（import 检查脚本）：Controller 无业务 SQL；Repository 无 HTTP 依赖；Service 无 FastAPI 依赖（可分测）。
6. scheduler cron 行为不变；调度触发的全图与手动 `/pipeline/run` 并发运行无 `thread_id` 冲突。
7. `from hotpress.api import app` 与既有测试 import 路径不破坏；`_PIPELINE_JOBS` 快照与前端轮询契约逐字节兼容。

---

## 9. 本期不做

- 不重写微信/采集/生图等外部适配器（仅挪位置）。
- 不改数据库表结构（检查点走 langgraph 自带表，不新增业务表）。
- 不做多租户/分布式执行（LangGraph 生产级并行与分布式检查点留给后续）。
- 不引入 ORM 对象化（保持 SQLAlchemy Core Table 风格，与现有一致）。
- 不引入自定义 SQLAlchemy checkpointer（本期统一用 `SqliteSaver`）。

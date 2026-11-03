# HotPress 素材采集模块

定时从 GitHub / V2EX / B 站 / 知乎采集热点，标准化入库 `source_item`。

## 运行

```powershell
# 立即执行一轮采集（四平台并行）
python -m hotpress

# 以每小时 cron 后台调度运行
python -m hotpress.scheduler
```

## 配置

复制 `.env.example` 为 `.env` 后按需修改，或直接设环境变量：

| 变量 | 默认 | 说明 |
|------|------|------|
| DB_URL | sqlite:///hotpress.db | 生产改 `mysql+pymysql://user:pwd@host:3306/hotpress` |
| COLLECT_CRON | `0 * * * *` | 每小时整点 |
| DEFAULT_LIMIT | 20 | 单平台采集条数 |
| MIN_INTERVAL_SEC | 60 | 非官方接口最小请求间隔 |
| RETRIES | 2 | Scrapy 重试次数（不含首次请求） |
| COLLECTOR_CRAWL_TIMEOUT | 300 | 单个平台 Scrapy 子进程总超时（秒） |
| MAX_CONSECUTIVE_FAILURES | 3 | 连续失败阈值（触发暂停该平台） |
| COLLECTOR_PROXY | 空 | 采集请求代理，例如 `http://127.0.0.1:7890` |
| V2EX_API_URL | 官方 hot.json | V2EX 接口地址或可访问镜像 |
| GITHUB_TOKEN | 空 | 提高 GitHub API 额度 |
| PLATFORMS | github,v2ex,bilibili,zhihu | 启用平台 |

## 结构

- `collectors/base.py` — 采集器适配层：把平台调用委托给 Scrapy 运行器
- `collectors/spiders.py` — 四个 Scrapy Spider，负责拉取平台原始 JSON
- `collectors/runner.py` — 独立子进程运行 Spider，隔离 Twisted reactor 并回传 JSON Lines
- `collectors/scrapy_settings.py` — Scrapy 超时、重试、并发、限速与代理配置
- `collectors/{github,v2ex,bilibili,zhihu}.py` — 各平台采集器入口（`COLLECTORS` 映射）
- `normalize.py` — 平台原始字段 → `source_item` 标准化
- `pipeline.py` — 采集协调器（薄适配器）：逻辑在 `services/collect_service.py`（并行采集 → 标准化 → upsert 入库 → 写 task_run）
- `scheduler.py` — APScheduler 定时调度
- `models.py` — 表定义

采集层使用 Scrapy 2.11+。每个平台在独立子进程中运行一个 Spider，避免 Twisted reactor
与 FastAPI/线程池冲突；单平台失败不会影响其他平台。重试由 Scrapy `RetryMiddleware`
处理，非官方接口通过 `DOWNLOAD_DELAY=MIN_INTERVAL_SEC` 限速。

### 分层（MVC）

- `api.py` — 应用装配层：CORS、异常处理器、挂载 routers，并兼容导出 `app` / `engine` / `_expand_pipeline_steps`
- `controllers/*` — 薄路由：参数校验 → 鉴权 → 调 Service → 返回，不写 SQL
- `services/*` — 业务层：管线编排（`pipeline_service.py`）+ 阶段入口（collect / analysis / content / circuit / llm / image）+ 管理类薄 Service（dashboard / material / topic / article / publish / task / profile / wechat）；`content_service.py` / `analysis_service.py` 已承载生成/闸门/发布与热点分析逻辑（`content.py` / `analysis.py` 降为薄适配器，仅保留兼容导出与 patch 锚点）
- `graph/*` — LangGraph 状态图：`state.py`（PipelineState）+ `nodes.py`（五阶段节点 + fail_node）+ `edges.py`（失败 / 闸门重生成 / 续跑路由）+ `pipeline_graph.py`（一次性构建，job_id 作 thread_id）+ `checkpointer.py`（默认 SqliteSaver 落盘 WAL / MemorySaver 内存演示）；`pipeline_service` 另提供 `run_scheduled_stage`（cron 单阶段子图）与 `resume_job`（同 thread_id 续跑）
- `repositories/*` — 数据访问层：`base.py` 统一 engine（`get_engine()` 懒加载单例）与通用分页查询，SQL 收敛于此（含阶段四新增的 `prompt_template_repo` / `sensitive_word_repo` / `filter_log_repo`）
- `schemas.py` — Pydantic 请求 DTO（`LoginIn` / `ProfileIn` / `FeedbackIn` / `WechatConfigIn` / `PipelineRunIn`）

## 去重与熔断

- 唯一键 `(platform, origin_id, collection_date)`，同一素材每天保留一条快照；
  同一天重复采集只更新当天记录，热度指标覆盖更新。
- 单平台连续失败 ≥3 次自动暂停，计数与暂停标记持久化在 `platform_config.extra`，后续轮直接跳过该平台；
  采集成功后计数自动清零；恢复需人工调用 `hotpress.pipeline.reset_platform_pause("<platform>")`，
  或接口 `GET /pipeline/platforms` 查看状态、`POST /pipeline/platforms/{platform}/resume` 恢复。

## 数据库初始化

```powershell
python -m hotpress.db
```

会创建 13 张业务表并写入默认平台配置、定位画像、主题分类、提示词模板和敏感词。

## 业务管线

```powershell
# 立即执行热点分析与筛选（规则版）
python -m hotpress.analysis

# 立即执行生成 → 闸门 → 发布骨架
python -m hotpress.content

# 启动完整定时调度
python -m hotpress.scheduler
```

调度时间：采集每小时；分析 05:00；生成 05:10；闸门 05:20；发布 08:00。

## API

```powershell
uvicorn hotpress.api:app --reload
```

接口契约见 `docs/frontend-api.md`。前端在 `web/`，开发时用 Vite 代理到 `http://localhost:8000`。

## 登录

默认账号 `admin` / `admin123`，生产环境务必通过环境变量修改 `AUTH_USERNAME`、`AUTH_PASSWORD`、`JWT_SECRET`。

## LLM 配置

未配置 `LLM_API_KEY` 时，分析、配置生成和文章生成会降级为规则/占位实现。生产配置：

```env
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=your_key
LLM_MODEL=gpt-4o-mini
LLM_TIMEOUT=60.0
```

文章生成的 system 提示词由「硬编码基础提示词 + `prompt_template` 表启用模板」拼成：
`services/llm_service.py` 读取 `type ∈ {style, column}` 且 `enabled=1` 的模板（按 id 升序）追加进 system；
模板缺失或读表失败时仅用硬编码基础提示词兜底，生成不受影响。种子数据自带「默认技术号文风」（style）与
「本周 GitHub 热榜盘点」（column）两条启用模板，可在 `prompt_template` 表按需增删改。

## AI 封面

发布文章时可按标题生成独立封面图。未配置独立图像密钥时，会复用
`LLM_BASE_URL` 和 `LLM_API_KEY`：

```env
IMAGE_BASE_URL=
IMAGE_API_KEY=
IMAGE_MODEL=Kwai-Kolors/Kolors
IMAGE_SIZE=1024x1024
IMAGE_TIMEOUT=120.0
IMAGE_OUTPUT_DIR=output/imagegen/covers
```

封面会裁剪为微信封面比例 `900x383`。生图失败时自动回退到系统默认封面。

## 微信发布

未配置 `WECHAT_APP_ID` / `WECHAT_APP_SECRET` 时，发布记录保持 `pending`，便于本地调试。生产配置：

```env
WECHAT_APP_ID=your_app_id
WECHAT_APP_SECRET=your_app_secret
WECHAT_PUBLISH_MODE=draft  # draft=草稿箱；group=群发（需认证账号）
```

公众号调用 `access_token` 前，必须将服务器公网出口 IP 添加到
“微信公众平台 -> 设置与开发 -> 基本配置 -> IP 白名单”。
如果返回 `errcode 40164`，错误提示会直接给出需要加入白名单的 IP。

## 熔断与告警

- 发布阶段会检查 `publish` 熔断状态，熔断开启时跳过发布并写失败任务记录。
- 自动熔断条件：今日闸门拦截率 > 50%，或连续 2 次发布失败。
- 告警渠道：Server酱 `SERVERCHAN_SEND_KEY` 或企业微信机器人 `WECOM_WEBHOOK`；未配置时仅写 `alert_log`。
- 恢复必须人工调用 `hotpress.circuit.recover("publish")`，不会自动恢复。

## 分析去重

- 180 天内历史选题与当前素材标题相似度 ≥ 0.85 时，硬过滤。
- 同一轮内跨平台标题相似度 ≥ 0.85 时，仅保留热度最高的一条。
- 淘汰原因写入 `filter_log`。

## MySQL 8 校验

未安装 MySQL 时，可先做 DDL 编译校验：

```powershell
python scripts/validate_schema.py
```

该脚本会确认 13 张业务表均能由 SQLAlchemy 模型编译为 MySQL 8 DDL。

## 测试

```powershell
python -m unittest discover -s tests -v
```

覆盖数据库初始化、分析去重、API 鉴权等基础链路。

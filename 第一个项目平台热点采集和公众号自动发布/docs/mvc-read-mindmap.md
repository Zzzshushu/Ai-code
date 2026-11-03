# HotPress MVC 代码阅读思维导图（Controller → Service → Repository → 适配/数据层）

## 📖 阅读说明
- 阅读路径：从 Controller 入口出发，沿函数调用逐层跳转（Controller → Service → Repository/SQL → 表），函数还会调用其他函数，继续向下钻取
- 文件引用格式：`路径:行号`（函数定义行），可在编辑器中直接点击跳转
- 建议从 `hotpress/controllers/pipeline.py` 入手：它打通了整条业务主线
- 配套交互版：`docs/mvc-read-mindmap.html`（浏览器打开，可展开/折叠）

## 🏗️ 0. 总览（MVC 分层）
- View：`web/src/views/*`（Vue 前端，后端只出 JSON；`web/src/api/endpoints.ts` 定义接口）
- Controller：`hotpress/controllers/*`（10 个薄路由：只做校验+鉴权+调 Service+返回）
- Service：`hotpress/services/*`（业务逻辑，17 个文件）
- 编排层：`hotpress/graph/*`（LangGraph 状态图，5 阶段主链）
- Repository：`hotpress/repositories/*`（SQL 全部收敛于此，13 个文件）
- Model：`hotpress/models.py`（SQLAlchemy Table）+ `hotpress/schemas.py`（Pydantic DTO）
- 外部适配：`collectors/*`、`llm.py`、`wechat.py`、`imagegen.py`、`circuit.py`
- 核心数据流：`source_item`（素材）→ `hot_topic`（选题）→ `article`（文章）→ `publish_record`（发布）→ 微信草稿箱

## 🔌 1. 应用装配（hotpress/api.py）
- `app = FastAPI(title="HotPress API")`（api.py:15）
- CORS 白名单 `localhost:5173`（api.py:20）
- 异常处理：`RequestValidationError`→中文提示（api.py:31）、`ServiceError`→400/404（api.py:76）、`Exception`→500（api.py:82）
- `CONTROLLERS` 元组逐个 `app.include_router`（api.py:103,118）：auth、wechat、pipeline、dashboard、materials、topics、articles、publishes、tasks、profile
- 启动时 `metadata.create_all` + `migrate_schema`（api.py:25-26,114）
- 兼容导出 `_expand_pipeline_steps`（api.py:32）
- 其他入口：`__main__.py`（python -m hotpress → 立即采集一轮）；`scheduler.py`（定时调度）

## 🎛️ 2. Controller 层（阅读起点，逐路由点击跳转）

### 2.1 auth（controllers/auth.py）
- `POST /auth/login`（auth.py:11）→ `auth.verify_credentials`（auth.py:14，secrets.compare_digest 比对单管理员账号）→ `create_access_token`（auth.py:21，JWT HS256，sub+exp）
- 所有写接口依赖 `get_current_user`（auth.py:29，HTTPBearer 解析 + jwt.decode）

### 2.2 pipeline（controllers/pipeline.py，核心入口）
- `POST /pipeline/run`（pipeline.py:13）→ `_expand_pipeline_steps`（阶段展开，content→generate/gate/publish）→ `pipeline_service.start_job`（pipeline_service.py:206）→ 后台 daemon 线程 `_run_pipeline_job`（pipeline_service.py:159）→ `_get_graph().invoke(state, thread_id=job_id)` 驱动 LangGraph
- `GET /pipeline/status/{job_id}`（pipeline.py:36）→ `pipeline_service.get_job`（pipeline_service.py:382，读 `_PIPELINE_JOBS` 快照，404 兜底）
- `GET /pipeline/active`（pipeline.py:44）→ `get_active_job`（pipeline_service.py:391）
- `POST /pipeline/resume/{job_id}`（pipeline.py:49）→ `resume_job`（pipeline_service.py:307，`graph.invoke(None, thread_id)` 从 SqliteSaver 检查点续跑；EmptyInputError→404；final state→重建快照）
- `GET /pipeline/platforms`（pipeline.py:58）→ `list_platform_states`（pipeline_service.py:401）→ `collect_service.get_platform_states`（读 platform_config.extra 的连续失败/暂停状态）
- `POST /pipeline/platforms/{platform}/resume`（pipeline.py:64）→ `resume_platform`（pipeline_service.py:406）→ `collect_service.reset_platform_pause`（清零失败计数）

### 2.3 dashboard（controllers/dashboard.py）
- `GET /dashboard/summary`（dashboard.py:11）→ `dashboard_service.summary` → `source_repo.dashboard_summary`（source_repo.py:66，6 项统计）
- `GET /activity/dates`（dashboard.py:16）→ `activity_dates`（source_repo.py:89，按自然日聚合素材/文章量）

### 2.4 materials（controllers/materials.py）
- `GET /materials`（materials.py:13）→ `material_service.list_materials` → `source_repo.list_materials`（source_repo.py:118，分页+按日重排 daily_id）
- `DELETE /materials/all`、`DELETE /materials/{id}` → `material_service.delete_all/delete` → `management_service` → `management.delete_material/delete_all_materials`（级联清理 hot_topic.source_item_ids + filter_log）

### 2.5 topics（controllers/topics.py）
- `GET /topics`（topics.py:12）→ `topic_service.list_topics`（先 `reconcile_generated_topics` 校正残留状态）→ `topic_repo.list_topics`（topic_repo.py:8，附带最新 article_id）
- `DELETE /topics/all`、`DELETE /topics/{id}` → `topic_service.delete_all/delete` → `management.delete_topic/delete_all_topics`（级联删 publish_record+article）
- `GET /taxonomy`（topics.py:32）→ `topic_service.taxonomy` → `topic_taxonomy_repo.list_taxonomy`（topic_taxonomy_repo.py:9）
- `POST /topics/{id}/feedback`（topics.py:37）→ `topic_service.feedback`（topic_service.py:24，状态流转：collect→selected / dislike→rejected / reset→candidate）→ `topic_repo.update_topic_feedback`（topic_repo.py:40）

### 2.6 articles（controllers/articles.py）
- `GET /articles`（articles.py:13）→ `article_service.list_articles` → `article_repo.list_articles`（article_repo.py:17）
- `GET /articles/{id}`（articles.py:29）→ `article_service.get_article` → `article_repo.get_article`（article_repo.py:36；不存在抛 NotFoundError→404）
- `DELETE /articles/all`、`DELETE /articles/{id}` → `management.delete_all_articles/delete_article`（删 publish_record+article，选题回退 candidate）

### 2.7 publishes（controllers/publishes.py）
- `GET /publishes`（publishes.py:11）→ `publish_service.list_publishes` → `publish_repo.list_publishes`（publish_repo.py:8）

### 2.8 tasks（controllers/tasks.py）
- `GET /tasks`（tasks.py:11）→ `task_service.list_tasks` → `task_repo.list_tasks`（task_repo.py:8，stage/status 过滤）

### 2.9 profile（controllers/profile.py）
- `GET /profile` → `profile_service.get_profile` → `profile_repo.get_active_profile`（profile_repo.py:18，无记录返回 DEFAULT_PROFILE）
- `PUT /profile` → `update_profile`（profile_service.py:37，保存为新版本 version+1）→ `profile_repo.insert_profile`（profile_repo.py:40）
- `POST /profile/ai-suggest` → `suggest_profile`（profile_service.py:46）→ `llm.suggest_profile`（llm.py:91，LLM 生成定位建议，降级规则）
- `GET /profile/versions` → `list_versions`（profile_repo.py:49）
- `POST /profile/{version}/rollback` → `rollback`（profile_service.py:62，用历史版本内容生成新版本；不存在→404）

### 2.10 wechat（controllers/wechat.py）
- `GET /wechat/config` → `wechat_service.get_status` → `wechat.get_status`（wechat.py:103）
- `PUT /wechat/config` → `save_config`（wechat.py:114，凭证写入 platform_config.credential，失效 token 缓存）
- `POST /wechat/test` → `test_connection`（wechat.py:279，真实调 token 接口验证）

## 🧠 3. 管线编排核心（LangGraph 状态图）

### 3.1 pipeline_service（编排层，pipeline_service.py）
- `_expand_pipeline_steps`（:38）：用户 stages 展开为固定步骤序列（content→generate/gate/publish）
- `_make_state`（:124）：构造全部 PipelineState 字段（trace_id/job_id/steps/platforms/limit/.../regenerate_count/results/errors）
- `_get_graph`（:92）：全进程共享一张图，`build_graph(checkpointer=checkpointer.default_saver())` 惰性单例
- `_run_pipeline_job`（:159）：置 running → invoke → 按 final.failed 置 completed/failed
- `_on_graph_event`（:102）：图事件（stage_started/finished/failed）→ 快照 `_PIPELINE_JOBS` 更新（持 `_PIPELINE_LOCK`）
- `start_job`（:206）：建 job 快照（status=queued）→ `threading.Thread(daemon=True)` 后台执行
- `run_scheduled_stage`（:284）：cron 单阶段子集（thread_id = sched-<stage>-uuid，不建快照）
- `resume_job`（:307）：`invoke(None)` 恢复 + `_rebuild_job_from_final`（:350 进程重启后从终态重建快照）

### 3.2 图装配（graph/pipeline_graph.py）
- `build_graph`（pipeline_graph.py:11）：固定线性拓扑 `START→collect→analyze→generate→gate→publish→END` + `fail_node`
- `graph/stages.py:9`：`CHAIN=("collect","analysis","generate","gate","publish")`；`NODE_NAMES` 映射 analyze_node 等
- 条件边（graph/edges.py）：
  - `route_after_stage`（:7）：节点失败→fail_node；成功→主链下一节点
  - `route_after_gate`（:12）：gate 失败→fail_node；有拦截+allow_regenerate+未达上限→generate_node 回绕重生成；否则→publish_node
  - `route_after_fail`（:28）：continue_on_error=False→END；True→主链下一节点续跑
- 方案 A 跳过约定：固定拓扑 + `ensure_stage`（nodes.py:16）节点内 no-op 跳过未选阶段

### 3.3 阶段节点（graph/nodes.py，每个节点继续跳 Service）
- `collect_node`（nodes.py:37）→ `collect_service.run_once`（并发采集）
- `analyze_node`（nodes.py:57）→ `analysis_service.run_analysis`（分析+选题）
- `generate_node`（nodes.py:77）→ `content_service.run_generation`；gate 回绕时 `regenerate_count+1`
- `gate_node`（nodes.py:101）→ `content_service.run_gate`（质量+合规闸门）
- `publish_node`（nodes.py:117）→ `content_service.run_publish`（发布+封面；`publish_blocked` 写入 state）
- `fail_node`（nodes.py:137）→ `task_repo.insert_task_run(status="failed")`
- 统一包装：`_failure`（nodes.py:27）捕获异常→`humanize_exception`→写 errors+置 failed→发 stage_failed 事件

### 3.4 状态与检查点
- `graph/state.py:5`：`PipelineState(TypedDict)`（运行上下文+重生成控制+结果/错误）
- `graph/checkpointer.py`：`default_saver`（:48）→ `sqlite_saver`（:28）落盘 `data/graph_checkpoints.sqlite`（WAL+进程内复用连接）；`memory_saver`（:23）仅测试用
- `graph/events.py`：`set_reporter/emit`（:9,15）事件桥——节点不直接写全局变量，由 pipeline_service 注入 reporter

## ⚙️ 4. Service 层深读（每个函数继续向下跳转）

### 4.1 collect_service.run_once（约 :107，采集）
- 平台暂停检查：`_load_platform_states`（collect_service.py:45）→ `config_repo.load_platform_extras`（config_repo.py:8）
- 并发采集：`ThreadPoolExecutor` + `_run_platform`（:31）→ `COLLECTORS[platform].collect()`（注册表见 `hotpress/__init__.py`）
- 数据标准化：`normalize.NORMALIZERS[platform]`（normalize.py，四平台字段对齐）
- 失败熔断：`_save_platform_state`（:65）写连续失败计数，达阈值自动暂停（settings.max_consecutive_failures=3）→ `config_repo.update_platform_extra`
- 落库：`source_repo.upsert_rows`（source_repo.py:16，MySQL/SQLite 方言自适应，唯一键 platform+origin_id+collection_date）→ `count_source_items`（:30）
- 记账：`task_repo.insert_task_run(stage="collect")`（task_repo.py:20）

### 4.2 analysis_service.run_analysis（analysis_service.py:204，分析+选题）
- 读取定位：`_active_profile`（:64）→ `profile_repo.active_profile_row`（profile_repo.py:26）
- 读取分类字典：`_taxonomies`（:79）→ `topic_taxonomy_repo.list_rows`（topic_taxonomy_repo.py:18）
- 候选筛选：`_classify`（:94 领域规则分类）、`_heat_norm`（:119 分平台热度归一化 log10）、`_match_score`（:153 领域0.5+关键词0.3+受众0.2）
- 受众匹配：`llm.audience_fit`（llm.py:125，本地规则，不发起 LLM 调用）
- 硬/软过滤：`filter_log_repo.insert_filter_log`（filter_log_repo.py:5）；结果写回 `source_repo.update_analysis_result`（source_repo.py:51）
- 标题中文化：`_chinese_topic_title`（:42）→ `llm.generate_topic_title`（llm.py:388，LLM 生成，失败降级平台标签拼接）
- 去重：`_find_history_duplicate/_find_seen_duplicate`（:190,197，difflib 相似度≥0.85）→ `topic_repo.list_titles_since`（topic_repo.py:101）
- 选题入库：`topic_repo.insert_topic`（topic_repo.py:83，status=candidate）
- 记账：`task_repo.insert_task_run(stage="analyze")`

### 4.3 content_service.run_generation（content_service.py:126，AI 写稿）
- 候选选题：`topic_repo.list_by_statuses(candidate/selected/generated)`（topic_repo.py:50）
- 复用判断：`_article_needs_regeneration`（:50，占位符检测 "AI 生成占位正文"）
- 生成正文：`_generate_article_payload`（:59）→ `llm.generate_article`（llm.py:343，system 拼 `prompt_template_repo.list_enabled_contents` 的 style/column 模板）→ `llm.markdown_to_wechat_html`（llm.py:264，转微信内联样式 HTML，校验不含 **__ 与 H1-H3/列表等不兼容标签）
- 落库：`_store_generated_article`（:101）→ `article_repo.insert_article/update_article`（article_repo.py:80,85）+ `topic_repo.update_status(generated)`（topic_repo.py:66）
- 失败处理：生成失败→记 failed 计数；全部失败→raise RuntimeError（节点转 fail_node）
- 记账：`task_repo.insert_task_run(stage="generate")`

### 4.4 content_service.run_gate（content_service.py:241，质量合规闸门）
- `article_repo.list_by_gate_status("pending")`（article_repo.py:63）
- 敏感词：`sensitive_word_repo.list_enabled_words`（sensitive_word_repo.py:7）→ 命中→gate_status="blocked"+quality=0；通过→"passed"+quality=85
- 熔断联动：`circuit.check_automatic_conditions`（circuit.py:73，今日拦截率>50%→trip+send_alert）
- 记账：`task_repo.insert_task_run(stage="gate")`

### 4.5 content_service.run_publish（content_service.py:286，发布）
- 熔断检查：`circuit.ensure_publish_allowed`（circuit.py:118；open→跳过，写 task_run failed，返回 blocked）
- 待发文章：`article_repo.list_by_gate_status("passed")`
- 封面：`imagegen.generate_cover`（imagegen.py:81，AI 生图+本地缓存；失败返回 None 用默认封面）
- 发布调用链：`wechat.submit`（wechat.py:351）→ `add_draft`（wechat.py:288）→ `_get_access_token`（wechat.py:251，token 缓存）→ `_upload_cover_material`（wechat.py:171）→ `draft/add` 接口
- 落库：`publish_repo.insert_publish_record/update_publish_record`（publish_repo.py:25,30）；result=success/failed/pending（未配微信凭证→pending，不计熔断）
- 熔断联动：`circuit.check_automatic_conditions`（连续失败≥2→trip）
- 记账：`task_repo.insert_task_run(stage="publish")`

### 4.6 查询与管理侧 Service
- 薄转发：`article_service`/`material_service`/`dashboard_service`/`task_service`/`publish_service` → 直接转发对应 repo
- `topic_service.feedback`（topic_service.py:24）：状态机 collect/dislike/reset，`match_detail.feedback` 记录
- `profile_service`（升级包：更新=新版本、rollback=历史内容+新版本）
- `management_service` → `management.py`（级联删除：delete_material:7 / delete_article:45 / delete_topic:111 / reconcile_generated_topics:94）
- 薄封装：`wechat_service` / `image_service` / `llm_service` / `circuit_service`（逻辑主体在 hotpress/*.py 适配层）

## 🗄️ 5. Repository 层（SQL 全收敛）
- 基座 `base.py`：`get_engine`（:17 懒加载单例）、`fetch_all`（:27 分页+等值/区间过滤+`daily_id` 按自然日重排行号）、`count_table`（:80）
- `source_repo`（素材）：upsert_rows:16 / count_source_items:30 / list_by_ids:35 / list_all:45 / update_analysis_result:51 / dashboard_summary:66 / activity_dates:89 / list_materials:118
- `article_repo`（文章）：list_articles:17 / get_article:36 / latest_by_hot_topic:46 / list_by_gate_status:63 / insert_article:80 / update_article:85
- `topic_repo`（选题）：list_topics:8 / get_topic:30 / update_topic_feedback:40 / list_by_statuses:50 / insert_topic:83 / update_status:66 / list_titles_since:101 / find_id_by_title:78
- `publish_repo`：list_publishes:8 / latest_by_article:14 / insert_publish_record:25 / update_publish_record:30
- `task_repo`：list_tasks:8 / insert_task_run:20
- `profile_repo`：get_active_profile:18 / active_profile_row:26 / latest_version:32 / insert_profile:40 / list_versions:49 / get_version:58
- `config_repo`（platform_config）：load_platform_extras:8 / get_platform_config:18 / update_platform_extra:39 / insert_platform_config:46
- `circuit_repo`：get_circuit_state:10 / set_circuit_state:22 / insert_alert:44 / count_gated_articles:58 / recent_publish_results:66
- 其余：`filter_log_repo`（insert_filter_log:5）、`prompt_template_repo`（list_enabled_contents:10）、`sensitive_word_repo`（list_enabled_words:7）、`topic_taxonomy_repo`（list_taxonomy:9/list_rows:18）

## 🗃️ 6. Model 层（models.py 表定义，对应 sql/*.sql）
- `source_item`：素材主表；唯一键 `uk_platform_origin_date`（platform, origin_id, collection_date）
- `hot_topic`：选题；status 流转 candidate→selected→generated→rejected；source_item_ids 关联素材
- `article`：文章；hot_topic_id 外键、title 为 JSON 备用标题数组、gate_status（pending/passed/blocked）、version 生成版本
- `publish_record`：发布记录；result（success/failed/pending）、msg_id、publish_type（draft/group）
- `platform_config`：平台配置；credential(二进制, 存微信 app_id/app_secret)、extra(JSON, 存连续失败/暂停状态)
- `task_run`：阶段运行记录（stage/trace_id/status/input_summary/output_summary）
- 其余：`prompt_template`、`sensitive_word`、`account_profile`（版本化管理）、`topic_taxonomy`、`filter_log`、`circuit_breaker_state`、`alert_log`
- DTO：`schemas.py`（LoginIn/ProfileIn/FeedbackIn/WechatConfigIn/PipelineRunIn）

## 🌐 7. 外部适配器（Service 的末端调用）
- `llm.py`（OpenAI 兼容，未配 key 自动降级）：available:40 / _chat_json:44 / _chat_text:138 / suggest_profile:91 / audience_fit:125 / generate_article:343 / generate_topic_title:388 / markdown_to_wechat_html:264
- `wechat.py`（微信公众平台）：get_config:72 / get_status:103 / save_config:114 / _get_access_token:251 / add_draft:288 / submit:351 / test_connection:279 / delete_draft:332
- `imagegen.py`（AI 封面）：generate_cover:81（缓存→images/generations→裁剪 900x383 PNG）
- `circuit.py`（熔断+告警）：trip:34 / recover:39 / send_alert:44（Server酱/企业微信 webhook） / check_automatic_conditions:73 / ensure_publish_allowed:118
- `collectors/base.py`：`BaseCollector`（平台适配层，`collect()` 委托 `run_spider()`）；实际抓取由 `collectors/spiders.py` 的 Scrapy Spider 完成
- 四平台采集器：`github.py`（官方搜索接口）、`v2ex.py`（官方 hot.json）、`bilibili.py`（热门+热搜双源，非官方限速）、`zhihu.py`（topstory/hot-list，非官方限速）
- 注册表：`hotpress/__init__.py` → `COLLECTORS = {github, v2ex, bilibili, zhihu}`

## ⏰ 8. 定时调度（scheduler.py）
- `build_scheduler()`（scheduler.py:26）：BlockingScheduler（Asia/Shanghai）
- 5 个 cron 全部走 `pipeline_service.run_scheduled_stage`（与手动任务共用同一张图+检查点）：
  - collect 每小时整点（settings.collect_cron）
  - analysis 05:00 / generate 05:10 / gate 05:20 / publish 08:00

## 🧭 9. 推荐阅读路径（按依赖排序）
- 主线：`controllers/pipeline.py:13` → `pipeline_service.start_job:206` → `graph/pipeline_graph.py:11` → `graph/nodes.py` 5 节点 → 3 个核心 Service
- 阶段服务：`collect_service.run_once:107` → `analysis_service.run_analysis:204` → `content_service.run_generation:126`/`run_gate:241`/`run_publish:286`
- 末端适配：`content_service` → `llm.py` + `wechat.py` + `imagegen.py` + `circuit.py`
- 查询类：`controllers/{articles,materials,topics,publishes,tasks,dashboard,profile,wechat}` → 对应 service → 对应 repo → models.py 表
- 鉴权：`controllers/auth.py:11` → `auth.py`（JWT）→ 各接口 `Depends(get_current_user)`

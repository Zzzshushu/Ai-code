# HotPress 代码函数调用思维导图

> 阅读约定：`→` 表示“调用/委托”，箭头后是被调用的函数或模块；每条记录“函数名 — 作用”。本项目分层：`Controller（路由） → Service（业务） → Repository（SQL）`，管线由 `LangGraph 图（nodes / edges）` 编排，5 个阶段：采集 → 分析 → 生成 → 闸门 → 发布。

## 🚀 入口与装配
### uvicorn hotpress.api:app（FastAPI 主入口）
- 启动即 `db.migrate_schema` 建表/迁移；挂载 10 个 controller 的 router；注册 CORS 与 3 个异常处理器
- `api.validation_exception_handler` — 参数校验错误转中文提示（HTTP 422）
- `api.service_error_handler` — Service 领域错误转业务提示（400/404）
- `api.unhandled_exception_handler` — 兜底 500，→ `errors.humanize_exception` 生成可读信息
- `api.health` — `/health` 探活，返回 `{"status":"ok"}`
### python -m hotpress（命令行入口）
- `__main__.py` → `pipeline.run_once` → `collect_service.run_once` 立即执行一轮采集
### python -m hotpress.scheduler（常驻定时调度）
- `scheduler.main` → `build_scheduler().start()`，见下方调度节
### 旧版薄适配器（保留兼容 import / 测试 patch 锚点）
- `hotpress/pipeline.py` → 委托 `collect_service`（run_once / get_platform_states / reset_platform_pause / upsert）
- `hotpress/content.py` → `run_content_pipeline` 依次调用 `run_generation → run_gate → run_publish`
- `hotpress/analysis.py` → 委托 `analysis_service`（run_analysis 等）

## ⏰ scheduler.py 定时调度（5 个 cron，全部复用同一张 LangGraph 子图）
- `build_scheduler()` — 创建 Asia/Shanghai 的 BlockingScheduler 并注册任务，返回调度器
  - `collect_hourly` — 每小时整点（`settings.collect_cron`）→ `run_scheduled_stage("collect")`
  - `analyze_daily` — 每天 05:00 → `run_scheduled_stage("analysis")`
  - `generate_daily` — 每天 05:10 → `run_scheduled_stage("generate")`
  - `gate_daily` — 每天 05:20 → `run_scheduled_stage("gate")`
  - `publish_daily` — 每天 08:00 → `run_scheduled_stage("publish")`
- `main()` — 打印启动日志并 `sched.start()` 阻塞运行

## 🌐 controllers 路由层（薄：校验/鉴权 → 调 Service → 序列化返回）
### controllers/auth.py
- `login(body)` — POST /auth/login；`verify_credentials`（`secrets.compare_digest` 防时序攻击）通过后 `create_access_token` 签发 JWT
### controllers/wechat.py
- `get_wechat_config` — GET /wechat/config → `wechat_service.get_status`
- `update_wechat_config` — PUT 保存 AppID/AppSecret → `wechat_service.save_config`
- `test_wechat` — POST 连通性测试 → `wechat_service.test_connection`
### controllers/pipeline.py（管线控制）
- `run_pipeline(body)` — POST /pipeline/run；先用 `_expand_pipeline_steps` 展开步骤 → `pipeline_service.start_job` 后台启动
- `pipeline_status(job_id)` — GET 轮询任务状态 → `pipeline_service.get_job`
- `active_pipeline()` — GET 当前运行中的任务 → `get_active_job`
- `resume_pipeline(job_id)` — POST 从检查点续跑 → `resume_job`
- `list_pipeline_platform_states()` — GET 各平台暂停状态 → `list_platform_states` → `collect_service.get_platform_states`
- `resume_pipeline_platform(platform)` — POST 人工恢复平台 → `resume_platform` → `collect_service.reset_platform_pause`
### controllers/dashboard.py
- `dashboard_summary()` — GET /dashboard/summary → `dashboard_service.summary` → `source_repo.dashboard_summary`
- `list_activity_dates()` — GET 近 30 天活跃日期 → `dashboard_service.activity_dates`
### controllers/materials.py
- `list_materials()` — GET 素材分页 → `material_service.list_materials` → `source_repo.list_materials`
- `remove_all_materials()` — DELETE 清空素材 → `material_service.delete_all` → `management_service.delete_all_materials`
- `remove_material(id)` — DELETE 单个素材 → `material_service.delete` → `management_service.delete_material`
### controllers/topics.py
- `list_topics()` — GET 选题列表（Service 先校正“已生成但无文章”的残留状态）→ `topic_service.list_topics`
- `remove_all_topics()` / `remove_topic(id)` — DELETE → `topic_service.delete_all` / `delete` → management
- `get_taxonomy()` — GET 分类字典 → `topic_service.taxonomy`
- `topic_feedback(body)` — POST 选题反馈（收录/不感兴趣/回退候选）→ `topic_service.feedback`

  ### controllers/articles.py

- `list_articles()` — GET 文章分页 → `article_service.list_articles`
- `get_article(id)` — GET 详情 → `article_service.get_article`
- `remove_article(id)` / `remove_all_articles()` — DELETE → `delete` / `delete_all` → management

### controllers/publishes.py · controllers/tasks.py
- `list_publishes()` — GET 发布记录分页 → `publish_service.list_publishes` → `publish_repo`
- `list_tasks()` — GET 任务运行记录分页 → `task_service.list_tasks` → `task_repo`
### controllers/profile.py
- `get_profile()` — GET 当前账号定位 → `profile_service.get_profile`
- `update_profile(body)` — PUT 保存为新版本 → `profile_service.update_profile`
- `profile_ai_suggest(body)` — POST AI 建议定位 → `profile_service.suggest_profile` → `llm.suggest_profile`
- `profile_versions()` — GET 版本列表 → `profile_service.list_versions`
- `rollback_profile(body)` — POST 回滚到历史版本 → `profile_service.rollback`
## 🧠 graph 编排层（LangGraph 固定线性拓扑 + 检查点）
### graph/stages.py · graph/state.py（常量与状态）
- `CHAIN = (collect, analysis, generate, gate, publish)` — 固定阶段顺序
- `NODE_NAMES` / `STAGE_LABELS` — 节点名与中文阶段名映射（nodes/edges/service 共用）
- `PipelineState`（TypedDict）— 一次运行的完整上下文：trace_id / job_id / steps / platforms / limit / top_n / allow_regenerate / results / errors / current_stage / failed / publish_blocked
### graph/pipeline_graph.py（装配）
- `build_graph(checkpointer)` — 建图：START → collect_node → analyze_node → generate_node → gate_node → publish_node → END，另加 fail_node；前 4 节点出口走 `route_after_stage`，闸门走 `route_after_gate`，失败走 `route_after_fail`；编译返回可 invoke 的图
### graph/nodes.py（7 个节点函数）
- `ensure_stage(state, stage)` — stage 不在 steps 子集时返回 False，节点跳过该阶段（固定拓扑 + 节点内跳过）
- `_emit(event, state, stage, **extra)` — 组装事件并 → `events.emit`（stage_started / finished / failed）
- `_failure(state, stage, exc)` — 异常 → `humanize_exception` → 发 stage_failed，置 `failed=True` 与 errors
- `collect_node(state)` — ① 采集：→ `collect_service.run_once(platforms, limit, trace_id)`
- `analyze_node(state)` — ② 分析：→ `analysis_service.run_analysis(top_n, min_match_score, trace_id)`
- `generate_node(state)` — ③ 生成：→ `content_service.run_generation(trace_id)`；闸门回绕时 regenerate_count + 1
- `gate_node(state)` — ④ 闸门：→ `content_service.run_gate(trace_id)`
- `publish_node(state)` — ⑤ 发布：→ `content_service.run_publish(generate_cover, trace_id)`；结果 blocked → state.publish_blocked
- `fail_node(state)` — 统一失败处理：`task_repo.insert_task_run(status=failed)`；是否续跑由出口边决定
### graph/edges.py（条件边）
- `route_after_stage(state, next_stage)` — 普通节点出口：失败 → fail_node；成功 → 下一节点
- `route_after_gate(state)` — 闸门出口：自身失败 → fail_node；拦截且允许重生成且未超轮数 → generate_node；否则 → publish_node
- `route_after_fail(state)` — 失败出口：`continue_on_error=False` → END；True → 沿主链进入下一节点
### graph/checkpointer.py · graph/events.py
- `memory_saver()` / `sqlite_saver(path)` / `default_saver()` — 检查点 saver 工厂；生产默认 SqliteSaver 落盘 `data/graph_checkpoints.sqlite`（支持跨线程/多 job thread_id）
- `set_reporter(reporter)` — 注入图事件处理函数；`emit(event, **payload)` — 转发阶段事件（pipeline_service 据此更新任务快照）

## 🏭 services 业务层
### services/pipeline_service.py（任务编排：快照 + 后台线程 + 检查点续跑）
- `_expand_pipeline_steps(stages)` — 将用户选择的阶段按键展开为固定顺序步骤子集（去重保序）
- `_normalize_pipeline_platforms(platforms)` — 清洗平台列表；返回 None 表示全部平台
- `_pipeline_snapshot(job)` — 深拷贝任务快照，防外部修改
- `_update_pipeline_job(job_id, **fields)` — 更新任务快照字段与时间戳
- `_update_pipeline_step(job_id, step_id, **fields)` — 更新单步快照
- `_get_graph()` — 全进程共享同一张编译图，默认挂 SqliteSaver
- `_on_graph_event(event, **payload)` — 图阶段事件 → 快照更新（stage_started/finished/failed）
- `_make_state(...)` — 组装 PipelineState 入参
- `_run_pipeline_job(job_id)` — 后台 worker：`graph.invoke(state)` → 终态写回快照；异常 → humanize_exception
- `start_job(...)` — 创建任务快照 + `threading.Thread` 后台执行；已有运行中任务直接复用
- `run_scheduled_stage(stage)` — 调度入口：同步执行单阶段子图并返回 final state（定时任务、不建快照）
- `resume_job(job_id)` — 从 SqliteSaver 检查点续跑未完成管线（同一 thread_id）
- `_rebuild_job_from_final(job_id, final)` — 从图终态重建任务快照（进程重启后恢复界面用）
- `get_job(job_id)` / `get_active_job()` — 查询任务快照
- `list_platform_states()` — → `collect_service.get_platform_states`
- `resume_platform(platform)` — → `collect_service.reset_platform_pause`
### services/collect_service.py（采集）
- `_serialize(row)` — 行数据转存库 dict
- `_run_platform(platform, cls, limit, stamp)` — 单平台：`collector.collect()` → `normalize.NORMALIZERS[platform]` 标准化 → 返回条目
- `_load_platform_states(engine, platforms)` — 读各平台连续失败/暂停状态（存于 platform_config.extra）
- `_save_platform_state(...)` — 写平台状态（失败累计、暂停标记）
- `reset_platform_pause(platform, engine)` — 人工恢复：清零连续失败并解除暂停
- `get_platform_states(platforms, engine)` — 查询各平台状态列表
- `run_once(platforms, limit, engine, trace_id)` — 主流程：跳过已暂停平台 → ThreadPoolExecutor 并行采集 → 成功清零/失败累计/达阈值自动暂停 → `source_repo.upsert_rows` 入库 → `task_repo.insert_task_run` → 返回汇总
### services/analysis_service.py（热点分析：分类 → 打分 → 过滤 → 生成选题）
- `_has_chinese(text)` — 是否含中文（决定是否走 LLM 标题）
- `_chinese_topic_title(...)` — 中文标题兜底链：原文有中文直接用 → `llm.generate_topic_title` → 摘要首句 → “平台标签：原标题”
- `_active_profile(conn)` / `_taxonomies(conn)` — 读启用账号定位 / 全部分类字典
- `_flat_tags(topic_tags)` — 拍平标签为小写词表（分类用）
- `_classify(item, taxonomy_rows)` — 规则分类：标签/关键词命中分类字典 → 领域 + 置信度 + method
- `_heat_norm(platform, metrics)` — 平台热度归一化（log10 对数标尺，各平台不同上限）
- `_keyword_fit(text, include, exclude)` — 包含词命中率 − 排除词惩罚
- `_match_score(domain, item, profile)` — 综合匹配分：领域权重 + 关键词 + 受众（`llm.audience_fit` 本地规则）
- `_title_similarity(a, b)` — 标题相似度（difflib）
- `_history_titles(conn)` / `_find_history_duplicate()` / `_find_seen_duplicate()` — 180 天历史去重（DUP_TITLE_THRESHOLD=0.85）/ 本轮跨平台去重
- `run_analysis(engine, top_n, min_match_score, trace_id)` — 主流程：筛选待分析素材 → 按热度排序 → 逐个分类打分 → 硬过滤（历史重复/跨平台重复/白名单外/排除词）与软过滤（匹配分 < 阈值）记 `filter_log_repo.insert_filter_log` → 合格取 top_n → 生成中文标题 → `topic_repo.insert_topic(status=candidate)` → 写 task_run
- `refresh_topic_titles(engine)` — 为无中文标题的选题批量重生成中文标题
### services/content_service.py（生成 / 闸门 / 发布）
- `_write_task_run(conn, stage, ...)` — 写 task_run（跨阶段统一 trace_id）
- `_load_extra_system(conn)` — 读启用中的 prompt_template（style/column）拼进 system 提示词
- `_article_needs_regeneration(item)` — 判断文章是否含占位符需要重生成
- `_generate_article_payload(conn, topic)` — 组装生成载荷：素材上下文 → `llm.generate_article` → `llm.markdown_to_wechat_html`
- `_store_generated_article(conn, topic, existing)` — 新插入/更新 article，并把选题状态置为已生成
- `run_generation(engine, trace_id)` — ③ 生成阶段：候选选题 → 逐条生成文章（已有最新文章且非占位则跳过）→ 写 task_run
- `repair_placeholder_articles(engine, trace_id)` — 重生成仍含占位符的文章
- `refresh_article_html(engine)` — 用 `markdown_to_wechat_html` 重刷全部文章 HTML
- `run_gate(engine, trace_id)` — ④ 闸门：pending 文章 → 敏感词命中 → blocked（quality_score=0）；否则 passed（85）→ 写 task_run → `circuit.check_automatic_conditions`
- `run_publish(engine, generate_cover, trace_id)` — ⑤ 发布：`circuit.ensure_publish_allowed` 熔断检查 → 已成功记录跳过 → `imagegen.generate_cover` 封面 → `wechat.submit` 提交草稿 → success/failed/pending 三态写 publish_record（存在则更新=重试）→ 写 task_run → 熔断复查
### 其它 Service（多数为转发，保持 Controller 与数据层解耦）
- `profile_service` — get_profile（无记录返回默认定位）/ update_profile（存为新版本）/ suggest_profile → llm / list_versions / rollback（以历史版本生成新版本）
- `topic_service` — list_topics（先 `reconcile_generated_topics` 校正）/ delete / delete_all / feedback（状态流转）/ taxonomy
- `material_service` / `article_service` — list / delete / delete_all（删除走 management_service，get_article 不存在抛 NotFoundError）
- `publish_service` / `task_service` / `dashboard_service` — 单行转发对应 repo
- `wechat_service` — get_status / save_config / test_connection → `hotpress.wechat`
- `llm_service` — 薄转发 `hotpress.llm` + `load_article_templates`（读启用的文章模板）
- `image_service` — 薄转发 `imagegen.generate_cover`
- `management_service` — delete_material / delete_all_materials / delete_article / delete_all_articles / delete_topic / delete_all_topics / reconcile_generated_topics → `hotpress.management`
- `circuit_service` — get_state / set_state / trip / recover / ensure_publish_allowed / check_automatic_conditions / send_alert → `hotpress.circuit`
- `errors.py` — `ServiceError` / `NotFoundError`：业务规则错误，由 Controller 翻译为 HTTP 状态
## 🗄️ repositories 数据层（SQL 全部收敛于此，上层不直接写 SQL）
### repositories/base.py（基座 + 通用查询）
- `get_engine()` — 进程级 SQLAlchemy Engine 懒加载单例
- `fetch_all(...)` — 通用分页查询：等值/区间过滤 + 按自然日重排 daily_id
- `count_table(...)` — 统计整表行数
### source_repo（素材/仪表盘）
- `upsert_rows(conn, table, rows)` — 按唯一键 upsert（MySQL / SQLite 方言自适应，被采集与分析共用）
- `count_source_items` / `list_by_ids` / `list_all` — 数量 / 按 id 查 / 全量（分析筛选用）
- `update_analysis_result` — 写分析结果（领域/置信度/匹配分/明细）
- `dashboard_summary` / `activity_dates` — 首页概览统计 / 近 30 天日活跃
- `list_materials` — 素材分页（按采集时间倒序、按日重排）
### article_repo（文章）
- `day_range(date)` — 自然日 → [start, end) datetime 区间（daily_id 排序用）
- `list_articles` / `get_article` / `list_all` / `list_by_gate_status` / `list_html_rows` — 各查询
- `latest_by_hot_topic` — 按选题取最新文章（生成去重判断）
- `insert_article` / `update_article` — 写文章
### topic_repo（选题）
- `list_topics` / `get_topic` / `list_by_statuses` / `get_by_id` / `list_latest` / `list_titles_since` / `list_source_item_ids` / `find_id_by_title` — 各查询
- `update_topic_feedback` / `update_status` / `update_title` / `insert_topic` — 状态流转与写入
### publish_repo · task_repo · profile_repo
- `publish_repo` — list_publishes / latest_by_article（重试判断）/ insert_publish_record / update_publish_record
- `task_repo` — list_tasks / insert_task_run（每个阶段一条审计记录）
- `profile_repo` — get_active_profile / active_profile_row / latest_version / insert_profile / list_versions / get_version（账号定位多版本管理）
### 其余 repo
- `config_repo` — load_platform_extras / get_platform_config(_id) / update_platform_config / update_platform_extra / insert_platform_config（平台开关与暂停状态）
- `circuit_repo` — get_circuit_state / set_circuit_state / insert_alert / count_gated_articles / recent_publish_results（熔断与告警日志）
- `filter_log_repo.insert_filter_log` — 记录硬/软过滤原因
- `prompt_template_repo.list_enabled_contents` — 启用模板正文（system 提示词）
- `sensitive_word_repo.list_enabled_words` — 启用敏感词（闸门判定）
- `topic_taxonomy_repo.list_taxonomy` / `list_rows` — 选题分类字典

## 📡 领域适配模块
### collectors（4 平台采集器，基类统一）
- `base.BaseCollector.collect()` — 读取 `limit`，委托 `runner.run_spider()`；失败抛异常
- `runner.run_spider()` — 独立子进程执行 Scrapy，读取 JSON Lines，检测 Spider 错误条目
- `scrapy_settings.py` — 超时 / 重试 / 并发 / 代理 / 限速配置
- `spiders.GitHubSpider / V2exSpider / BilibiliSpider / ZhihuSpider` — 各平台 API 拉取（bilibili 合并热门视频与热搜）
- `github.py / v2ex.py / bilibili.py / zhihu.py` — 仅声明平台与 Spider 名称的薄适配器
### normalize.py（平台原始数据 → source_item 标准字段）
- `normalize_github / normalize_v2ex / normalize_bilibili / normalize_zhihu` — 字段标准化（标题/URL/摘要/热度指标/话题标签）
- `_zhihu_browser_url(target)` — 知乎目标页转浏览器可访问 URL
### llm.py（LLM 适配层，未配 key 自动降级/占位）
- `available()` — 是否已配置 LLM
- `_chat_json` / `_chat_text` — OpenAI 兼容 chat 调用（JSON / 文本），失败返回占位
- `_parse_json_content(text)` — 从响应文本提取 JSON
- `generate_topic_title(title, summary, domain, platform)` — LLM 生成选题标题
- `audience_fit(profile, text)` — 本地规则估算受众匹配度（避免逐条耗 LLM）
- `markdown_to_html` / `markdown_to_wechat_html` — Markdown → HTML（通用 / 微信样式，含代码块处理）
- `generate_article(title, recommend_reason, context, extra_system)` — 按素材生成公众号文章；`suggest_profile(description)` — 账号定位建议
### imagegen.py（AI 封面）
- `available()` — 是否配置了图像接口；`_prompt(title)` — 生成封面提示词
- `_cache_path(title)` — 按模型/尺寸/标题哈希的缓存路径；`_normalize_cover(content)` — 居中裁剪并缩放为 900x383
- `_decode_image(data)` — 解析接口返回 b64 或 URL 图片
- `generate_cover(title)` — 缓存命中直接返回 → 否则调 `/images/generations` 生成 → 裁剪落盘；失败返回 None（用默认封面）
### wechat.py（微信公众平台适配器）
- `get_config` / `get_status` / `save_config` / `invalidate_token` — 配置读写（存 platform_config）与状态
- `available()` — 凭证是否就绪；`_get_access_token()` — 拉取并缓存 access_token（提前 300s 过期）
- `test_connection()` — 连通性测试（取 token 成功即 ok）
- `_png_chunk` / `_default_cover_png` — 无封面时生成默认 PNG；`_upload_cover_material` / `_get_thumb_media_id` / `_store_thumb_media_id` — 封面素材上传与缩略图缓存
- `add_draft(title, html, cover)` — 建草稿：上传封面 → 填 thumb_media_id → DRAFT_API；40007 错误自动刷 thumb 重试
- `delete_draft(media_id)` — 删除草稿；`submit(...)` — 入口：publish_mode=group 暂不支持（仅草稿箱），否则 → add_draft
- `_post_json_utf8` / `_format_api_error` / `_truncate_utf8` — 工具函数
### circuit.py（全局熔断与告警）
- `get_state` / `set_state` / `is_publish_blocked` / `trip` / `recover` — 熔断状态（circuit_breaker_state 表，open=开启）
- `check_automatic_conditions()` — 自动熔断：今日闸门拦截率 > 50% 或连续发布失败 ≥ 2 → trip + send_alert
- `ensure_publish_allowed()` — 发布前检查：熔断开启则跳过发布
- `send_alert(title, content, level)` — Server酱 / 企业微信机器人告警，并写 alert_log
### management.py（删除与状态校正）
- `delete_material(id)` — 删素材并解绑相关选题；`delete_all_materials` — 清空素材且不影响已生成选题
- `delete_article(id)` / `delete_all_articles` — 删文章（保留选题）
- `delete_topic(id)` / `delete_all_topics` — 删选题（级联引用检查）
- `reconcile_generated_topics()` — 把“已生成但无文章”的选题恢复为候选（防状态残留）
### 基础设施
- `auth.py` — `verify_credentials`（账号校验）/ `create_access_token`（JWT 签发）/ `get_current_user`（FastAPI 依赖注入做鉴权）
- `errors.py` — `humanize_exception` / `platform_error_message`：技术异常 → 用户可读提示
- `db.py` — `init_db`（建表/迁移/种子数据）、`migrate_schema`（SQLite/MySQL 表结构迁移）
- `config.py` `Settings` — 全部可配项（DB / LLM / 微信 / 告警 / 鉴权），环境变量优先
- `models.py` `metadata` — SQLAlchemy 表定义（与 sql/*.sql 对齐）；`schemas.py` — LoginIn / ProfileIn / FeedbackIn / WechatConfigIn / PipelineRunIn DTO
## 🖥️ Web 前端与小程序（入口简览）
### web（Vue 3 + Vite + TypeScript）
- `main.ts` — createApp(App).use(router).mount()；`router/index.ts` — 11 个页面路由，beforeEach 无 token 跳 /login
- `api/http.ts` — axios 实例：JWT 注入 + 401 清 token 跳登录；`api/endpoints.ts` — 各接口封装
- `views/*.vue` — Dashboard（概览）/ Pipeline（一条龙）/ Materials（素材）/ Topics（选题）/ Articles + ArticleDetail（文章）/ Publishes（发布记录）/ Tasks（任务）/ Profile（定位）/ Wechat（微信）组件调用 endpoints
### miniprogram（微信小程序管理端）
- `app.js` — onLaunch 未登录 reLaunch 到 /pages/login/login
- `utils/request.js` — wx.request 封装：环境切换 + JWT 注入 + 401 跳登录 + 统一错误提示；`utils/auth.js` / `utils/api.js` — token 与接口封装
- `pages/*` — login / dashboard / materials / topics / articles / detail / pipeline / publishes / tasks / profile / wechat

## 🔄 主链路：一次完整运行（/pipeline/run 全量 5 阶段）
- `run_pipeline`（Controller）→ `pipeline_service.start_job` → 后台线程 `_run_pipeline_job` → `graph.invoke(PipelineState)`
- `collect_node` → `collect_service.run_once` → `COLLECTORS[平台].collect()` → `runner.run_spider()` → Scrapy Spider → JSON Lines → `normalize.NORMALIZERS[平台]` → `source_repo.upsert_rows` → `task_repo.insert_task_run`
- `analyze_node` → `analysis_service.run_analysis` → `_classify / _match_score / _heat_norm` 打分过滤 → `llm.generate_topic_title` 出标题 → `topic_repo.insert_topic` → `filter_log_repo.insert_filter_log`
- `generate_node` → `content_service.run_generation` → `llm.generate_article` + `markdown_to_wechat_html` → `article_repo.insert_article` → `topic_repo.update_status`
- `gate_node` → `content_service.run_gate` → 敏感词闸门 → `article_repo.update_article(gate_status)` → `circuit.check_automatic_conditions`
- `publish_node` → `content_service.run_publish` → `circuit.ensure_publish_allowed` → `imagegen.generate_cover` → `wechat.submit` → `publish_repo.insert/update_publish_record` → `circuit.check_automatic_conditions`
- 事件链（进度快照）：`nodes._emit` → `events.emit` → `pipeline_service._on_graph_event` → `_update_pipeline_job` / `_update_pipeline_step`
- 失败链：`nodes._failure` → `fail_node` → `task_repo.insert_task_run(failed)` → `route_after_fail`（continue_on_error 决定停止或续跑）
- 重生成链：闸门拦截 → `route_after_gate` → 回 `generate_node`（regenerate_count + 1）→ 再走闸门；超轮数上限（默认 2）则进入发布

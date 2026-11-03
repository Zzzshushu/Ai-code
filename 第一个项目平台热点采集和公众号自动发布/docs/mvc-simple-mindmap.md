# HotPress 函数调用思维导图（简易版）

## 入口与装配
- `uvicorn hotpress.api:app` → `api.py` 挂载 10 个 controller 的 router
- `scheduler.py` → `pipeline_service.run_scheduled_stage` → `_get_graph().invoke`
- `python -m hotpress` → `pipeline.run_once` → `collect_service.run_once`

## Controller → Service（查询/管理侧）
- `controllers/pipeline.py`
  - `run_pipeline` → `_expand_pipeline_steps` → `pipeline_service.start_job`
  - `pipeline_status` → `get_job`；`active_pipeline` → `get_active_job`；`resume_pipeline` → `resume_job`
  - `list_pipeline_platform_states` → `list_platform_states` → `collect_service.get_platform_states`
  - `resume_pipeline_platform` → `resume_platform` → `collect_service.reset_platform_pause`
- `controllers/auth.py`：`login` → `verify_credentials` + `create_access_token`
- `controllers/dashboard.py`：`summary` → `dashboard_service.summary` → `source_repo.dashboard_summary`；`list_activity_dates` → `activity_dates`
- `controllers/materials.py` → `material_service` → `source_repo.list_materials`；删除 → `management_service` → `management`
- `controllers/topics.py` → `topic_service` → `topic_repo` + `topic_taxonomy_repo`；`feedback` → `topic_repo.update_topic_feedback`
- `controllers/articles.py` → `article_service` → `article_repo.list_articles/get_article`；删除 → `management`
- `controllers/publishes.py` → `publish_service` → `publish_repo.list_publishes`
- `controllers/tasks.py` → `task_service` → `task_repo.list_tasks`
- `controllers/profile.py` → `profile_service` → `profile_repo`；`profile_ai_suggest` → `llm.suggest_profile`
- `controllers/wechat.py` → `wechat_service` → `wechat.get_status / save_config / test_connection`

## 管线主链（Graph → Node → Service）
- `pipeline_graph.build_graph` → 5 节点 + fail_node
- `collect_node` → `collect_service.run_once`
  - → `COLLECTORS[platform].collect`（→ `runner.run_spider` → Scrapy Spider）
  - → `normalize.NORMALIZERS[platform]` → `source_repo.upsert_rows`
  - → `config_repo`（平台暂停状态）→ `task_repo.insert_task_run`
- `analyze_node` → `analysis_service.run_analysis`
  - → `profile_repo.active_profile_row` + `topic_taxonomy_repo.list_rows`
  - → `source_repo.list_all / update_analysis_result` → `topic_repo.insert_topic`
  - → `llm.generate_topic_title` → `filter_log_repo.insert_filter_log` → `task_repo.insert_task_run`
- `generate_node` → `content_service.run_generation`
  - → `topic_repo.list_by_statuses` → `article_repo.latest_by_hot_topic`
  - → `llm.generate_article` → `llm.markdown_to_wechat_html`（模板来自 `prompt_template_repo`）
  - → `article_repo.insert_article / update_article` → `topic_repo.update_status` → `task_repo.insert_task_run`
- `gate_node` → `content_service.run_gate`
  - → `article_repo.list_by_gate_status` → `sensitive_word_repo.list_enabled_words`
  - → `article_repo.update_article` → `circuit.check_automatic_conditions`
- `publish_node` → `content_service.run_publish`
  - → `circuit.ensure_publish_allowed` → `article_repo.list_by_gate_status("passed")`
  - → `imagegen.generate_cover` → `wechat.submit` → `add_draft` → `_get_access_token`
  - → `publish_repo.insert_publish_record / update_publish_record` → `task_repo.insert_task_run` → `circuit.check_automatic_conditions`
- `fail_node` → `task_repo.insert_task_run(status="failed")`
- 条件边：`route_after_gate`（拦截→回 generate 重生成）、`route_after_fail`（continue_on_error 分叉）

## 公共数据层
- `repositories/base.py`：`get_engine`（单例）、`fetch_all`（分页）
- 13 个 repo：source / article / topic / publish / task / profile / config / circuit / filter_log / prompt_template / sensitive_word / topic_taxonomy
- 所有 SQL 收敛在 repositories，Service 不直接写 SQL

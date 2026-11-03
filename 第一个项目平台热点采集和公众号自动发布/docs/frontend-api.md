# HotPress 前端 API 契约

> 对应需求文档 6.2 / 6.3。前端开发时 `VITE_API_BASE=/api`，Vite 将 `/api` 代理到 FastAPI。

## 通用约定

- 鉴权方式：请求头 `Authorization: Bearer <token>`，token 存于 `localStorage.hotpress_token`。
- 列表响应统一为 `{ "items": [], "total": 0 }`。
- 素材和文章列表额外返回 `daily_id`，表示该记录在各自日期内的序号，从 1 开始。
- 分页参数：`page` 从 1 开始，`size` 默认 20，最大 100。
- 错误响应：非 2xx 由前端 axios 拦截器统一抛出。

## 认证

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/auth/login` | 登录，请求 `{username, password}`，响应 `{token}` |

## 概览

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/dashboard/summary` | 概览统计，响应 `DashboardSummary` |

## 素材

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/materials` | 素材分页列表，支持 `platform`、`domain`、`date`、`page`、`size` |
| DELETE | `/materials/{id}` | 删除单条素材，并清理过滤日志和选题引用 |
| DELETE | `/materials/all` | 删除全部素材 |

## 候选选题

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/topics` | 选题分页列表，支持 `status`、`page`、`size`；不传 `status` 返回全部 |
| POST | `/topics/{id}/feedback` | 收录/不感兴趣反馈，请求 `{feedback: collect|dislike}`，同步更新选题状态 |
| DELETE | `/topics/{id}` | 删除单个选题，并清理其关联文章与发布记录 |
| DELETE | `/topics/all` | 删除全部选题，并清理关联文章与发布记录 |

## 文章

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/articles` | 文章分页列表，支持 `gate_status`、`date`、`page`、`size` |
| GET | `/articles/{id}` | 文章详情，响应 `Article` |
| DELETE | `/articles/{id}` | 删除单篇文章及发布记录，来源选题恢复为候选 |
| DELETE | `/articles/all` | 删除全部文章及发布记录，已生成选题恢复为候选 |

## 每日索引

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/activity/dates` | 按日期倒序返回每日素材数和文章数，支持 `limit` |

## 发布记录

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/publishes` | 发布记录分页列表，支持 `page`、`size` |

## 任务运行

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/tasks` | 任务运行分页列表，支持 `stage`、`page`、`size` |

## 定位画像

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/profile` | 查询当前生效画像 |
| PUT | `/profile` | 更新画像，自动生成新版本 |
| GET | `/profile/versions` | 查询画像版本历史 |
| POST | `/profile/ai-suggest` | 根据一句话定位生成配置草稿，请求 `{description}` |
| POST | `/profile/{version}/rollback` | 回滚到指定版本 |

## 主题分类体系

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/taxonomy` | 查询一级主题域、词库和平台标签映射规则 |

## 一条龙

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/pipeline/run` | 启动一条龙，请求体见下表；已有任务运行时复用该任务 ID（`reused=true`） |
| GET | `/pipeline/status/{job_id}` | 查询执行进度与各步骤结果，前端按 1 秒间隔轮询 |
| GET | `/pipeline/active` | 查询当前进行中的任务，无则返回 `{"job": null}` |
| POST | `/pipeline/resume/{job_id}` | 按同一 `job_id`（thread_id）从上次检查点续跑未完成任务；无检查点返回 404 |
| GET | `/pipeline/platforms` | 查看各采集平台的连续失败次数与暂停状态 |
| POST | `/pipeline/platforms/{platform}/resume` | 人工恢复被自动暂停的平台采集 |

`POST /pipeline/run` 请求体：

| 字段 | 默认 | 说明 |
|------|------|------|
| `stages` | 全选 | 执行阶段，可选 `collect` / `analysis` / `content`（`content` 展开为生成、闸门、发布） |
| `limit` | 20 | 每平台采集条数 |
| `top_n` | 3 | 生成选题数 |
| `platforms` | 全部 | 参与采集的平台，空值或全部非法值表示全部平台 |
| `min_match_score` | 跟随画像 | 覆盖分析阶段的匹配阈值 |
| `generate_cover` | true | 是否生成 AI 封面 |
| `continue_on_error` | false | 单步失败后是否继续执行后续步骤 |
| `allow_regenerate` | false | 闸门拦截的文章是否回绕重新生成（true 时受 `max_regenerate_rounds` 限制） |
| `max_regenerate_rounds` | 2 | 单轮运行重生成轮数上限，防止死循环 |
| `remark` | 空 | 本轮运行备注 |

## 微信配置

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/wechat/config` | 查询公众号配置状态（不返回密钥明文） |
| PUT | `/wechat/config` | 保存 AppID / AppSecret / 发布模式 / 启用开关 |
| POST | `/wechat/test` | 测试凭证连通性 |

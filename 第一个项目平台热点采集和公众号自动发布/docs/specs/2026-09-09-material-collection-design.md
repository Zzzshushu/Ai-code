# 素材采集模块详细设计（HotPress）

> 版本：1.0 | 日期：2026-09-09 | 关联需求：《多平台热点采集与公众号自动化发布系统（HotPress）需求分析文档》1.1 版 3.2.1 节

## 1. 范围与目标

本设计覆盖管线第一阶段「素材采集模块」：定时从 B 站、GitHub、V2EX、知乎四个平台拉取热点内容，标准化为统一的素材结构后入库。

明确边界（经确认）：

- **本模块只做「单平台去重 + 入库」**，跨平台语义去重回 `3.2.2 热点分析与筛选模块` 处理；
- **调度粒度**：APScheduler 单机方案，每小时跑一轮，一轮内四平台并行、单轮 ≤ 2 分钟；「热点产生到进入系统延迟 ≤ 30 分钟」为最大兜底（最快产生的新热点至多在下一轮被捕获），不额外引入更高频的专项采集；
- **失败与补采**：采集器内对单平台失败即时重试 2 次；仍失败则记录错误并计入连续失败计数，不单独设计补采任务，停机期间的漏采由调度器下一轮自然触发补齐；
- **GitHub 范围**：先只做官方 `/search/repositories` 关键词搜索；Trending 页面 HTML 解析作为后续补充，不在本期实现。

## 2. 总体设计

### 2.1 架构分层

```
调度层（APScheduler cron: 每小时）  →  触发一轮采集任务
采集协调层（CollectorCoordinator） →  四平台并行调度、汇总本轮结果
平台适配层（4 个 Collector 实现）  →  每个平台独立拉取 + 标准化 + 单平台去重入库
基础设施层（HTTP 客户端 / 限速器 / 去重 / 落库 / 日志）
```

各层职责单向、通过统一接口衔接，新增平台只需新增一个适配器。

### 2.2 统一采集器接口

所有平台适配器实现同一抽象（Python Protocol / ABC）：

```python
class BaseCollector(Protocol):
    platform: str                      # "bilibili" | "github" | "v2ex" | "zhihu"

    async def collect(self) -> list[NormalizedItem]:
        """拉取并标准化该平台热点，返回标准化条目列表。"""

    @property
    def rate_limiter(self) -> RateLimiter: ...
```

主流程不感知平台差异，只循环调用 `collect()` 并对返回结果统一落库。

### 2.3 单平台去重与入库

以 `(platform, origin_id)` 为唯一键：

- 不存在 → 新增素材记录；
- 已存在 → 仅更新 `heat_metrics`、`collected_at`，不产生重复行。

去重判定与更新通过数据库 `INSERT ... ON DUPLICATE KEY UPDATE` 或等价 upsert 实现，天然幂等，避免代码级「先查后插」的竞态。

## 3. 数据标准化

### 3.1 统一素材结构 NormalizedItem

对应需求 5.1 `source_item` 表，采集阶段只写入基础字段；`domain / confidence / match_score / match_detail` 由分析模块后续回填：

| 字段 | 类型 | 说明 |
|------|------|------|
| platform | str | 平台标识 |
| origin_id | str | 平台原始 ID |
| title | str | 标题 |
| url | str | 原始链接（必须落库，供生成阶段溯源） |
| author | str | 作者/UP主/仓库 owner |
| heat_metrics | JSON | 平台热度原始指标（见 3.2） |
| summary | str | 摘要/简介/描述 |
| topic_tags | JSON | 平台标签（分区/语言/节点/话题） |
| collected_at | datetime | 采集时间 |

### 3.2 各平台字段映射与热度指标

| 平台 | 来源 | 热度指标（heat_metrics） | topic_tags | 备注 |
|------|------|--------------------------|------------|------|
| B 站 | 热门视频列表 + 热搜榜 | 播放量、弹幕、点赞、排名 | 分区 tname | 非官方接口，控频 + UA |
| GitHub | `/search/repositories`（官方） | 星数、forks、语言、描述、近周增速 | language、topics | Token 认证，关键词订阅 |
| V2EX | `/topics/hot.json`（官方） | 回复数、节点 | node | 无鉴权 |
| 知乎 | 热榜接口（非官方） | 热度值、排名 | 话题标签 | 非官方接口，控频 + UA |

说明：GitHub 本期范围仅为 Search API；Trending 页面的 HTML 解析留待后续，届时在本表补一行「GitHub Trending」。

## 4. 健壮性设计

### 4.1 平台隔离

四平台各自独立执行：

- 单平台抛异常仅标记该平台失败并记日志，不中断其余平台；
- 协调层用 `asyncio.gather(..., return_exceptions=True)` 收集各平台结果，逐平台判定成败。

### 4.2 重试与连续失败熔断

- 单平台采集失败 → 采集器内即时重试，最多 2 次（间隔退避）；
- 仍失败 → 记「错误日志 + 告警」，并把该平台连续失败计数 +1；
- 连续失败 ≥ 3 次 → 自动暂停该平台采集，计数与暂停标记持久化在 `platform_config.extra`
  （`consecutive_failures` / `paused`），进入「待人工处理」，不再被本轮/后续轮调度；
  采集成功后计数自动清零；直到人工调用 `reset_platform_pause()` 或
  `POST /pipeline/platforms/{platform}/resume` 恢复。

### 4.3 限速与反爬合规

- 非官方接口（B 站、知乎）请求频率 ≤ 1 次/分钟，统一 `RateLimiter` 令牌桶实现；
- 所有请求携带合理 `User-Agent`；
- 遵守 robots 与平台条款，禁止登录态抓取（doc 7.2 约束）。

### 4.4 幂等与补采

- 去重入库采用 upsert，同一周期重复执行不产生重复记录；
- 停机期间的漏采由下一轮自然触发补齐（不设独立补采任务）。

## 5. 错误处理与可观测性

- 结构化 JSON 日志，每轮采集与每个 platform 的处理带 `trace_id` 串联；
- `task_run` 记录本轮 meta 信息（stage=collect，各平台成功/失败数，耗时）；
- 告警渠道（邮件/Server酱/企业微信机器人）推送平台级失败与熔断事件（复用需求 3.2.6 告警能力）。

## 6. 待后续补充（非本期）

- GitHub Trending 页面 HTML 解析适配器；
- 采集失败专项补采/兜底任务（当前确认为无）；
- 跨平台语义去重（归分析模块）。

## 7. 验收对照（对应需求 3.2.1）

- [x] 四平台独立采集，单平台失败不影响其他 —— 见 4.1
- [x] 素材字段含平台/原始 ID/标题/链接/作者/热度指标/摘要/采集时间 —— 见 3.1
- [x] 按 `platform + origin_id` 去重，热度指标取最新更新 —— 见 2.3
- [x] 失败记日志并告警，连续失败 ≥3 次自动暂停 —— 见 4.2
- [x] 非官方接口 ≤1 次/分钟 + 合理 UA —— 见 4.3

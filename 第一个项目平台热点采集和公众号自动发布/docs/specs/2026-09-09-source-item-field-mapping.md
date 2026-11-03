# source_item 字段对齐（四平台实测字段 → 需求文档统一结构）

> 版本：1.0 | 日期：2026-09-09 | 依据：需求文档 5.1「source_item」与 3.2.1「素材采集模块」验收标准（每素材含平台/原始ID/标题/链接/作者/热度指标/摘要/采集时间）

## 1. 字段定位

需求文档把 `source_item` 的属性分成两类：

| 类别 | 字段 | 产生阶段 |
|------|------|----------|
| 采集阶段（本模块写入） | platform, origin_id, title, url, author, heat_metrics, summary, topic_tags, collected_at | 3.2.1 素材采集 |
| 分析阶段（后续回填） | domain, confidence, match_score, match_detail | 3.2.2 分析 + 3.3 分类/匹配 |

本表只对齐采集阶段字段；`domain/confidence/match_score/match_detail` 不在此模块产生（平台标签是"平台方言"，需经 3.3.3 映射到一级域后才回填）。

## 2. 四平台字段对齐总表

| source_item 字段 | GitHub | V2EX | B 站 | 知乎 |
|------------------|--------|------|------|------|
| platform | "github" | "v2ex" | "bilibili" | "zhihu" |
| origin_id | `id` | `id` | `bvid`（备选 `aid`） | `target.id` |
| title | `full_name`（或 `name`） | `title` | `title` | `target.title` |
| url | `html_url` | `url` | `short_link_v2`（无则拼 `https://b23.tv/{bvid}`） | `target.url` |
| author | `owner.login` | `member.username` | `owner.name`（备选 `owner.mid`） | `target.author.name` |
| summary | `description` | `content`（或 `content_rendered`） | `desc` | `target.excerpt` |
| topic_tags | `language` + `topics[]` | `node.name` + `node.title` + `node.parent_node_name` | `tname` + `tnamev2` + `pid_name_v2` | `bound_topic_ids[]` |
| collected_at | 采集时刻 | 采集时刻 | 采集时刻 | 采集时刻 |
| heat_metrics(JSON) | 见 2.1 | 见 2.2 | 见 2.3 | 见 2.4 |

### 2.1 GitHub heat_metrics

```json
{
  "stargazers_count": 134246,
  "forks_count": 12081,
  "open_issues_count": 318,
  "watchers_count": 134246,
  "created_at": "2026-08-21T22:54:31Z",
  "pushed_at": "2026-09-09T02:46:13Z"
}
```

说明：文档 3.2.1 要求 GitHub 保留「星数、语言、描述、增长趋势」；`language` 归入 topic_tags，`description` 归入 summary，`增长趋势`可由 `pushed_at`/`created_at` 派生或后续从 Trending 补充。

### 2.2 V2EX heat_metrics

```json
{ "replies": 216 }
```

说明：V2EX 热度只有一个可量化指标 `replies`；`last_touched`/`last_modified`/`created` 可作为时间戳保留待用。

### 2.3 B 站 heat_metrics

```json
{
  "view": 97879,
  "like": 12530,
  "coin": 1315,
  "danmaku": 325,
  "reply": 374,
  "favorite": 895,
  "share": 119
}
```

说明：数值全部来自 `stat` 对象；B 站"热度分"由 `view` 为主、`like/coin` 为辅，归一化时再处理。

### 2.4 知乎 heat_metrics

```json
{
  "answer_count": 135,
  "follower_count": 300,
  "heat_text": "940 万热度",
  "trend": 0
}
```

说明：知乎无原始数值型"热度值"，`detail_text` 是文案（如"940 万热度"），需解析或仅在归一化阶段处理；`answer_count`/`follower_count`/`trend` 是稳定数值，建议作为分析期热度依据。

## 3. 需注意的差异点（建表提示）

1. **知乎话题是 ID 不是名称**：`bound_topic_ids` 是数字 ID（如 `188574`），需二次查知乎话题映射才能得到可读名称，否则 topic_tags 存的是无意义数字。
2. **平台热度量纲悬殊**：知乎热度几十万、V2EX 回复几十，直接相加无意义——对应需求 3.3.8「平台热度量纲直接相加」风险，归一化在分析模块处理，采集阶段只存原始值。
3. **GitHub 字段最多（82 个）**：入库只取上表约 8~10 个关键字段，其余为 API 冗余，无需落库（可选择性保留 `owner.avatar_url` 等如需配图）。
4. **B 站 origin_id 选 `bvid`**：`bvid`（如 `BV1jNYn6KEBH`）是稳定对外标识，`aid` 为数字主键也可用，但 bvid 更适合做跨采集去重键。
5. **知乎 author 可能为空**：热榜问题作者常为匿名"用户"（`target.author.name` 可能固定为"用户"、`url_token` 为空），建表时 `author` 需允许空/默认值。

## 4. 唯一去重键

按需求 3.2.1「同一素材（按原始 ID + 平台判断）不重复」：`UNIQUE(platform, origin_id)`。

四平台 origin_id 均为字符串即可统一：GitHub 数字 id、V2EX 数字 id、知乎数字 id 建议在标准化时 **统一转字符串存储**，B 站 bvid 本为字符串，避免类型不一致。

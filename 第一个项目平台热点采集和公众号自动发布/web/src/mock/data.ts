import type { Material, Topic, Article, PublishRecord, TaskRun, Profile, DashboardSummary } from '../types'

export const materials: Material[] = [
  {
    id: 1, platform: 'github', origin_id: '1061953414', title: 'anthropics/skills',
    url: 'https://github.com/anthropics/skills', author: 'anthropics',
    heat_metrics: { stargazers_count: 175267, forks_count: 20752 }, summary: 'Public repository for Agent Skills',
    topic_tags: { language: 'Python', topics: ['agent-skills'] }, domain: 'AI/大模型',
    confidence: 0.92, match_score: 88, collected_at: '2026-09-09 08:00:00',
  },
  {
    id: 2, platform: 'v2ex', origin_id: '1240426', title: '失业三个月多月了，做了两款全栈产品',
    url: 'https://www.v2ex.com/t/1240426', author: 'mcodes',
    heat_metrics: { replies: 73 }, summary: '产品背景…', topic_tags: { node_name: 'career' },
    domain: '后端开发', confidence: 0.8, match_score: 64, collected_at: '2026-09-09 08:00:00',
  },
  {
    id: 3, platform: 'bilibili', origin_id: 'BV1SdYn6cEoq', title: 'OpenAI官宣攻克NS方程问题',
    url: 'https://b23.tv/BV1SdYn6cEoq', author: 'UP主',
    heat_metrics: { view: 200000, like: 18000 }, summary: 'AI 数学突破', topic_tags: { tname: '科学' },
    domain: 'AI/大模型', confidence: 0.9, match_score: 90, collected_at: '2026-09-09 08:00:00',
  },
]

export const topics: Topic[] = [
  {
    id: 1, title: 'OpenAI 攻克 NS 方程', heat_score: 92.5, match_score: 90,
    recommend_reason: '与公众号 AI/技术定位高度契合，适合解读', status: 'candidate',
    source_item_ids: [3], created_at: '2026-09-09 05:00:00',
  },
]

export const articles: Article[] = [
  {
    id: 1, hot_topic_id: 1, title: ['OpenAI 攻克 NS 方程：这意味着什么', 'OpenAI 官宣千禧难题突破'],
    content_md: '# 引入\n...', content_html: '<h1>引入</h1>', quality_score: 86,
    gate_status: 'passed', version: 1, created_at: '2026-09-09 06:00:00',
  },
]

export const publishes: PublishRecord[] = [
  {
    id: 1, article_id: 1, publish_type: 'group', scheduled_at: '2026-09-09 08:00:00',
    published_at: '2026-09-09 08:00:12', msg_id: '100000001', result: 'success',
  },
]

export const tasks: TaskRun[] = [
  {
    id: 1, stage: 'collect', trace_id: 'abc123', started_at: '2026-09-09 08:00:00',
    finished_at: '2026-09-09 08:00:12', status: 'success', error: null,
  },
]

export const profile: Profile = {
  id: 1, mission: '面向后端/算法工程师的技术号，专注 Java、架构与大模型工程落地',
  audience: '后端工程师、算法工程师、技术管理者',
  domain_weights: { 'AI/大模型': 0.9, '后端开发': 0.8, '开源': 0.7 },
  include_keywords: ['大模型', '架构', '源码', 'LLM', 'Agent'],
  exclude_keywords: ['娱乐', '游戏'],
  match_weights: { domain: 0.5, keyword: 0.3, audience: 0.2 },
  min_match_score: 60,
  version: 3, enabled: true,
}

export const dashboard: DashboardSummary = {
  material_total: 15000, topic_total: 36, article_total: 30, publish_total: 28,
  today_collected: 180, gate_blocked: 2,
}

export const taxonomy = [
  { id: 1, domain: 'AI/大模型', keywords: ['大模型', 'LLM', 'Agent'], platform_tags: { github: ['ai', 'llm'], v2ex: ['ai'], bilibili: ['科技'], zhihu: ['人工智能'] } },
  { id: 2, domain: '后端开发', keywords: ['Java', '架构'], platform_tags: { github: ['java', 'backend'], v2ex: ['java'], bilibili: ['编程'], zhihu: ['后端'] } },
  { id: 3, domain: '开源', keywords: ['开源', '源码'], platform_tags: { github: ['open-source'], v2ex: ['github'], bilibili: ['知识'], zhihu: ['开源'] } },
  { id: 4, domain: '娱乐', keywords: ['明星', '八卦'], platform_tags: { github: [], v2ex: [], bilibili: ['娱乐'], zhihu: ['娱乐'] } },
]

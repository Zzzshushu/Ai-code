import { materials, topics, articles, publishes, tasks, profile, dashboard, taxonomy } from './data'

const ok = (data: any) => Promise.resolve({ data })
const list = (rows: any[]) => Promise.resolve({ data: { items: rows, total: rows.length } })
const dateOf = (value: string) => value.slice(0, 10)
const paginate = (rows: any[], params?: Record<string, any>) => {
  const page = Number(params?.page || 1)
  const size = Number(params?.size || 20)
  return { items: rows.slice((page - 1) * size, page * size), total: rows.length }
}

export const mockApi = {
  login: () => Promise.resolve({ data: { token: 'mock-token' } }),
  dashboard: () => ok(dashboard),
  activityDates: () => {
    const dates = Array.from(new Set([
      ...materials.map((item) => dateOf(item.collected_at)),
      ...articles.map((item) => dateOf(item.created_at)),
    ])).sort().reverse()
    const rows = dates.map((date) => ({
      date,
      material_count: materials.filter((item) => dateOf(item.collected_at) === date).length,
      article_count: articles.filter((item) => dateOf(item.created_at) === date).length,
    }))
    return list(rows)
  },
  materials: (params?: Record<string, any>) => {
    const platform = params?.platform
    const domain = params?.domain
    const date = params?.date
    const rows = materials.filter((item) => (!platform || item.platform === platform) && (!domain || item.domain === domain))
      .filter((item) => !date || dateOf(item.collected_at) === date)
    return Promise.resolve({ data: paginate(rows, params) })
  },
  deleteMaterial: () => ok({ deleted: 1 }),
  deleteAllMaterials: () => ok({ deleted: materials.length }),
  topics: (params?: Record<string, any>) => {
    const status = params?.status
    const rows = topics.filter((item) => !status || item.status === status)
    return list(rows)
  },
  topicFeedback: (id: number, feedback: string) => ok({ ok: true, topic_id: id, feedback }),
  deleteTopic: (id: number) => ok({ deleted: 1, topic_id: id }),
  deleteAllTopics: () => ok({ deleted: topics.length }),
  articles: (params?: Record<string, any>) => {
    const status = params?.gate_status
    const date = params?.date
    const rows = articles.filter((item) => (!status || item.gate_status === status) && (!date || dateOf(item.created_at) === date))
    return Promise.resolve({ data: paginate(rows, params) })
  },
  article: (id: number) => ok(articles.find((item: any) => item.id === id) || null),
  deleteArticle: () => ok({ deleted: 1 }),
  deleteAllArticles: () => ok({ deleted: articles.length }),
  publishes: () => list(publishes),
  tasks: (params?: Record<string, any>) => {
    const stage = params?.stage
    const rows = tasks.filter((item) => !stage || item.stage === stage)
    return list(rows)
  },
  runPipeline: (payload: {
    stages?: string[]
    limit?: number
    top_n?: number
    platforms?: string[]
    min_match_score?: number | null
    generate_cover?: boolean
    continue_on_error?: boolean
    remark?: string
  }) => {
    const stages = payload.stages?.length ? payload.stages : ['collect', 'analysis', 'content']
    return ok({ ok: true, job_id: `mock-${stages.join('-')}`, status: 'queued', reused: false })
  },
  pipelineStatus: (jobId: string) => ok({
    job_id: jobId,
    status: 'completed',
    progress: 100,
    error: null,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
    finished_at: new Date().toISOString(),
    steps: [
      { id: 'collect', label: '采集素材', status: 'completed', result: { github: { status: 'ok', rows: 20 } } },
      { id: 'analysis', label: '热点分析', status: 'completed', result: { processed: 80, eligible: 12, created_topics: 3 } },
      { id: 'generate', label: '生成文章', status: 'completed', result: { candidate_topics: 3, created_articles: 3 } },
      { id: 'gate', label: '质量与合规闸门', status: 'completed', result: { pending_articles: 3, passed: 3, blocked: 0 } },
      { id: 'publish', label: '公众号发布', status: 'completed', result: { passed_articles: 3, created_publish_records: 3 } },
    ],
  }),
  pipelineActive: () => ok({ job: null }),
  pipelinePlatforms: () => ok({ items: [] }),
  resumePlatform: (platform: string) => ok({ platform, consecutive_failures: 0, paused: false }),
  profile: () => ok(profile),
  updateProfile: (payload: any) => ok({ ...profile, ...payload, version: profile.version + 1 }),
  profileVersions: () => list([{ ...profile, version: 1 }]),
  aiSuggest: (description: string) => ok({
    id: 0,
    mission: description,
    audience: '后端工程师、算法工程师、技术负责人',
    domain_weights: { 'AI/大模型': 1.0, '后端开发': 0.8, '开源': 0.9 },
    include_keywords: ['大模型', '架构', '源码'],
    exclude_keywords: ['娱乐圈', '八卦'],
    match_weights: { domain: 0.5, keyword: 0.3, audience: 0.2 },
    min_match_score: 60,
    version: 0,
    enabled: false,
  }),
  rollbackProfile: (version: number) => ok({ ...profile, version }),
  taxonomy: () => list(taxonomy),
  wechatConfig: () =>
    ok({
      configured: false,
      app_id: '',
      app_secret_set: false,
      publish_mode: 'draft',
      enabled: false,
    }),
  saveWechatConfig: (payload: any) => ok({ ...payload, configured: true }),
  testWechat: () => ok({ ok: true }),
}

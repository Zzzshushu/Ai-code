export interface PageResult<T> {
  items: T[]
  total: number
}

export interface Material {
  id: number
  daily_id?: number
  platform: string
  origin_id: string
  title: string
  url: string
  author: string | null
  heat_metrics: Record<string, any>
  summary: string | null
  topic_tags: Record<string, any> | null
  domain: string | null
  confidence: number | null
  match_score: number | null
  match_detail?: Record<string, any> | null
  collected_at: string
  created_at?: string
  updated_at?: string
}

export interface Topic {
  id: number
  title: string
  heat_score: number | null
  match_score: number | null
  match_detail?: Record<string, any> | null
  recommend_reason: string | null
  status: string
  article_id?: number
  source_item_ids: number[]
  created_at: string
}

export interface Article {
  id: number
  daily_id?: number
  hot_topic_id: number
  title: string[] | null
  content_md: string | null
  content_html: string | null
  cover_text?: string | null
  quality_score: number | null
  gate_status: string
  version: number
  created_at: string
}

export interface DailyIndexItem {
  date: string
  material_count: number
  article_count: number
}

export interface PublishRecord {
  id: number
  article_id: number
  publish_type: string
  scheduled_at: string | null
  published_at: string | null
  msg_id: string | null
  result: string | null
  error_detail?: string | null
}

export interface TaskRun {
  id: number
  stage: string
  trace_id: string
  started_at: string | null
  finished_at: string | null
  status: string
  input_summary?: string | null
  output_summary?: string | null
  error: string | null
}

export interface Profile {
  id: number
  mission: string | null
  audience: string | null
  domain_weights: Record<string, number>
  include_keywords: string[]
  exclude_keywords: string[]
  match_weights: Record<string, number>
  min_match_score: number
  version: number
  enabled: boolean
  created_at?: string
}

export interface Taxonomy {
  id: number
  domain: string
  keywords: string[] | null
  platform_tags: Record<string, string[]> | null
  updated_at?: string
}

export interface DashboardSummary {
  material_total: number
  topic_total: number
  article_total: number
  publish_total: number
  today_collected: number
  gate_blocked: number
}



export interface WechatConfig {
  configured: boolean
  app_id: string
  app_secret_set: boolean
  publish_mode: string
  enabled: boolean
}

export interface PipelineRunResult {
  ok: boolean
  stages: string[]
  results: Record<string, any>
}

export interface PipelineStep {
  id: string
  label: string
  status: 'pending' | 'running' | 'completed' | 'failed'
  started_at?: string | null
  finished_at?: string | null
  result?: any
  error?: string | null
}

export interface PipelineJob {
  job_id: string
  status: 'queued' | 'running' | 'completed' | 'failed'
  progress: number
  steps: PipelineStep[]
  error: string | null
  remark?: string
  created_at: string
  updated_at: string
  finished_at?: string | null
}

export interface PipelineStartResult {
  ok: boolean
  job_id: string
  status: string
  reused: boolean
}

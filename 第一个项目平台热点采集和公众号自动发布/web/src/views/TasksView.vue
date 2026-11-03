<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api/endpoints'
import { getFriendlyError, humanizeErrorMessage } from '../api/errors'
import ErrorBanner from '../components/ErrorBanner.vue'
import type { TaskRun } from '../types'

const items = ref<TaskRun[]>([])
const stage = ref('')
const status = ref('')
const page = ref(1)
const size = 20
const total = ref(0)
const loading = ref(false)
const error = ref('')
const expandedId = ref<number | null>(null)

const stageLabels: Record<string, string> = {
  collect: '素材采集',
  analyze: '热点分析',
  generate: '文章生成',
  gate: '内容审核',
  publish: '公众号发布',
}

const statusLabels: Record<string, string> = {
  success: '已完成',
  failed: '失败',
  running: '执行中',
  pending: '等待中',
}

const platformLabels: Record<string, string> = {
  github: 'GitHub',
  v2ex: 'V2EX',
  bilibili: 'B 站',
  zhihu: '知乎',
}

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / size)))

async function load() {
  loading.value = true
  error.value = ''
  try {
    const res: any = await api.tasks({
      stage: stage.value || undefined,
      status: status.value || undefined,
      page: page.value,
      size,
    })
    items.value = res.data.items
    total.value = res.data.total
  } catch (err: any) {
    error.value = getFriendlyError(err, '任务记录加载失败，请稍后重试。')
  } finally {
    loading.value = false
  }
}

function changeFilter() {
  page.value = 1
  expandedId.value = null
  load()
}

function changePage(nextPage: number) {
  if (nextPage < 1 || nextPage > totalPages.value) return
  page.value = nextPage
  expandedId.value = null
  load()
}

function parseStructured(value?: string | null): any {
  if (!value) return null
  try {
    return JSON.parse(value)
  } catch {
    return null
  }
}

function textMetric(value: string | null | undefined, key: string) {
  const match = value?.match(new RegExp(`${key}=([^\\s]+)`))
  return match?.[1] ?? '0'
}

function formatTime(value?: string | null) {
  if (!value) return '-'
  return value.replace('T', ' ').slice(0, 16)
}

function formatDuration(task: TaskRun) {
  if (!task.started_at) return '-'
  const started = new Date(task.started_at.replace(' ', 'T')).getTime()
  const finished = task.finished_at
    ? new Date(task.finished_at.replace(' ', 'T')).getTime()
    : Date.now()
  if (!Number.isFinite(started) || !Number.isFinite(finished)) return '-'

  const seconds = Math.max(0, Math.round((finished - started) / 1000))
  if (seconds < 60) return `${seconds} 秒`
  const minutes = Math.floor(seconds / 60)
  return `${minutes} 分 ${seconds % 60} 秒`
}

function collectSummary(task: TaskRun) {
  const data = parseStructured(task.output_summary)
  if (!data || typeof data !== 'object') return '采集任务已完成，暂无平台汇总。'

  const entries = Object.entries(data) as Array<[string, any]>
  if (!entries.length) return '采集任务已完成，没有可用平台结果。'

  return entries.map(([platform, value]) => {
    const label = platformLabels[platform] || platform
    if (value?.status === 'ok') return `${label}成功 ${Number(value.rows || 0)} 条`
    if (value?.status === 'paused') return `${label}已暂停`
    return `${label}失败`
  }).join('；')
}

function taskSummary(task: TaskRun) {
  if (task.stage === 'collect') {
    return collectSummary(task)
  }

  if (task.stage === 'analyze') {
    return `处理素材 ${textMetric(task.input_summary, 'pending')} 条，筛出可用素材 ${textMetric(task.output_summary, 'eligible')} 条，新增候选选题 ${textMetric(task.output_summary, 'created')} 个。`
  }

  if (task.stage === 'generate') {
    return `检查候选选题 ${textMetric(task.input_summary, 'candidate_topics')} 个，生成文章 ${textMetric(task.output_summary, 'created_articles')} 篇。`
  }

  if (task.stage === 'gate') {
    return `检查文章 ${textMetric(task.input_summary, 'pending_articles')} 篇，通过 ${textMetric(task.output_summary, 'passed')} 篇，拦截 ${textMetric(task.output_summary, 'blocked')} 篇。`
  }

  if (task.stage === 'publish') {
    if (task.output_summary?.includes('publish_circuit_open')) {
      return '发布熔断已开启，本次没有创建发布记录。'
    }
    return `处理已通过文章 ${textMetric(task.input_summary, 'passed_articles')} 篇，创建发布记录 ${textMetric(task.output_summary, 'created_publish_records')} 条。`
  }

  return task.output_summary || '任务已完成。'
}

function humanizeInput(task: TaskRun) {
  if (!task.input_summary) return '无'
  if (task.stage !== 'collect') return task.input_summary

  const platforms = task.input_summary.match(/\[(.*?)\]/)?.[1]
  if (!platforms) return task.input_summary
  return platforms
    .split(',')
    .map((item) => item.trim().replace(/['"]/g, ''))
    .filter(Boolean)
    .map((item) => platformLabels[item] || item)
    .join('、')
}

function statusClass(value: string) {
  return `status-${value}`
}

onMounted(load)
</script>

<template>
  <div class="toolbar">
    <div class="filters">
      <label>
        <span>任务类型</span>
        <select v-model="stage" @change="changeFilter">
          <option value="">全部任务</option>
          <option value="collect">素材采集</option>
          <option value="analyze">热点分析</option>
          <option value="generate">文章生成</option>
          <option value="gate">内容审核</option>
          <option value="publish">公众号发布</option>
        </select>
      </label>
      <label>
        <span>运行状态</span>
        <select v-model="status" @change="changeFilter">
          <option value="">全部状态</option>
          <option value="success">已完成</option>
          <option value="failed">失败</option>
          <option value="running">执行中</option>
        </select>
      </label>
    </div>
    <div class="toolbar-actions">
      <span class="total">共 {{ total }} 条</span>
      <button class="ghost" :disabled="loading" @click="load">刷新</button>
    </div>
  </div>

  <ErrorBanner :message="error" />

  <div class="table-wrap">
    <table>
      <thead>
        <tr>
          <th>任务</th>
          <th>状态</th>
          <th>结果摘要</th>
          <th>开始时间</th>
          <th>耗时</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        <template v-for="task in items" :key="task.id">
          <tr>
            <td>
              <strong>{{ stageLabels[task.stage] || task.stage }}</strong>
              <span class="task-id">#{{ task.id }}</span>
            </td>
            <td>
              <span class="status" :class="statusClass(task.status)">
                {{ statusLabels[task.status] || task.status }}
              </span>
            </td>
            <td class="summary">{{ taskSummary(task) }}</td>
            <td class="time">{{ formatTime(task.started_at) }}</td>
            <td class="time">{{ formatDuration(task) }}</td>
            <td class="actions">
              <button class="detail" @click="expandedId = expandedId === task.id ? null : task.id">
                {{ expandedId === task.id ? '收起' : '详情' }}
              </button>
            </td>
          </tr>
          <tr v-if="expandedId === task.id" class="detail-row">
            <td colspan="6">
              <div class="detail-grid">
                <div>
                  <span>运行编号</span>
                  <code>{{ task.trace_id }}</code>
                </div>
                <div>
                  <span>输入范围</span>
                  <strong>{{ humanizeInput(task) }}</strong>
                </div>
                <div>
                  <span>错误信息</span>
                  <strong>{{ humanizeErrorMessage(task.error, '无') }}</strong>
                </div>
              </div>
              <div class="raw-grid">
                <div>
                  <span>原始输入</span>
                  <pre>{{ task.input_summary || '无' }}</pre>
                </div>
                <div>
                  <span>原始输出</span>
                  <pre>{{ task.output_summary || '无' }}</pre>
                </div>
              </div>
            </td>
          </tr>
        </template>
      </tbody>
    </table>

    <div v-if="!loading && !items.length" class="empty">暂无任务记录</div>
    <div v-if="loading" class="empty">正在加载...</div>
  </div>

  <div class="pagination">
    <button class="ghost" :disabled="page <= 1 || loading" @click="changePage(page - 1)">上一页</button>
    <span>第 {{ page }} / {{ totalPages }} 页</span>
    <button class="ghost" :disabled="page >= totalPages || loading" @click="changePage(page + 1)">下一页</button>
  </div>
</template>

<style scoped>
.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  margin-bottom: 16px;
}

.filters,
.toolbar-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.filters label {
  display: flex;
  flex-direction: column;
  gap: 5px;
  color: #64748b;
  font-size: 12px;
}

.filters select {
  min-width: 130px;
  color: #0f172a;
}

.total {
  color: #64748b;
  font-size: 13px;
}

button.ghost {
  background: #f1f5f9;
  color: #0f172a;
  border: 1px solid #cbd5e1;
}

button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.error {
  margin-bottom: 12px;
  padding: 10px 12px;
  color: #b91c1c;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 6px;
}

.table-wrap {
  overflow-x: auto;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}

table {
  min-width: 900px;
}

th,
td {
  vertical-align: middle;
}

th {
  color: #475569;
  font-size: 12px;
  font-weight: 600;
}

td strong {
  display: block;
  color: #0f172a;
}

.task-id {
  display: block;
  margin-top: 3px;
  color: #94a3b8;
  font-size: 12px;
}

.summary {
  max-width: 420px;
  color: #334155;
  line-height: 1.5;
}

.time {
  white-space: nowrap;
  color: #475569;
}

.status {
  display: inline-flex;
  align-items: center;
  padding: 3px 8px;
  border-radius: 999px;
  font-size: 12px;
  white-space: nowrap;
}

.status-success {
  color: #166534;
  background: #dcfce7;
}

.status-failed {
  color: #991b1b;
  background: #fee2e2;
}

.status-running {
  color: #1d4ed8;
  background: #dbeafe;
}

.status-pending {
  color: #475569;
  background: #e2e8f0;
}

.actions {
  text-align: right;
}

button.detail {
  padding: 5px 10px;
  background: #eff6ff;
  color: #1d4ed8;
  border: 1px solid #bfdbfe;
}

.detail-row td {
  padding: 16px;
  background: #f8fafc;
}

.detail-grid,
.raw-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.raw-grid {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  margin-top: 14px;
}

.detail-grid div,
.raw-grid div {
  min-width: 0;
}

.detail-grid span,
.raw-grid span {
  display: block;
  margin-bottom: 5px;
  color: #64748b;
  font-size: 12px;
}

.detail-grid strong,
.detail-grid code {
  display: block;
  color: #0f172a;
  font-size: 13px;
  overflow-wrap: anywhere;
}

pre {
  margin: 0;
  padding: 10px;
  overflow: auto;
  color: #334155;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
}

.empty {
  padding: 32px;
  color: #64748b;
  text-align: center;
}

.pagination {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 12px;
  margin-top: 14px;
  color: #64748b;
  font-size: 13px;
}

@media (max-width: 800px) {
  .toolbar {
    align-items: stretch;
    flex-direction: column;
  }

  .filters,
  .toolbar-actions {
    justify-content: space-between;
    width: 100%;
  }

  .detail-grid,
  .raw-grid {
    grid-template-columns: 1fr;
  }
}
</style>

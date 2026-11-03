<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api } from '../api/endpoints'
import { getFriendlyError, humanizeErrorMessage } from '../api/errors'
import ErrorBanner from '../components/ErrorBanner.vue'
import type { PipelineJob, PipelineStartResult, PipelineStep } from '../types'

const stageOptions = [
  { value: 'collect', label: '采集素材' },
  { value: 'analysis', label: '热点分析' },
  { value: 'content', label: '生成、闸门、发布' },
]

const STORAGE_KEY = 'hotpress.pipeline.config'

function loadPipelineConfig(): any {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    return raw ? JSON.parse(raw) : {}
  } catch {
    return {}
  }
}

function savePipelineConfig() {
  try {
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        stages: selectedStages.value,
        platforms: selectedPlatforms.value,
        limit: limit.value,
        topN: topN.value,
        minMatchScore: minMatchScore.value,
        generateCover: generateCover.value,
        continueOnError: continueOnError.value,
        remark: remark.value,
      }),
    )
  } catch {
    // 忽略存储失败
  }
}

const saved = loadPipelineConfig()

const selectedStages = ref<string[]>(saved.stages?.length ? saved.stages : ['collect', 'analysis', 'content'])
const platformOptions = [
  { value: 'github', label: 'GitHub' },
  { value: 'v2ex', label: 'V2EX' },
  { value: 'bilibili', label: 'B 站' },
  { value: 'zhihu', label: '知乎' },
]
const selectedPlatforms = ref<string[]>(saved.platforms?.length ? saved.platforms : platformOptions.map((option) => option.value))
const limit = ref(saved.limit ?? 20)
const topN = ref(saved.topN ?? 3)
const minMatchScore = ref<number | ''>(saved.minMatchScore ?? 60)
const generateCover = ref(saved.generateCover ?? true)
const continueOnError = ref(saved.continueOnError ?? false)
const remark = ref(saved.remark ?? '')
const job = ref<PipelineJob | null>(null)
const running = ref(false)
const error = ref('')
interface PlatformState {
  platform: string
  consecutive_failures: number
  paused: boolean
  last_error?: string | null
}
const platformStates = ref<PlatformState[]>([])
const pausedPlatforms = computed(() => platformStates.value.filter((item) => item.paused))
let pollTimer: number | null = null

const canRun = computed(() => selectedStages.value.length > 0 && !running.value)
const progress = computed(() => job.value?.progress ?? 0)
const statusText = computed(() => {
  if (!job.value) return ''
  const labels: Record<string, string> = {
    queued: '等待执行',
    running: '执行中',
    completed: '已完成',
    failed: '执行失败',
  }
  return labels[job.value.status] || job.value.status
})

const stepStatusLabels: Record<string, string> = {
  pending: '等待',
  running: '执行中',
  completed: '完成',
  failed: '失败',
}

const platformLabels: Record<string, string> = {
  github: 'GitHub',
  v2ex: 'V2EX',
  bilibili: 'B 站',
  zhihu: '知乎',
}

const stepOrder: Record<string, number> = {
  collect: 0,
  analysis: 1,
  generate: 2,
  gate: 3,
  publish: 4,
}

const orderedJobSteps = computed(() => {
  return [...(job.value?.steps || [])].sort((left, right) => {
    return (stepOrder[left.id] ?? 99) - (stepOrder[right.id] ?? 99)
  })
})

function numberValue(value: any) {
  return Number(value || 0)
}

function stepResultView(step: PipelineStep) {
  const result = step.result || {}
  const items: Array<{ label: string; value: string; tone: 'ok' | 'bad' | 'muted' }> = []

  if (step.id === 'collect') {
    const entries = Object.entries(result)
    const successCount = entries.filter(([, value]: any) => value?.status === 'ok').length
    const pausedCount = entries.filter(([, value]: any) => value?.status === 'paused').length
    const failedCount = entries.filter(([, value]: any) => value?.status === 'failed').length
    const rows = entries.reduce((total, [, value]: any) => total + numberValue(value?.rows), 0)

    for (const [platform, value] of entries as Array<[string, any]>) {
      const status = value?.status
      items.push({
        label: platformLabels[platform] || platform,
        value: status === 'ok'
          ? `成功，采集或更新 ${numberValue(value?.rows)} 条`
          : status === 'paused'
            ? '已暂停，本轮跳过'
            : `失败：${humanizeErrorMessage(value?.error, '暂时无法完成采集，请稍后重试。')}`,
        tone: status === 'failed' ? 'bad' : status === 'paused' ? 'muted' : 'ok',
      })
    }

    return {
      summary: `共运行 ${entries.length} 个平台，成功 ${successCount} 个，暂停 ${pausedCount} 个，失败 ${failedCount} 个，共采集或更新 ${rows} 条素材。`,
      items,
    }
  }

  if (step.id === 'analysis') {
    return {
      summary: `共处理 ${numberValue(result.processed)} 条素材，筛选出 ${numberValue(result.eligible)} 条可用素材，新增 ${numberValue(result.created_topics)} 个候选选题。`,
      items: [
        { label: '处理素材', value: `${numberValue(result.processed)} 条`, tone: 'ok' as const },
        { label: '可用素材', value: `${numberValue(result.eligible)} 条`, tone: 'ok' as const },
        { label: '新增选题', value: `${numberValue(result.created_topics)} 个`, tone: 'ok' as const },
      ],
    }
  }

  if (step.id === 'generate') {
    if (numberValue(result.candidate_topics) === 0) {
      return {
        summary: '当前没有新的候选选题，因此本步骤没有生成文章。',
        items: [
          { label: '候选选题', value: '0 个', tone: 'muted' as const },
          { label: '生成文章', value: '0 篇', tone: 'muted' as const },
        ],
      }
    }
    return {
      summary: `检查 ${numberValue(result.candidate_topics)} 个候选选题，实际生成 ${numberValue(result.created_articles)} 篇文章。`,
      items: [
        { label: '候选选题', value: `${numberValue(result.candidate_topics)} 个`, tone: 'ok' as const },
        { label: '生成文章', value: `${numberValue(result.created_articles)} 篇`, tone: 'ok' as const },
      ],
    }
  }

  if (step.id === 'gate') {
    if (numberValue(result.pending_articles) === 0) {
      return {
        summary: '当前没有待审核的新文章，因此本步骤无需执行内容审核。',
        items: [
          { label: '待审核文章', value: '0 篇', tone: 'muted' as const },
        ],
      }
    }
    return {
      summary: `检查 ${numberValue(result.pending_articles)} 篇文章，通过 ${numberValue(result.passed)} 篇，拦截 ${numberValue(result.blocked)} 篇。`,
      items: [
        { label: '检查文章', value: `${numberValue(result.pending_articles)} 篇`, tone: 'ok' as const },
        { label: '通过', value: `${numberValue(result.passed)} 篇`, tone: 'ok' as const },
        { label: '拦截', value: `${numberValue(result.blocked)} 篇`, tone: numberValue(result.blocked) > 0 ? 'bad' as const : 'muted' as const },
      ],
    }
  }

  if (step.id === 'publish') {
    if (result.blocked) {
      return {
        summary: '发布被熔断保护阻止，本次没有创建发布记录。',
        items: [{ label: '发布状态', value: '已阻止', tone: 'bad' as const }],
      }
    }

    const created = numberValue(result.created_publish_records)
    const retried = numberValue(result.retried_publish_records)
    const skipped = numberValue(result.skipped_publish_records)
    if (created === 0 && retried === 0) {
      return {
        summary: `检查了 ${numberValue(result.passed_articles)} 篇已通过文章，均已发布成功，本次无需重复发布。`,
        items: [
          { label: '已通过文章', value: `${numberValue(result.passed_articles)} 篇`, tone: 'ok' as const },
          { label: '已成功跳过', value: `${skipped} 篇`, tone: 'muted' as const },
        ],
      }
    }
    return {
      summary: `处理 ${numberValue(result.passed_articles)} 篇已通过文章，新创建 ${created} 条发布记录，重新尝试 ${retried} 条，跳过已成功 ${skipped} 条。`,
      items: [
        { label: '已通过文章', value: `${numberValue(result.passed_articles)} 篇`, tone: 'ok' as const },
        { label: '新建记录', value: `${created} 条`, tone: 'ok' as const },
        { label: '重新尝试', value: `${retried} 条`, tone: retried > 0 ? 'ok' as const : 'muted' as const },
        { label: '已成功跳过', value: `${skipped} 条`, tone: 'muted' as const },
      ],
    }
  }

  return {
    summary: '本次步骤已经完成。',
    items: Object.entries(result).map(([key, value]) => ({
      label: key,
      value: typeof value === 'object' ? JSON.stringify(value) : String(value),
      tone: 'muted' as const,
    })),
  }
}

function toggleStage(value: string) {
  selectedStages.value = selectedStages.value.includes(value)
    ? selectedStages.value.filter((item) => item !== value)
    : [...selectedStages.value, value]
}

function togglePlatform(value: string) {
  selectedPlatforms.value = selectedPlatforms.value.includes(value)
    ? selectedPlatforms.value.filter((item) => item !== value)
    : [...selectedPlatforms.value, value]
}

function selectAllPlatforms() {
  selectedPlatforms.value = platformOptions.map((option) => option.value)
}

function clearPlatforms() {
  selectedPlatforms.value = []
}

function selectPreset(stages: string[]) {
  selectedStages.value = [...stages]
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer)
    pollTimer = null
  }
}

async function loadPlatformStates() {
  try {
    const res: any = await api.pipelinePlatforms()
    platformStates.value = (res.data?.items || []) as PlatformState[]
  } catch {
    // 平台状态属于辅助信息，拉取失败不影响主流程
  }
}

async function resumePlatform(platform: string) {
  error.value = ''
  try {
    await api.resumePlatform(platform)
    await loadPlatformStates()
  } catch (err: any) {
    error.value = getFriendlyError(err, '恢复采集失败，请稍后重试。')
  }
}

async function pollJob(jobId: string) {
  try {
    const res: any = await api.pipelineStatus(jobId)
    job.value = res.data
    const wasRunning = running.value
    running.value = res.data.status === 'queued' || res.data.status === 'running'
    if (!running.value) {
      stopPolling()
      if (wasRunning) {
        await loadPlatformStates()
      }
    }
  } catch (err: any) {
    error.value = getFriendlyError(err, '获取任务进度失败，请稍后重试。')
    running.value = false
    stopPolling()
  }
}

function startPolling(jobId: string) {
  stopPolling()
  running.value = true
  pollJob(jobId)
  pollTimer = window.setInterval(() => pollJob(jobId), 1000)
}

async function runPipeline() {
  if (!canRun.value) return

  error.value = ''
  job.value = null
  try {
    const res: any = await api.runPipeline({
      stages: selectedStages.value,
      platforms: selectedPlatforms.value,
      limit: Math.min(100, Math.max(1, Number(limit.value) || 20)),
      top_n: Math.min(20, Math.max(1, Number(topN.value) || 3)),
      min_match_score: minMatchScore.value === '' || minMatchScore.value === null
        ? null
        : Math.min(100, Math.max(0, Number(minMatchScore.value))),
      generate_cover: generateCover.value,
      continue_on_error: continueOnError.value,
      remark: remark.value.trim(),
    })
    savePipelineConfig()
    const payload = res.data as PipelineStartResult
    startPolling(payload.job_id)
  } catch (err: any) {
    error.value = getFriendlyError(err, '一条龙启动失败，请稍后重试。')
    running.value = false
  }
}

onMounted(async () => {
  try {
    const res: any = await api.pipelineActive()
    if (res.data.job) {
      job.value = res.data.job
      startPolling(res.data.job.job_id)
    }
  } catch {
    // The active-job endpoint is best-effort; a new run can still be started.
  }
  await loadPlatformStates()
})

onUnmounted(stopPolling)
</script>

<template>
  <div class="pipeline">
    <section class="config-card">
      <div class="card-head">
        <div>
          <h2>运行配置</h2>
          <p class="hint">先选好要执行的阶段、采集平台和数量，再点击运行。</p>
        </div>
        <div class="preset-row">
          <button class="primary" :disabled="running" @click="selectPreset(['collect', 'analysis', 'content'])">完整一条龙</button>
          <button :disabled="running" @click="selectPreset(['collect'])">只采集</button>
          <button :disabled="running" @click="selectPreset(['analysis', 'content'])">分析并生成发布</button>
        </div>
      </div>

      <div class="config-group">
        <div class="group-title">执行阶段</div>
        <div class="chip-list">
          <label
            v-for="option in stageOptions"
            :key="option.value"
            class="chip"
            :class="{ active: selectedStages.includes(option.value) }"
          >
            <input
              type="checkbox"
              :value="option.value"
              :checked="selectedStages.includes(option.value)"
              :disabled="running"
              @change="toggleStage(option.value)"
            />
            <span>{{ option.label }}</span>
          </label>
        </div>
      </div>

      <div class="config-group">
        <div class="group-title">
          采集平台
          <span class="group-note">不勾选任何平台 = 全部平台</span>
          <span class="platform-actions">
            <a href="#" :class="{ disabled: running }" @click.prevent="selectAllPlatforms">全选</a>
            <a href="#" :class="{ disabled: running }" @click.prevent="clearPlatforms">清空</a>
          </span>
        </div>
        <div class="chip-list">
          <label
            v-for="option in platformOptions"
            :key="option.value"
            class="chip"
            :class="{ active: selectedPlatforms.includes(option.value) }"
          >
            <input
              type="checkbox"
              :value="option.value"
              :checked="selectedPlatforms.includes(option.value)"
              :disabled="running"
              @change="togglePlatform(option.value)"
            />
            <span>{{ option.label }}</span>
          </label>
        </div>
      </div>

      <div class="config-group numbers">
        <label class="number-field">
          <span>每平台采集条数</span>
          <input type="number" v-model.number="limit" min="1" max="100" :disabled="running" />
        </label>
        <label class="number-field">
          <span>生成选题数</span>
          <input type="number" v-model.number="topN" min="1" max="20" :disabled="running" />
        </label>
        <label class="number-field">
          <span>内容匹配最低分</span>
          <input
            type="number"
            v-model.number="minMatchScore"
            min="0"
            max="100"
            placeholder="默认"
            :disabled="running"
          />
        </label>
      </div>

      <div class="config-group toggles">
        <label class="toggle">
          <input type="checkbox" v-model="generateCover" :disabled="running" />
          <span>生成封面图</span>
        </label>
        <label class="toggle">
          <input type="checkbox" v-model="continueOnError" :disabled="running" />
          <span>步骤失败后继续执行</span>
        </label>
      </div>

      <div class="config-group">
        <label class="remark-field">
          <span>运行备注（可选）</span>
          <input
            type="text"
            v-model="remark"
            maxlength="60"
            placeholder="例如：周一早间热点"
            :disabled="running"
          />
        </label>
      </div>

      <button class="run" :disabled="!canRun" @click="runPipeline">
        {{ running ? '运行中...' : '运行一条龙' }}
      </button>
    </section>

    <section v-if="pausedPlatforms.length" class="paused-panel">
      <div class="paused-head">
        <strong>已暂停采集的平台</strong>
        <span class="hint">连续失败达到阈值后自动暂停，需人工恢复才会继续采集</span>
      </div>
      <div class="paused-list">
        <div v-for="item in pausedPlatforms" :key="item.platform" class="paused-item">
          <div class="paused-main">
            <span class="paused-name">{{ platformLabels[item.platform] || item.platform }}</span>
            <span class="paused-detail">连续失败 {{ item.consecutive_failures }} 次</span>
          </div>
          <span v-if="item.last_error" class="paused-error">
            {{ humanizeErrorMessage(item.last_error, '采集失败') }}
          </span>
          <button class="resume" :disabled="running" @click="resumePlatform(item.platform)">
            恢复采集
          </button>
        </div>
      </div>
    </section>

    <ErrorBanner :message="error" />

    <section v-if="job" class="progress-panel">
      <div class="progress-head">
        <div>
          <strong>{{ statusText }}</strong>
          <span class="job-id">{{ job.job_id }}</span>
          <span v-if="job.remark" class="job-remark">{{ job.remark }}</span>
        </div>
        <strong class="progress-number">{{ progress }}%</strong>
      </div>

      <div class="progress-track" aria-label="一条龙执行进度">
        <div class="progress-bar" :class="{ failed: job.status === 'failed' }" :style="{ width: `${progress}%` }"></div>
      </div>

      <div class="steps">
        <div v-for="step in orderedJobSteps" :key="step.id" class="step" :class="step.status">
          <span class="step-dot"></span>
          <div class="step-main">
            <div class="step-title">
              <strong>{{ step.label }}</strong>
              <span>{{ stepStatusLabels[step.status] }}</span>
            </div>
            <div v-if="step.error" class="step-error">
              {{ humanizeErrorMessage(step.error, '这个步骤执行失败，请稍后重试。') }}
            </div>
            <details v-if="step.result" class="step-result">
              <summary>查看结果</summary>
              <div class="result-view">
                <p>{{ stepResultView(step).summary }}</p>
                <div class="result-items">
                  <div v-for="item in stepResultView(step).items" :key="`${step.id}-${item.label}`" class="result-item" :class="item.tone">
                    <span>{{ item.label }}</span>
                    <strong>{{ item.value }}</strong>
                  </div>
                </div>
              </div>
            </details>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.pipeline {
  max-width: 960px;
}

.config-card {
  padding: 18px;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.06);
}

.card-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 16px;
}

.card-head h2 {
  margin: 0 0 4px;
  font-size: 16px;
  color: #111827;
}

.card-head .hint {
  margin: 0;
  color: #6b7280;
  font-size: 12.5px;
}

.preset-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.config-group {
  margin-bottom: 14px;
}

.group-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 8px;
  font-size: 13px;
  font-weight: 600;
  color: #374151;
}

.group-note {
  font-weight: 400;
  font-size: 12px;
  color: #9ca3af;
}

.chip-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border: 1px solid #e5e7eb;
  border-radius: 999px;
  background: #f9fafb;
  color: #374151;
  cursor: pointer;
  user-select: none;
  transition: border-color 0.15s ease, background 0.15s ease, color 0.15s ease;
}

.chip:hover {
  border-color: #c7d2fe;
}

.chip.active {
  border-color: #1d4ed8;
  background: #eff6ff;
  color: #1d4ed8;
}

.chip input {
  margin: 0;
  accent-color: #1d4ed8;
}

.config-group.numbers {
  display: flex;
  flex-wrap: wrap;
  gap: 20px;
}

.number-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
  color: #374151;
}

.number-field input {
  width: 140px;
}

.platform-actions {
  display: inline-flex;
  gap: 10px;
  margin-left: auto;
}

.platform-actions a {
  color: #1d4ed8;
  font-size: 12px;
  text-decoration: none;
  cursor: pointer;
}

.platform-actions a:hover {
  text-decoration: underline;
}

.platform-actions a.disabled {
  pointer-events: none;
  color: #9ca3af;
}

.config-group.toggles {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
}

.toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #374151;
  font-size: 13px;
  cursor: pointer;
}

.toggle input {
  margin: 0;
  accent-color: #1d4ed8;
}

.remark-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  color: #374151;
  font-size: 13px;
}

.remark-field input {
  width: 320px;
}

.job-remark {
  color: #6b7280;
  font-size: 12.5px;
}

.paused-panel {
  margin-top: 16px;
  padding: 16px;
  background: #fff7ed;
  border: 1px solid #fed7aa;
  border-radius: 12px;
}

.paused-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 10px;
}

.paused-head strong {
  color: #9a3412;
  font-size: 14px;
}

.paused-head .hint {
  color: #b45309;
  font-size: 12.5px;
}

.paused-list {
  display: grid;
  gap: 8px;
}

.paused-item {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  background: #fff;
  border: 1px solid #fed7aa;
  border-radius: 8px;
}

.paused-main {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
}

.paused-name {
  font-weight: 600;
  color: #111827;
}

.paused-detail {
  color: #b45309;
  font-size: 12.5px;
}

.paused-error {
  flex: 1 1 200px;
  color: #6b7280;
  font-size: 12.5px;
}

button.resume {
  margin-left: auto;
  padding: 5px 12px;
  font-size: 13px;
  background: #ea580c;
  border: 0;
  border-radius: 6px;
  color: #fff;
  cursor: pointer;
}

button.resume:disabled {
  background: #9ca3af;
  cursor: not-allowed;
}

button.primary {
  background: #1d4ed8;
}

button.run {
  min-width: 160px;
  padding: 10px 16px;
  font-weight: 700;
}

button:disabled {
  background: #9ca3af;
  cursor: not-allowed;
}

.error {
  margin-top: 16px;
  color: #b91c1c;
  white-space: pre-wrap;
}

.progress-panel {
  margin-top: 20px;
  padding: 16px;
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
}

.progress-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  margin-bottom: 12px;
}

.progress-head > div {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.job-id {
  color: #6b7280;
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}

.progress-number {
  color: #1d4ed8;
  font-size: 20px;
}

.progress-track {
  height: 10px;
  overflow: hidden;
  background: #e5e7eb;
  border-radius: 999px;
}

.progress-bar {
  height: 100%;
  background: #2563eb;
  border-radius: inherit;
  transition: width 0.35s ease;
}

.progress-bar.failed {
  background: #dc2626;
}

.steps {
  display: grid;
  gap: 0;
  margin-top: 18px;
}

.step {
  display: flex;
  gap: 12px;
  padding: 12px 0;
  border-top: 1px solid #f1f5f9;
}

.step:first-child {
  border-top: 0;
}

.step-dot {
  flex: 0 0 auto;
  width: 12px;
  height: 12px;
  margin-top: 4px;
  border: 2px solid #cbd5e1;
  border-radius: 50%;
  background: #fff;
}

.step.running .step-dot {
  border-color: #2563eb;
  background: #2563eb;
  box-shadow: 0 0 0 4px #dbeafe;
}

.step.completed .step-dot {
  border-color: #16a34a;
  background: #16a34a;
}

.step.failed .step-dot {
  border-color: #dc2626;
  background: #dc2626;
}

.step-main {
  min-width: 0;
  flex: 1;
}

.step-title {
  display: flex;
  justify-content: space-between;
  gap: 12px;
}

.step-title span {
  color: #6b7280;
  font-size: 13px;
}

.step-error {
  margin-top: 8px;
  color: #b91c1c;
  font-size: 13px;
}

.step-result {
  margin-top: 10px;
}

.step-result summary {
  color: #2563eb;
  cursor: pointer;
  font-size: 13px;
}

.result-view {
  margin-top: 10px;
  padding: 12px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
}

.result-view p {
  margin: 0;
  color: #334155;
  font-size: 14px;
  line-height: 1.6;
}

.result-items {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 8px;
  margin-top: 12px;
}

.result-item {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 10px;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font-size: 13px;
}

.result-item span {
  color: #64748b;
}

.result-item strong {
  color: #0f172a;
  text-align: right;
  overflow-wrap: anywhere;
}

.result-item.ok strong {
  color: #15803d;
}

.result-item.bad strong {
  color: #b91c1c;
}

.result-item.muted strong {
  color: #64748b;
}

@media (max-width: 640px) {
  .progress-head,
  .step-title {
    align-items: flex-start;
  }

  .step-title {
    flex-direction: column;
    gap: 2px;
  }
}
</style>

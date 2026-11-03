<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api/endpoints'
import { getFriendlyError } from '../api/errors'
import ErrorBanner from '../components/ErrorBanner.vue'
import type { DashboardSummary } from '../types'

const data = ref<DashboardSummary | null>(null)
const error = ref('')

const s = (paths: string) =>
  `<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`

const stats = [
  {
    key: 'today_collected',
    label: '今日采集',
    tone: 'violet',
    desc: '单日新抓取素材',
    icon: s('<circle cx="12" cy="12" r="10"/><path d="M12 8v8"/><path d="m8 12 4 4 4-4"/>'),
  },
  {
    key: 'material_total',
    label: '素材总量',
    tone: 'blue',
    desc: '素材库累计',
    icon: s('<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M16 13H8"/><path d="M16 17H8"/>'),
  },
  {
    key: 'topic_total',
    label: '候选选题',
    tone: 'amber',
    desc: '待收录 / 已收录',
    icon: s('<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>'),
  },
  {
    key: 'article_total',
    label: '文章',
    tone: 'green',
    desc: '已生成文章数',
    icon: s('<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M16 13H8"/><path d="M16 17H8"/><path d="M10 9H8"/>'),
  },
  {
    key: 'publish_total',
    label: '发布',
    tone: 'indigo',
    desc: '累计发布/草稿',
    icon: s('<path d="m22 2-7 20-4-9-9-4z"/><path d="M22 2 11 13"/>'),
  },
  {
    key: 'gate_blocked',
    label: '闸门拦截',
    tone: 'red',
    desc: '被质量闸门拦截',
    icon: s('<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'),
  },
] as const

onMounted(async () => {
  try {
    const res: any = await api.dashboard()
    data.value = res.data
  } catch (e: any) {
    error.value = getFriendlyError(e, '概览数据加载失败，请稍后重试。')
  }
})
</script>

<template>
  <ErrorBanner :message="error" />
  <div v-if="data" class="grid">
    <div
      v-for="stat in stats"
      :key="stat.key"
      class="stat-card"
      :class="`tone-${stat.tone}`"
    >
      <div class="stat-icon" v-html="stat.icon"></div>
      <div class="stat-value">{{ data[stat.key] ?? '-' }}</div>
      <div class="stat-label">{{ stat.label }}</div>
      <div class="stat-desc">{{ stat.desc }}</div>
    </div>
  </div>
  <div v-else-if="!error" class="card loading">正在加载概览数据…</div>
</template>

<style scoped>
.grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 16px;
}

.stat-card {
  position: relative;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 18px;
  box-shadow: var(--shadow-sm);
  overflow: hidden;
  transition: transform 0.15s ease, box-shadow 0.15s ease;
}

.stat-card::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 4px;
  background: var(--stat-color);
  opacity: 0.85;
}

.stat-card:hover {
  transform: translateY(-2px);
  box-shadow: var(--shadow-md);
}

.stat-icon {
  width: 42px;
  height: 42px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  background: var(--stat-soft);
  color: var(--stat-color);
  margin-bottom: 14px;
}

.stat-value {
  font-size: 30px;
  font-weight: 700;
  line-height: 1.1;
  letter-spacing: -0.02em;
}

.stat-label {
  margin-top: 4px;
  font-size: 13px;
  font-weight: 600;
  color: var(--text);
}

.stat-desc {
  margin-top: 2px;
  font-size: 12px;
  color: var(--text-2);
}

.tone-violet { --stat-color: #7c3aed; --stat-soft: #f3e8ff; }
.tone-blue { --stat-color: #2563eb; --stat-soft: #dbeafe; }
.tone-amber { --stat-color: #d97706; --stat-soft: #fef3c7; }
.tone-green { --stat-color: #16a34a; --stat-soft: #dcfce7; }
.tone-indigo { --stat-color: #4f46e5; --stat-soft: #e0e7ff; }
.tone-red { --stat-color: #dc2626; --stat-soft: #fee2e2; }

.loading {
  color: var(--text-2);
  text-align: center;
  padding: 48px 0;
}
</style>

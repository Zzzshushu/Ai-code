<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '../api/endpoints'
import { getFriendlyError } from '../api/errors'
import DeleteConfirmDialog from '../components/DeleteConfirmDialog.vue'
import ErrorBanner from '../components/ErrorBanner.vue'
import type { Topic } from '../types'

const items = ref<Topic[]>([])
const status = ref('')
const feedback = ref<Record<number, string>>({})
const error = ref('')
const deleteTarget = ref<Topic | null>(null)
const deleteAllOpen = ref(false)
const deleting = ref(false)
let refreshTimer: number | null = null

async function load() {
  error.value = ''
  try {
    const res: any = await api.topics({ status: status.value || undefined })
    items.value = res.data.items
  } catch (e: any) {
    error.value = getFriendlyError(e, '选题加载失败，请稍后重试。')
  }
}

function startAutoRefresh() {
  if (refreshTimer !== null) window.clearInterval(refreshTimer)
  refreshTimer = window.setInterval(() => {
    if (!document.hidden) load()
  }, 5000)
}

function handleVisibilityChange() {
  if (!document.hidden) load()
}

onMounted(() => {
  load()
  startAutoRefresh()
  document.addEventListener('visibilitychange', handleVisibilityChange)
})

onBeforeUnmount(() => {
  if (refreshTimer !== null) window.clearInterval(refreshTimer)
  document.removeEventListener('visibilitychange', handleVisibilityChange)
})

async function sendFeedback(topic: Topic, value: string) {
  error.value = ''
  try {
    await api.topicFeedback(topic.id, value)
    feedback.value[topic.id] = value
    await load()
  } catch (e: any) {
    error.value = getFriendlyError(e, '选题反馈提交失败，请稍后重试。')
  }
}

async function confirmDelete() {
  if (!deleteTarget.value) return
  deleting.value = true
  error.value = ''
  try {
    await api.deleteTopic(deleteTarget.value.id)
    deleteTarget.value = null
    await load()
  } catch (e: any) {
    error.value = getFriendlyError(e, '选题删除失败，请稍后重试。')
    deleteTarget.value = null
  } finally {
    deleting.value = false
  }
}

async function confirmDeleteAll() {
  deleting.value = true
  error.value = ''
  try {
    await api.deleteAllTopics()
    deleteAllOpen.value = false
    await load()
  } catch (e: any) {
    error.value = getFriendlyError(e, '全部选题删除失败，请稍后重试。')
    deleteAllOpen.value = false
  } finally {
    deleting.value = false
  }
}

const statusLabels: Record<string, string> = {
  candidate: '候选',
  selected: '已收录',
  generated: '已生成',
  rejected: '不感兴趣',
}

function statusLabel(value: string) {
  return statusLabels[value] || value
}

function canFeedback(value: string) {
  return value === 'candidate' || value === 'generated'
}

function canReset(value: string) {
  return value === 'selected' || value === 'rejected'
}

function feedbackLabel(value: string) {
  const labels: Record<string, string> = {
    collect: '已收录',
    dislike: '已标记不感兴趣',
    reset: '已回退为候选',
  }
  return labels[value] || value
}
</script>

<template>
  <ErrorBanner :message="error" />
  <div class="filters">
    <div class="filter-group">
      <select v-model="status" @change="load">
        <option value="">全部选题</option>
        <option value="candidate">候选</option>
        <option value="selected">已收录</option>
        <option value="generated">已生成</option>
        <option value="rejected">不感兴趣</option>
      </select>
      <span class="count-chip">共 {{ items.length }} 个</span>
    </div>
    <button
      class="danger-text"
      :disabled="!items.length"
      @click="deleteAllOpen = true"
    >
      删除全部选题
    </button>
  </div>

  <div v-for="t in items" :key="t.id" class="card topic-card">
    <div class="title-row">
      <span class="status" :class="`status-${t.status}`">{{ statusLabel(t.status) }}</span>
      <strong class="title">{{ t.title }}</strong>
    </div>
    <div class="metrics">
      <span class="metric">
        <i>热度</i>
        <b>{{ t.heat_score ?? '-' }}</b>
      </span>
      <span class="metric">
        <i>匹配</i>
        <b>{{ t.match_score ?? '-' }}</b>
      </span>
    </div>
    <div class="reason">
      {{ t.recommend_reason || t.match_detail?.reason || '暂无推荐理由' }}
    </div>
    <div class="actions">
      <router-link
        v-if="t.status === 'generated' && t.article_id"
        :to="`/articles/${t.article_id}`"
        class="article-link"
      >
        查看文章
      </router-link>
      <template v-if="canFeedback(t.status)">
        <button @click="sendFeedback(t, 'collect')">收录为选题</button>
        <button class="ghost" @click="sendFeedback(t, 'dislike')">不感兴趣</button>
      </template>
      <button v-if="canReset(t.status)" class="ghost" @click="sendFeedback(t, 'reset')">
        回退为候选
      </button>
      <span v-if="feedback[t.id]" class="muted">已提交反馈：{{ feedbackLabel(feedback[t.id]) }}</span>
      <button class="danger-text" @click="deleteTarget = t">删除</button>
    </div>
  </div>
  <div v-if="!items.length" class="card empty">当前筛选条件下暂无选题</div>
  <DeleteConfirmDialog
    :open="Boolean(deleteTarget)"
    title="删除选题"
    :message="`确定删除选题“${deleteTarget?.title || '未命名选题'}”吗？${deleteTarget?.status === 'generated' ? '关联文章和发布记录会一并删除。' : ''}`"
    confirm-label="确认删除"
    :busy="deleting"
    @cancel="deleteTarget = null"
    @confirm="confirmDelete"
  />
  <DeleteConfirmDialog
    :open="deleteAllOpen"
    title="删除全部选题"
    message="这会删除全部选题，以及关联的文章和发布记录。此操作不可撤销。"
    confirm-label="删除全部选题"
    confirmation-phrase="删除全部选题"
    :busy="deleting"
    @cancel="deleteAllOpen = false"
    @confirm="confirmDeleteAll"
  />
</template>

<style scoped>
.filters {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 14px;
}

.filter-group {
  display: flex;
  align-items: center;
  gap: 10px;
}

.count-chip {
  color: var(--text-2);
  font-size: 12.5px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  padding: 4px 10px;
  border-radius: 999px;
}

.topic-card {
  transition: box-shadow 0.15s ease;
}

.topic-card:hover {
  box-shadow: var(--shadow-md);
}

.title-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.title {
  font-size: 15px;
  line-height: 1.5;
}

.metrics {
  display: flex;
  gap: 10px;
  margin-top: 12px;
}

.metric {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 11px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 8px;
  font-size: 13px;
}

.metric i {
  font-style: normal;
  color: var(--text-2);
  font-size: 12px;
}

.metric b {
  font-weight: 650;
}

.reason {
  margin-top: 12px;
  color: var(--text-2);
  font-size: 13px;
  line-height: 1.6;
  padding: 10px 12px;
  background: var(--bg);
  border-left: 3px solid var(--primary);
  border-radius: 0 8px 8px 0;
}

.actions {
  display: flex;
  gap: 8px;
  margin-top: 14px;
  align-items: center;
  flex-wrap: wrap;
}

.article-link {
  display: inline-flex;
  align-items: center;
  padding: 7px 12px;
  border-radius: 8px;
  background: var(--primary);
  color: #fff;
  font-size: 13px;
  font-weight: 500;
  text-decoration: none;
  transition: background 0.15s ease;
}

.article-link:hover {
  background: var(--primary-strong);
}

.empty {
  color: var(--text-2);
  text-align: center;
  padding: 48px 0;
}
</style>

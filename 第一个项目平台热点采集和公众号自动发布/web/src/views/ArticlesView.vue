<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api/endpoints'
import { getFriendlyError } from '../api/errors'
import DailyScopeBar from '../components/DailyScopeBar.vue'
import DeleteConfirmDialog from '../components/DeleteConfirmDialog.vue'
import ErrorBanner from '../components/ErrorBanner.vue'
import type { Article, DailyIndexItem } from '../types'
import { localDateString } from '../utils/date'

const items = ref<Article[]>([])
const total = ref(0)
const page = ref(1)
const size = 20
const gate_status = ref('')
const date = ref('')
const dates = ref<DailyIndexItem[]>([])
const error = ref('')
const deleteTarget = ref<Article | null>(null)
const deleteAllOpen = ref(false)
const deleting = ref(false)

async function load() {
  if (!date.value) return
  error.value = ''
  try {
    const res: any = await api.articles({
      gate_status: gate_status.value || undefined,
      date: date.value,
      page: page.value,
      size,
    })
    items.value = res.data.items
    total.value = res.data.total
  } catch (e: any) {
    error.value = getFriendlyError(e, '文章加载失败，请稍后重试。')
  }
}

async function initialize() {
  try {
    await refreshDates()
    const today = localDateString()
    date.value = dates.value.find((item) => item.date === today)?.date || dates.value[0]?.date || today
    await load()
  } catch (e: any) {
    error.value = getFriendlyError(e, '文章日期加载失败，请稍后重试。')
  }
}

async function refreshDates() {
  const res: any = await api.activityDates()
  dates.value = res.data.items
}

function changeDate() {
  page.value = 1
  load()
}

function prev() {
  if (page.value > 1) {
    page.value -= 1
    load()
  }
}

function next() {
  if (page.value * size < total.value) {
    page.value += 1
    load()
  }
}

async function confirmDelete() {
  if (!deleteTarget.value) return
  deleting.value = true
  error.value = ''
  try {
    await api.deleteArticle(deleteTarget.value.id)
    deleteTarget.value = null
    await refreshDates()
    if (items.value.length === 1 && page.value > 1) page.value -= 1
    await load()
  } catch (e: any) {
    error.value = getFriendlyError(e, '文章删除失败，请稍后重试。')
    deleteTarget.value = null
  } finally {
    deleting.value = false
  }
}

async function confirmDeleteAll() {
  deleting.value = true
  error.value = ''
  try {
    await api.deleteAllArticles()
    deleteAllOpen.value = false
    page.value = 1
    await refreshDates()
    await load()
  } catch (e: any) {
    error.value = getFriendlyError(e, '全部文章删除失败，请稍后重试。')
    deleteAllOpen.value = false
  } finally {
    deleting.value = false
  }
}

onMounted(initialize)
</script>

<template>
  <ErrorBanner :message="error" />
  <DailyScopeBar
    v-model="date"
    :dates="dates"
    metric="article_count"
    :total="total"
    @change="changeDate"
  />

  <div class="filters">
    <select v-model="gate_status" @change="page = 1; load()">
      <option value="">全部闸门状态</option>
      <option value="pending">待检查</option>
      <option value="passed">已通过</option>
      <option value="blocked">已拦截</option>
    </select>
    <span class="total">共 {{ total }} 篇</span>
    <button
      class="danger"
      :disabled="!dates.some((item) => item.article_count > 0)"
      @click="deleteAllOpen = true"
    >
      删除全部文章
    </button>
  </div>

  <table>
    <thead><tr><th>ID</th><th>标题</th><th>质量分</th><th>闸门</th><th>版本</th><th>创建时间</th><th>操作</th></tr></thead>
    <tbody>
      <tr v-for="a in items" :key="a.id">
        <td>{{ a.daily_id ?? a.id }}</td>
        <td><router-link :to="`/articles/${a.id}`">{{ a.title?.[0] || '-' }}</router-link></td>
        <td>{{ a.quality_score ?? '-' }}</td>
        <td>{{ a.gate_status }}</td>
        <td>v{{ a.version }}</td>
        <td>{{ a.created_at }}</td>
        <td><button class="ghost danger-text" @click="deleteTarget = a">删除</button></td>
      </tr>
    </tbody>
  </table>

  <div class="pager">
    <button :disabled="page <= 1" @click="prev">上一页</button>
    <span>第 {{ page }} 页</span>
    <button :disabled="page * size >= total" @click="next">下一页</button>
  </div>

  <DeleteConfirmDialog
    :open="Boolean(deleteTarget)"
    title="删除文章"
    :message="`确定删除文章“${deleteTarget?.title?.[0] || '未命名文章'}”吗？发布记录会一并删除。`"
    confirm-label="确认删除"
    :busy="deleting"
    @cancel="deleteTarget = null"
    @confirm="confirmDelete"
  />
  <DeleteConfirmDialog
    :open="deleteAllOpen"
    title="删除全部文章"
    message="这会删除全部文章和发布记录，对应选题会恢复为候选状态。此操作不可撤销。"
    confirm-label="删除全部文章"
    confirmation-phrase="删除全部文章"
    :busy="deleting"
    @cancel="deleteAllOpen = false"
    @confirm="confirmDeleteAll"
  />
</template>

<style scoped>
.filters { display: flex; gap: 8px; align-items: center; margin-bottom: 12px; }
.total { color: #6b7280; font-size: 13px; }
.pager { display: flex; gap: 8px; align-items: center; margin-top: 12px; }
button.danger { margin-left: auto; background: #dc2626; }
.danger-text { padding: 5px 9px; color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; }
</style>

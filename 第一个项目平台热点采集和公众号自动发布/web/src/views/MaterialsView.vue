<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api/endpoints'
import { getFriendlyError } from '../api/errors'
import DailyScopeBar from '../components/DailyScopeBar.vue'
import DeleteConfirmDialog from '../components/DeleteConfirmDialog.vue'
import ErrorBanner from '../components/ErrorBanner.vue'
import type { DailyIndexItem, Material } from '../types'
import { localDateString } from '../utils/date'

const items = ref<Material[]>([])
const total = ref(0)
const page = ref(1)
const size = 20
const platform = ref('')
const domain = ref('')
const date = ref('')
const dates = ref<DailyIndexItem[]>([])
const error = ref('')
const deleteTarget = ref<Material | null>(null)
const deleteAllOpen = ref(false)
const deleting = ref(false)

async function load() {
  if (!date.value) return
  error.value = ''
  try {
    const res: any = await api.materials({
      platform: platform.value || undefined,
      domain: domain.value || undefined,
      date: date.value,
      page: page.value,
      size,
    })
    items.value = res.data.items
    total.value = res.data.total
  } catch (e: any) {
    error.value = getFriendlyError(e, '素材加载失败，请稍后重试。')
  }
}

async function initialize() {
  try {
    await refreshDates()
    const today = localDateString()
    date.value = dates.value.find((item) => item.date === today)?.date || dates.value[0]?.date || today
    await load()
  } catch (e: any) {
    error.value = getFriendlyError(e, '素材日期加载失败，请稍后重试。')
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
    await api.deleteMaterial(deleteTarget.value.id)
    deleteTarget.value = null
    await refreshDates()
    if (items.value.length === 1 && page.value > 1) page.value -= 1
    await load()
  } catch (e: any) {
    error.value = getFriendlyError(e, '素材删除失败，请稍后重试。')
    deleteTarget.value = null
  } finally {
    deleting.value = false
  }
}

async function confirmDeleteAll() {
  deleting.value = true
  error.value = ''
  try {
    await api.deleteAllMaterials()
    deleteAllOpen.value = false
    page.value = 1
    await refreshDates()
    await load()
  } catch (e: any) {
    error.value = getFriendlyError(e, '全部素材删除失败，请稍后重试。')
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
    metric="material_count"
    :total="total"
    @change="changeDate"
  />

  <div class="filters">
    <select v-model="platform" @change="page = 1; load()">
      <option value="">全部平台</option>
      <option value="github">GitHub</option>
      <option value="v2ex">V2EX</option>
      <option value="bilibili">B 站</option>
      <option value="zhihu">知乎</option>
    </select>
    <input v-model="domain" placeholder="领域，如 AI/大模型" @keyup.enter="page = 1; load()" />
    <button @click="page = 1; load()">筛选</button>
    <span class="total">共 {{ total }} 条</span>
    <button
      class="danger"
      :disabled="!dates.some((item) => item.material_count > 0)"
      @click="deleteAllOpen = true"
    >
      删除全部素材
    </button>
  </div>

  <table>
    <thead><tr><th>ID</th><th>平台</th><th>标题</th><th>作者</th><th>热度</th><th>领域</th><th>匹配分</th><th>采集时间</th><th>操作</th></tr></thead>
    <tbody>
      <tr v-for="m in items" :key="m.id">
        <td>{{ m.daily_id ?? m.id }}</td>
        <td>{{ m.platform }}</td>
        <td><a :href="m.url" target="_blank">{{ m.title }}</a></td>
        <td>{{ m.author || '-' }}</td>
        <td>{{ Object.values(m.heat_metrics || {}).slice(0, 2).join(' / ') }}</td>
        <td>{{ m.domain || '-' }}</td>
        <td>{{ m.match_score ?? '-' }}</td>
        <td>{{ m.collected_at }}</td>
        <td><button class="ghost danger-text" @click="deleteTarget = m">删除</button></td>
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
    title="删除素材"
    :message="`确定删除素材“${deleteTarget?.title || ''}”吗？此操作不可撤销。`"
    confirm-label="确认删除"
    :busy="deleting"
    @cancel="deleteTarget = null"
    @confirm="confirmDelete"
  />
  <DeleteConfirmDialog
    :open="deleteAllOpen"
    title="删除全部素材"
    message="这会删除全部素材、过滤记录和选题中的素材引用。此操作不可撤销。"
    confirm-label="删除全部素材"
    confirmation-phrase="删除全部素材"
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

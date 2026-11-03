<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../api/endpoints'
import { getFriendlyError, humanizeErrorMessage } from '../api/errors'
import ErrorBanner from '../components/ErrorBanner.vue'
import type { PublishRecord } from '../types'

const items = ref<PublishRecord[]>([])
const error = ref('')
const sortDir = ref<'asc' | 'desc'>('desc')
const articleTitles = ref<Record<number, string>>({})

const orderedItems = computed(() =>
  [...items.value].sort((a, b) => (sortDir.value === 'asc' ? a.id - b.id : b.id - a.id)),
)

function toggleSort() {
  sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc'
}

function articleTitle(articleId: number) {
  return articleTitles.value[articleId] || `文章 #${articleId}`
}

const resultLabels: Record<string, string> = {
  success: '发布成功',
  pending: '等待重试',
  failed: '发布失败',
}

const typeLabels: Record<string, string> = {
  draft: '草稿箱',
  group: '群发',
}

function resultLabel(value: string | null) {
  return value ? resultLabels[value] || value : '等待处理'
}

function typeLabel(value: string) {
  return typeLabels[value] || value
}

function publishError(value?: string | null) {
  return humanizeErrorMessage(value, '无')
}

function formatTime(value?: string | null) {
  if (!value) return '-'
  return value.replace('T', ' ').slice(0, 16)
}

onMounted(async () => {
  try {
    const [pubRes, artRes]: any = await Promise.all([api.publishes(), api.articles({ size: 100 })])
    items.value = pubRes.data.items
    for (const article of artRes.data.items) {
      if (article?.id != null) {
        articleTitles.value[article.id] = article.title?.[0] || '未命名文章'
      }
    }
  } catch (e: any) {
    error.value = getFriendlyError(e, '发布记录加载失败，请稍后重试。')
  }
})
</script>

<template>
  <ErrorBanner :message="error" />
  <table>
    <thead>
      <tr>
        <th>
          <button class="sort-btn" @click="toggleSort">
            ID {{ sortDir === 'asc' ? '↑' : '↓' }}
          </button>
        </th>
        <th>文章</th>
        <th>类型</th>
        <th>计划时间</th>
        <th>发布时间</th>
        <th>结果</th>
        <th>错误说明</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="p in orderedItems" :key="p.id">
        <td>{{ p.id }}</td>
        <td>
          <router-link :to="`/articles/${p.article_id}`" class="article-link">
            {{ articleTitle(p.article_id) }}
          </router-link>
        </td>
        <td>{{ typeLabel(p.publish_type) }}</td>
        <td>{{ formatTime(p.scheduled_at) }}</td>
        <td>{{ formatTime(p.published_at) }}</td>
        <td>{{ resultLabel(p.result) }}</td>
        <td>{{ publishError(p.error_detail) }}</td>
      </tr>
    </tbody>
  </table>
</template>

<style scoped>
.sort-btn {
  padding: 2px 6px;
  background: transparent;
  color: var(--text);
  font-size: 12.5px;
  font-weight: 600;
}

.sort-btn:hover:not(:disabled) {
  background: var(--surface-2);
  box-shadow: none;
}

.article-link {
  display: inline-block;
  max-width: 420px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
  font-weight: 600;
  text-decoration: none;
}

.article-link:hover {
  text-decoration: underline;
}
</style>

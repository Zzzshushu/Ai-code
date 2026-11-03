<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api/endpoints'
import { getFriendlyError } from '../api/errors'
import type { Article } from '../types'

const route = useRoute()
const item = ref<Article | null>(null)
const error = ref('')

onMounted(async () => {
  try {
    const res: any = await api.article(Number(route.params.id))
    item.value = res.data
  } catch (e: any) {
    error.value = getFriendlyError(e, '文章加载失败，请稍后重试。')
  }
})
</script>

<template>
  <div v-if="error" class="card">{{ error }}</div>
  <div v-else-if="item" class="card article-detail">
    <h2>{{ item.title?.[0] || '未命名文章' }}</h2>
    <p class="muted">质量分 {{ item.quality_score ?? '-' }} · 闸门 {{ item.gate_status }} · v{{ item.version }}</p>
    <div class="body" v-html="item.content_html || item.content_md || '暂无正文'"></div>
  </div>
  <div v-else class="card">加载中...</div>
</template>

<style scoped>
.article-detail h2 { margin-top: 0; }
.muted { color: #6b7280; font-size: 13px; }
.body { line-height: 1.7; }
.body :deep(h1), .body :deep(h2) { margin-top: 0; }
</style>

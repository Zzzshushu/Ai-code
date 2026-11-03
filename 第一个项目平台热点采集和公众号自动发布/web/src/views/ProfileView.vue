<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api/endpoints'
import { getFriendlyError } from '../api/errors'
import ErrorBanner from '../components/ErrorBanner.vue'
import type { Profile } from '../types'

const p = ref<Profile | null>(null)
const versions = ref<Profile[]>([])
const saved = ref(false)
const error = ref('')

const includeText = ref('')
const excludeText = ref('')
const domainText = ref('{}')
const matchText = ref('{}')

function syncTexts() {
  includeText.value = (p.value?.include_keywords || []).join(', ')
  excludeText.value = (p.value?.exclude_keywords || []).join(', ')
  domainText.value = JSON.stringify(p.value?.domain_weights || {}, null, 2)
  matchText.value = JSON.stringify(p.value?.match_weights || {}, null, 2)
}

async function load() {
  try {
    const res: any = await api.profile()
    p.value = res.data
    syncTexts()
  } catch (e: any) {
    error.value = getFriendlyError(e, '定位配置加载失败，请稍后重试。')
  }
}

async function loadVersions() {
  try {
    const res: any = await api.profileVersions()
    versions.value = res.data?.items || []
  } catch (e: any) {
    error.value = getFriendlyError(e, '版本记录加载失败，请稍后重试。')
  }
}

onMounted(() => {
  load()
  loadVersions()
})

function parseJson(text: string, label: string) {
  try {
    return JSON.parse(text || '{}')
  } catch {
    error.value = `${label} JSON 格式错误`
    return null
  }
}

async function save() {
  if (!p.value) return
  const domain_weights = parseJson(domainText.value, '领域权重')
  const match_weights = parseJson(matchText.value, '匹配权重')
  if (domain_weights === null || match_weights === null) return
  try {
    await api.updateProfile({
      ...p.value,
      include_keywords: includeText.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean),
      exclude_keywords: excludeText.value.split(/[,，]/).map((s) => s.trim()).filter(Boolean),
      domain_weights,
      match_weights,
    })
    error.value = ''
    saved.value = true
    setTimeout(() => (saved.value = false), 1500)
    await load()
    await loadVersions()
  } catch (e: any) {
    error.value = getFriendlyError(e, '定位配置保存失败，请稍后重试。')
  }
}

async function aiSuggest() {
  if (!p.value) return
  try {
    const res: any = await api.aiSuggest(p.value.mission || '')
    p.value = { ...p.value, ...res.data }
    syncTexts()
    error.value = ''
  } catch (e: any) {
    error.value = getFriendlyError(e, 'AI 配置生成失败，请稍后重试。')
  }
}

async function rollback(version: number) {
  try {
    const res: any = await api.rollbackProfile(version)
    p.value = res.data
    syncTexts()
    error.value = ''
  } catch (e: any) {
    error.value = getFriendlyError(e, '版本回滚失败，请稍后重试。')
  }
}
</script>

<template>
  <div v-if="p">
    <ErrorBanner :message="error" />
    <div class="card">
      <div class="header">
        <strong>公众号定位设置</strong>
        <span class="muted">当前版本 v{{ p.version }}</span>
      </div>
      <label>一句话定位（mission）</label>
      <textarea v-model="p.mission" rows="3" style="width:100%"></textarea>
      <button class="ghost" style="margin-top:8px" @click="aiSuggest">✨ AI 帮我生成配置</button>

      <label>受众描述（audience）</label>
      <textarea v-model="p.audience" rows="2" style="width:100%"></textarea>

      <label>领域权重 JSON</label>
      <textarea v-model="domainText" rows="6" style="width:100%;font-family:monospace"></textarea>

      <label>三因子匹配权重 JSON</label>
      <textarea v-model="matchText" rows="5" style="width:100%;font-family:monospace"></textarea>

      <label>正向关键词（逗号分隔）</label>
      <input v-model="includeText" style="width:100%" />

      <label>排除关键词（逗号分隔）</label>
      <input v-model="excludeText" style="width:100%" />

      <label>匹配阈值 min_match_score</label>
      <input v-model.number="p.min_match_score" type="number" min="0" max="100" style="width:140px" />

      <div class="actions">
        <button @click="save">保存并生效</button>
        <span v-if="saved" class="ok">已保存</span>
      </div>
    </div>

    <div class="card">
      <strong>版本历史</strong>
      <table>
        <thead><tr><th>版本</th><th>定位描述</th><th>创建时间</th><th>操作</th></tr></thead>
        <tbody>
          <tr v-for="v in versions" :key="v.version">
            <td>v{{ v.version }}</td>
            <td>{{ v.mission || '-' }}</td>
            <td>{{ v.created_at || '-' }}</td>
            <td><button v-if="v.version !== p.version" @click="rollback(v.version)">回滚</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
label { display: block; margin: 12px 0 4px; font-weight: 600; }
.header { display: flex; justify-content: space-between; align-items: center; }
.muted { color: #6b7280; font-size: 13px; }
.actions { margin-top: 14px; display: flex; align-items: center; gap: 10px; }
.ghost { background: #f3f4f6; color: #111827; }
.ok { color: #16a34a; }
.err { color: #dc2626; }
</style>

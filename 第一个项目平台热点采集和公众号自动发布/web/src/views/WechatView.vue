<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api/endpoints'
import { getFriendlyError } from '../api/errors'
import ErrorBanner from '../components/ErrorBanner.vue'
import type { WechatConfig } from '../types'

const config = ref<WechatConfig | null>(null)
const appId = ref('')
const appSecret = ref('')
const publishMode = ref('draft')
const enabled = ref(true)
const message = ref('')
const error = ref('')
const testing = ref(false)
const saving = ref(false)

async function load() {
  const res: any = await api.wechatConfig()
  config.value = res.data
  appId.value = res.data.app_id || ''
  appSecret.value = ''
  publishMode.value = res.data.publish_mode || 'draft'
  enabled.value = !!res.data.enabled
}

onMounted(load)

async function save() {
  saving.value = true
  error.value = ''
  message.value = ''
  try {
    const res: any = await api.saveWechatConfig({
      app_id: appId.value,
      app_secret: appSecret.value || undefined,
      publish_mode: publishMode.value,
      enabled: enabled.value,
    })
    config.value = res.data
    appSecret.value = ''
    message.value = '配置已保存'
  } catch (e: any) {
    error.value = getFriendlyError(e, '微信配置保存失败，请稍后重试。')
  } finally {
    saving.value = false
  }
}

async function test() {
  testing.value = true
  error.value = ''
  message.value = ''
  try {
    const res: any = await api.testWechat()
    if (res.data?.ok) {
      message.value = '微信连接成功'
    } else {
      error.value = getFriendlyError(res.data, '微信连接失败，请检查配置后重试。')
    }
  } catch (e: any) {
    error.value = getFriendlyError(e, '微信连接测试失败，请稍后重试。')
  } finally {
    testing.value = false
  }
}
</script>

<template>
  <div v-if="config">
    <div class="card">
      <div class="header">
        <strong>微信公众号授权</strong>
        <span class="muted">{{ config.configured ? '已配置' : '未配置' }}</span>
      </div>

      <p class="tip">这里使用的是公众号 AppID/AppSecret。个人微信扫码无法用于公众号自动转发，需要在微信公众平台获取凭证。</p>
      <p class="tip">调用 access_token 和发布接口前，需要把后端出口 IP 添加到公众号的“设置与开发 → 基本配置 → IP 白名单”。</p>

      <label>AppID</label>
      <input v-model="appId" placeholder="wx1234567890abcdef" style="width:100%" />

      <label>AppSecret</label>
      <input v-model="appSecret" type="password" :placeholder="config.app_secret_set ? '已保存，留空则保持不变' : '请输入 AppSecret'" style="width:100%" />

      <label>发布模式</label>
      <select v-model="publishMode">
        <option value="draft">草稿箱（推荐）</option>
        <option value="group">群发（需认证服务号）</option>
      </select>

      <label class="check">
        <input v-model="enabled" type="checkbox" />
        启用自动发布
      </label>

      <div class="actions">
        <button :disabled="saving" @click="save">{{ saving ? '保存中...' : '保存配置' }}</button>
        <button class="ghost" :disabled="testing" @click="test">{{ testing ? '测试中...' : '测试微信连接' }}</button>
      </div>

      <p v-if="message" class="ok">{{ message }}</p>
      <ErrorBanner :message="error" />
    </div>
  </div>
</template>

<style scoped>
label { display: block; margin: 12px 0 4px; font-weight: 600; }
.header { display: flex; justify-content: space-between; align-items: center; }
.muted { color: #6b7280; font-size: 13px; }
.tip { color: #6b7280; font-size: 13px; background: #f9fafb; padding: 10px; border-radius: 6px; }
.actions { display: flex; gap: 10px; margin-top: 14px; }
.ghost { background: #f3f4f6; color: #111827; }
.ok { color: #16a34a; margin-top: 10px; }
.err { color: #dc2626; margin-top: 10px; }
.check { display: flex; gap: 8px; align-items: center; }
</style>

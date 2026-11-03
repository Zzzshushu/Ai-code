<script setup lang="ts">
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api/endpoints'
import { getFriendlyError } from '../api/errors'
import { setAuthToken } from '../auth'

const username = ref('admin')
const password = ref('admin123')
const error = ref('')
const submitting = ref(false)
const router = useRouter()

async function submit() {
  if (submitting.value) return
  submitting.value = true
  error.value = ''
  try {
    const res: any = await api.login({ username: username.value, password: password.value })
    setAuthToken(res.data.token)
    router.push('/')
  } catch (e: any) {
    error.value = getFriendlyError(e, '登录失败，请检查账号或密码。')
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="login">
    <div class="glow glow-a"></div>
    <div class="glow glow-b"></div>
    <form class="panel" @submit.prevent="submit">
      <div class="brand-mark">
        <svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor">
          <path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z" />
        </svg>
      </div>
      <h1>HotPress 运营看板</h1>
      <p class="sub">平台热点采集 · 公众号自动发布</p>

      <label class="field-label" for="username">账号</label>
      <input id="username" v-model="username" autocomplete="username" placeholder="请输入账号" />

      <label class="field-label" for="password">密码</label>
      <input id="password" v-model="password" type="password" autocomplete="current-password" placeholder="请输入密码" />

      <p v-if="error" class="err">{{ error }}</p>
      <button class="submit" type="submit" :disabled="submitting">
        {{ submitting ? '登录中…' : '登 录' }}
      </button>
    </form>
  </div>
</template>

<style scoped>
.login {
  position: relative;
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  background: linear-gradient(135deg, #0f172a 0%, #312e81 55%, #4f46e5 100%);
}

.glow {
  position: absolute;
  border-radius: 50%;
  filter: blur(90px);
  opacity: 0.5;
  pointer-events: none;
}

.glow-a {
  width: 420px;
  height: 420px;
  background: #7c3aed;
  top: -120px;
  left: -100px;
}

.glow-b {
  width: 380px;
  height: 380px;
  background: #f97316;
  bottom: -140px;
  right: -80px;
}

.panel {
  position: relative;
  width: 380px;
  background: rgba(255, 255, 255, 0.97);
  padding: 34px 32px 30px;
  border-radius: 18px;
  box-shadow: 0 24px 64px rgba(2, 6, 23, 0.5);
}

.brand-mark {
  width: 48px;
  height: 48px;
  margin: 0 auto 14px;
  border-radius: 14px;
  display: grid;
  place-items: center;
  color: #fff;
  background: linear-gradient(135deg, #f97316, #ef4444);
  box-shadow: 0 8px 20px rgba(239, 68, 68, 0.4);
}

h1 {
  margin: 0;
  font-size: 21px;
  text-align: center;
  letter-spacing: 0.01em;
}

.sub {
  margin: 6px 0 8px;
  text-align: center;
  color: var(--text-2);
  font-size: 13px;
}

.field-label {
  display: block;
  margin: 16px 0 6px;
  font-size: 13px;
  font-weight: 600;
}

input {
  width: 100%;
}

.submit {
  width: 100%;
  margin-top: 22px;
  padding: 11px 14px;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0.3em;
  background: linear-gradient(135deg, #4f46e5, #6d28d9);
}

.submit:hover:not(:disabled) {
  background: linear-gradient(135deg, #4338ca, #5b21b6);
  box-shadow: 0 8px 20px rgba(79, 70, 229, 0.35);
}

.err {
  color: var(--danger);
  font-size: 13px;
  margin: 14px 0 0;
  padding: 10px 12px;
  background: var(--danger-soft);
  border: 1px solid #fecaca;
  border-radius: 8px;
}
</style>

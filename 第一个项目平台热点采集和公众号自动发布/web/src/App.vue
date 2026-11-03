<script setup lang="ts">
import { useRoute, useRouter } from 'vue-router'
import { computed } from 'vue'
import { authToken, clearAuthToken } from './auth'

const route = useRoute()
const router = useRouter()
const title = computed(() => route.meta.title || 'HotPress')
const loggedIn = computed(() => Boolean(authToken.value))

const stroke = (paths: string) =>
  `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${paths}</svg>`

const navItems = [
  {
    path: '/pipeline',
    label: '一条龙',
    icon: stroke('<path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/>'),
  },
  {
    path: '/',
    label: '概览',
    icon: stroke(
      '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>'
    ),
  },
  {
    path: '/materials',
    label: '素材',
    icon: stroke(
      '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M16 13H8"/><path d="M16 17H8"/>'
    ),
  },
  {
    path: '/topics',
    label: '候选选题',
    icon: stroke(
      '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/><circle cx="12" cy="12" r="2"/>'
    ),
  },
  {
    path: '/articles',
    label: '文章',
    icon: stroke(
      '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M16 13H8"/><path d="M16 17H8"/><path d="M10 9H8"/>'
    ),
  },
  {
    path: '/publishes',
    label: '发布记录',
    icon: stroke('<path d="m22 2-7 20-4-9-9-4z"/><path d="M22 2 11 13"/>'),
  },
  {
    path: '/tasks',
    label: '任务运行',
    icon: stroke('<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>'),
  },
  {
    path: '/profile',
    label: '定位设置',
    icon: stroke(
      '<path d="M21 10c0 7-9 12-9 12s-9-5-9-12a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>'
    ),
  },
  {
    path: '/wechat',
    label: '微信发布',
    icon: stroke(
      '<path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/>'
    ),
  },
]

const flameIcon =
  '<svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></svg>'

function isActive(path: string) {
  if (path === '/') return route.path === '/'
  return route.path === path || route.path.startsWith(path + '/')
}

function logout() {
  clearAuthToken()
  router.push('/login')
}
</script>

<template>
  <div v-if="loggedIn" class="app">
    <aside class="sidebar">
      <div class="brand">
        <span class="brand-mark" v-html="flameIcon"></span>
        <div class="brand-text">
          <strong>HotPress</strong>
          <small>热点采集 · 自动发布</small>
        </div>
      </div>
      <nav class="nav">
        <router-link
          v-for="item in navItems"
          :key="item.path"
          :to="item.path"
          class="nav-item"
          :class="{ active: isActive(item.path) }"
        >
          <span class="nav-icon" v-html="item.icon"></span>
          <span>{{ item.label }}</span>
        </router-link>
      </nav>
      <div class="sidebar-foot">
        <button class="logout" @click="logout">退出登录</button>
      </div>
    </aside>
    <div class="main">
      <header class="topbar">
        <h1>{{ title }}</h1>
        <span class="topbar-tag">内部工具</span>
      </header>
      <main class="content">
        <router-view />
      </main>
    </div>
  </div>
  <div v-else class="login-shell">
    <router-view />
  </div>
</template>

<style>
.app {
  display: flex;
  min-height: 100vh;
}

.login-shell {
  min-height: 100vh;
}

/* ---------- 侧边栏 ---------- */
.sidebar {
  width: 230px;
  flex-shrink: 0;
  background: linear-gradient(180deg, #0f172a 0%, #1e293b 100%);
  color: #fff;
  display: flex;
  flex-direction: column;
  padding: 18px 12px 14px;
  position: sticky;
  top: 0;
  height: 100vh;
}

.brand {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 4px 8px 20px;
}

.brand-mark {
  width: 40px;
  height: 40px;
  border-radius: 12px;
  display: grid;
  place-items: center;
  color: #fff;
  background: linear-gradient(135deg, #f97316, #ef4444);
  box-shadow: 0 6px 16px rgba(239, 68, 68, 0.35);
}

.brand-text {
  display: flex;
  flex-direction: column;
  line-height: 1.3;
}

.brand-text strong {
  font-size: 17px;
  letter-spacing: 0.01em;
}

.brand-text small {
  color: #94a3b8;
  font-size: 11px;
}

.nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 11px;
  color: #94a3b8;
  text-decoration: none;
  font-size: 13.5px;
  padding: 10px 12px;
  border-radius: 9px;
  transition: background 0.15s ease, color 0.15s ease;
}

.nav-item .nav-icon {
  display: inline-flex;
  opacity: 0.85;
}

.nav-item:hover {
  background: rgba(255, 255, 255, 0.06);
  color: #e2e8f0;
}

.nav-item.active {
  background: linear-gradient(90deg, rgba(99, 102, 241, 0.4), rgba(99, 102, 241, 0.12));
  color: #fff;
  font-weight: 600;
}

.nav-item.active .nav-icon {
  opacity: 1;
}

.sidebar-foot {
  padding-top: 12px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}

.logout {
  width: 100%;
  background: rgba(255, 255, 255, 0.08);
  color: #cbd5e1;
  border-radius: 9px;
  padding: 9px 12px;
  font-size: 13px;
}

.logout:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.14);
  box-shadow: none;
}

/* ---------- 主区域 ---------- */
.main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.topbar {
  height: 60px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 28px;
  background: rgba(255, 255, 255, 0.82);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--border);
  position: sticky;
  top: 0;
  z-index: 10;
}

.topbar h1 {
  margin: 0;
  font-size: 17px;
  font-weight: 650;
}

.topbar-tag {
  color: var(--text-2);
  font-size: 12px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  padding: 4px 10px;
  border-radius: 999px;
}

.content {
  flex: 1;
  padding: 28px;
  max-width: 1400px;
  width: 100%;
  margin: 0 auto;
}
</style>

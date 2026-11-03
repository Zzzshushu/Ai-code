import { createRouter, createWebHistory } from 'vue-router'
import { getAuthToken } from '../auth'

const routes = [
  { path: '/pipeline', name: 'pipeline', component: () => import('../views/PipelineView.vue'), meta: { title: '一条龙' } },
  { path: '/login', name: 'login', component: () => import('../views/LoginView.vue'), meta: { title: '登录', public: true } },
  { path: '/', name: 'dashboard', component: () => import('../views/DashboardView.vue'), meta: { title: '概览' } },
  { path: '/materials', name: 'materials', component: () => import('../views/MaterialsView.vue'), meta: { title: '素材' } },
  { path: '/topics', name: 'topics', component: () => import('../views/TopicsView.vue'), meta: { title: '候选选题' } },
  { path: '/articles', name: 'articles', component: () => import('../views/ArticlesView.vue'), meta: { title: '文章' } },
  { path: '/articles/:id', name: 'article-detail', component: () => import('../views/ArticleDetailView.vue'), meta: { title: '文章详情' } },
  { path: '/publishes', name: 'publishes', component: () => import('../views/PublishesView.vue'), meta: { title: '发布记录' } },
  { path: '/tasks', name: 'tasks', component: () => import('../views/TasksView.vue'), meta: { title: '任务运行' } },
  { path: '/profile', name: 'profile', component: () => import('../views/ProfileView.vue'), meta: { title: '定位设置' } },
  { path: '/wechat', name: 'wechat', component: () => import('../views/WechatView.vue'), meta: { title: '微信发布' } },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach((to) => {
  const token = getAuthToken()
  if (to.meta.public) return true
  if (!token) return { path: '/login', query: { redirect: to.fullPath } }
  return true
})

export default router

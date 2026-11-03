/**
 * API 封装层：与后端 hotpress/controllers 全部路由一一对应
 * 页面只调用本模块，不直接写 wx.request。
 */
const request = require('./request')

const api = {
  // 鉴权
  login: (payload) => request.post('/auth/login', payload, { showError: false }),

  // 仪表盘
  dashboard: () => request.get('/dashboard/summary'),
  activityDates: (limit = 30) => request.get('/activity/dates', { limit }),

  // 素材
  materials: (params) => request.get('/materials', params || {}),
  deleteMaterial: (id) => request.del(`/materials/${id}`),
  deleteAllMaterials: () => request.del('/materials/all'),

  // 选题
  topics: (params) => request.get('/topics', params || {}),
  topicFeedback: (id, feedback) => request.post(`/topics/${id}/feedback`, { feedback }),
  deleteTopic: (id) => request.del(`/topics/${id}`),
  deleteAllTopics: () => request.del('/topics/all'),

  // 文章
  articles: (params) => request.get('/articles', params || {}),
  article: (id) => request.get(`/articles/${id}`),
  deleteArticle: (id) => request.del(`/articles/${id}`),
  deleteAllArticles: () => request.del('/articles/all'),

  // 发布记录
  publishes: (params) => request.get('/publishes', params || {}),

  // 任务记录
  tasks: (params) => request.get('/tasks', params || {}),

  // 管线
  runPipeline: (payload) => request.post('/pipeline/run', payload),
  pipelineStatus: (jobId) => request.get(`/pipeline/status/${jobId}`),
  pipelineActive: () => request.get('/pipeline/active'),
  pipelinePlatforms: () => request.get('/pipeline/platforms'),
  resumePlatform: (platform) => request.post(`/pipeline/platforms/${platform}/resume`),

  // 账号定位
  profile: () => request.get('/profile'),
  updateProfile: (payload) => request.put('/profile', payload),
  aiSuggest: (description) => request.post('/profile/ai-suggest', { description }),
  profileVersions: () => request.get('/profile/versions'),
  rollbackProfile: (version) => request.post(`/profile/${version}/rollback`),

  // 公众号配置
  wechatConfig: () => request.get('/wechat/config'),
  saveWechatConfig: (payload) => request.put('/wechat/config', payload),
  testWechat: () => request.post('/wechat/test'),
}

module.exports = api

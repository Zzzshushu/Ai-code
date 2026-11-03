import { http } from './http'
import { mockApi } from '../mock'

const useMock = import.meta.env.VITE_USE_MOCK === 'true'

export const api = useMock
  ? mockApi
  : {
      login: (payload: { username: string; password: string }) => http.post('/auth/login', payload),
      dashboard: () => http.get('/dashboard/summary'),
      activityDates: () => http.get('/activity/dates'),
      materials: (params?: Record<string, any>) => http.get('/materials', { params }),
      deleteMaterial: (id: number) => http.delete(`/materials/${id}`),
      deleteAllMaterials: () => http.delete('/materials/all'),
      topics: (params?: Record<string, any>) => http.get('/topics', { params }),
      topicFeedback: (id: number, feedback: string) => http.post(`/topics/${id}/feedback`, { feedback }),
      deleteTopic: (id: number) => http.delete(`/topics/${id}`),
      deleteAllTopics: () => http.delete('/topics/all'),
      articles: (params?: Record<string, any>) => http.get('/articles', { params }),
      article: (id: number) => http.get(`/articles/${id}`),
      deleteArticle: (id: number) => http.delete(`/articles/${id}`),
      deleteAllArticles: () => http.delete('/articles/all'),
      publishes: (params?: Record<string, any>) => http.get('/publishes', { params }),
      tasks: (params?: Record<string, any>) => http.get('/tasks', { params }),
      runPipeline: (payload: {
        stages?: string[]
        limit?: number
        top_n?: number
        platforms?: string[]
        min_match_score?: number | null
        generate_cover?: boolean
        continue_on_error?: boolean
        remark?: string
      }) =>
        http.post('/pipeline/run', payload),
      pipelineStatus: (jobId: string) => http.get(`/pipeline/status/${jobId}`),
      pipelineActive: () => http.get('/pipeline/active'),
      pipelinePlatforms: () => http.get('/pipeline/platforms'),
      resumePlatform: (platform: string) => http.post(`/pipeline/platforms/${platform}/resume`),
      profile: () => http.get('/profile'),
      updateProfile: (payload: any) => http.put('/profile', payload),
      profileVersions: () => http.get('/profile/versions'),
      aiSuggest: (description: string) => http.post('/profile/ai-suggest', { description }),
      rollbackProfile: (version: number) => http.post(`/profile/${version}/rollback`),
      taxonomy: () => http.get('/taxonomy'),
      wechatConfig: () => http.get('/wechat/config'),
      saveWechatConfig: (payload: any) => http.put('/wechat/config', payload),
      testWechat: () => http.post('/wechat/test'),
    }

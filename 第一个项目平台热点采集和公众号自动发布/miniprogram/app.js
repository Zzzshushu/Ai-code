/**
 * HotPress 小程序管理端
 * 本地联调：后端 uvicorn hotpress.api:app（默认 http://127.0.0.1:8000），
 * 登录后所有接口自动带 JWT（Authorization: Bearer）。
 */
const { BASE_URL } = require('./utils/request')
const { isLoggedIn } = require('./utils/auth')

App({
  globalData: {
    baseUrl: BASE_URL,
  },

  onLaunch() {
    if (!isLoggedIn()) {
      wx.reLaunch({ url: '/pages/login/login' })
    }
  },
})

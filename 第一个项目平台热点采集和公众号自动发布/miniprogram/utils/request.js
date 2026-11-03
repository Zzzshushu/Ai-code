/**
 * wx.request 封装：环境切换、JWT 注入、401 跳登录、统一错误提示
 *
 * 环境切换：
 *   - local: 本机后端（需在开发者工具「详情→本地设置」勾选「不校验合法域名」）
 *   - prod:  上线后的 HTTPS 域名（正式发布必须）
 */
const ENV = 'local'
const BASE_URLS = {
  local: 'http://127.0.0.1:8000',
  prod: 'https://your-domain.com',
}
const BASE_URL = BASE_URLS[ENV] || BASE_URLS.local

function humanizeStatus(statusCode) {
  if (statusCode === 400) return '请求参数不正确'
  if (statusCode === 404) return '数据不存在或已删除'
  if (statusCode === 422) return '提交内容不正确，请检查后重试'
  if (statusCode === 500) return '服务器处理失败，请稍后重试'
  return `请求失败（${statusCode}）`
}

function request(options) {
  const { url, method = 'GET', data = {}, showError = true } = options
  return new Promise((resolve, reject) => {
    const token = wx.getStorageSync('token')
    wx.request({
      url: BASE_URL + url,
      method,
      data,
      timeout: 20000,
      header: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data)
          return
        }
        // 登录失效：清 token 回登录页
        if (res.statusCode === 401 && url !== '/auth/login') {
          wx.removeStorageSync('token')
          if (showError) wx.showToast({ title: '登录已过期，请重新登录', icon: 'none' })
          setTimeout(() => wx.reLaunch({ url: '/pages/login/login' }), 800)
          reject(res.data || res)
          return
        }
        const detail = (res.data && res.data.detail) || humanizeStatus(res.statusCode)
        if (showError) wx.showToast({ title: String(detail).slice(0, 40), icon: 'none' })
        reject(res.data || res)
      },
      fail(err) {
        const msg = (err.errMsg || '').includes('timeout')
          ? '请求超时，请检查后端服务'
          : '无法连接服务器，请确认后端已启动（127.0.0.1:8000）'
        if (showError) wx.showToast({ title: msg, icon: 'none' })
        reject(err)
      },
    })
  })
}

module.exports = {
  ENV,
  BASE_URL,
  BASE_URLS,
  get: (url, data, opts) => request({ url, method: 'GET', data, ...opts }),
  post: (url, data, opts) => request({ url, method: 'POST', data, ...opts }),
  put: (url, data, opts) => request({ url, method: 'PUT', data, ...opts }),
  del: (url, data, opts) => request({ url, method: 'DELETE', data, ...opts }),
}

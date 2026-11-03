const api = require('../../utils/api')
const { setToken } = require('../../utils/auth')
const { BASE_URL, ENV } = require('../../utils/request')

Page({
  data: {
    username: '',
    password: '',
    baseUrl: BASE_URL,
    env: ENV,
    loading: false,
  },

  onInputUsername(e) {
    this.setData({ username: e.detail.value })
  },

  onInputPassword(e) {
    this.setData({ password: e.detail.value })
  },

  async onLogin() {
    const { username, password } = this.data
    if (!username || !password) {
      wx.showToast({ title: '请输入账号和密码', icon: 'none' })
      return
    }
    this.setData({ loading: true })
    try {
      const res = await api.login({ username, password })
      setToken(res.token)
      wx.showToast({ title: '登录成功', icon: 'success' })
      setTimeout(() => wx.switchTab({ url: '/pages/dashboard/dashboard' }), 500)
    } catch (err) {
      const detail = (err && err.detail) || '登录失败，请检查账号密码'
      wx.showToast({ title: String(detail).slice(0, 40), icon: 'none' })
    } finally {
      this.setData({ loading: false })
    }
  },
})

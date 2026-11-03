const api = require('../../utils/api')

Page({
  data: {
    status: null,
    appId: '',
    appSecret: '',
    publishMode: 'draft',
    enabled: true,
    loading: false,
  },

  onShow() {
    if (!require('../../utils/auth').requireLogin()) return
    this._load()
  },

  async _load() {
    this.setData({ loading: true })
    try {
      const config = await api.wechatConfig()
      this.setData({
        status: config,
        appId: config.app_id || '',
        appSecret: '',
        publishMode: config.publish_mode || 'draft',
        enabled: !!config.enabled,
      })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  onAppId(e) {
    this.setData({ appId: e.detail.value })
  },

  onAppSecret(e) {
    this.setData({ appSecret: e.detail.value })
  },

  onMode(e) {
    this.setData({ publishMode: e.detail.value })
  },

  onEnabled(e) {
    this.setData({ enabled: e.detail.value })
  },

  async onSave() {
    this.setData({ loading: true })
    try {
      await api.saveWechatConfig({
        app_id: this.data.appId,
        app_secret: this.data.appSecret,
        publish_mode: this.data.publishMode,
        enabled: this.data.enabled,
      })
      wx.showToast({ title: '已保存', icon: 'success' })
      this._load()
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  async onTest() {
    this.setData({ loading: true })
    try {
      const res = await api.testWechat()
      wx.showToast({ title: res.ok ? '连接成功' : (res.reason || '连接失败'), icon: 'none' })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },
})

const api = require('../../utils/api')

Page({
  data: {
    items: [],
    page: 1,
    hasMore: true,
    loading: false,
  },

  onShow() {
    if (!require('../../utils/auth').requireLogin()) return
    this._reload()
  },

  onPullDownRefresh() {
    this._reload().then(() => wx.stopPullDownRefresh())
  },

  onReachBottom() {
    if (this.data.hasMore && !this.data.loading) {
      this._load(this.data.page + 1)
    }
  },

  async _reload() {
    this.setData({ items: [], page: 1, hasMore: true })
    await this._load(1)
  },

  async _load(page) {
    this.setData({ loading: true })
    try {
      const res = await api.publishes({ page, size: 20 })
      const items = (res.items || []).map((item) => ({
        ...item,
        resultLabel: { success: '成功', failed: '失败', pending: '待发布' }[item.result] || item.result,
      }))
      const merged = page === 1 ? items : this.data.items.concat(items)
      this.setData({ items: merged, page, hasMore: merged.length < res.total })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },
})

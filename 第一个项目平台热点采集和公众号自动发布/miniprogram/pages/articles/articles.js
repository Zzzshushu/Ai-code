const api = require('../../utils/api')

const GATE_TABS = [
  { key: '', label: '全部' },
  { key: 'pending', label: '待闸门' },
  { key: 'passed', label: '已通过' },
  { key: 'blocked', label: '已拦截' },
]

Page({
  data: {
    tabs: GATE_TABS,
    activeTab: '',
    items: [],
    total: 0,
    page: 1,
    size: 20,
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

  switchTab(e) {
    this.setData({ activeTab: e.currentTarget.dataset.key })
    this._reload()
  },

  async _reload() {
    this.setData({ items: [], page: 1, hasMore: true })
    await this._load(1)
  },

  async _load(page) {
    this.setData({ loading: true })
    try {
      const res = await api.articles({
        gate_status: this.data.activeTab || undefined,
        page,
        size: this.data.size,
      })
      const items = (res.items || []).map((item) => ({
        ...item,
        titleText: Array.isArray(item.title) ? (item.title[0] || '未命名文章') : item.title,
        statusLabel: { pending: '待闸门', passed: '已通过', blocked: '已拦截' }[item.gate_status] || item.gate_status,
      }))
      const merged = page === 1 ? items : this.data.items.concat(items)
      this.setData({ items: merged, total: res.total, page, hasMore: merged.length < res.total })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  goDetail(e) {
    wx.navigateTo({ url: `/pages/articles/detail?id=${e.currentTarget.dataset.id}` })
  },
})

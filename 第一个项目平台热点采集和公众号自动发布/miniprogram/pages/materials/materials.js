const api = require('../../utils/api')

const PLATFORM_TABS = [
  { key: '', label: '全部' },
  { key: 'github', label: 'GitHub' },
  { key: 'v2ex', label: 'V2EX' },
  { key: 'bilibili', label: 'B站' },
  { key: 'zhihu', label: '知乎' },
]

Page({
  data: {
    tabs: PLATFORM_TABS,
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
      const res = await api.materials({
        platform: this.data.activeTab || undefined,
        page,
        size: this.data.size,
      })
      const merged = page === 1 ? res.items : this.data.items.concat(res.items)
      this.setData({ items: merged, total: res.total, page, hasMore: merged.length < res.total })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  onDelete(e) {
    const { id, title } = e.currentTarget.dataset
    wx.showModal({
      title: '删除素材',
      content: `确定删除「${title || id}」？`,
      confirmColor: '#dc2626',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await api.deleteMaterial(id)
          wx.showToast({ title: '已删除', icon: 'success' })
          this._reload()
        } catch (err) {
          // 错误提示已由 request 层处理
        }
      },
    })
  },

  onDeleteAll() {
    wx.showModal({
      title: '清空素材',
      content: '确定删除全部素材？此操作不可恢复。',
      confirmColor: '#dc2626',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await api.deleteAllMaterials()
          wx.showToast({ title: '已清空', icon: 'success' })
          this._reload()
        } catch (err) {
          // 错误提示已由 request 层处理
        }
      },
    })
  },
})

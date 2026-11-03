const api = require('../../utils/api')

const STATUS_TABS = [
  { key: '', label: '全部' },
  { key: 'candidate', label: '候选' },
  { key: 'selected', label: '已收录' },
  { key: 'generated', label: '已生成' },
  { key: 'rejected', label: '不感兴趣' },
]

Page({
  data: {
    tabs: STATUS_TABS,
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
    const key = e.currentTarget.dataset.key
    this.setData({ activeTab: key })
    this._reload()
  },

  async _reload() {
    this.setData({ items: [], page: 1, hasMore: true })
    await this._load(1)
  },

  async _load(page) {
    this.setData({ loading: true })
    try {
      const res = await api.topics({
        status: this.data.activeTab || undefined,
        page,
        size: this.data.size,
      })
      const items = page === 1 ? res.items : this.data.items.concat(res.items)
      this.setData({
        items,
        total: res.total,
        page,
        hasMore: items.length < res.total,
      })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  async onFeedback(e) {
    const { id, feedback } = e.currentTarget.dataset
    const labels = { collect: '已收录', dislike: '已标记不感兴趣', reset: '已回退为候选' }
    try {
      await api.topicFeedback(id, feedback)
      wx.showToast({ title: labels[feedback] || '操作成功', icon: 'success' })
      this._reload()
    } catch (err) {
      // 错误提示已由 request 层处理
    }
  },

  onDelete(e) {
    const { id, title } = e.currentTarget.dataset
    wx.showModal({
      title: '删除选题',
      content: `确定删除「${title || id}」？关联文章和发布记录会一起删除。`,
      confirmColor: '#dc2626',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await api.deleteTopic(id)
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
      title: '清空选题',
      content: '确定删除全部选题？此操作不可恢复。',
      confirmColor: '#dc2626',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await api.deleteAllTopics()
          wx.showToast({ title: '已清空', icon: 'success' })
          this._reload()
        } catch (err) {
          // 错误提示已由 request 层处理
        }
      },
    })
  },
})

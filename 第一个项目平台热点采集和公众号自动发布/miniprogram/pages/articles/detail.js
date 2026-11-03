const api = require('../../../utils/api')

Page({
  data: {
    id: null,
    article: null,
    htmlNodes: [],
    loading: true,
  },

  onLoad(options) {
    this.setData({ id: options.id })
  },

  onShow() {
    if (!require('../../../utils/auth').requireLogin()) return
    this._load()
  },

  async _load() {
    this.setData({ loading: true })
    try {
      const row = await api.article(this.data.id)
      const article = {
        ...row,
        titleText: Array.isArray(row.title) ? (row.title[0] || '未命名文章') : row.title,
        statusLabel: { pending: '待闸门', passed: '已通过', blocked: '已拦截' }[row.gate_status] || row.gate_status,
      }
      this.setData({ article, htmlNodes: article.content_html || '' })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  onDelete() {
    wx.showModal({
      title: '删除文章',
      content: '确定删除这篇文章？关联的发布记录会一起删除。',
      confirmColor: '#dc2626',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await api.deleteArticle(this.data.id)
          wx.showToast({ title: '已删除', icon: 'success' })
          setTimeout(() => wx.navigateBack(), 500)
        } catch (err) {
          // 错误提示已由 request 层处理
        }
      },
    })
  },
})

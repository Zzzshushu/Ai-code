const api = require('../../utils/api')

Page({
  data: {
    stats: [],
    activities: [],
    loading: true,
  },

  onShow() {
    if (!require('../../utils/auth').requireLogin()) return
    this._load()
  },

  async _load() {
    this.setData({ loading: true })
    try {
      const [summary, activity] = await Promise.all([
        api.dashboard(),
        api.activityDates(30),
      ])
      this.setData({
        stats: [
          { label: '素材总数', value: summary.material_total || 0 },
          { label: '选题总数', value: summary.topic_total || 0 },
          { label: '文章总数', value: summary.article_total || 0 },
          { label: '发布总数', value: summary.publish_total || 0 },
          { label: '今日采集', value: summary.today_collected || 0 },
          { label: '闸门拦截', value: summary.gate_blocked || 0 },
        ],
        activities: (activity.items || []).slice(0, 10),
      })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  onPullDownRefresh() {
    this._load().then(() => wx.stopPullDownRefresh())
  },

  go(e) {
    const url = e.currentTarget.dataset.url
    wx.navigateTo({ url })
  },
})

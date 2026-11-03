const api = require('../../utils/api')

Page({
  data: {
    stageList: [
      { key: 'collect', label: '采集素材', checked: true },
      { key: 'analysis', label: '热点分析', checked: true },
      { key: 'content', label: '生成+闸门+发布', checked: false },
    ],
    limit: '20',
    topN: '3',
    remark: '',
    running: null,       // 当前任务快照
    platforms: [],       // 各采集平台状态
    loading: false,
  },

  onShow() {
    if (!require('../../utils/auth').requireLogin()) return
    this._loadPlatforms()
    api.pipelineActive()
      .then((res) => {
        if (res.job && res.job.status === 'running') {
          this.setData({ running: res.job })
          this._startPolling(res.job.job_id)
        }
      })
      .catch(() => {})
  },

  onHide() {
    this._stopPolling()
  },

  onUnload() {
    this._stopPolling()
  },

  onPullDownRefresh() {
    this._loadPlatforms().then(() => wx.stopPullDownRefresh())
  },

  toggleStage(e) {
    const index = e.currentTarget.dataset.index
    const key = `stageList[${index}].checked`
    this.setData({ [key]: !this.data.stageList[index].checked })
  },

  onLimit(e) {
    this.setData({ limit: e.detail.value })
  },

  onTopN(e) {
    this.setData({ topN: e.detail.value })
  },

  onRemark(e) {
    this.setData({ remark: e.detail.value })
  },

  async onRun() {
    if (this.data.loading) return
    const stages = this.data.stageList.filter((s) => s.checked).map((s) => s.key)
    if (!stages.length) {
      wx.showToast({ title: '请至少选择一个步骤', icon: 'none' })
      return
    }
    this.setData({ loading: true })
    try {
      const res = await api.runPipeline({
        stages,
        limit: parseInt(this.data.limit, 10) || 20,
        top_n: parseInt(this.data.topN, 10) || 3,
        remark: this.data.remark,
      })
      wx.showToast({ title: '已启动，任务 ' + res.job_id.slice(0, 8), icon: 'none' })
      this._startPolling(res.job_id)
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  _startPolling(jobId) {
    this._stopPolling()
    const timer = setInterval(() => {
      api.pipelineStatus(jobId)
        .then((snapshot) => {
          this.setData({ running: snapshot })
          if (snapshot.status === 'completed' || snapshot.status === 'failed') {
            this._stopPolling()
          }
        })
        .catch(() => {})
    }, 2000)
    this._timer = timer
  },

  _stopPolling() {
    if (this._timer) {
      clearInterval(this._timer)
      this._timer = null
    }
  },

  async _loadPlatforms() {
    try {
      const res = await api.pipelinePlatforms()
      this.setData({ platforms: res.items || [] })
    } catch (err) {
      // 错误提示已由 request 层处理
    }
  },

  async onResumePlatform(e) {
    const platform = e.currentTarget.dataset.platform
    try {
      await api.resumePlatform(platform)
      wx.showToast({ title: `已恢复 ${platform}`, icon: 'success' })
      this._loadPlatforms()
    } catch (err) {
      // 错误提示已由 request 层处理
    }
  },
})

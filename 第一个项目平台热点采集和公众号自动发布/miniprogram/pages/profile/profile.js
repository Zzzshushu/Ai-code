const api = require('../../utils/api')

Page({
  data: {
    profile: null,
    edit: {
      mission: '',
      audience: '',
      includeKeywords: '',
      excludeKeywords: '',
      minMatchScore: '60',
    },
    suggestText: '',
    versions: [],
    loading: false,
  },

  onShow() {
    if (!require('../../utils/auth').requireLogin()) return
    this._load()
  },

  async _load() {
    this.setData({ loading: true })
    try {
      const [profile, versions] = await Promise.all([
        api.profile(),
        api.profileVersions(),
      ])
      this.setData({
        profile,
        versions: versions.items || [],
        edit: {
          mission: profile.mission || '',
          audience: profile.audience || '',
          includeKeywords: (profile.include_keywords || []).join(', '),
          excludeKeywords: (profile.exclude_keywords || []).join(', '),
          minMatchScore: String(profile.min_match_score || 60),
        },
      })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  onInput(e) {
    const { field } = e.currentTarget.dataset
    this.setData({ [`edit.${field}`]: e.detail.value })
  },

  onSuggestInput(e) {
    this.setData({ suggestText: e.detail.value })
  },

  async onAiSuggest() {
    if (!this.data.suggestText.trim()) {
      wx.showToast({ title: '请先输入账号描述', icon: 'none' })
      return
    }
    this.setData({ loading: true })
    try {
      const suggestion = await api.aiSuggest(this.data.suggestText)
      this.setData({
        edit: {
          mission: suggestion.mission || '',
          audience: suggestion.audience || '',
          includeKeywords: (suggestion.include_keywords || []).join(', '),
          excludeKeywords: (suggestion.exclude_keywords || []).join(', '),
          minMatchScore: String(suggestion.min_match_score || 60),
        },
      })
      wx.showToast({ title: 'AI 建议已生成，可修改后保存', icon: 'none' })
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  async onSave() {
    const { edit, profile } = this.data
    const base = profile || {}
    this.setData({ loading: true })
    try {
      await api.updateProfile({
        mission: edit.mission,
        audience: edit.audience,
        include_keywords: edit.includeKeywords.split(',').map((s) => s.trim()).filter(Boolean),
        exclude_keywords: edit.excludeKeywords.split(',').map((s) => s.trim()).filter(Boolean),
        min_match_score: parseFloat(edit.minMatchScore) || 60,
        domain_weights: base.domain_weights || {},
        match_weights: base.match_weights || {},
      })
      wx.showToast({ title: '已保存为新版本', icon: 'success' })
      this._load()
    } catch (err) {
      // 错误提示已由 request 层处理
    } finally {
      this.setData({ loading: false })
    }
  },

  onRollback(e) {
    const version = e.currentTarget.dataset.version
    wx.showModal({
      title: '回滚版本',
      content: `将 v${version} 的内容保存为新的启用版本？`,
      success: async (res) => {
        if (!res.confirm) return
        try {
          await api.rollbackProfile(version)
          wx.showToast({ title: '已回滚', icon: 'success' })
          this._load()
        } catch (err) {
          // 错误提示已由 request 层处理
        }
      },
    })
  },
})

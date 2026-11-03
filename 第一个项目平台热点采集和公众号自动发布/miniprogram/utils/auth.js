/** 登录态管理：token 存本地 storage */
function getToken() {
  return wx.getStorageSync('token') || ''
}

function setToken(token) {
  wx.setStorageSync('token', token)
}

function clearToken() {
  wx.removeStorageSync('token')
}

function isLoggedIn() {
  return !!getToken()
}

function requireLogin() {
  if (!isLoggedIn()) {
    wx.reLaunch({ url: '/pages/login/login' })
    return false
  }
  return true
}

module.exports = { getToken, setToken, clearToken, isLoggedIn, requireLogin }

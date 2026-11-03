const FIELD_LABELS: Record<string, string> = {
  username: '账号',
  password: '密码',
  page: '页码',
  size: '每页数量',
  date: '日期',
  stages: '执行步骤',
  limit: '采集数量',
  top_n: '选题数量',
}

function humanizeText(value: unknown, fallback: string) {
  const text = String(value || '').trim()
  if (!text) return fallback

  if (/10013|访问权限不允许/i.test(text)) {
    return '当前运行环境禁止访问外网。请从普通终端启动后端，或配置网络代理后重试。'
  }
  if (/40164|IP 白名单/i.test(text)) {
    const ip = text.match(/(\d{1,3}(?:\.\d{1,3}){3})/)?.[1]
    return ip
      ? `当前出口 IP ${ip} 未加入公众号 IP 白名单。请到微信公众平台的“基本配置”中添加后重新测试。`
      : '当前出口 IP 未加入公众号 IP 白名单，请到微信公众平台的基本配置中添加后重试。'
  }
  if (/timed out|timeout|超时/i.test(text)) {
    return '连接超时，请检查网络或代理后重试。'
  }
  if (/max retries exceeded|failed to establish|newconnectionerror|connection refused|无法连接/i.test(text)) {
    return '暂时无法连接外部服务，请检查网络或代理后重试。'
  }
  if (/https?connectionpool|traceback|jsondecodeerror|stack trace/i.test(text)) {
    return '网络或数据服务异常，请稍后重试。'
  }
  if (/internal server error/i.test(text)) {
    return '服务器处理失败，请稍后重试。'
  }

  return text
}

function validationMessage(detail: unknown[], fallback: string) {
  const first = detail[0] as any
  const location = Array.isArray(first?.loc) ? first.loc : []
  const field = location.find((item: unknown) => typeof item === 'string' && item !== 'body')
  const label = FIELD_LABELS[field] || '填写内容'
  const type = String(first?.type || '')
  if (type.includes('missing')) return `请填写${label}。`
  if (type.includes('date')) return `${label}格式不正确，请重新选择。`
  if (type.includes('int') || type.includes('number')) return `${label}必须是有效数字。`
  return `${label}不正确，请检查后重试。`
}

export function getFriendlyError(error: any, fallback = '操作失败，请稍后重试。') {
  const status = error?.response?.status
  const detail = error?.response?.data?.detail

  if (Array.isArray(detail)) return validationMessage(detail, fallback)
  if (typeof detail === 'string' && detail.trim()) return humanizeText(detail, fallback)
  if (error?.response?.data?.reason) {
    return humanizeText(error.response.data.reason, fallback)
  }
  if (typeof error?.reason === 'string' && error.reason.trim()) {
    return humanizeText(error.reason, fallback)
  }
  if (error?.code === 'ECONNABORTED' || error?.code === 'ETIMEDOUT') {
    return '请求超时，请检查网络后重试。'
  }
  if (!error?.response && /network error|failed to fetch|err_network/i.test(String(error?.message || ''))) {
    return '无法连接后端服务，请确认服务已启动后重试。'
  }
  if (status === 401) return '登录状态已失效，请重新登录。'
  if (status === 403) return '当前账号没有执行此操作的权限。'
  if (status === 404) return '请求的内容不存在或已经被删除。'
  if (status === 422) return '提交的数据格式不正确，请检查后重试。'
  if (status && status >= 500) return '服务器处理失败，请稍后重试。'

  return humanizeText(error?.message, fallback)
}

export function humanizeErrorMessage(value: unknown, fallback = '出现异常，请稍后重试。') {
  return humanizeText(value, fallback)
}

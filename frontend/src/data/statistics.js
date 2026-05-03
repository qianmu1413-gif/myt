import axios from 'axios'

const normalizeApiErrorMessage = (error, fallback = '接口请求失败') => {
  const detail = error?.response?.data?.detail
  if (Array.isArray(detail) && detail.length) {
    return detail.map((item) => item?.msg || item?.message || String(item)).join('；')
  }
  if (typeof detail === 'string' && detail.trim()) {
    return detail.trim()
  }

  const status = Number(error?.response?.status || 0)
  if (status >= 500) {
    return `${fallback}，服务暂时不可用，请稍后重试`
  }
  if (status === 404) {
    return `${fallback}，未找到对应资源`
  }
  if (status === 401 || status === 403) {
    return `${fallback}，当前没有访问权限`
  }

  const message = String(error?.message || '').trim()
  if (/network error/i.test(message)) {
    return `${fallback}，网络连接异常`
  }
  if (message && !/request failed with status code/i.test(message)) {
    return message
  }
  return fallback
}

export const buildFallbackOverview = () => {
  return {
    metrics: {
      total_devices: 0,
      online_devices: 0,
      busy_devices: 0,
      abnormal_devices: 0,
      online_rate: 0,
      total_accounts: 0,
      active_accounts: 0,
      pending_accounts: 0,
      high_risk_accounts: 0,
      active_rate: 0,
      high_risk_rate: 0,
      task_total: 0,
      task_running: 0,
      task_queued: 0,
      task_failed: 0,
      task_completed: 0,
      task_success_total: 0
    },
    trends: {
      online: {
        days: [],
        values: [],
        mode: 'empty'
      },
      tasks: {
        days: [],
        success: [],
        failed: []
      }
    },
    region_share: [],
    risk_rows: [],
    group_summary: [],
    alerts: [],
    activity_feed: [],
    recent_tasks: []
  }
}

export const fetchStatisticsOverview = async () => {
  try {
    const response = await axios.get('/api/v1/statistics/overview')

    return {
      data: response.data.data || buildFallbackOverview(),
      source: 'api'
    }
  } catch (error) {
    return {
      data: buildFallbackOverview(),
      source: 'error',
      error,
      message: normalizeApiErrorMessage(error, '统计接口请求失败')
    }
  }
}

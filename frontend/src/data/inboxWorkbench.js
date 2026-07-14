import axios from 'axios'
import dayjs from 'dayjs'
import { normalizeBusinessDisplayName } from './controlCenter'

const INVALID_TEXT_SET = new Set(['null', 'none', 'undefined', 'nan'])
const ISO_WITHOUT_TIMEZONE_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/
const SQLITE_DATETIME_RE = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?$/

const normalizeMessageDateValue = (value) => {
  const text = normalizeText(value)
  if (!text) {
    return null
  }
  if (ISO_WITHOUT_TIMEZONE_RE.test(text)) {
    return `${text}Z`
  }
  if (SQLITE_DATETIME_RE.test(text)) {
    return `${text.replace(' ', 'T')}Z`
  }
  return text
}

const parseMessageDate = (value) => {
  const normalized = normalizeMessageDateValue(value)
  return normalized ? dayjs(normalized) : dayjs.invalid()
}

export const normalizeText = (value) => {
  let text = String(value ?? '').trim()
  if (!text) {
    return ''
  }
  const wrappedMatch = text.match(/^(?:String|CharSequence|Boolean|Integer|Long)\s*\((.*)\)$/i)
  if (wrappedMatch) {
    text = wrappedMatch[1].trim()
  }
  return INVALID_TEXT_SET.has(text.toLowerCase()) ? '' : text
}

export const formatMessageTime = (value, template = 'MM-DD HH:mm') => {
  if (!value) {
    return '--'
  }
  const parsed = parseMessageDate(value)
  return parsed.isValid() ? parsed.format(template) : '--'
}

export const formatMessageRelative = (value) => {
  if (!value) {
    return '未同步'
  }

  const now = dayjs()
  const target = parseMessageDate(value)
  if (!target.isValid()) {
    return '未同步'
  }
  const diffMinutes = now.diff(target, 'minute')

  if (diffMinutes < 1) return '刚刚'
  if (diffMinutes < 60) return `${diffMinutes} 分钟前`

  const diffHours = now.diff(target, 'hour')
  if (diffHours < 24) return `${diffHours} 小时前`

  const diffDays = now.diff(target, 'day')
  if (diffDays < 7) return `${diffDays} 天前`

  return target.format('MM-DD HH:mm')
}

export const fetchInboxWorkbench = async ({ includeOffline = true, includeNotificationSeats = true, search } = {}) => {
  const response = await axios.get('/api/v1/inbox/workbench', {
    params: {
      include_offline: includeOffline,
      include_notification_seats: includeNotificationSeats,
      search: search || undefined
    }
  })
  return response.data
}

export const fetchInboxSeatDetail = async (accountId, { sourceMode = 'database', queue = 'all', includeOffline = true } = {}) => {
  const response = await axios.get(`/api/v1/inbox/accounts/${accountId}`, {
    params: {
      source_mode: sourceMode,
      queue,
      include_offline: includeOffline
    }
  })
  return response.data
}

export const fetchInboxConversationMessages = async (conversationId, { limit = 300 } = {}) => {
  const response = await axios.get(`/api/v1/inbox/conversations/${conversationId}/messages`, {
    params: { limit }
  })
  return response.data
}

export const markInboxConversationRead = async (conversationId) => {
  const response = await axios.post(`/api/v1/inbox/conversations/${conversationId}/mark-read`)
  return response.data
}

export const triggerFullMessageSync = async ({ deviceId } = {}) => {
  const response = await axios.post('/api/v1/messages/sync/all', {
    device_id: deviceId,
    mode: 'full'
  })
  return response.data
}

export const triggerNotificationSync = async ({ deviceId } = {}) => {
  const response = await axios.post('/api/v1/messages/sync/notifications', {
    device_id: deviceId,
    mode: 'notifications'
  })
  return response.data
}

export const getSeatName = (seat = {}) => {
  const readableSeatName = (value) => {
    const formatted = normalizeBusinessDisplayName(value)
    if (formatted) {
      return formatted
    }
    const text = normalizeText(value)
    return /^小红(?:薯|书)[0-9a-f]{4,}$/i.test(text) ? text : ''
  }

  return (
    readableSeatName(seat.account_name) ||
    readableSeatName(seat.display_name) ||
    readableSeatName(seat.nickname) ||
    readableSeatName(seat.xhs_user_id) ||
    normalizeText(seat.phone) ||
    '未命名账号'
  )
}

export const getSeatPreview = (seat = {}) => {
  return normalizeText(seat.latest_real_preview) || normalizeText(seat.latest_preview) || '当前没有真实私信正文'
}

export const getConversationName = (conversation = {}) => {
  return (
    normalizeBusinessDisplayName(conversation.peer_name) ||
    normalizeBusinessDisplayName(conversation.title) ||
    normalizeBusinessDisplayName(conversation.peer_user_id) ||
    (conversation.source === 'notification' ? '通知归档' : '未识别会话')
  )
}

export const getConversationPreview = (conversation = {}) => {
  return normalizeText(conversation.last_message_text) || (conversation.source === 'notification' ? '通知归档，无客户正文' : '暂无消息正文')
}

export const getInitial = (value) => {
  const text = normalizeText(value)
  return text ? text.slice(0, 1) : '·'
}

export const getSeatStatus = (seat = {}) => {
  return seat?.is_online || seat?.runtime?.is_account_online ? 'online' : 'offline'
}

export const getSeatStatusLabel = (seat = {}) => {
  if (getSeatStatus(seat) === 'online') return '在线'
  if (seat?.seat_type === 'notification_archive') return '通知记录'
  return '离线'
}

const normalizeAssetUrl = (url) => {
  const value = String(url || '').trim()
  if (!value) return ''
  if (value.startsWith('//')) return `https:${value}`
  if (value.startsWith('http://')) return value.replace(/^http:\/\//i, 'https://')
  return value
}

const isXhsAssetUrl = (url) => {
  try {
    const parsed = new URL(normalizeAssetUrl(url), window.location.origin)
    return /(^|\.)(xhscdn|rednotecdn|xiaohongshu)\.com$/i.test(parsed.hostname)
  } catch (error) {
    return false
  }
}

export const resolveInboxAvatarUrl = (...values) => {
  for (const value of values) {
    const normalized = normalizeAssetUrl(value)
    if (!normalized) continue
    if (normalized.startsWith('/api/') || normalized.startsWith('/message-assets/') || normalized.startsWith('data:') || normalized.startsWith('blob:')) {
      return normalized
    }
    if (isXhsAssetUrl(normalized)) {
      return `/api/v1/xhs-hotspots/image-proxy?url=${encodeURIComponent(normalized)}`
    }
    return normalized
  }
  return ''
}

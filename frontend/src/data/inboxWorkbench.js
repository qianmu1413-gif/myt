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
  return (
    normalizeBusinessDisplayName(seat.account_name) ||
    normalizeBusinessDisplayName(seat.display_name) ||
    normalizeBusinessDisplayName(seat.nickname) ||
    normalizeBusinessDisplayName(seat.xhs_user_id) ||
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

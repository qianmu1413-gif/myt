import axios from 'axios'
import dayjs from 'dayjs'

const INVALID_TEXT_SET = new Set(['null', 'none', 'undefined', 'nan'])

export const normalizeMessageText = (value) => {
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

export const fetchMessageCenterOverview = async ({ conversationLimit = 100 } = {}) => {
  const response = await axios.get('/api/v1/messages/overview', {
    params: { conversation_limit: conversationLimit }
  })
  return response.data
}

export const fetchMessageAccounts = async ({ limit = 1000 } = {}) => {
  const response = await axios.get('/api/v1/accounts/', {
    params: { limit }
  })
  return response.data
}

export const fetchMessageConversations = async ({ deviceId, unreadOnly = false, limit = 200 } = {}) => {
  const response = await axios.get('/api/v1/messages/conversations', {
    params: {
      device_id: deviceId,
      unread_only: unreadOnly,
      limit
    }
  })
  return response.data
}

export const fetchConversationMessages = async (conversationId, { limit = 300 } = {}) => {
  const response = await axios.get(`/api/v1/messages/conversations/${conversationId}/messages`, {
    params: { limit }
  })
  return response.data
}

export const triggerMessageSync = async ({ deviceId, mode = 'full' } = {}) => {
  const response = await axios.post('/api/v1/messages/sync', {
    device_id: deviceId,
    mode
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

export const formatMessageTime = (value, template = 'MM-DD HH:mm') => {
  if (!value) {
    return '--'
  }
  return dayjs(value).format(template)
}

export const formatMessageRelative = (value) => {
  if (!value) {
    return '未同步'
  }

  const now = dayjs()
  const target = dayjs(value)
  const diffMinutes = now.diff(target, 'minute')

  if (diffMinutes < 1) {
    return '刚刚'
  }
  if (diffMinutes < 60) {
    return `${diffMinutes} 分钟前`
  }

  const diffHours = now.diff(target, 'hour')
  if (diffHours < 24) {
    return `${diffHours} 小时前`
  }

  const diffDays = now.diff(target, 'day')
  if (diffDays < 7) {
    return `${diffDays} 天前`
  }

  return target.format('MM-DD HH:mm')
}

export const getConversationDisplayName = (conversation = {}) => {
  return (
    normalizeMessageText(conversation.peer_name)
    || normalizeMessageText(conversation.title)
    || normalizeMessageText(conversation.peer_user_id)
    || (conversation.source === 'notification' ? '系统通知' : '未识别会话')
  )
}

export const getConversationPreview = (conversation = {}) => {
  return (
    normalizeMessageText(conversation.last_message_text)
    || (conversation.source === 'notification' ? '通知归档，无客户正文' : '暂无消息正文')
  )
}

export const getConversationAvatar = (conversation = {}) => {
  return normalizeMessageText(conversation.peer_avatar_url) || ''
}

export const getConversationSourceLabel = (conversation = {}) => {
  return conversation.source === 'database' ? '消息库' : '通知归档'
}

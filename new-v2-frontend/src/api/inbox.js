import { http } from '../lib/http'

export const fetchInboxWorkbench = async (params = {}) => {
  const response = await http.get('/api/v1/inbox/workbench', { params })
  return response.data || {}
}

export const fetchInboxSeatDetail = async (accountId, params = {}) => {
  const response = await http.get(`/api/v1/inbox/accounts/${accountId}`, { params })
  return response.data || {}
}

export const fetchInboxConversationMessages = async (conversationId, params = {}) => {
  const response = await http.get(`/api/v1/inbox/conversations/${conversationId}/messages`, { params })
  return response.data || {}
}

export const syncInboxAll = async (deviceId) => {
  const response = await http.post('/api/v1/messages/sync/all', {
    device_id: deviceId,
    mode: 'full'
  })
  return response.data
}

export const syncInboxNotifications = async (deviceId) => {
  const response = await http.post('/api/v1/messages/sync/notifications', {
    device_id: deviceId,
    mode: 'notifications'
  })
  return response.data
}

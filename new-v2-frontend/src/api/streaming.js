import { http } from '../lib/http'

export const fetchStreamingDevices = async () => {
  const response = await http.get('/api/v1/devices/', {
    params: { limit: 200, managed_only: true }
  })
  return response.data?.devices || []
}

export const startStreaming = async (deviceId, payload) => {
  const response = await http.post(`/api/v1/streaming/${deviceId}/start`, payload)
  return response.data?.data || {}
}

export const stopStreaming = async (deviceId) => {
  const response = await http.post(`/api/v1/streaming/${deviceId}/stop`)
  return response.data
}

export const fetchScreenshot = async (deviceId, quality = 'high') => {
  const response = await http.get(`/api/v1/streaming/${deviceId}/screenshot`, {
    params: { quality }
  })
  return response.data?.data || {}
}

export const sendTap = async (deviceId, payload) => {
  const response = await http.post(`/api/v1/streaming/${deviceId}/control/tap`, payload)
  return response.data
}

export const sendSwipe = async (deviceId, payload) => {
  const response = await http.post(`/api/v1/streaming/${deviceId}/control/swipe`, payload)
  return response.data
}

export const sendKeyevent = async (deviceId, keycode) => {
  const response = await http.post(`/api/v1/streaming/${deviceId}/control/keyevent`, { keycode })
  return response.data
}

export const sendInput = async (deviceId, text) => {
  const response = await http.post(`/api/v1/streaming/${deviceId}/control/input`, { text })
  return response.data
}

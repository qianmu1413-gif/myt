import { http } from '../lib/http'

export const fetchRegisterBootstrap = async () => {
  const response = await http.get('/api/v1/batch/register/bootstrap')
  return response.data?.data || {}
}

export const fetchRegisterFlow = async () => {
  const response = await http.get('/api/v1/batch/register/flow')
  return response.data?.data || []
}

export const fetchDeviceInventory = async () => {
  const response = await http.get('/api/v1/devices/', {
    params: {
      limit: 1000,
      managed_only: true
    }
  })
  return response.data?.devices || []
}

export const previewPersonas = async (payload) => {
  const response = await http.post('/api/v1/batch/register/persona-preview', payload)
  return response.data?.data || {}
}

export const startRegisterBatch = async (payload) => {
  const response = await http.post('/api/v1/batch/register', payload)
  return response.data?.data || {}
}

export const fetchRegisterBatchList = async (params = {}) => {
  const response = await http.get('/api/v1/batch/tasks', { params })
  return {
    items: response.data?.data || [],
    pagination: response.data?.pagination || {}
  }
}

export const fetchRegisterBatchStatus = async (batchId) => {
  const response = await http.get(`/api/v1/batch/register/${batchId}`)
  return response.data?.data || {}
}

export const fetchRegisterBatchDetails = async (batchId) => {
  const response = await http.get(`/api/v1/batch/register/${batchId}/details`)
  return response.data?.data || []
}

export const fetchRegisterDeviceSteps = async (batchId, deviceId) => {
  const response = await http.get(`/api/v1/batch/register/${batchId}/details/${deviceId}/steps`)
  return response.data?.data || {}
}

export const pauseRegisterBatch = async (batchId) => {
  const response = await http.post(`/api/v1/batch/register/${batchId}/pause`)
  return response.data
}

export const retryFailedRegisterBatch = async (batchId) => {
  const response = await http.post(`/api/v1/batch/register/${batchId}/retry-failed`)
  return response.data?.data || {}
}

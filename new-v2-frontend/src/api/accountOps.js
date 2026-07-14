import { http } from '../lib/http'

export const fetchAccountOpsBootstrap = async () => {
  const response = await http.get('/api/v1/account-ops/bootstrap')
  return response.data?.data || {}
}

export const uploadAccountAsset = async (file, kind = 'note-image') => {
  const formData = new FormData()
  formData.append('kind', kind)
  formData.append('file', file)
  const response = await http.post('/api/v1/account-ops/assets', formData, {
    headers: { 'Content-Type': 'multipart/form-data' }
  })
  return response.data?.data || {}
}

export const startPublishBatch = async (payload) => {
  const response = await http.post('/api/v1/account-ops/publish-batches', payload)
  return response.data?.data || {}
}

export const fetchOpsBatchStatus = async (batchId) => {
  const response = await http.get(`/api/v1/account-ops/batches/${batchId}`)
  return response.data?.data || {}
}

export const fetchOpsBatchDetails = async (batchId) => {
  const response = await http.get(`/api/v1/account-ops/batches/${batchId}/details`)
  return response.data?.data || []
}

export const fetchOpsBatchSteps = async (batchId, accountId) => {
  const response = await http.get(`/api/v1/account-ops/batches/${batchId}/details/${accountId}/steps`)
  return response.data?.data || {}
}

export const pauseOpsBatch = async (batchId) => {
  const response = await http.post(`/api/v1/account-ops/batches/${batchId}/pause`)
  return response.data
}

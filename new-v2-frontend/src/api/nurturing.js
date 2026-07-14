import { http } from '../lib/http'

export const fetchNurturingBootstrap = async () => {
  const response = await http.get('/api/v1/nurturing/bootstrap')
  return response.data?.data || {}
}

export const startNurturingBatch = async (payload) => {
  const response = await http.post('/api/v1/nurturing/batches', payload)
  return response.data?.data || {}
}

export const fetchNurturingBatchStatus = async (batchId) => {
  const response = await http.get(`/api/v1/nurturing/batches/${batchId}`)
  return response.data?.data || {}
}

export const fetchNurturingBatchDetails = async (batchId) => {
  const response = await http.get(`/api/v1/nurturing/batches/${batchId}/details`)
  return response.data?.data || []
}

export const fetchNurturingBatchSteps = async (batchId, accountId) => {
  const response = await http.get(`/api/v1/nurturing/batches/${batchId}/details/${accountId}/steps`)
  return response.data?.data || {}
}

import axios from 'axios'

export const fetchContentStudioBootstrap = async () => {
  const response = await axios.get('/api/v1/content-studio/bootstrap')
  return response.data
}

export const fetchContentProjectWorkspace = async (projectId) => {
  const response = await axios.get(`/api/v1/content-studio/projects/${projectId}/workspace`)
  return response.data
}

export const createContentProject = async (payload = {}) => {
  const response = await axios.post('/api/v1/content-studio/projects', payload)
  return response.data
}

export const updateContentProject = async (projectId, payload = {}) => {
  const response = await axios.patch(`/api/v1/content-studio/projects/${projectId}`, payload)
  return response.data
}

export const importContentReferences = async (payload = {}) => {
  const response = await axios.post('/api/v1/content-studio/references/import', payload)
  return response.data
}

export const harvestContentReferences = async (payload = {}) => {
  const response = await axios.post('/api/v1/content-studio/references/harvest', payload)
  return response.data
}

export const analyzeProjectReferenceImage = async (projectId, payload = {}) => {
  const formData = new FormData()
  if (payload.image) formData.append('image', payload.image)
  if (payload.mode) formData.append('mode', payload.mode)
  if (payload.notes) formData.append('notes', payload.notes)
  if (Array.isArray(payload.focus) && payload.focus.length) {
    formData.append('focus', JSON.stringify(payload.focus))
  }
  const response = await axios.post(`/api/v1/content-studio/projects/${projectId}/reference-images/analyze`, formData)
  return response.data
}

export const analyzeContentReference = async (referenceId) => {
  const response = await axios.post(`/api/v1/content-studio/references/${referenceId}/analyze`)
  return response.data
}

export const aggregateContentAnalyses = async (payload = {}) => {
  const response = await axios.post('/api/v1/content-studio/analyses/aggregate', payload)
  return response.data
}

export const extractContentPersona = async (payload = {}) => {
  const response = await axios.post('/api/v1/content-studio/personas/extract', payload)
  return response.data
}

export const generateContentBrief = async (payload = {}) => {
  const response = await axios.post('/api/v1/content-studio/briefs/generate', payload)
  return response.data
}

export const generateContentDrafts = async (payload = {}) => {
  const response = await axios.post('/api/v1/content-studio/drafts/generate', payload)
  return response.data
}

export const updateContentDraft = async (draftId, payload = {}) => {
  const response = await axios.patch(`/api/v1/content-studio/drafts/${draftId}`, payload)
  return response.data
}

export const duplicateContentDraft = async (draftId, payload = {}) => {
  const response = await axios.post(`/api/v1/content-studio/drafts/${draftId}/duplicate`, payload)
  return response.data
}

export const generateContentDraftCover = async (draftId, payload = {}) => {
  const response = await axios.post(`/api/v1/content-studio/drafts/${draftId}/cover/generate`, payload)
  return response.data
}

export const applyContentDraftCover = async (draftId, payload = {}) => {
  const response = await axios.post(`/api/v1/content-studio/drafts/${draftId}/cover/apply`, payload)
  return response.data
}

export const generateContentDraftImages = async (draftId, payload = {}) => {
  const response = await axios.post(`/api/v1/content-studio/drafts/${draftId}/images/generate`, payload)
  return response.data
}

export const applyContentDraftImage = async (draftId, payload = {}) => {
  const response = await axios.post(`/api/v1/content-studio/drafts/${draftId}/images/apply`, payload)
  return response.data
}

export const syncContentDraftDispatchStatus = async (draftId) => {
  const response = await axios.get(`/api/v1/content-studio/drafts/${draftId}/dispatch-status`)
  return response.data
}

export const fetchContentProjectReview = async (projectId) => {
  const response = await axios.get(`/api/v1/content-studio/projects/${projectId}/review`)
  return response.data
}

export const suggestContentProjectPlaybook = async (projectId, payload = {}) => {
  const response = await axios.post(`/api/v1/content-studio/projects/${projectId}/playbooks/suggest`, payload)
  return response.data
}

export const fetchProjectHotspots = async (projectId, params = {}) => {
  const response = await axios.get(`/api/v1/xhs-hotspots/projects/${projectId}`, { params })
  return response.data
}

export const harvestProjectHotspots = async (payload = {}) => {
  const response = await axios.post('/api/v1/xhs-hotspots/harvest', payload)
  return response.data
}

export const importProjectHotspots = async (payload = {}) => {
  const response = await axios.post('/api/v1/xhs-hotspots/import', payload)
  return response.data
}

export const hydrateProjectHotspots = async (payload = {}) => {
  const response = await axios.post('/api/v1/xhs-hotspots/hydrate', payload)
  return response.data
}

export const generateDraftsFromHotspots = async (payload = {}) => {
  const response = await axios.post('/api/v1/xhs-hotspots/pipeline', payload)
  return response.data
}

export const runProjectAutoHotspotPipeline = async (projectId) => {
  const response = await axios.post(`/api/v1/xhs-hotspots/projects/${projectId}/auto-run`)
  return response.data
}

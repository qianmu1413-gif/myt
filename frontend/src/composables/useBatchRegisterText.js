export const truncateText = (value, max = 18) => {
  const text = String(value || '').trim()
  if (!text) return ''
  return text.length > max ? `${text.slice(0, max)}...` : text
}

export const compactTaskSummary = (task, maxSegments = 4) => {
  const summary = String(task?.summary || '').trim()
  if (!summary) return ''
  const segments = summary
    .split('·')
    .map(item => item.trim())
    .filter(Boolean)
  if (!segments.length) return truncateText(summary, 72)
  const compact = segments.slice(0, maxSegments).join(' · ')
  return segments.length > maxSegments ? `${compact} · ...` : compact
}

export const getTaskSummarySegments = (task, maxSegments = 4) => {
  const summary = String(task?.summary || '').trim()
  if (!summary) return []
  return summary
    .split('·')
    .map(item => item.trim())
    .filter(Boolean)
    .slice(0, maxSegments)
}

export const normalizeTaskSummarySegment = (value) => {
  const segment = String(value || '').trim()
  if (!segment) return ''
  if (/^来源\s*fresh_cloud$/i.test(segment)) return '新云机'
  if (/^来源\s*existing_devices$/i.test(segment)) return '已有设备'
  if (/^模式\s*import$/i.test(segment)) return '导入'
  if (/^模式\s*optimized$/i.test(segment)) return '脚本优化'
  if (/^模式\s*/i.test(segment)) return segment.replace(/^模式\s*/i, '').trim()
  return segment
}

export const getReadableTaskSegments = (task, maxSegments = 6) => getTaskSummarySegments(task, maxSegments)
  .map(normalizeTaskSummarySegment)
  .filter(Boolean)

export const getTaskReadableTitle = (task) => {
  const segments = getReadableTaskSegments(task, 6)
  if (!segments.length) return '注册批次'
  return segments.slice(0, 4).join(' · ')
}

export const getTaskReadableDetails = (task) => {
  const segments = getReadableTaskSegments(task, 6)
  return segments.slice(4)
}

export const normalizeTextList = (value) => String(value || '')
  .split(/[\n,，]/)
  .map(item => item.trim())
  .filter(Boolean)

export const splitTopicPasteSegments = (value) => {
  const text = String(value || '')
    .replace(/\r/g, '')
    .replace(/^(?:话题|topics?)\s*[:：]\s*/i, '')
    .trim()
  if (!text) return []
  if (text.includes('#')) {
    return text
      .split('#')
      .flatMap(segment => segment.split(/[\n,，]/))
      .map(item => item.trim())
      .filter(Boolean)
  }
  return text
    .split(/[\n,，]/)
    .map(item => item.trim().replace(/^#/, '').trim())
    .filter(Boolean)
}

export const extractInlineHashTopics = (value) => [...String(value || '').matchAll(/#([^#\s,，]+)/g)]
  .map(match => String(match?.[1] || '').trim())
  .filter(Boolean)

export const normalizeTopicTextList = (value) => {
  const text = String(value || '').trim()
  if (!text) return []
  const parts = text.includes('#')
    ? splitTopicPasteSegments(text)
    : text
      .split(/[\n,，]/)
      .map(item => item.trim().replace(/^#/, '').trim())
      .filter(Boolean)
  return [...new Set(parts)]
}

export const parsePublishCombinedText = (value) => {
  const raw = String(value || '').replace(/\r/g, '').trim()
  if (!raw) return null
  const lines = raw.split('\n').map(line => line.trim()).filter(Boolean)
  const topicSet = new Set()
  const bodyLines = []
  let title = ''

  const collectTopics = (line) => {
    normalizeTopicTextList(line).forEach(topic => topicSet.add(topic))
  }

  const isTopicPasteLine = (line) => {
    const text = String(line || '').trim()
    if (!text) return false
    if (/^(?:话题|topics?)\s*[:：]/i.test(text)) return true
    if (text.startsWith('#')) return true
    return (text.match(/#/g) || []).length >= 2
  }

  for (const originalLine of lines) {
    const explicitTitleMatch = originalLine.match(/^(?:标题|title)\s*[:：]\s*(.+)$/i)
    if (explicitTitleMatch) {
      title = explicitTitleMatch[1].trim()
      continue
    }

    if (isTopicPasteLine(originalLine)) {
      collectTopics(originalLine)
      continue
    }

    extractInlineHashTopics(originalLine).forEach(topic => topicSet.add(topic))
    const contentLine = originalLine.replace(/#([^#\s,，]+)/g, '').replace(/\s{2,}/g, ' ').trim()
    if (!contentLine) continue
    if (!title) {
      title = contentLine
      continue
    }
    bodyLines.push(contentLine)
  }

  while (title && bodyLines.length && bodyLines[0].trim() === title) {
    bodyLines.shift()
  }

  return {
    title,
    body: bodyLines.join('\n'),
    topics: [...topicSet]
  }
}

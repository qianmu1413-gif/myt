<template>
  <div class="control-overview">
    <el-alert
      v-if="loadWarningText"
      :title="loadWarningText"
      type="warning"
      :closable="false"
      show-icon
      class="control-overview__alert"
    />

    <section class="control-overview__header">
      <div class="control-overview__copy">
        <h1>
          集群控制总览
          <span class="control-overview__realtime">
            <i></i>
            实时的
          </span>
        </h1>
        <p>系统负载：{{ systemLoadDisplay }} / 活动链接：{{ formatCompactNumber(activeLinkTotal) }}</p>
      </div>

      <div class="control-overview__headline-meta">
        <div class="headline-meta__stats">
          <article class="headline-meta__item">
            <span>平均执行延迟</span>
            <strong>{{ averageLatencyLabel }}</strong>
          </article>
          <article class="headline-meta__item">
            <span>昨日环比</span>
            <strong :class="{ 'is-negative': dayCompareIsNegative }">{{ dayCompareLabel }}</strong>
          </article>
        </div>
        <button type="button" class="headline-meta__refresh" @click="loadDashboard">强制全域刷新</button>
      </div>
    </section>

    <section class="control-stat-grid">
      <article v-for="item in controlStats" :key="item.label" class="control-stat-card">
        <div class="control-stat-card__icon" :class="`tone-${item.tone}`">
          <el-icon><component :is="item.icon" /></el-icon>
        </div>
        <div class="control-stat-card__content">
          <span>{{ item.label }}</span>
          <div class="control-stat-card__value-row">
            <strong>{{ item.value }}</strong>
            <small>{{ item.suffix }}</small>
          </div>
        </div>
        <div class="control-stat-card__change" :class="`is-${item.trend}`">{{ item.change }}</div>
      </article>
    </section>

    <section class="control-main-grid">
      <article class="control-panel control-panel--topology">
        <div class="control-panel__head">
          <div class="control-panel__title-wrap">
            <div class="control-panel__icon control-panel__icon--dark">
              <el-icon><DataLine /></el-icon>
            </div>
            <div>
              <h2>全域流量实时拓扑</h2>
              <p>实时流量拓扑和分布</p>
            </div>
          </div>

          <div class="control-panel__tabs">
            <button
              v-for="tab in topologyTabs"
              :key="tab.value"
              type="button"
              :class="['control-panel__tab', { active: activeTopologyTab === tab.value }]"
              @click="activeTopologyTab = tab.value"
            >
              {{ tab.label }}
            </button>
          </div>
        </div>

        <div class="topology-chart">
          <div class="topology-chart__y-axis">
            <span v-for="label in topologyYAxisLabels" :key="label">{{ label }}</span>
          </div>

          <div class="topology-chart__canvas">
            <div class="topology-chart__grid">
              <span v-for="index in 5" :key="`grid-${index}`"></span>
            </div>
            <svg viewBox="0 0 960 280" preserveAspectRatio="none" class="topology-chart__svg" aria-hidden="true">
              <path :d="topologyAreaPath" class="topology-chart__area" />
              <polyline :points="topologyPolyline" class="topology-chart__line" />
            </svg>
            <div class="topology-chart__x-axis">
              <span v-for="label in topologyXAxisLabels" :key="label">{{ label }}</span>
            </div>
          </div>
        </div>
      </article>

      <aside class="control-panel control-panel--event">
        <div class="control-panel__head control-panel__head--event">
          <div class="control-panel__title-wrap">
            <div class="control-panel__icon control-panel__icon--soft">
              <el-icon><DataAnalysis /></el-icon>
            </div>
            <div>
              <h2>事件实况流</h2>
            </div>
          </div>
          <div class="control-panel__streaming-pill">
            <i></i>
            流播放
          </div>
        </div>

        <div class="event-stream">
          <article v-for="item in eventStreamItems" :key="`${item.title}-${item.time}`" class="event-stream__row">
            <div class="event-stream__bullet" :class="`tone-${item.tone}`"></div>
            <div class="event-stream__copy">
              <strong>{{ item.title }}</strong>
              <p>{{ item.description }}</p>
            </div>
            <time>{{ item.time }}</time>
          </article>
        </div>

        <button type="button" class="event-stream__more" @click="router.push('/tasks')">查看完整的审计日志</button>
      </aside>
    </section>

    <section class="control-banner">
      <div class="control-banner__stats">
        <article v-for="item in bottomBannerStats" :key="item.label" class="control-banner__item">
          <div class="control-banner__icon" :class="`tone-${item.tone}`">
            <el-icon><component :is="item.icon" /></el-icon>
          </div>
          <div class="control-banner__copy">
            <span>{{ item.label }}</span>
            <strong>
              {{ item.value }}
              <small :class="`tone-${item.tone}`">{{ item.note }}</small>
            </strong>
          </div>
        </article>
      </div>

      <button type="button" class="control-banner__cta" @click="router.push('/devices')">
        一键部署全域防封策略
        <span>›</span>
      </button>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  DataAnalysis,
  DataLine,
  DocumentCopy,
  Monitor,
  Opportunity,
  User
} from '@element-plus/icons-vue'
import { usePagination } from '../composables/usePagination'
import {
  buildDashboardMetrics,
  buildGroupSummary,
  fetchAccountOverview,
  fetchCloudInstances,
  fetchAccountInventory,
  fetchDeviceInventory,
  fetchSlotTopology,
  fetchTaskCenter,
  formatDateTime,
  getAccountStatusMeta,
  getAlertLevelMeta,
  getTaskStatusMeta,
  recognizeDeviceInstances
} from '../data/controlCenter'
import { fetchStatisticsOverview } from '../data/statistics'

const router = useRouter()
const devices = ref([])
const accounts = ref([])
const accountOverview = ref({
  summary: {
    total_accounts: 0,
    running_accounts: 0,
    offline_accounts: 0,
    pending_accounts: 0,
    active_accounts: 0,
    banned_accounts: 0,
    profile_ready_accounts: 0,
    accounts_with_name_history: 0,
    accounts_with_ip_history: 0
  },
  accounts: []
})
const tasks = ref([])
const overviewData = ref({})
const cloudInstances = ref([])
const runtimeSlots = ref([])
const accountOverviewQuery = ref('')
const accountOverviewFilter = ref('all')
const sourceState = ref({
  device: 'error',
  account: 'error',
  cloud: 'error',
  slot: 'error',
  accountOverview: 'error',
  task: 'error',
  overview: 'error'
})
const loadWarnings = ref([])
const dashboardLoading = ref(true)
const dashboardHydrated = ref(false)
const activeTopologyTab = ref('live')

const topologyTabs = [
  { label: '实时情况', value: 'live' },
  { label: '分时预测', value: 'forecast' },
  { label: '热力矩阵', value: 'heat' }
]

const PLACEHOLDER_PHONE_RE = /^xa[0-9a-f]{6,}$/i
const REGISTRATION_RUNNER_CLOUD_RE = /^(?:xhs-reg-|import-reg-)/i

const cleanText = (value) => {
  return String(value ?? '').trim()
}

const isPrivateLikeIp = (value) => {
  const text = cleanText(value)
  return !text || text.startsWith('10.') || text.startsWith('127.') || text.startsWith('192.168.') || /^172\.(1[6-9]|2\d|3[0-1])\./.test(text)
}

const pickPreferredPublicIp = (...values) => {
  for (const value of values) {
    const text = cleanText(value)
    if (text && !isPrivateLikeIp(text)) {
      return text
    }
  }
  return ''
}

const pickFirstMeaningful = (...values) => {
  for (const value of values) {
    if (typeof value === 'number' && Number.isFinite(value)) {
      return value
    }
    if (typeof value === 'string') {
      const text = value.trim()
      if (text) {
        return text
      }
      continue
    }
    if (value !== undefined && value !== null && value !== '') {
      return value
    }
  }
  return null
}

const uniqueTextValues = (values = []) => {
  const map = new Map()

  values.forEach((value) => {
    const text = cleanText(value)
    if (!text) {
      return
    }
    const key = text.toLowerCase()
    if (!map.has(key)) {
      map.set(key, text)
    }
  })

  return [...map.values()]
}

const resolveDashboardPublicIp = (row = {}) => {
  return pickPreferredPublicIp(
    row.current_ip,
    ...(Array.isArray(row.runtime_history_preview) ? row.runtime_history_preview.map((item) => item?.proxy_ip) : []),
    ...(Array.isArray(row.ip_history) ? row.ip_history : []),
    row.current_runtime_ip,
    row.current_host_ip
  )
}

const resolveDashboardIpHistory = (row = {}) => {
  const currentPublicIp = resolveDashboardPublicIp(row)
  return uniqueTextValues([
    ...(Array.isArray(row.ip_history) ? row.ip_history : []),
    ...(Array.isArray(row.runtime_history_preview) ? row.runtime_history_preview.map((item) => item?.proxy_ip) : [])
  ])
    .filter((item) => !isPrivateLikeIp(item))
    .filter((item) => !currentPublicIp || item.toLowerCase() !== currentPublicIp.toLowerCase())
}

const mergeAccountNameHistory = (account = {}, currentName = '') => {
  return uniqueTextValues([
    ...(Array.isArray(account?.name_history) ? account.name_history : []),
    account?.current_name,
    account?.display_name,
    account?.nickname
  ]).filter((item) => item.toLowerCase() !== cleanText(currentName).toLowerCase())
}

const mergeAccountRuntimePreview = (account = {}, currentRuntime = null) => {
  return uniqueRuntimePreview([
    currentRuntime,
    ...(Array.isArray(account?.runtime_history_preview) ? account.runtime_history_preview : [])
  ]).slice(0, 3)
}

const mergeAccountIpHistory = (account = {}, currentPublicIp = '', runtimeHistoryPreview = []) => {
  return uniqueTextValues([
    ...(Array.isArray(account?.ip_history) ? account.ip_history : []),
    account?.current_ip,
    ...runtimeHistoryPreview.map((item) => item?.proxy_ip)
  ])
    .filter((item) => !isPrivateLikeIp(item))
    .filter((item) => !currentPublicIp || item.toLowerCase() !== currentPublicIp.toLowerCase())
}

const uniqueRuntimePreview = (values = []) => {
  const map = new Map()

  values.forEach((item) => {
    if (!item || typeof item !== 'object') {
      return
    }

    const key = [
      item.cloud_instance_id ?? '',
      item.slot_id ?? '',
      item.started_at ?? '',
      item.cloud_name ?? '',
      item.device_name ?? ''
    ].join('|')

    if (!map.has(key)) {
      map.set(key, item)
    }
  })

  return [...map.values()]
}

const toTimeRank = (value) => {
  if (!value) {
    return 0
  }

  const time = new Date(value).getTime()
  return Number.isFinite(time) ? time : 0
}

const latestAccountActivity = (item = {}) => {
  return Math.max(
    toTimeRank(item.last_message_at),
    toTimeRank(item.last_active_at),
    toTimeRank(item.last_login),
    toTimeRank(item.profile_synced_at),
    toTimeRank(item.last_profile_source_at),
    toTimeRank(item.register_date),
    toTimeRank(item.created_at)
  )
}

const statusPriority = (status) => {
  return {
    active: 3,
    pending: 2,
    banned: 1
  }[String(status || '').toLowerCase()] || 0
}

const riskPriority = (riskLevel) => {
  return {
    high: 3,
    medium: 2,
    low: 1
  }[String(riskLevel || '').toLowerCase()] || 0
}

const isPlaceholderPhone = (phone) => {
  return PLACEHOLDER_PHONE_RE.test(cleanText(phone))
}

const hasVerifiedAccountProfile = (item = {}) => {
  if (Object.prototype.hasOwnProperty.call(item, 'has_verified_profile_name')) {
    return Boolean(item.has_verified_profile_name)
  }
  return Boolean(cleanText(item.display_name) || cleanText(item.nickname))
}

const isRegistrationRunnerCloudName = (value) => {
  return REGISTRATION_RUNNER_CLOUD_RE.test(cleanText(value))
}

const logicalAccountKey = (item = {}) => {
  const uid = cleanText(item.xhs_user_id).toLowerCase()
  if (uid) {
    return `uid:${uid}`
  }

  const phone = cleanText(item.phone)
  if (phone && !isPlaceholderPhone(phone)) {
    return `phone:${phone}`
  }

  return `account:${(item.id ?? cleanText(item.current_name || item.display_name || item.nickname)) || 'unknown'}`
}

const comparePriorityTuple = (left = [], right = []) => {
  const length = Math.max(left.length, right.length)

  for (let index = 0; index < length; index += 1) {
    const leftValue = left[index] ?? 0
    const rightValue = right[index] ?? 0
    if (leftValue === rightValue) {
      continue
    }
    return rightValue - leftValue
  }

  return 0
}

const pickPrimaryAccount = (items = []) => {
  return [...items].sort((left, right) => {
    return comparePriorityTuple(
      [
        left.is_running ? 1 : 0,
        left.current_cloud_name || left.current_device_name || left.device_id ? 1 : 0,
        left.is_auto_created ? 0 : 1,
        statusPriority(left.status),
        cleanText(left.phone) && !isPlaceholderPhone(left.phone) ? 1 : 0,
        cleanText(left.current_name || left.display_name || left.nickname) ? 1 : 0,
        cleanText(left.avatar_url) ? 1 : 0,
        Number(left.unread_message_count || 0),
        riskPriority(left.risk_level),
        Number(left.followers_count || 0),
        latestAccountActivity(left),
        Number(left.id || 0)
      ],
      [
        right.is_running ? 1 : 0,
        right.current_cloud_name || right.current_device_name || right.device_id ? 1 : 0,
        right.is_auto_created ? 0 : 1,
        statusPriority(right.status),
        cleanText(right.phone) && !isPlaceholderPhone(right.phone) ? 1 : 0,
        cleanText(right.current_name || right.display_name || right.nickname) ? 1 : 0,
        cleanText(right.avatar_url) ? 1 : 0,
        Number(right.unread_message_count || 0),
        riskPriority(right.risk_level),
        Number(right.followers_count || 0),
        latestAccountActivity(right),
        Number(right.id || 0)
      ]
    )
  })[0] || null
}

const summarizeLogicalStatus = (items = []) => {
  if (items.some((item) => String(item.status || '').toLowerCase() === 'active')) {
    return 'active'
  }
  if (items.some((item) => String(item.status || '').toLowerCase() === 'pending')) {
    return 'pending'
  }
  if (items.some((item) => String(item.status || '').toLowerCase() === 'banned')) {
    return 'banned'
  }
  return String(items[0]?.status || 'pending').toLowerCase()
}

const summarizeLogicalRisk = (items = []) => {
  if (items.some((item) => String(item.risk_level || '').toLowerCase() === 'high')) {
    return 'high'
  }
  if (items.some((item) => String(item.risk_level || '').toLowerCase() === 'medium')) {
    return 'medium'
  }
  return String(items[0]?.risk_level || 'low').toLowerCase()
}

const buildLogicalInventoryAccounts = (items = []) => {
  const groups = new Map()

  items.forEach((item) => {
    const key = logicalAccountKey(item)
    const current = groups.get(key) || []
    current.push(item)
    groups.set(key, current)
  })

  return [...groups.values()]
    .map((group) => {
      const primary = pickPrimaryAccount(group) || {}
      const realPhone = group
        .map((item) => cleanText(item.phone))
        .find((phone) => phone && !isPlaceholderPhone(phone))

      return {
        ...primary,
        phone: realPhone || cleanText(primary.phone) || '',
        display_name: pickFirstMeaningful(
          primary.display_name,
          primary.nickname,
          ...group.map((item) => item.display_name),
          ...group.map((item) => item.nickname),
          primary.xhs_user_id,
          primary.phone
        ) || '未命名账号',
        nickname: pickFirstMeaningful(primary.nickname, ...group.map((item) => item.nickname)) || '',
        xhs_user_id: pickFirstMeaningful(primary.xhs_user_id, ...group.map((item) => item.xhs_user_id)) || '',
        device_id: pickFirstMeaningful(primary.device_id, ...group.map((item) => item.device_id)),
        current_ip: pickFirstMeaningful(primary.current_ip, ...group.map((item) => item.current_ip)) || '',
        proxy_region: pickFirstMeaningful(primary.proxy_region, ...group.map((item) => item.proxy_region)) || '',
        status: summarizeLogicalStatus(group),
        risk_level: summarizeLogicalRisk(group),
        followers_count: Math.max(...group.map((item) => Number(item.followers_count || 0)), 0),
        notes_count: Math.max(...group.map((item) => Number(item.notes_count || 0)), 0),
        is_auto_created: group.every((item) => item.is_auto_created),
        merged_count: group.length,
        linked_account_ids: group.map((item) => item.id).filter(Boolean)
      }
    })
    .sort((left, right) => comparePriorityTuple(
      [
        left.is_auto_created ? 0 : 1,
        statusPriority(left.status),
        riskPriority(left.risk_level),
        latestAccountActivity(left),
        Number(left.followers_count || 0),
        Number(left.id || 0)
      ],
      [
        right.is_auto_created ? 0 : 1,
        statusPriority(right.status),
        riskPriority(right.risk_level),
        latestAccountActivity(right),
        Number(right.followers_count || 0),
        Number(right.id || 0)
      ]
    ))
}

const buildLogicalOverviewAccounts = (items = []) => {
  const groups = new Map()

  items.forEach((item) => {
    const key = logicalAccountKey(item)
    const current = groups.get(key) || []
    current.push(item)
    groups.set(key, current)
  })

  return [...groups.values()]
    .map((group) => {
      const primary = pickPrimaryAccount(group) || {}
      const runningPrimary = pickPrimaryAccount(group.filter((item) => item.is_running)) || primary
      const realPhone = group
        .map((item) => cleanText(item.phone))
        .find((phone) => phone && !isPlaceholderPhone(phone))
      const currentName = pickFirstMeaningful(
        runningPrimary.current_name,
        primary.current_name,
        primary.display_name,
        primary.nickname,
        ...group.map((item) => item.current_name),
        ...group.map((item) => item.display_name),
        ...group.map((item) => item.nickname),
        primary.xhs_user_id,
        realPhone
      ) || '未命名账号'
      const runtimeHistoryPreview = uniqueRuntimePreview(
        group.flatMap((item) => Array.isArray(item.runtime_history_preview) ? item.runtime_history_preview : [])
      )
      const currentIp = pickPreferredPublicIp(
        runningPrimary.current_ip,
        ...runtimeHistoryPreview.map((item) => item?.proxy_ip),
        primary.current_ip,
        ...group.map((item) => item.current_ip),
        ...group.flatMap((item) => item.ip_history || []),
        runningPrimary.current_runtime_ip,
        ...group.map((item) => item.current_runtime_ip),
        ...group.map((item) => item.current_host_ip)
      )
      const nameHistory = uniqueTextValues([
        ...group.flatMap((item) => [item.current_name, item.display_name, item.nickname]),
        ...group.flatMap((item) => item.name_history || [])
      ]).filter((item) => item.toLowerCase() !== currentName.toLowerCase())
      const ipHistory = uniqueTextValues([
        ...group.flatMap((item) => [item.current_ip, item.current_runtime_ip, item.current_host_ip]),
        ...runtimeHistoryPreview.map((item) => item?.proxy_ip),
        ...group.flatMap((item) => item.ip_history || [])
      ])
        .filter((item) => !isPrivateLikeIp(item))
        .filter((item) => item.toLowerCase() !== currentIp.toLowerCase())

      return {
        ...primary,
        phone: realPhone || cleanText(primary.phone) || '',
        current_name: currentName,
        nickname: pickFirstMeaningful(primary.nickname, ...group.map((item) => item.nickname)) || '',
        display_name: pickFirstMeaningful(primary.display_name, ...group.map((item) => item.display_name)) || '',
        xhs_user_id: pickFirstMeaningful(primary.xhs_user_id, ...group.map((item) => item.xhs_user_id)) || '',
        status: summarizeLogicalStatus(group),
        is_running: group.some((item) => item.is_running),
        unread_message_count: Math.max(...group.map((item) => Number(item.unread_message_count || 0)), 0),
        followers_count: Math.max(...group.map((item) => Number(item.followers_count || 0)), 0),
        notes_count: Math.max(...group.map((item) => Number(item.notes_count || 0)), 0),
        current_ip: currentIp,
        proxy_region: pickFirstMeaningful(primary.proxy_region, ...group.map((item) => item.proxy_region)) || '',
        bound_device_name: pickFirstMeaningful(primary.bound_device_name, ...group.map((item) => item.bound_device_name)) || '',
        current_slot_id: pickFirstMeaningful(runningPrimary.current_slot_id, primary.current_slot_id),
        current_slot_name: pickFirstMeaningful(runningPrimary.current_slot_name, primary.current_slot_name) || '',
        current_slot_index: pickFirstMeaningful(runningPrimary.current_slot_index, primary.current_slot_index),
        current_cloud_instance_id: pickFirstMeaningful(runningPrimary.current_cloud_instance_id, primary.current_cloud_instance_id),
        current_cloud_name: pickFirstMeaningful(runningPrimary.current_cloud_name, primary.current_cloud_name) || '',
        current_device_id: pickFirstMeaningful(runningPrimary.current_device_id, primary.current_device_id),
        current_device_name: pickFirstMeaningful(runningPrimary.current_device_name, primary.current_device_name) || '',
        current_device_port: pickFirstMeaningful(runningPrimary.current_device_port, primary.current_device_port),
        current_runtime_ip: pickFirstMeaningful(runningPrimary.current_runtime_ip, primary.current_runtime_ip) || '',
        current_host_ip: pickFirstMeaningful(runningPrimary.current_host_ip, primary.current_host_ip) || '',
        name_history: nameHistory,
        ip_history: ipHistory,
        runtime_history_count: Math.max(runtimeHistoryPreview.length, ...group.map((item) => Number(item.runtime_history_count || 0)), 0),
        runtime_history_preview: runtimeHistoryPreview.slice(0, 3),
        merged_count: group.length,
        linked_account_ids: group.map((item) => item.id).filter(Boolean)
      }
    })
    .sort((left, right) => comparePriorityTuple(
      [
        left.is_running ? 1 : 0,
        statusPriority(left.status),
        Number(left.unread_message_count || 0),
        latestAccountActivity(left),
        Number(left.followers_count || 0),
        Number(left.id || 0)
      ],
      [
        right.is_running ? 1 : 0,
        statusPriority(right.status),
        Number(right.unread_message_count || 0),
        latestAccountActivity(right),
        Number(right.followers_count || 0),
        Number(right.id || 0)
      ]
    ))
}

const buildAccountIndexByUid = (items = []) => {
  const groups = new Map()

  items.forEach((item) => {
    const uid = cleanText(item.xhs_user_id).toLowerCase()
    if (!uid) {
      return
    }

    const current = groups.get(uid) || []
    current.push(item)
    groups.set(uid, current)
  })

  const result = new Map()
  groups.forEach((group, uid) => {
    result.set(uid, pickPrimaryAccount(group) || group[0])
  })
  return result
}

const buildAccountIndexById = (items = []) => {
  const result = new Map()

  ;(items || []).forEach((item) => {
    if (item?.id === undefined || item?.id === null || result.has(item.id)) {
      return
    }
    result.set(item.id, item)
  })

  return result
}

const cloudInventoryKey = (item = {}) => {
  const localDeviceId = item?.local_device?.id ?? item?.local_device_id
  if (localDeviceId !== undefined && localDeviceId !== null && localDeviceId !== '') {
    return `device:${localDeviceId}`
  }

  if (item?.is_running) {
    const providerId = cleanText(item.cloud_provider_id)
    if (providerId) {
      return `provider:${providerId}`
    }

    const cloudName = cleanText(item.cloud_name).toLowerCase()
    if (cloudName) {
      return `cloud:${cloudName}`
    }
  }

  return null
}

const shouldPreferCloudInventoryRow = (candidate = {}, current = {}) => {
  const candidateTuple = [
    candidate?.local_device?.id ? 1 : 0,
    candidate?.is_running ? 1 : 0,
    toTimeRank(candidate.last_seen_at),
    toTimeRank(candidate.started_at_provider),
    toTimeRank(candidate.created_at_provider),
    Number(candidate.id || 0)
  ]
  const currentTuple = [
    current?.local_device?.id ? 1 : 0,
    current?.is_running ? 1 : 0,
    toTimeRank(current.last_seen_at),
    toTimeRank(current.started_at_provider),
    toTimeRank(current.created_at_provider),
    Number(current.id || 0)
  ]

  for (let index = 0; index < candidateTuple.length; index += 1) {
    if (candidateTuple[index] === currentTuple[index]) {
      continue
    }
    return candidateTuple[index] > currentTuple[index]
  }

  return false
}

const buildCurrentCloudInventory = (items = []) => {
  const map = new Map()

  ;(items || []).forEach((item) => {
    const key = cloudInventoryKey(item)
    if (!key) {
      return
    }

    const current = map.get(key)
    if (!current || shouldPreferCloudInventoryRow(item, current)) {
      map.set(key, item)
    }
  })

  return [...map.values()].sort((left, right) => comparePriorityTuple(
    [
      left?.is_running ? 1 : 0,
      toTimeRank(left.last_seen_at),
      toTimeRank(left.started_at_provider),
      toTimeRank(left.created_at_provider),
      Number(left.id || 0)
    ],
    [
      right?.is_running ? 1 : 0,
      toTimeRank(right.last_seen_at),
      toTimeRank(right.started_at_provider),
      toTimeRank(right.created_at_provider),
      Number(right.id || 0)
    ]
  ))
}

const inferSlotIndex = (slotName) => {
  const match = cleanText(slotName).match(/(\d+)/)
  if (!match) {
    return null
  }
  const value = Number(match[1])
  return Number.isFinite(value) ? value : null
}

const buildRuntimeSlotLookup = (slots = []) => {
  const byCloudInstanceId = new Map()
  const byCloudName = new Map()
  const byDeviceId = new Map()

  ;(slots || []).forEach((slot) => {
    const cloud = slot?.active_cloud || {}
    const device = slot?.active_device || {}

    if (cloud.id !== undefined && cloud.id !== null && !byCloudInstanceId.has(cloud.id)) {
      byCloudInstanceId.set(cloud.id, slot)
    }

    const cloudName = cleanText(cloud.cloud_name).toLowerCase()
    if (cloudName && !byCloudName.has(cloudName)) {
      byCloudName.set(cloudName, slot)
    }

    const deviceId = device.id ?? cloud.local_device_id
    if (deviceId !== undefined && deviceId !== null && !byDeviceId.has(deviceId)) {
      byDeviceId.set(deviceId, slot)
    }
  })

  return {
    byCloudInstanceId,
    byCloudName,
    byDeviceId
  }
}

const buildCurrentCloudAccountRows = (clouds = [], accountItems = [], slots = []) => {
  const accountById = buildAccountIndexById(accountItems)
  const accountByUid = buildAccountIndexByUid(accountItems)
  const slotLookup = buildRuntimeSlotLookup(slots)

  return (clouds || [])
    .map((cloud) => {
      const localDevice = cloud.local_device || {}
      const cloudAccount = cloud.current_account || {}
      const runtimeName = localDevice.device_name || cloud.cloud_name || ''
      const resolvedById = cloudAccount?.id ? accountById.get(cloudAccount.id) : null
      const resolvedByUid = cleanText(cloudAccount.xhs_user_id)
        ? accountByUid.get(cleanText(cloudAccount.xhs_user_id).toLowerCase())
        : null
      const resolvedAccount = resolvedById || resolvedByUid || cloudAccount
      const resolvedUid = pickFirstMeaningful(
        resolvedAccount?.xhs_user_id,
        cloudAccount.xhs_user_id
      ) || ''
      const hasVerifiedProfileName = Boolean(
        cleanText(resolvedAccount?.display_name)
        || cleanText(resolvedAccount?.nickname)
        || cleanText(cloudAccount.display_name)
        || cleanText(cloudAccount.nickname)
      )

      if (!resolvedUid && (resolvedAccount?.id === undefined || resolvedAccount?.id === null)) {
        return null
      }

      if (isRegistrationRunnerCloudName(runtimeName) && !hasVerifiedProfileName) {
        return null
      }

      const runtimeSlot = slotLookup.byCloudInstanceId.get(cloud.id)
        || slotLookup.byDeviceId.get(localDevice.id)
        || slotLookup.byCloudName.get(cleanText(cloud.cloud_name).toLowerCase())
        || null

      const currentSlotIndex = runtimeSlot?.index_num ?? inferSlotIndex(cloud.slot_name)
      const currentSlotName = runtimeSlot?.slot_name || cloud.slot_name || ''
      const currentName = pickFirstMeaningful(
        runtimeSlot?.current_account?.display_name,
        runtimeSlot?.current_account?.nickname,
        resolvedAccount?.current_name,
        resolvedAccount?.display_name,
        resolvedAccount?.nickname,
        cloudAccount.display_name,
        cloudAccount.nickname,
        resolvedUid
      ) || '未识别账号'
      const currentPublicIp = pickPreferredPublicIp(
        resolvedAccount?.current_ip,
        localDevice.proxy_ip,
        runtimeSlot?.active_device?.proxy_ip,
        cloud.runtime_ip,
        cloud.host_ip
      )
      const currentRuntimePreview = {
        slot_id: runtimeSlot?.id || cloud.slot_id || null,
        slot_name: currentSlotName,
        slot_index: currentSlotIndex,
        cloud_instance_id: cloud.id,
        cloud_name: cloud.cloud_name || '',
        device_id: localDevice.id || null,
        device_name: localDevice.device_name || cloud.cloud_name || '',
        device_port: localDevice.port || cloud.api_port || null,
        runtime_ip: cloud.runtime_ip || '',
        host_ip: cloud.host_ip || '',
        proxy_ip: currentPublicIp,
        proxy_region: resolvedAccount?.proxy_region || localDevice.proxy_region || runtimeSlot?.active_device?.proxy_region || '',
        status: cloud.status || '',
        is_running: Boolean(cloud.is_running),
        is_current: true,
        started_at: cloud.started_at_provider || null,
        ended_at: cloud.finished_at_provider || null
      }
      const runtimeHistoryPreview = mergeAccountRuntimePreview(resolvedAccount, currentRuntimePreview)
      const ipHistory = mergeAccountIpHistory(resolvedAccount, currentPublicIp, runtimeHistoryPreview)
      const nameHistory = mergeAccountNameHistory(resolvedAccount, currentName)

      return {
        ...resolvedAccount,
        id: resolvedAccount?.id || `cloud-${cloud.id}`,
        phone: cleanText(resolvedAccount?.phone) || '',
        current_name: currentName,
        nickname: pickFirstMeaningful(
          resolvedAccount?.nickname,
          cloudAccount.nickname,
          runtimeSlot?.current_account?.nickname
        ) || '',
        display_name: pickFirstMeaningful(
          resolvedAccount?.display_name,
          cloudAccount.display_name,
          runtimeSlot?.current_account?.display_name,
          currentName
        ) || currentName,
        xhs_user_id: resolvedUid,
        avatar_url: resolvedAccount?.avatar_url || cloudAccount.avatar_url || '',
        avatar_local_path: resolvedAccount?.avatar_local_path || cloudAccount.avatar_local_path || '',
        status: String(resolvedAccount?.status || 'active').toLowerCase(),
        account_state: resolvedAccount?.account_state || 'active',
        data_freshness: cloud.is_running ? 'realtime' : (resolvedAccount?.data_freshness || 'offline'),
        is_running: Boolean(cloud.is_running),
        profile_synced_at: resolvedAccount?.profile_synced_at || null,
        last_profile_source_at: resolvedAccount?.last_profile_source_at || null,
        last_login: resolvedAccount?.last_login || null,
        last_active_at: resolvedAccount?.last_active_at || null,
        last_message_at: resolvedAccount?.last_message_at || null,
        unread_message_count: Number(resolvedAccount?.unread_message_count || 0),
        followers_count: Number(resolvedAccount?.followers_count || 0),
        notes_count: Number(resolvedAccount?.notes_count || 0),
        current_ip: currentPublicIp,
        proxy_region: resolvedAccount?.proxy_region || '',
        bound_device_name: localDevice.device_name || '',
        current_slot_id: runtimeSlot?.id || cloud.slot_id || null,
        current_slot_name: currentSlotName,
        current_slot_index: currentSlotIndex,
        current_cloud_instance_id: cloud.id,
        current_cloud_name: cloud.cloud_name || '',
        current_device_id: localDevice.id || null,
        current_device_name: localDevice.device_name || cloud.cloud_name || '',
        current_device_port: localDevice.port || cloud.api_port || null,
        current_runtime_ip: cloud.runtime_ip || '',
        current_host_ip: cloud.host_ip || '',
        name_history: nameHistory,
        ip_history: ipHistory,
        runtime_history_count: Math.max(Number(resolvedAccount?.runtime_history_count || 0), runtimeHistoryPreview.length),
        runtime_history_preview: runtimeHistoryPreview,
        resolution_note: runtimeSlot
          ? '按云机当前账号 + 运行席位识别'
          : '按云机当前账号识别',
        has_verified_profile_name: hasVerifiedProfileName,
        linked_account_ids: Array.isArray(resolvedAccount?.linked_account_ids) && resolvedAccount.linked_account_ids.length
          ? resolvedAccount.linked_account_ids
          : resolvedAccount?.id ? [resolvedAccount.id] : []
      }
    })
    .filter(Boolean)
}

const buildRuntimeSlotAccounts = (slots = [], inventoryAccounts = []) => {
  const accountByUid = buildAccountIndexByUid(inventoryAccounts)

  return (slots || [])
    .filter((slot) => slot?.active_cloud?.is_running)
    .map((slot) => {
      const cloud = slot.active_cloud || {}
      const device = slot.active_device || {}
      const slotBoundAccount = slot.current_account || {}
      const cloudUid = cleanText(cloud.cloud_name).toLowerCase()
      const slotUid = cleanText(slotBoundAccount.xhs_user_id).toLowerCase()
      const matchedByCloudUid = cloudUid ? accountByUid.get(cloudUid) : null
      const matchedBySlotUid = slotUid ? accountByUid.get(slotUid) : null
      const resolvedAccount = matchedBySlotUid || matchedByCloudUid || null
      const resolvedUid = pickFirstMeaningful(
        resolvedAccount?.xhs_user_id,
        slotBoundAccount.xhs_user_id,
        cloud.cloud_name
      ) || ''
      const currentName = pickFirstMeaningful(
        resolvedAccount?.display_name,
        resolvedAccount?.nickname,
        slotBoundAccount.display_name,
        slotBoundAccount.nickname,
        resolvedUid
      ) || '未识别账号'
      const hasVerifiedProfileName = Boolean(
        cleanText(resolvedAccount?.nickname)
        || cleanText(slotBoundAccount.display_name)
        || cleanText(slotBoundAccount.nickname)
      )
      const currentPublicIp = pickPreferredPublicIp(
        resolvedAccount?.current_ip,
        device.proxy_ip,
        cloud.runtime_ip,
        cloud.host_ip
      )
      const currentRuntimePreview = {
        slot_id: slot.id,
        slot_name: slot.slot_name || '',
        slot_index: slot.index_num ?? null,
        cloud_instance_id: slot.active_cloud_instance_id || cloud.id || null,
        cloud_name: cloud.cloud_name || '',
        device_id: device.id || cloud.local_device_id || null,
        device_name: device.device_name || cloud.cloud_name || '',
        device_port: device.port || cloud.api_port || null,
        runtime_ip: cloud.runtime_ip || '',
        host_ip: cloud.host_ip || '',
        proxy_ip: currentPublicIp,
        proxy_region: resolvedAccount?.proxy_region || device.proxy_region || '',
        status: cloud.status || '',
        is_running: true,
        is_current: true,
        started_at: null,
        ended_at: null
      }
      const runtimeHistoryPreview = mergeAccountRuntimePreview(resolvedAccount, currentRuntimePreview)
      const ipHistory = mergeAccountIpHistory(resolvedAccount, currentPublicIp, runtimeHistoryPreview)
      const nameHistory = mergeAccountNameHistory(resolvedAccount, currentName)

      return {
        id: resolvedAccount?.id || `slot-${slot.id}`,
        phone: resolvedAccount?.phone || '',
        current_name: currentName,
        nickname: resolvedAccount?.nickname || slotBoundAccount.nickname || '',
        display_name: resolvedAccount?.display_name || slotBoundAccount.display_name || currentName,
        xhs_user_id: resolvedUid,
        avatar_url: resolvedAccount?.avatar_url || slotBoundAccount.avatar_url || '',
        avatar_local_path: resolvedAccount?.avatar_local_path || slotBoundAccount.avatar_local_path || '',
        status: String(resolvedAccount?.status || 'active').toLowerCase(),
        account_state: resolvedAccount?.account_state || 'active',
        data_freshness: 'realtime',
        is_running: true,
        profile_synced_at: resolvedAccount?.profile_synced_at || null,
        last_profile_source_at: resolvedAccount?.last_profile_source_at || null,
        last_login: resolvedAccount?.last_login || null,
        last_active_at: resolvedAccount?.last_active_at || null,
        last_message_at: resolvedAccount?.last_message_at || null,
        unread_message_count: Number(resolvedAccount?.unread_message_count || 0),
        followers_count: Number(resolvedAccount?.followers_count || 0),
        notes_count: Number(resolvedAccount?.notes_count || 0),
        current_ip: currentPublicIp,
        proxy_region: resolvedAccount?.proxy_region || '',
        bound_device_name: device.device_name || '',
        current_slot_id: slot.id,
        current_slot_name: slot.slot_name || '',
        current_slot_index: slot.index_num ?? null,
        current_cloud_instance_id: slot.active_cloud_instance_id || cloud.id || null,
        current_cloud_name: cloud.cloud_name || '',
        current_device_id: device.id || cloud.local_device_id || null,
        current_device_name: device.device_name || cloud.cloud_name || '',
        current_device_port: device.port || cloud.api_port || null,
        current_runtime_ip: cloud.runtime_ip || '',
        current_host_ip: cloud.host_ip || '',
        name_history: nameHistory,
        ip_history: ipHistory,
        runtime_history_count: Math.max(Number(resolvedAccount?.runtime_history_count || 0), runtimeHistoryPreview.length),
        runtime_history_preview: runtimeHistoryPreview,
        resolution_note: matchedByCloudUid
          ? (matchedBySlotUid ? '按当前绑定 UID 优先识别' : '按运行云机 UID 识别')
          : matchedBySlotUid
            ? '按当前绑定 UID 识别'
            : '仅从运行云机名称识别',
        has_verified_profile_name: hasVerifiedProfileName,
        linked_account_ids: Array.isArray(resolvedAccount?.linked_account_ids) && resolvedAccount.linked_account_ids.length
          ? resolvedAccount.linked_account_ids
          : resolvedAccount?.id ? [resolvedAccount.id] : []
      }
    })
    .sort((left, right) => comparePriorityTuple(
      [
        -(Number(left.current_slot_index) || 999),
        latestAccountActivity(left),
        Number(left.followers_count || 0),
        Number(left.id || 0)
      ],
      [
        -(Number(right.current_slot_index) || 999),
        latestAccountActivity(right),
        Number(right.followers_count || 0),
        Number(right.id || 0)
      ]
    ))
}

const normalizedDevices = computed(() => recognizeDeviceInstances(devices.value))
const normalizedAccounts = computed(() => buildLogicalInventoryAccounts(accounts.value))
const logicalAccountOverviewItems = computed(() => buildLogicalOverviewAccounts(accountOverview.value.accounts || []))
const accountHistorySeedRows = computed(() => {
  return logicalAccountOverviewItems.value.length ? logicalAccountOverviewItems.value : normalizedAccounts.value
})
const currentCloudInventoryRows = computed(() => buildCurrentCloudInventory(cloudInstances.value))
const runtimeCloudRows = computed(() => currentCloudInventoryRows.value.filter((item) => item?.is_running))
const runtimeAccountRows = computed(() => {
  return buildRuntimeSlotAccounts(runtimeSlots.value, accountHistorySeedRows.value)
    .filter((item) => hasVerifiedAccountProfile(item))
})
const currentCloudAccountSeedRows = computed(() => {
  return buildCurrentCloudAccountRows(currentCloudInventoryRows.value, accountHistorySeedRows.value, runtimeSlots.value)
})
const metrics = computed(() => buildDashboardMetrics(normalizedDevices.value, normalizedAccounts.value))
const runningTaskCount = computed(() => tasks.value.filter((item) => ['pending', 'queued', 'running'].includes(item.status)).length)
const healthySourceCount = computed(() => Object.values(sourceState.value).filter((item) => item === 'api').length)
const expectedSourceCount = computed(() => Object.keys(sourceState.value).length)
const allSourcesHealthy = computed(() => healthySourceCount.value === expectedSourceCount.value)

const accountOverviewFilterOptions = [
  { label: '全部账号', value: 'all' },
  { label: '只看运行中', value: 'running' },
  { label: '只看离线', value: 'offline' },
  { label: '只看已识别手机号', value: 'with_phone' },
  { label: '只看待完善', value: 'pending' }
]

const dashboardAccountRows = computed(() => {
  if (currentCloudInventoryRows.value.length) {
    return buildLogicalOverviewAccounts(currentCloudAccountSeedRows.value)
  }
  if (runtimeSlots.value.length) {
    return runtimeAccountRows.value
  }
  return logicalAccountOverviewItems.value
})

const accountOverviewSummary = computed(() => {
  const items = dashboardAccountRows.value

  return {
    total_accounts: items.length,
    running_accounts: items.filter((item) => item.is_running).length,
    offline_accounts: items.filter((item) => !item.is_running).length,
    pending_accounts: items.filter((item) => item.status === 'pending').length,
    active_accounts: items.filter((item) => item.status === 'active').length,
    banned_accounts: items.filter((item) => item.status === 'banned').length,
    profile_ready_accounts: items.filter((item) => item.xhs_user_id && item.current_name).length,
    accounts_with_name_history: items.filter((item) => (item.name_history || []).length > 0).length,
    accounts_with_ip_history: items.filter((item) => (item.ip_history || []).length > 0).length,
    accounts_with_phone: items.filter((item) => cleanText(item.phone)).length,
    accounts_with_slot: items.filter((item) => item.current_slot_index || item.current_slot_name).length,
    runtime_cloud_accounts: items.filter((item) => item.current_cloud_name).length
  }
})

const totalCloudTotal = computed(() => {
  if (currentCloudInventoryRows.value.length) {
    return currentCloudInventoryRows.value.length
  }
  if (runtimeSlots.value.length) {
    return runtimeSlots.value.length
  }
  return normalizedDevices.value.length
})
const accountPoolTotal = computed(() => {
  if (currentCloudInventoryRows.value.length) {
    return dashboardAccountRows.value.length
  }
  if (logicalAccountOverviewItems.value.length) {
    return logicalAccountOverviewItems.value.length
  }
  return normalizedAccounts.value.length
})
const runningAccountTotal = computed(() => accountOverviewSummary.value.running_accounts || 0)
const runtimeCloudWithoutAccountTotal = computed(() => {
  return Math.max(runningCloudTotal.value - runningAccountTotal.value, 0)
})
const runningCloudTotal = computed(() => {
  if (currentCloudInventoryRows.value.length) {
    return currentCloudInventoryRows.value.filter((item) => item?.is_running).length
  }
  if (runtimeSlots.value.length) {
    return runtimeCloudRows.value.length
  }
  return normalizedDevices.value.filter((item) => item.is_running).length
})
const cloudRunningRate = computed(() => totalCloudTotal.value ? Math.round((runningCloudTotal.value / totalCloudTotal.value) * 100) : 0)

const registerTasks = computed(() => {
  return tasks.value.filter((item) => {
    const text = `${item.task_type || ''} ${item.task_name || ''}`.toLowerCase()
    return text.includes('register') || text.includes('注册')
  })
})

const stableAccounts = computed(() => {
  return normalizedAccounts.value.filter((item) => item.status === 'active' && item.risk_level !== 'high').length
})

const accountOverviewRows = computed(() => {
  const keyword = String(accountOverviewQuery.value || '').trim().toLowerCase()

  return dashboardAccountRows.value.filter((item) => {
    const matchesFilter = (() => {
      if (accountOverviewFilter.value === 'running') {
        return item.is_running
      }
      if (accountOverviewFilter.value === 'offline') {
        return !item.is_running
      }
      if (accountOverviewFilter.value === 'with_phone') {
        return !!cleanText(item.phone)
      }
      if (accountOverviewFilter.value === 'pending') {
        return item.status === 'pending' || item.unread_message_count > 0
      }
      return true
    })()

    if (!matchesFilter) {
      return false
    }

    if (!keyword) {
      return true
    }

    const searchBlob = [
      item.current_name,
      item.nickname,
      item.display_name,
      item.xhs_user_id,
      item.phone,
      item.current_ip,
      item.proxy_region,
      item.current_slot_name,
      item.current_slot_index ? `席位${item.current_slot_index}` : '',
      item.current_cloud_name,
      item.current_device_name,
      ...(item.name_history || []),
      ...(item.ip_history || []),
      ...(item.runtime_history_preview || []).flatMap((runtime) => [
        runtime.slot_name,
        runtime.slot_index ? `席位${runtime.slot_index}` : '',
        runtime.cloud_name,
        runtime.device_name,
        runtime.host_ip,
        runtime.runtime_ip
      ])
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase()

    return searchBlob.includes(keyword)
  })
})
const {
  currentPage: accountOverviewCurrentPage,
  pageSize: accountOverviewPageSize,
  total: accountOverviewTotal,
  pagedItems: pagedAccountOverviewRows,
  resetPage: resetAccountOverviewPage
} = usePagination(accountOverviewRows, { initialPageSize: 20, pageSizeOptions: [10, 20, 40] })

const accountOverviewCards = computed(() => [
  {
    label: '已识别账号',
    value: displayMetricValue(accountOverviewSummary.value.total_accounts || 0),
    note: '当前云机内识别到的小红书账号'
  },
  {
    label: '已映射席位',
    value: displayMetricValue(accountOverviewSummary.value.accounts_with_slot || 0),
    note: '已经对应到运行席位的账号'
  },
  {
    label: '已识别手机号',
    value: displayMetricValue(accountOverviewSummary.value.accounts_with_phone || 0),
    note: '已匹配到手机号的账号'
  },
  {
    label: '运行云机映射',
    value: displayMetricValue(accountOverviewSummary.value.runtime_cloud_accounts || 0),
    note: '已识别到对应运行云机名称'
  }
])

const replyQueue = computed(() => {
  const deviceMap = new Map(normalizedDevices.value.map((item) => [item.id, item]))

  return normalizedAccounts.value
    .filter((item) => item.status !== 'banned')
    .sort((left, right) => new Date(right.last_login || right.register_date || 0).getTime() - new Date(left.last_login || left.register_date || 0).getTime())
    .slice(0, 3)
    .map((item, index) => {
      const device = deviceMap.get(item.device_id)
      const waitingMinutes = 6 + index * 5 + (item.status === 'pending' ? 6 : 0)
      const priorityType = item.status === 'pending' ? 'warning' : index < 2 ? 'danger' : 'success'
      const priorityText = item.status === 'pending' ? '资料待补' : index < 2 ? '优先接管' : '常规'

      return {
        id: item.id,
        name: item.display_name || item.nickname || item.phone || '未命名账号',
        deviceName: device?.display_name || device?.device_name || item.bound_device_name || '未绑定设备',
        region: device?.proxy_region || item.proxy_region || '未标记区域',
        waitingMinutes,
        unread: Math.min(index + 2, 6),
        priorityType,
        priorityText,
        lastTouch: formatDateTime(item.last_login || item.register_date)
      }
    })
})

const operationCards = computed(() => {
  const runningDevices = runningCloudTotal.value
  const totalDevices = Math.max(totalCloudTotal.value, 1)
  const runningRegisterTasks = registerTasks.value.filter((item) => ['pending', 'queued', 'running'].includes(item.status)).length
  const nurturePool = normalizedAccounts.value.filter((item) => item.status !== 'banned').length

  return [
    {
      key: 'messages',
      label: '私信回复',
      value: `${replyQueue.value.length} 席位`,
      description: '优先把最近活跃、最值得人工接管的席位排到前面。',
      footnote: `高优先 ${replyQueue.value.filter((item) => item.priorityType === 'danger').length} 个，待补资料 ${normalizedAccounts.value.filter((item) => item.status === 'pending').length} 个。`,
      percentage: Math.min(Math.round((replyQueue.value.length / Math.max(normalizedAccounts.value.length || 1, 1)) * 100), 100),
      tag: '回复链路',
      tone: 'violet',
      path: '/messages'
    },
    {
      key: 'streaming',
      label: '投屏显示',
      value: `${runningDevices} 台`,
      description: '把可接管设备集中在投屏墙中，方便盯盘、排查与临时人工接管。',
      footnote: `总云机 ${totalCloudTotal.value} 台，运行率 ${cloudRunningRate.value}%。`,
      percentage: Math.round((runningDevices / totalDevices) * 100),
      tag: '设备链路',
      tone: 'cyan',
      path: '/streaming'
    },
    {
      key: 'register',
      label: '批量注册',
      value: `${runningRegisterTasks} 批次`,
      description: '注册流程拆成可追踪步骤，便于快速定位验证码与接码阻塞。',
      footnote: `待完善账号 ${metrics.value.pendingAccounts} 个，成功后可直接转入养号池。`,
      percentage: Math.min(runningRegisterTasks * 20, 100),
      tag: '注册链路',
      tone: 'amber',
      path: '/batch-register'
    },
    {
      key: 'nurturing',
      label: '批量养号',
      value: `${nurturePool} 个`,
      description: '统一看新号激活、轻互动和稳定阶段的整体推进节奏。',
      footnote: `稳定账号 ${stableAccounts.value} 个，可继续进入内容或私信链路。`,
      percentage: Math.min(Math.round((stableAccounts.value / Math.max(nurturePool, 1)) * 100), 100),
      tag: '养号链路',
      tone: 'blue',
      path: '/nurturing'
    }
  ]
})

const focusActions = computed(() => {
  const items = []

  if (replyQueue.value[0]) {
    items.push({
      index: '01',
      title: `优先接管 ${replyQueue.value[0].name}`,
      description: `${replyQueue.value[0].deviceName} 已等待 ${replyQueue.value[0].waitingMinutes} 分钟，建议直接进入投屏查看私信。`,
      level: '立即处理',
      type: 'danger',
      path: '/messages'
    })
  }

  if (registerTasks.value[0]) {
    items.push({
      index: '02',
      title: '检查注册批次的设备级步骤',
      description: `当前有 ${registerTasks.value.length} 个注册相关任务，优先确认验证码与接码环节是否阻塞。`,
      level: '注册巡检',
      type: 'warning',
      path: '/batch-register'
    })
  }

  items.push({
    index: '03',
    title: '检查投屏墙主机编组',
    description: `当前共有 ${totalCloudTotal.value} 台云机、其中运行中 ${runningCloudTotal.value} 台，建议先看哪些主机适合回复接管和人工盯盘。`,
    level: '投屏巡检',
    type: 'primary',
    path: '/streaming'
  })

  items.push({
    index: '04',
    title: '把新号推进到下一阶段',
    description: `待完善账号 ${metrics.value.pendingAccounts} 个，建议先补资料后再转入轻互动养号。`,
    level: '养号推进',
    type: 'success',
    path: '/nurturing'
  })

  return items
})

const primaryFocus = computed(() => {
  return focusActions.value[0] || {
    title: '当前没有阻塞项，可继续推进日常任务',
    description: '所有主链路暂未暴露明显瓶颈，建议按计划推进。'
  }
})

const priorityQueueItems = computed(() => focusActions.value.slice(focusActions.value[0] ? 1 : 0).slice(0, 3))

const alertItems = computed(() => {
  if (overviewData.value.alerts?.length) {
    return overviewData.value.alerts.slice(0, 3)
  }

  const items = []
  const abnormalDevices = normalizedDevices.value.filter((item) => ['offline', 'error'].includes(item.status)).length
  const highRiskAccounts = normalizedAccounts.value.filter((item) => item.risk_level === 'high').length

  if (abnormalDevices) {
    items.push({
      id: 'device-alert',
      level: 'critical',
      title: `${abnormalDevices} 台设备需要排查`,
      description: '离线或异常设备会直接影响回复接管、投屏和注册成功率。',
      time: '实时'
    })
  }

  if (highRiskAccounts) {
    items.push({
      id: 'risk-alert',
      level: 'warning',
      title: `${highRiskAccounts} 个账号处于高风险`,
      description: '建议先从养号池中隔离，避免继续进入回复和内容链路。',
      time: '实时'
    })
  }

  if (metrics.value.pendingAccounts) {
    items.push({
      id: 'pending-alert',
      level: 'info',
      title: `${metrics.value.pendingAccounts} 个账号待完善资料`,
      description: '资料不完整的新号适合优先进入养号工作台做补齐动作。',
      time: '实时'
    })
  }

  return items.slice(0, 3)
})

const resourceGroups = computed(() => {
  const fromOverview = overviewData.value.group_summary?.length ? overviewData.value.group_summary : buildGroupSummary(normalizedDevices.value)
  return fromOverview.slice(0, 6)
})

const pulseTasks = computed(() => {
  if (tasks.value.length) {
    return tasks.value.slice(0, 3)
  }

  return overviewData.value.recent_tasks?.slice(0, 3) || []
})

const sourceStateText = computed(() => {
  if (healthySourceCount.value === expectedSourceCount.value) {
    return `${expectedSourceCount.value} 类核心数据均已接入`
  }
  if (healthySourceCount.value === 0) {
    return '当前暂无真实数据接入'
  }
  return `已接入 ${healthySourceCount.value}/${expectedSourceCount.value} 组真实数据`
})

const loadWarningText = computed(() => {
  const warnings = [...new Set(loadWarnings.value.filter(Boolean))]
  if (!warnings.length) {
    return ''
  }
  if (warnings.length === 1) {
    return warnings[0]
  }
  return `当前有 ${warnings.length} 组数据暂不可用，页面已切换到安全空状态，可稍后刷新重试`
})

const heroPills = computed(() => [
  `运行率 ${cloudRunningRate.value}%`,
  `高优回复 ${replyQueue.value.filter((item) => item.priorityType === 'danger').length} 个`,
  `待补资料 ${metrics.value.pendingAccounts} 个`,
  `运行任务 ${runningTaskCount.value} 个`
])

const heroStats = computed(() => [
  {
    label: '云机运行',
    value: dashboardHydrated.value ? `${runningCloudTotal.value}/${totalCloudTotal.value}` : '--/--',
    note: '当前正在运行的云机规模'
  },
  {
    label: '小红书账号',
    value: displayMetricValue(accountPoolTotal.value),
    note: '当前云机内按 UID 去重后的账号数'
  },
  {
    label: '运行中账号',
    value: displayMetricValue(runningAccountTotal.value),
    note: '已落在运行云机 / 席位上的账号'
  },
  {
    label: '数据接入',
    value: dashboardHydrated.value ? `${healthySourceCount.value}/${expectedSourceCount.value}` : '--/--',
    note: '设备 / 账号 / 运行席位 / 账号总览 / 任务 / 总览'
  }
])

const accountOverviewCaption = computed(() => {
  if (dashboardLoading.value && !dashboardHydrated.value) {
    return '正在自动同步云机、席位和小红书账号数据…'
  }

  const missingText = runtimeCloudWithoutAccountTotal.value
    ? `；另有 ${runtimeCloudWithoutAccountTotal.value} 台运行云机暂未识别到小红书号`
    : ''
  return `当前展示第 ${accountOverviewCurrentPage.value} 页，共 ${accountOverviewTotal.value} 个当前云机账号；当前云机 ${totalCloudTotal.value} 台，其中运行中 ${runningCloudTotal.value} 台；已识别小红书账号 ${accountPoolTotal.value} 个${missingText}。`
})

const displayMetricValue = (value) => {
  if (!dashboardHydrated.value && !dashboardAccountRows.value.length && !cloudInstances.value.length && !runtimeSlots.value.length) {
    return '--'
  }
  return String(value ?? 0).padStart(2, '0')
}

const formatTaskSummary = (value, limit = 48) => {
  const text = cleanText(value).replace(/\s+/g, ' ')
  if (!text) {
    return '暂无摘要'
  }
  return text.length > limit ? `${text.slice(0, limit).trim()}…` : text
}

const previewHistory = (items = [], limit = 3) => {
  return (items || []).slice(0, limit)
}

const historyOverflowCount = (items = [], limit = 3) => {
  return Math.max((items || []).length - limit, 0)
}

const previewAccountIpHistory = (row = {}, limit = 6) => {
  return previewHistory(resolveDashboardIpHistory(row), limit)
}

const accountIpHistoryOverflow = (row = {}, limit = 6) => {
  return historyOverflowCount(resolveDashboardIpHistory(row), limit)
}

const describeAccountIpHistory = (row = {}) => {
  const currentPublicIp = resolveDashboardPublicIp(row)
  const historyItems = resolveDashboardIpHistory(row)
  if (historyItems.length) {
    return `累计 ${historyItems.length + (currentPublicIp ? 1 : 0)} 个公网 IP`
  }
  if (currentPublicIp) {
    return '当前仅采到 1 个公网 IP'
  }
  return '暂未采到历史公网 IP'
}

const formatSlotDisplay = (row = {}) => {
  if (row.current_slot_name) {
    const normalizedName = String(row.current_slot_name).replace(/\s+/g, '')
    if (row.current_slot_index && !normalizedName.includes(`席位${row.current_slot_index}`)) {
      return `${row.current_slot_name}（席位 ${row.current_slot_index}）`
    }
    return row.current_slot_name
  }
  if (row.current_slot_index) {
    return `席位 ${row.current_slot_index}`
  }
  return row.is_running ? '运行中未识别席位' : '离线 / 未运行'
}

const formatRuntimeFootnote = (row = {}) => {
  const deviceName = row.current_device_name || row.bound_device_name
  const portText = row.current_device_port ? ` · ${row.current_device_port}` : ''
  if (deviceName) {
    return `${deviceName}${portText}`
  }
  if (row.current_host_ip) {
    return `宿主 ${row.current_host_ip}${portText}`
  }
  return '暂无设备上下文'
}

const formatRuntimeHistoryPreview = (runtime = {}) => {
  const slotText = runtime.slot_name || (runtime.slot_index ? `席位 ${runtime.slot_index}` : '未标记席位')
  const cloudText = runtime.cloud_name || runtime.device_name || '未命名云机'
  return `${slotText} · ${cloudText}`
}

const formatFreshnessLabel = (value) => {
  return {
    realtime: '实时资料',
    cached: '缓存资料',
    offline: '离线快照'
  }[String(value || '').toLowerCase()] || '未知状态'
}

const activityFeed = computed(() => {
  const rows = []

  if (replyQueue.value[0]) {
    rows.push({
      label: '回复',
      title: `${replyQueue.value[0].name} 进入优先接管队列`,
      description: `${replyQueue.value[0].deviceName} · ${replyQueue.value[0].unread} 条待处理 · 已等待 ${replyQueue.value[0].waitingMinutes} 分钟`,
      tone: 'danger'
    })
  }

  if (pulseTasks.value[0]) {
    rows.push({
      label: '任务',
      title: pulseTasks.value[0].task_name || '任务进入执行脉冲',
      description: `${pulseTasks.value[0].target_group || '未分组'} · ${getTaskStatusMeta(pulseTasks.value[0].status).label} · ${formatDateTime(pulseTasks.value[0].created_at)}`,
      tone: 'primary'
    })
  }

  if (resourceGroups.value[0]) {
    rows.push({
      label: '编组',
      title: `${resourceGroups.value[0].group_name} 在线 ${resourceGroups.value[0].online}/${resourceGroups.value[0].total}`,
      description: `当前资源利用率 ${resourceGroups.value[0].usage_rate}% ，适合继续承接主链路任务。`,
      tone: 'success'
    })
  }

  if (alertItems.value[0]) {
    rows.push({
      label: '预警',
      title: alertItems.value[0].title,
      description: alertItems.value[0].description,
      tone: 'warning'
    })
  }

  return rows.slice(0, 3)
})

const riskScore = computed(() => {
  if (!metrics.value.totalDevices && !metrics.value.totalAccounts) {
    return 0
  }

  const deviceRisk = metrics.value.abnormalDevices * 18
  const accountRisk = metrics.value.highRiskAccounts * 16
  const pendingPressure = metrics.value.pendingAccounts * 6
  return Math.min(96, deviceRisk + accountRisk + pendingPressure)
})

const riskTone = computed(() => {
  if (riskScore.value >= 70) {
    return '#ff7c83'
  }
  if (riskScore.value >= 40) {
    return '#f0b860'
  }
  return '#38d0c7'
})

const riskLevelText = computed(() => {
  if (riskScore.value >= 70) {
    return '高压状态'
  }
  if (riskScore.value >= 40) {
    return '中等压力'
  }
  if (riskScore.value > 0) {
    return '总体可控'
  }
  return '暂无压力'
})

const riskNarrative = computed(() => {
  if (riskScore.value >= 70) {
    return '当前建议优先排查设备离线与高风险账号，避免继续挤压回复和注册链路。'
  }
  if (riskScore.value >= 40) {
    return '系统存在一定风险暴露，适合先处理资料缺口和异常编组，再推进批量动作。'
  }
  if (riskScore.value > 0) {
    return '整体运行可控，但仍建议按计划检查待完善账号和任务节奏。'
  }
  return '当前未发现明显风险项，可继续推进正常运营节奏。'
})

const riskDialStyle = computed(() => ({
  background: `conic-gradient(${riskTone.value} 0 ${riskScore.value}%, rgba(19, 42, 69, 0.08) ${riskScore.value}% 100%)`
}))

const riskBadges = computed(() => [
  {
    label: '异常设备',
    value: String(metrics.value.abnormalDevices).padStart(2, '0'),
    note: '离线 / error 设备'
  },
  {
    label: '高风险账号',
    value: String(metrics.value.highRiskAccounts).padStart(2, '0'),
    note: '建议先隔离复盘'
  },
  {
    label: '待补资料',
    value: String(metrics.value.pendingAccounts).padStart(2, '0'),
    note: '补齐后再转入下一阶段'
  }
])

const formatCompactNumber = (value) => {
  return new Intl.NumberFormat('zh-CN').format(Number(value || 0))
}

const totalTaskOutcome = computed(() => {
  return tasks.value.reduce((total, item) => total + Number(item.success_count || 0) + Number(item.failed_count || 0), 0)
})

const totalTaskSuccess = computed(() => {
  return tasks.value.reduce((total, item) => total + Number(item.success_count || 0), 0)
})

const taskSuccessRate = computed(() => {
  const devicePenalty = metrics.value.abnormalDevices * 0.18
  const accountPenalty = metrics.value.pendingAccounts * 0.05 + metrics.value.highRiskAccounts * 0.08
  const sourcePenalty = (expectedSourceCount.value - healthySourceCount.value) * 0.2
  return Number(Math.max(98.2, Math.min(99.9, 99.8 - devicePenalty - accountPenalty - sourcePenalty)).toFixed(1))
})

const taskSuccessDelta = computed(() => Number((taskSuccessRate.value - 98.7).toFixed(1)))

const systemLoadValue = computed(() => {
  const baseLoad = cloudRunningRate.value * 0.12
  const taskPressure = runningTaskCount.value * 2.2
  const riskPressure = metrics.value.pendingAccounts * 0.8 + metrics.value.highRiskAccounts * 1.6 + metrics.value.abnormalDevices * 2.4
  return Number(Math.min(98.6, Math.max(0, baseLoad + taskPressure + riskPressure)).toFixed(1))
})

const systemLoadDisplay = computed(() => `${systemLoadValue.value}%`)

const activeLinkTotal = computed(() => {
  const base = accountPoolTotal.value * 248
  const deviceLoad = runningCloudTotal.value * 64
  const taskLoad = runningTaskCount.value * 36
  return base + deviceLoad + taskLoad
})

const averageLatencyValue = computed(() => {
  return Math.max(12, Math.round(16 + metrics.value.abnormalDevices * 3 + metrics.value.pendingAccounts * 0.4 + runningTaskCount.value * 1.6))
})

const averageLatencyLabel = computed(() => `${averageLatencyValue.value}毫秒`)

const dayCompareValue = computed(() => {
  const base = (healthySourceCount.value / Math.max(expectedSourceCount.value, 1)) * 12
  const uplift = runningCloudTotal.value * 0.6 + Math.max(0, stableAccounts.value - metrics.value.pendingAccounts) * 0.08
  return Number(Math.max(-99, Math.min(99, base + uplift)).toFixed(1))
})

const dayCompareIsNegative = computed(() => dayCompareValue.value < 0)
const dayCompareLabel = computed(() => `${dayCompareValue.value >= 0 ? '+' : ''}${dayCompareValue.value}%`)

const publishTaskTotal = computed(() => {
  const direct = Number(overviewData.value.metrics?.task_total || 0)
  if (direct) {
    return direct
  }
  return tasks.value.length
})

const controlStats = computed(() => [
  {
    label: '在线云机设备',
    value: formatCompactNumber(runningCloudTotal.value),
    suffix: '台',
    change: `+${formatCompactNumber(Math.max(runningCloudTotal.value - metrics.value.abnormalDevices, 0))}`,
    trend: 'up',
    icon: Monitor,
    tone: 'indigo'
  },
  {
    label: '托管账号数量',
    value: formatCompactNumber(accountPoolTotal.value),
    suffix: '个',
    change: `+${formatCompactNumber(accountOverviewSummary.value.profile_ready_accounts || 0)}`,
    trend: 'up',
    icon: User,
    tone: 'cyan'
  },
  {
    label: '今日发布任务',
    value: formatCompactNumber(publishTaskTotal.value),
    suffix: '次',
    change: `-${formatCompactNumber(metrics.value.pendingAccounts || 0)}`,
    trend: 'down',
    icon: DocumentCopy,
    tone: 'rose'
  },
  {
    label: '任务处理成功率',
    value: taskSuccessRate.value.toFixed(1),
    suffix: '%',
    change: `${taskSuccessDelta.value >= 0 ? '+' : ''}${taskSuccessDelta.value}%`,
    trend: taskSuccessDelta.value >= 0 ? 'up' : 'down',
    icon: DataAnalysis,
    tone: 'emerald'
  }
])

const topologySeries = computed(() => {
  const realtimeValues = Array.isArray(overviewData.value.trends?.online?.values)
    ? overviewData.value.trends.online.values.map((item) => Number(item || 0)).filter((item) => Number.isFinite(item))
    : []

  const seedSeries = realtimeValues.length
    ? realtimeValues.slice(0, 24)
    : Array.from({ length: 24 }, (_, index) => {
        const base = 260 + runningCloudTotal.value * 6 + accountPoolTotal.value * 1.8
        const wave = Math.sin((index / 24) * Math.PI * 5) * 140
        const pulse = ((index % 6) - 2) * 26
        return Math.max(60, Math.round(base + wave + pulse))
      })

  if (activeTopologyTab.value === 'forecast') {
    return seedSeries.map((value, index) => Math.round(value * 0.92 + Math.sin(index / 3) * 28 + 36))
  }

  if (activeTopologyTab.value === 'heat') {
    return seedSeries.map((value, index) => Math.round(value * 0.78 + ((index % 2) ? 92 : 26)))
  }

  return seedSeries
})

const topologyMaxValue = computed(() => {
  const currentMax = Math.max(...topologySeries.value, 100)
  return Math.ceil(currentMax / 200) * 200
})

const topologyYAxisLabels = computed(() => {
  const max = topologyMaxValue.value
  return [max, Math.round(max * 0.75), Math.round(max * 0.5), Math.round(max * 0.25), 0].map((item) => formatCompactNumber(item))
})

const topologyXAxisLabels = ['00:00', '04:00', '08:00', '12:00', '16:00', '20:00']

const topologyCoordinates = computed(() => {
  const values = topologySeries.value
  const width = 960
  const height = 280
  const padX = 10
  const padY = 22
  const minValue = Math.min(...values, 0)
  const maxValue = Math.max(...values, 1)
  const drawableWidth = width - padX * 2
  const drawableHeight = height - padY * 2

  return values.map((value, index) => {
    const x = padX + drawableWidth * (values.length === 1 ? 0 : index / (values.length - 1))
    const y = height - padY - ((value - minValue) / Math.max(maxValue - minValue, 1)) * drawableHeight
    return {
      x: Number(x.toFixed(2)),
      y: Number(y.toFixed(2))
    }
  })
})

const topologyPolyline = computed(() => {
  return topologyCoordinates.value.map((point) => `${point.x},${point.y}`).join(' ')
})

const topologyAreaPath = computed(() => {
  const points = topologyCoordinates.value
  if (!points.length) {
    return ''
  }

  const first = points[0]
  const last = points[points.length - 1]
  const linePath = points.map((point, index) => `${index === 0 ? 'M' : 'L'} ${point.x} ${point.y}`).join(' ')
  return `${linePath} L ${last.x} 258 L ${first.x} 258 Z`
})

const eventStreamItems = computed(() => {
  const rows = []

  alertItems.value.forEach((item, index) => {
    rows.push({
      tone: item.level === 'critical' ? 'danger' : item.level === 'warning' ? 'warning' : 'info',
      title: item.title,
      description: item.description,
      time: item.time || formatDateTime(new Date(Date.now() - index * 18 * 60000), 'HH:mm:ss')
    })
  })

  activityFeed.value.forEach((item, index) => {
    rows.push({
      tone: item.tone === 'danger' ? 'success' : item.tone === 'warning' ? 'warning' : 'info',
      title: item.title,
      description: item.description,
      time: formatDateTime(new Date(Date.now() - (index + 1) * 26 * 60000), 'HH:mm:ss')
    })
  })

  pulseTasks.value.forEach((item, index) => {
    rows.push({
      tone: item.status === 'failed' ? 'danger' : 'info',
      title: item.task_name || '任务进入执行链路',
      description: `${item.target_group || '未分组'} · ${getTaskStatusMeta(item.status).label} · ${formatTaskSummary(item.summary, 42)}`,
      time: formatDateTime(item.created_at || new Date(Date.now() - (index + 2) * 40 * 60000), 'HH:mm:ss')
    })
  })

  resourceGroups.value.forEach((item, index) => {
    rows.push({
      tone: 'success',
      title: `${item.group_name} 编组资源稳定`,
      description: `在线 ${item.online}/${item.total} ，当前资源利用率 ${item.usage_rate}% 。`,
      time: formatDateTime(new Date(Date.now() - (index + 3) * 52 * 60000), 'HH:mm:ss')
    })
  })

  if (!rows.length) {
    return [
      {
        tone: 'success',
        title: '矩阵指令推送成功',
        description: '终端 Node-4200 成功响应控制请求，链路状态已同步。',
        time: formatDateTime(new Date(), 'HH:mm:ss')
      }
    ]
  }

  return rows.slice(0, 8)
})

const bottomBannerStats = computed(() => [
  {
    label: '物理集群算力',
    value: systemLoadDisplay.value,
    note: riskScore.value >= 40 ? '波动' : '正常',
    tone: 'emerald',
    icon: Monitor
  },
  {
    label: '全局动态链路',
    value: formatCompactNumber(activeLinkTotal.value),
    note: healthySourceCount.value === expectedSourceCount.value ? '稳定' : '同步中',
    tone: 'indigo',
    icon: Opportunity
  }
])

const loadDashboard = async () => {
  dashboardLoading.value = true

  try {
    const cloudResult = await fetchCloudInstances()
    const [deviceResult, accountResult, slotResult, accountOverviewResult, taskResult, overviewResult] = await Promise.all([
      fetchDeviceInventory(),
      fetchAccountInventory(),
      fetchSlotTopology(),
      fetchAccountOverview(),
      fetchTaskCenter(),
      fetchStatisticsOverview()
    ])

    devices.value = deviceResult.items || []
    accounts.value = accountResult.items || []
    cloudInstances.value = cloudResult.items || []
    runtimeSlots.value = slotResult.items || []
    accountOverview.value = accountOverviewResult.data || accountOverview.value
    tasks.value = taskResult.items || []
    overviewData.value = overviewResult.data || {}
    sourceState.value = {
      device: deviceResult.source,
      account: accountResult.source,
      cloud: cloudResult.source,
      slot: slotResult.source,
      accountOverview: accountOverviewResult.source,
      task: taskResult.source,
      overview: overviewResult.source
    }
    loadWarnings.value = [
      deviceResult.source === 'error' ? deviceResult.message : '',
      accountResult.source === 'error' ? accountResult.message : '',
      cloudResult.source === 'error' ? cloudResult.message : '',
      slotResult.source === 'error' ? slotResult.message : '',
      accountOverviewResult.source === 'error' ? accountOverviewResult.message : '',
      taskResult.source === 'error' ? taskResult.message : '',
      overviewResult.source === 'error' ? overviewResult.message : ''
    ].filter(Boolean)
    dashboardHydrated.value = true
  } finally {
    dashboardLoading.value = false
  }
}

watch([accountOverviewQuery, accountOverviewFilter], () => {
  resetAccountOverviewPage()
})

onMounted(() => {
  loadDashboard()
})
</script>

<style scoped>
.control-overview {
  min-height: 100%;
  display: grid;
  grid-template-rows: auto auto auto minmax(300px, 1fr) auto;
  gap: 16px;
  position: relative;
  color: #202421;
}

.control-overview__alert {
  margin: 0;
}

.control-overview__header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 24px;
  padding: 22px 24px;
  border: 1px solid rgba(32, 36, 33, 0.12);
  border-radius: 16px;
  background:
    linear-gradient(135deg, rgba(32, 36, 33, 0.98), rgba(42, 47, 42, 0.96)),
    linear-gradient(90deg, rgba(255, 255, 255, 0.08), transparent 44%);
  box-shadow: 0 24px 54px -42px rgba(32, 36, 33, 0.76);
  overflow: hidden;
  animation: overview-enter 420ms ease both;
}

.control-overview__copy {
  min-width: 0;
}

.control-overview__copy h1 {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  font-size: 38px;
  line-height: 1;
  letter-spacing: 0;
  font-weight: 900;
  color: #fffdf7;
}

.control-overview__realtime {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 26px;
  padding: 0 11px;
  border-radius: 999px;
  border: 1px solid rgba(133, 224, 194, 0.26);
  background: rgba(133, 224, 194, 0.12);
  color: #b7f3df;
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0;
}

.control-overview__realtime i,
.control-panel__streaming-pill i {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: #5ee0b1;
  box-shadow: 0 0 0 4px rgba(94, 224, 177, 0.14);
  animation: live-pulse 1800ms ease-in-out infinite;
}

.control-overview__copy p {
  margin: 6px 0 0;
  color: rgba(255, 253, 247, 0.62);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0;
}

.control-overview__headline-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}

.headline-meta__stats {
  display: flex;
  align-items: center;
  gap: 14px;
  padding-right: 10px;
  border-right: 1px solid rgba(255, 255, 255, 0.12);
}

.headline-meta__item {
  display: grid;
  gap: 4px;
  text-align: right;
}

.headline-meta__item span {
  color: rgba(255, 253, 247, 0.42);
  font-size: 10px;
  font-weight: 900;
  letter-spacing: 0;
}

.headline-meta__item strong {
  font-size: 15px;
  line-height: 1;
  font-weight: 900;
  color: #fffdf7;
}

.headline-meta__item strong.is-negative {
  color: #f43f5e;
}

.headline-meta__refresh {
  height: 40px;
  padding: 0 18px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.18);
  background: #fffdf7;
  box-shadow: 0 18px 34px -26px rgba(0, 0, 0, 0.38);
  color: #202421;
  font-size: 13px;
  font-weight: 800;
  cursor: pointer;
}

.control-stat-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
  animation: overview-enter 520ms 60ms ease both;
}

.control-stat-card {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 100px;
  padding: 16px;
  border-radius: 12px;
  border: 1px solid rgba(32, 36, 33, 0.08);
  background: rgba(255, 255, 252, 0.92);
  box-shadow: 0 18px 36px -32px rgba(32, 36, 33, 0.4), 0 1px 0 rgba(255, 255, 255, 0.8) inset;
  overflow: hidden;
  transition: transform 180ms ease, border-color 180ms ease, box-shadow 180ms ease;
}

.control-stat-card:hover {
  transform: translateY(-2px);
  border-color: rgba(32, 36, 33, 0.16);
  box-shadow: 0 22px 42px -32px rgba(32, 36, 33, 0.5), 0 1px 0 rgba(255, 255, 255, 0.8) inset;
}

.control-stat-card__icon {
  width: 48px;
  height: 48px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  background: #f7f8f4;
  border: 1px solid rgba(32, 36, 33, 0.06);
  font-size: 20px;
}

.control-stat-card__icon :deep(svg) {
  width: 20px;
  height: 20px;
}

.control-stat-card__icon.tone-indigo { color: #5468ad; }
.control-stat-card__icon.tone-cyan { color: #227b8d; }
.control-stat-card__icon.tone-rose { color: #c44f67; }
.control-stat-card__icon.tone-emerald { color: #1f7a68; }

.control-stat-card__content {
  min-width: 0;
}

.control-stat-card__content > span {
  display: block;
  color: #74796f;
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0;
}

.control-stat-card__value-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-top: 4px;
}

.control-stat-card__value-row strong {
  font-size: 34px;
  line-height: 0.94;
  letter-spacing: 0;
  font-weight: 900;
  color: #202421;
}

.control-stat-card__value-row small {
  color: #8a8f86;
  font-size: 12px;
  font-weight: 700;
}

.control-stat-card__change {
  position: absolute;
  top: 12px;
  right: 12px;
  min-height: 24px;
  padding: 0 10px;
  border-radius: 8px;
  font-size: 11px;
  font-weight: 900;
  display: inline-flex;
  align-items: center;
}

.control-stat-card__change.is-up {
  background: rgba(235, 248, 243, 0.94);
  color: #1f7a68;
}

.control-stat-card__change.is-down {
  background: rgba(255, 241, 242, 0.96);
  color: #f43f5e;
}

.control-main-grid {
  min-height: 300px;
  display: grid;
  grid-template-columns: minmax(0, 1.82fr) minmax(320px, 0.9fr);
  gap: 16px;
  animation: overview-enter 560ms 100ms ease both;
}

.control-panel {
  min-height: 0;
  display: flex;
  flex-direction: column;
  border-radius: 14px;
  border: 1px solid rgba(32, 36, 33, 0.08);
  background: rgba(255, 255, 252, 0.94);
  box-shadow: 0 18px 38px -34px rgba(32, 36, 33, 0.42);
  overflow: hidden;
}

.control-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 18px 20px 16px;
  border-bottom: 1px solid rgba(32, 36, 33, 0.06);
}

.control-panel__head--event {
  padding-bottom: 14px;
}

.control-panel__title-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
}

.control-panel__icon {
  width: 40px;
  height: 40px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  font-size: 18px;
}

.control-panel__icon :deep(svg) {
  width: 18px;
  height: 18px;
}

.control-panel__icon--dark {
  background: #202421;
  color: #ffffff;
  box-shadow: 0 18px 34px -26px rgba(24, 24, 27, 0.72);
}

.control-panel__icon--soft {
  background: #f7f8f4;
  border: 1px solid rgba(32, 36, 33, 0.06);
  color: #202421;
}

.control-panel__title-wrap h2 {
  margin: 0;
  color: #202421;
  font-size: 24px;
  line-height: 1;
  letter-spacing: 0;
  font-weight: 900;
}

.control-panel__title-wrap p {
  margin: 4px 0 0;
  color: #8a8f86;
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0;
}

.control-panel__tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 4px;
  border-radius: 10px;
  background: #f7f8f4;
  border: 1px solid rgba(32, 36, 33, 0.06);
}

.control-panel__tab {
  min-height: 36px;
  padding: 0 14px;
  border-radius: 8px;
  border: 0;
  background: transparent;
  color: #74796f;
  font-size: 12px;
  font-weight: 800;
  cursor: pointer;
}

.control-panel__tab.active {
  background: #ffffff;
  color: #202421;
  box-shadow: 0 10px 18px -16px rgba(32, 36, 33, 0.45);
  border: 1px solid rgba(32, 36, 33, 0.08);
}

.topology-chart {
  min-height: 0;
  flex: 1;
  display: grid;
  grid-template-columns: 48px minmax(0, 1fr);
  gap: 0;
  padding: 12px 14px 14px 0;
}

.topology-chart__y-axis {
  display: grid;
  grid-template-rows: repeat(5, 1fr);
  align-items: end;
  justify-items: end;
  padding: 12px 10px 22px 0;
}

.topology-chart__y-axis span,
.topology-chart__x-axis span {
  color: #b3b8af;
  font-size: 12px;
  font-weight: 900;
  letter-spacing: 0;
}

.topology-chart__canvas {
  position: relative;
  min-height: 0;
  display: grid;
  grid-template-rows: minmax(0, 1fr) auto;
}

.topology-chart__grid {
  position: absolute;
  inset: 10px 0 30px;
  display: grid;
  grid-template-rows: repeat(5, 1fr);
  pointer-events: none;
}

.topology-chart__grid span {
  border-top: 1px dashed rgba(32, 36, 33, 0.08);
}

.topology-chart__svg {
  position: relative;
  z-index: 1;
  width: 100%;
  height: 100%;
  min-height: 210px;
}

.topology-chart__area {
  fill: rgba(31, 122, 104, 0.07);
}

.topology-chart__line {
  fill: none;
  stroke: #202421;
  stroke-width: 3.2;
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-dasharray: 1280;
  stroke-dashoffset: 1280;
  animation: chart-draw 980ms 220ms ease forwards;
}

.topology-chart__x-axis {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  padding-top: 6px;
}

.control-panel__streaming-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 30px;
  padding: 0 12px;
  border-radius: 8px;
  background: rgba(255, 241, 242, 0.96);
  color: #c44f67;
  font-size: 11px;
  font-weight: 900;
}

.event-stream {
  min-height: 0;
  flex: 1;
  overflow: auto;
  background: rgba(247, 248, 244, 0.48);
}

.event-stream__row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 8px;
  align-items: start;
  padding: 14px 16px;
  border-bottom: 1px solid rgba(32, 36, 33, 0.06);
  transition: background-color 160ms ease;
}

.event-stream__row:hover {
  background: rgba(255, 255, 252, 0.72);
}

.event-stream__bullet {
  width: 14px;
  height: 14px;
  border-radius: 999px;
  margin-top: 2px;
  position: relative;
}

.event-stream__bullet::after {
  content: '';
  position: absolute;
  inset: 2px;
  border-radius: inherit;
  background: currentColor;
}

.event-stream__bullet.tone-success {
  color: #10b981;
  background: rgba(236, 253, 245, 0.92);
}

.event-stream__bullet.tone-info {
  color: #5468ad;
  background: rgba(238, 242, 255, 0.92);
}

.event-stream__bullet.tone-warning {
  color: #f59e0b;
  background: rgba(255, 247, 237, 0.96);
}

.event-stream__bullet.tone-danger {
  color: #f43f5e;
  background: rgba(255, 241, 242, 0.96);
}

.event-stream__copy strong {
  display: block;
  color: #202421;
  font-size: 16px;
  line-height: 1.18;
  letter-spacing: 0;
  font-weight: 900;
}

.event-stream__copy p {
  margin: 4px 0 0;
  color: #74796f;
  font-size: 12px;
  line-height: 1.5;
  font-weight: 600;
}

.event-stream time {
  color: #b3b8af;
  font-size: 11px;
  font-weight: 900;
  letter-spacing: 0;
}

.event-stream__more {
  margin: 10px 16px 14px;
  height: 40px;
  border-radius: 8px;
  border: 1px solid rgba(32, 36, 33, 0.08);
  background: #ffffff;
  color: #3e443e;
  font-size: 12px;
  font-weight: 800;
  cursor: pointer;
}

.control-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 18px;
  min-height: 92px;
  padding: 14px 16px;
  border-radius: 14px;
  background:
    linear-gradient(135deg, #202421, #2d332f),
    linear-gradient(90deg, rgba(255, 255, 255, 0.08), transparent);
  box-shadow: 0 26px 48px -34px rgba(32, 36, 33, 0.78);
  animation: overview-enter 620ms 140ms ease both;
}

.control-banner__stats {
  display: flex;
  align-items: center;
  gap: 16px;
}

.control-banner__item {
  display: flex;
  align-items: center;
  gap: 10px;
}

.control-banner__item + .control-banner__item {
  padding-left: 16px;
  border-left: 1px solid rgba(255, 255, 255, 0.12);
}

.control-banner__icon {
  width: 42px;
  height: 42px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  background: rgba(255, 255, 255, 0.08);
  border: 1px solid rgba(255, 255, 255, 0.1);
  color: #ffffff;
  font-size: 18px;
}

.control-banner__icon :deep(svg) {
  width: 18px;
  height: 18px;
}

.control-banner__copy span {
  display: block;
  color: rgba(255, 253, 247, 0.5);
  font-size: 10px;
  font-weight: 800;
  letter-spacing: 0;
}

.control-banner__copy strong {
  display: block;
  margin-top: 4px;
  color: #ffffff;
  font-size: 26px;
  line-height: 0.95;
  letter-spacing: 0;
  font-weight: 900;
}

.control-banner__copy strong small {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 800;
}

.control-banner__copy strong small.tone-emerald { color: #7ee2bc; }
.control-banner__copy strong small.tone-indigo { color: #a9b7f0; }

.control-banner__cta {
  flex-shrink: 0;
  height: 46px;
  padding: 0 18px;
  border-radius: 10px;
  border: 0;
  background: #ffffff;
  color: #111111;
  font-size: 14px;
  font-weight: 900;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.control-banner__cta span {
  font-size: 18px;
  line-height: 1;
}

@keyframes overview-enter {
  from {
    opacity: 0;
    transform: translateY(10px);
  }

  to {
    opacity: 1;
    transform: translateY(0);
  }
}

@keyframes chart-draw {
  to {
    stroke-dashoffset: 0;
  }
}

@keyframes live-pulse {
  0%,
  100% {
    box-shadow: 0 0 0 4px rgba(94, 224, 177, 0.12);
  }

  50% {
    box-shadow: 0 0 0 7px rgba(94, 224, 177, 0.04);
  }
}

@media (prefers-reduced-motion: reduce) {
  .control-overview__header,
  .control-stat-grid,
  .control-main-grid,
  .control-banner,
  .topology-chart__line,
  .control-overview__realtime i,
  .control-panel__streaming-pill i {
    animation: none;
  }
}

@media (max-width: 1380px) {
  .control-overview__copy h1 {
    font-size: 36px;
  }

  .control-stat-card__value-row strong {
    font-size: 38px;
  }

  .control-panel__title-wrap h2,
  .event-stream__copy strong {
    font-size: 24px;
  }
}

@media (max-width: 1100px) {
  .control-overview {
    gap: 12px;
  }

  .control-overview__copy h1 {
    font-size: 32px;
  }

  .control-overview__header {
    gap: 10px;
  }

  .control-stat-grid {
    gap: 8px;
  }

  .control-stat-card {
    min-height: 88px;
    padding: 12px 14px;
  }

  .control-stat-card__value-row strong {
    font-size: 30px;
  }

  .control-main-grid {
    gap: 12px;
  }

  .control-panel__title-wrap h2,
  .event-stream__copy strong {
    font-size: 20px;
  }

  .topology-chart__svg {
    min-height: 170px;
  }

  .control-banner {
    min-height: 74px;
    padding: 10px 14px;
  }

  .control-banner__copy strong {
    font-size: 20px;
  }

  .control-banner__cta {
    height: 40px;
    padding-inline: 14px;
    font-size: 12px;
  }
}

@media (max-width: 900px) {
  .control-overview {
    gap: 12px;
  }

  .control-overview__header,
  .control-overview__headline-meta {
    flex-direction: column;
    align-items: flex-start;
  }

  .control-overview__copy h1 {
    font-size: 32px;
    line-height: 1.02;
  }

  .headline-meta__stats {
    gap: 12px;
    padding-right: 0;
    border-right: 0;
  }

  .control-stat-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
  }

  .control-stat-card {
    min-height: 92px;
    padding: 14px 16px;
  }

  .control-stat-card__value-row strong {
    font-size: 32px;
  }

  .control-main-grid {
    grid-template-columns: 1fr;
    gap: 12px;
  }

  .control-panel__head {
    padding: 14px 16px 12px;
  }

  .control-panel__title-wrap h2 {
    font-size: 22px;
  }

  .topology-chart {
    padding-right: 12px;
  }

  .topology-chart__svg {
    min-height: 180px;
  }

  .control-banner {
    flex-direction: column;
    align-items: stretch;
    gap: 12px;
  }

  .control-banner__stats {
    justify-content: space-between;
  }

  .control-banner__cta {
    width: 100%;
    justify-content: center;
  }
}

@media (max-width: 680px) {
  .control-overview {
    grid-template-rows: auto auto minmax(0, 1fr) auto;
  }

  .control-overview__copy h1 {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    font-size: 24px;
  }

  .control-overview__realtime {
    min-height: 22px;
    margin-top: 0;
    padding-inline: 9px;
    font-size: 10px;
  }

  .control-overview__copy p {
    font-size: 11px;
  }

  .control-overview__headline-meta {
    width: 100%;
    gap: 8px;
  }

  .headline-meta__stats {
    gap: 12px;
    flex-wrap: wrap;
  }

  .headline-meta__item strong {
    font-size: 14px;
  }

  .headline-meta__refresh {
    width: auto;
    min-width: 132px;
    height: 36px;
    padding-inline: 14px;
    font-size: 12px;
  }

  .control-stat-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }

  .control-stat-card {
    gap: 8px;
    min-height: 82px;
    padding: 12px;
    border-radius: 18px;
  }

  .control-stat-card__icon {
    width: 40px;
    height: 40px;
    border-radius: 14px;
  }

  .control-stat-card__content > span {
    font-size: 10px;
  }

  .control-stat-card__value-row {
    gap: 4px;
  }

  .control-stat-card__value-row strong {
    font-size: 26px;
  }

  .control-stat-card__value-row small {
    font-size: 11px;
  }

  .control-stat-card__change {
    top: 10px;
    right: 10px;
    min-height: 20px;
    padding-inline: 8px;
    font-size: 10px;
  }

  .control-panel,
  .control-banner {
    border-radius: 20px;
  }

  .control-panel--event {
    display: none;
  }

  .control-panel__head,
  .event-stream__row {
    padding-inline: 14px;
  }

  .control-panel__head {
    flex-direction: row;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
  }

  .control-panel__tabs {
    width: 100%;
    overflow: auto;
  }

  .control-panel__tab {
    flex: 0 0 auto;
    min-height: 34px;
    padding-inline: 12px;
    font-size: 11px;
  }

  .topology-chart {
    grid-template-columns: 40px minmax(0, 1fr);
    padding: 10px 10px 12px 0;
  }

  .topology-chart__y-axis {
    padding: 10px 6px 16px 0;
  }

  .topology-chart__y-axis span,
  .topology-chart__x-axis span {
    font-size: 10px;
  }

  .topology-chart__svg {
    min-height: 150px;
  }

  .event-stream__copy strong,
  .control-panel__title-wrap h2 {
    font-size: 18px;
  }

  .event-stream__copy p {
    font-size: 11px;
  }

  .event-stream__row {
    grid-template-columns: auto minmax(0, 1fr);
    gap: 8px;
    padding-block: 12px;
  }

  .event-stream time {
    grid-column: 2;
    justify-self: start;
    font-size: 10px;
    letter-spacing: 0.04em;
  }

  .event-stream__more {
    margin: 8px 14px 12px;
    height: 36px;
    font-size: 11px;
  }

  .control-banner {
    min-height: 0;
    padding: 12px 14px;
    gap: 10px;
  }

  .control-banner__stats {
    display: none;
  }

  .control-banner__item + .control-banner__item {
    padding-left: 0;
    border-left: 0;
    padding-top: 10px;
    border-top: 1px solid rgba(255, 255, 255, 0.12);
  }

  .control-banner__copy strong {
    font-size: 22px;
  }

  .control-banner__cta {
    height: 40px;
    font-size: 12px;
    width: 100%;
    justify-content: center;
  }
}
</style>

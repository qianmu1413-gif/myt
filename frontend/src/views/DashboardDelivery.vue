<template>
  <div class="dashboard-delivery">
    <el-alert
      v-if="loadWarningText"
      :title="loadWarningText"
      type="warning"
      :closable="false"
      show-icon
      class="dashboard-delivery__alert"
    />

    <section class="overview-header">
      <div class="overview-header__copy">
        <span class="overview-header__eyebrow">运营总览</span>
        <h1>今日运营总览</h1>
        <p>集中查看云机、账号、任务和风险，先处理阻塞，再进入具体模块执行。</p>
        <div class="overview-header__chips">
          <span v-for="item in heroPills" :key="item" class="overview-chip">{{ item }}</span>
        </div>
      </div>

      <div class="overview-header__actions">
        <button type="button" class="overview-button overview-button--primary" @click="router.push('/streaming')">进入投屏</button>
        <button type="button" class="overview-button" @click="router.push('/messages')">处理私信</button>
        <button type="button" class="overview-button" @click="loadDashboard">刷新数据</button>
      </div>
    </section>

    <section class="metrics-strip">
      <article v-for="item in heroStats" :key="item.label" class="metric-card">
        <span>{{ item.label }}</span>
        <strong>{{ item.value }}</strong>
        <small>{{ item.note }}</small>
      </article>
    </section>

    <section class="overview-main">
      <article class="surface-panel surface-panel--wide">
        <div class="surface-panel__head">
          <div>
            <span class="surface-panel__eyebrow">今日优先</span>
            <h2>先做这些</h2>
          </div>
        </div>

        <div class="task-list">
          <button
            v-for="item in focusActions"
            :key="item.index"
            type="button"
            class="task-row"
            @click="router.push(item.path)"
          >
            <div class="task-row__index">{{ item.index }}</div>
            <div class="task-row__body">
              <span :class="['task-row__badge', `is-${item.type}`]">{{ item.level }}</span>
              <strong>{{ item.title }}</strong>
              <p>{{ item.description }}</p>
            </div>
            <div class="task-row__arrow">进入</div>
          </button>
        </div>
      </article>

      <article class="surface-panel risk-card">
        <div class="surface-panel__head">
          <div>
            <span class="surface-panel__eyebrow">风险概况</span>
            <h2>当前风险</h2>
          </div>
        </div>

        <div class="risk-card__main">
          <div class="risk-card__dial" :style="riskDialStyle">
            <div class="risk-card__dial-inner">
              <strong>{{ riskScore }}</strong>
              <small>/ 100</small>
            </div>
          </div>

          <div class="risk-card__copy">
            <span class="risk-card__level">{{ riskLevelText }}风险</span>
            <strong>{{ riskNarrative }}</strong>
            <p>建议优先检查离线设备、高风险账号和待补资料，再推进批量执行。</p>
          </div>
        </div>

        <div class="risk-card__stats">
          <article v-for="item in riskBadges" :key="item.label" class="risk-stat">
            <span>{{ item.label }}</span>
            <strong>{{ item.value }}</strong>
            <small>{{ item.note }}</small>
          </article>
        </div>
      </article>
    </section>

    <section class="module-grid">
      <article v-for="item in operationCards" :key="item.key" class="module-card">
        <div class="module-card__top">
          <span class="module-card__tag">{{ item.tag }}</span>
          <strong>{{ item.value }}</strong>
        </div>
        <h3>{{ item.label }}</h3>
        <p>{{ item.description }}</p>
        <small>{{ item.footnote }}</small>
        <div class="module-card__progress">
          <span :style="{ width: `${item.percentage}%` }"></span>
        </div>
        <button type="button" class="module-card__cta" @click="router.push(item.path)">进入模块</button>
      </article>
    </section>

    <section class="insight-grid">
      <article class="surface-panel insight-panel insight-panel--wide">
        <div class="surface-panel__head surface-panel__head--row">
          <div>
            <span class="surface-panel__eyebrow">趋势</span>
            <h2>运行趋势</h2>
          </div>

          <div class="trend-tabs">
            <button
              v-for="tab in topologyTabs"
              :key="tab.value"
              type="button"
              :class="['trend-tabs__item', { active: activeTopologyTab === tab.value }]"
              @click="activeTopologyTab = tab.value"
            >
              {{ tab.label }}
            </button>
          </div>
        </div>

        <div class="trend-chart">
          <div class="trend-chart__y">
            <span v-for="label in topologyYAxisLabels" :key="label">{{ label }}</span>
          </div>
          <div class="trend-chart__canvas">
            <div class="trend-chart__grid">
              <span v-for="index in 5" :key="index"></span>
            </div>
            <svg viewBox="0 0 960 280" preserveAspectRatio="none" class="trend-chart__svg" aria-hidden="true">
              <path :d="topologyAreaPath" class="trend-chart__area" />
              <polyline :points="topologyPolyline" class="trend-chart__line" />
            </svg>
            <div class="trend-chart__x">
              <span v-for="label in topologyXAxisLabels" :key="label">{{ label }}</span>
            </div>
          </div>
        </div>
      </article>

      <div class="insight-side">
        <article class="surface-panel">
          <div class="surface-panel__head">
            <div>
              <span class="surface-panel__eyebrow">摘要</span>
              <h2>当前状态</h2>
            </div>
          </div>

          <div class="status-list">
            <article v-for="item in activityFeed" :key="item.title" class="status-row">
              <span :class="['status-row__tag', `is-${item.tone}`]">{{ item.label }}</span>
              <strong>{{ item.title }}</strong>
              <p>{{ item.description }}</p>
            </article>
          </div>
        </article>

        <article class="surface-panel">
          <div class="surface-panel__head">
            <div>
              <span class="surface-panel__eyebrow">记录</span>
              <h2>最新记录</h2>
            </div>
          </div>

          <div class="event-list">
            <article v-for="item in eventStreamItems" :key="`${item.title}-${item.time}`" class="event-row">
              <div :class="['event-row__dot', `tone-${item.tone}`]"></div>
              <div class="event-row__body">
                <strong>{{ item.title }}</strong>
                <p>{{ item.description }}</p>
              </div>
              <time>{{ item.time }}</time>
            </article>
          </div>
        </article>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  buildDashboardMetrics,
  buildGroupSummary,
  fetchAccountOverview,
  fetchAccountInventory,
  fetchCloudInstances,
  fetchDeviceInventory,
  fetchSlotTopology,
  fetchTaskCenter,
  formatBusinessDisplayName,
  formatDateTime,
  getTaskStatusMeta,
  recognizeDeviceInstances
} from '../data/controlCenter'
import { fetchStatisticsOverview } from '../data/statistics'

const router = useRouter()
const devices = ref([])
const accounts = ref([])
const accountOverview = ref({ summary: {}, accounts: [] })
const tasks = ref([])
const overviewData = ref({})
const cloudInstances = ref([])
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
const dashboardHydrated = ref(false)
const activeTopologyTab = ref('live')

const topologyTabs = [
  { label: '实时情况', value: 'live' },
  { label: '分时预测', value: 'forecast' },
  { label: '热力矩阵', value: 'heat' }
]

const normalizedDevices = computed(() => recognizeDeviceInstances(devices.value))
const normalizedAccounts = computed(() => accounts.value || [])
const metrics = computed(() => buildDashboardMetrics(normalizedDevices.value, normalizedAccounts.value))
const runningTaskCount = computed(() => tasks.value.filter((item) => ['pending', 'queued', 'running'].includes(item.status)).length)
const healthySourceCount = computed(() => Object.values(sourceState.value).filter((item) => item === 'api').length)
const expectedSourceCount = computed(() => Object.keys(sourceState.value).length)

const totalCloudTotal = computed(() => cloudInstances.value.length || normalizedDevices.value.length)
const runningCloudTotal = computed(() => (cloudInstances.value || []).filter((item) => item?.is_running).length)
const accountPoolTotal = computed(() => (accountOverview.value.accounts || []).length || normalizedAccounts.value.length)
const runningAccountTotal = computed(() => (accountOverview.value.accounts || []).filter((item) => item?.is_running).length)
const cloudRunningRate = computed(() => totalCloudTotal.value ? Math.round((runningCloudTotal.value / totalCloudTotal.value) * 100) : 0)

const stableAccounts = computed(() => normalizedAccounts.value.filter((item) => item.status === 'active' && item.risk_level !== 'high').length)

const replyQueue = computed(() => {
  return normalizedAccounts.value
    .filter((item) => item.status !== 'banned')
    .slice(0, 3)
    .map((item, index) => ({
      id: item.id || index,
      name: item.display_name || item.nickname || item.phone || '未命名账号',
      deviceName: formatBusinessDisplayName(item.bound_device_name || item.current_device_name) || '未绑定设备',
      waitingMinutes: 6 + index * 5 + (item.status === 'pending' ? 6 : 0),
      unread: Math.min(index + 2, 6),
      priorityType: item.status === 'pending' ? 'warning' : index < 2 ? 'danger' : 'success'
    }))
})

const registerTasks = computed(() => {
  return tasks.value.filter((item) => {
    const text = `${item.task_type || ''} ${item.task_name || ''}`.toLowerCase()
    return text.includes('register') || text.includes('注册')
  })
})

const focusActions = computed(() => {
  const items = []

  if (replyQueue.value[0]) {
    items.push({
      index: '01',
      title: `优先接管 ${replyQueue.value[0].name}`,
      description: `${replyQueue.value[0].deviceName} 已等待 ${replyQueue.value[0].waitingMinutes} 分钟。`,
      level: '优先',
      type: 'danger',
      path: '/messages'
    })
  }

  if (registerTasks.value[0]) {
    items.push({
      index: '02',
      title: '检查注册批次',
      description: `当前有 ${registerTasks.value.length} 个注册任务。`,
      level: '注册',
      type: 'warning',
      path: '/batch-register'
    })
  }

  items.push({
    index: '03',
    title: '检查投屏墙',
    description: `当前共有 ${totalCloudTotal.value} 台云机，其中运行中 ${runningCloudTotal.value} 台。`,
    level: '投屏',
    type: 'primary',
    path: '/streaming'
  })

  items.push({
    index: '04',
    title: '推进待补账号',
    description: `待完善账号 ${metrics.value.pendingAccounts} 个。`,
    level: '养号',
    type: 'success',
    path: '/nurturing'
  })

  return items
})

const activityFeed = computed(() => {
  const groups = overviewData.value.group_summary?.length
    ? overviewData.value.group_summary
    : buildGroupSummary(normalizedDevices.value)

  const rows = []

  if (replyQueue.value[0]) {
    rows.push({
      label: '私信',
      title: `${replyQueue.value[0].name} 进入优先队列`,
      description: `${replyQueue.value[0].deviceName} · ${replyQueue.value[0].unread} 条`,
      tone: 'danger'
    })
  }

  if (tasks.value[0]) {
    rows.push({
      label: '任务',
      title: tasks.value[0].task_name || '任务开始执行',
      description: `${tasks.value[0].target_group || '未分组'} · ${getTaskStatusMeta(tasks.value[0].status).label}`,
      tone: 'primary'
    })
  }

  if (groups[0]) {
    rows.push({
      label: '编组',
      title: `${groups[0].group_name} 在线 ${groups[0].online}/${groups[0].total}`,
      description: `资源利用率 ${groups[0].usage_rate}%`,
      tone: 'success'
    })
  }

  return rows.slice(0, 3)
})

const operationCards = computed(() => {
  const runningRegisterTasks = registerTasks.value.filter((item) => ['pending', 'queued', 'running'].includes(item.status)).length
  const nurturePool = normalizedAccounts.value.filter((item) => item.status !== 'banned').length

  return [
    {
      key: 'messages',
      label: '私信回复',
      value: `${replyQueue.value.length}`,
      description: '优先处理会话和设备。',
      footnote: `高优 ${replyQueue.value.filter((item) => item.priorityType === 'danger').length} 个`,
      percentage: Math.min(Math.round((replyQueue.value.length / Math.max(normalizedAccounts.value.length || 1, 1)) * 100), 100),
      tag: '回复链路',
      path: '/messages'
    },
    {
      key: 'streaming',
      label: '投屏显示',
      value: `${runningCloudTotal.value} 台`,
      description: '集中查看可接管设备。',
      footnote: `总云机 ${totalCloudTotal.value} 台，运行率 ${cloudRunningRate.value}%`,
      percentage: cloudRunningRate.value,
      tag: '设备链路',
      path: '/streaming'
    },
    {
      key: 'register',
      label: '批量注册',
      value: `${runningRegisterTasks}`,
      description: '快速定位注册阻塞。',
      footnote: `待补 ${metrics.value.pendingAccounts} 个`,
      percentage: Math.min(runningRegisterTasks * 20, 100),
      tag: '注册链路',
      path: '/batch-register'
    },
    {
      key: 'nurturing',
      label: '批量养号',
      value: `${nurturePool}`,
      description: '统一推进养号节奏。',
      footnote: `稳定 ${stableAccounts.value} 个`,
      percentage: Math.min(Math.round((stableAccounts.value / Math.max(nurturePool, 1)) * 100), 100),
      tag: '养号链路',
      path: '/nurturing'
    }
  ]
})

const riskScore = computed(() => {
  if (!metrics.value.totalDevices && !metrics.value.totalAccounts) return 0
  const deviceRisk = metrics.value.abnormalDevices * 18
  const accountRisk = metrics.value.highRiskAccounts * 16
  const pendingPressure = metrics.value.pendingAccounts * 6
  return Math.min(96, deviceRisk + accountRisk + pendingPressure)
})

const riskTone = computed(() => {
  if (riskScore.value >= 70) return '#fb7185'
  if (riskScore.value >= 40) return '#f59e0b'
  return '#22c55e'
})

const riskLevelText = computed(() => {
  if (riskScore.value >= 70) return '高'
  if (riskScore.value >= 40) return '中'
  if (riskScore.value > 0) return '低'
  return '无'
})

const riskNarrative = computed(() => {
  if (riskScore.value >= 70) return '优先排查离线设备和高风险账号。'
  if (riskScore.value >= 40) return '先处理资料缺口和异常资源。'
  if (riskScore.value > 0) return '整体可控，按计划检查即可。'
  return '当前无明显风险。'
})

const riskDialStyle = computed(() => ({
  background: `conic-gradient(${riskTone.value} 0 ${riskScore.value}%, rgba(15, 23, 42, 0.08) ${riskScore.value}% 100%)`
}))

const riskBadges = computed(() => [
  { label: '异常设备', value: String(metrics.value.abnormalDevices).padStart(2, '0'), note: '离线或报错' },
  { label: '高风险', value: String(metrics.value.highRiskAccounts).padStart(2, '0'), note: '建议隔离' },
  { label: '待补资料', value: String(metrics.value.pendingAccounts).padStart(2, '0'), note: '补齐后推进' }
])

const heroPills = computed(() => [
  `运行率 ${cloudRunningRate.value}%`,
  `高优回复 ${replyQueue.value.filter((item) => item.priorityType === 'danger').length}`,
  `待补资料 ${metrics.value.pendingAccounts}`,
  `运行任务 ${runningTaskCount.value}`
])

const heroStats = computed(() => [
  {
    label: '云机运行',
    value: dashboardHydrated.value ? `${runningCloudTotal.value}/${totalCloudTotal.value}` : '--/--',
    note: '运行中的云机'
  },
  {
    label: '账号总量',
    value: dashboardHydrated.value ? formatCompactNumber(accountPoolTotal.value) : '--',
    note: '账号总量'
  },
  {
    label: '运行中账号',
    value: dashboardHydrated.value ? formatCompactNumber(runningAccountTotal.value) : '--',
    note: '运行中的账号'
  },
  {
    label: '数据接入',
    value: dashboardHydrated.value ? `${healthySourceCount.value}/${expectedSourceCount.value}` : '--/--',
    note: '数据源接入'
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

const formatCompactNumber = (value) => new Intl.NumberFormat('zh-CN').format(Number(value || 0))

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
    return { x: Number(x.toFixed(2)), y: Number(y.toFixed(2)) }
  })
})

const topologyPolyline = computed(() => topologyCoordinates.value.map((point) => `${point.x},${point.y}`).join(' '))

const topologyAreaPath = computed(() => {
  const points = topologyCoordinates.value
  if (!points.length) return ''
  const first = points[0]
  const last = points[points.length - 1]
  const linePath = points.map((point, index) => `${index === 0 ? 'M' : 'L'} ${point.x} ${point.y}`).join(' ')
  return `${linePath} L ${last.x} 258 L ${first.x} 258 Z`
})

const eventStreamItems = computed(() => {
  const rows = []

  ;(overviewData.value.alerts || []).slice(0, 3).forEach((item, index) => {
    rows.push({
      tone: item.level === 'critical' ? 'danger' : item.level === 'warning' ? 'warning' : 'info',
      title: item.title,
      description: item.description,
      time: item.time || formatDateTime(new Date(Date.now() - index * 18 * 60000), 'HH:mm:ss')
    })
  })

  ;(tasks.value || []).slice(0, 4).forEach((item, index) => {
    rows.push({
      tone: item.status === 'failed' ? 'danger' : 'info',
      title: item.task_name || '任务进入执行链路',
      description: `${item.target_group || '未分组'} · ${getTaskStatusMeta(item.status).label}`,
      time: formatDateTime(item.created_at || new Date(Date.now() - (index + 2) * 30 * 60000), 'HH:mm:ss')
    })
  })

  if (!rows.length) {
    return [{
      tone: 'success',
      title: '系统正常',
      description: '当前无明显阻塞。',
      time: formatDateTime(new Date(), 'HH:mm:ss')
    }]
  }

  return rows.slice(0, 8)
})

const loadWarningText = computed(() => {
  const warnings = [...new Set(loadWarnings.value.filter(Boolean))]
  if (!warnings.length) return ''
  if (warnings.length === 1) return warnings[0]
  return `当前有 ${warnings.length} 组数据暂不可用，页面已切换到安全空状态，可稍后刷新重试`
})

const loadDashboard = async () => {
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
  } catch (error) {
    console.warn('dashboard delivery load failed', error)
  }
}

onMounted(() => {
  loadDashboard()
})
</script>

<style scoped>
.dashboard-delivery {
  display: grid;
  gap: 18px;
  color: #0f172a;
}

.dashboard-delivery__alert {
  margin: 0;
}

.overview-header {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 20px;
  align-items: end;
  padding: 28px;
  border-radius: 28px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  background: linear-gradient(180deg, #ffffff 0%, #f7f8fb 100%);
  box-shadow: 0 18px 42px rgba(15, 23, 42, 0.06);
}

.overview-header__copy {
  max-width: 880px;
}

.overview-header__eyebrow,
.surface-panel__eyebrow {
  display: inline-flex;
  align-items: center;
  min-height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.overview-header h1 {
  margin: 14px 0 0;
  font-size: clamp(34px, 4vw, 54px);
  line-height: 1.02;
  letter-spacing: -0.05em;
}

.overview-header p {
  margin: 14px 0 0;
  max-width: 640px;
  color: #64748b;
  font-size: 15px;
  line-height: 1.8;
}

.overview-header__chips,
.overview-header__actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.overview-header__chips {
  margin-top: 18px;
}

.overview-chip {
  display: inline-flex;
  align-items: center;
  min-height: 34px;
  padding: 0 12px;
  border-radius: 999px;
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.06);
  color: #475569;
  font-size: 12px;
  font-weight: 700;
}

.overview-header__actions {
  justify-content: flex-end;
  align-self: start;
}

.overview-button {
  height: 42px;
  padding: 0 16px;
  border-radius: 14px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  background: #ffffff;
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}

.overview-button--primary {
  background: #111827;
  border-color: #111827;
  color: #ffffff;
}

.metrics-strip,
.module-grid,
.overview-main,
.insight-grid {
  display: grid;
  gap: 16px;
}

.metrics-strip {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.metric-card,
.surface-panel,
.module-card,
.risk-stat,
.task-row,
.status-row {
  border: 1px solid rgba(15, 23, 42, 0.08);
  background: #ffffff;
  box-shadow: 0 12px 28px rgba(15, 23, 42, 0.04);
}

.metric-card {
  padding: 20px;
  border-radius: 22px;
}

.metric-card span,
.metric-card small,
.module-card p,
.module-card small,
.status-row p,
.event-row p,
.risk-card__copy p,
.risk-stat span,
.risk-stat small {
  color: #64748b;
}

.metric-card span,
.metric-card small,
.risk-stat span,
.risk-stat small,
.event-row time {
  font-size: 12px;
}

.metric-card strong {
  display: block;
  margin-top: 10px;
  font-size: 34px;
  line-height: 1;
  letter-spacing: -0.04em;
}

.metric-card small {
  display: block;
  margin-top: 8px;
  line-height: 1.6;
}

.overview-main {
  grid-template-columns: minmax(0, 1.4fr) 380px;
}

.surface-panel {
  padding: 22px;
  border-radius: 24px;
}

.surface-panel__head {
  margin-bottom: 16px;
}

.surface-panel__head--row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.surface-panel h2 {
  margin: 8px 0 0;
  font-size: 24px;
  line-height: 1.1;
  letter-spacing: -0.03em;
}

.task-list,
.status-list,
.event-list {
  display: grid;
  gap: 12px;
}

.task-row {
  width: 100%;
  display: grid;
  grid-template-columns: 56px minmax(0, 1fr) auto;
  gap: 16px;
  align-items: center;
  padding: 18px;
  border-radius: 20px;
  cursor: pointer;
  text-align: left;
}

.task-row__index {
  width: 56px;
  height: 56px;
  border-radius: 18px;
  background: #f8fafc;
  display: grid;
  place-items: center;
  color: #0f172a;
  font-size: 18px;
  font-weight: 800;
}

.task-row__body strong,
.status-row strong,
.module-card h3,
.risk-card__copy strong,
.event-row__body strong,
.risk-stat strong {
  color: #0f172a;
}

.task-row__body strong {
  display: block;
  font-size: 18px;
}

.task-row__body p,
.status-row p,
.module-card p,
.event-row__body p {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.7;
}

.task-row__badge,
.status-row__tag,
.module-card__tag,
.risk-card__level {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
}

.task-row__badge.is-danger,
.status-row__tag.is-danger {
  background: #fff1f2;
  color: #be123c;
}

.task-row__badge.is-warning,
.status-row__tag.is-warning {
  background: #fff7ed;
  color: #b45309;
}

.task-row__badge.is-primary,
.status-row__tag.is-primary {
  background: #eff6ff;
  color: #1d4ed8;
}

.task-row__badge.is-success,
.status-row__tag.is-success,
.risk-card__level {
  background: #f0fdf4;
  color: #15803d;
}

.task-row__arrow {
  color: #64748b;
  font-size: 13px;
  font-weight: 700;
}

.risk-card {
  display: grid;
  gap: 18px;
}

.risk-card__main {
  display: grid;
  grid-template-columns: 160px minmax(0, 1fr);
  gap: 18px;
  align-items: center;
}

.risk-card__dial {
  width: 160px;
  height: 160px;
  border-radius: 50%;
  padding: 12px;
}

.risk-card__dial-inner {
  width: 100%;
  height: 100%;
  border-radius: 50%;
  background: #ffffff;
  display: grid;
  place-items: center;
  border: 10px solid #f8fafc;
  text-align: center;
}

.risk-card__dial-inner strong {
  display: block;
  font-size: 40px;
  line-height: 1;
}

.risk-card__dial-inner small {
  color: #94a3b8;
  font-size: 12px;
  font-weight: 700;
}

.risk-card__copy strong {
  display: block;
  margin-top: 10px;
  font-size: 20px;
  line-height: 1.4;
}

.risk-card__copy p {
  margin-top: 8px;
  font-size: 13px;
  line-height: 1.8;
}

.risk-card__stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.risk-stat {
  padding: 14px;
  border-radius: 18px;
}

.risk-stat strong {
  display: block;
  margin-top: 8px;
  font-size: 22px;
  line-height: 1;
}

.module-grid {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.module-card {
  padding: 20px;
  border-radius: 22px;
}

.module-card__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.module-card__tag {
  background: #f8fafc;
  color: #64748b;
}

.module-card__top strong {
  font-size: 28px;
  line-height: 1;
}

.module-card h3 {
  margin: 14px 0 0;
  font-size: 20px;
}

.module-card small {
  display: block;
  margin-top: 10px;
  line-height: 1.6;
}

.module-card__progress {
  margin-top: 18px;
  height: 8px;
  border-radius: 999px;
  background: #e2e8f0;
  overflow: hidden;
}

.module-card__progress span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(135deg, #111827, #334155);
}

.module-card__cta {
  margin-top: 18px;
  width: 100%;
  height: 42px;
  border-radius: 14px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  background: #ffffff;
  color: #0f172a;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}

.insight-grid {
  grid-template-columns: minmax(0, 1.35fr) 380px;
}

.insight-side {
  display: grid;
  gap: 16px;
}

.trend-tabs {
  display: inline-flex;
  gap: 6px;
  padding: 4px;
  border-radius: 14px;
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.08);
}

.trend-tabs__item {
  min-height: 36px;
  padding: 0 14px;
  border: 0;
  border-radius: 10px;
  background: transparent;
  color: #64748b;
  font-size: 12px;
  font-weight: 700;
  cursor: pointer;
}

.trend-tabs__item.active {
  background: #ffffff;
  color: #0f172a;
  box-shadow: 0 10px 24px -20px rgba(15, 23, 42, 0.22);
}

.trend-chart {
  display: grid;
  grid-template-columns: 44px minmax(0, 1fr);
  min-height: 320px;
}

.trend-chart__y {
  display: grid;
  grid-template-rows: repeat(5, 1fr);
  align-items: end;
  justify-items: end;
  padding: 12px 8px 22px 0;
}

.trend-chart__y span,
.trend-chart__x span,
.event-row time {
  color: #94a3b8;
  font-size: 11px;
  font-weight: 700;
}

.trend-chart__canvas {
  position: relative;
  display: grid;
  grid-template-rows: minmax(0, 1fr) auto;
}

.trend-chart__grid {
  position: absolute;
  inset: 10px 0 28px;
  display: grid;
  grid-template-rows: repeat(5, 1fr);
}

.trend-chart__grid span {
  border-top: 1px dashed rgba(148, 163, 184, 0.12);
}

.trend-chart__svg {
  width: 100%;
  height: 100%;
  min-height: 240px;
  position: relative;
  z-index: 1;
}

.trend-chart__area {
  fill: rgba(15, 23, 42, 0.08);
}

.trend-chart__line {
  fill: none;
  stroke: #111827;
  stroke-width: 3;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.trend-chart__x {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  padding-top: 8px;
}

.status-list,
.event-list {
  display: grid;
  gap: 12px;
}

.status-row {
  padding: 16px;
  border-radius: 18px;
}

.status-row strong {
  display: block;
  margin-top: 10px;
}

.event-list {
  max-height: 420px;
  overflow: auto;
}

.event-row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 10px;
  align-items: start;
  padding: 14px 0;
  border-bottom: 1px solid rgba(15, 23, 42, 0.08);
  background: transparent;
  box-shadow: none;
}

.event-row:last-child {
  border-bottom: 0;
}

.event-row__dot {
  width: 12px;
  height: 12px;
  margin-top: 4px;
  border-radius: 999px;
}

.event-row__dot.tone-success { background: #22c55e; }
.event-row__dot.tone-info { background: #3b82f6; }
.event-row__dot.tone-warning { background: #f59e0b; }
.event-row__dot.tone-danger { background: #f43f5e; }

@media (max-width: 1280px) {
  .overview-header,
  .overview-main,
  .insight-grid {
    grid-template-columns: 1fr;
  }

  .module-grid,
  .metrics-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .dashboard-delivery {
    gap: 14px;
  }

  .overview-header,
  .surface-panel,
  .metric-card,
  .module-card {
    padding: 18px;
    border-radius: 20px;
  }

  .overview-header__actions,
  .overview-header__chips,
  .risk-card__stats,
  .module-grid,
  .metrics-strip {
    grid-template-columns: 1fr;
  }

  .overview-button {
    width: 100%;
  }

  .task-row {
    grid-template-columns: 48px minmax(0, 1fr);
  }

  .task-row__arrow {
    display: none;
  }

  .risk-card__main {
    grid-template-columns: 1fr;
  }

  .event-row {
    grid-template-columns: auto minmax(0, 1fr);
  }

  .event-row time {
    grid-column: 2;
  }
}
</style>

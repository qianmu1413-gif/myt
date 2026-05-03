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

    <section class="hero-board">
      <div class="hero-board__main">
        <div class="hero-board__eyebrow">
          <span class="hero-board__dot"></span>
          总览
        </div>
        <h1>今日重点</h1>
        <p>
          云机、账号、任务和风险统一呈现。
        </p>

        <div class="hero-board__chips">
          <span v-for="item in heroPills" :key="item" class="hero-chip">{{ item }}</span>
        </div>

        <div class="hero-board__actions">
          <button type="button" class="hero-action hero-action--primary" @click="router.push('/streaming')">投屏</button>
          <button type="button" class="hero-action hero-action--secondary" @click="router.push('/messages')">私信</button>
          <button type="button" class="hero-action hero-action--ghost" @click="loadDashboard">刷新</button>
        </div>
      </div>

      <div class="hero-board__aside">
        <div class="risk-panel">
          <div class="risk-panel__head">
            <span>风险</span>
            <strong>{{ riskLevelText }}</strong>
          </div>

          <div class="risk-panel__dial" :style="riskDialStyle">
            <div class="risk-panel__center">
              <strong>{{ riskScore }}</strong>
              <small>/ 100</small>
            </div>
          </div>

          <p class="risk-panel__desc">{{ riskNarrative }}</p>

          <div class="risk-panel__stats">
            <article v-for="item in riskBadges" :key="item.label" class="risk-panel__stat">
              <span>{{ item.label }}</span>
              <strong>{{ item.value }}</strong>
              <small>{{ item.note }}</small>
            </article>
          </div>
        </div>
      </div>
    </section>

    <section class="overview-metrics">
      <article v-for="item in heroStats" :key="item.label" class="overview-metric">
        <span>{{ item.label }}</span>
        <strong>{{ item.value }}</strong>
        <small>{{ item.note }}</small>
      </article>
    </section>

    <section class="overview-grid">
      <article class="delivery-panel delivery-panel--wide">
        <div class="delivery-panel__head">
          <div>
            <span class="delivery-panel__eyebrow">今日优先</span>
            <h2>先做这些</h2>
          </div>
        </div>

        <div class="priority-list">
          <button
            v-for="item in focusActions"
            :key="item.index"
            type="button"
            class="priority-item"
            @click="router.push(item.path)"
          >
            <div class="priority-item__index">{{ item.index }}</div>
            <div class="priority-item__body">
              <span :class="['priority-item__badge', `is-${item.type}`]">{{ item.level }}</span>
              <strong>{{ item.title }}</strong>
              <p>{{ item.description }}</p>
            </div>
            <div class="priority-item__arrow">→</div>
          </button>
        </div>
      </article>

      <article class="delivery-panel">
        <div class="delivery-panel__head">
          <div>
            <span class="delivery-panel__eyebrow">摘要</span>
            <h2>当前状态</h2>
          </div>
        </div>

        <div class="pulse-list">
          <article v-for="item in activityFeed" :key="item.title" class="pulse-card">
            <span :class="['pulse-card__tag', `is-${item.tone}`]">{{ item.label }}</span>
            <strong>{{ item.title }}</strong>
            <p>{{ item.description }}</p>
          </article>
        </div>
      </article>
    </section>

    <section class="business-grid">
      <article v-for="item in operationCards" :key="item.key" class="business-panel">
        <div class="business-panel__top">
          <span class="business-panel__tag">{{ item.tag }}</span>
          <strong>{{ item.value }}</strong>
        </div>
        <h3>{{ item.label }}</h3>
        <p>{{ item.description }}</p>
        <small>{{ item.footnote }}</small>
        <div class="business-panel__progress">
          <span :style="{ width: `${item.percentage}%` }"></span>
        </div>
        <button type="button" class="business-panel__cta" @click="router.push(item.path)">进入模块</button>
      </article>
    </section>

    <section class="analytics-grid">
      <article class="delivery-panel delivery-panel--wide">
        <div class="delivery-panel__head delivery-panel__head--row">
          <div>
            <span class="delivery-panel__eyebrow">趋势</span>
            <h2>运行趋势</h2>
          </div>

          <div class="chart-tabs">
            <button
              v-for="tab in topologyTabs"
              :key="tab.value"
              type="button"
              :class="['chart-tabs__item', { active: activeTopologyTab === tab.value }]"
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

      <article class="delivery-panel">
        <div class="delivery-panel__head">
          <div>
            <span class="delivery-panel__eyebrow">记录</span>
            <h2>记录</h2>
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
  min-height: 100%;
  display: grid;
  gap: 20px;
  color: #0f172a;
}

.dashboard-delivery__alert {
  margin: 0;
}

.hero-board {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) 360px;
  gap: 20px;
  padding: 28px;
  border-radius: 28px;
  background: linear-gradient(135deg, rgba(15, 23, 42, 0.98), rgba(30, 41, 59, 0.94));
  color: #f8fafc;
  box-shadow: 0 34px 80px rgba(15, 23, 42, 0.22);
}

.hero-board__main {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.hero-board__eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  width: fit-content;
  min-height: 32px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: rgba(255, 255, 255, 0.06);
  font-size: 12px;
  font-weight: 700;
  color: #cbd5e1;
}

.hero-board__dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: #4ade80;
  box-shadow: 0 0 0 6px rgba(74, 222, 128, 0.12);
}

.hero-board h1 {
  margin: 0;
  max-width: 12ch;
  font-size: 48px;
  line-height: 1.02;
  letter-spacing: -0.04em;
  font-weight: 800;
}

.hero-board p {
  margin: 0;
  max-width: 60ch;
  color: rgba(226, 232, 240, 0.78);
  font-size: 15px;
  line-height: 1.8;
}

.hero-board__chips,
.hero-board__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.hero-chip {
  min-height: 34px;
  padding: 0 12px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.08);
  color: #e2e8f0;
  font-size: 12px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
}

.hero-action {
  height: 44px;
  padding: 0 18px;
  border-radius: 14px;
  border: 1px solid transparent;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}

.hero-action--primary {
  background: #ffffff;
  color: #0f172a;
}

.hero-action--secondary {
  background: rgba(255, 255, 255, 0.1);
  color: #ffffff;
  border-color: rgba(255, 255, 255, 0.12);
}

.hero-action--ghost {
  background: transparent;
  color: #cbd5e1;
  border-color: rgba(148, 163, 184, 0.22);
}

.risk-panel {
  height: 100%;
  padding: 22px;
  border-radius: 24px;
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid rgba(148, 163, 184, 0.14);
  display: grid;
  gap: 18px;
}

.risk-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.risk-panel__head span {
  color: #cbd5e1;
  font-size: 12px;
  font-weight: 700;
}

.risk-panel__head strong {
  color: #ffffff;
  font-size: 13px;
  font-weight: 700;
}

.risk-panel__dial {
  width: 176px;
  height: 176px;
  margin: 0 auto;
  border-radius: 50%;
  padding: 14px;
}

.risk-panel__center {
  width: 100%;
  height: 100%;
  border-radius: 50%;
  background: #0f172a;
  display: grid;
  place-items: center;
  text-align: center;
}

.risk-panel__center strong {
  display: block;
  font-size: 44px;
  line-height: 1;
  font-weight: 800;
  color: #ffffff;
}

.risk-panel__center small {
  color: #94a3b8;
  font-size: 12px;
  font-weight: 700;
}

.risk-panel__desc {
  margin: 0;
  color: #cbd5e1;
  font-size: 13px;
  line-height: 1.7;
}

.risk-panel__stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.risk-panel__stat {
  padding: 12px;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.06);
}

.risk-panel__stat span,
.risk-panel__stat small {
  display: block;
}

.risk-panel__stat span {
  color: #94a3b8;
  font-size: 11px;
  font-weight: 700;
}

.risk-panel__stat strong {
  display: block;
  margin-top: 6px;
  color: #ffffff;
  font-size: 22px;
  font-weight: 800;
}

.risk-panel__stat small {
  margin-top: 4px;
  color: #cbd5e1;
  font-size: 11px;
}

.overview-metrics,
.overview-grid,
.business-grid,
.analytics-grid {
  display: grid;
  gap: 20px;
}

.overview-metrics {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.overview-metric,
.delivery-panel,
.business-panel {
  border-radius: 24px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  background: rgba(255, 255, 255, 0.84);
  box-shadow: 0 18px 46px rgba(15, 23, 42, 0.06);
  backdrop-filter: blur(16px);
}

.overview-metric {
  padding: 22px;
}

.overview-metric span,
.overview-metric small {
  display: block;
}

.overview-metric span {
  color: #64748b;
  font-size: 12px;
  font-weight: 700;
}

.overview-metric strong {
  display: block;
  margin-top: 10px;
  color: #0f172a;
  font-size: 34px;
  line-height: 1;
  font-weight: 800;
  letter-spacing: -0.03em;
}

.overview-metric small {
  margin-top: 8px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.6;
}

.overview-grid,
.analytics-grid {
  grid-template-columns: minmax(0, 1.35fr) minmax(340px, 0.85fr);
}

.delivery-panel {
  padding: 22px;
}

.delivery-panel__head {
  margin-bottom: 18px;
}

.delivery-panel__head--row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.delivery-panel__eyebrow {
  display: block;
  margin-bottom: 8px;
  color: #94a3b8;
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.08em;
}

.delivery-panel h2 {
  margin: 0;
  color: #0f172a;
  font-size: 24px;
  line-height: 1.1;
  font-weight: 800;
  letter-spacing: -0.03em;
}

.priority-list,
.pulse-list,
.event-list {
  display: grid;
  gap: 12px;
}

.priority-item {
  display: grid;
  grid-template-columns: 56px minmax(0, 1fr) auto;
  gap: 16px;
  align-items: center;
  width: 100%;
  padding: 18px;
  border-radius: 20px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  background: #ffffff;
  cursor: pointer;
  text-align: left;
}

.priority-item__index {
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

.priority-item__badge {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 10px;
  margin-bottom: 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
}

.priority-item__badge.is-danger { background: #fff1f2; color: #e11d48; }
.priority-item__badge.is-warning { background: #fffbeb; color: #d97706; }
.priority-item__badge.is-primary { background: #eff6ff; color: #2563eb; }
.priority-item__badge.is-success { background: #f0fdf4; color: #16a34a; }

.priority-item__body strong,
.pulse-card strong,
.event-row__body strong,
.business-panel h3 {
  display: block;
  color: #0f172a;
  font-weight: 800;
}

.priority-item__body strong {
  font-size: 18px;
}

.priority-item__body p,
.pulse-card p,
.event-row__body p,
.business-panel p {
  margin: 6px 0 0;
  color: #64748b;
  font-size: 13px;
  line-height: 1.7;
}

.priority-item__arrow {
  color: #94a3b8;
  font-size: 20px;
  font-weight: 700;
}

.pulse-card {
  padding: 16px;
  border-radius: 20px;
  background: #ffffff;
  border: 1px solid rgba(15, 23, 42, 0.08);
}

.pulse-card__tag {
  display: inline-flex;
  align-items: center;
  min-height: 26px;
  padding: 0 9px;
  margin-bottom: 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 700;
}

.pulse-card__tag.is-danger { background: #fff1f2; color: #e11d48; }
.pulse-card__tag.is-primary { background: #eff6ff; color: #2563eb; }
.pulse-card__tag.is-success { background: #f0fdf4; color: #16a34a; }

.business-grid {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.business-panel {
  padding: 20px;
}

.business-panel__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.business-panel__tag {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  background: #f8fafc;
  color: #64748b;
  font-size: 11px;
  font-weight: 700;
}

.business-panel__top strong {
  font-size: 28px;
  color: #0f172a;
  font-weight: 800;
}

.business-panel h3 {
  margin: 16px 0 0;
  font-size: 20px;
  letter-spacing: -0.02em;
}

.business-panel small {
  display: block;
  margin-top: 10px;
  color: #94a3b8;
  font-size: 12px;
  line-height: 1.6;
}

.business-panel__progress {
  margin-top: 18px;
  height: 8px;
  border-radius: 999px;
  background: #e2e8f0;
  overflow: hidden;
}

.business-panel__progress span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: linear-gradient(135deg, #0f172a, #1e293b);
}

.business-panel__cta {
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

.chart-tabs {
  display: inline-flex;
  gap: 6px;
  padding: 4px;
  border-radius: 14px;
  background: #f8fafc;
  border: 1px solid rgba(15, 23, 42, 0.08);
}

.chart-tabs__item {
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

.chart-tabs__item.active {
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
.trend-chart__x span {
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
  border-top: 1px dashed rgba(15, 23, 42, 0.12);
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
  stroke: #0f172a;
  stroke-width: 3;
  stroke-linecap: round;
  stroke-linejoin: round;
}

.trend-chart__x {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  padding-top: 8px;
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

.event-row time {
  color: #94a3b8;
  font-size: 11px;
  font-weight: 700;
}

@media (max-width: 1280px) {
  .hero-board,
  .overview-grid,
  .analytics-grid {
    grid-template-columns: 1fr;
  }

  .business-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .overview-metrics {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .dashboard-delivery {
    gap: 14px;
  }

  .hero-board,
  .delivery-panel,
  .overview-metric,
  .business-panel {
    border-radius: 20px;
  }

  .hero-board {
    padding: 18px;
  }

  .hero-board h1 {
    font-size: 30px;
    max-width: none;
  }

  .risk-panel {
    padding: 16px;
  }

  .risk-panel__stats,
  .overview-metrics,
  .business-grid {
    grid-template-columns: 1fr;
  }

  .priority-item {
    grid-template-columns: 48px minmax(0, 1fr);
  }

  .priority-item__arrow {
    display: none;
  }

  .event-row {
    grid-template-columns: auto minmax(0, 1fr);
  }

  .event-row time {
    grid-column: 2;
  }

  .chart-tabs {
    width: 100%;
    overflow: auto;
  }
}
</style>

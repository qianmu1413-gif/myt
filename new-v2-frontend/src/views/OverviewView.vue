<template>
  <div class="page stack">
    <section class="hero-stage">
      <article class="glass-panel">
        <div class="hero-copy">
          <span class="eyebrow">功能溯源 / 总览</span>
          <h1>先看可用资源，再进入批量执行。</h1>
          <p>
            我把现有代码里的真实链路收束成 6 个入口：统计接口决定总览，批量注册决定新账号入口，投屏接口决定接管面板，
            发文和养号 bootstrap 决定执行页，私信工作台接口决定消息处理方式。
          </p>
          <div class="button-row" style="margin-top: 22px;">
            <RouterLink class="button" to="/batch-register">进入批量注册</RouterLink>
            <RouterLink class="ghost-button" to="/streaming">进入投屏控制</RouterLink>
          </div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="hero-flow">
          <div v-for="item in flow" :key="item.index" class="flow-step">
            <div class="flow-step__index">{{ item.index }}</div>
            <div>
              <strong>{{ item.title }}</strong>
              <p>{{ item.detail }}</p>
            </div>
          </div>
        </div>
      </article>
    </section>

    <section class="metric-grid">
      <article v-for="item in metrics" :key="item.label" class="metric-card">
        <span>{{ item.label }}</span>
        <strong>{{ item.value }}</strong>
        <small>{{ item.note }}</small>
      </article>
    </section>

    <section class="page-grid">
      <article class="glass-panel">
        <div class="panel-body">
          <SectionHeader eyebrow="最近任务" title="真实任务轨道" description="直接来自 /api/v1/tasks，与批量注册 / 发布 / 养号批次状态对齐。">
            <template #actions>
              <div class="button-row">
                <button class="ghost-button" @click="loadAll">刷新</button>
              </div>
            </template>
          </SectionHeader>

          <InlineLoader v-if="loading" />
          <div v-else class="compact-list">
            <article v-for="task in recentTasks" :key="task.batch_id || task.task_key" class="compact-row">
              <div class="row-head">
                <div>
                  <StatusPill :label="statusLabel(task.status)" :tone="statusTone(task.status)" />
                  <strong style="display:block; margin-top:10px;">{{ task.summary || task.title || '批量任务' }}</strong>
                </div>
                <small>{{ formatDateTime(task.updated_at || task.created_at) }}</small>
              </div>
              <p>{{ task.logs?.[0] || task.latest_message || task.message || '等待下一步状态回传' }}</p>
              <div class="progress-rail"><span :style="{ width: `${Number(task.progress_percentage || 0)}%` }"></span></div>
            </article>
          </div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="风险 / 提醒" title="当前阻塞" description="这里只展示统计接口已经聚合出的告警，不额外虚构 KPI。" />
          <div class="compact-list">
            <article
              v-for="item in alerts"
              :key="item.title || item.label"
              class="compact-row"
            >
              <header>
                <StatusPill :label="item.level || item.label || '提醒'" :tone="statusTone(item.level)" />
                <small>{{ item.time || '实时' }}</small>
              </header>
              <strong>{{ item.title || item.label || '运营提示' }}</strong>
              <p>{{ item.description || item.message || '无额外描述' }}</p>
            </article>
            <div v-if="!alerts.length" class="empty-state">当前统计接口没有返回高优先阻塞。</div>
          </div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="设备 / 账号" title="当前库存摘要" description="这里直接显示最近拉到的设备和账号样本，不做假数字。" />
          <div class="split-fields">
            <article class="compact-row">
              <header>
                <strong>设备样本</strong>
                <small>{{ (data.devices.devices || []).length }}</small>
              </header>
              <p>{{ (data.devices.devices || [])[0]?.device_name || '暂无设备样本' }}</p>
            </article>
            <article class="compact-row">
              <header>
                <strong>账号样本</strong>
                <small>{{ (data.accounts.accounts || []).length }}</small>
              </header>
              <p>{{ (data.accounts.accounts || [])[0]?.account_name || (data.accounts.accounts || [])[0]?.nickname || '暂无账号样本' }}</p>
            </article>
          </div>
        </div>
      </article>

      <article class="glass-panel grid-span-2">
        <div class="panel-body">
          <SectionHeader eyebrow="入口矩阵" title="从真实接口反推的用户路径" description="每个入口都直接对应现有后端中的一组 API 与状态结构。"/>
          <div class="select-grid">
            <RouterLink v-for="item in pathways" :key="item.to" :to="item.to" class="select-chip">
              {{ item.label }}
            </RouterLink>
          </div>
        </div>
      </article>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import SectionHeader from '../components/SectionHeader.vue'
import StatusPill from '../components/StatusPill.vue'
import InlineLoader from '../components/InlineLoader.vue'
import { fetchOverview } from '../api/overview'
import { useAsyncState } from '../composables/useAsyncState'
import { formatDateTime, formatNumber, statusLabel, statusTone } from '../lib/format'

const { data, loading, run } = useAsyncState({
  statistics: {},
  tasks: {},
  devices: {},
  accounts: {}
})

const flow = [
  { index: '01', title: '总览筛风险', detail: '看 statistics.overview 里的 metrics、alerts、recent_tasks。' },
  { index: '02', title: '注册补增量', detail: '看 batch.register.bootstrap / flow 决定坑位、代理、验证码链路。' },
  { index: '03', title: '投屏接管', detail: '看 streaming.start / screenshot / control.* 进入单机处置。' },
  { index: '04', title: '发文与养号', detail: '看 account-ops.bootstrap 与 nurturing.bootstrap，只对可执行账号推进。' }
]

const pathways = [
  { label: '批量注册', to: '/batch-register' },
  { label: '投屏控制', to: '/streaming' },
  { label: '批量发布', to: '/account-ops' },
  { label: '批量养号', to: '/nurturing' },
  { label: '私信工作台', to: '/inbox' }
]

const overview = computed(() => data.value.statistics || {})
const metricsBlock = computed(() => overview.value.metrics || {})
const alerts = computed(() => overview.value.alerts || [])
const recentTasks = computed(() => {
  const fromStats = overview.value.recent_tasks || []
  if (fromStats.length) return fromStats
  return data.value.tasks?.tasks || []
})

const metrics = computed(() => [
  {
    label: '在线设备',
    value: formatNumber(metricsBlock.value.online_devices),
    note: `总设备 ${formatNumber(metricsBlock.value.total_devices)} · 在线率 ${metricsBlock.value.online_rate || 0}%`
  },
  {
    label: '活跃账号',
    value: formatNumber(metricsBlock.value.active_accounts),
    note: `总账号 ${formatNumber(metricsBlock.value.total_accounts)} · 待完善 ${formatNumber(metricsBlock.value.pending_accounts)}`
  },
  {
    label: '运行中任务',
    value: formatNumber(metricsBlock.value.task_running),
    note: `排队 ${formatNumber(metricsBlock.value.task_queued)} · 失败 ${formatNumber(metricsBlock.value.task_failed)}`
  },
  {
    label: '高风险账号',
    value: formatNumber(metricsBlock.value.high_risk_accounts),
    note: `高风险占比 ${metricsBlock.value.high_risk_rate || 0}%`
  }
])

const loadAll = async () => {
  await run(() => fetchOverview())
}

onMounted(loadAll)
</script>

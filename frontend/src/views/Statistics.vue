<template>
  <div class="page-shell analytics-page statistics-page">
    <section class="workspace-deck">
      <div class="workspace-main">
        <div class="workspace-kicker">统计分析</div>
        <h2 class="workspace-title">优先看在线率、任务结果和风险结构。</h2>
        <p class="workspace-note">只看设备在线、任务波动和账号风险。</p>
        <div class="workspace-chip-row">
          <span class="workspace-chip" :class="overviewSource === 'api' ? 'workspace-chip--success' : 'workspace-chip--danger'">
            {{ overviewSource === 'api' ? '真实统计接口在线' : '统计接口异常，显示回退数据' }}
          </span>
          <el-button @click="loadData">刷新分析</el-button>
        </div>
      </div>

      <div class="workspace-stat-grid">
        <article class="workspace-stat">
          <span>设备在线率</span>
          <strong>{{ onlineRate }}%</strong>
          <small>基于当前云机库存实时汇总</small>
        </article>
        <article class="workspace-stat">
          <span>活跃账号占比</span>
          <strong>{{ activeRate }}%</strong>
          <small>用于判断当前账号池质量</small>
        </article>
        <article class="workspace-stat">
          <span>高风险占比</span>
          <strong>{{ highRiskRate }}%</strong>
          <small>风险越低，后续运营越稳定</small>
        </article>
        <article class="workspace-stat">
          <span>任务成功量</span>
          <strong>{{ taskSuccessTotal }}</strong>
          <small>最近统计窗口内累计成功数</small>
        </article>
      </div>
    </section>

    <el-alert
      v-if="overviewErrorText"
      :title="overviewErrorText"
      type="error"
      :closable="false"
      show-icon
      class="page-alert"
    />

    <section class="info-grid stats-grid">
      <el-card class="panel-card">
        <template #header>
          <div class="toolbar-row">
            <div>
              <div class="section-title">近 7 天在线趋势</div>
              <div class="section-subtitle">
                {{ onlineTrendMode === 'empty'
                  ? '当前没有可用统计数据。'
                  : onlineTrendMode === 'current_snapshot_estimate'
                  ? '当前库里还没有历史快照，图表先按最新库存估算在线率。'
                  : '用来观察云机池的整体可用性。' }}
              </div>
            </div>
          </div>
        </template>
        <div v-if="onlineTrendRows.length" class="trend-bars">
          <article v-for="item in onlineTrendRows" :key="item.day" class="trend-bar-card">
            <div class="trend-bar-card__track">
              <span
                class="trend-bar-card__fill"
                :style="{ height: `${item.value ? Math.max(item.value, 12) : 0}%` }"
              ></span>
            </div>
            <strong>{{ item.value }}%</strong>
            <span>{{ item.day }}</span>
          </article>
        </div>
        <div v-else class="chart-empty">暂无趋势数据</div>
      </el-card>

      <el-card class="panel-card">
        <template #header>
          <div class="toolbar-row">
            <div>
              <div class="section-title">任务结果趋势</div>
              <div class="section-subtitle">按天看成功与失败波动，优先发现最近的异常批次。</div>
                          </div>
          </div>
        </template>
        <div v-if="taskTrendRows.length" class="task-trend-list">
          <article v-for="item in taskTrendRows" :key="item.day" class="task-trend-item">
            <div class="task-trend-item__head">
              <strong>{{ item.day }}</strong>
              <span>总计 {{ item.total }}</span>
            </div>
            <div class="task-trend-item__metric">
              <label>成功 {{ item.success }}</label>
              <div class="mini-progress">
                <span
                  class="mini-progress__fill mini-progress__fill--success"
                  :style="{ width: `${item.success ? Math.max((item.success / maxTaskValue) * 100, 10) : 0}%` }"
                ></span>
              </div>
            </div>
            <div class="task-trend-item__metric">
              <label>失败 {{ item.failed }}</label>
              <div class="mini-progress">
                <span
                  class="mini-progress__fill mini-progress__fill--danger"
                  :style="{ width: `${item.failed ? Math.max((item.failed / maxTaskValue) * 100, 10) : 0}%` }"
                ></span>
              </div>
            </div>
          </article>
        </div>
        <div v-else class="chart-empty">暂无任务趋势数据</div>
      </el-card>
    </section>

    <section class="info-grid stats-grid">
      <el-card class="panel-card">
        <template #header>
          <div class="toolbar-row">
            <div>
              <div class="section-title">区域分布</div>
              <div class="section-subtitle">只保留当前账号池里最活跃的地区分布。</div>
                          </div>
          </div>
        </template>
        <div v-if="normalizedRegionRows.length" class="region-list">
          <article v-for="item in normalizedRegionRows" :key="item.label" class="region-item">
            <div class="region-item__head">
              <strong>{{ item.label }}</strong>
              <span>{{ item.value }} 个</span>
            </div>
            <div class="mini-progress">
              <span
                class="mini-progress__fill mini-progress__fill--olive"
                :style="{ width: `${item.percentage ? Math.max(item.percentage, 10) : 0}%` }"
              ></span>
            </div>
            <small>占比 {{ item.percentage }}%</small>
          </article>
        </div>
        <div v-else class="chart-empty">暂无区域分布数据</div>
      </el-card>

      <el-card class="panel-card">
        <template #header>
          <div class="toolbar-row">
            <div>
              <div class="section-title">风险结构</div>
                          </div>
          </div>
        </template>
        <div class="risk-list">
          <div v-for="item in riskRows" :key="item.label" class="risk-item">
            <div class="risk-head">
              <span>{{ item.label }}</span>
              <strong>{{ item.value }}</strong>
            </div>
            <el-progress :percentage="item.percentage" :stroke-width="10" :show-text="false" />
          </div>
        </div>
      </el-card>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { buildFallbackOverview, fetchStatisticsOverview } from '../data/statistics'

const overview = ref(buildFallbackOverview())
const overviewSource = ref('api')
const overviewErrorText = ref('')

const metrics = computed(() => overview.value.metrics || {})
const onlineRate = computed(() => metrics.value.online_rate || 0)
const activeRate = computed(() => metrics.value.active_rate || 0)
const highRiskRate = computed(() => metrics.value.high_risk_rate || 0)
const taskSuccessTotal = computed(() => metrics.value.task_success_total || 0)
const regionRows = computed(() => overview.value.region_share || [])
const riskRows = computed(() => overview.value.risk_rows || [])
const onlineTrend = computed(() => overview.value.trends?.online || { days: [], values: [], mode: 'empty' })
const taskTrend = computed(() => overview.value.trends?.tasks || { days: [], success: [], failed: [] })
const onlineTrendMode = computed(() => onlineTrend.value.mode || 'empty')
const onlineTrendRows = computed(() => (
  onlineTrend.value.days || []
).map((day, index) => ({
  day,
  value: Number(onlineTrend.value.values?.[index] || 0)
})))

const taskTrendRows = computed(() => (
  taskTrend.value.days || []
).map((day, index) => {
  const success = Number(taskTrend.value.success?.[index] || 0)
  const failed = Number(taskTrend.value.failed?.[index] || 0)
  return {
    day,
    success,
    failed,
    total: success + failed
  }
}))

const maxTaskValue = computed(() => {
  const values = taskTrendRows.value.flatMap((item) => [item.success, item.failed])
  return Math.max(1, ...values)
})

const normalizedRegionRows = computed(() => {
  const total = regionRows.value.reduce((sum, item) => sum + Number(item?.value || 0), 0)
  return regionRows.value.map((item) => ({
    label: item?.name || item?.label || '未标记区域',
    value: Number(item?.value || 0),
    percentage: total ? Math.round((Number(item?.value || 0) / total) * 100) : 0
  }))
})

const loadData = async () => {
  const result = await fetchStatisticsOverview()
  overview.value = result.data
  overviewSource.value = result.source
  overviewErrorText.value = result.source === 'error' ? (result.message || '统计接口异常，当前显示回退数据') : ''
}

onMounted(() => {
  loadData()
})
</script>

<style scoped>
.page-toolbar {
  margin-bottom: 18px;
}

.page-alert {
  margin-bottom: 18px;
}

.metric-olive {
  background: linear-gradient(135deg, #29524a, #54806b);
}

.metric-amber {
  background: linear-gradient(135deg, #bc7a2d, #e0a741);
}

.metric-clay {
  background: linear-gradient(135deg, #934f39, #d48652);
}

.metric-ink {
  background: linear-gradient(135deg, #354b5d, #6b8291);
}

.stats-grid {
  align-items: stretch;
}

.risk-list {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.risk-item {
  padding: 8px 0;
}

.risk-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.risk-head span {
  color: var(--text-subtle);
}

.risk-head strong {
  font-size: 18px;
}

/* --- redesign v11 statistics editorial refinement --- */
.statistics-page .panel-card {
  min-height: 100%;
}

.statistics-page .workspace-chip-row :deep(.el-button) {
  min-height: 38px;
  padding-inline: 16px;
  border-radius: 12px;
  background: #111111;
  border-color: #111111;
  color: #ffffff;
}

.statistics-page .risk-list {
  gap: 14px;
}

.statistics-page .risk-item {
  padding: 16px 18px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 22px;
  background: #fbfbf8;
}

.statistics-page .risk-head span {
  font-size: 12px;
  color: rgba(15, 23, 42, 0.66);
}

.statistics-page .risk-head strong {
  font-size: 22px;
  color: #111111;
}

.statistics-page :deep(.el-progress-bar__outer) {
  background: #ecefe4 !important;
}

.statistics-page :deep(.el-progress-bar__inner) {
  background: linear-gradient(90deg, #98c100, #d7ff78) !important;
}

.trend-bars {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 12px;
  min-height: 300px;
  align-items: end;
}

.trend-bar-card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.trend-bar-card__track {
  width: 100%;
  height: 210px;
  display: flex;
  align-items: flex-end;
  padding: 10px;
  border-radius: 18px;
  background: linear-gradient(180deg, #f8fbf1 0%, #eef5dd 100%);
  border: 1px solid rgba(152, 193, 0, 0.14);
}

.trend-bar-card__fill {
  width: 100%;
  border-radius: 14px;
  background: linear-gradient(180deg, #1f2937 0%, #b7ff2c 100%);
}

.trend-bar-card strong,
.task-trend-item__head strong,
.region-item__head strong {
  color: #111827;
  font-size: 14px;
}

.trend-bar-card span,
.task-trend-item__head span,
.region-item__head span,
.task-trend-item__metric label,
.region-item small {
  color: rgba(15, 23, 42, 0.6);
  font-size: 12px;
}

.task-trend-list,
.region-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: 300px;
}

.task-trend-item,
.region-item {
  padding: 14px 16px;
  border-radius: 18px;
  background: #fbfbf8;
  border: 1px solid rgba(15, 23, 42, 0.06);
}

.task-trend-item__head,
.region-item__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.task-trend-item__metric {
  display: grid;
  grid-template-columns: 64px minmax(0, 1fr);
  align-items: center;
  gap: 10px;
}

.task-trend-item__metric + .task-trend-item__metric {
  margin-top: 8px;
}

.mini-progress {
  height: 10px;
  overflow: hidden;
  border-radius: 999px;
  background: #ecefe4;
}

.mini-progress__fill {
  display: block;
  height: 100%;
  border-radius: inherit;
}

.mini-progress__fill--success,
.mini-progress__fill--olive {
  background: linear-gradient(90deg, #98c100, #d7ff78);
}

.mini-progress__fill--danger {
  background: linear-gradient(90deg, #f59e0b, #f97316);
}

.chart-empty {
  min-height: 300px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 20px;
  border: 1px dashed rgba(15, 23, 42, 0.12);
  color: rgba(15, 23, 42, 0.48);
  background: #fbfbf8;
  font-size: 13px;
}

@media (max-width: 1120px) {
  .trend-bars {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .trend-bars {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .task-trend-item__metric {
    grid-template-columns: 1fr;
  }
}
</style>

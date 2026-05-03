<template>
  <div class="page-shell resource-page task-manage-page">
    <section class="workspace-deck">
      <div class="workspace-main">
        <div class="workspace-kicker">任务中心</div>
        <h2 class="workspace-title">先盯运行中和失败任务，再看明细。</h2>
        <p class="workspace-note">
          优先定位正在卡住的链路，再按状态、类别和关键词收窄范围。
        </p>
        <div class="workspace-chip-row">
          <span class="workspace-chip" :class="taskSource === 'api' ? 'workspace-chip--success' : 'workspace-chip--danger'">
            {{ taskSource === 'api' ? '真实任务接口在线' : '任务接口异常，保留当前结果' }}
          </span>
          <span class="workspace-chip">运行中 {{ runningCount }}</span>
          <span class="workspace-chip">待执行 {{ queuedCount }}</span>
          <span class="workspace-chip">失败 {{ failedCount }}</span>
        </div>
      </div>
    </section>

    <section class="info-grid info-grid--single">
      <el-card class="panel-card">
        <template #header>
          <div class="toolbar-row">
            <div>
              <div class="section-title">任务列表</div>
              <div class="section-subtitle">优先接真实任务接口，统一查看批量注册和系统运行任务。</div>
            </div>
            <div class="toolbar-actions wrap-actions">
              <el-input
                v-model="searchKeyword"
                clearable
                placeholder="搜索任务名、目标组或创建人"
                style="width: 240px"
              />
              <el-select v-model="statusFilter" clearable placeholder="任务状态" style="width: 140px">
                <el-option label="等待中" value="pending" />
                <el-option label="执行中" value="running" />
                <el-option label="已完成" value="completed" />
                <el-option label="失败" value="failed" />
                <el-option label="已取消" value="cancelled" />
              </el-select>
              <el-radio-group v-model="categoryFilter">
                <el-radio-button value="all">全部</el-radio-button>
                <el-radio-button value="device">设备任务</el-radio-button>
                <el-radio-button value="account">账号任务</el-radio-button>
                <el-radio-button value="content">内容任务</el-radio-button>
              </el-radio-group>
              <el-button @click="loadTasks" :loading="loading">刷新</el-button>
            </div>
          </div>
        </template>

        <el-alert
          v-if="taskErrorText"
          :title="taskErrorText"
          type="error"
          :closable="false"
          show-icon
          class="page-alert"
        />

        <el-table v-loading="loading" :data="pagedTasks" row-key="task_key" :height="taskTableHeight">
          <template #empty>
            <div class="table-empty-state">
              <el-empty :description="taskEmptyText" :image-size="82" />
            </div>
          </template>
          <el-table-column prop="task_name" label="任务名称" min-width="200" />
          <el-table-column label="任务类型" width="120">
            <template #default="{ row }">
              {{ taskTypeText[row.task_type] || row.task_type }}
            </template>
          </el-table-column>
          <el-table-column label="状态" width="110">
            <template #default="{ row }">
              <el-tag :type="getTaskStatusMeta(row.status).type">
                {{ getTaskStatusMeta(row.status).label }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column prop="priority" label="优先级" width="90" />
          <el-table-column label="进度" width="180">
            <template #default="{ row }">
              <div class="progress-cell">
                <el-progress :percentage="row.progress" :stroke-width="8" :show-text="false" />
                <span>{{ row.progress }}%</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="target_group" label="目标组" min-width="120" />
          <el-table-column label="成功 / 失败" width="110">
            <template #default="{ row }">
              {{ row.success_count }} / {{ row.failed_count }}
            </template>
          </el-table-column>
          <el-table-column label="创建时间" width="130">
            <template #default="{ row }">
              {{ formatDateTime(row.created_at) }}
            </template>
          </el-table-column>
          <el-table-column label="操作" width="220" fixed="right">
            <template #default="{ row }">
              <div class="row-actions">
                <el-button size="small" @click="openDetail(row)">查看详情</el-button>
                <el-button
                  v-if="row.batch_id && ['pending', 'running'].includes(row.status)"
                  size="small"
                  type="danger"
                  plain
                  @click="cancelTask(row)"
                >
                  取消
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>

        <div class="table-pagination">
          <el-pagination
            v-model:current-page="taskCurrentPage"
            v-model:page-size="taskPageSize"
            background
            :total="taskTotal"
            :page-sizes="[20, 50, 100]"
            layout="total, sizes, prev, pager, next"
          />
        </div>

      </el-card>
    </section>

    <el-drawer
      v-model="detailVisible"
      size="520px"
      :title="currentTask?.task_name || '任务详情'"
    >
      <template v-if="currentTask">
        <div class="detail-stack">
          <el-descriptions :column="1" border>
            <el-descriptions-item label="任务类型">
              {{ taskTypeText[currentTask.task_type] || currentTask.task_type }}
            </el-descriptions-item>
            <el-descriptions-item label="状态">
              <el-tag :type="getTaskStatusMeta(currentTask.status).type">
                {{ getTaskStatusMeta(currentTask.status).label }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="优先级">{{ currentTask.priority }}</el-descriptions-item>
            <el-descriptions-item label="目标数量">{{ currentTask.target_count }}</el-descriptions-item>
            <el-descriptions-item label="成功 / 失败">
              {{ currentTask.success_count }} / {{ currentTask.failed_count }}
            </el-descriptions-item>
            <el-descriptions-item label="创建人">{{ currentTask.creator }}</el-descriptions-item>
            <el-descriptions-item label="目标组">{{ currentTask.target_group }}</el-descriptions-item>
            <el-descriptions-item label="任务摘要">{{ currentTask.summary || '--' }}</el-descriptions-item>
          </el-descriptions>

          <div v-if="currentTask.detail_rows?.length">
            <div class="detail-label">设备级进度</div>
            <el-table :data="currentTask.detail_rows" size="small">
              <el-table-column prop="device_name" label="设备" min-width="130" />
              <el-table-column label="状态" width="100">
                <template #default="{ row }">
                  <el-tag size="small" :type="getTaskStatusMeta(row.status).type">
                    {{ getTaskStatusMeta(row.status).label }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column prop="progress" label="进度" width="70" />
              <el-table-column prop="message" label="最近消息" min-width="180" show-overflow-tooltip />
            </el-table>
          </div>

          <div>
            <div class="detail-label">执行日志</div>
            <div class="log-list">
              <div
                v-for="(log, index) in currentTask.logs"
                :key="`${currentTask.id}-${index}`"
                class="log-item"
              >
                {{ log }}
              </div>
            </div>
          </div>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'
import { usePagination } from '../composables/usePagination'
import {
  fetchTaskCenter,
  fetchTaskDetail,
  formatDateTime,
  getTaskStatusMeta
} from '../data/controlCenter'

const tasks = ref([])
const taskSource = ref('api')
const taskErrorText = ref('')
const loading = ref(false)
const categoryFilter = ref('all')
const statusFilter = ref('')
const searchKeyword = ref('')
const detailVisible = ref(false)
const currentTask = ref(null)
const taskTableHeight = ref(360)

const taskTypeText = {
  register: '批量注册',
  device_check: '设备巡检',
  profile_update: '资料补全',
  content_review: '内容复核',
  recovery_check: '恢复检查',
  post: '内容发布',
  like: '互动任务',
  comment: '评论任务',
  follow: '关注任务'
}

const filteredTasks = computed(() => {
  const keyword = searchKeyword.value.trim().toLowerCase()

  return tasks.value.filter((item) => {
    const matchCategory = categoryFilter.value === 'all' ? true : item.category === categoryFilter.value
    const matchStatus = statusFilter.value ? item.status === statusFilter.value : true
    const matchKeyword = keyword
      ? [
          item.task_name,
          item.target_group,
          item.creator,
          item.summary
        ].some((field) => String(field || '').toLowerCase().includes(keyword))
      : true

    return matchCategory && matchStatus && matchKeyword
  })
})
const {
  currentPage: taskCurrentPage,
  pageSize: taskPageSize,
  total: taskTotal,
  pagedItems: pagedTasks,
  resetPage: resetTaskPage
} = usePagination(filteredTasks, { initialPageSize: 20, pageSizeOptions: [20, 50, 100] })

const runningCount = computed(() => tasks.value.filter((item) => item.status === 'running').length)
const queuedCount = computed(() => tasks.value.filter((item) => ['pending', 'queued'].includes(item.status)).length)
const failedCount = computed(() => tasks.value.filter((item) => item.status === 'failed').length)
const taskEmptyText = computed(() => {
  if (searchKeyword.value || statusFilter.value || categoryFilter.value !== 'all') {
    return '没有匹配条件的任务'
  }
  return loading.value ? '正在加载任务列表' : '当前还没有任务'
})

const loadTasks = async () => {
  loading.value = true

  try {
    const result = await fetchTaskCenter()
    tasks.value = result.items
    taskSource.value = result.source
    taskErrorText.value = result.source === 'error' ? (result.message || '任务接口异常，当前列表可能不完整') : ''
  } finally {
    loading.value = false
  }
}

const syncTaskTableHeight = () => {
  if (typeof window === 'undefined') return
  taskTableHeight.value = Math.max(240, Math.min(window.innerHeight - 420, 680))
}

const openDetail = async (row) => {
  detailVisible.value = true
  currentTask.value = row

  try {
    currentTask.value = await fetchTaskDetail(row.task_key)
  } catch (error) {
    ElMessage.warning('任务详情读取失败，已显示当前列表中的基础信息')
  }
}

const cancelTask = async (row) => {
  if (!row.batch_id) {
    return
  }

  try {
    await ElMessageBox.confirm(
      `确认取消任务「${row.task_name}」吗？`,
      '取消任务',
      {
        type: 'warning',
        confirmButtonText: '确认取消',
        cancelButtonText: '先不取消'
      }
    )
  } catch (error) {
    if (error === 'cancel' || error === 'close') {
      return
    }
    throw error
  }

  await axios.delete(`/api/v1/batch/tasks/${row.batch_id}`)
  ElMessage.success('任务已取消')
  await loadTasks()

  if (currentTask.value?.task_key === row.task_key) {
    detailVisible.value = false
    currentTask.value = null
  }
}

watch([searchKeyword, statusFilter, categoryFilter], () => {
  resetTaskPage()
})

onMounted(() => {
  syncTaskTableHeight()
  if (typeof window !== 'undefined') {
    window.addEventListener('resize', syncTaskTableHeight)
  }
  loadTasks()
})

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('resize', syncTaskTableHeight)
  }
})
</script>

<style scoped>
.task-manage-page {
  min-height: 0;
  height: 100%;
  overflow: hidden;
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

.wrap-actions {
  flex-wrap: wrap;
}

.progress-cell {
  display: flex;
  align-items: center;
  gap: 10px;
}

.progress-cell span {
  color: var(--text-subtle);
  font-size: 12px;
  white-space: nowrap;
}

.row-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.timeline-list {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.timeline-item {
  display: flex;
  gap: 14px;
}

.timeline-dot {
  width: 12px;
  height: 12px;
  margin-top: 8px;
  border-radius: 50%;
}

.dot-running {
  background: #d08b2f;
}

.dot-pending,
.dot-queued,
.dot-cancelled {
  background: #7d8b95;
}

.dot-completed {
  background: #4f8f72;
}

.dot-failed {
  background: #b85c38;
}

.timeline-main {
  flex: 1;
  padding-bottom: 18px;
  border-bottom: 1px dashed rgba(79, 54, 33, 0.12);
}

.timeline-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}

.timeline-meta {
  margin-top: 8px;
  color: var(--text-subtle);
  font-size: 12px;
}

.timeline-main p {
  margin-top: 10px;
  color: var(--text-subtle);
  line-height: 1.7;
  font-size: 13px;
}

.detail-stack {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.detail-label {
  margin-bottom: 10px;
  font-size: 14px;
  font-weight: 700;
}

.log-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.log-item {
  padding: 12px 14px;
  border-radius: 14px;
  background: rgba(255, 252, 247, 0.9);
  border: 1px solid rgba(79, 54, 33, 0.08);
  font-size: 13px;
  line-height: 1.6;
}

.page-alert {
  margin-bottom: 16px;
}

/* --- redesign v11 task manage editorial refinement --- */
.task-manage-page .info-grid {
  grid-template-columns: 1fr;
  min-height: 0;
  overflow: hidden;
}

.task-manage-page .panel-card {
  min-height: 0;
}

.task-manage-page .panel-card :deep(.el-card__body) {
  min-height: 0;
}

.task-manage-page .panel-card :deep(.el-table) {
  min-height: 0;
}

.task-manage-page .wrap-actions {
  gap: 10px;
  align-items: flex-start;
}

.task-manage-page .progress-cell {
  padding: 8px 10px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 999px;
  background: #fbfbf8;
}

.task-manage-page .progress-cell span {
  color: #111111;
  font-weight: 700;
}

.task-manage-page .timeline-list {
  gap: 14px;
}

.task-manage-page .timeline-item {
  gap: 12px;
  align-items: flex-start;
}

.task-manage-page .timeline-dot {
  width: 10px;
  height: 10px;
  margin-top: 14px;
  box-shadow: 0 0 0 5px #f3f4ef;
}

.task-manage-page .timeline-main {
  padding: 14px 16px 16px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 20px;
  background: #fbfbf8;
  border-bottom: none;
}

.task-manage-page .timeline-head strong {
  font-size: 15px;
}

.task-manage-page .timeline-meta {
  line-height: 1.6;
}

.task-manage-page .log-item {
  background: #fbfbf8;
  border-color: rgba(17, 24, 39, 0.06);
}


@media (max-width: 1280px) {
  .task-manage-page .info-grid {
    grid-template-columns: 1fr;
  }
}
</style>

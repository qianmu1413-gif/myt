<template>
  <div class="page stack">
    <section class="hero-stage">
      <article class="glass-panel">
        <div class="hero-copy">
          <span class="eyebrow">批量养号 / 真实条件</span>
          <h1>只有 `nurture_runnable` 的账号，才值得进入排程。</h1>
          <p>
            这里直接围绕 `nurturing/bootstrap` 返回的账号、地区建议、slot_bindings、默认节奏和最近批次展开；
            不再给不可执行账号制造“看起来能跑”的入口。
          </p>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="批次状态" title="当前养号批次" description="显示 planner、flow_steps、代理轨迹与 profile audit。" />
          <div v-if="currentBatchId" class="stack">
            <div class="button-row">
              <StatusPill :label="statusLabel(batchStatus.status)" :tone="statusTone(batchStatus.status)" />
              <span class="tag">成功 {{ batchStatus.success_count || 0 }}</span>
              <span class="tag">失败 {{ batchStatus.failed_count || 0 }}</span>
              <span class="tag">运行 {{ batchStatus.running_count || 0 }}</span>
            </div>
            <strong>{{ batchStatus.summary || '等待养号批次回传' }}</strong>
            <div class="progress-rail"><span :style="{ width: `${Number(batchStatus.progress_percentage || 0)}%` }"></span></div>
            <small class="muted">
              planner 并发 {{ batchStatus.planner?.effective_concurrency || form.concurrent }} / 请求 {{ batchStatus.planner?.requested_concurrency || form.concurrent }}
            </small>
            <div class="button-row">
              <button class="ghost-button" @click="refreshBatch">刷新批次</button>
            </div>
          </div>
          <div v-else class="empty-state">还没有启动新的养号批次。</div>
        </div>
      </article>
    </section>

    <section class="metric-grid">
      <article class="metric-card">
        <span>可执行账号</span>
        <strong>{{ runnableAccounts.length }}</strong>
        <small>总账号 {{ accounts.length }}</small>
      </article>
      <article class="metric-card">
        <span>已选账号</span>
        <strong>{{ selectedIds.length }}</strong>
        <small>并发 {{ form.concurrent }} · 时长 {{ form.duration_minutes }} 分钟</small>
      </article>
      <article class="metric-card">
        <span>区域建议</span>
        <strong>{{ regionSuggestions.length }}</strong>
        <small>{{ regionSuggestions.slice(0, 4).join(' / ') || '暂无建议' }}</small>
      </article>
      <article class="metric-card">
        <span>最近批次</span>
        <strong>{{ recentBatches.length }}</strong>
        <small>{{ currentBatchId || '未启动新批次' }}</small>
      </article>
    </section>

    <section class="page-grid">
      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="账号池" title="可养号账号" description="列表直接依据 nurture_runnable / nurture_blocked_reason。" />
          <div class="split-fields">
            <div class="field-stack">
              <label>搜索账号</label>
              <input v-model="search" placeholder="昵称 / 地区 / 席位 / 设备名" />
            </div>
            <div class="field-stack">
              <label>账号视图</label>
              <select v-model="accountMode">
                <option value="runnable">只看可执行</option>
                <option value="all">看全部</option>
              </select>
            </div>
          </div>
          <div class="button-row">
            <button class="ghost-button" @click="selectAllFiltered">选中筛选结果</button>
            <button class="ghost-button" @click="selectedIds = []">清空选择</button>
          </div>
          <div class="compact-list">
            <article
              v-for="account in filteredAccounts"
              :key="account.id"
              class="compact-row"
              :style="selectedIds.includes(account.id) ? 'box-shadow: inset 0 0 0 1px rgba(45,91,255,0.32); background: rgba(45,91,255,0.08);' : ''"
              @click="toggleAccount(account.id)"
              style="cursor:pointer;"
            >
              <header>
                <div>
                  <StatusPill :label="account.nurture_runnable ? '可执行' : '仅展示'" :tone="account.nurture_runnable ? 'success' : 'warning'" />
                  <strong style="display:block; margin-top:10px;">{{ readableAccountName(account) }}</strong>
                </div>
                <small>席位 {{ account.current_slot_index || '--' }}</small>
              </header>
              <p>{{ account.current_cloud_name || '无云机' }} · {{ account.proxy_region || '无地区' }}</p>
              <small>{{ account.nurture_blocked_reason || `地区 ${account.proxy_region || '沿用历史'} / 设备 ${account.current_device_name || '--'}` }}</small>
            </article>
          </div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="执行参数" title="搜索 / 浏览节奏" description="字段直接映射 NurtureBatchRequest，不做额外中间模型。" />
          <div v-if="launchError" class="empty-state" style="text-align:left;">{{ launchError }}</div>
          <div class="split-fields">
            <div class="field-stack">
              <label>search_task_text</label>
              <textarea v-model="form.search_task_text" placeholder="按行填写：关键词|博主|标题关键词" />
            </div>
            <div class="field-stack">
              <label>random_search_keywords</label>
              <textarea v-model="randomKeywordsText" placeholder="按逗号或换行分隔" />
            </div>
          </div>
          <div class="split-fields">
            <div class="field-stack">
              <label>concurrent</label>
              <input v-model.number="form.concurrent" type="number" min="1" max="7" />
            </div>
            <div class="field-stack">
              <label>duration_minutes</label>
              <input v-model.number="form.duration_minutes" type="number" min="1" max="180" />
            </div>
            <div class="field-stack">
              <label>target_notes_per_user</label>
              <input v-model.number="form.target_notes_per_user" type="number" min="1" max="10" />
            </div>
            <div class="field-stack">
              <label>browse_entry_mode</label>
              <select v-model="form.browse_entry_mode">
                <option value="search">search</option>
                <option value="home_feed">home_feed</option>
              </select>
            </div>
          </div>
          <div class="tag-row">
            <label class="toggle"><input v-model="form.like" type="checkbox" /> 点赞</label>
            <label class="toggle"><input v-model="form.collect" type="checkbox" /> 收藏</label>
            <label class="toggle"><input v-model="form.follow_author" type="checkbox" :disabled="form.browse_only" /> 关注</label>
            <label class="toggle"><input v-model="form.browse_only" type="checkbox" /> 只浏览</label>
            <label class="toggle"><input v-model="form.stop_cloud_after_run" type="checkbox" /> 完成后停云机</label>
          </div>
          <div class="button-row">
            <button class="button" @click="launchBatch" :disabled="Boolean(launchError)">启动批量养号</button>
            <button class="ghost-button" @click="refreshBootstrap">刷新工作台</button>
          </div>
        </div>
      </article>

      <article class="glass-panel grid-span-2">
        <div class="panel-body">
          <SectionHeader eyebrow="批次明细" title="养号回看" description="显示代理切换、profile audit、run_dir、planner 区域与单账号步骤。" />
          <div class="page-grid" style="grid-template-columns:minmax(0, 1.08fr) minmax(320px, 0.92fr);">
            <div class="stack">
              <div v-if="batchDetails.length" class="compact-list">
                <article
                  v-for="item in batchDetails"
                  :key="item.account_id"
                  class="compact-row"
                  :style="item.account_id === inspectedAccountId ? 'box-shadow: inset 0 0 0 1px rgba(45,91,255,0.32); background: rgba(45,91,255,0.08);' : ''"
                  @click="inspectAccount(item.account_id)"
                  style="cursor:pointer;"
                >
                  <header>
                    <div>
                      <StatusPill :label="statusLabel(item.status)" :tone="statusTone(item.status)" />
                      <strong style="display:block; margin-top:10px;">{{ item.account_name }}</strong>
                    </div>
                    <small>{{ item.selected_proxy_region || item.scheduled_proxy_region || '无代理地区' }}</small>
                  </header>
                  <p>{{ item.message || item.failure_reason || '等待状态' }}</p>
                  <div class="progress-rail"><span :style="{ width: `${Number(item.progress || 0)}%` }"></span></div>
                  <small>
                    审计 {{ item.profile_audit_status || '--' }} · run_dir {{ item.nurture_run_dir || '--' }}
                    <template v-if="item.selected_proxy_ip"> · 代理 {{ item.selected_proxy_ip }}</template>
                  </small>
                </article>
              </div>
              <div v-else class="empty-state">启动养号批次后，这里只展示真实回执。</div>
            </div>

            <div class="stack">
              <div class="glass-panel" style="background:rgba(255,255,255,0.42);">
                <div class="panel-body stack">
                  <SectionHeader eyebrow="步骤时间线" title="单账号步骤" description="来自 nurturing /steps。" />
                  <div v-if="stepData.summary?.error" class="empty-state" style="text-align:left;">{{ stepData.summary.error }}</div>
                  <div v-if="stepData.steps?.length" class="compact-list">
                    <article v-for="step in stepData.steps" :key="step.id" class="compact-row">
                      <header>
                        <StatusPill :label="statusLabel(step.status)" :tone="statusTone(step.status)" />
                        <small>{{ formatDateTime(step.updated_at || step.created_at) }}</small>
                      </header>
                      <strong>{{ step.stage }}</strong>
                      <p>{{ step.message || step.error || '无描述' }}</p>
                    </article>
                  </div>
                  <div v-else class="empty-state">先点左侧账号查看步骤。</div>
                </div>
              </div>

              <div class="glass-panel" style="background:rgba(255,255,255,0.42);">
                <div class="panel-body stack">
                  <SectionHeader eyebrow="planner / 历史批次" title="区域与波次" description="如果后端返回 planner，就把区域分组和波次直接展示。" />
                  <div v-if="batchStatus.planner?.region_groups?.length" class="compact-list">
                    <article v-for="(group, index) in batchStatus.planner.region_groups" :key="`region-${index}`" class="compact-row">
                      <header>
                        <strong>{{ group.region || `区域组 ${index + 1}` }}</strong>
                        <small>{{ group.count || 0 }} 个账号</small>
                      </header>
                      <p>{{ group.cities?.join(' / ') || '无城市细分' }}</p>
                    </article>
                  </div>
                  <div v-else class="empty-state">当前批次没有 planner 区域分组。</div>
                  <div class="compact-list">
                    <article
                      v-for="batch in recentBatches"
                      :key="batch.batch_id"
                      class="compact-row"
                      :style="batch.batch_id === currentBatchId ? 'box-shadow: inset 0 0 0 1px rgba(45,91,255,0.32); background: rgba(45,91,255,0.08);' : ''"
                      @click="openBatch(batch.batch_id)"
                      style="cursor:pointer;"
                    >
                      <header>
                        <StatusPill :label="statusLabel(batch.status)" :tone="statusTone(batch.status)" />
                        <small>{{ formatDateTime(batch.created_at) }}</small>
                      </header>
                      <strong>{{ batch.summary || batch.batch_id }}</strong>
                      <p>{{ batch.latest_message || `成功 ${batch.success_count || 0} / 失败 ${batch.failed_count || 0}` }}</p>
                    </article>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </article>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import SectionHeader from '../components/SectionHeader.vue'
import StatusPill from '../components/StatusPill.vue'
import {
  fetchNurturingBatchDetails,
  fetchNurturingBatchStatus,
  fetchNurturingBatchSteps,
  fetchNurturingBootstrap,
  startNurturingBatch
} from '../api/nurturing'
import { formatDateTime, readableAccountName, statusLabel, statusTone, toLineList } from '../lib/format'

const bootstrap = ref({})
const search = ref('')
const accountMode = ref('runnable')
const selectedIds = ref([])
const randomKeywordsText = ref('')
const currentBatchId = ref('')
const batchStatus = ref({})
const batchDetails = ref([])
const stepData = ref({})
const inspectedAccountId = ref(null)
const launchError = ref('')

const form = reactive({
  concurrent: 2,
  duration_minutes: 18,
  target_notes_per_user: 1,
  browse_entry_mode: 'search',
  like: true,
  collect: true,
  follow_author: true,
  browse_only: false,
  stop_cloud_after_run: true,
  search_task_text: ''
})

const accounts = computed(() => bootstrap.value.accounts || [])
const regionSuggestions = computed(() => bootstrap.value.region_suggestions || [])
const recentBatches = computed(() => bootstrap.value.recent_batches || [])
const runnableAccounts = computed(() => accounts.value.filter((item) => item.nurture_runnable))
const accountBase = computed(() => (accountMode.value === 'all' ? accounts.value : runnableAccounts.value))
const filteredAccounts = computed(() => {
  const keyword = search.value.trim().toLowerCase()
  return accountBase.value.filter((account) => {
    if (!keyword) return true
    return [
      account.display_name,
      account.nickname,
      account.proxy_region,
      account.current_cloud_name,
      account.current_device_name,
      account.current_slot_index
    ].some((item) => String(item || '').toLowerCase().includes(keyword))
  })
})

const validateLaunch = () => {
  if (!selectedIds.value.length) return '请至少选择一个可执行账号'
  if (!form.search_task_text.trim() && !randomKeywordsText.value.trim() && form.browse_entry_mode === 'search') {
    return 'search 模式下至少填写 search_task_text 或 random_search_keywords'
  }
  return ''
}

const refreshBootstrap = async () => {
  bootstrap.value = await fetchNurturingBootstrap()
  form.concurrent = bootstrap.value.defaults?.concurrent || 2
  form.duration_minutes = bootstrap.value.defaults?.duration_minutes || 18
  form.target_notes_per_user = bootstrap.value.defaults?.target_notes_per_user || 1
  form.browse_entry_mode = bootstrap.value.defaults?.browse_entry_mode || 'search'
  form.follow_author = bootstrap.value.defaults?.follow_author ?? true
  if (!currentBatchId.value && recentBatches.value[0]?.batch_id) {
    currentBatchId.value = recentBatches.value[0].batch_id
    await refreshBatch()
  }
}

const toggleAccount = (accountId) => {
  const target = accounts.value.find((item) => item.id === accountId)
  if (!target?.nurture_runnable) return
  if (selectedIds.value.includes(accountId)) {
    selectedIds.value = selectedIds.value.filter((item) => item !== accountId)
    return
  }
  selectedIds.value = [...selectedIds.value, accountId]
}

const selectAllFiltered = () => {
  selectedIds.value = [...new Set([...selectedIds.value, ...filteredAccounts.value.filter((item) => item.nurture_runnable).map((item) => item.id)])]
}

const launchBatch = async () => {
  launchError.value = validateLaunch()
  if (launchError.value) return
  const payload = {
    account_ids: selectedIds.value,
    concurrent: form.concurrent,
    duration_minutes: form.duration_minutes,
    target_notes_per_user: form.target_notes_per_user,
    browse_entry_mode: form.browse_entry_mode,
    like: form.like,
    collect: form.collect,
    follow_author: form.browse_only ? false : form.follow_author,
    browse_only: form.browse_only,
    stop_cloud_after_run: form.stop_cloud_after_run,
    search_task_text: form.search_task_text,
    random_search_keywords: toLineList(randomKeywordsText.value)
  }
  const result = await startNurturingBatch(payload)
  currentBatchId.value = result.batch_id
  await refreshBatch()
}

const refreshBatch = async () => {
  if (!currentBatchId.value) return
  batchStatus.value = await fetchNurturingBatchStatus(currentBatchId.value)
  batchDetails.value = await fetchNurturingBatchDetails(currentBatchId.value)
  if (!inspectedAccountId.value && batchDetails.value.length) {
    const failed = batchDetails.value.find((item) => String(item.status || '').toLowerCase() === 'failed')
    inspectedAccountId.value = failed?.account_id || batchDetails.value[0].account_id
  }
  if (inspectedAccountId.value) {
    stepData.value = await fetchNurturingBatchSteps(currentBatchId.value, inspectedAccountId.value)
  }
}

const inspectAccount = async (accountId) => {
  inspectedAccountId.value = accountId
  stepData.value = await fetchNurturingBatchSteps(currentBatchId.value, accountId)
}

const openBatch = async (batchId) => {
  currentBatchId.value = batchId
  await refreshBatch()
}

watch(
  () => [selectedIds.value.join(','), form.search_task_text, randomKeywordsText.value, form.browse_entry_mode],
  () => {
    launchError.value = validateLaunch()
  },
  { immediate: true }
)

onMounted(refreshBootstrap)
</script>

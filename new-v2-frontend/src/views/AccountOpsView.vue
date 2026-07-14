<template>
  <div class="page stack">
    <section class="hero-stage">
      <article class="glass-panel">
        <div class="hero-copy">
          <span class="eyebrow">批量发布 / 账号工作台</span>
          <h1>只对可发布账号下发模板，不再做无效 UI 分支。</h1>
          <p>
            状态来自 `account-ops/bootstrap`：账号是否 `can_publish`、最近批次、默认模板。
            行为来自 `publish-batches`：没有内容就不能启动，所以这里把输入压缩到标题、正文、话题、素材、并发。
          </p>
        </div>
      </article>
      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="批次状态" title="当前发文批次" description="支持查看 flow_steps、切历史批次、展开单账号步骤。" />
          <div v-if="currentBatchId" class="stack">
            <div class="button-row">
              <StatusPill :label="statusLabel(batchStatus.status)" :tone="statusTone(batchStatus.status)" />
              <span class="tag">总数 {{ batchStatus.total_count || 0 }}</span>
              <span class="tag">成功 {{ batchStatus.success_count || 0 }}</span>
              <span class="tag">失败 {{ batchStatus.failed_count || 0 }}</span>
            </div>
            <strong>{{ batchStatus.summary || '等待发文批次回传' }}</strong>
            <div class="progress-rail"><span :style="{ width: `${Number(batchStatus.progress_percentage || 0)}%` }"></span></div>
            <div class="button-row">
              <button class="ghost-button" @click="refreshBatch">刷新批次</button>
            </div>
          </div>
          <div v-else class="empty-state">还没有启动新的发文批次。</div>
        </div>
      </article>
    </section>

    <section class="metric-grid">
      <article class="metric-card">
        <span>可发文账号</span>
        <strong>{{ publishableAccounts.length }}</strong>
        <small>总账号 {{ accounts.length }}</small>
      </article>
      <article class="metric-card">
        <span>已选账号</span>
        <strong>{{ selectedIds.length }}</strong>
        <small>可发布 {{ selectedPublishableCount }} 个</small>
      </article>
      <article class="metric-card">
        <span>素材数量</span>
        <strong>{{ publish.image_assets.length }}</strong>
        <small>{{ publish.cover_asset ? '已选封面' : '未设封面，将自动用首图' }}</small>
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
          <SectionHeader eyebrow="账号池" title="可发布账号" description="只保留 operation_flags.can_publish = true 的账号。" />
          <div class="split-fields">
            <div class="field-stack">
              <label>搜索账号</label>
              <input v-model="search" placeholder="昵称 / 小红书号 / 手机 / 地区" />
            </div>
            <div class="field-stack">
              <label>风险筛选</label>
              <select v-model="riskFilter">
                <option value="">全部</option>
                <option value="low">low</option>
                <option value="medium">medium</option>
                <option value="high">high</option>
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
                  <StatusPill :label="'可发文'" tone="success" />
                  <strong style="display:block; margin-top:10px;">{{ readableAccountName(account) }}</strong>
                </div>
                <small>席位 {{ account.current_slot_index || '--' }}</small>
              </header>
              <p>{{ account.proxy_region || '未识别地区' }} · {{ account.current_cloud_name || '无运行云机' }}</p>
              <small>风险 {{ account.risk_level || 'low' }} · {{ account.operation_flags?.readiness || 'ready' }}</small>
            </article>
          </div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="模板" title="批量发布内容" description="直接对齐 AccountOpsPublishDefaults：combined_text / title / body / topics_text / image_assets / cover_asset。" />
          <div v-if="launchError" class="empty-state" style="text-align:left;">{{ launchError }}</div>
          <div class="field-stack">
            <label>combined_text</label>
            <textarea v-model="combinedText" placeholder="第一行标题；其余正文；#后视为话题。" />
            <div class="button-row">
              <button class="ghost-button" @click="parseCombined">解析到字段</button>
            </div>
          </div>
          <div class="split-fields">
            <div class="field-stack">
              <label>title</label>
              <input v-model="publish.title" />
            </div>
            <div class="field-stack">
              <label>topics_text</label>
              <input v-model="publish.topics_text" placeholder="#苏州买房 #豪宅" />
            </div>
          </div>
          <div class="field-stack">
            <label>body</label>
            <textarea v-model="publish.body" />
          </div>
          <div class="split-fields">
            <div class="field-stack">
              <label>timeout_seconds</label>
              <input v-model.number="publish.timeout_seconds" type="number" min="30" max="900" />
            </div>
            <div class="field-stack">
              <label>concurrent</label>
              <input v-model.number="publishConcurrent" type="number" min="1" max="10" />
            </div>
          </div>
          <div class="field-stack">
            <label>上传图片</label>
            <input type="file" accept="image/*" multiple @change="uploadAssets" />
          </div>
          <div class="tag-row">
            <span v-for="asset in publish.image_assets" :key="asset.absolute_path" class="tag">
              {{ asset.filename || '图片素材' }}
            </span>
          </div>
          <div class="button-row">
            <button class="button" @click="launchBatch" :disabled="Boolean(launchError)">启动批量发文</button>
            <button class="ghost-button" @click="refreshBootstrap">刷新资产</button>
          </div>
        </div>
      </article>

      <article class="glass-panel grid-span-2">
        <div class="panel-body">
          <SectionHeader eyebrow="任务回看" title="发文批次详情" description="展示 account_id / stage / published_link / failure_reason / stdout_excerpt 等真实字段。" />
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
                    <small>{{ item.device_name }}</small>
                  </header>
                  <p>{{ item.message || item.failure_reason || '等待状态' }}</p>
                  <div class="progress-rail"><span :style="{ width: `${Number(item.progress || 0)}%` }"></span></div>
                  <small>
                    链接 {{ item.published_link || '--' }}
                    <template v-if="item.publish_stdout_excerpt"> · 有 stdout 摘要</template>
                  </small>
                </article>
              </div>
              <div v-else class="empty-state">启动批次后，这里只显示真实发文回执。</div>
            </div>

            <div class="stack">
              <div class="glass-panel" style="background:rgba(255,255,255,0.42);">
                <div class="panel-body stack">
                  <SectionHeader eyebrow="步骤时间线" title="单账号步骤" description="来自 /details/:accountId/steps。" />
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
                  <div v-else class="empty-state">先点左侧账号查看时间线。</div>
                </div>
              </div>

              <div class="glass-panel" style="background:rgba(255,255,255,0.42);">
                <div class="panel-body stack">
                  <SectionHeader eyebrow="历史批次" title="切换任务" description="支持回看 recent_batches。" />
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
  fetchAccountOpsBootstrap,
  fetchOpsBatchDetails,
  fetchOpsBatchStatus,
  fetchOpsBatchSteps,
  startPublishBatch as startOpsPublishBatch,
  uploadAccountAsset
} from '../api/accountOps'
import { formatDateTime, readableAccountName, splitCombinedNote, statusLabel, statusTone, toTopicList } from '../lib/format'

const bootstrap = ref({})
const search = ref('')
const riskFilter = ref('')
const selectedIds = ref([])
const combinedText = ref('')
const currentBatchId = ref('')
const batchStatus = ref({})
const batchDetails = ref([])
const stepData = ref({})
const inspectedAccountId = ref(null)
const launchError = ref('')
const publishConcurrent = ref(2)

const publish = reactive({
  title: '',
  body: '',
  topics_text: '',
  image_assets: [],
  images: [],
  cover_asset: null,
  cover_image: '',
  timeout_seconds: 420
})

const accounts = computed(() => bootstrap.value.accounts || [])
const publishableAccounts = computed(() => accounts.value.filter((account) => account.operation_flags?.can_publish))
const recentBatches = computed(() => bootstrap.value.recent_batches || [])
const filteredAccounts = computed(() => {
  const keyword = search.value.trim().toLowerCase()
  return publishableAccounts.value.filter((account) => {
    if (riskFilter.value && account.risk_level !== riskFilter.value) return false
    if (!keyword) return true
    return [
      account.display_name,
      account.nickname,
      account.xhs_user_id,
      account.phone,
      account.proxy_region
    ].some((item) => String(item || '').toLowerCase().includes(keyword))
  })
})
const selectedPublishableCount = computed(() => selectedIds.value.filter((id) => publishableAccounts.value.some((item) => item.id === id)).length)

const validateLaunch = () => {
  if (!selectedIds.value.length) return '请至少选择一个可发布账号'
  const hasContent = publish.title.trim() || publish.body.trim() || toTopicList(publish.topics_text).length || publish.image_assets.length
  if (!hasContent) return '标题、正文、话题、图片至少要有一项'
  return ''
}

const refreshBootstrap = async () => {
  bootstrap.value = await fetchAccountOpsBootstrap()
  publishConcurrent.value = 2
  if (!currentBatchId.value && recentBatches.value[0]?.batch_id) {
    currentBatchId.value = recentBatches.value[0].batch_id
    await refreshBatch()
  }
}

const toggleAccount = (accountId) => {
  if (selectedIds.value.includes(accountId)) {
    selectedIds.value = selectedIds.value.filter((item) => item !== accountId)
    return
  }
  selectedIds.value = [...selectedIds.value, accountId]
}

const selectAllFiltered = () => {
  selectedIds.value = [...new Set([...selectedIds.value, ...filteredAccounts.value.map((item) => item.id)])]
}

const parseCombined = () => {
  const parsed = splitCombinedNote(combinedText.value)
  publish.title = parsed.title
  publish.body = parsed.body
  publish.topics_text = parsed.topics.map((item) => `#${item}`).join(' ')
}

const uploadAssets = async (event) => {
  const files = Array.from(event.target.files || [])
  for (const file of files) {
    const asset = await uploadAccountAsset(file, 'note-image')
    publish.image_assets.push(asset)
    publish.images.push(asset.absolute_path)
    if (!publish.cover_asset) {
      publish.cover_asset = asset
      publish.cover_image = asset.absolute_path
    }
  }
}

const launchBatch = async () => {
  launchError.value = validateLaunch()
  if (launchError.value) return
  const payload = {
    account_ids: selectedIds.value,
    concurrent: Number(publishConcurrent.value || 2),
    stop_cloud_after_run: false,
    defaults: {
      publish: {
        enabled: true,
        combined_text: combinedText.value,
        title: publish.title,
        body: publish.body,
        topics_text: publish.topics_text,
        topics: toTopicList(publish.topics_text),
        cover_asset: publish.cover_asset,
        cover_image: publish.cover_image || publish.image_assets[0]?.absolute_path,
        image_assets: publish.image_assets,
        images: publish.images,
        timeout_seconds: publish.timeout_seconds
      }
    }
  }
  const result = await startOpsPublishBatch(payload)
  currentBatchId.value = result.batch_id
  await refreshBatch()
}

const refreshBatch = async () => {
  if (!currentBatchId.value) return
  batchStatus.value = await fetchOpsBatchStatus(currentBatchId.value)
  batchDetails.value = await fetchOpsBatchDetails(currentBatchId.value)
  if (!inspectedAccountId.value && batchDetails.value.length) {
    const failed = batchDetails.value.find((item) => String(item.status || '').toLowerCase() === 'failed')
    inspectedAccountId.value = failed?.account_id || batchDetails.value[0].account_id
  }
  if (inspectedAccountId.value) {
    stepData.value = await fetchOpsBatchSteps(currentBatchId.value, inspectedAccountId.value)
  }
}

const inspectAccount = async (accountId) => {
  inspectedAccountId.value = accountId
  stepData.value = await fetchOpsBatchSteps(currentBatchId.value, accountId)
}

const openBatch = async (batchId) => {
  currentBatchId.value = batchId
  await refreshBatch()
}

watch(
  () => [selectedIds.value.join(','), publish.title, publish.body, publish.topics_text, publish.image_assets.length],
  () => {
    launchError.value = validateLaunch()
  },
  { immediate: true }
)

onMounted(refreshBootstrap)
</script>

<template>
  <div class="page stack">
    <section class="hero-stage">
      <article class="glass-panel">
        <div class="hero-copy">
          <span class="eyebrow">批量注册 / 真实链路</span>
          <h1>坑位、代理、验证码链路，决定注册页应该长什么样。</h1>
          <p>
            这里直接贴着后端模型走：`workflow_mode`、`fresh_cloud.target_indexes`、`captcha_solver`、
            `proxy_target_region`、`defaults.post_register_*`，以及任务侧 `flow_steps / details / steps`。
          </p>
          <div class="tag-row" style="margin-top: 22px;">
            <span class="tag">/api/v1/batch/register/bootstrap</span>
            <span class="tag">/api/v1/batch/register/flow</span>
            <span class="tag">/api/v1/batch/register</span>
            <span class="tag">/api/v1/ws/tasks/:batchId</span>
          </div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="批次状态" title="当前批次监听" description="任务启动后，只展示这条批次的真实状态、设备数、步骤流和失败回看。" />
          <div class="button-row">
            <StatusPill :label="socketConnected ? '实时已连接' : '实时未连接'" :tone="socketConnected ? 'success' : 'warning'" />
            <StatusPill v-if="currentBatchId" :label="statusLabel(batchStatus.status)" :tone="statusTone(batchStatus.status)" />
          </div>
          <div v-if="currentBatchId" class="stack">
            <strong>{{ batchStatus.summary || '等待任务回传摘要' }}</strong>
            <div class="progress-rail"><span :style="{ width: `${Number(batchStatus.progress_percentage || 0)}%` }"></span></div>
            <div class="tag-row">
              <span class="tag">成功 {{ batchStatus.success_count || 0 }}</span>
              <span class="tag">失败 {{ batchStatus.failed_count || 0 }}</span>
              <span class="tag">运行 {{ batchStatus.running_count || 0 }}</span>
              <span class="tag">总数 {{ batchStatus.total_count || 0 }}</span>
            </div>
            <div class="compact-list">
              <article v-for="item in batchFlowSteps" :key="item.key || item.stage || item.name" class="compact-row">
                <header>
                  <strong>{{ item.label || item.name || item.stage }}</strong>
                  <small>{{ item.optional ? '可选' : '主链路' }}</small>
                </header>
                <p>{{ item.description || item.message || '该步骤由后端 flow_steps 定义。' }}</p>
              </article>
            </div>
            <div class="button-row">
              <button class="ghost-button" @click="refreshBatch">刷新批次</button>
              <button class="ghost-button" @click="pauseBatch" :disabled="!currentBatchId">暂停</button>
              <button class="button" @click="retryFailed" :disabled="!currentBatchId">补跑失败</button>
            </div>
          </div>
          <div v-else class="empty-state">还没有启动新的注册批次。</div>
        </div>
      </article>
    </section>

    <section class="metric-grid">
      <article class="metric-card">
        <span>当前模式</span>
        <strong>{{ form.workflow_mode === 'fresh_cloud' ? '新云机' : '已有设备' }}</strong>
        <small>{{ selectionSummary }}</small>
      </article>
      <article class="metric-card">
        <span>代理区域</span>
        <strong>{{ proxyRegionCount }}</strong>
        <small>{{ proxyRegionSummary }}</small>
      </article>
      <article class="metric-card">
        <span>后置动作</span>
        <strong>{{ enabledPostActions.length }}</strong>
        <small>{{ enabledPostActions.length ? enabledPostActions.join(' / ') : '仅注册，不做后续动作' }}</small>
      </article>
      <article class="metric-card">
        <span>最近批次</span>
        <strong>{{ recentBatches.length }}</strong>
        <small>{{ currentBatchId || '可从下方切回历史批次' }}</small>
      </article>
    </section>

    <section class="page-grid">
      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="01 / 选择来源" title="注册来源" description="直接映射 workflow_mode：新云机模式 or 现有设备模式。" />
          <div class="select-grid">
            <button class="select-chip" :class="{ active: form.workflow_mode === 'fresh_cloud' }" @click="form.workflow_mode = 'fresh_cloud'">新云机 fresh_cloud</button>
            <button class="select-chip" :class="{ active: form.workflow_mode === 'existing_devices' }" @click="form.workflow_mode = 'existing_devices'">已有设备 existing_devices</button>
          </div>

          <div v-if="form.workflow_mode === 'fresh_cloud'" class="stack">
            <div class="field-stack">
              <label>目标坑位</label>
              <div class="select-grid">
                <button
                  v-for="slot in targetSlotOptions"
                  :key="slot"
                  class="select-chip"
                  :class="{ active: form.fresh_cloud.target_indexes.includes(slot) }"
                  @click="toggleTarget(slot)"
                >
                  坑位 {{ slot }}
                </button>
              </div>
            </div>

            <div class="split-fields">
              <div class="field-stack">
                <label>fresh_cloud_mode</label>
                <select v-model="form.fresh_cloud.fresh_cloud_mode">
                  <option value="create">create</option>
                  <option value="import">import</option>
                  <option value="copy">copy</option>
                </select>
              </div>
              <div class="field-stack">
                <label>机型 local_model</label>
                <input v-model="form.fresh_cloud.local_model" placeholder="例如 Redmi / vivo 等" />
              </div>
              <div class="field-stack">
                <label>模板云机名</label>
                <input v-model="form.fresh_cloud.template_cloud_name" placeholder="template_cloud_name" />
              </div>
              <div class="field-stack">
                <label>备份文件</label>
                <input v-model="form.fresh_cloud.template_backup_file" placeholder="template_backup_file" />
              </div>
            </div>
          </div>

          <div v-else class="stack">
            <label>选择在线设备</label>
            <div class="compact-list">
              <article
                v-for="device in onlineDevices"
                :key="device.id"
                class="compact-row"
                :style="form.device_ids.includes(device.id) ? 'box-shadow: inset 0 0 0 1px rgba(45,91,255,0.32); background: rgba(45,91,255,0.08);' : ''"
                @click="toggleDevice(device.id)"
                style="cursor:pointer;"
              >
                <header>
                  <strong>{{ readableDeviceName(device) }}</strong>
                  <StatusPill :label="statusLabel(device.status)" :tone="statusTone(device.status)" />
                </header>
                <p>{{ device.group_name || '未分组' }} · {{ device.ip_address || device.host_ip || '无 IP' }}</p>
              </article>
            </div>
          </div>

          <div class="stack">
            <SectionHeader eyebrow="注册流程" title="后端 flow_steps" description="直接读取 flow 定义，确保前端步骤和后端实际阶段一致。" />
            <div class="compact-list">
              <article v-for="(item, index) in flow" :key="item.key || `${item.name}-${index}`" class="compact-row">
                <header>
                  <strong>{{ item.label || item.name || item.stage || `步骤 ${index + 1}` }}</strong>
                  <small>#{{ index + 1 }}</small>
                </header>
                <p>{{ item.description || item.message || '由后端定义的步骤节点。' }}</p>
              </article>
            </div>
          </div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="02 / 执行参数" title="验证码、接码与代理" description="字段名直接贴近后端模型，不引入额外抽象。" />

          <div v-if="launchError" class="empty-state" style="text-align:left;">{{ launchError }}</div>

          <div class="split-fields">
            <div class="field-stack">
              <label>sms_country</label>
              <input v-model="form.sms_country" />
            </div>
            <div class="field-stack">
              <label>sms_operator</label>
              <input v-model="form.sms_operator" placeholder="可留空" />
            </div>
            <div class="field-stack">
              <label>captcha_solver</label>
              <select v-model="form.captcha_solver">
                <option value="jshook">jshook</option>
                <option value="manual">manual</option>
              </select>
            </div>
            <div class="field-stack">
              <label>proxy_provider</label>
              <select v-model="form.proxy_provider">
                <option value="benfuip">benfuip</option>
                <option value="canghaiip">canghaiip</option>
              </select>
            </div>
            <div class="field-stack">
              <label>concurrent</label>
              <input v-model.number="form.concurrent" type="number" min="1" max="20" />
            </div>
            <div class="field-stack">
              <label>retry_times</label>
              <input v-model.number="form.retry_times" type="number" min="0" max="5" />
            </div>
          </div>

          <div class="field-stack">
            <label>proxy_target_region</label>
            <input v-model="proxyRegionInput" placeholder="逗号分隔省份" />
          </div>

          <div class="button-row">
            <button class="ghost-button" @click="generatePersona">预览人设</button>
            <button class="button" @click="submitBatch" :disabled="submitting || Boolean(launchError)">
              {{ submitting ? '启动中…' : '启动注册批次' }}
            </button>
          </div>

          <div v-if="personaPreview.length" class="compact-list">
            <article v-for="(item, index) in personaPreview" :key="`${item.nickname}-${index}`" class="compact-row">
              <header>
                <strong>{{ item.nickname }}</strong>
                <small>{{ item.gender }} · {{ item.age_range }}</small>
              </header>
              <p>{{ item.keyword_text }}</p>
            </article>
          </div>
        </div>
      </article>

      <article class="glass-panel grid-span-2">
        <div class="panel-body stack">
          <SectionHeader eyebrow="03 / 注册后动作" title="把注册后的真实能力挂上去" description="这里只接后端已有的 post_register_profile / nurture / publish，不做额外伪功能。" />
          <div class="page-grid" style="grid-template-columns:repeat(3,minmax(0,1fr));">
            <div class="compact-row">
              <header>
                <strong>资料补全</strong>
                <label class="toggle"><input v-model="postActions.profile.enabled" type="checkbox" /> 启用</label>
              </header>
              <div class="field-stack">
                <label>gender</label>
                <select v-model="postActions.profile.gender">
                  <option value="female">female</option>
                  <option value="male">male</option>
                </select>
              </div>
              <div class="field-stack">
                <label>age_range</label>
                <input v-model="postActions.profile.age_range" placeholder="25-28" />
              </div>
              <div class="field-stack">
                <label>keyword_text</label>
                <textarea v-model="postActions.profile.keyword_text" placeholder="家居,园林,苏州,豪宅" />
              </div>
              <div class="tag-row">
                <label class="toggle"><input v-model="postActions.profile.skip_avatar" type="checkbox" /> 跳过头像</label>
                <label class="toggle"><input v-model="postActions.profile.skip_nickname" type="checkbox" /> 跳过昵称</label>
              </div>
            </div>

            <div class="compact-row">
              <header>
                <strong>注册后养号</strong>
                <label class="toggle"><input v-model="postActions.nurture.enabled" type="checkbox" /> 启用</label>
              </header>
              <div class="field-stack">
                <label>keyword</label>
                <input v-model="postActions.nurture.keyword" placeholder="主搜索词" />
              </div>
              <div class="field-stack">
                <label>target_users</label>
                <textarea v-model="postActions.nurture.target_users_text" placeholder="逗号或换行分隔目标博主" />
              </div>
              <div class="split-fields">
                <div class="field-stack">
                  <label>duration_minutes</label>
                  <input v-model.number="postActions.nurture.duration_minutes" type="number" min="1" max="180" />
                </div>
                <div class="field-stack">
                  <label>target_notes_per_user</label>
                  <input v-model.number="postActions.nurture.target_notes_per_user" type="number" min="1" max="10" />
                </div>
              </div>
              <div class="tag-row">
                <label class="toggle"><input v-model="postActions.nurture.like" type="checkbox" /> 点赞</label>
                <label class="toggle"><input v-model="postActions.nurture.collect" type="checkbox" /> 收藏</label>
                <label class="toggle"><input v-model="postActions.nurture.follow_author" type="checkbox" :disabled="postActions.nurture.browse_only" /> 关注</label>
                <label class="toggle"><input v-model="postActions.nurture.browse_only" type="checkbox" /> 只浏览</label>
              </div>
            </div>

            <div class="compact-row">
              <header>
                <strong>注册后发布</strong>
                <label class="toggle"><input v-model="postActions.publish.enabled" type="checkbox" /> 启用</label>
              </header>
              <div class="field-stack">
                <label>title</label>
                <input v-model="postActions.publish.title" />
              </div>
              <div class="field-stack">
                <label>body</label>
                <textarea v-model="postActions.publish.body" />
              </div>
              <div class="field-stack">
                <label>topics_text</label>
                <input v-model="postActions.publish.topics_text" placeholder="#苏州买房 #样板间" />
              </div>
            </div>
          </div>
        </div>
      </article>

      <article class="glass-panel grid-span-2">
        <div class="panel-body">
          <SectionHeader eyebrow="04 / 批次回看" title="历史批次 + 设备明细" description="支持切回历史批次，并展开单设备完整步骤。" />
          <div class="page-grid" style="grid-template-columns:minmax(0, 1.05fr) minmax(320px, 0.95fr);">
            <div class="stack">
              <div v-if="currentBatchId && batchDetails.length" class="compact-list">
                <article
                  v-for="item in batchDetails"
                  :key="item.device_id"
                  class="compact-row"
                  :style="item.device_id === inspectedDeviceId ? 'box-shadow: inset 0 0 0 1px rgba(45,91,255,0.32); background: rgba(45,91,255,0.08);' : ''"
                  @click="inspectDevice(item.device_id)"
                  style="cursor:pointer;"
                >
                  <header>
                    <div>
                      <StatusPill :label="statusLabel(item.status)" :tone="statusTone(item.status)" />
                      <strong style="display:block; margin-top:10px;">{{ item.device_name }}</strong>
                    </div>
                    <small>坑位 {{ item.target_index || '--' }}</small>
                  </header>
                  <p>{{ item.message || item.failure_reason || '等待回传' }}</p>
                  <div class="progress-rail"><span :style="{ width: `${Number(item.progress || 0)}%` }"></span></div>
                  <small>
                    阶段 {{ item.current_stage || '--' }} · 步骤 {{ item.step_count || 0 }} · 手机 {{ item.registration_phone || '--' }}
                    <template v-if="item.failure_reason">· 失败 {{ item.failure_reason }}</template>
                  </small>
                </article>
              </div>
              <div v-else class="empty-state">启动批次后，这里出现按设备展开的真实进度。</div>
            </div>

            <div class="stack">
              <div class="glass-panel" style="background:rgba(255,255,255,0.44);">
                <div class="panel-body stack">
                  <SectionHeader eyebrow="步骤时间线" :title="inspectedDeviceTitle" description="只展开当前选中设备的完整 steps。" />
                  <div v-if="deviceStepData.summary?.error" class="empty-state" style="text-align:left;">
                    {{ deviceStepData.summary.error }}
                  </div>
                  <div v-if="deviceStepData.steps?.length" class="compact-list">
                    <article v-for="step in deviceStepData.steps" :key="step.id" class="compact-row">
                      <header>
                        <StatusPill :label="statusLabel(step.status)" :tone="statusTone(step.status)" />
                        <small>{{ formatDateTime(step.updated_at || step.created_at) }}</small>
                      </header>
                      <strong>{{ step.stage }}</strong>
                      <p>{{ step.message || step.error || '无描述' }}</p>
                    </article>
                  </div>
                  <div v-else class="empty-state">先点左侧某台设备查看步骤。</div>
                </div>
              </div>

              <div class="glass-panel" style="background:rgba(255,255,255,0.44);">
                <div class="panel-body stack">
                  <SectionHeader eyebrow="最近批次" title="切换历史任务" description="直接来自 /batch/tasks。" />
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
                      <strong>{{ batch.summary || batch.task_type || batch.batch_id }}</strong>
                      <p>成功 {{ batch.success_count || 0 }} / 失败 {{ batch.failed_count || 0 }} / 运行 {{ batch.running_count || 0 }}</p>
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
  fetchDeviceInventory,
  fetchRegisterBatchDetails,
  fetchRegisterBatchList,
  fetchRegisterBatchStatus,
  fetchRegisterBootstrap,
  fetchRegisterDeviceSteps,
  fetchRegisterFlow,
  pauseRegisterBatch,
  previewPersonas,
  retryFailedRegisterBatch,
  startRegisterBatch
} from '../api/register'
import { useSocket } from '../composables/useSocket'
import { formatDateTime, readableDeviceName, statusLabel, statusTone, toTopicList } from '../lib/format'

const bootstrap = ref({})
const flow = ref([])
const devices = ref([])
const recentBatches = ref([])
const currentBatchId = ref('')
const batchStatus = ref({})
const batchDetails = ref([])
const deviceStepData = ref({})
const inspectedDeviceId = ref(null)
const personaPreview = ref([])
const submitting = ref(false)
const launchError = ref('')

const form = reactive({
  workflow_mode: 'fresh_cloud',
  sms_country: 'portugal',
  sms_operator: '',
  captcha_solver: 'jshook',
  proxy_provider: 'benfuip',
  concurrent: 2,
  retry_times: 1,
  fresh_cloud: {
    target_indexes: [],
    fresh_cloud_mode: 'create',
    template_cloud_name: '',
    template_backup_file: '',
    fresh_create_image: '',
    fresh_create_dns: '',
    local_model: ''
  },
  device_ids: []
})

const postActions = reactive({
  profile: {
    enabled: false,
    gender: 'female',
    age_range: '25-28',
    keyword_text: '家居,园林,苏州,豪宅',
    skip_avatar: false,
    skip_nickname: false
  },
  nurture: {
    enabled: false,
    keyword: '',
    target_users_text: '',
    duration_minutes: 18,
    target_notes_per_user: 1,
    like: true,
    collect: true,
    follow_author: true,
    browse_only: false
  },
  publish: {
    enabled: false,
    title: '',
    body: '',
    topics_text: ''
  }
})

const proxyRegionInput = ref('江苏省')

const targetSlotOptions = computed(() => bootstrap.value.fresh_cloud?.target_slot_options || [])
const onlineDevices = computed(() => devices.value.filter((item) => String(item.status || '').toLowerCase() === 'online'))
const inspectedDeviceTitle = computed(() => {
  const matched = batchDetails.value.find((item) => item.device_id === inspectedDeviceId.value)
  return matched?.device_name || '设备步骤'
})
const batchFlowSteps = computed(() => batchStatus.value.flow_steps || flow.value || [])
const socketConnected = ref(false)

const selectionSummary = computed(() => {
  if (form.workflow_mode === 'fresh_cloud') {
    return `已选坑位 ${form.fresh_cloud.target_indexes.length} 个`
  }
  return `已选设备 ${form.device_ids.length} 台`
})

const proxyRegions = computed(() => proxyRegionInput.value.split(/[,，]/).map((item) => item.trim()).filter(Boolean))
const proxyRegionCount = computed(() => proxyRegions.value.length)
const proxyRegionSummary = computed(() => proxyRegions.value.join(' / ') || '未设置')
const enabledPostActions = computed(() => {
  const items = []
  if (postActions.profile.enabled) items.push('资料')
  if (postActions.nurture.enabled) items.push('养号')
  if (postActions.publish.enabled) items.push('发布')
  return items
})

const socket = useSocket(
  () => {
    if (!currentBatchId.value) return ''
    const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
    return `${protocol}://${window.location.host}/api/v1/ws/tasks/${currentBatchId.value}`
  },
  {
    onMessage: async (payload) => {
      if (payload?.type === 'progress_update') {
        await refreshBatch({ refreshHistory: false })
      }
    }
  }
)

socketConnected.value = socket.isConnected.value
watch(socket.isConnected, (value) => {
  socketConnected.value = value
})

const validateLaunch = () => {
  if (!form.sms_country.trim()) return 'sms_country 不能为空'
  if (form.workflow_mode === 'fresh_cloud' && !form.fresh_cloud.target_indexes.length) {
    return 'fresh_cloud 模式至少要选择一个 target_index'
  }
  if (form.workflow_mode === 'existing_devices' && !form.device_ids.length) {
    return 'existing_devices 模式至少要选择一台在线设备'
  }
  if (postActions.publish.enabled && !postActions.publish.title.trim() && !postActions.publish.body.trim() && !toTopicList(postActions.publish.topics_text).length) {
    return '启用注册后发布时，至少填写标题、正文或话题'
  }
  return ''
}

const normalizeList = (value) => String(value || '').split(/[\n,，]+/).map((item) => item.trim()).filter(Boolean)

const buildAccountsPayload = () => {
  if (form.workflow_mode !== 'fresh_cloud') return []
  return form.fresh_cloud.target_indexes.map((targetIndex, index) => ({
    account_index: index + 1,
    wave_index: 1,
    target_index: targetIndex
  }))
}

const buildDefaultsPayload = () => {
  const payload = {}
  if (postActions.profile.enabled) {
    payload.post_register_profile = {
      enabled: true,
      gender: postActions.profile.gender,
      age_range: postActions.profile.age_range,
      keyword_text: postActions.profile.keyword_text,
      skip_avatar: postActions.profile.skip_avatar,
      skip_nickname: postActions.profile.skip_nickname
    }
  }
  if (postActions.nurture.enabled) {
    payload.post_register_nurture = {
      enabled: true,
      keyword: postActions.nurture.keyword,
      target_users: normalizeList(postActions.nurture.target_users_text),
      duration_minutes: Number(postActions.nurture.duration_minutes || 18),
      target_notes_per_user: Number(postActions.nurture.target_notes_per_user || 1),
      like: postActions.nurture.like,
      collect: postActions.nurture.collect,
      follow_author: postActions.nurture.browse_only ? false : postActions.nurture.follow_author,
      browse_only: postActions.nurture.browse_only
    }
  }
  if (postActions.publish.enabled) {
    payload.post_register_publish = {
      enabled: true,
      title: postActions.publish.title,
      body: postActions.publish.body,
      topics: toTopicList(postActions.publish.topics_text)
    }
  }
  return Object.keys(payload).length ? payload : undefined
}

const loadHistory = async () => {
  const batchList = await fetchRegisterBatchList({ limit: 6 })
  recentBatches.value = batchList.items || []
  if (!currentBatchId.value && recentBatches.value[0]?.batch_id) {
    currentBatchId.value = recentBatches.value[0].batch_id
  }
}

const loadInitial = async () => {
  const [bootstrapData, flowData, deviceData] = await Promise.all([
    fetchRegisterBootstrap(),
    fetchRegisterFlow(),
    fetchDeviceInventory()
  ])
  bootstrap.value = bootstrapData
  flow.value = flowData
  devices.value = deviceData
  form.workflow_mode = bootstrapData.workflow_mode || 'fresh_cloud'
  form.proxy_provider = bootstrapData.proxy?.proxy_provider || 'benfuip'
  form.sms_country = bootstrapData.sms_catalog?.default_country || form.sms_country
  form.fresh_cloud.fresh_cloud_mode = bootstrapData.fresh_cloud?.fresh_cloud_mode || 'create'
  form.fresh_cloud.local_model = bootstrapData.fresh_cloud?.local_model || ''
  form.fresh_cloud.target_indexes = [...(bootstrapData.fresh_cloud?.default_target_indexes || [])]
  proxyRegionInput.value = (bootstrapData.proxy?.proxy_target_region || ['江苏省']).join(', ')
  await loadHistory()
  if (currentBatchId.value) {
    await refreshBatch({ refreshHistory: false })
  }
}

const toggleTarget = (slot) => {
  if (form.fresh_cloud.target_indexes.includes(slot)) {
    form.fresh_cloud.target_indexes = form.fresh_cloud.target_indexes.filter((item) => item !== slot)
    return
  }
  form.fresh_cloud.target_indexes = [...form.fresh_cloud.target_indexes, slot].sort((a, b) => a - b)
}

const toggleDevice = (deviceId) => {
  if (form.device_ids.includes(deviceId)) {
    form.device_ids = form.device_ids.filter((item) => item !== deviceId)
    return
  }
  form.device_ids = [...form.device_ids, deviceId]
}

const openBatch = async (batchId) => {
  currentBatchId.value = batchId
  await refreshBatch({ refreshHistory: false })
}

const submitBatch = async () => {
  launchError.value = validateLaunch()
  if (launchError.value) return
  submitting.value = true
  try {
    const payload = {
      workflow_mode: form.workflow_mode,
      sms_country: form.sms_country,
      sms_operator: form.sms_operator || undefined,
      captcha_solver: form.captcha_solver,
      proxy_provider: form.proxy_provider,
      concurrent: Number(form.concurrent || 2),
      retry_times: Number(form.retry_times || 1),
      proxy_target_region: proxyRegions.value,
      fresh_cloud: form.workflow_mode === 'fresh_cloud' ? { ...form.fresh_cloud } : undefined,
      device_ids: form.workflow_mode === 'existing_devices' ? form.device_ids : [],
      accounts: buildAccountsPayload(),
      defaults: buildDefaultsPayload()
    }
    const result = await startRegisterBatch(payload)
    currentBatchId.value = result.batch_id
    inspectedDeviceId.value = null
    personaPreview.value = []
    socket.close()
    socket.connect()
    await refreshBatch()
  } finally {
    submitting.value = false
  }
}

const refreshBatch = async ({ refreshHistory = true } = {}) => {
  if (!currentBatchId.value) return
  batchStatus.value = await fetchRegisterBatchStatus(currentBatchId.value)
  batchDetails.value = await fetchRegisterBatchDetails(currentBatchId.value)
  if (refreshHistory) {
    await loadHistory()
  }
  if (!inspectedDeviceId.value && batchDetails.value.length) {
    const failed = batchDetails.value.find((item) => String(item.status || '').toLowerCase() === 'failed')
    inspectedDeviceId.value = failed?.device_id || batchDetails.value[0].device_id
  }
  if (inspectedDeviceId.value) {
    deviceStepData.value = await fetchRegisterDeviceSteps(currentBatchId.value, inspectedDeviceId.value)
  }
}

const inspectDevice = async (deviceId) => {
  inspectedDeviceId.value = deviceId
  deviceStepData.value = await fetchRegisterDeviceSteps(currentBatchId.value, deviceId)
}

const pauseBatch = async () => {
  if (!currentBatchId.value) return
  await pauseRegisterBatch(currentBatchId.value)
  await refreshBatch({ refreshHistory: false })
}

const retryFailed = async () => {
  if (!currentBatchId.value) return
  const result = await retryFailedRegisterBatch(currentBatchId.value)
  if (result.batch_id) {
    currentBatchId.value = result.batch_id
    socket.close()
    socket.connect()
    await refreshBatch()
  }
}

const generatePersona = async () => {
  const result = await previewPersonas({
    count: Math.max(1, form.fresh_cloud.target_indexes.length || form.device_ids.length || 1),
    gender: postActions.profile.gender,
    age_range: postActions.profile.age_range,
    keyword_text: postActions.profile.keyword_text
  })
  personaPreview.value = result.items || []
}

watch(
  () => [form.workflow_mode, form.fresh_cloud.target_indexes.join(','), form.device_ids.join(','), form.sms_country, postActions.publish.enabled, postActions.publish.title, postActions.publish.body, postActions.publish.topics_text],
  () => {
    launchError.value = validateLaunch()
  },
  { immediate: true }
)

watch(currentBatchId, (value) => {
  if (!value) return
  socket.close()
  socket.connect()
})

onMounted(loadInitial)
</script>

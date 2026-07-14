<template>
  <div class="page-shell resource-page device-slots-page">
    <section class="slot-command">
      <div class="slot-command__main">
        <div class="workspace-kicker">设备坑位</div>
        <h2 class="workspace-title">坑位、订单和设备绑定集中处理。</h2>
        <p class="workspace-note">查看全局坑位占用，编辑绑定关系，发现新设备并生成配置。</p>
        <div class="workspace-chip-row">
          <span class="workspace-chip" :class="validationOk ? 'workspace-chip--success' : 'workspace-chip--danger'">
            {{ validationOk ? '当前无重复抢单' : '存在配置冲突' }}
          </span>
          <span class="workspace-chip">有效坑位 {{ activeRows.length }} 个</span>
          <span class="workspace-chip">配置文件 {{ configs.length }} 个</span>
        </div>
      </div>

      <div class="workspace-stat-grid slot-stat-grid">
        <article class="workspace-stat">
          <span>有效坑位</span>
          <strong>{{ activeRows.length }}</strong>
          <small>注册、养号会读取这些坑位</small>
        </article>
        <article class="workspace-stat">
          <span>有效订单</span>
          <strong>{{ activeOrderCount }}</strong>
          <small>启用状态下唯一绑定</small>
        </article>
        <article class="workspace-stat">
          <span>已解绑</span>
          <strong>{{ disabledRows.length }}</strong>
          <small>不会参与调度</small>
        </article>
        <article class="workspace-stat">
          <span>冲突</span>
          <strong>{{ conflictRows.length }}</strong>
          <small>{{ conflictRows.length ? '需要处理' : '没有抢订单风险' }}</small>
        </article>
      </div>
    </section>

    <el-alert
      v-if="loadError"
      :title="loadError"
      type="error"
      show-icon
      :closable="false"
      class="slot-alert"
    />
    <el-alert
      v-else-if="validationMessages.length"
      :title="validationMessages[0]"
      type="warning"
      show-icon
      :closable="false"
      class="slot-alert"
    />

    <section class="slot-workbench">
      <div class="slot-workbench__main">
        <el-card class="panel-card slot-table-panel">
          <template #header>
            <div class="toolbar-row">
              <div>
                <div class="section-title">坑位绑定</div>
                <div class="section-subtitle">一个订单只允许一个启用坑位使用；换绑会自动解绑原坑位。</div>
              </div>
              <div class="toolbar-actions">
                <el-button :loading="loading" @click="loadSlotConfigs">
                  <el-icon><Refresh /></el-icon>
                  刷新
                </el-button>
                <el-button :loading="validating" @click="validateCurrentRows">
                  <el-icon><CircleCheck /></el-icon>
                  重新校验
                </el-button>
              </div>
            </div>
          </template>

          <div class="slot-filters">
            <el-input
              v-model="filters.keyword"
              placeholder="搜索坑位、设备 IP、云机名、订单号"
              clearable
              class="filter-search"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-select v-model="filters.status" placeholder="状态" class="filter-item">
              <el-option label="全部" value="all" />
              <el-option label="启用" value="enabled" />
              <el-option label="已解绑" value="disabled" />
              <el-option label="有冲突" value="conflict" />
            </el-select>
            <el-select v-model="filters.host" clearable placeholder="设备 IP" class="filter-item">
              <el-option v-for="host in hostOptions" :key="host" :label="host" :value="host" />
            </el-select>
            <el-select v-model="filters.source" clearable placeholder="配置文件" class="filter-source">
              <el-option v-for="name in sourceOptions" :key="name" :label="name" :value="name" />
            </el-select>
          </div>

          <el-table
            v-loading="loading"
            :data="filteredRows"
            row-key="row_key"
            class="slot-table"
            highlight-current-row
            @current-change="selectRow"
          >
            <template #empty>
              <el-empty description="没有匹配的坑位" :image-size="82" />
            </template>
            <el-table-column label="坑位" width="92" fixed>
              <template #default="{ row }">
                <div class="slot-index">
                  <strong>{{ row.slot }}</strong>
                  <span>本机 {{ row.local_index || '--' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="112">
              <template #default="{ row }">
                <el-tag :type="row.enabled ? (row.hasConflict ? 'danger' : 'success') : 'info'" effect="light">
                  {{ row.enabled ? (row.hasConflict ? '冲突' : '启用') : '已解绑' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="IP 订单" width="128">
              <template #default="{ row }">
                <span class="mono">{{ row.order_id || '--' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="设备 / 云机" min-width="230">
              <template #default="{ row }">
                <div class="stack-cell">
                  <strong>{{ row.device_name || row.name || '--' }}</strong>
                  <span>{{ row.device_ip || row.host_ip || '--' }} · API {{ row.api_port || '--' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="端口" width="130">
              <template #default="{ row }">
                <div class="stack-cell compact">
                  <strong>API {{ row.api_port || '--' }}</strong>
                  <span>ADB {{ row.adb_port || '--' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="配置来源" min-width="240">
              <template #default="{ row }">
                <div class="stack-cell">
                  <strong>{{ row.source }}</strong>
                  <span>{{ row.host_api_url || '主设备默认接口' }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="说明" min-width="220">
              <template #default="{ row }">
                <span class="muted-line">{{ row.disabled_reason || row.conflictText || '正常' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" fixed="right" width="230">
              <template #default="{ row }">
                <div class="row-actions">
                  <el-button size="small" type="primary" plain @click.stop="selectRow(row)">编辑</el-button>
                  <el-button
                    v-if="row.enabled"
                    size="small"
                    type="warning"
                    plain
                    :loading="savingSlot === row.slot"
                    @click.stop="disableSlot(row)"
                  >
                    解绑
                  </el-button>
                  <el-button
                    v-else
                    size="small"
                    type="success"
                    plain
                    :loading="savingSlot === row.slot"
                    @click.stop="enableSlot(row)"
                  >
                    启用
                  </el-button>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </el-card>
      </div>

      <aside class="slot-workbench__side">
        <el-card class="panel-card slot-editor-card">
          <template #header>
            <div class="toolbar-row compact">
              <div>
                <div class="section-title">绑定编辑</div>
                <div class="section-subtitle">选中表格任意坑位后修改。</div>
              </div>
              <el-tag v-if="selectedRow" :type="selectedRow.enabled ? 'success' : 'info'">
                坑位 {{ selectedRow.slot }}
              </el-tag>
            </div>
          </template>

          <el-empty v-if="!selectedRow" description="请选择一个坑位" :image-size="74" />
          <el-form v-else label-position="top" class="slot-form">
            <el-form-item label="启用状态">
              <el-switch
                v-model="editForm.enabled"
                active-text="启用"
                inactive-text="解绑"
                inline-prompt
              />
            </el-form-item>
            <div class="form-grid">
              <el-form-item label="IP 订单号">
                <el-input-number v-model="editForm.order_id" :min="0" :controls="false" class="full-input" />
              </el-form-item>
              <el-form-item label="本机坑位">
                <el-input-number v-model="editForm.local_index" :min="1" :controls="false" class="full-input" />
              </el-form-item>
            </div>
            <el-form-item label="云机名称">
              <el-input v-model="editForm.device_name" />
            </el-form-item>
            <div class="form-grid">
              <el-form-item label="设备 IP">
                <el-input v-model="editForm.device_ip" />
              </el-form-item>
              <el-form-item label="Host API">
                <el-input v-model="editForm.host_api_url" placeholder="http://设备IP:8000" />
              </el-form-item>
            </div>
            <div class="form-grid">
              <el-form-item label="API 端口">
                <el-input-number v-model="editForm.api_port" :min="1" :controls="false" class="full-input" />
              </el-form-item>
              <el-form-item label="ADB 端口">
                <el-input-number v-model="editForm.adb_port" :min="1" :controls="false" class="full-input" />
              </el-form-item>
            </div>
            <el-form-item label="解绑原因">
              <el-input
                v-model="editForm.disabled_reason"
                type="textarea"
                :rows="2"
                placeholder="解绑或临时占用说明"
              />
            </el-form-item>
            <div class="slot-editor-actions">
              <el-button @click="resetEditForm">恢复</el-button>
              <el-button type="primary" :loading="savingSlot === selectedRow.slot" @click="saveSelectedSlot">
                保存并全局生效
              </el-button>
            </div>
          </el-form>
        </el-card>

        <el-card class="panel-card discovery-card">
          <template #header>
            <div class="toolbar-row compact">
              <div>
                <div class="section-title">发现新设备</div>
                <div class="section-subtitle">输入主机后扫描可用坑位。</div>
              </div>
              <el-button :loading="discovering" @click="discoverSlots">扫描</el-button>
            </div>
          </template>

          <el-input
            v-model="discoverHosts"
            placeholder="可选：192.168.2.106,192.168.2.156"
            clearable
          />

          <div v-if="discoverResult" class="discovery-summary">
            <el-tag type="info">主机 {{ discoverResult.hosts?.length || 0 }}</el-tag>
            <el-tag type="success">建议 {{ discoverSuggestions.length }}</el-tag>
            <el-tag :type="discoverValidationOk ? 'success' : 'danger'">
              {{ discoverValidationOk ? '预检通过' : '预检需处理' }}
            </el-tag>
          </div>

          <el-table
            v-if="discoverSuggestions.length"
            :data="discoverSuggestions"
            row-key="slot"
            max-height="280"
            class="discovery-table"
            @selection-change="handleDiscoverSelection"
          >
            <el-table-column type="selection" width="42" />
            <el-table-column label="坑位" width="70" prop="slot" />
            <el-table-column label="设备" min-width="150">
              <template #default="{ row }">
                <div class="stack-cell compact">
                  <strong>{{ row.device_name }}</strong>
                  <span>{{ row.device_ip }} · 本机 {{ row.local_index }}</span>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="订单" width="140">
              <template #default="{ row }">
                <el-input-number v-model="row.order_id" :min="0" :controls="false" class="full-input" />
              </template>
            </el-table-column>
          </el-table>

          <div v-if="previewResult" class="preview-box">
            <strong>{{ previewResult.file_name || '待生成配置' }}</strong>
            <span>{{ previewResult.validation?.ok ? '预览通过，可以创建。' : firstPreviewError }}</span>
          </div>

          <div class="slot-editor-actions">
            <el-button :disabled="!discoverSuggestions.length" :loading="previewing" @click="previewDeviceConfig">
              预览配置
            </el-button>
            <el-button
              type="primary"
              :disabled="!discoverSuggestions.length"
              :loading="creatingConfig"
              @click="createDeviceConfig"
            >
              创建配置
            </el-button>
          </div>
        </el-card>
      </aside>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import axios from 'axios'
import { ElMessage, ElMessageBox } from 'element-plus'
import { CircleCheck, Refresh, Search } from '@element-plus/icons-vue'
import { normalizeApiErrorMessage } from '../data/controlCenter'

const configs = ref([])
const slots = ref([])
const validation = ref({ ok: true, errors: [], warnings: [] })
const loading = ref(false)
const validating = ref(false)
const savingSlot = ref(null)
const loadError = ref('')
const selectedRow = ref(null)

const filters = reactive({
  keyword: '',
  status: 'all',
  host: '',
  source: ''
})

const editForm = reactive({
  enabled: true,
  order_id: 0,
  local_index: 1,
  device_name: '',
  device_ip: '',
  host_api_url: '',
  api_port: 30001,
  adb_port: 30000,
  disabled_reason: ''
})

const discoverHosts = ref('')
const discovering = ref(false)
const previewing = ref(false)
const creatingConfig = ref(false)
const discoverResult = ref(null)
const discoverSelectedRows = ref([])
const previewResult = ref(null)

const toInt = (value, fallback = 0) => {
  const parsed = Number.parseInt(value, 10)
  return Number.isFinite(parsed) ? parsed : fallback
}

const normalizeText = (value) => String(value ?? '').trim()

const bindingEnabled = (binding = {}) => binding.enabled !== false && binding.disabled !== true

const expectedPorts = (localIndex) => {
  const base = 30000 + ((Math.max(toInt(localIndex, 1), 1) - 1) * 100)
  return { adb: base, api: base + 1 }
}

const normalizeBinding = (binding = {}, config = {}) => {
  const slot = toInt(binding.slot, 0)
  let localIndex = toInt(binding.local_index || binding.index_num, 0)
  if (!localIndex && toInt(binding.api_port, 0) >= 30001) {
    localIndex = Math.floor((toInt(binding.api_port, 0) - 30001) / 100) + 1
  }
  if (!localIndex && slot > 0) {
    localIndex = ((slot - 1) % 7) + 1
  }
  const ports = expectedPorts(localIndex || 1)
  const deviceIp = normalizeText(binding.device_ip || binding.host_ip)
  const hostApiUrl = normalizeText(binding.host_api_url || config.host_api_url)
  return {
    row_key: `${config.file_name || 'unknown'}:${slot}:${binding.device_name || binding.name || ''}`,
    source: config.file_name || '',
    slot,
    local_index: localIndex || 1,
    name: normalizeText(binding.name || `slot-${slot}`),
    device_name: normalizeText(binding.device_name || binding.name),
    device_ip: deviceIp,
    host_ip: deviceIp,
    host_api_url: hostApiUrl,
    api_port: toInt(binding.api_port, ports.api),
    adb_port: toInt(binding.adb_port, ports.adb),
    order_id: toInt(binding.order_id, 0),
    api_version: normalizeText(binding.api_version || 'v3'),
    ensure_running: binding.ensure_running !== false,
    enabled: bindingEnabled(binding),
    disabled_reason: normalizeText(binding.disabled_reason)
  }
}

const allRows = computed(() => {
  const rows = []
  configs.value.forEach((config) => {
    ;(config.slot_bindings || []).forEach((binding) => {
      rows.push(normalizeBinding(binding, config))
    })
  })

  const activeOrders = new Map()
  rows.filter((row) => row.enabled && row.order_id > 0).forEach((row) => {
    const list = activeOrders.get(row.order_id) || []
    list.push(row)
    activeOrders.set(row.order_id, list)
  })

  return rows
    .map((row) => {
      const peers = activeOrders.get(row.order_id) || []
      const hasConflict = row.enabled && row.order_id > 0 && peers.length > 1
      return {
        ...row,
        hasConflict,
        conflictText: hasConflict
          ? `订单 ${row.order_id} 同时绑定坑位 ${peers.map((item) => item.slot).join('、')}`
          : ''
      }
    })
    .sort((a, b) => a.slot - b.slot || a.source.localeCompare(b.source))
})

const activeRows = computed(() => allRows.value.filter((row) => row.enabled))
const disabledRows = computed(() => allRows.value.filter((row) => !row.enabled))
const conflictRows = computed(() => allRows.value.filter((row) => row.hasConflict))
const activeOrderCount = computed(() => new Set(activeRows.value.map((row) => row.order_id).filter(Boolean)).size)
const validationOk = computed(() => Boolean(validation.value?.ok) && conflictRows.value.length === 0)
const validationMessages = computed(() => [
  ...(validation.value?.errors || []),
  ...(validation.value?.warnings || []),
  ...conflictRows.value.map((row) => row.conflictText)
].filter(Boolean))

const hostOptions = computed(() => [...new Set(allRows.value.map((row) => row.device_ip).filter(Boolean))])
const sourceOptions = computed(() => configs.value.map((item) => item.file_name).filter(Boolean))

const filteredRows = computed(() => {
  const keyword = normalizeText(filters.keyword).toLowerCase()
  return allRows.value.filter((row) => {
    const matchesKeyword = keyword
      ? [
          row.slot,
          row.local_index,
          row.order_id,
          row.device_name,
          row.device_ip,
          row.api_port,
          row.adb_port,
          row.source,
          row.disabled_reason
        ].some((field) => String(field ?? '').toLowerCase().includes(keyword))
      : true
    const matchesStatus = filters.status === 'enabled'
      ? row.enabled
      : filters.status === 'disabled'
        ? !row.enabled
        : filters.status === 'conflict'
          ? row.hasConflict
          : true
    const matchesHost = filters.host ? row.device_ip === filters.host : true
    const matchesSource = filters.source ? row.source === filters.source : true
    return matchesKeyword && matchesStatus && matchesHost && matchesSource
  })
})

const discoverSuggestions = computed(() => {
  const suggestions = discoverResult.value?.suggestions
  return Array.isArray(suggestions) ? suggestions : []
})

const discoverValidationOk = computed(() => Boolean(discoverResult.value?.validation?.ok))
const firstPreviewError = computed(() => {
  const errors = previewResult.value?.validation?.errors || []
  return errors[0] || '预览未通过，请检查订单和端口。'
})

const loadSlotConfigs = async () => {
  loading.value = true
  loadError.value = ''
  try {
    const response = await axios.get('/api/v1/slot-configs/')
    const data = response.data?.data || {}
    configs.value = Array.isArray(data.configs) ? data.configs : []
    slots.value = Array.isArray(data.slots) ? data.slots : []
    validation.value = data.validation || { ok: true, errors: [], warnings: [] }
    if (selectedRow.value) {
      const nextSelected = allRows.value.find((row) => row.slot === selectedRow.value.slot)
      if (nextSelected) {
        selectRow(nextSelected)
      }
    }
  } catch (error) {
    loadError.value = normalizeApiErrorMessage(error, '加载设备坑位失败')
    ElMessage.error(loadError.value)
  } finally {
    loading.value = false
  }
}

const validateCurrentRows = async () => {
  validating.value = true
  try {
    const payload = { slot_bindings: activeRows.value }
    const response = await axios.post('/api/v1/slot-configs/validate', payload)
    validation.value = response.data?.data || validation.value
    if (validationOk.value) {
      ElMessage.success('坑位绑定校验通过')
    } else {
      ElMessage.warning(validationMessages.value[0] || '坑位绑定存在风险')
    }
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '校验设备坑位失败'))
  } finally {
    validating.value = false
  }
}

const fillEditForm = (row) => {
  editForm.enabled = Boolean(row.enabled)
  editForm.order_id = toInt(row.order_id, 0)
  editForm.local_index = toInt(row.local_index, 1)
  editForm.device_name = row.device_name || ''
  editForm.device_ip = row.device_ip || ''
  editForm.host_api_url = row.host_api_url || ''
  editForm.api_port = toInt(row.api_port, expectedPorts(editForm.local_index).api)
  editForm.adb_port = toInt(row.adb_port, expectedPorts(editForm.local_index).adb)
  editForm.disabled_reason = row.disabled_reason || ''
}

const selectRow = (row) => {
  if (!row) return
  selectedRow.value = row
  fillEditForm(row)
}

const resetEditForm = () => {
  if (selectedRow.value) {
    fillEditForm(selectedRow.value)
  }
}

const buildPatch = () => ({
  enabled: Boolean(editForm.enabled),
  order_id: toInt(editForm.order_id, 0),
  local_index: toInt(editForm.local_index, 1),
  device_name: normalizeText(editForm.device_name),
  device_ip: normalizeText(editForm.device_ip),
  host_ip: normalizeText(editForm.device_ip),
  host_api_url: normalizeText(editForm.host_api_url),
  api_port: toInt(editForm.api_port, 0),
  adb_port: toInt(editForm.adb_port, 0),
  api_version: 'v3',
  ensure_running: true,
  disabled_reason: normalizeText(editForm.disabled_reason)
})

const saveSelectedSlot = async () => {
  if (!selectedRow.value) return
  savingSlot.value = selectedRow.value.slot
  try {
    const response = await axios.put(`/api/v1/slot-configs/slots/${selectedRow.value.slot}`, buildPatch())
    const released = response.data?.data?.released_bindings || []
    await loadSlotConfigs()
    ElMessage.success(released.length ? `已保存，并自动解绑 ${released.length} 个原坑位` : '坑位绑定已保存')
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '保存坑位绑定失败'))
  } finally {
    savingSlot.value = null
  }
}

const disableSlot = async (row) => {
  savingSlot.value = row.slot
  try {
    await axios.put(`/api/v1/slot-configs/slots/${row.slot}`, {
      enabled: false,
      disabled_reason: row.disabled_reason || '手动解绑，暂不参与注册和养号'
    })
    await loadSlotConfigs()
    ElMessage.success(`坑位 ${row.slot} 已解绑`)
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '解绑坑位失败'))
  } finally {
    savingSlot.value = null
  }
}

const enableSlot = async (row) => {
  try {
    await ElMessageBox.confirm(
      `启用坑位 ${row.slot} 后，如果订单 ${row.order_id || ''} 已在其它坑位使用，原坑位会自动解绑。继续？`,
      '启用坑位',
      { type: 'warning' }
    )
  } catch {
    return
  }
  savingSlot.value = row.slot
  try {
    await axios.put(`/api/v1/slot-configs/slots/${row.slot}`, {
      enabled: true,
      disabled: false,
      disabled_reason: ''
    })
    await loadSlotConfigs()
    ElMessage.success(`坑位 ${row.slot} 已启用`)
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '启用坑位失败'))
  } finally {
    savingSlot.value = null
  }
}

const discoverSlots = async () => {
  discovering.value = true
  previewResult.value = null
  try {
    const response = await axios.get('/api/v1/slot-configs/discover', {
      params: { hosts: discoverHosts.value || undefined }
    })
    discoverResult.value = response.data?.data || null
    discoverSelectedRows.value = []
    if (!discoverSuggestions.value.length) {
      ElMessage.warning('没有发现新的未配置坑位')
    } else {
      ElMessage.success(`发现 ${discoverSuggestions.value.length} 个建议坑位`)
    }
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '发现设备坑位失败'))
  } finally {
    discovering.value = false
  }
}

const handleDiscoverSelection = (rows) => {
  discoverSelectedRows.value = rows || []
}

const selectedSuggestions = () => {
  const rows = discoverSelectedRows.value.length ? discoverSelectedRows.value : discoverSuggestions.value
  return rows.map((row) => ({
    slot: toInt(row.slot, 0),
    local_index: toInt(row.local_index, 1),
    name: row.name,
    device_name: row.device_name,
    device_ip: row.device_ip || row.host_ip,
    host_ip: row.device_ip || row.host_ip,
    host_api_url: row.host_api_url,
    api_port: toInt(row.api_port, expectedPorts(row.local_index).api),
    adb_port: toInt(row.adb_port, expectedPorts(row.local_index).adb),
    order_id: toInt(row.order_id, 0),
    api_version: row.api_version || 'v3',
    ensure_running: row.ensure_running !== false,
    enabled: true
  }))
}

const previewDeviceConfig = async () => {
  const slot_bindings = selectedSuggestions()
  if (!slot_bindings.length) {
    ElMessage.warning('请先扫描或选择建议坑位')
    return
  }
  previewing.value = true
  try {
    const response = await axios.post('/api/v1/slot-configs/device/preview', { slot_bindings })
    previewResult.value = response.data?.data || null
    if (previewResult.value?.validation?.ok) {
      ElMessage.success('配置预览通过')
    } else {
      ElMessage.warning(firstPreviewError.value)
    }
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '预览设备配置失败'))
  } finally {
    previewing.value = false
  }
}

const createDeviceConfig = async () => {
  const slot_bindings = selectedSuggestions()
  if (!slot_bindings.length) {
    ElMessage.warning('请先扫描或选择建议坑位')
    return
  }
  creatingConfig.value = true
  try {
    const response = await axios.post('/api/v1/slot-configs/device', { slot_bindings })
    const fileName = response.data?.data?.file_name || '新配置'
    ElMessage.success(`${fileName} 已创建`)
    discoverResult.value = null
    previewResult.value = null
    await loadSlotConfigs()
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '创建设备配置失败'))
  } finally {
    creatingConfig.value = false
  }
}

watch(() => editForm.local_index, (value) => {
  const ports = expectedPorts(value)
  editForm.api_port = ports.api
  editForm.adb_port = ports.adb
})

onMounted(loadSlotConfigs)
</script>

<style scoped>
.device-slots-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.slot-command {
  display: grid;
  grid-template-columns: minmax(280px, 0.9fr) minmax(420px, 1.1fr);
  gap: 18px;
  align-items: stretch;
  padding: 24px;
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 14px;
  background:
    linear-gradient(135deg, rgba(255, 255, 255, 0.96), rgba(245, 248, 252, 0.92)),
    radial-gradient(circle at 90% 10%, rgba(20, 184, 166, 0.18), transparent 32%);
}

.slot-command__main {
  display: flex;
  flex-direction: column;
  justify-content: center;
  min-width: 0;
}

.slot-stat-grid {
  align-self: stretch;
}

.slot-alert {
  border-radius: 10px;
}

.slot-workbench {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(360px, 420px);
  gap: 18px;
  align-items: start;
}

.slot-workbench__main,
.slot-workbench__side {
  min-width: 0;
}

.slot-workbench__side {
  display: flex;
  flex-direction: column;
  gap: 18px;
  position: sticky;
  top: 18px;
}

.slot-table-panel,
.slot-editor-card,
.discovery-card {
  border-radius: 12px;
}

.slot-filters {
  display: grid;
  grid-template-columns: minmax(260px, 1fr) 130px 150px minmax(200px, 260px);
  gap: 12px;
  margin-bottom: 14px;
}

.filter-search,
.filter-item,
.filter-source {
  width: 100%;
}

.slot-table :deep(.el-table__cell) {
  vertical-align: top;
}

.slot-index {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.slot-index strong {
  font-size: 18px;
  color: #0f172a;
}

.slot-index span,
.stack-cell span,
.muted-line {
  color: #64748b;
  font-size: 12px;
  line-height: 1.5;
}

.stack-cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.stack-cell strong {
  color: #0f172a;
  font-size: 13px;
  line-height: 1.45;
  word-break: break-word;
}

.stack-cell.compact strong,
.stack-cell.compact span {
  font-size: 12px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  color: #0f172a;
}

.row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.row-actions .el-button + .el-button,
.slot-editor-actions .el-button + .el-button {
  margin-left: 0;
}

.toolbar-row.compact {
  gap: 10px;
}

.slot-form {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.form-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;
}

.full-input {
  width: 100%;
}

.slot-editor-actions {
  display: flex;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 6px;
}

.discovery-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 12px 0;
}

.discovery-table {
  margin-top: 12px;
}

.preview-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 12px;
  padding: 12px;
  border: 1px solid rgba(20, 184, 166, 0.22);
  border-radius: 10px;
  background: rgba(240, 253, 250, 0.7);
}

.preview-box strong {
  color: #0f172a;
}

.preview-box span {
  color: #475569;
  font-size: 12px;
}

@media (max-width: 1180px) {
  .slot-command,
  .slot-workbench {
    grid-template-columns: 1fr;
  }

  .slot-workbench__side {
    position: static;
  }
}

@media (max-width: 760px) {
  .slot-command {
    padding: 18px;
  }

  .slot-filters,
  .form-grid {
    grid-template-columns: 1fr;
  }
}
</style>

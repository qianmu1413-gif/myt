<template>
  <div class="page-shell resource-page device-manage-page">
    <section class="workspace-deck">
      <div class="workspace-main">
        <div class="workspace-kicker">设备资源</div>
        <h2 class="workspace-title">先看资源，再同步与接管。</h2>
        <p class="workspace-note">
          筛选、同步、导出和投屏集中处理。
        </p>
        <div class="workspace-chip-row">
          <span class="workspace-chip" :class="dataSource === 'api' ? 'workspace-chip--success' : 'workspace-chip--danger'">
            {{ dataSource === 'api' ? '设备接口在线' : '设备接口异常，保留当前数据' }}
          </span>
          <span class="workspace-chip">{{ showOfficialPool ? '展示全部设备' : '只看纳管设备' }}</span>
          <span class="workspace-chip">已选 {{ selectedRows.length }} 台</span>
        </div>
      </div>

      <div class="workspace-stat-grid">
        <article class="workspace-stat">
          <span>设备总量</span>
          <strong>{{ devices.length }}</strong>
          <small>当前云机数量</small>
        </article>
        <article class="workspace-stat">
          <span>在线 / 忙碌</span>
          <strong>{{ onlineCount }}</strong>
          <small>忙碌设备 {{ busyCount }} 台</small>
        </article>
        <article class="workspace-stat">
          <span>异常设备</span>
          <strong>{{ abnormalCount }}</strong>
          <small>优先处理离线与报错</small>
        </article>
        <article class="workspace-stat">
          <span>已选设备</span>
          <strong>{{ selectedRows.length }}</strong>
          <small>可导出或投屏</small>
        </article>
      </div>
    </section>

    <el-card class="panel-card">
      <template #header>
        <div class="toolbar-row">
          <div>
            <div class="section-title">云机列表</div>
            <div class="section-subtitle">
              筛选、同步和接管都在这里处理。
            </div>
          </div>
          <div class="toolbar-actions">
            <el-tag class="data-source-tag" :type="dataSource === 'api' ? 'success' : 'danger'">
              {{ dataSource === 'api' ? '真实数据' : '设备接口异常' }}
            </el-tag>
            <el-switch
              v-model="showOfficialPool"
              inline-prompt
              active-text="全部"
              inactive-text="纳管"
              @change="loadDevices"
            />
            <el-button :loading="syncingOfficial" @click="handleSyncOfficial">
              同步官方池
            </el-button>
            <el-button type="primary" @click="handleAdd">
              <el-icon><Plus /></el-icon>
              添加设备
            </el-button>
          </div>
        </div>
      </template>

      <el-alert
        v-if="loadErrorText"
        :title="loadErrorText"
        type="error"
        :closable="false"
        show-icon
        class="page-alert"
      />

      <div class="filters">
        <el-input
          v-model="searchKeyword"
          placeholder="搜索设备、账号或地址"
          clearable
          class="filter-item filter-search"
        />
        <el-select v-model="statusFilter" clearable placeholder="设备状态" class="filter-item">
          <el-option label="在线" value="online" />
          <el-option label="忙碌" value="busy" />
          <el-option label="离线" value="offline" />
          <el-option label="异常" value="error" />
        </el-select>
        <el-select v-model="groupFilter" clearable placeholder="设备分组" class="filter-item">
          <el-option
            v-for="group in groupOptions"
            :key="group"
            :label="group"
            :value="group"
          />
        </el-select>
        <el-select v-model="versionFilter" clearable placeholder="接口版本" class="filter-item">
          <el-option label="V2" value="v2" />
          <el-option label="V3" value="v3" />
        </el-select>
        <div class="toolbar-actions">
          <el-button @click="loadDevices">
            <el-icon><Refresh /></el-icon>
            刷新
          </el-button>
            <el-button @click="handleExport">
              <el-icon><Download /></el-icon>
              导出列表
            </el-button>
          <el-button type="success" plain :disabled="selectedRows.length === 0" :loading="xhsBackupSubmittingKey === 'batch'" @click="handleBatchXhsBackup">
            批量备份
          </el-button>
          <el-button type="primary" plain :disabled="selectedRows.length === 0" @click="openBatchProfileDialog">
            批量改资料
          </el-button>
          <el-button type="primary" plain :disabled="selectedRows.length === 0" @click="goStreaming">
            进入投屏墙
          </el-button>
        </div>
      </div>

      <el-table
        ref="deviceTableRef"
        v-loading="loading"
        :data="pagedDevices"
        :row-key="deviceRowKey"
        @selection-change="handleSelectionChange"
        class="device-table"
      >
        <template #empty>
          <div class="table-empty-state">
            <el-empty :description="deviceEmptyText" :image-size="82" />
          </div>
        </template>
        <el-table-column type="selection" width="52" />
        <el-table-column label="云机信息" min-width="220">
          <template #default="{ row }">
            <div class="main-cell">
              <div class="main-name">
                <span>{{ formatBusinessDisplayNameOrFallback(row.device_name, '未命名云机') }}</span>
                <el-tag
                  v-if="row.dedicated_xhs_cloud?.isDedicated"
                  size="small"
                  type="warning"
                  effect="plain"
                  style="margin-left: 8px;"
                >
                  {{ row.dedicated_xhs_cloud.label }}
                </el-tag>
              </div>
              <div class="main-meta">{{ row.device_id }}</div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="getDeviceStatusMeta(row.status).type">
              {{ getDeviceStatusMeta(row.status).label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="版本 / 模式" width="150">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ (row.api_version || 'v2').toUpperCase() }}</strong>
              <span>{{ row.api_version === 'v3' ? (row.v3_bridged_mode ? '桥接' : '非桥接') : '标准' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="ip_address" label="IP" min-width="130" />
        <el-table-column label="代理地址" min-width="150">
          <template #default="{ row }">
            {{ row.proxy_ip || '--' }}
          </template>
        </el-table-column>
        <el-table-column prop="proxy_region" label="地区" min-width="120" />
        <el-table-column prop="sim_phone" label="接码手机号" min-width="132" />
        <el-table-column label="当前账号" min-width="180">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ formatBusinessDisplayNameOrFallback(row.current_account_name || row.current_account_uid || '', '未绑定账号') }}</strong>
              <span>{{ row.current_account_uid || '未绑定' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="当前任务" min-width="180">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ row.current_task_name || '--' }}</strong>
              <span>{{ row.current_task_status || '暂无任务状态' }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="group_name" label="分组" min-width="120" />
        <el-table-column label="最后心跳" width="120">
          <template #default="{ row }">
            {{ formatDateTime(row.last_heartbeat) }}
          </template>
        </el-table-column>
        <el-table-column label="操作" fixed="right" width="450">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button size="small" @click="openDetail(row)">详情</el-button>
              <el-button size="small" type="success" plain :loading="xhsBackupSubmittingKey === `single:${row.device_name}`" @click="handleSingleXhsBackup(row)">备份</el-button>
              <el-button size="small" type="primary" plain @click="openProfileDialog(row)">改资料</el-button>
              <el-button
                size="small"
                :loading="testingDeviceId === row.id"
                @click="handleTestConnection(row)"
              >
                测试
              </el-button>
              <el-button size="small" @click="handleEdit(row)">编辑</el-button>
              <el-button size="small" type="danger" @click="handleDelete(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="table-pagination">
        <el-pagination
          v-model:current-page="deviceCurrentPage"
          v-model:page-size="devicePageSize"
          background
          :total="deviceTotal"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
        />
      </div>
    </el-card>

    <el-dialog
      v-model="dialogVisible"
      :title="isEditMode ? '编辑设备' : '添加设备'"
      width="560px"
      destroy-on-close
    >
      <el-form label-width="100px">
        <el-form-item label="设备名称">
          <el-input v-model="form.device_name" placeholder="例如：小红书-01" />
        </el-form-item>
        <el-form-item label="设备编号">
          <el-input
            v-model="form.device_id"
            :disabled="isEditMode"
            placeholder="系统内唯一设备 ID"
          />
        </el-form-item>
        <el-form-item label="接口版本">
          <el-radio-group v-model="form.api_version">
            <el-radio-button value="v2">二代接口</el-radio-button>
            <el-radio-button value="v3">三代接口</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="form.api_version === 'v3'" label="三代模式">
          <el-switch
            v-model="form.v3_bridged_mode"
            active-text="桥接模式"
            inactive-text="非桥接模式"
          />
        </el-form-item>
        <el-form-item label="IP地址">
          <el-input v-model="form.ip_address" placeholder="例如：192.168.99.108" />
        </el-form-item>
        <el-form-item label="接口端口">
          <el-input-number v-model="form.port" :min="1" :max="65535" controls-position="right" />
          <div class="hint">
            <span v-if="form.api_version === 'v2'">二代接口建议填写安卓端口，例如 10008。</span>
            <span v-else-if="form.v3_bridged_mode">桥接模式通常填写 9082。</span>
            <span v-else>非桥接模式填写实际接口端口。</span>
          </div>
        </el-form-item>
        <el-form-item label="分组">
          <el-input v-model="form.group_name" placeholder="例如：注册组 / 内容组" />
        </el-form-item>
        <el-form-item label="代理地区">
          <el-input v-model="form.proxy_region" placeholder="例如：广东·深圳" />
        </el-form-item>
        <el-form-item label="接码手机号">
          <el-input v-model="form.sim_phone" placeholder="例如：13900000000" />
        </el-form-item>
        <el-form-item label="标签">
          <el-select
            v-model="form.tags"
            multiple
            filterable
            allow-create
            default-first-option
            placeholder="输入后回车创建标签"
            style="width: 100%;"
          />
        </el-form-item>
        <el-form-item label="备注">
          <el-input
            v-model="form.remark"
            type="textarea"
            :rows="3"
            placeholder="记录这台云机的用途、异常或注意事项"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSubmit">
          {{ isEditMode ? '保存修改' : '创建设备' }}
        </el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" size="460px" :title="formatBusinessDisplayNameOrFallback(currentDevice?.device_name || '', '设备详情')">
      <template v-if="currentDevice">
        <div class="detail-stack">
          <el-descriptions :column="1" border>
            <el-descriptions-item label="设备编号">{{ currentDevice.device_id }}</el-descriptions-item>
            <el-descriptions-item label="设备状态">
              <el-tag :type="getDeviceStatusMeta(currentDevice.status).type">
                {{ getDeviceStatusMeta(currentDevice.status).label }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="IP / 端口">
              {{ currentDevice.ip_address }} : {{ currentDevice.port }}
            </el-descriptions-item>
            <el-descriptions-item label="地区">{{ currentDevice.proxy_region || '--' }}</el-descriptions-item>
            <el-descriptions-item label="接码手机号">{{ currentDevice.sim_phone || '--' }}</el-descriptions-item>
            <el-descriptions-item label="绑定账号">
              {{ formatBusinessDisplayNameOrFallback(currentDevice.current_account_name || currentDevice.current_account_uid || '', '--') }} / {{ currentDevice.current_account_uid || '--' }}
            </el-descriptions-item>
            <el-descriptions-item label="当前任务">{{ currentDevice.current_task_name || '--' }}</el-descriptions-item>
            <el-descriptions-item label="任务状态">{{ currentDevice.current_task_status || '--' }}</el-descriptions-item>
            <el-descriptions-item label="分组">{{ currentDevice.group_name || '--' }}</el-descriptions-item>
            <el-descriptions-item label="最后心跳">
              {{ formatDateTime(currentDevice.last_heartbeat, 'YYYY-MM-DD HH:mm:ss') }}
            </el-descriptions-item>
            <el-descriptions-item label="备注">{{ currentDevice.remark || '--' }}</el-descriptions-item>
          </el-descriptions>

          <div>
            <div class="detail-label">标签</div>
            <div class="detail-tags">
              <el-tag v-for="tag in currentDevice.tags || []" :key="tag" effect="plain">
                {{ tag }}
              </el-tag>
            </div>
          </div>
        </div>
      </template>
    </el-drawer>

    <el-dialog
      v-model="profileDialogVisible"
      :title="profileTargetDevice ? `修改资料 · ${formatBusinessDisplayNameOrFallback(profileTargetDevice.device_name || '', '未命名云机')}` : '修改账号资料'"
      width="560px"
      destroy-on-close
    >
      <el-form label-width="100px">
        <el-form-item label="目标设备">
          <div class="stack-cell">
            <strong>{{ formatBusinessDisplayNameOrFallback(profileTargetDevice?.device_name || '', '--') }}</strong>
            <span>{{ profileTargetDevice?.ip_address || '--' }} : {{ profileTargetDevice?.port || '--' }}</span>
          </div>
        </el-form-item>
        <el-form-item label="新昵称">
          <el-input v-model="profileForm.nickname" placeholder="留空则不修改昵称" clearable />
        </el-form-item>
        <el-form-item label="新头像">
          <div class="profile-upload-stack">
            <el-upload
              :auto-upload="false"
              :show-file-list="true"
              :limit="1"
              accept="image/*"
              :on-change="handleProfileAvatarChange"
              :on-remove="handleProfileAvatarRemove"
            >
              <el-button>选择图片</el-button>
            </el-upload>
            <div class="hint">支持 jpg / png / webp。留空则不修改头像。</div>
            <img v-if="profileAvatarPreviewUrl" :src="profileAvatarPreviewUrl" class="profile-avatar-preview" />
          </div>
        </el-form-item>
        <el-form-item v-if="profileResult?.screenshot_url" label="结果截图">
          <a :href="profileResult.screenshot_url" target="_blank" rel="noreferrer" class="result-link">打开最新截图</a>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="closeProfileDialog">取消</el-button>
        <el-button type="primary" :loading="profileSubmitting" @click="handleProfileSubmit">
          执行修改
        </el-button>
      </template>
    </el-dialog>

    <el-dialog
      v-model="batchProfileDialogVisible"
      title="批量修改账号资料"
      width="620px"
      destroy-on-close
    >
      <el-form label-width="110px">
        <el-form-item label="已选设备">
          <div class="stack-cell">
            <strong>{{ selectedRows.length }} 台</strong>
            <span>{{ selectedRows.slice(0, 4).map(item => formatBusinessDisplayNameOrFallback(item.device_name, '未命名云机')).join('、') }}<template v-if="selectedRows.length > 4"> 等</template></span>
          </div>
        </el-form-item>
        <el-form-item label="昵称模式">
          <el-select v-model="batchProfileForm.nicknameMode" style="width: 100%;">
            <el-option label="前缀编号" value="prefix" />
            <el-option label="自定义名单" value="custom_list" />
            <el-option label="自然昵称生成（推荐）" value="fragmented" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="batchProfileForm.nicknameMode === 'prefix'" label="昵称前缀">
          <el-input v-model="batchProfileForm.nicknamePrefix" placeholder="例如：ide，生成 ide01 / ide02 ..." clearable />
        </el-form-item>
        <el-form-item v-if="batchProfileForm.nicknameMode === 'prefix'" label="起始编号">
          <el-input-number v-model="batchProfileForm.nicknameStart" :min="0" :max="999999" controls-position="right" />
        </el-form-item>
        <el-form-item v-if="batchProfileForm.nicknameMode === 'prefix'" label="编号位数">
          <el-input-number v-model="batchProfileForm.nicknameWidth" :min="1" :max="6" controls-position="right" />
        </el-form-item>
        <el-form-item v-if="batchProfileForm.nicknameMode === 'custom_list'" label="昵称名单">
          <el-input
            v-model="batchProfileForm.customNicknames"
            type="textarea"
            :rows="5"
            placeholder="每行一个昵称，数量需不少于已选设备数"
          />
        </el-form-item>
        <template v-if="['style', 'fragmented'].includes(batchProfileForm.nicknameMode)">
          <el-form-item label="性别">
            <el-radio-group v-model="batchProfileForm.gender">
              <el-radio-button value="female">女</el-radio-button>
              <el-radio-button value="male">男</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="年龄段">
            <el-select v-model="batchProfileForm.ageRange" style="width: 100%;">
              <el-option label="22-25" value="22-25" />
              <el-option label="25-28" value="25-28" />
              <el-option label="30-35" value="30-35" />
            </el-select>
          </el-form-item>
          <el-form-item label="关键词">
            <el-input
              v-model="batchProfileForm.keywordText"
              placeholder="可选，例如：咖啡,穿搭,家居；用于增强风格差异"
              clearable
            />
          </el-form-item>
        </template>
        <el-form-item label="头像来源">
          <el-select v-model="batchProfileForm.avatarMode" style="width: 100%;">
            <el-option label="统一上传头像" value="upload" />
            <el-option label="按年龄段/性别自动找图（推荐）" value="auto" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="batchProfileForm.avatarMode === 'upload'" label="统一头像">
          <div class="profile-upload-stack">
            <el-upload
              :auto-upload="false"
              :show-file-list="true"
              :limit="1"
              accept="image/*"
              :on-change="handleBatchAvatarChange"
              :on-remove="handleBatchAvatarRemove"
            >
              <el-button>选择图片</el-button>
            </el-upload>
            <div class="hint">这张图会应用到所有已选设备。</div>
            <img v-if="batchAvatarPreviewUrl" :src="batchAvatarPreviewUrl" class="profile-avatar-preview" />
          </div>
        </el-form-item>
        <el-form-item v-else label="自动找图">
          <div class="stack-cell">
            <strong>{{ batchProfileForm.gender === 'male' ? '男' : '女' }} · {{ batchProfileForm.ageRange }}</strong>
            <span>系统会按年龄段和性别自动找头像，同一批次尽量不重复、不相似。</span>
          </div>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="closeBatchProfileDialog">取消</el-button>
        <el-button type="primary" :loading="batchProfileSubmitting" @click="handleBatchProfileSubmit">
          开始批量修改
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'
import { Download, Plus, Refresh } from '@element-plus/icons-vue'
import { usePagination } from '../composables/usePagination'
import {
  assignDeviceProxy,
  batchUpdateDeviceXhsProfile,
  emitAccountsRefreshEvent,
  fetchDeviceInventory,
  createXhsAppBackupJob,
  formatBusinessDisplayNameOrFallback,
  formatDateTime,
  getDeviceStatusMeta,
  recognizeDeviceInstances,
  syncOfficialDeviceInventory,
  updateDeviceXhsProfile
} from '../data/controlCenter'

const router = useRouter()
const deviceTableRef = ref(null)
const deviceRecords = ref([])
const loading = ref(false)
const saving = ref(false)
const dialogVisible = ref(false)
const detailVisible = ref(false)
const currentDevice = ref(null)
const isEditMode = ref(false)
const editingDeviceId = ref(null)
const testingDeviceId = ref(null)
const assigningProxyId = ref(null)
const dataSource = ref('api')
const loadErrorText = ref('')
const syncingOfficial = ref(false)
const xhsBackupSubmittingKey = ref('')
const profileDialogVisible = ref(false)
const profileSubmitting = ref(false)
const profileTargetDevice = ref(null)
const profileAvatarPreviewUrl = ref('')
const profileResult = ref(null)
const batchProfileDialogVisible = ref(false)
const batchProfileSubmitting = ref(false)
const batchAvatarPreviewUrl = ref('')
const showOfficialPool = ref(true)
const selectedRows = ref([])
const searchKeyword = ref('')
const statusFilter = ref('')
const groupFilter = ref('')
const versionFilter = ref('')

const createDefaultForm = () => ({
  device_id: '',
  device_name: '',
  ip_address: '',
  port: 10008,
  api_version: 'v2',
  v3_bridged_mode: false,
  group_name: '',
  proxy_ip: '',
  proxy_region: '',
  sim_phone: '',
  remark: '',
  tags: []
})

const form = reactive(createDefaultForm())
const profileForm = reactive({
  nickname: '',
  avatarFile: null
})
const batchProfileForm = reactive({
  nicknameMode: 'fragmented',
  nicknamePrefix: '',
  nicknameStart: 1,
  nicknameWidth: 2,
  customNicknames: '',
  gender: 'female',
  ageRange: '25-28',
  keywordText: '',
  avatarMode: 'auto',
  avatarFile: null
})

const devices = computed(() => {
  if (!showOfficialPool.value) {
    return deviceRecords.value
  }
  return recognizeDeviceInstances(deviceRecords.value)
})

const onlineCount = computed(() => devices.value.filter((item) => item.status === 'online').length)
const busyCount = computed(() => devices.value.filter((item) => item.status === 'busy').length)
const abnormalCount = computed(() => devices.value.filter((item) => ['offline', 'error'].includes(item.status)).length)

const groupOptions = computed(() => {
  return [...new Set(devices.value.map((item) => item.group_name).filter(Boolean))]
})

const filteredDevices = computed(() => {
  return devices.value.filter((item) => {
    const keyword = searchKeyword.value.trim().toLowerCase()
    const matchesKeyword = keyword
        ? [
          item.device_name,
          item.device_id,
          item.ip_address,
          item.proxy_ip,
          item.current_account_name,
          item.current_account_uid
        ].some((field) => String(field || '').toLowerCase().includes(keyword))
      : true

    const matchesStatus = statusFilter.value ? item.status === statusFilter.value : true
    const matchesGroup = groupFilter.value ? item.group_name === groupFilter.value : true
    const matchesVersion = versionFilter.value ? item.api_version === versionFilter.value : true

    return matchesKeyword && matchesStatus && matchesGroup && matchesVersion
  })
})
const {
  currentPage: deviceCurrentPage,
  pageSize: devicePageSize,
  total: deviceTotal,
  pagedItems: pagedDevices,
  resetPage: resetDevicePage
} = usePagination(filteredDevices, { initialPageSize: 20, pageSizeOptions: [20, 50, 100] })

const deviceEmptyText = computed(() => {
  if (searchKeyword.value || statusFilter.value || groupFilter.value || versionFilter.value) {
    return '没有匹配条件的设备'
  }
  return loading.value ? '正在加载设备列表' : '当前没有设备资产'
})

const resetForm = () => {
  Object.assign(form, createDefaultForm())
}

const resetProfileForm = () => {
  profileForm.nickname = ''
  profileForm.avatarFile = null
  profileResult.value = null
  if (profileAvatarPreviewUrl.value) {
    URL.revokeObjectURL(profileAvatarPreviewUrl.value)
    profileAvatarPreviewUrl.value = ''
  }
}

const resetBatchProfileForm = () => {
  batchProfileForm.nicknameMode = 'fragmented'
  batchProfileForm.nicknamePrefix = ''
  batchProfileForm.nicknameStart = 1
  batchProfileForm.nicknameWidth = 2
  batchProfileForm.customNicknames = ''
  batchProfileForm.gender = 'female'
  batchProfileForm.ageRange = '25-28'
  batchProfileForm.keywordText = ''
  batchProfileForm.avatarMode = 'auto'
  batchProfileForm.avatarFile = null
  if (batchAvatarPreviewUrl.value) {
    URL.revokeObjectURL(batchAvatarPreviewUrl.value)
    batchAvatarPreviewUrl.value = ''
  }
}

const loadDevices = async () => {
  loading.value = true
  try {
    const result = await fetchDeviceInventory({
      managedOnly: !showOfficialPool.value,
      syncOfficial: false
    })
    deviceRecords.value = result.items
    dataSource.value = result.source
    loadErrorText.value = result.source === 'error' ? (result.message || '设备接口异常，当前列表可能不完整') : ''
    selectedRows.value = []
    deviceTableRef.value?.clearSelection?.()
  } finally {
    loading.value = false
  }
}

const deviceRowKey = (row) => row.managed_id || row.runtime_id || row.id || row.device_id

const handleSelectionChange = (rows) => {
  selectedRows.value = rows
}

const handleAdd = () => {
  resetForm()
  isEditMode.value = false
  editingDeviceId.value = null
  dialogVisible.value = true
}

const handleEdit = (row) => {
  resetForm()
  Object.assign(form, {
    device_id: row.device_id,
    device_name: row.device_name,
    ip_address: row.ip_address,
    port: row.port,
    api_version: row.api_version || 'v2',
    v3_bridged_mode: !!row.v3_bridged_mode,
    group_name: row.group_name || '',
    proxy_ip: row.proxy_ip || '',
    proxy_region: row.proxy_region || '',
    sim_phone: row.sim_phone || '',
    remark: row.remark || '',
    tags: row.tags || []
  })
  isEditMode.value = true
  editingDeviceId.value = row.id
  dialogVisible.value = true
}

const handleSubmit = async () => {
  if (!form.device_name || !form.device_id || !form.ip_address || !form.port) {
    ElMessage.warning('请先填写完整的设备信息')
    return
  }

  saving.value = true
  try {
    const payload = {
      ...form,
      group_name: form.group_name || null
    }

    if (isEditMode.value && editingDeviceId.value) {
      await axios.put(`/api/v1/devices/${editingDeviceId.value}`, payload)
      ElMessage.success('设备已更新')
    } else {
      await axios.post('/api/v1/devices/', payload)
      ElMessage.success('设备已创建')
    }

    dialogVisible.value = false
    await loadDevices()
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '保存设备失败')
  } finally {
    saving.value = false
  }
}

const handleDelete = async (row) => {
  try {
    await ElMessageBox.confirm(`确认删除设备“${formatBusinessDisplayNameOrFallback(row.device_name, '未命名云机')}”吗？`, '删除设备', {
      type: 'warning'
    })
    await axios.delete(`/api/v1/devices/${row.id}`)
    ElMessage.success('设备已删除')
    await loadDevices()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') {
      ElMessage.error(error.response?.data?.detail || '删除设备失败')
    }
  }
}

const handleTestConnection = async (row) => {
  testingDeviceId.value = row.id
  try {
    const response = await axios.post(`/api/v1/devices/${row.id}/test-connection`)
    if (response.data.connected) {
      ElMessage.success(`${formatBusinessDisplayNameOrFallback(row.device_name, '该设备')} 连接成功`)
    } else {
      ElMessage.error(`${formatBusinessDisplayNameOrFallback(row.device_name, '该设备')} 连接失败`)
    }
    await loadDevices()
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '测试连接失败')
  } finally {
    testingDeviceId.value = null
  }
}

const handleAssignProxy = async (row) => {
  if (!row.id) {
    ElMessage.warning('Only managed devices can assign proxies')
    return
  }

  assigningProxyId.value = row.id
  try {
    const result = await assignDeviceProxy(row.id, {
      auto_whitelist: true,
      protocol: 'http'
    })
    ElMessage.success(result.message || 'Proxy assigned')
    await loadDevices()
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || 'Failed to assign proxy')
  } finally {
    assigningProxyId.value = null
  }
}

const handleExport = () => {
  const headers = ['设备名称', '设备编号', '状态', 'IP', '地区', '接码手机号', '绑定账号', '账号号', '分组']
  const rows = filteredDevices.value.map((item) => [
    item.device_name,
    item.device_id,
    getDeviceStatusMeta(item.status).label,
    item.ip_address,
    item.proxy_ip || '',
    item.proxy_region || '',
    item.sim_phone || '',
    item.current_account_name || '',
    item.current_account_uid || '',
    item.group_name || ''
  ])

  const csv = [headers, ...rows]
    .map((line) => line.map((value) => `"${String(value).replaceAll('"', '""')}"`).join(','))
    .join('\n')

  const blob = new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = '魔云腾-设备列表.csv'
  link.click()
  URL.revokeObjectURL(url)
}

const handleSyncOfficial = async () => {
  syncingOfficial.value = true
  try {
    const result = await syncOfficialDeviceInventory()
    ElMessage.success(result.message || '官方设备池已同步')
    showOfficialPool.value = true
    await loadDevices()
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '官方设备池同步失败')
  } finally {
    syncingOfficial.value = false
  }
}

const buildXhsBackupLabel = (cloudNames) => {
  const cleanNames = [...new Set((cloudNames || []).map((item) => String(item || '').trim()).filter(Boolean))]
  if (cleanNames.length === 1) return `设备页备份 · ${cleanNames[0]}`
  if (!cleanNames.length) return '设备页备份'
  return `设备页批量备份 · ${cleanNames.length} 台`
}

const submitXhsBackup = async ({ cloudNames, loadingKey, confirmMessage, confirmTitle = '备份' }) => {
  const normalized = [...new Set((cloudNames || []).map((item) => String(item || '').trim()).filter(Boolean))]
  if (!normalized.length) {
    ElMessage.warning('未识别到可备份的云机名称')
    return
  }
  try {
    await ElMessageBox.confirm(confirmMessage, confirmTitle, {
      type: 'warning',
      confirmButtonText: '开始备份',
      cancelButtonText: '取消'
    })
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') {
      ElMessage.error('备份确认失败')
    }
    return
  }

  xhsBackupSubmittingKey.value = loadingKey
  try {
    await createXhsAppBackupJob({
      mode: 'xhs_app_backup',
      cloud_names: normalized,
      label: buildXhsBackupLabel(normalized),
      strict_clone: true
    })
    ElMessage.success('备份任务已加入队列，请到备份中心查看进度')
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '创建备份任务失败')
  } finally {
    xhsBackupSubmittingKey.value = ''
  }
}

const handleSingleXhsBackup = async (row) => {
  const cloudName = String(row?.device_name || '').trim()
  await submitXhsBackup({
    cloudNames: [cloudName],
    loadingKey: `single:${cloudName}`,
    confirmTitle: '备份',
    confirmMessage: `将按固定流程为云机“${cloudName}”创建备份包，并自动写入昵称和账号号，是否继续？`
  })
}

const handleBatchXhsBackup = async () => {
  const cloudNames = selectedRows.value.map((item) => item.device_name)
  await submitXhsBackup({
    cloudNames,
    loadingKey: 'batch',
    confirmTitle: '批量备份',
    confirmMessage: `将把已选中的 ${selectedRows.value.length} 台云机加入备份队列，是否继续？`
  })
}

const openBatchProfileDialog = () => {
  if (!selectedRows.value.length) {
    ElMessage.warning('请先选择设备')
    return
  }
  resetBatchProfileForm()
  batchProfileDialogVisible.value = true
}

const closeBatchProfileDialog = () => {
  batchProfileDialogVisible.value = false
  resetBatchProfileForm()
}

const openProfileDialog = (row) => {
  resetProfileForm()
  profileTargetDevice.value = row
  profileForm.nickname = row.current_account_name || ''
  profileDialogVisible.value = true
}

const closeProfileDialog = () => {
  profileDialogVisible.value = false
  profileTargetDevice.value = null
  resetProfileForm()
}

const handleProfileAvatarChange = (file) => {
  profileForm.avatarFile = file?.raw || null
  if (profileAvatarPreviewUrl.value) {
    URL.revokeObjectURL(profileAvatarPreviewUrl.value)
    profileAvatarPreviewUrl.value = ''
  }
  if (profileForm.avatarFile) {
    profileAvatarPreviewUrl.value = URL.createObjectURL(profileForm.avatarFile)
  }
}

const handleProfileAvatarRemove = () => {
  profileForm.avatarFile = null
  if (profileAvatarPreviewUrl.value) {
    URL.revokeObjectURL(profileAvatarPreviewUrl.value)
    profileAvatarPreviewUrl.value = ''
  }
}

const handleProfileSubmit = async () => {
  if (!profileTargetDevice.value?.id) {
    ElMessage.warning('目标设备不存在')
    return
  }
  if (!profileForm.nickname.trim() && !profileForm.avatarFile) {
    ElMessage.warning('昵称和头像至少填写一个')
    return
  }

  profileSubmitting.value = true
  try {
    const response = await updateDeviceXhsProfile(profileTargetDevice.value.id, {
      nickname: profileForm.nickname,
      avatarFile: profileForm.avatarFile
    })
    profileResult.value = response.data || null
    emitAccountsRefreshEvent({ reason: 'device-profile-updated', deviceId: profileTargetDevice.value.id })
    ElMessage.success(response.message || '资料修改成功')
    await loadDevices()
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '资料修改失败')
  } finally {
    profileSubmitting.value = false
  }
}

const handleBatchAvatarChange = (file) => {
  batchProfileForm.avatarFile = file?.raw || null
  if (batchAvatarPreviewUrl.value) {
    URL.revokeObjectURL(batchAvatarPreviewUrl.value)
    batchAvatarPreviewUrl.value = ''
  }
  if (batchProfileForm.avatarFile) {
    batchAvatarPreviewUrl.value = URL.createObjectURL(batchProfileForm.avatarFile)
  }
}

const handleBatchAvatarRemove = () => {
  batchProfileForm.avatarFile = null
  if (batchAvatarPreviewUrl.value) {
    URL.revokeObjectURL(batchAvatarPreviewUrl.value)
    batchAvatarPreviewUrl.value = ''
  }
}

const handleBatchProfileSubmit = async () => {
  if (!selectedRows.value.length) {
    ElMessage.warning('请先选择设备')
    return
  }
  if (
    batchProfileForm.nicknameMode === 'prefix' &&
    !batchProfileForm.nicknamePrefix.trim() &&
    batchProfileForm.avatarMode === 'upload' &&
    !batchProfileForm.avatarFile
  ) {
    ElMessage.warning('前缀编号模式下，昵称前缀和头像至少填写一个')
    return
  }
  if (batchProfileForm.nicknameMode === 'custom_list' && !batchProfileForm.customNicknames.trim()) {
    ElMessage.warning('请填写自定义昵称名单')
    return
  }

  batchProfileSubmitting.value = true
  try {
    const response = await batchUpdateDeviceXhsProfile(
      selectedRows.value.map((item) => item.id),
      {
        nicknameMode: batchProfileForm.nicknameMode,
        nicknamePrefix: batchProfileForm.nicknamePrefix,
        nicknameStart: batchProfileForm.nicknameStart,
        nicknameWidth: batchProfileForm.nicknameWidth,
        customNicknames: batchProfileForm.customNicknames,
        gender: batchProfileForm.gender,
        ageRange: batchProfileForm.ageRange,
        keywordText: batchProfileForm.keywordText,
        avatarMode: batchProfileForm.avatarMode,
        avatarFile: batchProfileForm.avatarFile
      }
    )
    emitAccountsRefreshEvent({ reason: 'device-profile-batch-updated' })
    ElMessage.success(response.message || '批量资料修改完成')
    closeBatchProfileDialog()
    await loadDevices()
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '批量资料修改失败')
  } finally {
    batchProfileSubmitting.value = false
  }
}

const goStreaming = () => {
  router.push('/streaming')
}

const openDetail = (row) => {
  currentDevice.value = row
  detailVisible.value = true
}

watch([searchKeyword, statusFilter, groupFilter, versionFilter], () => {
  resetDevicePage()
  selectedRows.value = []
  deviceTableRef.value?.clearSelection?.()
})

watch([deviceCurrentPage, devicePageSize], () => {
  selectedRows.value = []
  deviceTableRef.value?.clearSelection?.()
})

onMounted(() => {
  loadDevices()
})
</script>

<style scoped>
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

.filters {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 18px;
}

.filter-item {
  width: 150px;
}

.filter-search {
  width: 320px;
}

.profile-upload-stack {
  display: flex;
  flex-direction: column;
  gap: 10px;
  align-items: flex-start;
}

.profile-avatar-preview {
  width: 120px;
  height: 120px;
  object-fit: cover;
  border-radius: 16px;
  border: 1px solid rgba(18, 56, 87, 0.12);
  box-shadow: 0 12px 24px rgba(18, 56, 87, 0.08);
}

.result-link {
  color: #2f6bff;
  text-decoration: none;
}

.device-table :deep(.el-table__cell) {
  padding: 16px 0;
}

.main-cell,
.stack-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.main-name {
  font-size: 15px;
  font-weight: 700;
}

.main-meta,
.stack-cell span {
  color: var(--text-subtle);
  font-size: 12px;
}

.stack-cell strong {
  font-size: 14px;
  font-weight: 700;
}

.row-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.page-alert {
  margin-bottom: 16px;
}

.hint {
  margin-top: 10px;
  color: var(--text-subtle);
  font-size: 12px;
  line-height: 1.6;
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

.detail-tags {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

@media (max-width: 900px) {
  .filter-item,
  .filter-search {
    width: 100%;
  }
}

/* --- redesign v11 device manage editorial refinement --- */
.device-manage-page .main-cell,
.device-manage-page .stack-cell {
  gap: 6px;
}

.device-manage-page .main-name {
  font-size: 16px;
  letter-spacing: -0.02em;
}

.device-manage-page .main-meta,
.device-manage-page .stack-cell span {
  line-height: 1.6;
}

.device-manage-page .stack-cell strong {
  font-size: 15px;
  letter-spacing: -0.01em;
}

.device-manage-page .row-actions {
  justify-content: flex-end;
}

.device-manage-page .result-link {
  color: #111111;
  text-decoration: none;
  border-bottom: 1px solid rgba(17, 24, 39, 0.12);
}

.device-manage-page .profile-upload-stack {
  gap: 12px;
}

.device-manage-page .profile-avatar-preview {
  border-color: rgba(17, 24, 39, 0.06);
  box-shadow: none;
  background: #ffffff;
}

.device-manage-page .detail-stack {
  gap: 20px;
}

.device-manage-page .detail-tags {
  gap: 8px;
}
</style>

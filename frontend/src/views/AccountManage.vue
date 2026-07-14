<template>
  <div class="page-shell resource-page account-manage-page">
    <section class="workspace-deck">
      <div class="workspace-main">
        <div class="workspace-kicker">账号资产</div>
        <h2 class="workspace-title">先看可用、待补和高风险账号。</h2>
        <p class="workspace-note">
          在一个列表里判断账号是否可用、是否待补资料、是否需要先隔离风险。
        </p>
        <div class="workspace-chip-row">
          <span class="workspace-chip" :class="dataSource === 'api' ? 'workspace-chip--success' : 'workspace-chip--danger'">
            {{ dataSource === 'api' ? '账号接口在线' : '账号接口异常，保留当前列表' }}
          </span>
          <span class="workspace-chip">待完善 {{ pendingCount }} 个</span>
          <span class="workspace-chip">设备绑定 {{ boundCount }} 个</span>
        </div>
      </div>

      <div class="workspace-stat-grid">
        <article class="workspace-stat">
          <span>账号总量</span>
          <strong>{{ accounts.length }}</strong>
          <small>按账号资产视角统一查看</small>
        </article>
        <article class="workspace-stat">
          <span>正常账号</span>
          <strong>{{ activeCount }}</strong>
          <small>待完善 {{ pendingCount }} 个</small>
        </article>
        <article class="workspace-stat">
          <span>高风险账号</span>
          <strong>{{ highRiskCount }}</strong>
          <small>建议暂停进入关键链路</small>
        </article>
        <article class="workspace-stat">
          <span>已绑定设备</span>
          <strong>{{ boundCount }}</strong>
          <small>形成账号与云机的一对一映射</small>
        </article>
      </div>
    </section>

    <el-card class="panel-card">
      <template #header>
        <div class="toolbar-row">
          <div>
            <div class="section-title">账号资产列表</div>
            <div class="section-subtitle">
              页面优先围绕昵称、小红书号、接码手机号、IP、风险等级和设备绑定关系展开。
            </div>
          </div>
          <div class="toolbar-actions">
            <el-tag class="data-source-tag" :type="dataSource === 'api' ? 'success' : 'danger'">
              {{ dataSource === 'api' ? '账号列表来自真实接口' : '账号接口异常' }}
            </el-tag>
            <el-button type="primary" @click="handleAdd">
              <el-icon><Plus /></el-icon>
              添加账号
            </el-button>
            <el-button @click="handleRefresh">
              <el-icon><Refresh /></el-icon>
              刷新
            </el-button>
            <el-button :loading="syncingProfiles" @click="handleProfileSync">
              <el-icon><Refresh /></el-icon>
              立即同步资料
            </el-button>
            <el-button @click="handleExport">
              <el-icon><Download /></el-icon>
              导出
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
          placeholder="搜索昵称、小红书号、手机号、设备名"
          clearable
          class="filter-item filter-search"
        />
        <el-select v-model="statusFilter" clearable placeholder="账号状态" class="filter-item">
          <el-option label="正常" value="active" />
          <el-option label="待完善" value="pending" />
          <el-option label="异常" value="banned" />
        </el-select>
        <el-select v-model="riskFilter" clearable placeholder="风险等级" class="filter-item">
          <el-option label="低风险" value="low" />
          <el-option label="中风险" value="medium" />
          <el-option label="高风险" value="high" />
        </el-select>
      </div>

      <el-table v-loading="loading" :data="pagedAccounts" row-key="id" class="account-table">
        <template #empty>
          <div class="table-empty-state">
            <el-empty :description="accountEmptyText" :image-size="82" />
          </div>
        </template>
        <el-table-column label="账号信息" min-width="220">
          <template #default="{ row }">
            <div class="main-cell">
              <el-avatar :size="42" :src="row.avatar_url || ''">
                {{ getAccountAvatarText(row) }}
              </el-avatar>
              <div class="main-body">
                <div class="main-name">
                  {{ getAccountPrimaryName(row) }}
                  <el-tag v-if="row.is_auto_created" size="small" type="warning" effect="plain">自动同步</el-tag>
                </div>
                <div class="main-meta">{{ getAccountSecondaryName(row) }}</div>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag :type="getAccountStatusMeta(row.status).type">
              {{ getAccountStatusMeta(row.status).label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="phone" label="注册手机号" min-width="132" />
        <el-table-column prop="sms_phone" label="接码手机号" min-width="132" />
        <el-table-column prop="bound_device_name" label="绑定设备" min-width="160" />
        <el-table-column prop="current_ip" label="当前 IP" min-width="132" />
        <el-table-column label="风险等级" width="110">
          <template #default="{ row }">
            <el-tag :type="getRiskLevelMeta(row.risk_level).type">
              {{ getRiskLevelMeta(row.risk_level).label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="内容数据" width="140">
          <template #default="{ row }">
            <div class="stack-cell">
              <strong>{{ row.followers_count }}</strong>
              <span>粉丝 / {{ row.notes_count }} 笔记</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="最近登录" width="120">
          <template #default="{ row }">
            {{ formatDateTime(row.last_login) }}
          </template>
        </el-table-column>
        <el-table-column label="操作" width="240" fixed="right">
          <template #default="{ row }">
            <div class="row-actions">
              <el-button size="small" @click="openDetail(row)">详情</el-button>
              <el-button size="small" @click="handleEdit(row)">编辑</el-button>
              <el-button size="small" type="danger" @click="handleDelete(row)">删除</el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div class="table-pagination">
        <el-pagination
          v-model:current-page="accountCurrentPage"
          v-model:page-size="accountPageSize"
          background
          :total="accountTotal"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
        />
      </div>
    </el-card>

    <el-dialog
      v-model="dialogVisible"
      :title="isEditMode ? '编辑账号' : '添加账号'"
      width="620px"
      destroy-on-close
    >
      <el-form label-width="100px">
        <el-form-item label="注册手机号">
          <el-input v-model="form.phone" placeholder="例如：13800000000" />
        </el-form-item>
        <el-form-item label="密码">
          <el-input
            v-model="form.password"
            type="password"
            show-password
            :placeholder="isEditMode ? '留空则不修改密码' : '请输入账号密码'"
          />
        </el-form-item>
        <el-form-item label="昵称">
          <el-input v-model="form.nickname" placeholder="原始昵称或昵称草稿" />
        </el-form-item>
        <el-form-item label="展示昵称">
          <el-input v-model="form.display_name" placeholder="页面主要显示的昵称" />
        </el-form-item>
        <el-form-item label="小红书号">
          <el-input v-model="form.xhs_user_id" placeholder="例如：xhs_778231" />
        </el-form-item>
        <el-form-item label="接码手机号">
          <el-input v-model="form.sms_phone" placeholder="例如：17800000000" />
        </el-form-item>
        <el-form-item label="绑定设备">
          <el-select v-model="form.device_id" clearable placeholder="选择一台云机" style="width: 100%;">
            <el-option
              v-for="device in deviceOptions"
              :key="device.id"
              :label="`${device.device_name} (${device.device_id})`"
              :value="device.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="当前 IP">
          <el-input v-model="form.current_ip" placeholder="例如：10.18.2.101" />
        </el-form-item>
        <el-form-item label="地区">
          <el-input v-model="form.proxy_region" placeholder="例如：浙江·杭州" />
        </el-form-item>
        <el-form-item label="风险等级">
          <el-select v-model="form.risk_level" style="width: 100%;">
            <el-option label="低风险" value="low" />
            <el-option label="中风险" value="medium" />
            <el-option label="高风险" value="high" />
          </el-select>
        </el-form-item>
        <el-form-item label="账号状态">
          <el-select v-model="form.status" style="width: 100%;">
            <el-option label="正常" value="active" />
            <el-option label="待完善" value="pending" />
            <el-option label="异常" value="banned" />
          </el-select>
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
            placeholder="记录该账号的定位、异常或当前状态"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSubmit">
          {{ isEditMode ? '保存修改' : '创建账号' }}
        </el-button>
      </template>
    </el-dialog>

    <el-drawer v-model="detailVisible" size="460px" :title="currentAccount ? getAccountPrimaryName(currentAccount) : '账号详情'">
      <template v-if="currentAccount">
        <div class="detail-stack">
          <div class="detail-profile">
            <el-avatar :size="68" :src="currentAccount.avatar_url || ''">
              {{ getAccountAvatarText(currentAccount) }}
            </el-avatar>
            <div class="detail-profile-meta">
              <div class="detail-profile-name">{{ getAccountPrimaryName(currentAccount) }}</div>
              <div class="main-meta">{{ getAccountSecondaryName(currentAccount) }}</div>
            </div>
          </div>
          <el-descriptions :column="1" border>
            <el-descriptions-item label="昵称">
              {{ getAccountPrimaryName(currentAccount) }}
            </el-descriptions-item>
            <el-descriptions-item label="小红书号">
              {{ getAccountSecondaryName(currentAccount) }}
            </el-descriptions-item>
            <el-descriptions-item label="账号状态">
              <el-tag :type="getAccountStatusMeta(currentAccount.status).type">
                {{ getAccountStatusMeta(currentAccount.status).label }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="风险等级">
              <el-tag :type="getRiskLevelMeta(currentAccount.risk_level).type">
                {{ getRiskLevelMeta(currentAccount.risk_level).label }}
              </el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="注册手机号">{{ currentAccount.phone }}</el-descriptions-item>
            <el-descriptions-item label="接码手机号">{{ currentAccount.sms_phone || '--' }}</el-descriptions-item>
            <el-descriptions-item label="绑定设备">{{ currentAccount.bound_device_name || '--' }}</el-descriptions-item>
            <el-descriptions-item label="当前 IP">{{ currentAccount.current_ip || '--' }}</el-descriptions-item>
            <el-descriptions-item label="地区">{{ currentAccount.proxy_region || '--' }}</el-descriptions-item>
            <el-descriptions-item label="资料同步">
              {{ formatDateTime(currentAccount.profile_synced_at, 'YYYY-MM-DD HH:mm:ss') }}
            </el-descriptions-item>
            <el-descriptions-item label="最近登录">
              {{ formatDateTime(currentAccount.last_login, 'YYYY-MM-DD HH:mm:ss') }}
            </el-descriptions-item>
            <el-descriptions-item label="注册时间">
              {{ formatDateTime(currentAccount.register_date, 'YYYY-MM-DD HH:mm:ss') }}
            </el-descriptions-item>
            <el-descriptions-item label="备注">{{ currentAccount.remark || '--' }}</el-descriptions-item>
          </el-descriptions>

          <div>
            <div class="detail-label">标签</div>
            <div class="detail-tags">
              <el-tag v-for="tag in currentAccount.tags || []" :key="tag" effect="plain">
                {{ tag }}
              </el-tag>
            </div>
          </div>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import axios from 'axios'
import { Download, Plus, Refresh } from '@element-plus/icons-vue'
import { usePagination } from '../composables/usePagination'
import {
  fetchAccountInventory,
  fetchDeviceInventory,
  formatBusinessDisplayNameOrFallback,
  formatDateTime,
  getAccountStatusMeta,
  getRiskLevelMeta,
  normalizeBusinessDisplayName,
  runAccountProfileSync
} from '../data/controlCenter'

const ACCOUNT_AUTO_REFRESH_INTERVAL_MS = 60 * 1000

const accounts = ref([])
const deviceOptions = ref([])
const loading = ref(false)
const saving = ref(false)
const syncingProfiles = ref(false)
const dataSource = ref('api')
const loadErrorText = ref('')
const searchKeyword = ref('')
const statusFilter = ref('')
const riskFilter = ref('')
const detailVisible = ref(false)
const dialogVisible = ref(false)
const isEditMode = ref(false)
const editingAccountId = ref(null)
const currentAccount = ref(null)

const createDefaultForm = () => ({
  phone: '',
  password: '',
  nickname: '',
  display_name: '',
  xhs_user_id: '',
  sms_phone: '',
  device_id: null,
  current_ip: '',
  proxy_region: '',
  risk_level: 'low',
  status: 'pending',
  remark: '',
  tags: []
})

const form = reactive(createDefaultForm())

const activeCount = computed(() => accounts.value.filter((item) => item.status === 'active').length)
const pendingCount = computed(() => accounts.value.filter((item) => item.status === 'pending').length)
const highRiskCount = computed(() => accounts.value.filter((item) => item.risk_level === 'high').length)
const boundCount = computed(() => accounts.value.filter((item) => item.bound_device_name).length)
const accountEmptyText = computed(() => {
  if (searchKeyword.value || statusFilter.value || riskFilter.value) {
    return '没有匹配条件的账号'
  }
  return loading.value ? '正在加载账号列表' : '当前还没有账号资产'
})

const filteredAccounts = computed(() => {
  return accounts.value.filter((item) => {
    const keyword = searchKeyword.value.trim().toLowerCase()
    const matchesKeyword = keyword
      ? [
          item.display_name,
          item.nickname,
          item.xhs_user_id,
          item.phone,
          item.sms_phone,
          item.bound_device_name
        ].some((field) => String(field || '').toLowerCase().includes(keyword))
      : true

    const matchesStatus = statusFilter.value ? item.status === statusFilter.value : true
    const matchesRisk = riskFilter.value ? item.risk_level === riskFilter.value : true

    return matchesKeyword && matchesStatus && matchesRisk
  })
})

const getAccountPrimaryName = (account) => formatBusinessDisplayNameOrFallback(
  account?.display_name || account?.nickname || account?.phone || account?.xhs_user_id,
  '未命名账号'
)

const getAccountSecondaryName = (account) => normalizeBusinessDisplayName(account?.xhs_user_id) || String(account?.xhs_user_id || '').trim() || '待补小红书号'

const getAccountAvatarText = (account) => getAccountPrimaryName(account).slice(0, 1)
const {
  currentPage: accountCurrentPage,
  pageSize: accountPageSize,
  total: accountTotal,
  pagedItems: pagedAccounts,
  resetPage: resetAccountPage
} = usePagination(filteredAccounts, { initialPageSize: 20, pageSizeOptions: [20, 50, 100] })

const resetForm = () => {
  Object.assign(form, createDefaultForm())
}

const loadAccounts = async () => {
  loading.value = true
  const result = await fetchAccountInventory()
  accounts.value = result.items
  dataSource.value = result.source
  loadErrorText.value = result.source === 'error' ? (result.message || '账号接口异常，当前列表可能不完整') : ''
  if (currentAccount.value?.id) {
    currentAccount.value = accounts.value.find((item) => item.id === currentAccount.value.id) || currentAccount.value
  }
  loading.value = false
}

const loadDeviceOptions = async () => {
  const result = await fetchDeviceInventory({ managedOnly: true })
  deviceOptions.value = result.items
}

const handleRefresh = async () => {
  await Promise.all([loadAccounts(), loadDeviceOptions()])
}

const handleProfileSync = async () => {
  syncingProfiles.value = true
  try {
    const result = await runAccountProfileSync()
    ElMessage.success(result.message || '账号资料同步已完成')
    await handleRefresh()
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '账号资料同步失败')
  } finally {
    syncingProfiles.value = false
  }
}

const handleExport = () => {
  const headers = ['昵称', '小红书号', '注册手机号', '接码手机号', '绑定设备', 'IP', '状态', '风险等级']
  const rows = filteredAccounts.value.map((item) => [
    getAccountPrimaryName(item),
    getAccountSecondaryName(item),
    item.phone || '',
    item.sms_phone || '',
    item.bound_device_name || '',
    item.current_ip || '',
    getAccountStatusMeta(item.status).label,
    getRiskLevelMeta(item.risk_level).label
  ])

  const csv = [headers, ...rows]
    .map((line) => line.map((value) => `"${String(value).replaceAll('"', '""')}"`).join(','))
    .join('\n')

  const blob = new Blob([`\ufeff${csv}`], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = '魔云腾-账号列表.csv'
  link.click()
  URL.revokeObjectURL(url)
}

const handleAdd = () => {
  resetForm()
  isEditMode.value = false
  editingAccountId.value = null
  dialogVisible.value = true
}

const handleEdit = (row) => {
  resetForm()
  Object.assign(form, {
    phone: row.phone || '',
    password: '',
    nickname: row.nickname || '',
    display_name: row.display_name || '',
    xhs_user_id: row.xhs_user_id || '',
    sms_phone: row.sms_phone || '',
    device_id: row.device_id ?? null,
    current_ip: row.current_ip || '',
    proxy_region: row.proxy_region || '',
    risk_level: row.risk_level || 'low',
    status: row.status || 'pending',
    remark: row.remark || '',
    tags: row.tags || []
  })
  isEditMode.value = true
  editingAccountId.value = row.id
  dialogVisible.value = true
}

const buildPayload = () => {
  const payload = {
    phone: form.phone.trim(),
    nickname: form.nickname.trim(),
    display_name: form.display_name.trim() || form.nickname.trim(),
    xhs_user_id: form.xhs_user_id.trim() || null,
    sms_phone: form.sms_phone.trim() || null,
    device_id: form.device_id,
    current_ip: form.current_ip.trim() || null,
    proxy_region: form.proxy_region.trim() || null,
    risk_level: form.risk_level,
    status: form.status,
    remark: form.remark.trim() || null,
    tags: form.tags
  }

  if (form.password.trim()) {
    payload.password = form.password.trim()
  }

  return payload
}

const handleSubmit = async () => {
  if (!form.phone.trim()) {
    ElMessage.warning('请先填写注册手机号')
    return
  }

  if (!isEditMode.value && !form.password.trim()) {
    ElMessage.warning('新建账号时需要填写密码')
    return
  }

  saving.value = true
  try {
    const payload = buildPayload()

    if (isEditMode.value && editingAccountId.value) {
      await axios.put(`/api/v1/accounts/${editingAccountId.value}`, payload)
      ElMessage.success('账号已更新')
    } else {
      await axios.post('/api/v1/accounts/', payload)
      ElMessage.success('账号已创建')
    }

    dialogVisible.value = false
    await loadAccounts()
  } catch (error) {
    ElMessage.error(error.response?.data?.detail || '保存账号失败')
  } finally {
    saving.value = false
  }
}

const handleDelete = async (row) => {
  try {
    await ElMessageBox.confirm(`确认删除账号「${getAccountPrimaryName(row)}」吗？`, '删除账号', {
      type: 'warning'
    })
    await axios.delete(`/api/v1/accounts/${row.id}`)
    ElMessage.success('账号已删除')
    await loadAccounts()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') {
      ElMessage.error(error.response?.data?.detail || '删除账号失败')
    }
  }
}

const openDetail = (row) => {
  currentAccount.value = row
  detailVisible.value = true
}

let refreshTimer = null
const handleAccountsRefreshEvent = () => {
  handleRefresh()
}

watch([searchKeyword, statusFilter, riskFilter], () => {
  resetAccountPage()
})

onMounted(() => {
  handleRefresh()
  window.addEventListener('accounts:refresh', handleAccountsRefreshEvent)
  refreshTimer = window.setInterval(() => {
    handleRefresh()
  }, ACCOUNT_AUTO_REFRESH_INTERVAL_MS)
})

onUnmounted(() => {
  window.removeEventListener('accounts:refresh', handleAccountsRefreshEvent)
  if (refreshTimer) {
    window.clearInterval(refreshTimer)
    refreshTimer = null
  }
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
  width: 160px;
}

.filter-search {
  width: 320px;
}

.main-cell {
  display: flex;
  align-items: center;
  gap: 12px;
}

.stack-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.main-body {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.main-name {
  font-size: 15px;
  font-weight: 700;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.main-meta,
.stack-cell span {
  color: var(--text-subtle);
  font-size: 12px;
}

.stack-cell strong {
  font-size: 15px;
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

.detail-stack {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.detail-profile {
  display: flex;
  align-items: center;
  gap: 14px;
}

.detail-profile-meta {
  min-width: 0;
}

.detail-profile-name {
  font-size: 18px;
  font-weight: 700;
  margin-bottom: 4px;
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

/* --- redesign v11 account manage editorial refinement --- */
.account-manage-page .main-cell {
  gap: 14px;
}

.account-manage-page :deep(.el-avatar) {
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #eff0eb;
  color: #111111;
}

.account-manage-page .main-name {
  font-size: 16px;
  letter-spacing: -0.02em;
}

.account-manage-page .main-meta,
.account-manage-page .stack-cell span {
  line-height: 1.6;
}

.account-manage-page .stack-cell strong {
  font-size: 16px;
  letter-spacing: -0.02em;
}

.account-manage-page .row-actions {
  justify-content: flex-end;
}

.account-manage-page .detail-profile {
  padding: 16px 18px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 22px;
  background: #fbfbf8;
}

.account-manage-page .detail-profile-name {
  font-size: 20px;
  letter-spacing: -0.02em;
}

.account-manage-page .detail-tags {
  gap: 8px;
}
</style>

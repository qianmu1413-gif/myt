<template>
  <div class="account-workbench-page">
    <el-alert
      v-if="loadErrorText"
      :title="loadErrorText"
      type="warning"
      :closable="false"
      show-icon
      class="page-alert"
    />

    <section class="toolbar-panel toolbar-panel--workspace">
      <div class="toolbar-overview">
        <div class="toolbar-overview__copy">
          <span class="header-kicker">账号池</span>
          <strong>{{ workbenchSummaryLine }}</strong>
          <p>搜索、筛选、勾选后，直接带去批量发布或养号，不在当前页堆批量动作。</p>
        </div>

        <div class="header-actions">
          <el-button @click="handleSyncProfiles" :loading="syncingProfiles">同步资料</el-button>
          <el-button @click="loadWorkbench" :loading="loading">刷新账号</el-button>
        </div>
      </div>

      <div class="toolbar-main">
        <el-input
          v-model="searchKeyword"
          clearable
          placeholder="搜索昵称 / 小红书号 / 手机 / 席位 / 地区 / 云机"
          class="toolbar-search"
        />

        <div class="toolbar-filters">
          <button
            v-for="option in accountFilters"
            :key="option.value"
            type="button"
            class="filter-pill"
            :class="{ active: accountFilter === option.value }"
            @click="accountFilter = option.value"
          >
            {{ option.label }}
          </button>
        </div>
      </div>

      <div class="toolbar-side">
        <el-select v-model="slotFilter" clearable filterable placeholder="席位分类" class="toolbar-select">
          <el-option v-for="slot in slotOptions" :key="slot.value" :label="slot.label" :value="slot.value" />
        </el-select>
        <el-select v-model="customCategoryFilter" clearable filterable placeholder="自定义分类" class="toolbar-select toolbar-select--wide">
          <el-option v-for="category in customCategoryOptions" :key="category" :label="category" :value="category" />
        </el-select>
        <el-button plain @click="resetFilters">清空筛选</el-button>
      </div>

      <div class="summary-strip">
        <span class="summary-chip">总账号 {{ overviewSummary.total_accounts || accounts.length || 0 }}</span>
        <span class="summary-chip">当前可见 {{ filteredSummary.visible }}</span>
        <span class="summary-chip">在线 {{ filteredSummary.running }}</span>
        <span class="summary-chip">资料齐 {{ filteredSummary.ready }}</span>
        <span class="summary-chip">有历史 IP {{ filteredSummary.history }}</span>
        <span class="summary-chip summary-chip--strong">已勾选 {{ selectedAccountIds.length }}</span>
      </div>
    </section>

    <section class="selection-bar" :class="{ 'is-active': selectedAccountIds.length }">
      <div class="selection-bar__copy">
        <strong>{{ selectionBarTitle }}</strong>
        <p>{{ selectionHintText }}</p>
      </div>
      <div class="selection-actions">
        <el-button plain @click="selectAllVisibleAccounts" :disabled="!filteredAccounts.length">全选可见</el-button>
        <el-button plain @click="clearMultiSelection" :disabled="!selectedAccountIds.length">清空</el-button>
        <el-button @click="goToBatchNurturing()" :disabled="!navigationTargetIds.length">去养号</el-button>
        <el-button type="primary" @click="goToAccountOps()" :disabled="!navigationTargetIds.length">去批量发布</el-button>
      </div>
    </section>

    <section class="table-panel">
      <div class="panel-head">
        <div>
          <div class="panel-title">账号列表</div>
          <div class="panel-subtitle">按席位、自定义分类和关键词快速筛选；点行看详情，批量动作统一带去独立页面。</div>
        </div>
        <div class="panel-head__meta">
          <span class="soft-chip">{{ filteredAccounts.length }} 个结果</span>
          <span v-if="selectedAccount" class="soft-chip soft-chip--accent">当前聚焦 {{ accountDisplayName(selectedAccount) }}</span>
        </div>
      </div>

      <div class="table-shell">
          <el-table
            :data="filteredAccounts"
          row-key="id"
          :height="tableHeight"
          empty-text="当前筛选下没有账号"
          :row-class-name="getRowClassName"
          @row-click="handleRowClick"
        >
          <el-table-column label="选择" width="76" align="center">
            <template #default="{ row }">
              <div class="selection-cell" @click.stop>
                <el-checkbox :model-value="isAccountSelected(row.id)" @change="(checked) => toggleMultiSelectAccount(row.id, checked)" />
              </div>
            </template>
          </el-table-column>

          <el-table-column label="账号" min-width="280">
            <template #default="{ row }">
              <div class="account-cell">
                <div class="account-cell__avatar">
                  <img v-if="row.avatar_url" :src="row.avatar_url" :alt="accountDisplayName(row)" />
                  <span v-else>{{ accountInitial(row) }}</span>
                </div>
                <div class="account-cell__copy">
                  <strong>{{ accountDisplayName(row) }}</strong>
                  <span>{{ accountDisplayHandle(row) || '待补小红书号' }}</span>
                  <small>{{ accountPhoneText(row) || '未绑定手机号' }}</small>
                </div>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="席位 / 地区" min-width="180">
            <template #default="{ row }">
              <div class="stack-cell">
                <strong>{{ accountSlotCategory(row) }}</strong>
                <span>{{ compactRegion(row.proxy_region) }}</span>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="状态" min-width="150">
            <template #default="{ row }">
              <div class="status-cell">
                <el-tag size="small" :type="row.is_running ? 'success' : 'info'">{{ row.is_running ? '在线' : '离线' }}</el-tag>
                <el-tag size="small" :type="getAccountStatusMeta(row.status).type">{{ getAccountStatusMeta(row.status).label }}</el-tag>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="资料 / 内容" min-width="150">
            <template #default="{ row }">
              <div class="stack-cell">
                <strong>{{ row.profile_synced_at ? '资料已同步' : '待同步资料' }}</strong>
                <span>笔记 {{ formatNumber(row.notes_count) }} · 粉丝 {{ formatNumber(row.followers_count) }}</span>
              </div>
            </template>
          </el-table-column>

          <el-table-column label="自定义分类" min-width="200">
            <template #default="{ row }">
              <div v-if="accountCustomCategories(row).length" class="category-chip-row">
                <span v-for="category in accountCustomCategories(row).slice(0, 3)" :key="`${row.id}-${category}`" class="inline-category-chip">
                  {{ category }}
                </span>
                <span v-if="accountCustomCategories(row).length > 3" class="inline-category-chip inline-category-chip--muted">
                  +{{ accountCustomCategories(row).length - 3 }}
                </span>
              </div>
              <span v-else class="muted-inline">未设自定义分类</span>
            </template>
          </el-table-column>

          <el-table-column label="最近同步" min-width="120">
            <template #default="{ row }">
              <span class="muted-inline">{{ formatDateTimeLabel(row.profile_synced_at, '未同步') }}</span>
            </template>
          </el-table-column>

          <el-table-column label="动作" width="240" fixed="right">
            <template #default="{ row }">
              <div class="row-actions" @click.stop>
                <el-button size="small" plain @click="openAccountDrawer(row)">详情</el-button>
                <el-button size="small" @click="goToAccountOps(row)">去发布</el-button>
                <el-button size="small" type="primary" plain @click="goToBatchNurturing(row)">养号</el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </section>

    <el-drawer
      v-model="drawerVisible"
      size="460px"
      append-to-body
      :destroy-on-close="false"
      class="account-detail-drawer"
    >
      <template #header>
        <div v-if="selectedAccount" class="drawer-header">
          <div class="drawer-header__avatar">
            <img v-if="selectedAccount.avatar_url" :src="selectedAccount.avatar_url" :alt="accountDisplayName(selectedAccount)" />
            <span v-else>{{ accountInitial(selectedAccount) }}</span>
          </div>
          <div class="drawer-header__copy">
            <strong>{{ accountDisplayName(selectedAccount) }}</strong>
            <span>{{ accountDisplayHandle(selectedAccount) || '待补小红书号' }}</span>
            <div class="drawer-header__tags">
              <el-tag size="small" :type="selectedAccount.is_running ? 'success' : 'info'">{{ selectedAccount.is_running ? '在线' : '离线' }}</el-tag>
              <el-tag size="small" :type="getAccountStatusMeta(selectedAccount.status).type">{{ getAccountStatusMeta(selectedAccount.status).label }}</el-tag>
            </div>
          </div>
        </div>
      </template>

      <template v-if="selectedAccount">
        <section class="drawer-section drawer-section--actions">
          <div class="drawer-section__head">
            <strong>操作入口</strong>
            <span>操作不在当前页展开，直接去独立页面处理。</span>
          </div>
          <div class="drawer-action-grid">
            <button type="button" class="action-entry" @click="goToAccountOps(selectedAccount)">
              <strong>进入批量发布页</strong>
              <span>模板配置和批量发布放到单独页面</span>
            </button>
            <button type="button" class="action-entry" @click="goToBatchNurturing(selectedAccount)">
              <strong>进入养号中心</strong>
              <span>把当前账号带去配置养号任务</span>
            </button>
            <button type="button" class="action-entry" @click="syncSelectedAccount" :disabled="!selectedAccount.current_device_id || syncingSelectedAccount">
              <strong>{{ syncingSelectedAccount ? '同步中...' : '同步当前资料' }}</strong>
              <span>{{ selectedAccount.current_device_id ? '拉最新昵称、头像和环境信息' : '当前账号没有可同步设备' }}</span>
            </button>
          </div>
        </section>

        <section class="drawer-section">
          <div class="drawer-section__head">
            <strong>分类</strong>
            <span>席位分类自动带出；自定义分类会同步到账号池筛选。</span>
          </div>
          <div class="category-editor-card">
            <div class="detail-grid detail-grid--single">
              <article class="detail-card">
                <span>席位分类</span>
                <strong>{{ accountSlotCategory(selectedAccount) }}</strong>
              </article>
            </div>
            <div class="category-editor-field">
              <span class="category-editor-label">自定义分类</span>
              <el-select
                v-model="customCategoryDraft"
                multiple
                filterable
                allow-create
                default-first-option
                collapse-tags
                collapse-tags-tooltip
                placeholder="输入后回车，可写多个"
              >
                <el-option v-for="category in customCategoryOptions" :key="`drawer-category-${category}`" :label="category" :value="category" />
              </el-select>
            </div>
            <div class="drawer-status-row">
              <el-button type="primary" plain @click="saveSelectedAccountCategories" :loading="savingAccountCategories">保存分类</el-button>
              <el-button text @click="clearSelectedAccountCategories" :disabled="!customCategoryDraft.length || savingAccountCategories">清空自定义</el-button>
            </div>
          </div>
        </section>

        <section class="drawer-section">
          <div class="drawer-section__head">
            <strong>账号摘要</strong>
            <span>只保留判断需要的关键信息。</span>
          </div>
          <div class="detail-grid">
            <article class="detail-card">
              <span>手机号</span>
              <strong>{{ accountPhoneText(selectedAccount) || '--' }}</strong>
            </article>
            <article class="detail-card">
              <span>席位</span>
              <strong>{{ selectedAccount.current_slot_index ?? '--' }}</strong>
            </article>
            <article class="detail-card">
              <span>当前地区</span>
              <strong>{{ selectedAccount.proxy_region || '未同步' }}</strong>
            </article>
            <article class="detail-card">
              <span>当前代理 IP</span>
              <strong>{{ currentProxyIpDisplay }}</strong>
            </article>
            <article class="detail-card">
              <span>笔记数</span>
              <strong>{{ formatNumber(selectedAccount.notes_count) }}</strong>
            </article>
            <article class="detail-card">
              <span>粉丝</span>
              <strong>{{ formatNumber(selectedAccount.followers_count) }}</strong>
            </article>
            <article class="detail-card">
              <span>历史 IP</span>
              <strong>{{ Array.isArray(selectedAccount.ip_history) ? selectedAccount.ip_history.length : 0 }}</strong>
            </article>
            <article class="detail-card">
              <span>最近同步</span>
              <strong>{{ formatDateTimeLabel(selectedAccount.profile_synced_at, '未同步') }}</strong>
            </article>
          </div>
        </section>

        <section class="drawer-section">
          <div class="drawer-section__head">
            <strong>运行环境</strong>
            <span>{{ runtimeHistoryLoading ? '正在刷新环境记录...' : '当前实例和最近运行历史' }}</span>
          </div>
          <div v-if="currentRuntimeBindings.length || fallbackRuntimePreview.length" class="history-list">
            <article
              v-for="binding in currentRuntimeBindings"
              :key="binding.id || `${binding.cloud_name}-${binding.started_at}`"
              class="history-row"
            >
              <div>
                <strong>{{ formatBusinessDisplayNameOrFallback(binding.cloud_name || binding.device_name || '', '未识别运行实例') }}</strong>
                <p>
                  席位 {{ binding.slot_name || binding.slot_id || '--' }}
                  <span v-if="binding.device_name">· {{ formatBusinessDisplayNameOrFallback(binding.device_name, '') }}</span>
                  <span v-if="binding.metadata_json?.proxy_ip">· {{ binding.metadata_json.proxy_ip }}</span>
                  <span v-else-if="binding.metadata_json?.runtime_ip">· {{ binding.metadata_json.runtime_ip }}</span>
                </p>
              </div>
              <div class="history-row__meta">
                <span>{{ binding.is_current ? '当前' : '历史' }}</span>
                <strong>{{ formatDateTimeLabel(binding.started_at, '--') }}</strong>
              </div>
            </article>

            <article
              v-for="binding in fallbackRuntimePreview"
              :key="`${binding.cloud_name}-${binding.started_at}`"
              class="history-row"
            >
              <div>
                <strong>{{ formatBusinessDisplayNameOrFallback(binding.cloud_name || binding.device_name || '', '未识别运行实例') }}</strong>
                <p>
                  席位 {{ binding.slot_index ?? '--' }}
                  <span v-if="binding.device_name">· {{ formatBusinessDisplayNameOrFallback(binding.device_name, '') }}</span>
                  <span v-if="binding.runtime_ip">· {{ binding.runtime_ip }}</span>
                </p>
              </div>
              <div class="history-row__meta">
                <span>{{ binding.is_current ? '当前' : '历史' }}</span>
                <strong>{{ formatDateTimeLabel(binding.started_at, '--') }}</strong>
              </div>
            </article>
          </div>
          <el-empty v-else description="还没有运行历史" :image-size="60" />
        </section>

        <section class="drawer-section">
          <div class="drawer-section__head">
            <strong>已发笔记恢复</strong>
            <span>{{ selectedPublishedRecoveryHint }}</span>
          </div>
          <div class="recovery-summary-grid">
            <article class="detail-card">
              <span>理论已发</span>
              <strong>{{ formatNumber(selectedPublishedRecoverySummary.posted_count) }}</strong>
            </article>
            <article class="detail-card">
              <span>公开</span>
              <strong>{{ formatNumber(selectedPublishedRecoverySummary.public_count) }}</strong>
            </article>
            <article class="detail-card">
              <span>私密</span>
              <strong>{{ formatNumber(selectedPublishedRecoverySummary.private_count) }}</strong>
            </article>
            <article class="detail-card">
              <span>已恢复 noteId</span>
              <strong>{{ formatNumber(selectedPublishedRecoverySummary.recovered_count) }}</strong>
            </article>
          </div>

          <div class="drawer-status-row">
            <el-tag :type="selectedPublishedRecoveryStatusMeta.type">{{ selectedPublishedRecoveryStatusMeta.label }}</el-tag>
            <el-button text @click="refreshPublishedNoteRecovery" :loading="publishedNoteRecoveryLoading">离线刷新</el-button>
          </div>

          <div v-if="selectedRecoveredNotes.length" class="history-list">
            <article v-for="note in selectedRecoveredNotes.slice(0, 6)" :key="note.note_id" class="history-row history-row--note">
              <div>
                <strong>{{ note.title || `笔记 ${noteShortId(note.note_id)}` }}</strong>
                <p>ID {{ note.note_id }}</p>
              </div>
              <div class="history-row__meta">
                <span>{{ formatDateTimeLabel(note.last_seen_at, '缓存命中') }}</span>
                <a v-if="note.share_link" :href="note.share_link" target="_blank" rel="noopener">打开</a>
              </div>
            </article>
          </div>
        </section>
      </template>

      <el-empty v-else description="先从列表点一个账号" :image-size="72" />
    </el-drawer>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import {
  fetchAccountOverview,
  fetchAccountPublishedNotesRecovery,
  fetchAccountRuntimeHistory,
  formatDateTime,
  formatBusinessDisplayNameOrFallback,
  getAccountStatusMeta,
  normalizeApiErrorMessage,
  normalizeBusinessDisplayName,
  runAccountProfileSync,
  updateAccountTags,
} from '../data/controlCenter'

const router = useRouter()

const loading = ref(false)
const loadErrorText = ref('')
const syncingProfiles = ref(false)
const syncingSelectedAccount = ref(false)
const runtimeHistoryLoading = ref(false)
const publishedNoteRecoveryLoading = ref(false)
const drawerVisible = ref(false)

const searchKeyword = ref('')
const accountFilter = ref('all')
const slotFilter = ref('')
const customCategoryFilter = ref('')
const selectedAccountId = ref(null)
const selectedAccountIds = ref([])
const customCategoryDraft = ref([])
const savingAccountCategories = ref(false)
const tableHeight = ref(640)

const accounts = ref([])
const overviewSummary = ref({})
const runtimeHistoryMap = ref({})
const publishedNoteRecoveryMap = ref({})

const STORAGE_KEYS = {
  selectedAccountId: 'xhs-workbench:selected-account',
  nurturePreselectedAccounts: 'xhs-nurturing:preselected-accounts',
  accountOpsPreselectedAccounts: 'xhs-account-ops:preselected-accounts',
  accountOpsFocusedAccount: 'xhs-account-ops:focused-account',
}

const accountFilters = [
  { value: 'all', label: '全部' },
  { value: 'running', label: '在线' },
  { value: 'pending', label: '待完善' },
  { value: 'fresh', label: '待发内容' },
  { value: 'history', label: '有历史 IP' },
]

const loadStoredValue = (key) => {
  if (typeof window === 'undefined') return null
  return window.localStorage.getItem(key)
}

const persistStoredValue = (key, value) => {
  if (typeof window === 'undefined') return
  if (value === null || value === undefined || value === '') {
    window.localStorage.removeItem(key)
    return
  }
  window.localStorage.setItem(key, String(value))
}

const writeStoredIds = (key, value = []) => {
  if (typeof window === 'undefined') return
  window.localStorage.setItem(key, JSON.stringify(value))
}

const normalizeIdList = (value = []) => {
  return [...new Set((value || []).map((item) => Number(item)).filter((item) => Number.isFinite(item)))]
}

const normalizedSlotIndex = (value) => {
  const direct = Number(value)
  if (Number.isFinite(direct) && direct > 0) return direct
  const matched = String(value ?? '').match(/\d+/)
  return matched ? Number(matched[0]) : Number.POSITIVE_INFINITY
}

const SYSTEM_ACCOUNT_TAGS = new Set([
  'auto_created',
  'auto-created',
  'autocreated',
  '自动创建',
  'auto_collected',
  'register_success',
])
const INTERNAL_ACCOUNT_TAG_PATTERNS = [
  /^auto_/i,
  /^register_/i,
  /^service:/i,
  /^source:/i,
  /^country:/i,
  /^profile_/i,
  /^sync_/i,
  /^system:/i,
  /^runtime_/i,
  /^readonly_/i,
]

const isInternalAccountTag = (value) => {
  const text = String(value || '').trim()
  if (!text) return false
  return INTERNAL_ACCOUNT_TAG_PATTERNS.some((pattern) => pattern.test(text))
}

const normalizeCategoryList = (value = []) => {
  const bucket = Array.isArray(value) ? value : String(value || '').split(/[\n,，,]+/)
  return [...new Set(bucket.map(item => String(item || '').trim()).filter(Boolean))]
}

const accountDisplayName = (account) => formatBusinessDisplayNameOrFallback(
  account?.current_name
  || account?.display_name
  || account?.nickname
  || account?.phone
  || account?.xhs_user_id,
  '未命名账号'
)

const accountDisplayHandle = (account) => normalizeBusinessDisplayName(account?.xhs_user_id) || String(account?.xhs_user_id || '').trim()
const accountPhoneText = (account) => String(account?.phone || '').trim()
const accountInitial = (account) => accountDisplayName(account).slice(0, 1).toUpperCase()
const formatNumber = (value) => new Intl.NumberFormat('zh-CN').format(Number(value || 0))
const compactRegion = (value) => String(value || '').replace(/省|市|自治区|特别行政区/g, '').replace(/\s+/g, '') || '未同步'
const formatDateTimeLabel = (value, fallback = '--') => value ? formatDateTime(value, 'MM-DD HH:mm') : fallback
const noteShortId = (value) => String(value || '').slice(-8) || '--'

const slotOptions = computed(() => {
  const grouped = new Map()
  for (const account of accounts.value) {
    const index = account?.current_slot_index
    if (index === null || index === undefined || index === '') continue
    const key = String(index)
    if (!grouped.has(key)) {
      grouped.set(key, {
        value: key,
        order: Number(index),
        label: account?.current_slot_name ? String(account.current_slot_name).trim() : `席位 ${index}`,
      })
    }
  }
  return [...grouped.values()].sort((a, b) => a.order - b.order)
})

const accountSlotCategory = (account) => {
  const namedSlot = String(account?.current_slot_name || '').trim()
  if (namedSlot) return namedSlot
  if (account?.current_slot_index !== null && account?.current_slot_index !== undefined && account?.current_slot_index !== '') {
    return `席位 ${account.current_slot_index}`
  }
  return '未分席位'
}

const accountCustomCategories = (account) => {
  const slotLabel = accountSlotCategory(account)
  return normalizeCategoryList(account?.tags || [])
    .filter((item) => {
      const lower = item.toLowerCase()
      if (SYSTEM_ACCOUNT_TAGS.has(lower)) return false
      if (isInternalAccountTag(item)) return false
      if (/^席位\s*\d+$/i.test(item)) return false
      if (item === slotLabel) return false
      return true
    })
}

const customCategoryOptions = computed(() => {
  return [...new Set(accounts.value.flatMap(item => accountCustomCategories(item)))]
    .sort((left, right) => left.localeCompare(right, 'zh-CN'))
})

const compareAccountsBySlot = (left, right) => {
  const leftSlot = normalizedSlotIndex(left?.current_slot_index)
  const rightSlot = normalizedSlotIndex(right?.current_slot_index)
  if (leftSlot !== rightSlot) return leftSlot - rightSlot
  if (Boolean(left?.is_running) !== Boolean(right?.is_running)) return Number(Boolean(right?.is_running)) - Number(Boolean(left?.is_running))
  return accountDisplayName(left).localeCompare(accountDisplayName(right), 'zh-CN')
}

const filteredAccounts = computed(() => {
  const keyword = String(searchKeyword.value || '').trim().toLowerCase()
  return accounts.value
    .filter((account) => {
      if (accountFilter.value === 'running' && !account.is_running) return false
      if (accountFilter.value === 'pending' && String(account.status || '').toLowerCase() !== 'pending') return false
      if (accountFilter.value === 'fresh' && Number(account.notes_count || 0) > 0) return false
      if (accountFilter.value === 'history' && !(account.ip_history || []).length) return false
      if (slotFilter.value && String(account.current_slot_index ?? '') !== String(slotFilter.value)) return false
      if (customCategoryFilter.value && !accountCustomCategories(account).includes(customCategoryFilter.value)) return false
      if (!keyword) return true

      const haystack = [
        account.current_name,
        account.nickname,
        account.display_name,
        account.xhs_user_id,
        account.phone,
        account.proxy_region,
        account.current_cloud_name,
        account.current_device_name,
        account.current_ip,
        account.current_slot_index,
        account.current_slot_name,
        account.remark,
        ...(account.tags || []),
        ...accountCustomCategories(account),
      ].join(' ').toLowerCase()
      return haystack.includes(keyword)
    })
    .slice()
    .sort(compareAccountsBySlot)
})

const filteredSummary = computed(() => {
  const list = filteredAccounts.value
  return {
    visible: list.length,
    running: list.filter((account) => Boolean(account.is_running)).length,
    ready: list.filter((account) => accountDisplayHandle(account) && account.profile_synced_at).length,
    history: list.filter((account) => Array.isArray(account.ip_history) && account.ip_history.length).length,
  }
})

const totalAccountCount = computed(() => Number(overviewSummary.value.total_accounts || accounts.value.length || 0))
const workbenchSummaryLine = computed(() => {
  const total = totalAccountCount.value
  const visible = filteredSummary.value.visible
  if (!total) {
    return '还没有加载到账号'
  }
  if (visible !== total) {
    return `当前筛出 ${visible} / ${total} 个账号`
  }
  return `共 ${total} 个账号，在线 ${filteredSummary.value.running} 个`
})

const selectedAccount = computed(() => accounts.value.find((item) => item.id === selectedAccountId.value) || null)

const currentRuntimeBindings = computed(() => {
  const accountId = selectedAccountId.value
  if (!accountId) return []
  return runtimeHistoryMap.value[accountId] || []
})

const fallbackRuntimePreview = computed(() => {
  if (currentRuntimeBindings.value.length) return []
  return selectedAccount.value?.runtime_history_preview || []
})

const selectedPublishedNoteRecovery = computed(() => {
  const accountId = selectedAccountId.value
  if (!accountId) return null
  return publishedNoteRecoveryMap.value[accountId] || null
})

const selectedPublishedRecoverySummary = computed(() => {
  const summary = selectedPublishedNoteRecovery.value?.summary
  return {
    posted_count: Number(summary?.posted_count || 0),
    public_count: Number(summary?.public_count || 0),
    private_count: Number(summary?.private_count || 0),
    recovered_count: Number(summary?.recovered_count || 0),
  }
})

const selectedRecoveredNotes = computed(() => {
  return Array.isArray(selectedPublishedNoteRecovery.value?.notes) ? selectedPublishedNoteRecovery.value.notes : []
})

const navigationTargetIds = computed(() => {
  if (selectedAccountIds.value.length) return selectedAccountIds.value
  if (selectedAccount.value?.id) return [Number(selectedAccount.value.id)]
  return []
})
const selectionBarTitle = computed(() => {
  if (selectedAccountIds.value.length) {
    return `已选 ${selectedAccountIds.value.length} 个账号`
  }
  if (selectedAccount.value?.id) {
    return `当前聚焦 ${accountDisplayName(selectedAccount.value)}`
  }
  return '先勾选账号，再批量带走'
})
const selectionHintText = computed(() => (
  selectedAccountIds.value.length
    ? '批量动作不在当前页展开，统一带去批量发布页或养号中心。'
    : selectedAccount.value?.id
      ? '未勾选时会默认使用当前聚焦账号；如需批量处理，请先勾选多个账号。'
      : '支持搜索、筛选和点行看详情，再决定批量带走谁。'
))

const isPrivateLikeIp = (value) => {
  const text = String(value || '').trim()
  return !text || text.startsWith('10.') || text.startsWith('127.') || text.startsWith('192.168.') || /^172\.(1[6-9]|2\d|3[0-1])\./.test(text)
}

const resolveCurrentProxyIp = (account) => {
  if (!account) return ''
  const direct = String(account.current_ip || '').trim()
  if (direct && !isPrivateLikeIp(direct)) return direct
  const history = Array.isArray(account.ip_history) ? account.ip_history : []
  const firstPublicHistory = history.find(item => !isPrivateLikeIp(item))
  if (firstPublicHistory) return String(firstPublicHistory).trim()
  return direct || String(account.current_runtime_ip || '').trim() || ''
}

const currentProxyIpDisplay = computed(() => resolveCurrentProxyIp(selectedAccount.value) || '待同步')

const normalizePublishedNoteRecovery = (payload = {}, accountId = null) => {
  const summary = payload?.summary && typeof payload.summary === 'object' ? payload.summary : {}
  const notes = Array.isArray(payload?.notes)
    ? payload.notes.map((item) => ({
      note_id: String(item?.note_id || '').trim(),
      title: String(item?.title || '').trim(),
      share_link: String(item?.share_link || '').trim(),
      last_seen_at: item?.last_seen_at || null,
    })).filter((item) => item.note_id)
    : []

  return {
    account_id: Number(payload?.account_id || accountId || 0),
    status: String(payload?.status || '').trim().toLowerCase(),
    needs_online_fallback: Boolean(payload?.needs_online_fallback),
    summary: {
      posted_count: Number(summary?.posted_count || 0),
      public_count: Number(summary?.public_count || 0),
      private_count: Number(summary?.private_count || 0),
      recovered_count: Number(summary?.recovered_count || 0),
    },
    notes,
    warnings: Array.isArray(payload?.warnings) ? payload.warnings.filter(Boolean) : [],
  }
}

const getPublishedRecoveryStatusMeta = (recovery) => {
  const status = String(recovery?.status || '').toLowerCase()
  if (status === 'complete') return { label: '离线完整', type: 'success' }
  if (status === 'partial') return { label: '部分恢复', type: 'warning' }
  if (status === 'summary_only') return { label: '仅恢复数量', type: 'warning' }
  if (status === 'empty') return { label: '暂无已发', type: 'info' }
  if (status === 'cache_missing') return { label: '无离线缓存', type: 'info' }
  if (status === 'error') return { label: '恢复失败', type: 'danger' }
  return { label: '待恢复', type: 'info' }
}

const buildPublishedRecoveryHint = (recovery) => {
  if (!recovery) return '离线恢复还没加载。'
  if (recovery.status === 'complete') return `离线缓存已恢复 ${recovery.summary?.recovered_count || 0} 条公开笔记。`
  if (recovery.status === 'empty') return '离线缓存显示当前没有公开已发笔记。'
  if (recovery.status === 'summary_only') return `已确认至少发过 ${recovery.summary?.posted_count || 0} 篇，但还没拿到 noteId。`
  if (recovery.status === 'partial') return `已恢复 ${recovery.summary?.recovered_count || 0} 条笔记线索。`
  if (recovery.status === 'cache_missing') return '还没找到可用离线缓存。'
  if (recovery.status === 'error') return recovery.warnings?.[0] || '离线恢复失败，请稍后重试。'
  return '离线恢复已完成。'
}

const selectedPublishedRecoveryStatusMeta = computed(() => getPublishedRecoveryStatusMeta(selectedPublishedNoteRecovery.value))
const selectedPublishedRecoveryHint = computed(() => buildPublishedRecoveryHint(selectedPublishedNoteRecovery.value))

const isAccountSelected = (accountId) => selectedAccountIds.value.includes(Number(accountId))

const buildNextAccountTags = (account, categories = []) => {
  const editableTags = new Set(accountCustomCategories(account))
  const preservedTags = normalizeCategoryList(account?.tags || []).filter((item) => !editableTags.has(item))
  return normalizeCategoryList([...preservedTags, ...categories])
}

const replaceAccountInList = (updatedAccount) => {
  const normalizedId = Number(updatedAccount?.id)
  if (!Number.isFinite(normalizedId)) return
  accounts.value = accounts.value.map((item) => (
    Number(item.id) === normalizedId
      ? {
          ...item,
          ...updatedAccount,
          tags: Array.isArray(updatedAccount?.tags) ? updatedAccount.tags : item.tags,
        }
      : item
  ))
}

const saveSelectedAccountCategories = async () => {
  if (!selectedAccount.value?.id) return
  savingAccountCategories.value = true
  try {
    const nextTags = buildNextAccountTags(selectedAccount.value, customCategoryDraft.value)
    const updated = await updateAccountTags(selectedAccount.value.id, nextTags)
    replaceAccountInList(updated)
    customCategoryDraft.value = accountCustomCategories(updated)
    ElMessage.success('已保存账号分类')
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '保存账号分类失败'))
  } finally {
    savingAccountCategories.value = false
  }
}

const clearSelectedAccountCategories = async () => {
  customCategoryDraft.value = []
  await saveSelectedAccountCategories()
}

const toggleMultiSelectAccount = (accountId, checked = null) => {
  const normalizedId = Number(accountId)
  if (!Number.isFinite(normalizedId)) return
  const hasSelected = selectedAccountIds.value.includes(normalizedId)
  const nextChecked = typeof checked === 'boolean' ? checked : !hasSelected
  if (!nextChecked) {
    selectedAccountIds.value = selectedAccountIds.value.filter((item) => item !== normalizedId)
    return
  }
  selectedAccountIds.value = normalizeIdList([...selectedAccountIds.value, normalizedId])
}

const selectAllVisibleAccounts = () => {
  selectedAccountIds.value = normalizeIdList(filteredAccounts.value.map((item) => item.id))
}

const clearMultiSelection = () => {
  selectedAccountIds.value = []
}

const persistAccountOpsSelection = (accountIds = [], focusedId = null) => {
  writeStoredIds(STORAGE_KEYS.accountOpsPreselectedAccounts, normalizeIdList(accountIds))
  persistStoredValue(STORAGE_KEYS.accountOpsFocusedAccount, focusedId)
}

const goToAccountOps = (account = null) => {
  const ids = account?.id ? [Number(account.id)] : navigationTargetIds.value
  if (!ids.length) {
    ElMessage.warning('请先选择账号')
    return
  }
  const focusedId = account?.id ? Number(account.id) : Number(selectedAccount.value?.id || ids[0])
  persistAccountOpsSelection(ids, focusedId)
  router.push('/account-ops')
}

const goToBatchNurturing = (account = null) => {
  const ids = account?.id ? [Number(account.id)] : navigationTargetIds.value
  if (!ids.length) {
    ElMessage.warning('请先选择账号')
    return
  }
  writeStoredIds(STORAGE_KEYS.nurturePreselectedAccounts, normalizeIdList(ids))
  router.push('/nurturing')
}

const openAccountDrawer = async (account) => {
  if (!account?.id) return
  selectedAccountId.value = Number(account.id)
  drawerVisible.value = true
  await Promise.all([
    loadRuntimeHistory(selectedAccountId.value),
    loadPublishedNoteRecovery(selectedAccountId.value),
  ])
}

const handleRowClick = async (row) => {
  await openAccountDrawer(row)
}

const getRowClassName = ({ row }) => (Number(row?.id) === Number(selectedAccountId.value) ? 'is-focused-row' : '')

const loadRuntimeHistory = async (accountId) => {
  if (!accountId) return
  runtimeHistoryLoading.value = true
  try {
    const response = await fetchAccountRuntimeHistory(accountId)
    runtimeHistoryMap.value = {
      ...runtimeHistoryMap.value,
      [accountId]: Array.isArray(response?.bindings) ? response.bindings : [],
    }
  } catch {
    runtimeHistoryMap.value = {
      ...runtimeHistoryMap.value,
      [accountId]: [],
    }
  } finally {
    runtimeHistoryLoading.value = false
  }
}

const loadPublishedNoteRecovery = async (accountId) => {
  if (!accountId) return
  publishedNoteRecoveryLoading.value = true
  try {
    const response = await fetchAccountPublishedNotesRecovery(accountId)
    const normalized = normalizePublishedNoteRecovery(response, accountId)
    publishedNoteRecoveryMap.value = {
      ...publishedNoteRecoveryMap.value,
      [accountId]: normalized,
    }
    const target = accounts.value.find((item) => Number(item.id) === Number(accountId))
    if (target && Number(normalized.summary?.posted_count || 0) > Number(target.notes_count || 0)) {
      target.notes_count = Number(normalized.summary?.posted_count || 0)
    }
  } catch (error) {
    publishedNoteRecoveryMap.value = {
      ...publishedNoteRecoveryMap.value,
      [accountId]: normalizePublishedNoteRecovery({
        account_id: accountId,
        status: 'error',
        needs_online_fallback: true,
        warnings: [normalizeApiErrorMessage(error, '离线恢复已发笔记失败')],
      }, accountId),
    }
  } finally {
    publishedNoteRecoveryLoading.value = false
  }
}

const refreshPublishedNoteRecovery = async () => {
  if (!selectedAccount.value?.id) return
  await loadPublishedNoteRecovery(selectedAccount.value.id)
}

const syncSelectedAccount = async () => {
  if (!selectedAccount.value?.current_device_id) {
    ElMessage.error('当前账号没有可同步资料的设备')
    return
  }
  syncingSelectedAccount.value = true
  try {
    await runAccountProfileSync(selectedAccount.value.current_device_id)
    ElMessage.success('已触发当前账号资料同步')
    await loadWorkbench({ silent: true })
    await Promise.all([
      loadRuntimeHistory(selectedAccount.value.id),
      loadPublishedNoteRecovery(selectedAccount.value.id),
    ])
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '同步当前账号失败'))
  } finally {
    syncingSelectedAccount.value = false
  }
}

const handleSyncProfiles = async () => {
  syncingProfiles.value = true
  try {
    await runAccountProfileSync()
    ElMessage.success('已触发账号资料同步')
    await loadWorkbench({ silent: true })
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '同步资料失败'))
  } finally {
    syncingProfiles.value = false
  }
}

const ensureSelectedAccount = () => {
  if (!accounts.value.length) {
    selectedAccountId.value = null
    persistStoredValue(STORAGE_KEYS.selectedAccountId, '')
    drawerVisible.value = false
    return
  }
  const stored = Number(loadStoredValue(STORAGE_KEYS.selectedAccountId) || 0)
  const nextId = accounts.value.some(item => Number(item.id) === stored) ? stored : null
  selectedAccountId.value = nextId
  persistStoredValue(STORAGE_KEYS.selectedAccountId, nextId)
  if (nextId === null) {
    drawerVisible.value = false
  }
}

const loadWorkbench = async ({ silent = false } = {}) => {
  loading.value = !silent
  loadErrorText.value = ''
  try {
    const response = await fetchAccountOverview({ limit: 2000 })
    accounts.value = Array.isArray(response?.data?.accounts) ? response.data.accounts : []
    const visibleIds = new Set(accounts.value.map((item) => Number(item.id)).filter((item) => Number.isFinite(item)))
    selectedAccountIds.value = selectedAccountIds.value.filter((item) => visibleIds.has(Number(item)))
    overviewSummary.value = response?.data?.summary || {}
    if (response?.source === 'error' && response?.message) {
      loadErrorText.value = response.message
    }
    ensureSelectedAccount()
  } catch (error) {
    loadErrorText.value = normalizeApiErrorMessage(error, '账号工作台加载失败')
  } finally {
    loading.value = false
  }
}

const resetFilters = () => {
  searchKeyword.value = ''
  accountFilter.value = 'all'
  slotFilter.value = ''
  customCategoryFilter.value = ''
}

const syncTableHeight = () => {
  if (typeof window === 'undefined') return
  tableHeight.value = Math.max(240, Math.min(window.innerHeight - 448, 720))
}

watch(selectedAccountId, (nextId) => {
  persistStoredValue(STORAGE_KEYS.selectedAccountId, nextId)
})

watch(selectedAccount, (account) => {
  customCategoryDraft.value = accountCustomCategories(account)
}, { immediate: true })

onMounted(async () => {
  syncTableHeight()
  window.addEventListener('resize', syncTableHeight)
  await loadWorkbench()
})

onBeforeUnmount(() => {
  if (typeof window === 'undefined') return
  window.removeEventListener('resize', syncTableHeight)
})
</script>

<style scoped>
.account-workbench-page {
  display: grid;
  grid-template-rows: auto auto minmax(0, 1fr);
  gap: 16px;
  padding: 0 0 8px;
  min-height: 0;
  height: 100%;
  overflow: hidden;
}

.page-alert {
  margin: 0;
}

.toolbar-panel,
.selection-bar,
.table-panel {
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 26px;
  background: #ffffff;
  box-shadow: 0 16px 40px rgba(15, 23, 42, 0.035);
}

.toolbar-panel {
  display: grid;
  gap: 16px;
  padding: 20px;
}

.header-kicker {
  display: inline-flex;
  align-items: center;
  width: fit-content;
  min-height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #f3f4ef;
  color: #6b7786;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
}

.toolbar-overview {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  grid-column: 1 / -1;
}

.toolbar-overview__copy {
  display: grid;
  gap: 8px;
  min-width: 0;
}

.toolbar-overview__copy strong {
  color: #111111;
  font-size: 18px;
  line-height: 1.35;
}

.toolbar-overview__copy p {
  max-width: 720px;
  color: #6d7a89;
  font-size: 13px;
  line-height: 1.7;
}

.header-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 10px;
}

.toolbar-panel {
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: start;
}

.toolbar-main {
  min-width: 0;
  display: grid;
  gap: 12px;
}

.toolbar-search {
  max-width: 520px;
}

.toolbar-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.toolbar-side {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 10px;
}

.toolbar-select {
  width: 140px;
}

.toolbar-select--wide {
  width: 180px;
}

.filter-pill {
  border: 0;
  border-radius: 999px;
  background: #f3f4ef;
  color: #5f6d7d;
  padding: 9px 14px;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  transition: background 0.2s ease, color 0.2s ease;
}

.filter-pill.active {
  background: #b7ff2c;
  color: #111111;
}

.summary-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  padding-top: 2px;
  grid-column: 1 / -1;
}

.summary-chip,
.soft-chip {
  display: inline-flex;
  align-items: center;
  min-height: 34px;
  padding: 0 14px;
  border-radius: 999px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  background: #ffffff;
  color: #617081;
  font-size: 12px;
  font-weight: 700;
}

.summary-chip--strong,
.soft-chip--accent {
  background: rgba(183, 255, 44, 0.16);
  border-color: rgba(183, 255, 44, 0.22);
  color: #111111;
}

.selection-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 14px 18px;
}

.selection-bar.is-active {
  border-color: rgba(183, 255, 44, 0.22);
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.96), rgba(247, 251, 235, 0.96));
}

.selection-bar__copy {
  min-width: 0;
}

.selection-bar strong,
.panel-title,
.drawer-section__head strong {
  color: #111111;
}

.selection-bar strong {
  display: block;
  font-size: 16px;
  line-height: 1.3;
}

.selection-bar p,
.panel-subtitle,
.drawer-section__head span,
.stack-cell span,
.history-row p,
.history-row__meta span,
.history-row__meta a,
.drawer-header__copy span,
.detail-card span,
.muted-inline {
  margin: 4px 0 0;
  color: #6d7a89;
  font-size: 13px;
  line-height: 1.6;
}

.selection-actions,
.panel-head__meta,
.row-actions,
.drawer-header__tags,
.drawer-status-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.table-panel {
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: 18px 18px 20px;
}

.panel-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  margin-bottom: 14px;
}

.panel-title {
  font-size: 18px;
  font-weight: 700;
  line-height: 1.3;
}

.table-shell {
  min-height: 0;
  flex: 1;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 22px;
  overflow: hidden;
  background: #ffffff;
}

.table-shell :deep(.el-table) {
  --el-table-border-color: rgba(17, 24, 39, 0.06);
  --el-table-header-bg-color: #fbfbf8;
  --el-table-tr-bg-color: #ffffff;
  --el-table-row-hover-bg-color: #fbfcf8;
  color: #18212b;
}

.table-shell :deep(.el-table th.el-table__cell) {
  color: #6b7786;
  font-weight: 700;
  font-size: 12px;
}

.table-shell :deep(.el-table .is-focused-row td.el-table__cell) {
  background: rgba(183, 255, 44, 0.08) !important;
}

.selection-cell {
  display: flex;
  justify-content: center;
}

.account-cell {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.account-cell__avatar,
.drawer-header__avatar {
  flex: 0 0 auto;
  border-radius: 18px;
  overflow: hidden;
  background: linear-gradient(135deg, #eef1f4, #dde3e9);
  display: grid;
  place-items: center;
  color: #111111;
  font-weight: 700;
}

.account-cell__avatar {
  width: 44px;
  height: 44px;
}

.drawer-header__avatar {
  width: 62px;
  height: 62px;
  font-size: 24px;
}

.account-cell__avatar img,
.drawer-header__avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.account-cell__copy {
  min-width: 0;
  display: grid;
  gap: 2px;
}

.account-cell__copy strong,
.stack-cell strong,
.drawer-header__copy strong,
.detail-card strong,
.history-row strong {
  color: #111111;
}

.account-cell__copy strong {
  font-size: 14px;
  line-height: 1.35;
}

.account-cell__copy span {
  color: #586574;
  font-size: 13px;
  line-height: 1.4;
}

.account-cell__copy small {
  color: #8792a1;
  font-size: 12px;
  line-height: 1.4;
}

.stack-cell,
.status-cell,
.drawer-header__copy {
  display: grid;
  gap: 4px;
}

.status-cell {
  justify-items: start;
}

.row-actions {
  justify-content: flex-end;
}

.category-chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.inline-category-chip {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  background: rgba(183, 255, 44, 0.14);
  color: #111111;
  font-size: 12px;
  font-weight: 700;
}

.inline-category-chip--muted {
  background: #f3f4ef;
  color: #6d7a89;
}

.drawer-header {
  display: flex;
  align-items: center;
  gap: 14px;
}

.drawer-header__copy {
  min-width: 0;
}

.drawer-header__copy strong {
  font-size: 20px;
  line-height: 1.2;
}

.drawer-section {
  display: grid;
  gap: 12px;
  padding: 0 0 18px;
  border-bottom: 1px solid rgba(17, 24, 39, 0.06);
  margin-bottom: 18px;
}

.drawer-section:last-child {
  border-bottom: 0;
  margin-bottom: 0;
  padding-bottom: 0;
}

.drawer-section__head {
  display: grid;
  gap: 4px;
}

.drawer-action-grid {
  display: grid;
  gap: 10px;
}

.action-entry {
  width: 100%;
  text-align: left;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 18px;
  background: #fbfbf8;
  padding: 14px 16px;
  cursor: pointer;
  transition: border-color 0.2s ease, background 0.2s ease;
}

.action-entry:hover {
  border-color: rgba(17, 24, 39, 0.12);
  background: #f7f8f3;
}

.action-entry:disabled {
  cursor: not-allowed;
  opacity: 0.56;
}

.action-entry strong {
  display: block;
  margin-bottom: 4px;
  font-size: 14px;
  color: #111111;
}

.action-entry span {
  display: block;
  color: #6d7a89;
  font-size: 13px;
  line-height: 1.6;
}

.detail-grid,
.recovery-summary-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.detail-grid--single {
  grid-template-columns: 1fr;
}

.detail-card {
  display: grid;
  gap: 6px;
  padding: 14px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 18px;
  background: #fbfbf8;
}

.detail-card strong {
  font-size: 16px;
  line-height: 1.35;
}

.history-list {
  display: grid;
  gap: 10px;
}

.history-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  padding: 14px;
  border: 1px solid rgba(17, 24, 39, 0.06);
  border-radius: 18px;
  background: #fbfbf8;
}

.history-row--note {
  align-items: center;
}

.history-row__meta {
  display: grid;
  gap: 4px;
  justify-items: end;
  text-align: right;
}

.history-row__meta strong {
  font-size: 13px;
}

.history-row__meta a {
  color: #111111;
  text-decoration: none;
  font-weight: 700;
}

.category-editor-card {
  display: grid;
  gap: 12px;
}

.category-editor-field {
  display: grid;
  gap: 8px;
}

.category-editor-label {
  color: #5f6d7d;
  font-size: 12px;
  font-weight: 700;
}

@media (min-width: 1281px) {
  .header-actions {
    justify-content: flex-end;
  }
}

@media (max-width: 1280px) {
  .toolbar-overview,
  .selection-bar,
  .panel-head,
  .history-row {
    flex-direction: column;
    align-items: flex-start;
  }

  .toolbar-panel {
    grid-template-columns: 1fr;
  }

  .header-actions,
  .toolbar-side,
  .selection-actions,
  .row-actions,
  .panel-head__meta,
  .drawer-status-row {
    justify-content: flex-start;
  }

  .toolbar-search {
    max-width: none;
  }
}

@media (max-width: 820px) {
  .detail-grid,
  .recovery-summary-grid {
    grid-template-columns: 1fr;
  }

  .toolbar-panel {
    grid-template-columns: 1fr;
  }
}
</style>

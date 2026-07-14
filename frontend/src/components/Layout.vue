<template>
  <div class="moyunteng-shell" :class="[{ 'route-focus': isFocusMode }, currentRouteClass]">
    <div class="shell-ambient shell-ambient--one" aria-hidden="true"></div>
    <div class="shell-ambient shell-ambient--two" aria-hidden="true"></div>

    <header class="shell-appbar">
      <div class="shell-appbar__left">
        <button v-if="isMobileRailMode" type="button" class="shell-menu shell-menu--appbar" @click="toggleMobileRail">
          <span></span>
          <span></span>
          <span></span>
        </button>
        <button type="button" class="shell-brand shell-brand--top" @click="openRoute('/overview')">
          <span class="shell-brand__mark" aria-hidden="true">
            <svg viewBox="0 0 64 64" class="shell-brand__logo" xmlns="http://www.w3.org/2000/svg">
              <defs>
                <linearGradient id="yunzhen-brand-bg" x1="10" y1="8" x2="54" y2="58" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#111827" />
                  <stop offset="1" stop-color="#0b1220" />
                </linearGradient>
                <linearGradient id="yunzhen-brand-accent" x1="18" y1="16" x2="51" y2="47" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#86efac" />
                  <stop offset="1" stop-color="#7dd3fc" />
                </linearGradient>
              </defs>
              <rect width="64" height="64" rx="18" fill="url(#yunzhen-brand-bg)" />
              <rect x="7" y="7" width="50" height="50" rx="15" fill="rgba(255,255,255,0.04)" stroke="rgba(255,255,255,0.08)" />
              <rect x="18" y="16" width="16" height="6" rx="3" fill="#e5fff5" />
              <rect x="15" y="25" width="24" height="6" rx="3" fill="#f8fbff" />
              <rect x="11" y="34" width="28" height="6" rx="3" fill="#f8fbff" />
              <path d="M40 22.5H45.5" stroke="url(#yunzhen-brand-accent)" stroke-width="2.5" stroke-linecap="round" opacity="0.84" />
              <path d="M39 31.5H45.5" stroke="url(#yunzhen-brand-accent)" stroke-width="2.5" stroke-linecap="round" opacity="0.72" />
              <path d="M40 40.5H45.5" stroke="url(#yunzhen-brand-accent)" stroke-width="2.5" stroke-linecap="round" opacity="0.84" />
              <rect x="46" y="19" width="7" height="7" rx="2.2" fill="#86efac" />
              <rect x="43" y="28" width="7" height="7" rx="2.2" fill="#bbf7d0" />
              <rect x="46" y="37" width="7" height="7" rx="2.2" fill="#7dd3fc" />
            </svg>
          </span>
          <span class="shell-brand__copy">
            <strong>魔云腾</strong>
            <small>运营中台</small>
          </span>
        </button>
      </div>

      <div class="shell-appbar__title-wrap">
        <div class="shell-appbar__title">魔云腾</div>
        <div class="shell-appbar__subtitle">企业运营中台</div>
      </div>

      <div class="shell-appbar__actions">
        <button type="button" class="shell-appbar__button" @click="openRoute('/overview')">
          <el-icon><DataLine /></el-icon>
          <span>总览</span>
        </button>
        <button type="button" class="shell-appbar__button" @click="openRoute('/devices')">
          <el-icon><Monitor /></el-icon>
          <span>设备</span>
        </button>
        <button type="button" class="shell-appbar__icon" @click="refreshCurrentView">
          <el-icon><Refresh /></el-icon>
        </button>
        <button type="button" class="shell-appbar__icon shell-appbar__icon--text" @click="toggleFullscreenMode">⤢</button>
      </div>
    </header>

    <div
      class="shell-frame"
      :class="[
        {
          'is-mobile-nav': isMobileRailMode,
          'is-nav-open': isMobileRailOpen,
          'is-focus-route': isFocusMode,
          'is-nav-hidden': hideSidebarForImmersiveRoute
        },
        currentRouteClass
      ]"
    >
      <div v-if="isMobileRailMode && isMobileRailOpen" class="shell-backdrop" @click="closeMobileRail"></div>

      <aside v-show="isSidebarVisible" class="shell-sidebar">
        <div class="shell-sidebar__glow" aria-hidden="true"></div>
        <div class="shell-sidebar__label">导航</div>

        <nav class="shell-nav">
          <section v-for="section in navigationSections" :key="section.label" class="shell-nav__section">
            <div class="shell-nav__head">
              <span>{{ section.label }}</span>
            </div>

            <button
              v-for="item in section.items"
              :key="item.path"
              type="button"
              class="shell-nav__link"
              :class="{ active: isActive(item.path) }"
              :title="item.label"
              @click="openRoute(item.path)"
            >
              <span class="shell-nav__icon">
                <el-icon><component :is="item.icon" /></el-icon>
              </span>
              <span class="shell-nav__copy">
                <strong>{{ item.label }}</strong>
                <small>{{ item.caption }}</small>
              </span>
            </button>
          </section>
        </nav>

        <div class="shell-sidebar__footer">
          <button type="button" class="shell-profile" @click="openRoute('/overview')">
            <span class="shell-profile__avatar">管</span>
            <span class="shell-profile__copy">
              <strong>管理员</strong>
              <small>{{ liveStatusText }}</small>
            </span>
            <span class="shell-profile__action">
              <el-icon><Setting /></el-icon>
            </span>
          </button>
        </div>
      </aside>

      <section class="shell-stage">
        <header v-if="!hideTopbarForImmersiveRoute" class="shell-topbar">
          <div class="shell-topbar__main">
            <div class="shell-topbar__left">
              <div class="shell-route-copy">
                <span>{{ currentSection }}</span>
                <strong>{{ currentTitle }}</strong>
                <small v-if="topbarSubtitle">{{ topbarSubtitle }}</small>
              </div>
            </div>

            <div class="shell-topbar__right">
              <span class="shell-env-badge">正式环境</span>
              <div class="shell-live-pill">
                <span class="shell-live-pill__dot"></span>
                <span>{{ allSourcesHealthy ? '数据稳定' : liveStatusText }}</span>
              </div>
              <span class="shell-topbar__divider"></span>
              <button type="button" class="shell-notice">
                <span class="shell-notice__dot"></span>
                <el-icon><Bell /></el-icon>
              </button>
            </div>
          </div>
        </header>

        <main class="shell-body">
          <router-view />
        </main>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { fetchCloudInstances, fetchSlotTopology } from '../data/controlCenter'
import {
  ChatDotRound,
  DataAnalysis,
  DataLine,
  DocumentCopy,
  EditPen,
  FolderOpened,
  Histogram,
  Monitor,
  Opportunity,
  Platform,
  Bell,
  Refresh,
  Setting,
  User,
  Warning
} from '@element-plus/icons-vue'

const route = useRoute()
const router = useRouter()
const summary = ref({
  totalClouds: null,
  runningClouds: null,
  identifiedAccounts: null,
  mappedAccounts: null,
  runningAccounts: null,
  source: 'loading'
})
let summaryTimer = null
let viewportQuery = null
let viewportQueryHandler = null

const navigationSections = [
  {
    label: '核心操作',
    items: [
      { path: '/overview', label: '总览', caption: '今日', hint: '先看重点和风险。', icon: DataLine },
      { path: '/dashboard', label: '账号', caption: '运营', hint: '查看账号。', icon: User },
      { path: '/messages', label: '私信', caption: '回复', hint: '处理会话。', icon: ChatDotRound },
      { path: '/streaming', label: '投屏', caption: '接管', hint: '查看设备墙。', icon: Platform },
      { path: '/batch-register', label: '注册', caption: '批次', hint: '启动注册。', icon: DocumentCopy },
      { path: '/account-ops', label: '发布', caption: '下发', hint: '批量发布。', icon: Opportunity },
      { path: '/content-studio', label: '内容', caption: '工坊', hint: '生成内容。', icon: EditPen },
      { path: '/false-note-reports', label: '举报', caption: '核验', hint: '整理举报。', icon: Warning },
      { path: '/nurturing', label: '养号', caption: '节奏', hint: '推进养号。', icon: Opportunity }
    ]
  },
  {
    label: '资源支撑',
    items: [
      { path: '/devices', label: '云机', caption: '资源', hint: '管理云机。', icon: Monitor },
      { path: '/device-slots', label: '坑位', caption: '订单', hint: '维护设备坑位。', icon: Platform },
      { path: '/accounts', label: '资产', caption: '账号', hint: '查看账号。', icon: User },
      { path: '/tasks', label: '任务', caption: '执行', hint: '查看任务。', icon: DataAnalysis },
      { path: '/backups', label: '备份', caption: '恢复', hint: '管理备份。', icon: FolderOpened },
      { path: '/statistics', label: '数据', caption: '趋势', hint: '查看趋势。', icon: Histogram }
    ]
  }
]

const currentTitle = computed(() => route.meta.title || '魔云腾')
const currentSubtitle = computed(() => route.meta.subtitle || '设备、账号与任务统一运营')
const currentSection = computed(() => route.meta.section || '魔云腾')
const currentRouteClass = computed(() => route.name ? `route-${String(route.name).replace(/[^a-z0-9_-]/gi, '-').toLowerCase()}` : '')
const isFocusMode = computed(() => route.meta.workspaceMode === 'focus')
const isCompactHeader = computed(() => route.meta.headerMode === 'compact')
const topbarSubtitle = computed(() => isCompactHeader.value ? '' : currentSubtitle.value)
const hideTopbarForImmersiveRoute = computed(() => ['StreamingWall', 'ContentStudio'].includes(String(route.name || '')))
const hideSidebarForImmersiveRoute = computed(() => route.name === 'StreamingWall')
const isMobileRailMode = ref(false)
const isMobileRailOpen = ref(false)

const allSourcesHealthy = computed(() => summary.value.source === 'api')

const liveStatusText = computed(() => {
  if (summary.value.source === 'api') {
    return '在线'
  }
  if (summary.value.source === 'partial') {
    return '部分可用'
  }
  if (summary.value.source === 'loading') {
    return '同步中'
  }
  return '离线'
})

const isSidebarVisible = computed(() => {
  if (hideSidebarForImmersiveRoute.value) {
    return false
  }
  if (isMobileRailMode.value) {
    return isMobileRailOpen.value
  }
  return true
})

const cleanText = (value) => String(value ?? '').trim()
const REGISTRATION_RUNNER_CLOUD_RE = /^(?:xhs-reg-|import-reg-)/i

const formatMetric = (value) => {
  if (value === null || value === undefined) {
    return '--'
  }
  return new Intl.NumberFormat('zh-CN').format(Number(value || 0))
}

const accountSummaryKey = (item = {}) => {
  const uid = cleanText(item.xhs_user_id).toLowerCase()
  if (uid) {
    return `uid:${uid}`
  }

  const phone = cleanText(item.phone)
  if (phone) {
    return `phone:${phone}`
  }

  const fallback = item.id !== undefined && item.id !== null
    ? item.id
    : (cleanText(item.current_name || item.display_name || item.nickname) || 'unknown')
  return `account:${fallback}`
}

const hasVerifiedRuntimeAccount = (item = {}) => Boolean(cleanText(item.display_name) || cleanText(item.nickname))
const isRegistrationRunnerCloudName = (value) => REGISTRATION_RUNNER_CLOUD_RE.test(cleanText(value))

const toTimeRank = (value) => {
  if (!value) {
    return 0
  }

  const time = new Date(value).getTime()
  return Number.isFinite(time) ? time : 0
}

const shouldPreferCloudRow = (candidate = {}, current = {}) => {
  const candidateTuple = [
    candidate?.local_device?.id ? 1 : 0,
    candidate?.is_running ? 1 : 0,
    toTimeRank(candidate.last_seen_at),
    toTimeRank(candidate.started_at_provider),
    toTimeRank(candidate.created_at_provider),
    Number(candidate.id || 0)
  ]
  const currentTuple = [
    current?.local_device?.id ? 1 : 0,
    current?.is_running ? 1 : 0,
    toTimeRank(current.last_seen_at),
    toTimeRank(current.started_at_provider),
    toTimeRank(current.created_at_provider),
    Number(current.id || 0)
  ]

  for (let index = 0; index < candidateTuple.length; index += 1) {
    if (candidateTuple[index] === currentTuple[index]) {
      continue
    }
    return candidateTuple[index] > currentTuple[index]
  }

  return false
}

const cloudInventoryKey = (item = {}) => {
  const localDeviceId = item?.local_device?.id ?? item?.local_device_id
  if (localDeviceId !== undefined && localDeviceId !== null && localDeviceId !== '') {
    return `device:${localDeviceId}`
  }

  if (item?.is_running) {
    const providerId = cleanText(item.cloud_provider_id)
    if (providerId) {
      return `provider:${providerId}`
    }

    const cloudName = cleanText(item.cloud_name).toLowerCase()
    if (cloudName) {
      return `cloud:${cloudName}`
    }
  }

  return null
}

const buildCurrentCloudInventory = (items = []) => {
  const map = new Map()

  ;(items || []).forEach((item) => {
    const key = cloudInventoryKey(item)
    if (!key) {
      return
    }

    const current = map.get(key)
    if (!current || shouldPreferCloudRow(item, current)) {
      map.set(key, item)
    }
  })

  return [...map.values()]
}

const shouldCountCloudAccount = (cloud = {}) => {
  const account = cloud.current_account || {}
  const hasAccountIdentity = Boolean(account?.id !== undefined && account?.id !== null) || Boolean(cleanText(account.xhs_user_id))
  if (!hasAccountIdentity) {
    return false
  }

  const runtimeName = cloud?.local_device?.device_name || cloud?.cloud_name || ''
  if (isRegistrationRunnerCloudName(runtimeName) && !hasVerifiedRuntimeAccount(account)) {
    return false
  }

  return true
}

const isActive = (path) => route.path === path || route.path.startsWith(`${path}/`)

const openRoute = (path) => {
  closeMobileRail()
  if (route.path !== path) {
    router.push(path)
  }
}

const syncMobileRailMode = (matches) => {
  isMobileRailMode.value = matches
  if (!matches) {
    isMobileRailOpen.value = false
  }
}

const toggleMobileRail = () => {
  isMobileRailOpen.value = !isMobileRailOpen.value
}

const closeMobileRail = () => {
  isMobileRailOpen.value = false
}

const refreshCurrentView = () => {
  if (typeof window !== 'undefined') {
    window.location.reload()
  }
}

const toggleFullscreenMode = async () => {
  if (typeof document === 'undefined') {
    return
  }

  try {
    if (document.fullscreenElement) {
      await document.exitFullscreen?.()
      return
    }
    await document.documentElement.requestFullscreen?.()
  } catch (error) {
    console.warn('toggle fullscreen failed', error)
  }
}

const buildSummary = ({ clouds = [] } = {}, source = 'api') => {
  const currentClouds = buildCurrentCloudInventory(clouds)
  const totalClouds = currentClouds.length
  const runningClouds = currentClouds.filter((item) => item?.is_running).length
  const accountMap = new Map()
  const runningAccountMap = new Map()

  currentClouds.forEach((cloud) => {
    if (!shouldCountCloudAccount(cloud)) {
      return
    }

    const key = accountSummaryKey(cloud.current_account || {})
    if (!accountMap.has(key)) {
      accountMap.set(key, cloud.current_account)
    }

    if (cloud?.is_running && !runningAccountMap.has(key)) {
      runningAccountMap.set(key, cloud.current_account)
    }
  })

  const identifiedAccounts = accountMap.size
  const mappedAccounts = runningAccountMap.size

  return {
    totalClouds,
    runningClouds,
    identifiedAccounts,
    mappedAccounts,
    runningAccounts: mappedAccounts,
    source
  }
}

const loadSummary = async () => {
  try {
    const [cloudResult, slotResult] = await Promise.all([
      fetchCloudInstances(),
      fetchSlotTopology()
    ])

    const clouds = cloudResult.items || []
    const slots = slotResult.items || []
    const resolvedSource = cloudResult.source === 'api' && slotResult.source === 'api'
      ? 'api'
      : (clouds.length || slots.length ? 'partial' : 'error')

    summary.value = buildSummary({ clouds, slots }, resolvedSource)
  } catch (error) {
    console.warn('load summary failed', error)
    const hasPreviousSummary = [
      summary.value.totalClouds,
      summary.value.runningClouds,
      summary.value.identifiedAccounts,
      summary.value.mappedAccounts,
      summary.value.runningAccounts
    ].some((value) => value !== null && value !== undefined)
    if (hasPreviousSummary) {
      summary.value = {
        ...summary.value,
        source: 'partial'
      }
      return
    }
    summary.value = {
      totalClouds: null,
      runningClouds: null,
      identifiedAccounts: null,
      mappedAccounts: null,
      runningAccounts: null,
      source: 'loading'
    }
  }
}

onMounted(() => {
  if (typeof window !== 'undefined' && window.matchMedia) {
  viewportQuery = window.matchMedia('(max-width: 560px)')
    syncMobileRailMode(viewportQuery.matches)
    viewportQueryHandler = (event) => syncMobileRailMode(event.matches)
    if (typeof viewportQuery.addEventListener === 'function') {
      viewportQuery.addEventListener('change', viewportQueryHandler)
    } else if (typeof viewportQuery.addListener === 'function') {
      viewportQuery.addListener(viewportQueryHandler)
    }
  }

  loadSummary()
  summaryTimer = window.setInterval(loadSummary, 45000)
})

watch(() => route.fullPath, () => {
  closeMobileRail()
})

watch([isMobileRailMode, isMobileRailOpen], ([mobileMode, open]) => {
  if (typeof document === 'undefined') {
    return
  }

  document.body.style.overflow = mobileMode && open ? 'hidden' : ''
})

onBeforeUnmount(() => {
  if (summaryTimer) {
    window.clearInterval(summaryTimer)
  }

  if (viewportQuery && viewportQueryHandler) {
    if (typeof viewportQuery.removeEventListener === 'function') {
      viewportQuery.removeEventListener('change', viewportQueryHandler)
    } else if (typeof viewportQuery.removeListener === 'function') {
      viewportQuery.removeListener(viewportQueryHandler)
    }
  }

  if (typeof document !== 'undefined') {
    document.body.style.overflow = ''
  }
})
</script>

<style scoped>
.moyunteng-shell {
  position: relative;
  display: flex;
  flex-direction: column;
  min-height: 100vh;
  min-height: 100svh;
  height: 100svh;
  background: linear-gradient(180deg, #f5f7fb 0%, #f2f4f8 52%, #eef2f6 100%);
  color: #eef2f7;
  overflow: hidden;
}

.shell-ambient {
  position: fixed;
  inset: auto;
  border-radius: 999px;
  filter: blur(90px);
  pointer-events: none;
  z-index: 0;
  opacity: 0.42;
}

.shell-ambient--one {
  top: -80px;
  right: -40px;
  width: 320px;
  height: 320px;
  background: rgba(125, 211, 252, 0.28);
}

.shell-ambient--two {
  left: -40px;
  bottom: -60px;
  width: 280px;
  height: 280px;
  background: rgba(134, 239, 172, 0.2);
}

.shell-appbar {
  position: relative;
  z-index: 3;
  height: 68px;
  display: grid;
  grid-template-columns: auto 1fr auto;
  align-items: center;
  gap: 18px;
  padding: 0 22px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
  background: rgba(255,255,255,0.84);
  backdrop-filter: blur(24px);
}

.shell-appbar__left {
  display: flex;
  align-items: center;
  gap: 12px;
}

.shell-appbar__title-wrap {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.shell-appbar__subtitle {
  color: rgba(226, 232, 240, 0.72);
  font-size: 11px;
  font-weight: 600;
}

.shell-appbar__spacer {
  min-width: 0;
}

.shell-appbar__title {
  font-size: 15px;
  font-weight: 800;
  letter-spacing: -0.02em;
  color: #eef2f7;
}

.shell-appbar__actions {
  justify-self: end;
  display: flex;
  align-items: center;
  gap: 8px;
}

.shell-appbar__button,
.shell-appbar__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 34px;
  padding: 0 14px;
  border-radius: 8px;
  border: 1px solid rgba(32, 36, 33, 0.1);
  background: rgba(255,255,255,0.96);
  color: #eef2f7;
  cursor: pointer;
  font-size: 11px;
  font-weight: 700;
  transition: transform 160ms ease, border-color 160ms ease, box-shadow 160ms ease, background-color 160ms ease;
}

.shell-appbar__icon {
  width: 34px;
  padding: 0;
}

.shell-appbar__icon--text {
  font-size: 16px;
  font-weight: 600;
}

.shell-appbar__button:hover,
.shell-appbar__icon:hover {
  transform: translateY(-1px);
  border-color: rgba(32, 36, 33, 0.2);
  box-shadow: 0 12px 24px -20px rgba(32, 36, 33, 0.44);
}

.shell-frame {
  position: relative;
  z-index: 2;
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: 308px minmax(0, 1fr);
  overflow: hidden;
}

.shell-frame.is-nav-hidden {
  grid-template-columns: minmax(0, 1fr);
}

.shell-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(24, 24, 27, 0.24);
  backdrop-filter: blur(10px);
  z-index: 70;
}

.shell-sidebar {
  position: sticky;
  top: 0;
  height: calc(100vh - 68px);
  height: calc(100svh - 68px);
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding: 18px 0 18px;
  border-right: 1px solid rgba(148, 163, 184, 0.12);
  background: rgba(255,255,255,0.84);
  backdrop-filter: blur(22px);
  overflow: hidden;
  z-index: 30;
}

.shell-sidebar__glow {
  position: absolute;
  top: -40px;
  left: -24px;
  width: 220px;
  height: 220px;
  border-radius: 999px;
  background: radial-gradient(circle, rgba(31, 122, 104, 0.1) 0%, rgba(31, 122, 104, 0.03) 48%, transparent 78%);
  filter: blur(16px);
  pointer-events: none;
}

.shell-sidebar__label {
  margin: 0 0 0 22px;
  width: fit-content;
  min-height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.16);
  background: rgba(255,255,255,0.84);
  color: rgba(226, 232, 240, 0.72);
  font-size: 11px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
}

.shell-brand {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 66px;
  padding: 0 24px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: inherit;
}

.shell-brand--top {
  min-height: 44px;
  padding: 0;
}

.shell-brand__mark {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  flex: 0 0 40px;
  border-radius: 12px;
  box-shadow: 0 16px 32px -22px rgba(15, 23, 42, 0.52);
}

.shell-brand__logo {
  width: 100%;
  height: 100%;
  display: block;
}

.shell-brand__copy {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.shell-brand__copy strong {
  font-size: 16px;
  font-weight: 800;
  line-height: 1.05;
  letter-spacing: 0;
}

.shell-brand__copy small {
  color: #a1a1aa;
  font-size: 9px;
  font-weight: 800;
  letter-spacing: 0.18em;
}

.shell-nav {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 0 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.shell-nav__section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.shell-nav__head {
  padding: 0 12px 2px;
}

.shell-nav__head span {
  display: block;
  color: rgba(226, 232, 240, 0.64);
  font-size: 11px;
  font-weight: 800;
  letter-spacing: 0;
}

.shell-nav__link {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 58px;
  padding: 0 14px;
  border-radius: 16px;
  border: 1px solid transparent;
  background: transparent;
  color: #475569;
  cursor: pointer;
  text-align: left;
  transition: transform 180ms ease, background-color 180ms ease, border-color 180ms ease, color 180ms ease, box-shadow 180ms ease;
}

.shell-nav__link:hover {
  background: rgba(255,255,255,0.96);
  border-color: rgba(148, 163, 184, 0.16);
  color: #eef2f7;
}

.shell-nav__link.active {
  background: linear-gradient(135deg, #0f172a, #1e293b);
  border-color: rgba(15, 23, 42, 0.9);
  color: #ffffff;
  box-shadow: 0 20px 38px -24px rgba(15, 23, 42, 0.6);
}

.shell-nav__icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 18px;
  opacity: 0.75;
  flex-shrink: 0;
}

.shell-nav__link.active .shell-nav__icon {
  opacity: 1;
}

.shell-nav__copy strong {
  display: block;
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0;
}

.shell-nav__copy small {
  display: block;
  margin-top: 4px;
  color: currentColor;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0;
  opacity: 0.58;
}

.shell-sidebar__footer {
  padding: 0 18px;
}

.shell-profile {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 58px;
  padding: 0 12px;
  border-radius: 10px;
  border: 1px solid rgba(148, 163, 184, 0.12);
  background: rgba(255, 255, 255, 0.78);
  color: inherit;
  cursor: pointer;
  text-align: left;
}

.shell-profile__avatar {
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 8px;
  background: rgba(255,255,255,0.92);
  border: 1px solid rgba(31, 122, 104, 0.12);
  color: #cfe5ff;
  font-size: 10px;
  font-weight: 700;
  flex: 0 0 38px;
}

.shell-profile__copy {
  min-width: 0;
  flex: 1;
}

.shell-profile__copy strong {
  display: block;
  font-size: 13px;
  font-weight: 700;
  color: #eef2f7;
}

.shell-profile__copy small {
  display: block;
  margin-top: 3px;
  color: rgba(226, 232, 240, 0.64);
  font-size: 10px;
  font-weight: 600;
}

.shell-profile__action {
  color: #a1a1aa;
  display: grid;
  place-items: center;
}

.shell-stage {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: linear-gradient(180deg, rgba(255,255,255,0.72), rgba(245,247,250,0.96));
}

.shell-topbar {
  min-height: 72px;
  height: 72px;
  padding: 0 28px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
  background: rgba(255,255,255,0.92);
  backdrop-filter: blur(20px);
}

.shell-topbar__main {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 20px;
}

.shell-topbar__left,
.shell-topbar__right {
  display: flex;
  align-items: center;
  gap: 12px;
}

.shell-route-copy {
  min-width: 0;
  display: grid;
  grid-template-columns: auto auto minmax(0, 1fr);
  align-items: baseline;
  gap: 9px;
}

.shell-route-copy span {
  color: rgba(226, 232, 240, 0.64);
  font-size: 11px;
  font-weight: 800;
}

.shell-route-copy strong {
  color: #eef2f7;
  font-size: 20px;
  line-height: 1;
  font-weight: 800;
  letter-spacing: -0.02em;
}

.shell-route-copy small {
  min-width: 0;
  max-width: 58ch;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: rgba(226, 232, 240, 0.64);
  font-size: 12px;
  font-weight: 600;
}

.shell-env-badge {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid rgba(148, 163, 184, 0.12);
  background: rgba(255,255,255,0.96);
  color: rgba(226, 232, 240, 0.64);
  font-size: 11px;
  font-weight: 900;
  letter-spacing: 0;
}

.shell-live-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 34px;
  padding: 0 14px;
  border-radius: 999px;
  border: 1px solid rgba(31, 122, 104, 0.18);
  background: rgba(138, 180, 255, 0.12);
  color: #cfe5ff;
  font-size: 11px;
  font-weight: 800;
}

.shell-live-pill__dot {
  width: 9px;
  height: 9px;
  border-radius: 999px;
  background: #2aa889;
  box-shadow: 0 0 0 4px rgba(42, 168, 137, 0.12);
}

.shell-topbar__divider {
  width: 1px;
  height: 20px;
  background: rgba(32, 36, 33, 0.1);
}

.shell-notice {
  position: relative;
  display: grid;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 999px;
  border: 1px solid transparent;
  background: transparent;
  color: rgba(226, 232, 240, 0.64);
  cursor: pointer;
}

.shell-notice__dot {
  position: absolute;
  top: 8px;
  right: 8px;
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: #f43f5e;
  box-shadow: 0 0 8px rgba(244, 63, 94, 0.4);
}

.shell-menu {
  display: none;
  width: 38px;
  height: 38px;
  border-radius: 12px;
  border: 1px solid rgba(148, 163, 184, 0.18);
  background: rgba(255,255,255,0.92);
  padding: 0;
}

.shell-menu--appbar {
  display: none;
}

.shell-menu span {
  display: block;
  width: 16px;
  height: 2px;
  margin: 4px auto;
  border-radius: 999px;
  background: #eef2f7;
}

.shell-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 26px 28px 28px;
}

.shell-body > * {
  width: min(1600px, 100%);
  min-width: 0;
  min-height: 100%;
}

@media (max-width: 1180px) {
  .shell-appbar {
    padding-inline: 16px;
  }

  .shell-topbar {
    padding-inline: 20px;
  }

  .shell-body {
    padding-inline: 20px;
  }
}

@media (max-width: 1100px) {
  .shell-appbar {
    padding-inline: 12px;
  }

  .shell-appbar__title {
    font-size: 11px;
  }

  .shell-appbar__actions {
    gap: 6px;
  }

  .shell-frame {
    grid-template-columns: 84px minmax(0, 1fr);
  }

  .shell-sidebar {
    position: sticky;
    top: 0;
    left: auto;
    bottom: auto;
    width: auto;
    height: calc(100vh - 48px);
    height: calc(100svh - 48px);
    padding: 10px 0 12px;
    border: 0;
    border-right: 1px solid rgba(32, 36, 33, 0.08);
    border-radius: 0;
    box-shadow: none;
    z-index: 30;
  }

  .shell-sidebar__label,
  .shell-brand__copy,
  .shell-nav__head,
  .shell-nav__copy,
  .shell-profile__copy,
  .shell-profile__action {
    display: none;
  }

  .shell-brand {
    min-height: 52px;
    padding: 0;
    justify-content: center;
  }

  .shell-brand__mark {
    width: 36px;
    height: 36px;
    flex-basis: 36px;
    border-radius: 12px;
  }

  .shell-nav {
    padding: 0 10px 8px;
    gap: 14px;
  }

  .shell-nav__section {
    gap: 8px;
  }

  .shell-nav__link {
    min-height: 46px;
    padding: 0;
    justify-content: center;
    border-radius: 10px;
  }

  .shell-nav__icon {
    width: 20px;
    height: 20px;
    opacity: 0.9;
  }

  .shell-sidebar__footer {
    padding: 0 10px;
  }

  .shell-profile {
    min-height: 46px;
    padding: 0;
    justify-content: center;
    border-radius: 10px;
  }

  .shell-profile__avatar {
    width: 30px;
    height: 30px;
    flex-basis: 30px;
    border-radius: 10px;
    font-size: 9px;
  }

  .shell-menu {
    display: none;
  }

  .shell-topbar {
    min-height: 56px;
    height: 56px;
    padding-inline: 14px;
  }

  .shell-route-copy {
    grid-template-columns: auto auto;
  }

  .shell-route-copy small {
    display: none;
  }

  .shell-env-badge {
    min-height: 30px;
    padding-inline: 10px;
    font-size: 10px;
    letter-spacing: 0;
  }

  .shell-topbar__right {
    gap: 8px;
  }

  .shell-live-pill {
    min-height: 30px;
    padding-inline: 10px;
    font-size: 10px;
  }

  .shell-topbar__divider {
    display: none;
  }

  .shell-body {
    padding: 12px 14px 14px;
  }

  .shell-body > * {
    min-width: 0;
    width: 100%;
  }
}

@media (max-width: 560px) {
  .shell-appbar {
    grid-template-columns: auto 1fr auto;
    gap: 8px;
    height: 58px;
    padding-inline: 10px;
  }

  .shell-env-badge {
    display: none;
  }

  .shell-appbar__title {
    justify-self: start;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 13px;
  }

  .shell-appbar__subtitle,
  .shell-brand--top .shell-brand__copy {
    display: none;
  }

  .shell-appbar__button,
  .shell-appbar__icon {
    height: 30px;
    width: 30px;
    padding: 0;
    border-radius: 12px;
  }

  .shell-appbar__button span {
    display: none;
  }

  .shell-frame {
    grid-template-columns: minmax(0, 1fr);
  }

  .shell-sidebar {
    position: fixed;
    top: 78px;
    left: 10px;
    bottom: 10px;
    width: min(296px, calc(100vw - 20px));
    height: auto;
    padding: 12px 0 14px;
    border: 1px solid rgba(148, 163, 184, 0.18);
    border-radius: 22px;
    box-shadow: 0 28px 52px -32px rgba(0, 0, 0, 0.36);
    z-index: 80;
  }

  .shell-sidebar__label,
  .shell-profile__action {
    display: inline-flex;
  }

  .shell-nav__head {
    display: block;
  }

  .shell-brand__copy,
  .shell-profile__copy {
    display: flex;
  }

  .shell-nav__copy {
    display: block;
  }

  .shell-brand {
    min-height: 60px;
    padding: 0 20px;
    justify-content: flex-start;
  }

  .shell-brand__mark {
    width: 38px;
    height: 38px;
    flex-basis: 38px;
  }

  .shell-nav {
    padding: 0 12px 8px;
  }

  .shell-nav__section {
    gap: 6px;
  }

  .shell-nav__link {
    min-height: 48px;
    padding: 0 14px;
    justify-content: flex-start;
  }

  .shell-sidebar__footer {
    padding: 0 14px;
  }

  .shell-profile {
    min-height: 54px;
    padding: 0 12px;
    justify-content: flex-start;
  }

  .shell-profile__avatar {
    width: 32px;
    height: 32px;
    flex-basis: 32px;
  }

  .shell-appbar {
    height: 56px;
    padding-inline: 8px;
  }

  .shell-menu--appbar {
    display: inline-block;
  }

  .shell-topbar {
    min-height: 48px;
    height: 48px;
    padding-inline: 8px;
  }

  .shell-route-copy {
    gap: 7px;
  }

  .shell-route-copy span {
    display: none;
  }

  .shell-route-copy strong {
    max-width: 36vw;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 15px;
  }

  .shell-topbar__left,
  .shell-topbar__right {
    gap: 8px;
  }

  .shell-live-pill {
    min-height: 28px;
    padding-inline: 10px;
  }

  .shell-live-pill__dot {
    width: 8px;
    height: 8px;
  }

  .shell-notice {
    width: 30px;
    height: 30px;
  }

  .shell-menu {
    display: inline-block;
    width: 32px;
    height: 32px;
    border-radius: 12px;
  }

  .shell-body {
    padding: 8px;
  }
}
</style>

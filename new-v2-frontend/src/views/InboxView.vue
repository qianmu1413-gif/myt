<template>
  <div class="page stack">
    <section class="hero-stage">
      <article class="glass-panel">
        <div class="hero-copy">
          <span class="eyebrow">私信工作台 / 实时会话</span>
          <h1>先筛席位，再看会话，再看消息，不伪造发送功能。</h1>
          <p>
            现有后端只明确提供 workbench、seat detail、conversation messages 和 sync，所以核心动作只有同步与追踪；
            草稿区只做本地整理，不冒充已接入发送。
          </p>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="实时状态" title="消息通道" description="监听 /api/v1/ws/messages，有更新时刷新 workbench。" />
          <div class="button-row">
            <StatusPill :label="socketConnected ? '实时已连接' : '实时未连接'" :tone="socketConnected ? 'success' : 'warning'" />
            <span class="tag">席位 {{ filteredSeats.length }}</span>
            <span class="tag">会话 {{ conversations.length }}</span>
            <span class="tag">消息 {{ messages.length }}</span>
          </div>
          <p class="muted">当前席位 {{ activeSeatLabel }}</p>
        </div>
      </article>
    </section>

    <section class="metric-grid">
      <article class="metric-card">
        <span>全部席位</span>
        <strong>{{ summary.total_seats || 0 }}</strong>
        <small>待处理 {{ summary.actionable_seats || 0 }}</small>
      </article>
      <article class="metric-card">
        <span>运行中</span>
        <strong>{{ summary.running_seats || 0 }}</strong>
        <small>离线快照 {{ summary.offline_snapshot_seats || 0 }}</small>
      </article>
      <article class="metric-card">
        <span>通知记录</span>
        <strong>{{ summary.archived_only_seats || 0 }}</strong>
        <small>由 notification archive 驱动</small>
      </article>
      <article class="metric-card">
        <span>当前视图</span>
        <strong>{{ seatScope }}</strong>
        <small>{{ queueFilter }} / {{ sourceMode }}</small>
      </article>
    </section>

    <section class="page-grid" style="grid-template-columns:minmax(260px,0.78fr) minmax(300px,0.92fr) minmax(320px,1fr);">
      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="席位" title="账号席位" description="来源于 inbox/workbench，先按席位决定进入哪组会话。" />
          <div class="split-fields">
            <div class="field-stack">
              <label>搜索席位</label>
              <input v-model="search" placeholder="昵称 / 手机 / 预览内容" />
            </div>
            <div class="field-stack">
              <label>席位范围</label>
              <select v-model="seatScope">
                <option value="running">在线</option>
                <option value="all">全部</option>
                <option value="actionable">待处理</option>
                <option value="offline_snapshot">离线快照</option>
                <option value="notification_archive">通知记录</option>
              </select>
            </div>
          </div>
          <div class="compact-list">
            <article
              v-for="seat in filteredSeats"
              :key="seat.account_id"
              class="compact-row"
              :style="selectedSeat?.account_id === seat.account_id ? 'box-shadow: inset 0 0 0 1px rgba(45,91,255,0.32); background: rgba(45,91,255,0.08);' : ''"
              @click="selectSeat(seat)"
              style="cursor:pointer;"
            >
              <header>
                <div class="inbox-row-title">
                  <img :src="seatAvatarUrl(seat)" :alt="seatName(seat)" class="inbox-avatar" referrerpolicy="no-referrer" />
                  <div>
                    <StatusPill :label="seatStatusLabel(seat)" :tone="seatStatus(seat) === 'online' ? 'success' : 'warning'" />
                    <strong>{{ seatName(seat) }}</strong>
                    <small>{{ seat.xhs_user_id || seat.seat_scope_label || '未识别账号' }}</small>
                  </div>
                </div>
                <small>{{ seat.unread_real_count || seat.unread_notification_count || 0 }} 未读</small>
              </header>
              <p>{{ seat.latest_real_preview || seat.latest_preview || '暂无预览' }}</p>
            </article>
          </div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="会话" title="会话队列" description="选中席位后再拉 conversations，并允许切 source / queue。" />
          <div class="split-fields">
            <div class="field-stack">
              <label>sourceMode</label>
              <select v-model="sourceMode">
                <option value="all">all</option>
                <option value="database">database</option>
                <option value="notification">notification</option>
              </select>
            </div>
            <div class="field-stack">
              <label>queueFilter</label>
              <select v-model="queueFilter">
                <option value="all">all</option>
                <option value="pending_reply">pending_reply</option>
                <option value="overdue">overdue</option>
                <option value="today">today</option>
                <option value="follow_up">follow_up</option>
                <option value="archive">archive</option>
              </select>
            </div>
          </div>
          <div class="button-row">
            <button class="ghost-button" @click="syncAll">同步全部</button>
            <button class="ghost-button" @click="syncNotifications">同步通知</button>
          </div>
          <div class="tag-row">
            <span class="tag" v-for="item in queueSummaryItems" :key="item.key">{{ item.label }} {{ item.count }}</span>
          </div>
          <div v-if="conversations.length" class="compact-list">
            <article
              v-for="conversation in conversations"
              :key="conversation.id"
              class="compact-row"
              :style="selectedConversation?.id === conversation.id ? 'box-shadow: inset 0 0 0 1px rgba(45,91,255,0.32); background: rgba(45,91,255,0.08);' : ''"
              @click="selectConversation(conversation)"
              style="cursor:pointer;"
            >
              <header>
                <div class="inbox-row-title">
                  <img :src="conversationAvatarUrl(conversation)" :alt="conversationName(conversation)" class="inbox-avatar" referrerpolicy="no-referrer" />
                  <strong>{{ conversationName(conversation) }}</strong>
                </div>
                <small>{{ conversation.unread_count || 0 }} 未读</small>
              </header>
              <p>{{ conversation.last_message_text || '暂无正文' }}</p>
            </article>
          </div>
          <div v-else class="empty-state">先选左侧席位，再查看会话。</div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="消息" title="消息明细与草稿" description="消息来自 conversation/messages；右侧草稿只保存在本地。" />
          <div v-if="messages.length" class="compact-list">
            <article v-for="message in messages" :key="message.id || `${message.created_at}-${message.message_text}`" class="compact-row">
              <header>
                <div class="inbox-row-title">
                  <img :src="messageAvatarUrl(message)" :alt="message.sender_name || '消息'" class="inbox-avatar inbox-avatar--small" referrerpolicy="no-referrer" />
                  <strong>{{ message.sender_name || message.sender_type || '消息' }}</strong>
                </div>
                <small>{{ formatDateTime(message.created_at || message.sent_at || message.updated_at) }}</small>
              </header>
              <p>{{ message.message_text || message.content || message.text || '无正文' }}</p>
            </article>
          </div>
          <div v-else class="empty-state">先选中间会话，再看消息。</div>
          <div class="field-stack">
            <label>本地草稿</label>
            <textarea v-model="draft" placeholder="这里仅供整理回复思路，不代表已接入发送能力。" />
          </div>
          <div class="button-row">
            <button class="ghost-button" @click="saveDraft">保存草稿</button>
            <button class="ghost-button" @click="copySummary" :disabled="!selectedSeat || !selectedConversation">复制会话摘要</button>
          </div>
        </div>
      </article>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import SectionHeader from '../components/SectionHeader.vue'
import StatusPill from '../components/StatusPill.vue'
import {
  fetchInboxConversationMessages,
  fetchInboxSeatDetail,
  fetchInboxWorkbench,
  syncInboxAll,
  syncInboxNotifications
} from '../api/inbox'
import { useSocket } from '../composables/useSocket'
import { formatDateTime } from '../lib/format'

const workbench = ref({ summary: {}, seats: [] })
const seatDetail = ref({ seat: null, queue_counts: {}, conversations: [] })
const conversationPayload = ref({ conversation: null, messages: [] })
const search = ref('')
const seatScope = ref('running')
const sourceMode = ref('all')
const queueFilter = ref('all')
const selectedSeat = ref(null)
const selectedConversation = ref(null)
const draft = ref('')
const draftStoreKey = 'moyunteng-v2-inbox-drafts'

const socket = useSocket(
  () => {
    const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
    return `${protocol}://${window.location.host}/api/v1/ws/messages`
  },
  {
    onMessage: async (payload) => {
      if (payload?.type === 'messages_update' && payload?.data?.changed) {
        await refreshWorkbench()
      }
    }
  }
)

const socketConnected = computed(() => socket.isConnected.value)
const summary = computed(() => workbench.value.summary || {})
const activeSeatLabel = computed(() => {
  return selectedSeat.value?.account_name || selectedSeat.value?.display_name || '未选择'
})

const normalizeAssetUrl = (url) => {
  const value = String(url || '').trim()
  if (!value) return ''
  if (value.startsWith('//')) return `https:${value}`
  if (value.startsWith('http://')) return value.replace(/^http:\/\//i, 'https://')
  return value
}

const isXhsAssetUrl = (url) => {
  try {
    const parsed = new URL(normalizeAssetUrl(url), window.location.origin)
    return /(^|\.)(xhscdn|rednotecdn|xiaohongshu)\.com$/i.test(parsed.hostname)
  } catch {
    return false
  }
}

const fallbackAvatar = (label = '账号') => {
  const text = String(label || '账号').trim().slice(0, 2) || '账'
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(`
    <svg xmlns="http://www.w3.org/2000/svg" width="96" height="96" viewBox="0 0 96 96">
      <rect width="96" height="96" rx="24" fill="#101827"/>
      <text x="48" y="56" text-anchor="middle" fill="#F8FAFC" font-family="Arial, sans-serif" font-size="28" font-weight="700">${text}</text>
    </svg>
  `)}`
}

const resolveAvatarUrl = (...values) => {
  for (const value of values) {
    const normalized = normalizeAssetUrl(value)
    if (!normalized) continue
    if (normalized.startsWith('/api/') || normalized.startsWith('/message-assets/') || normalized.startsWith('data:') || normalized.startsWith('blob:')) {
      return normalized
    }
    if (isXhsAssetUrl(normalized)) {
      return `/api/v1/xhs-hotspots/image-proxy?url=${encodeURIComponent(normalized)}`
    }
    return normalized
  }
  return ''
}

const seatName = (seat) => seat?.account_name || seat?.display_name || seat?.nickname || seat?.xhs_user_id || `账号 ${seat?.account_id || ''}`
const conversationName = (conversation) => conversation?.peer_name || conversation?.title || conversation?.peer_user_id || `会话 ${conversation?.id || ''}`
const seatStatus = (seat) => (seat?.is_online || seat?.runtime?.is_account_online ? 'online' : 'offline')
const seatStatusLabel = (seat) => {
  if (seatStatus(seat) === 'online') return '在线'
  if (seat?.seat_type === 'notification_archive') return '通知记录'
  return '离线'
}
const seatAvatarUrl = (seat) => resolveAvatarUrl(seat?.avatar_url, seat?.avatar_local_path) || fallbackAvatar(seatName(seat))
const conversationAvatarUrl = (conversation) => resolveAvatarUrl(conversation?.peer_avatar_url, conversation?.peer_avatar_local_path) || fallbackAvatar(conversationName(conversation))
const messageAvatarUrl = (message) => {
  if (message?.is_incoming) {
    return resolveAvatarUrl(message?.sender_avatar_url, message?.sender_avatar_local_path, selectedConversation.value?.peer_avatar_url, selectedConversation.value?.peer_avatar_local_path)
      || fallbackAvatar(message?.sender_name || conversationName(selectedConversation.value))
  }
  return seatAvatarUrl(selectedSeat.value)
}

const filteredSeats = computed(() => {
  const keyword = search.value.trim().toLowerCase()
  return (workbench.value.seats || []).filter((seat) => {
    if (seatScope.value === 'running' && seatStatus(seat) !== 'online') return false
    if (seatScope.value === 'offline_snapshot' && !(seat.seat_type === 'offline_snapshot' || (seat.seat_type === 'running' && seatStatus(seat) !== 'online'))) return false
    if (seatScope.value === 'notification_archive' && seat.seat_type !== 'notification_archive') return false
    if (seatScope.value === 'actionable' && !seat.action_required) return false
    if (!keyword) return true
    return [
      seat.account_name,
      seat.display_name,
      seat.nickname,
      seat.xhs_user_id,
      seat.phone,
      seat.latest_real_preview,
      seat.latest_preview
    ].some((item) => String(item || '').toLowerCase().includes(keyword))
  })
})

const conversations = computed(() => seatDetail.value.conversations || [])
const messages = computed(() => conversationPayload.value.messages || [])
const queueSummaryItems = computed(() => {
  const counts = seatDetail.value.queue_counts || {}
  return [
    { key: 'all', label: 'all', count: counts.all || 0 },
    { key: 'pending_reply', label: 'pending', count: counts.pending_reply || 0 },
    { key: 'overdue', label: 'overdue', count: counts.overdue || 0 },
    { key: 'today', label: 'today', count: counts.today || 0 },
    { key: 'archive', label: 'archive', count: counts.archive || 0 }
  ]
})

const refreshWorkbench = async () => {
  workbench.value = await fetchInboxWorkbench({
    include_offline: true,
    include_notification_seats: true,
    search: search.value || undefined
  })
  const preferredSeat = filteredSeats.value.find((seat) => seatStatus(seat) === 'online' && seat.action_required)
    || filteredSeats.value.find((seat) => seatStatus(seat) === 'online')
    || filteredSeats.value[0]
  if (preferredSeat && selectedSeat.value?.account_id !== preferredSeat.account_id) {
    await selectSeat(preferredSeat)
  } else if (!preferredSeat) {
    selectedSeat.value = null
    seatDetail.value = { seat: null, queue_counts: {}, conversations: [] }
    selectedConversation.value = null
    conversationPayload.value = { conversation: null, messages: [] }
  }
}

const selectSeat = async (seat) => {
  selectedSeat.value = seat
  seatDetail.value = await fetchInboxSeatDetail(seat.account_id, {
    source_mode: sourceMode.value,
    queue: queueFilter.value,
    include_offline: true
  })
  selectedConversation.value = null
  conversationPayload.value = { conversation: null, messages: [] }
}

const selectConversation = async (conversation) => {
  selectedConversation.value = conversation
  conversationPayload.value = await fetchInboxConversationMessages(conversation.id, { limit: 300 })
  restoreDraft()
}

const syncAll = async () => {
  await syncInboxAll(selectedSeat.value?.device_id)
  await refreshWorkbench()
  if (selectedSeat.value) {
    await selectSeat(selectedSeat.value)
  }
}

const syncNotifications = async () => {
  await syncInboxNotifications(selectedSeat.value?.device_id)
  await refreshWorkbench()
  if (selectedSeat.value) {
    await selectSeat(selectedSeat.value)
  }
}

const draftKey = computed(() => {
  if (!selectedSeat.value || !selectedConversation.value) return ''
  return `seat:${selectedSeat.value.account_id}:conversation:${selectedConversation.value.id}`
})

const restoreDraft = () => {
  if (!draftKey.value) {
    draft.value = ''
    return
  }
  try {
    const raw = window.localStorage.getItem(draftStoreKey)
    const store = raw ? JSON.parse(raw) : {}
    draft.value = store[draftKey.value] || ''
  } catch {
    draft.value = ''
  }
}

const saveDraft = () => {
  if (!draftKey.value) return
  const raw = window.localStorage.getItem(draftStoreKey)
  const store = raw ? JSON.parse(raw) : {}
  store[draftKey.value] = draft.value
  window.localStorage.setItem(draftStoreKey, JSON.stringify(store))
}

const copySummary = async () => {
  const text = [
    `席位：${selectedSeat.value?.account_name || selectedSeat.value?.display_name || '--'}`,
    `会话：${selectedConversation.value?.peer_name || selectedConversation.value?.title || '--'}`,
    `最新消息：${selectedConversation.value?.last_message_text || '--'}`
  ].join('\n')
  if (navigator?.clipboard?.writeText) {
    await navigator.clipboard.writeText(text)
  }
}

watch([sourceMode, queueFilter], async () => {
  if (selectedSeat.value) {
    await selectSeat(selectedSeat.value)
  }
})

onMounted(async () => {
  socket.connect()
  await refreshWorkbench()
})
</script>

<style scoped>
.inbox-row-title {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 12px;
}

.inbox-row-title > div {
  min-width: 0;
}

.inbox-row-title strong,
.inbox-row-title small {
  display: block;
}

.inbox-avatar {
  width: 42px;
  height: 42px;
  flex: 0 0 42px;
  border-radius: 14px;
  object-fit: cover;
  background: rgba(15, 23, 42, 0.06);
  border: 1px solid rgba(15, 23, 42, 0.08);
}

.inbox-avatar--small {
  width: 32px;
  height: 32px;
  flex-basis: 32px;
  border-radius: 999px;
}
</style>

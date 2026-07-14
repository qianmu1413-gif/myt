<template>
  <div class="message-page message-center-page">
    <section class="message-header">
      <div class="message-header__main">
        <div class="message-header__eyebrow">私信工作台</div>
        <h2>先锁账号，再处理会话，再写回复。</h2>
        <p>按账号、会话和回复区分层处理，信息更清晰。</p>
      </div>

      <div class="message-header__actions">
        <el-button plain :loading="loadingWorkbench" @click="refreshWorkbench">
          <el-icon><Refresh /></el-icon>
          刷新
        </el-button>
        <el-button plain :loading="syncingNotification" @click="runNotificationSync">扫描通知</el-button>
        <el-button type="primary" :loading="syncingFull" @click="runFullSync">同步全部</el-button>
      </div>

      <div class="message-header__meta">
        <span class="message-chip">同步 {{ latestSyncText }}</span>
        <span class="message-chip" :class="realtimeConnected ? 'is-live' : 'is-muted'">
          {{ realtimeConnected ? '实时已连接' : '实时重连中' }}
        </span>
        <span class="message-chip">待处理 {{ summary.actionable_seats || 0 }}</span>
      </div>
    </section>

    <section class="message-toolbar">
      <div class="message-toolbar__main">
        <el-input v-model="searchKeyword" clearable placeholder="搜索账号、小红书号、席位、云机、会话内容">
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>

        <el-select v-model="sourceMode" class="message-source-select">
          <el-option label="真实私信" value="database" />
          <el-option label="通知记录" value="notification" />
          <el-option label="全部来源" value="all" />
        </el-select>

        <button type="button" class="toolbar-toggle" :class="{ active: includeOffline }" @click="includeOffline = !includeOffline">
          {{ includeOffline ? '含离线快照' : '仅运行中' }}
        </button>

        <button type="button" class="toolbar-toggle" :class="{ active: includeNotificationSeats }" @click="includeNotificationSeats = !includeNotificationSeats">
          {{ includeNotificationSeats ? '含通知记录' : '隐藏通知' }}
        </button>
      </div>

      <div class="message-scope-row">
        <button
          v-for="item in seatScopeOptions"
          :key="item.key"
          type="button"
          class="scope-chip"
          :class="{ active: seatScope === item.key }"
          @click="seatScope = item.key"
        >
          <strong>{{ item.label }}</strong>
          <span>{{ item.count }}</span>
        </button>
      </div>
    </section>

    <section class="message-workspace">
      <aside class="message-pane message-pane--seats">
        <div class="pane-head">
          <div>
            <span class="pane-kicker">席位</span>
            <h3>账号席位</h3>
            <p>先锁定要处理的账号席位，运行中、快照和通知记录分组展示。</p>
          </div>
          <span class="pane-counter">{{ filteredSeats.length }}</span>
        </div>

        <el-scrollbar class="pane-scroll">
          <div class="seat-group" v-if="runningSeats.length">
            <div class="seat-group__title">
              <strong>在线账号</strong>
              <span>{{ runningSeats.length }}</span>
            </div>
            <button
              v-for="seat in runningSeats"
              :key="seat.account_id"
              type="button"
              class="seat-item"
              :class="{ active: seat.account_id === selectedSeatId }"
              @click="selectedSeatId = seat.account_id"
            >
              <div class="seat-item__head">
                <el-avatar :size="42" :src="seatAvatarUrl(seat)">{{ getInitial(getSeatName(seat)) }}</el-avatar>
                <div class="seat-item__copy">
                  <div class="seat-item__title">
                    <strong>{{ getSeatName(seat) }}</strong>
                    <span>{{ formatMessageRelative(seat.latest_activity_at) }}</span>
                  </div>
                  <p>{{ seat.xhs_user_id || seat.phone || '未识别账号' }}</p>
                </div>
              </div>
              <div class="seat-item__chips">
                <span class="message-chip is-live">{{ getSeatStatusLabel(seat) }}</span>
                <span class="message-chip">{{ readableRuntimeName(seat.runtime?.slot_name) || '未分配席位' }}</span>
                <span class="message-chip">{{ seat.real_conversation_count }} 私信</span>
                <span v-if="seat.notification_conversation_count" class="message-chip is-muted">{{ seat.notification_conversation_count }} 记录</span>
                <span v-if="seat.unread_real_count" class="message-chip is-alert">{{ seat.unread_real_count }} 未读</span>
              </div>
              <small>{{ getSeatPreview(seat) }}</small>
            </button>
          </div>

          <div class="seat-group" v-if="offlineSeats.length">
            <div class="seat-group__title">
              <strong>离线快照</strong>
              <span>{{ offlineSeats.length }}</span>
            </div>
            <button
              v-for="seat in offlineSeats"
              :key="seat.account_id"
              type="button"
              class="seat-item seat-item--offline"
              :class="{ active: seat.account_id === selectedSeatId }"
              @click="selectedSeatId = seat.account_id"
            >
              <div class="seat-item__head">
                <el-avatar :size="42" :src="seatAvatarUrl(seat)">{{ getInitial(getSeatName(seat)) }}</el-avatar>
                <div class="seat-item__copy">
                  <div class="seat-item__title">
                    <strong>{{ getSeatName(seat) }}</strong>
                    <span>{{ formatMessageRelative(seat.latest_activity_at) }}</span>
                  </div>
                  <p>{{ seat.xhs_user_id || seat.phone || '未识别账号' }}</p>
                </div>
              </div>
              <div class="seat-item__chips">
                <span class="message-chip is-muted">{{ getSeatStatusLabel(seat) }}</span>
                <span class="message-chip is-muted">{{ seat.real_conversation_count }} 私信</span>
                <span v-if="seat.unread_real_count" class="message-chip is-alert">{{ seat.unread_real_count }} 待处理</span>
                <span v-if="seat.notification_conversation_count" class="message-chip is-muted">{{ seat.notification_conversation_count }} 记录</span>
              </div>
              <small>{{ getSeatPreview(seat) }}</small>
            </button>
          </div>

          <div class="seat-group" v-if="archiveOnlySeats.length">
            <div class="seat-group__title">
              <strong>通知记录</strong>
              <span>{{ archiveOnlySeats.length }}</span>
            </div>
            <button
              v-for="seat in archiveOnlySeats"
              :key="seat.account_id"
              type="button"
              class="seat-item seat-item--archive"
              :class="{ active: seat.account_id === selectedSeatId }"
              @click="selectedSeatId = seat.account_id"
            >
              <div class="seat-item__head">
                <el-avatar :size="42" :src="seatAvatarUrl(seat)">{{ getInitial(getSeatName(seat)) }}</el-avatar>
                <div class="seat-item__copy">
                  <div class="seat-item__title">
                    <strong>{{ getSeatName(seat) }}</strong>
                    <span>{{ formatMessageRelative(seat.latest_activity_at) }}</span>
                  </div>
                  <p>{{ seat.xhs_user_id || seat.phone || '未识别账号' }}</p>
                </div>
              </div>
              <div class="seat-item__chips">
                <span class="message-chip is-muted">{{ seat.notification_conversation_count }} 记录</span>
                <span v-if="seat.unread_notification_count" class="message-chip is-alert">{{ seat.unread_notification_count }} 未读</span>
              </div>
              <small>{{ getSeatPreview(seat) }}</small>
            </button>
          </div>

          <el-empty v-if="!filteredSeats.length" description="当前筛选下没有账号席位" :image-size="72" />
        </el-scrollbar>
      </aside>

      <section class="message-pane message-pane--conversations">
        <div class="pane-head">
          <div>
            <span class="pane-kicker">会话</span>
            <h3>会话列表</h3>
            <p>{{ selectedSeat ? `当前账号：${getSeatName(selectedSeat)}` : '先从左侧选择一个账号席位' }}</p>
          </div>
          <span class="pane-counter">{{ conversations.length }}</span>
        </div>

        <div v-if="selectedSeat" class="queue-filter-row">
          <button
            v-for="item in queueOptions"
            :key="item.key"
            type="button"
            class="queue-chip"
            :class="{ active: queueFilter === item.key }"
            @click="queueFilter = item.key"
          >
            <strong>{{ item.label }}</strong>
            <span>{{ item.count }}</span>
          </button>
        </div>

        <el-scrollbar class="pane-scroll">
          <div v-if="loadingSeatDetail" class="empty-shell">
            <strong>正在加载会话列表…</strong>
            <p>请稍候，系统正在读取当前账号的会话队列。</p>
          </div>
          <div v-else-if="selectedSeat && conversations.length" class="conversation-stack">
            <button
              v-for="conversation in conversations"
              :key="conversation.id"
              type="button"
              class="conversation-item"
              :class="{ active: conversation.id === selectedConversationId }"
              @click="selectedConversationId = conversation.id"
            >
              <el-avatar :size="40" :src="conversationAvatarUrl(conversation)">{{ getInitial(getConversationName(conversation)) }}</el-avatar>
              <div class="conversation-item__copy">
                <div class="conversation-item__title">
                  <strong>{{ getConversationName(conversation) }}</strong>
                  <span>{{ formatMessageTime(conversation.last_message_at) }}</span>
                </div>
                <p>{{ conversation.peer_user_id || (conversation.source === 'notification' ? '通知记录' : '未识别对方小红书号') }}</p>
                <small>{{ getConversationPreview(conversation) }}</small>
                <div class="conversation-item__chips">
                  <span class="message-chip" :class="conversation.source === 'database' ? 'is-live' : 'is-muted'">
                    {{ conversation.source === 'database' ? '真实私信' : '通知记录' }}
                  </span>
                  <span v-if="conversation.unread_count" class="message-chip is-alert">{{ conversation.unread_count }} 未读</span>
                </div>
              </div>
            </button>
          </div>
          <div v-else class="empty-shell">
            <strong>{{ selectedSeat ? '该账号下暂无符合筛选的会话' : '先选择一个账号席位' }}</strong>
            <p>
              {{
                selectedSeat
                  ? '私信与通知记录已分开；离线账号可先看快照。'
                  : '先从左侧锁定一个运行中、离线快照或通知记录账号，再在这里处理会话。'
              }}
            </p>
          </div>
        </el-scrollbar>
      </section>

      <section class="message-pane message-pane--detail">
        <template v-if="selectedSeat && activeConversation">
          <div class="pane-head pane-head--detail">
            <div>
              <span class="pane-kicker">详情</span>
              <h3>{{ getConversationName(activeConversation) }}</h3>
              <p>{{ activeConversation.peer_user_id || '未识别对方小红书号' }}</p>
            </div>
            <div class="detail-context">
              <span class="message-chip">{{ readableRuntimeName(selectedSeat.runtime?.slot_name) || '未分配席位' }}</span>
              <span class="message-chip">{{ readableRuntimeName(selectedSeat.runtime?.cloud_name || selectedSeat.runtime?.device_name) || '未识别云机' }}</span>
            </div>
          </div>

          <div class="detail-warning" v-if="replyBlockedReason">{{ replyBlockedReason }}</div>

          <el-scrollbar class="thread-scroll">
            <div v-if="loadingConversationMessages" class="empty-shell">
              <strong>正在读取消息…</strong>
              <p>请稍候，系统正在同步当前会话的消息内容。</p>
            </div>
            <div v-else-if="messages.length" class="thread-stack">
              <article v-for="message in messages" :key="message.id || message.message_key || message.sent_at" class="thread-item" :class="{ 'is-outgoing': !message.is_incoming }">
                <el-avatar :size="32" :src="messageAvatarUrl(message)">
                  {{ getInitial(message.is_incoming ? (message.sender_name || getConversationName(activeConversation)) : getSeatName(selectedSeat)) }}
                </el-avatar>
                <div class="thread-bubble" :class="{ 'is-outgoing': !message.is_incoming }">
                  <div class="thread-bubble__head">
                    <strong>{{ message.is_incoming ? (message.sender_name || getConversationName(activeConversation)) : getSeatName(selectedSeat) }}</strong>
                    <span>{{ formatMessageTime(message.sent_at) }}</span>
                  </div>
                  <p>{{ normalizeText(message.content_text) || '暂无可展示正文' }}</p>
                </div>
              </article>
            </div>
            <div v-else class="empty-shell">
              <strong>{{ activeConversation.source === 'database' ? '当前会话还没有同步到正文' : '通知记录' }}</strong>
              <p>
                {{
                  activeConversation.source === 'database'
                    ? '没有正文时，通常说明这台云机只同步到了会话骨架或当前消息库未完整解出。'
                    : '通知记录仅用于追踪。'
                }}
              </p>
            </div>
          </el-scrollbar>

          <div class="composer-panel">
            <div class="composer-panel__head">
              <div>
                <strong>回复工作区</strong>
                <small>{{ composerHintText }}</small>
              </div>
              <div class="composer-panel__meta">
                <span class="message-chip">{{ getSeatName(selectedSeat) }}</span>
                <span class="message-chip">{{ getConversationName(activeConversation) }}</span>
                <span class="message-chip" :class="canReply ? 'is-live' : canCompose ? '' : 'is-muted'">
                  {{ canReply ? '可发送' : canCompose ? '草稿模式' : '不可回复' }}
                </span>
              </div>
            </div>

            <div class="composer-toolbar-row">
              <button type="button" class="toolbar-mini" @click="copyConversationSummary">复制会话摘要</button>
              <button type="button" class="toolbar-mini" @click="copyText(activeConversation.peer_user_id, '对方号已复制')">复制对方号</button>
              <button type="button" class="toolbar-mini" @click="copyText(selectedSeat.xhs_user_id, '本号已复制')">复制本号</button>
            </div>

            <div class="composer-template-row">
              <button v-for="item in quickReplies" :key="item.label" type="button" class="toolbar-mini" :disabled="!canCompose" @click="appendTemplate(item.text)">
                {{ item.label }}
              </button>
            </div>

            <el-input
              v-model="draftMessage"
              type="textarea"
              :rows="5"
              maxlength="500"
              show-word-limit
              resize="none"
              :disabled="!canCompose"
              :placeholder="composerPlaceholder"
              @keydown.ctrl.enter.prevent="sendDraft"
              @keydown.meta.enter.prevent="sendDraft"
            />

            <div class="composer-footnote">
              <span>{{ replyBlockedReason || '当前会话支持编辑草稿；运行中账号可直接发送。' }}</span>
              <strong>{{ draftLength }}/500</strong>
            </div>

            <div class="composer-actions">
              <el-button @click="clearCurrentDraft" :disabled="!draftMessage.trim()">清空草稿</el-button>
              <el-button @click="saveDraft" :disabled="!canCompose || !draftMessage.trim()">保存草稿</el-button>
              <el-button type="primary" :disabled="!canCompose || !draftMessage.trim()" @click="sendDraft">{{ primaryComposerActionLabel }}</el-button>
            </div>
          </div>
        </template>

        <div v-else class="empty-shell empty-shell--large">
          <strong>{{ selectedSeat ? '先从中间选择一个会话' : '先从左侧选择账号席位' }}</strong>
          <p>
            {{
              selectedSeat
                ? '右侧只在你选中具体会话后显示详情和回复区，这样不会让页面出现大片无意义空白。'
                : '这版工作台的核心顺序是：先锁定账号席位，再看该账号的会话，最后在右侧处理消息。'
            }}
          </p>
        </div>
      </section>
    </section>
  </div>
</template>


<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Refresh, Search } from '@element-plus/icons-vue'
import { useWebSocket } from '../composables/useWebSocket'
import {
  fetchInboxConversationMessages,
  fetchInboxSeatDetail,
  fetchInboxWorkbench,
  formatMessageRelative,
  formatMessageTime,
  getConversationName,
  getConversationPreview,
  getInitial,
  getSeatName,
  getSeatPreview,
  getSeatStatus,
  getSeatStatusLabel,
  markInboxConversationRead,
  normalizeText,
  resolveInboxAvatarUrl,
  triggerFullMessageSync,
  triggerNotificationSync
} from '../data/inboxWorkbench'
import { formatBusinessDisplayName, normalizeApiErrorMessage } from '../data/controlCenter'

const loadingWorkbench = ref(false)
const loadingSeatDetail = ref(false)
const loadingConversationMessages = ref(false)
const syncingFull = ref(false)
const syncingNotification = ref(false)

const searchKeyword = ref('')
const includeOffline = ref(true)
const includeNotificationSeats = ref(true)
const sourceMode = ref('database')
const queueFilter = ref('all')
const seatScope = ref('running')

const workbench = ref({ summary: {}, latest_sync: null, seats: [] })
const seatDetail = ref({ seat: null, queue_counts: {}, conversations: [] })
const conversationDetail = ref({ seat: null, conversation: null, messages: [] })

const selectedSeatId = ref(null)
const selectedConversationId = ref(null)
const draftStore = ref({})

const realtimeConnected = ref(false)
let refreshTimer = null
let searchTimer = null
let seatDetailRequestToken = 0
let conversationRequestToken = 0
let markReadRequestToken = 0
const draftStorageKey = 'moyunteng-inbox-draft-store'

const readableRuntimeName = (value) => formatBusinessDisplayName(value) || String(value || '').trim()

const wsUrl = () => {
  const protocol = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${protocol}://${window.location.host}/api/v1/ws/messages`
}

const { connect, disconnect } = useWebSocket(wsUrl, {
  onOpen: () => {
    realtimeConnected.value = true
  },
  onClose: () => {
    realtimeConnected.value = false
  },
  onMessage: (message) => {
    if (message?.type === 'messages_update' && message?.data?.changed) {
      window.clearTimeout(refreshTimer)
      refreshTimer = window.setTimeout(() => {
        refreshWorkbench({ silent: true, preserveSelection: true })
      }, 600)
    }
  }
})

const summary = computed(() => workbench.value.summary || {})
const latestSyncText = computed(() => formatMessageRelative(workbench.value.latest_sync?.finished_at || workbench.value.latest_sync?.started_at))
const allSeats = computed(() => Array.isArray(workbench.value.seats) ? workbench.value.seats : [])
const filteredSeats = computed(() => {
  return allSeats.value.filter((seat) => {
    if (seatScope.value === 'running') {
      return getSeatStatus(seat) === 'online'
    }
    if (seatScope.value === 'offline_snapshot') {
      return seat.seat_type === 'offline_snapshot' || (seat.seat_type === 'running' && getSeatStatus(seat) !== 'online')
    }
    if (seatScope.value === 'notification_archive') {
      return seat.seat_type === 'notification_archive'
    }
    if (seatScope.value === 'actionable') {
      return Boolean(seat.action_required)
    }
    return true
  })
})

const runningSeats = computed(() => filteredSeats.value.filter((seat) => getSeatStatus(seat) === 'online'))
const offlineSeats = computed(() => filteredSeats.value.filter((seat) => seat.seat_type === 'offline_snapshot' || (seat.seat_type === 'running' && getSeatStatus(seat) !== 'online')))
const archiveOnlySeats = computed(() => filteredSeats.value.filter((seat) => seat.seat_type === 'notification_archive'))
const selectedSeat = computed(() => filteredSeats.value.find((seat) => seat.account_id === selectedSeatId.value) || allSeats.value.find((seat) => seat.account_id === selectedSeatId.value) || seatDetail.value.seat || null)
const conversations = computed(() => Array.isArray(seatDetail.value.conversations) ? seatDetail.value.conversations : [])
const activeConversation = computed(() => conversations.value.find((item) => item.id === selectedConversationId.value) || conversationDetail.value.conversation || null)
const messages = computed(() => Array.isArray(conversationDetail.value.messages) ? conversationDetail.value.messages : [])
const activeDraftKey = computed(() => {
  if (!selectedSeat.value || !activeConversation.value) {
    return ''
  }
  return `seat:${selectedSeat.value.account_id}:conversation:${activeConversation.value.id || activeConversation.value.conversation_key || 'unknown'}`
})
const draftMessage = computed({
  get() {
    return activeDraftKey.value ? String(draftStore.value[activeDraftKey.value] || '') : ''
  },
  set(value) {
    if (!activeDraftKey.value) {
      return
    }
    const nextValue = String(value || '').slice(0, 500)
    draftStore.value = {
      ...draftStore.value,
      [activeDraftKey.value]: nextValue,
    }
  }
})
const draftLength = computed(() => draftMessage.value.trim().length)
const canCompose = computed(() => Boolean(activeConversation.value?.source === 'database'))
const canReply = computed(() => Boolean(getSeatStatus(selectedSeat.value) === 'online' && canCompose.value))
const replyBlockedReason = computed(() => {
  if (!selectedSeat.value || !activeConversation.value) {
    return ''
  }
  if (activeConversation.value.source !== 'database') {
    return '当前是通知记录，只用于追踪，不建议在这里继续回复。'
  }
  if (getSeatStatus(selectedSeat.value) !== 'online') {
    return '当前账号不在运行中；可以先写草稿，启动对应席位后再发送。'
  }
  return ''
})
const composerPlaceholder = computed(() => {
  if (!activeConversation.value) {
    return '请先选择一个会话'
  }
  if (activeConversation.value.source !== 'database') {
    return '当前是通知记录，不提供回复输入。'
  }
  if (getSeatStatus(selectedSeat.value) !== 'online') {
    return '可以先写草稿，启动对应席位后再发送。'
  }
  return '输入回复内容；支持 ⌘/Ctrl + Enter 快速发送。'
})
const composerHintText = computed(() => {
  if (!activeConversation.value) {
    return '先选会话后再处理回复。'
  }
  if (activeConversation.value.source !== 'database') {
    return '这条记录是通知记录，只保留追踪，不建议在这里继续回复。'
  }
  if (getSeatStatus(selectedSeat.value) !== 'online') {
    return '当前账号离线中，你可以先写草稿；系统会按当前会话单独保存。'
  }
  return '当前会话属于运行中账号，可直接编辑并准备发送。'
})
const primaryComposerActionLabel = computed(() => {
  if (!activeConversation.value) {
    return '等待会话'
  }
  if (!canCompose.value) {
    return '通知记录不可回复'
  }
  if (canReply.value) {
    return '发送（待接入）'
  }
  return '保存草稿'
})


const seatScopeOptions = computed(() => [
  { key: 'all', label: '全部席位', count: summary.value.total_seats || 0 },
  { key: 'actionable', label: '待处理', count: summary.value.actionable_seats || 0 },
  { key: 'running', label: '在线', count: summary.value.running_seats || 0 },
  { key: 'offline_snapshot', label: '离线快照', count: summary.value.offline_snapshot_seats || 0 },
  { key: 'notification_archive', label: '通知记录', count: summary.value.archived_only_seats || 0 }
])

const queueOptions = computed(() => {
  const counts = seatDetail.value.queue_counts || {}
  if (sourceMode.value === 'notification') {
    return [
      { key: 'all', label: '全部记录', count: counts.all || 0 },
      { key: 'archive', label: '通知记录', count: counts.archive || 0 }
    ]
  }
  return [
    { key: 'all', label: '全部队列', count: counts.all || 0 },
    { key: 'pending_reply', label: '待回复', count: counts.pending_reply || 0 },
    { key: 'overdue', label: '已超时', count: counts.overdue || 0 },
    { key: 'today', label: '今日活跃', count: counts.today || 0 },
    { key: 'follow_up', label: '待回访', count: counts.follow_up || 0 },
    { key: 'archive', label: '记录', count: counts.archive || 0 }
  ]
})

const quickReplies = [
  { label: '先确认需求', text: '收到，我先确认一下您的具体需求，再给您准确回复。' },
  { label: '补充联系方式', text: '如果方便的话，您可以留一下联系方式，我这边安排同事尽快和您对接。' },
  { label: '稍后回访', text: '我先帮您记录，稍后整理好信息后给您回访。' }
]

const restoreDraftStore = () => {
  try {
    const raw = window.localStorage.getItem(draftStorageKey)
    if (!raw) {
      return
    }
    const parsed = JSON.parse(raw)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      draftStore.value = parsed
    }
  } catch (error) {
    console.warn('restore draft store failed', error)
  }
}

const persistDraftStore = () => {
  try {
    window.localStorage.setItem(draftStorageKey, JSON.stringify(draftStore.value))
  } catch (error) {
    console.warn('persist draft store failed', error)
  }
}

const clearCurrentDraft = () => {
  if (!activeDraftKey.value) {
    return
  }
  const nextStore = { ...draftStore.value }
  delete nextStore[activeDraftKey.value]
  draftStore.value = nextStore
}

const copyText = async (text, successMessage = '已复制') => {
  const content = String(text || '').trim()
  if (!content) {
    ElMessage.warning('没有可复制的内容')
    return
  }
  try {
    if (navigator?.clipboard?.writeText) {
      await navigator.clipboard.writeText(content)
      ElMessage.success(successMessage)
      return
    }
  } catch (error) {
    console.warn('clipboard write failed', error)
  }
  const input = document.createElement('textarea')
  input.value = content
  input.style.position = 'fixed'
  input.style.opacity = '0'
  document.body.appendChild(input)
  input.focus()
  input.select()
  document.execCommand('copy')
  document.body.removeChild(input)
  ElMessage.success(successMessage)
}

const copyConversationSummary = async () => {
  if (!selectedSeat.value || !activeConversation.value) {
    ElMessage.warning('请先选择会话')
    return
  }
  const summaryLines = [
    `账号：${getSeatName(selectedSeat.value)}`,
    `本号：${selectedSeat.value.xhs_user_id || selectedSeat.value.phone || '未识别账号'}`,
    `会话对象：${getConversationName(activeConversation.value)}`,
    `对方：${activeConversation.value.peer_user_id || '未识别'}`,
    `最新消息：${getConversationPreview(activeConversation.value)}`,
    `当前席位：${readableRuntimeName(selectedSeat.value.runtime?.slot_name) || '未分配席位'}`,
    `云机：${readableRuntimeName(selectedSeat.value.runtime?.cloud_name || selectedSeat.value.runtime?.device_name) || '未识别云机'}`,
  ]
  await copyText(summaryLines.join('\n'), '会话摘要已复制')
}

const getSeatById = (accountId) => allSeats.value.find((seat) => seat.account_id === accountId) || null
const clearLocalConversationUnread = (conversationId, previousUnreadCount = null) => {
  if (!conversationId) {
    return 0
  }
  let clearedCount = Number.isFinite(Number(previousUnreadCount)) ? Math.max(Number(previousUnreadCount), 0) : 0
  const updateConversation = (conversation) => {
    if (!conversation || conversation.id !== conversationId) {
      return conversation
    }
    if (!clearedCount) {
      clearedCount = Math.max(Number(conversation.unread_count || 0), 0)
    }
    return { ...conversation, unread_count: 0 }
  }
  seatDetail.value = {
    ...seatDetail.value,
    conversations: (seatDetail.value.conversations || []).map(updateConversation),
  }
  conversationDetail.value = {
    ...conversationDetail.value,
    conversation: updateConversation(conversationDetail.value.conversation),
  }
  if (!clearedCount) {
    return 0
  }
  const activeAccountId = selectedSeat.value?.account_id || seatDetail.value.seat?.account_id
  const applySeatUnread = (seat) => {
    if (!seat || seat.account_id !== activeAccountId) {
      return seat
    }
    const unreadField = activeConversation.value?.source === 'notification' ? 'unread_notification_count' : 'unread_real_count'
    const nextUnread = Math.max(Number(seat[unreadField] || 0) - clearedCount, 0)
    return {
      ...seat,
      [unreadField]: nextUnread,
      action_required: unreadField === 'unread_real_count' ? nextUnread > 0 : seat.action_required,
      account_state: unreadField === 'unread_real_count' && nextUnread === 0 ? 'active' : seat.account_state,
    }
  }
  seatDetail.value = {
    ...seatDetail.value,
    seat: applySeatUnread(seatDetail.value.seat),
  }
  const updatedSeats = (workbench.value.seats || []).map(applySeatUnread)
  workbench.value = {
    ...workbench.value,
    seats: updatedSeats,
    summary: {
      ...(workbench.value.summary || {}),
      total_unread_real: activeConversation.value?.source === 'notification'
        ? workbench.value.summary?.total_unread_real
        : Math.max(Number(workbench.value.summary?.total_unread_real || 0) - clearedCount, 0),
      total_unread_notifications: activeConversation.value?.source === 'notification'
        ? Math.max(Number(workbench.value.summary?.total_unread_notifications || 0) - clearedCount, 0)
        : workbench.value.summary?.total_unread_notifications,
      actionable_seats: updatedSeats.filter((seat) => seat.action_required).length,
    },
  }
  return clearedCount
}

const markActiveConversationRead = async () => {
  const conversation = activeConversation.value
  if (!conversation?.id || !conversation.unread_count) {
    return
  }
  const conversationId = conversation.id
  const optimisticCleared = clearLocalConversationUnread(conversationId)
  const requestToken = ++markReadRequestToken
  try {
    const payload = await markInboxConversationRead(conversationId)
    if (requestToken !== markReadRequestToken) {
      return
    }
    if (!optimisticCleared && payload?.previous_unread_count) {
      clearLocalConversationUnread(conversationId, payload.previous_unread_count)
    }
    if (payload?.seat) {
      seatDetail.value = { ...seatDetail.value, seat: payload.seat }
    }
    if (payload?.conversation) {
      conversationDetail.value = { ...conversationDetail.value, conversation: payload.conversation }
    }
  } catch (error) {
    console.warn('mark conversation read failed', error)
  }
}

const getSeatTypeLabel = (seat, detailed = false) => {
  if (!seat) {
    return '未识别'
  }
  if (getSeatStatus(seat) === 'online') {
    return detailed ? '运行中' : '可实时处理'
  }
  if (seat.seat_type === 'notification_archive') {
    return detailed ? '通知记录' : '只看记录'
  }
  return detailed ? '离线快照' : '离线快照'
}

const seatAvatarUrl = (seat) => resolveInboxAvatarUrl(seat?.avatar_url, seat?.avatar_local_path)
const conversationAvatarUrl = (conversation) => resolveInboxAvatarUrl(conversation?.peer_avatar_url, conversation?.peer_avatar_local_path)
const messageAvatarUrl = (message) => {
  if (message?.is_incoming) {
    return resolveInboxAvatarUrl(message?.sender_avatar_url, message?.sender_avatar_local_path, activeConversation.value?.peer_avatar_url, activeConversation.value?.peer_avatar_local_path)
  }
  return seatAvatarUrl(selectedSeat.value)
}

const ensureSeatSelection = () => {
  const visibleIds = filteredSeats.value.map((seat) => seat.account_id)
  if (!visibleIds.length) {
    selectedSeatId.value = null
    return
  }
  if (!visibleIds.includes(selectedSeatId.value)) {
    selectedSeatId.value = visibleIds[0]
  }
}

const ensureConversationSelection = () => {
  const visibleIds = conversations.value.map((item) => item.id)
  if (!visibleIds.length) {
    selectedConversationId.value = null
    return
  }
  if (!visibleIds.includes(selectedConversationId.value)) {
    selectedConversationId.value = visibleIds[0]
  }
}

const refreshWorkbench = async ({ silent = false, preserveSelection = true } = {}) => {
  if (!silent) {
    loadingWorkbench.value = true
  }
  try {
    const previousSeatId = selectedSeatId.value
    workbench.value = await fetchInboxWorkbench({
      includeOffline: includeOffline.value,
      includeNotificationSeats: includeNotificationSeats.value,
      search: searchKeyword.value.trim()
    })
    if (!preserveSelection) {
      selectedSeatId.value = null
    }
    ensureSeatSelection()
    if (selectedSeatId.value && selectedSeatId.value === previousSeatId) {
      await loadSeatDetail()
    }
  } catch (error) {
    if (!silent) {
      ElMessage.error(normalizeApiErrorMessage(error, '加载收件箱失败'))
    }
  } finally {
    loadingWorkbench.value = false
  }
}

const loadSeatDetail = async () => {
  if (!selectedSeatId.value) {
    seatDetail.value = { seat: null, queue_counts: {}, conversations: [] }
    selectedConversationId.value = null
    conversationDetail.value = { seat: null, conversation: null, messages: [] }
    return
  }
  const requestToken = ++seatDetailRequestToken
  loadingSeatDetail.value = true
  try {
    const previousConversationId = selectedConversationId.value
    const payload = await fetchInboxSeatDetail(selectedSeatId.value, {
      sourceMode: sourceMode.value,
      queue: queueFilter.value,
      includeOffline: includeOffline.value
    })
    if (requestToken !== seatDetailRequestToken) {
      return
    }
    seatDetail.value = payload
    ensureConversationSelection()
    if (selectedConversationId.value && selectedConversationId.value === previousConversationId) {
      await loadConversationMessages()
    }
  } catch (error) {
    console.warn('load seat detail failed', error)
  } finally {
    if (requestToken === seatDetailRequestToken) {
      loadingSeatDetail.value = false
    }
  }
}

const loadConversationMessages = async () => {
  if (!selectedConversationId.value) {
    conversationDetail.value = { seat: selectedSeat.value, conversation: null, messages: [] }
    return
  }
  const requestToken = ++conversationRequestToken
  loadingConversationMessages.value = true
  try {
    const payload = await fetchInboxConversationMessages(selectedConversationId.value)
    if (requestToken !== conversationRequestToken) {
      return
    }
    conversationDetail.value = payload
    await markActiveConversationRead()
  } catch (error) {
    console.warn('load conversation messages failed', error)
  } finally {
    if (requestToken === conversationRequestToken) {
      loadingConversationMessages.value = false
    }
  }
}

const runNotificationSync = async () => {
  syncingNotification.value = true
  try {
    const result = await triggerNotificationSync()
    ElMessage.success(result?.message || '扫描通知已触发')
    await refreshWorkbench({ silent: true, preserveSelection: true })
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '扫描通知失败'))
  } finally {
    syncingNotification.value = false
  }
}

const runFullSync = async () => {
  syncingFull.value = true
  try {
    const result = await triggerFullMessageSync()
    ElMessage.success(result?.message || '后台同步已触发')
    await refreshWorkbench({ silent: true, preserveSelection: true })
  } catch (error) {
    ElMessage.error(normalizeApiErrorMessage(error, '后台同步失败'))
  } finally {
    syncingFull.value = false
  }
}

const appendTemplate = (text) => {
  if (!canCompose.value) {
    return
  }
  draftMessage.value = draftMessage.value ? `${draftMessage.value}\n${text}` : text
}

const saveDraft = () => {
  if (!canCompose.value) {
    ElMessage.warning('当前会话不支持写回复草稿')
    return
  }
  persistDraftStore()
  ElMessage.success('草稿已保存，启动对应席位后可直接发送')
}

const sendDraft = () => {
  if (!canReply.value) {
    if (canCompose.value) {
      saveDraft()
      return
    }
    ElMessage.warning(replyBlockedReason.value || '当前账号暂时不能直接回复')
    return
  }
  ElMessage.info('发送链路下一步会接入到运行中的席位；这版先把收件箱、账号席位和调度关系彻底理顺。')
}

watch([includeOffline, includeNotificationSeats], () => {
  if (!includeOffline.value && ['offline_snapshot', 'notification_archive'].includes(seatScope.value)) {
    seatScope.value = 'running'
  }
  if (!includeNotificationSeats.value && seatScope.value === 'notification_archive') {
    seatScope.value = includeOffline.value ? 'offline_snapshot' : 'running'
  }
  refreshWorkbench({ silent: true, preserveSelection: true })
})

watch(searchKeyword, () => {
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => {
    refreshWorkbench({ silent: true, preserveSelection: true })
  }, 260)
})

watch(seatScope, () => {
  ensureSeatSelection()
})

watch(draftStore, () => {
  persistDraftStore()
}, { deep: true })

watch(selectedSeatId, () => {
  const seat = getSeatById(selectedSeatId.value)
  if (seat?.seat_type === 'notification_archive') {
    if (sourceMode.value !== 'notification') {
      sourceMode.value = 'notification'
      return
    }
    if (queueFilter.value !== 'archive') {
      queueFilter.value = 'archive'
      return
    }
  } else if (sourceMode.value === 'notification' && seat?.real_conversation_count) {
    sourceMode.value = 'database'
    return
  } else {
    queueFilter.value = sourceMode.value === 'notification' ? 'archive' : 'all'
  }
  loadSeatDetail()
})

watch([sourceMode, queueFilter], () => {
  loadSeatDetail()
})

watch(selectedConversationId, () => {
  loadConversationMessages()
})

watch(sourceMode, (value) => {
  if (value === 'notification' && queueFilter.value !== 'archive' && queueFilter.value !== 'all') {
    queueFilter.value = 'archive'
  }
  if (value === 'database' && queueFilter.value === 'archive') {
    queueFilter.value = 'all'
  }
})

const handleBeforeUnload = () => {
  persistDraftStore()
  disconnect()
}

onMounted(async () => {
  restoreDraftStore()
  window.addEventListener('beforeunload', handleBeforeUnload)
  await refreshWorkbench({ silent: true, preserveSelection: false })
  connect()
})

onBeforeUnmount(() => {
  if (refreshTimer) {
    window.clearTimeout(refreshTimer)
    refreshTimer = null
  }
  if (searchTimer) {
    window.clearTimeout(searchTimer)
    searchTimer = null
  }
  window.removeEventListener('beforeunload', handleBeforeUnload)
  disconnect()
})
</script>

<style scoped>
.message-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.message-header,
.message-toolbar,
.message-workspace {
  border: 1px solid rgba(15, 23, 42, 0.08);
  border-radius: 28px;
  background: rgba(255, 255, 255, 0.94);
  box-shadow: 0 20px 44px rgba(8, 15, 28, 0.08);
}

.message-header {
  padding: 24px 26px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.message-header__main h2,
.pane-head h3 {
  color: var(--text-primary);
  letter-spacing: -0.04em;
}

.message-header__main h2 {
  margin-top: 12px;
  max-width: 920px;
  font-size: 38px;
  line-height: 1.08;
}

.message-header__main p,
.pane-head p,
.empty-shell p,
.message-metric-card small,
.seat-item small,
.conversation-item small,
.detail-summary-card small,
.thread-bubble p,
.composer-panel__head small,
.composer-footnote span {
  color: var(--text-secondary);
}

.message-header__main p {
  margin-top: 14px;
  max-width: 820px;
  font-size: 14px;
  line-height: 1.8;
}

.message-header__eyebrow,
.pane-kicker {
  display: inline-flex;
  align-items: center;
  min-height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  background: rgba(79, 124, 255, 0.1);
  color: var(--brand-500);
  font-size: 12px;
  font-weight: 800;
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.message-header__actions,
.message-header__meta,
.message-metric-row,
.message-toolbar__main,
.message-scope-row,
.seat-item__chips,
.conversation-item__chips,
.conversation-seat-summary__chips,
.detail-context,
.composer-panel__meta,
.composer-toolbar-row,
.composer-template-row,
.composer-actions {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
}

.message-chip,
.scope-chip,
.queue-chip,
.toolbar-mini,
.toolbar-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 34px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-secondary);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 700;
}

.message-chip.is-live {
  background: rgba(22, 163, 74, 0.08);
  border-color: rgba(22, 163, 74, 0.16);
  color: var(--success-500);
}

.message-chip.is-muted {
  color: var(--text-tertiary);
}

.message-chip.is-alert {
  background: rgba(220, 38, 38, 0.08);
  border-color: rgba(220, 38, 38, 0.14);
  color: var(--danger-500);
}

.message-metric-row {
  margin-top: 4px;
}

.message-metric-card,
.detail-summary-card {
  flex: 1 1 180px;
  padding: 16px;
  border-radius: 20px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-secondary);
}

.message-metric-card span,
.message-metric-card strong,
.message-metric-card small,
.detail-summary-card span,
.detail-summary-card strong,
.detail-summary-card small {
  display: block;
}

.message-metric-card span,
.detail-summary-card span {
  font-size: 12px;
  color: var(--text-tertiary);
}

.message-metric-card strong,
.detail-summary-card strong {
  margin-top: 10px;
  font-size: 28px;
  font-weight: 800;
  letter-spacing: -0.04em;
  color: var(--text-primary);
}

.message-metric-card small,
.detail-summary-card small {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.6;
}

.message-toolbar {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.message-toolbar__main {
  align-items: flex-start;
}

.message-toolbar__main :deep(.el-input) {
  flex: 1 1 420px;
  min-width: 320px;
}

.message-toolbar__main :deep(.el-input__wrapper) {
  min-height: 42px;
}

.message-source-select {
  width: 180px;
  flex: 0 0 180px;
}

.toolbar-toggle {
  flex: 0 0 auto;
  white-space: nowrap;
}

.toolbar-toggle,
.scope-chip,
.queue-chip,
.toolbar-mini {
  cursor: pointer;
  transition: border-color 160ms ease, background 160ms ease, color 160ms ease;
}

.toolbar-toggle.active,
.scope-chip.active,
.queue-chip.active {
  background: rgba(79, 124, 255, 0.1);
  border-color: rgba(79, 124, 255, 0.18);
  color: var(--brand-500);
}

.scope-chip strong,
.queue-chip strong {
  color: currentColor;
}

.scope-chip span,
.queue-chip span {
  min-width: 22px;
  text-align: center;
}

.message-workspace {
  display: grid;
  grid-template-columns: 320px 360px minmax(0, 1fr);
  min-height: 620px;
  overflow: hidden;
}

.message-pane {
  min-width: 0;
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--border-subtle);
}

.message-pane:last-child {
  border-right: none;
}

.pane-head {
  padding: 18px 18px 14px;
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: start;
}

.pane-head--detail {
  padding-bottom: 14px;
}

.pane-head h3 {
  margin-top: 8px;
  font-size: 22px;
  line-height: 1.06;
}

.pane-head p {
  margin-top: 8px;
  font-size: 13px;
  line-height: 1.7;
}

.pane-counter {
  min-width: 44px;
  height: 44px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 14px;
  background: var(--surface-secondary);
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 800;
}

.pane-scroll {
  flex: 1;
  padding: 0 14px 14px;
}

.seat-group,
.conversation-stack,
.thread-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.seat-group {
  margin-bottom: 18px;
}

.seat-group__title {
  padding: 0 6px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--text-primary);
  font-size: 13px;
  font-weight: 800;
}

.seat-group__title span {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 28px;
  height: 28px;
  padding: 0 10px;
  border-radius: 999px;
  background: var(--surface-secondary);
  color: var(--text-secondary);
  font-size: 12px;
}

.seat-item,
.conversation-item {
  width: 100%;
  padding: 16px;
  border-radius: 20px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-primary);
  text-align: left;
  cursor: pointer;
  transition: border-color 160ms ease, box-shadow 160ms ease, transform 160ms ease;
}

.seat-item:hover,
.seat-item.active,
.conversation-item:hover,
.conversation-item.active {
  border-color: rgba(79, 124, 255, 0.18);
  box-shadow: 0 16px 28px rgba(79, 124, 255, 0.08);
  transform: translateY(-1px);
}

.seat-item.active,
.conversation-item.active {
  background: linear-gradient(180deg, #fcfeef 0%, #f6f8de 100%);
}

.seat-item.active strong,
.seat-item.active p,
.seat-item.active small,
.seat-item.active span,
.conversation-item.active strong,
.conversation-item.active p,
.conversation-item.active small,
.conversation-item.active span {
  color: #0f172a !important;
}

.seat-item--offline {
  background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
}

.seat-item--archive {
  background: linear-gradient(180deg, #ffffff 0%, #f8fafc 100%);
}

.seat-item__head,
.conversation-item,
.conversation-seat-summary__head,
.thread-item {
  display: flex;
  gap: 12px;
}

.seat-item__copy,
.conversation-item__copy {
  min-width: 0;
  flex: 1;
}

.seat-item__title,
.conversation-item__title,
.thread-bubble__head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: start;
}

.seat-item__title strong,
.conversation-item__title strong,
.thread-bubble__head strong,
.conversation-seat-summary__head strong,
.composer-panel__head strong {
  color: var(--text-primary);
}

.seat-item__copy p,
.conversation-item__copy p,
.conversation-seat-summary__head p {
  margin-top: 6px;
  color: var(--text-tertiary);
  font-size: 13px;
}

.seat-item small,
.conversation-item small {
  display: block;
  margin-top: 10px;
  font-size: 13px;
  line-height: 1.65;
}

.conversation-seat-summary,
.detail-summary-row,
.composer-panel {
  padding: 0 14px 14px;
}

.conversation-seat-summary {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.queue-filter-row {
  padding: 0 14px 14px;
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.empty-shell {
  min-height: 180px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: center;
  padding: 16px;
  border-radius: 20px;
  background: var(--surface-secondary);
  border: 1px dashed rgba(100, 116, 139, 0.22);
}

.empty-shell strong,
.detail-context,
.detail-warning,
.composer-footnote strong {
  color: var(--text-primary);
}

.empty-shell p {
  margin-top: 8px;
  max-width: 480px;
  font-size: 13px;
  line-height: 1.75;
}

.empty-shell--large {
  min-height: 280px;
  height: auto;
  margin: 14px;
}

.detail-context {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 8px;
}

.detail-summary-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.detail-warning {
  margin: 0 16px 16px;
  padding: 12px 14px;
  border-radius: 16px;
  background: rgba(217, 119, 6, 0.08);
  border: 1px solid rgba(217, 119, 6, 0.14);
  color: var(--warning-500);
  font-size: 13px;
  line-height: 1.65;
}

.thread-scroll {
  flex: 1;
  padding: 0 16px 16px;
}

.thread-item {
  align-items: start;
}

.thread-item.is-outgoing {
  flex-direction: row-reverse;
}

.thread-bubble {
  max-width: min(560px, 100%);
  padding: 14px 16px;
  border-radius: 18px;
  background: var(--surface-secondary);
  border: 1px solid var(--border-subtle);
}

.thread-bubble.is-outgoing {
  background: rgba(79, 124, 255, 0.08);
  border-color: rgba(79, 124, 255, 0.14);
}

.thread-bubble__head span,
.seat-item__title span,
.conversation-item__title span {
  color: var(--text-tertiary);
  font-size: 12px;
  font-weight: 700;
}

.thread-bubble p {
  margin-top: 8px;
  font-size: 14px;
  line-height: 1.72;
}

.composer-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  border-top: 1px solid var(--border-subtle);
}

.composer-panel__head {
  display: flex;
  align-items: start;
  justify-content: space-between;
  gap: 12px;
}

.composer-panel__head small {
  display: block;
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.6;
}

.composer-footnote {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
}

.composer-footnote span,
.composer-footnote strong {
  font-size: 12px;
}

@media (max-width: 1480px) {
  .message-workspace {
    grid-template-columns: 300px 340px minmax(0, 1fr);
  }
}

@media (max-width: 1280px) {
  .message-workspace {
    grid-template-columns: 1fr;
  }

  .message-pane {
    border-right: none;
    border-bottom: 1px solid var(--border-subtle);
  }

  .message-pane:last-child {
    border-bottom: none;
  }

  .detail-summary-row {
    grid-template-columns: 1fr;
  }

  .message-header__main h2 {
    font-size: 32px;
  }
}


/* --- redesign inbox board overrides --- */
.message-page :deep(.el-input__wrapper),
.message-page :deep(.el-select__wrapper),
.message-page :deep(.el-textarea__inner) {
  background: rgba(12, 21, 35, 0.92);
  color: #eef5ff;
  box-shadow: inset 0 0 0 1px rgba(255, 255, 255, 0.08) !important;
}

.message-page :deep(.el-input__wrapper.is-focus),
.message-page :deep(.el-select__wrapper.is-focused),
.message-page :deep(.el-textarea__inner:focus) {
  box-shadow: inset 0 0 0 1px rgba(86, 140, 255, 0.54) !important;
}

.message-page :deep(.el-input__inner),
.message-page :deep(.el-select__selected-item),
.message-page :deep(.el-select__placeholder),
.message-page :deep(.el-textarea__inner) {
  color: #eef5ff;
}

.message-page :deep(.el-button:not(.el-button--primary)) {
  background: #ffffff;
  border-color: rgba(255, 255, 255, 0.08);
  color: #eef5ff;
}

.message-page :deep(.el-button--primary) {
  --el-button-bg-color: #4d79ff;
  --el-button-border-color: #4d79ff;
}

.message-header,
.message-toolbar,
.message-pane {
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: rgba(10, 17, 29, 0.88);
  box-shadow: 0 20px 48px rgba(4, 9, 18, 0.28);
}

.message-header {
  background:
    radial-gradient(circle at top right, rgba(88, 133, 255, 0.16), transparent 28%),
    linear-gradient(180deg, rgba(8, 14, 25, 0.98), rgba(12, 20, 34, 0.96));
}

.message-header__main h2,
.pane-head h3,
.detail-summary-card strong,
.thread-bubble__head strong,
.conversation-item__title strong,
.seat-item__title strong {
  color: #f7fbff;
}

.message-header__main p,
.pane-head p,
.conversation-item__copy p,
.conversation-item__copy small,
.seat-item__copy p,
.seat-item small,
.detail-context,
.detail-warning,
.composer-panel__head small,
.composer-footnote span,
.composer-footnote strong,
.thread-bubble p {
  color: rgba(223, 233, 247, 0.66);
}

.message-chip,
.scope-chip,
.queue-chip,
.toolbar-toggle,
.pane-counter,
.toolbar-mini {
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: #ffffff;
  color: rgba(223, 233, 247, 0.76);
}

.message-metric-card,
.conversation-seat-summary,
.detail-summary-card,
.seat-item,
.conversation-item,
.thread-bubble,
.empty-shell,
.detail-context,
.detail-warning {
  border: 1px solid rgba(255, 255, 255, 0.08);
  background: #ffffff;
}

.seat-item.active,
.conversation-item.active,
.scope-chip.active,
.queue-chip.active,
.toolbar-toggle.active {
  border-color: rgba(109, 150, 255, 0.2);
  background: rgba(88, 133, 255, 0.16);
  box-shadow: 0 0 0 1px rgba(109, 150, 255, 0.12);
}

.message-pane {
  border-right-color: rgba(255, 255, 255, 0.08);
}

.composer-panel {
  border-top-color: rgba(255, 255, 255, 0.08);
}



/* --- design pass 2: unified inbox workspace --- */
.message-header {
  padding: 28px;
}

.message-metric-row {
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}

.message-metric-card {
  padding: 0;
  border: 0;
  background: transparent;
  box-shadow: none;
}

.message-toolbar {
  position: sticky;
  top: 12px;
  z-index: 20;
}

.message-workspace {
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 30px;
  background: rgba(10, 17, 29, 0.9);
  box-shadow: 0 24px 56px rgba(4, 9, 18, 0.3);
  overflow: hidden;
}

.message-pane {
  border: 0;
  border-right: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 0;
  background: transparent;
  box-shadow: none;
}

.message-pane:last-child {
  border-right: 0;
}


/* --- redesign v3 message center --- */
.message-page {
  gap: 18px;
}

.message-header {
  display: grid;
  grid-template-columns: minmax(0, 1.08fr) auto;
  gap: 18px;
  padding: 24px 26px;
}

.message-header__main {
  max-width: 780px;
}

.message-header__eyebrow {
  display: inline-flex;
  align-items: center;
  width: fit-content;
  min-height: 30px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid rgba(121, 169, 255, 0.18);
  background: rgba(121, 169, 255, 0.12);
  color: #dbeafe;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.14em;
  text-transform: uppercase;
}

.message-header__main h2 {
  margin-top: 14px;
  max-width: 760px;
  font-size: clamp(34px, 3vw, 46px);
  line-height: 0.98;
  letter-spacing: -0.06em;
}

.message-header__main p {
  max-width: 720px;
  font-size: 14px;
  line-height: 1.8;
}

.message-header__actions {
  align-items: flex-start;
  justify-content: flex-end;
}

.message-header__meta {
  grid-column: 1 / -1;
}

.message-metric-row {
  margin-top: 0;
  padding-top: 0;
  border-top: 0;
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.message-metric-card {
  padding: 14px 16px;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 20px;
  background: #ffffff;
}

.message-toolbar {
  top: 0;
  padding: 12px 14px;
  border-radius: 24px;
}

.message-toolbar__main {
  gap: 12px;
}

.message-workspace {
  min-height: calc(100vh - 250px);
  grid-template-columns: 312px 360px minmax(0, 1fr);
}

.message-pane {
  padding: 22px 20px;
}

.pane-head {
  margin-bottom: 16px;
}

.pane-head h3 {
  font-size: 24px;
  line-height: 1.04;
  letter-spacing: -0.04em;
}

.seat-item,
.conversation-item,
.conversation-seat-summary,
.detail-summary-card,
.thread-bubble,
.empty-shell,
.detail-context,
.detail-warning {
  background: rgba(255, 255, 255, 0.035);
}

.seat-item,
.conversation-item {
  border-radius: 18px;
  transition: border-color 180ms ease, background 180ms ease, transform 180ms ease;
}

.seat-item:hover,
.conversation-item:hover {
  transform: translateY(-1px);
}

.seat-item.active,
.conversation-item.active {
  background: rgba(121, 169, 255, 0.12);
}

.seat-item__head,
.conversation-item,
.conversation-seat-summary__head,
.detail-summary-card,
.thread-bubble__head,
.composer-panel__head {
  gap: 10px;
}

.seat-item__copy,
.conversation-item__copy {
  gap: 6px;
}

.message-chip,
.scope-chip,
.queue-chip,
.toolbar-toggle,
.pane-counter,
.toolbar-mini {
  background: #ffffff;
}

.scope-chip.active,
.queue-chip.active,
.toolbar-toggle.active {
  background: rgba(121, 169, 255, 0.14);
  color: #f8fbff;
}

.thread-stack {
  gap: 10px;
}

.thread-bubble {
  border-radius: 20px;
  padding: 14px 16px;
}

.thread-bubble.is-outgoing {
  background: rgba(121, 169, 255, 0.16);
}

.detail-summary-row {
  gap: 10px;
}

.composer-panel {
  padding-top: 16px;
  gap: 14px;
}

.composer-footnote {
  padding-top: 4px;
}

@media (max-width: 1480px) {
  .message-header,
  .message-workspace {
    grid-template-columns: 1fr;
  }

  .message-header__actions {
    justify-content: flex-start;
  }

  .message-metric-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .message-metric-row {
    grid-template-columns: 1fr;
  }
}

/* --- final dark workspace pass --- */
.message-page {
  gap: 18px;
  color: var(--theme-text);
}

.message-header,
.message-toolbar,
.message-workspace {
  border: 1px solid rgba(148, 163, 184, 0.12);
  border-radius: 28px;
  background: #ffffff;
  box-shadow: 0 18px 42px rgba(0, 0, 0, 0.18);
}

.message-header {
  gap: 18px;
  padding: 22px;
  background:
    radial-gradient(circle at top right, rgba(138, 180, 255, 0.12), transparent 30%),
    rgba(255, 255, 255, 0.04);
}

.message-header__eyebrow {
  border-color: rgba(15, 23, 42, 0.08);
  background: #ffffff;
  color: var(--theme-text-soft);
}

.message-header__main h2,
.pane-head h3,
.detail-summary-card strong,
.thread-bubble__head strong,
.conversation-seat-summary__head strong,
.composer-panel__head strong {
  color: var(--theme-text);
}

.message-header__main p,
.pane-head p,
.seat-item__copy p,
.conversation-item__copy p,
.thread-bubble p,
.detail-summary-card p,
.detail-context,
.detail-warning,
.composer-footnote,
.message-metric-card small {
  color: var(--theme-text-muted);
}

.message-metric-card,
.seat-item,
.conversation-item,
.conversation-seat-summary,
.detail-summary-card,
.thread-bubble,
.empty-shell,
.detail-context,
.detail-warning,
.composer-panel,
.reply-template-card,
.reply-template-row,
.thread-anchor {
  border: 1px solid rgba(148, 163, 184, 0.12);
  background: rgba(255, 255, 255, 0.035);
  box-shadow: none;
}

.message-toolbar {
  top: 0;
  padding: 14px;
}

.message-pane {
  border-right: 1px solid rgba(148, 163, 184, 0.12);
  background: transparent;
}

.message-chip,
.scope-chip,
.queue-chip,
.toolbar-toggle,
.pane-counter,
.toolbar-mini {
  border: 1px solid rgba(148, 163, 184, 0.12);
  background: #ffffff;
  color: var(--theme-text-soft);
}

.message-chip.is-live,
.scope-chip.active,
.queue-chip.active,
.toolbar-toggle.active {
  border-color: rgba(138, 180, 255, 0.24);
  background: rgba(138, 180, 255, 0.14);
  color: var(--theme-text);
}

.seat-item.active,
.conversation-item.active {
  border-color: rgba(138, 180, 255, 0.22);
  background: rgba(138, 180, 255, 0.12);
  box-shadow: inset 3px 0 0 var(--theme-primary);
}

.seat-item:hover,
.conversation-item:hover {
  background: #f8fafc;
}

.thread-bubble.is-outgoing {
  background: rgba(138, 180, 255, 0.14);
}

.message-page :deep(.el-input__wrapper),
.message-page :deep(.el-select__wrapper),
.message-page :deep(.el-textarea__inner) {
  background: #ffffff !important;
  color: var(--theme-text) !important;
  box-shadow: inset 0 0 0 1px rgba(148, 163, 184, 0.12) !important;
}

.message-page :deep(.el-input__inner),
.message-page :deep(.el-select__selected-item),
.message-page :deep(.el-select__placeholder),
.message-page :deep(.el-textarea__inner) {
  color: var(--theme-text) !important;
}

.message-page :deep(.el-button:not(.el-button--primary)) {
  background: #ffffff;
  border-color: rgba(148, 163, 184, 0.14);
  color: var(--theme-text);
}

.message-page :deep(.el-button--primary) {
  --el-button-bg-color: linear-gradient(135deg, #8ab4ff, #6b93ff);
  --el-button-border-color: rgba(138, 180, 255, 0.22);
}

.message-center-page .message-header,
.message-center-page .message-toolbar,
.message-center-page .message-workspace {
  backdrop-filter: blur(18px);
}

.message-center-page .message-header {
  padding: 20px;
}

.message-center-page .message-toolbar {
  padding: 12px 14px;
  border-radius: 24px;
}

.message-center-page .message-pane {
  padding: 18px 16px;
}

.message-center-page .pane-head {
  padding: 0 0 14px;
  margin-bottom: 12px;
}

.message-center-page .pane-scroll,
.message-center-page .thread-scroll {
  padding: 0 0 12px;
}

.message-center-page .conversation-seat-summary,
.message-center-page .detail-summary-row,
.message-center-page .composer-panel {
  padding: 0 0 16px;
}

.message-center-page .queue-filter-row {
  padding: 0 0 14px;
}

.message-center-page .detail-warning {
  margin: 0 0 14px;
}

.message-center-page .empty-shell {
  min-height: 180px;
  border-radius: 22px;
}

.message-center-page .seat-item,
.message-center-page .conversation-item {
  padding: 14px;
}

.message-center-page .thread-bubble {
  max-width: min(520px, 100%);
}

@media (min-width: 1180px) {
  .message-center-page .message-workspace {
    grid-template-columns: minmax(250px, 0.78fr) minmax(300px, 0.9fr) minmax(340px, 1.18fr);
    min-height: calc(100vh - 230px);
  }

  .message-center-page .message-pane {
    border-bottom: 0 !important;
    border-right: 1px solid rgba(148, 163, 184, 0.12);
  }

  .message-center-page .message-pane:last-child {
    border-right: 0 !important;
  }

  .message-center-page .message-metric-row {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (min-width: 900px) and (max-width: 1179px) {
  .message-center-page .message-toolbar__main {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 180px auto auto;
    gap: 10px;
  }

  .message-center-page .message-workspace {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .message-center-page .message-pane--seats {
    border-right: 1px solid rgba(148, 163, 184, 0.12);
  }

  .message-center-page .message-pane--conversations {
    border-right: 0;
  }

  .message-center-page .message-pane--detail {
    grid-column: 1 / -1;
    border-top: 1px solid rgba(148, 163, 184, 0.12);
  }
}

/* --- final override: remove remaining light cards --- */
.message-center-page.message-page {
  background: linear-gradient(180deg, #ffffff 0%, #f7f8fb 100%);
  color: #0f172a;
}

.message-center-page.message-page :deep(.el-input__wrapper),
.message-center-page.message-page :deep(.el-select__wrapper),
.message-center-page.message-page :deep(.el-textarea__inner) {
  background: #ffffff !important;
  border: 1px solid rgba(148, 163, 184, 0.14) !important;
  color: #0f172a !important;
  box-shadow: none !important;
}

.message-center-page.message-page :deep(.el-input__inner),
.message-center-page.message-page :deep(.el-select__selected-item),
.message-center-page.message-page :deep(.el-select__placeholder),
.message-center-page.message-page :deep(.el-textarea__inner) {
  color: #0f172a !important;
}

.message-center-page.message-page .message-header,
.message-center-page.message-page .message-toolbar,
.message-center-page.message-page .message-workspace,
.message-center-page.message-page .message-pane,
.message-center-page.message-page .seat-item,
.message-center-page.message-page .conversation-item,
.message-center-page.message-page .thread-bubble,
.message-center-page.message-page .empty-shell,
.message-center-page.message-page .conversation-seat-summary,
.message-center-page.message-page .detail-summary-card,
.message-center-page.message-page .detail-context,
.message-center-page.message-page .detail-warning,
.message-center-page.message-page .composer-panel,
.message-center-page.message-page .reply-template-card,
.message-center-page.message-page .reply-template-row,
.message-center-page.message-page .thread-anchor {
  background: #ffffff !important;
  border-color: rgba(15, 23, 42, 0.08) !important;
  color: #0f172a !important;
  box-shadow: none !important;
}

.message-center-page.message-page .message-header {
  background:
    radial-gradient(circle at top right, rgba(138, 180, 255, 0.12), transparent 30%),
    rgba(255, 255, 255, 0.035) !important;
}

.message-center-page.message-page .message-header__main h2,
.message-center-page.message-page .pane-head h3,
.message-center-page.message-page .detail-summary-card strong,
.message-center-page.message-page .thread-bubble__head strong,
.message-center-page.message-page .conversation-seat-summary__head strong,
.message-center-page.message-page .composer-panel__head strong {
  color: #0f172a !important;
}

.message-center-page.message-page .message-header__main p,
.message-center-page.message-page .pane-head p,
.message-center-page.message-page .seat-item__copy p,
.message-center-page.message-page .conversation-item__copy p,
.message-center-page.message-page .thread-bubble p,
.message-center-page.message-page .detail-summary-card p,
.message-center-page.message-page .detail-context,
.message-center-page.message-page .detail-warning,
.message-center-page.message-page .composer-footnote,
.message-center-page.message-page .message-metric-card small {
  color: rgba(15, 23, 42, 0.68) !important;
}

.message-center-page.message-page .message-chip,
.message-center-page.message-page .scope-chip,
.message-center-page.message-page .queue-chip,
.message-center-page.message-page .toolbar-toggle,
.message-center-page.message-page .pane-counter,
.message-center-page.message-page .toolbar-mini {
  background: #ffffff !important;
  border: 1px solid rgba(148, 163, 184, 0.12) !important;
  color: rgba(15, 23, 42, 0.74) !important;
}

.message-center-page.message-page .message-chip.is-live {
  background: #f0fdf4 !important;
  border-color: rgba(110, 211, 166, 0.2) !important;
  color: #15803d !important;
}

.message-center-page.message-page .message-chip.is-muted {
  color: rgba(15, 23, 42, 0.52) !important;
}

.message-center-page.message-page .message-chip.is-alert {
  background: #fff1f2 !important;
  border-color: rgba(231, 138, 152, 0.2) !important;
  color: #be123c !important;
}

.message-center-page.message-page .seat-item.active,
.message-center-page.message-page .conversation-item.active {
  background: #eff6ff !important;
  box-shadow: inset 3px 0 0 #111827 !important;
}

.message-center-page.message-page .seat-item:hover,
.message-center-page.message-page .conversation-item:hover {
  background: #f8fafc !important;
}

.message-center-page.message-page .seat-item.active strong,
.message-center-page.message-page .seat-item.active p,
.message-center-page.message-page .seat-item.active small,
.message-center-page.message-page .seat-item.active span,
.message-center-page.message-page .conversation-item.active strong,
.message-center-page.message-page .conversation-item.active p,
.message-center-page.message-page .conversation-item.active small,
.message-center-page.message-page .conversation-item.active span {
  color: #0f172a !important;
}

.message-center-page.message-page .thread-bubble.is-outgoing {
  background: #eff6ff !important;
}

.message-center-page.message-page .empty-shell {
  background: #ffffff !important;
  border-style: dashed !important;
}

.message-center-page.message-page :deep(.el-button:not(.el-button--primary)) {
  background: #ffffff !important;
  border-color: rgba(15, 23, 42, 0.08) !important;
  color: #0f172a !important;
}

.message-center-page.message-page :deep(.el-button--primary) {
  --el-button-bg-color: #8ab4ff;
  --el-button-border-color: #8ab4ff;
  color: #ffffff !important;
}
</style>

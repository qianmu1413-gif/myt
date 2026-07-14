<template>
  <div class="page stack">
    <section class="hero-stage">
      <article class="glass-panel">
        <div class="hero-copy">
          <span class="eyebrow">投屏控制 / 真实接口</span>
          <h1>批量筛设备，单机进入截图与控制。</h1>
          <p>
            主画布来自 `/api/v1/streaming/:id/screenshot`。右侧操作只绑定已有控制能力：
            `start`、`stop`、`tap`、`swipe`、`keyevent`、`input`。
          </p>
        </div>
      </article>
      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="会话控制" title="当前设备" description="先启动会话，再取截图，再发控制指令。" />
          <div v-if="activeDevice" class="stack">
            <StatusPill :label="statusLabel(activeDevice.status)" :tone="statusTone(activeDevice.status)" />
            <strong>{{ readableDeviceName(activeDevice) }}</strong>
            <p class="muted">{{ activeDevice.group_name || '未分组' }} · {{ activeDevice.ip_address || activeDevice.host_ip || '无 IP' }}</p>
            <div class="tag-row">
              <span class="tag">截图 {{ screenshotPayload?.width || '--' }} × {{ screenshotPayload?.height || '--' }}</span>
              <span class="tag">{{ screenshotPayload?.stale ? '当前为缓存截图' : '当前为新截图' }}</span>
            </div>
            <div class="button-row">
              <button class="button" @click="startSession('screenshot')">启动截图会话</button>
              <button class="ghost-button" @click="startSession('webrtc')">尝试 WebRTC</button>
              <button class="ghost-button" @click="stopSession">停止</button>
              <button class="ghost-button" @click="refreshFrame">刷新截图</button>
            </div>
          </div>
          <div v-else class="empty-state">先从下方设备列表里选一台在线设备。</div>
        </div>
      </article>
    </section>

    <section class="metric-grid">
      <article class="metric-card">
        <span>在线设备</span>
        <strong>{{ onlineDevices.length }}</strong>
        <small>总设备 {{ devices.length }}</small>
      </article>
      <article class="metric-card">
        <span>当前交互</span>
        <strong>{{ interactionCount }}</strong>
        <small>本次会话内累计操作次数</small>
      </article>
      <article class="metric-card">
        <span>画面状态</span>
        <strong>{{ frameSrc ? '已取帧' : '无画面' }}</strong>
        <small>{{ interactionFeedback }}</small>
      </article>
      <article class="metric-card">
        <span>目标设备</span>
        <strong>{{ activeDevice ? 1 : 0 }}</strong>
        <small>{{ activeDevice ? readableDeviceName(activeDevice) : '未选择设备' }}</small>
      </article>
    </section>

    <section class="page-grid">
      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="设备池" title="在线设备" description="只保留 managed device 视角，点击后进入单机接管。" />
          <div class="compact-list">
            <article
              v-for="device in onlineDevices"
              :key="device.id"
              class="compact-row"
              :style="activeDevice?.id === device.id ? 'box-shadow: inset 0 0 0 1px rgba(45,91,255,0.32); background: rgba(45,91,255,0.08);' : ''"
              @click="selectDevice(device)"
              style="cursor:pointer;"
            >
              <header>
                <strong>{{ readableDeviceName(device) }}</strong>
                <StatusPill :label="statusLabel(device.status)" :tone="statusTone(device.status)" />
              </header>
              <p>{{ device.group_name || '未分组' }} · {{ device.port || device.api_port || '--' }}</p>
            </article>
          </div>
        </div>
      </article>

      <article class="glass-panel">
        <div class="panel-body stack">
          <SectionHeader eyebrow="主画布" title="截图 / 控制" description="点击画面触发中心 tap；控制按钮对应真实接口。" />
          <div class="media-frame">
            <img
              v-if="frameSrc"
              :src="frameSrc"
              alt="设备截图"
              @click="tapAtCenter"
            />
            <div v-else class="empty-state" style="margin: 18px;">先启动会话并刷新截图。</div>
            <div class="micro-orbit">
              <svg viewBox="0 0 100 100" preserveAspectRatio="none">
                <path d="M8,50 C20,14 80,14 92,50 C80,86 20,86 8,50 Z" />
              </svg>
            </div>
          </div>
          <div class="split-fields">
            <div class="field-stack">
              <label>文本输入</label>
              <input v-model="inputText" placeholder="发送到 control/input" />
            </div>
            <div class="field-stack">
              <label>预设按键</label>
              <select v-model.number="keycode">
                <option :value="3">HOME (3)</option>
                <option :value="4">BACK (4)</option>
                <option :value="82">MENU (82)</option>
              </select>
            </div>
          </div>
          <div class="button-row">
            <button class="ghost-button" @click="tapAtCenter">中心点击</button>
            <button class="ghost-button" @click="swipeUp">上滑</button>
            <button class="ghost-button" @click="sendKey">发送按键</button>
            <button class="button" @click="sendText">发送文本</button>
          </div>
          <div class="compact-list">
            <article v-for="item in interactionLog" :key="item.id" class="compact-row">
              <header>
                <strong>{{ item.title }}</strong>
                <small>{{ item.time }}</small>
              </header>
              <p>{{ item.detail }}</p>
            </article>
          </div>
        </div>
      </article>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import SectionHeader from '../components/SectionHeader.vue'
import StatusPill from '../components/StatusPill.vue'
import {
  fetchScreenshot,
  fetchStreamingDevices,
  sendInput,
  sendKeyevent,
  sendSwipe,
  sendTap,
  startStreaming,
  stopStreaming
} from '../api/streaming'
import { formatDateTime, readableDeviceName, statusLabel, statusTone } from '../lib/format'

const devices = ref([])
const activeDevice = ref(null)
const screenshotPayload = ref(null)
const inputText = ref('')
const keycode = ref(4)
const interactionFeedback = ref('等待操作')
const interactionCount = ref(0)
const interactionLog = ref([])

const frameSrc = computed(() => {
  const image = screenshotPayload.value?.image
  if (!image) return ''
  return `data:image/png;base64,${image}`
})

const onlineDevices = computed(() => devices.value.filter((item) => String(item.status || '').toLowerCase() === 'online'))

const pushLog = (title, detail) => {
  interactionCount.value += 1
  interactionLog.value = [
    {
      id: `${Date.now()}-${interactionCount.value}`,
      title,
      detail,
      time: formatDateTime(new Date().toISOString())
    },
    ...interactionLog.value
  ].slice(0, 6)
}

const loadDevices = async () => {
  devices.value = await fetchStreamingDevices()
  if (!activeDevice.value && onlineDevices.value.length) {
    activeDevice.value = onlineDevices.value[0]
  }
}

const selectDevice = async (device) => {
  activeDevice.value = device
  screenshotPayload.value = null
  interactionFeedback.value = `已切换到 ${readableDeviceName(device)}`
  pushLog('切换设备', readableDeviceName(device))
}

const startSession = async (streamType) => {
  if (!activeDevice.value) return
  await startStreaming(activeDevice.value.id, { stream_type: streamType, quality: 'high' })
  await refreshFrame()
  interactionFeedback.value = `${streamType} 会话已启动`
  pushLog('启动会话', `${readableDeviceName(activeDevice.value)} · ${streamType}`)
}

const stopSession = async () => {
  if (!activeDevice.value) return
  await stopStreaming(activeDevice.value.id)
  interactionFeedback.value = '投屏会话已停止'
  pushLog('停止会话', readableDeviceName(activeDevice.value))
}

const refreshFrame = async () => {
  if (!activeDevice.value) return
  screenshotPayload.value = await fetchScreenshot(activeDevice.value.id, 'high')
  interactionFeedback.value = screenshotPayload.value?.stale ? '已回退到最近缓存截图' : '截图已刷新'
  pushLog('刷新截图', screenshotPayload.value?.stale ? '回退到缓存截图' : '获取新截图')
}

const tapAtCenter = async () => {
  if (!activeDevice.value) return
  const width = Number(screenshotPayload.value?.width || 720)
  const height = Number(screenshotPayload.value?.height || 1280)
  await sendTap(activeDevice.value.id, { x: Math.floor(width / 2), y: Math.floor(height / 2) })
  interactionFeedback.value = '已发送中心点击'
  pushLog('中心点击', `${Math.floor(width / 2)}, ${Math.floor(height / 2)}`)
}

const swipeUp = async () => {
  if (!activeDevice.value) return
  const width = Number(screenshotPayload.value?.width || 720)
  const height = Number(screenshotPayload.value?.height || 1280)
  await sendSwipe(activeDevice.value.id, {
    x1: Math.floor(width / 2),
    y1: Math.floor(height * 0.76),
    x2: Math.floor(width / 2),
    y2: Math.floor(height * 0.26),
    duration: 280
  })
  interactionFeedback.value = '已发送上滑'
  pushLog('发送滑动', '从底部 76% 滑到顶部 26%')
}

const sendKey = async () => {
  if (!activeDevice.value) return
  await sendKeyevent(activeDevice.value.id, keycode.value)
  interactionFeedback.value = `已发送 keycode ${keycode.value}`
  pushLog('发送按键', `keycode ${keycode.value}`)
}

const sendText = async () => {
  if (!activeDevice.value || !inputText.value.trim()) return
  await sendInput(activeDevice.value.id, inputText.value.trim())
  interactionFeedback.value = '文本已发送'
  pushLog('发送文本', inputText.value.trim())
}

onMounted(loadDevices)
</script>

/**
 * WebSocket钩子
 * 提供连接管理、自动重连、心跳和消息回调
 */
import { ref, onUnmounted } from 'vue'

export function useWebSocket(url, options = {}) {
  const ws = ref(null)
  const isConnected = ref(false)
  const messages = ref([])
  const error = ref(null)
  const debugEnabled = import.meta.env.DEV

  const {
    onMessage = null,
    onOpen = null,
    onClose = null,
    reconnect = true,
    reconnectDelay = 3000,
    heartbeatInterval = 30000,
    maxMessages = 200
  } = options

  let heartbeatTimer = null
  let reconnectTimer = null
  let manuallyClosed = false

  const resolveUrl = () => (typeof url === 'function' ? url() : url)

  const clearHeartbeat = () => {
    if (heartbeatTimer) {
      window.clearInterval(heartbeatTimer)
      heartbeatTimer = null
    }
  }

  const clearReconnect = () => {
    if (reconnectTimer) {
      window.clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
  }

  const startHeartbeat = () => {
    clearHeartbeat()
    heartbeatTimer = window.setInterval(() => {
      if (ws.value && ws.value.readyState === WebSocket.OPEN) {
        ws.value.send(JSON.stringify({ type: 'ping' }))
      }
    }, heartbeatInterval)
  }

  const scheduleReconnect = () => {
    if (!reconnect || manuallyClosed) {
      return
    }
    clearReconnect()
    reconnectTimer = window.setTimeout(() => {
      connect()
    }, reconnectDelay)
  }

  const connect = () => {
    const targetUrl = resolveUrl()
    if (!targetUrl) {
      return
    }

    manuallyClosed = false
    clearReconnect()
    clearHeartbeat()

    try {
      ws.value = new WebSocket(targetUrl)

      ws.value.onopen = () => {
        isConnected.value = true
        error.value = null
        startHeartbeat()
        if (debugEnabled) {
          console.log('WebSocket连接成功:', targetUrl)
        }
        onOpen?.()
      }

      ws.value.onmessage = (event) => {
        try {
          const message = JSON.parse(event.data)
          messages.value = [...messages.value.slice(-(maxMessages - 1)), message]
          onMessage?.(message, event)
        } catch (e) {
          console.error('解析WebSocket消息失败:', e)
        }
      }

      ws.value.onerror = (err) => {
        error.value = err
        console.error('WebSocket错误:', err)
      }

      ws.value.onclose = (event) => {
        isConnected.value = false
        clearHeartbeat()
        if (debugEnabled) {
          console.log('WebSocket连接关闭')
        }
        onClose?.(event)
        if (!manuallyClosed) {
          scheduleReconnect()
        }
      }
    } catch (e) {
      error.value = e
      console.error('WebSocket连接失败:', e)
      scheduleReconnect()
    }
  }

  const disconnect = () => {
    manuallyClosed = true
    clearReconnect()
    clearHeartbeat()
    if (ws.value) {
      ws.value.close()
      ws.value = null
    }
  }

  const send = (data) => {
    if (ws.value && ws.value.readyState === WebSocket.OPEN) {
      ws.value.send(JSON.stringify(data))
      return true
    }
    console.warn('WebSocket未连接，无法发送消息')
    return false
  }

  onUnmounted(() => {
    disconnect()
  })

  return {
    ws,
    isConnected,
    messages,
    error,
    connect,
    disconnect,
    send
  }
}

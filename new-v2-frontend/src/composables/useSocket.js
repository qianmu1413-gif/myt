import { onBeforeUnmount, ref } from 'vue'

export const useSocket = (urlFactory, { onMessage, reconnectDelay = 2500 } = {}) => {
  const isConnected = ref(false)
  const lastEvent = ref(null)
  const error = ref('')
  let socket = null
  let timer = null
  let manualClose = false

  const cleanupTimer = () => {
    if (timer) {
      window.clearTimeout(timer)
      timer = null
    }
  }

  const connect = () => {
    cleanupTimer()
    manualClose = false
    const url = typeof urlFactory === 'function' ? urlFactory() : urlFactory
    if (!url) return
    socket = new WebSocket(url)
    socket.onopen = () => {
      isConnected.value = true
      error.value = ''
    }
    socket.onmessage = (event) => {
      try {
        const payload = JSON.parse(event.data)
        lastEvent.value = payload
        if (payload?.type === 'connected') return
        if (payload?.type === 'pong') return
        onMessage?.(payload)
      } catch (err) {
        error.value = String(err?.message || err)
      }
    }
    socket.onerror = () => {
      error.value = '实时连接异常'
    }
    socket.onclose = () => {
      isConnected.value = false
      if (!manualClose) {
        timer = window.setTimeout(connect, reconnectDelay)
      }
    }
  }

  const ping = () => {
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: 'ping' }))
    }
  }

  const close = () => {
    manualClose = true
    cleanupTimer()
    if (socket) {
      socket.close()
      socket = null
    }
  }

  onBeforeUnmount(close)

  return {
    isConnected,
    lastEvent,
    error,
    connect,
    close,
    ping
  }
}

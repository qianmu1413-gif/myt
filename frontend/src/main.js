import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { ElLoadingDirective } from 'element-plus'
import 'element-plus/es/components/loading/style/css'
import 'element-plus/es/components/message/style/css'
import 'element-plus/es/components/message-box/style/css'
import App from './App.vue'
import router from './router'
import './styles/redesign-v2.css'
import './styles/app-rebuild.css'
import './styles/reference-frame.css'
import './styles/operable-ui.css'
import './styles/theme-refresh.css'
import './styles/figma-redesign.css'

const showDebugDetails = import.meta.env.DEV

const benignWindowErrorPatterns = [
  'ResizeObserver loop completed with undelivered notifications',
  'ResizeObserver loop limit exceeded'
]

const getErrorDetailText = (error) => {
  if (!error) return ''
  if (typeof error === 'string') return error
  return error.stack || error.message || String(error)
}

const shouldIgnoreWindowError = (error) => {
  const detail = getErrorDetailText(error)
  return benignWindowErrorPatterns.some((pattern) => detail.includes(pattern))
}

const createErrorScreen = ({ title, message, detail }) => {
  const wrapper = document.createElement('div')
  wrapper.style.minHeight = '100vh'
  wrapper.style.padding = '48px 24px'
  wrapper.style.background = '#07111c'
  wrapper.style.color = '#f4f8ff'
  wrapper.style.fontFamily = 'Inter,PingFang SC,Microsoft YaHei,sans-serif'

  const card = document.createElement('div')
  card.style.maxWidth = '1080px'
  card.style.margin = '0 auto'
  card.style.padding = '28px 32px'
  card.style.border = '1px solid rgba(255,255,255,.12)'
  card.style.borderRadius = '24px'
  card.style.background = 'rgba(8,16,28,.88)'
  card.style.boxShadow = '0 24px 60px rgba(0,0,0,.28)'

  const heading = document.createElement('div')
  heading.style.fontSize = '28px'
  heading.style.fontWeight = '800'
  heading.style.lineHeight = '1.3'
  heading.textContent = title

  const description = document.createElement('p')
  description.style.margin = '12px 0 0'
  description.style.color = 'rgba(244,248,255,.72)'
  description.style.fontSize = '14px'
  description.style.lineHeight = '1.8'
  description.textContent = message

  card.append(heading, description)

  if (detail) {
    const detailBlock = document.createElement('pre')
    detailBlock.style.margin = '24px 0 0'
    detailBlock.style.padding = '18px 20px'
    detailBlock.style.overflow = 'auto'
    detailBlock.style.borderRadius = '18px'
    detailBlock.style.background = 'rgba(0,0,0,.34)'
    detailBlock.style.color = '#ffd4d7'
    detailBlock.style.fontSize = '13px'
    detailBlock.style.lineHeight = '1.7'
    detailBlock.style.whiteSpace = 'pre-wrap'
    detailBlock.style.wordBreak = 'break-word'
    detailBlock.textContent = detail
    card.appendChild(detailBlock)
  }

  wrapper.appendChild(card)
  return wrapper
}

const renderFatalBootError = (phase, error) => {
  const target = document.querySelector('#app') || document.body
  const title = phase ? `前端启动失败：${phase}` : '前端启动失败'
  const detail = getErrorDetailText(error || '未知错误')

  const screen = createErrorScreen({
    title,
    message: showDebugDetails
      ? '页面没有正常渲染，我已经把前端异常直接显示出来，方便继续定位。'
      : '页面没有正常渲染，请稍后重试；如持续失败，请联系管理员查看前端日志。',
    detail: showDebugDetails ? detail : ''
  })

  target.replaceChildren(screen)
}

if (showDebugDetails) {
  window.addEventListener('error', (event) => {
    const error = event.error || event.message
    if (shouldIgnoreWindowError(error)) {
      console.warn('[window error ignored]', error)
      return
    }
    renderFatalBootError('window error', error)
  })

  window.addEventListener('unhandledrejection', (event) => {
    if (shouldIgnoreWindowError(event.reason)) {
      console.warn('[unhandled rejection ignored]', event.reason)
      return
    }
    renderFatalBootError('unhandled rejection', event.reason)
  })
}

const app = createApp(App)
const pinia = createPinia()

app.use(pinia)
app.use(router)
app.directive('loading', ElLoadingDirective)
app.config.errorHandler = (error, instance, info) => {
  console.error('[app error]', info, error, instance)
  renderFatalBootError(info || 'render', error)
}

try {
  app.mount('#app')
} catch (error) {
  console.error('[app mount failed]', error)
  renderFatalBootError('mount', error)
}

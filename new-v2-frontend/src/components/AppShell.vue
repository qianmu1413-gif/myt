<template>
  <div class="app-shell">
    <header class="shell-header">
      <div class="shell-header__brand">
        <div class="shell-header__mark">MYT</div>
        <div>
          <strong>魔云腾 v2</strong>
          <p>从真实功能链路反推界面，不保留空装饰。</p>
        </div>
      </div>

      <div class="shell-header__meta">
        <div class="shell-header__path">
          <span>总览</span>
          <i></i>
          <span>执行</span>
          <i></i>
          <span>接管</span>
          <i></i>
          <span>回看</span>
        </div>
        <div class="shell-header__route">
          <strong>{{ route.meta?.title || '功能工作区' }}</strong>
          <p>{{ route.meta?.subtitle || '围绕接口与状态建模。' }}</p>
        </div>
      </div>
    </header>

    <div class="shell-body">
      <aside class="shell-nav glass-panel">
        <div class="panel-body">
          <nav class="shell-nav__stack">
            <RouterLink
              v-for="item in navItems"
              :key="item.to"
              :to="item.to"
              class="shell-nav__item"
              :class="{ active: route.path === item.to }"
            >
              <div>
                <span>{{ item.index }}</span>
                <strong>{{ item.label }}</strong>
              </div>
              <small>{{ item.note }}</small>
            </RouterLink>
          </nav>
        </div>
      </aside>

      <main class="shell-main">
        <slot />
      </main>
    </div>
  </div>
</template>

<script setup>
import { useRoute } from 'vue-router'

const route = useRoute()

const navItems = [
  { index: '01', label: '总览', note: '资源、风险、任务入口', to: '/overview' },
  { index: '02', label: '批量注册', note: '坑位 / 设备到注册批次', to: '/batch-register' },
  { index: '03', label: '投屏控制', note: '进入单机接管', to: '/streaming' },
  { index: '04', label: '批量发布', note: '可发文账号与模板', to: '/account-ops' },
  { index: '05', label: '批量养号', note: '只给可执行账号排程', to: '/nurturing' },
  { index: '06', label: '私信工作台', note: '同步与会话追踪', to: '/inbox' }
]
</script>

<style scoped>
.shell-header {
  position: sticky;
  top: 0;
  z-index: 20;
  display: grid;
  grid-template-columns: minmax(220px, 360px) minmax(0, 1fr);
  gap: 18px;
  align-items: center;
  min-height: var(--header-height);
  padding: 16px 24px;
  background: rgba(237, 241, 244, 0.7);
  backdrop-filter: blur(18px);
  border-bottom: 1px solid rgba(255, 255, 255, 0.5);
}

.shell-header__brand,
.shell-header__meta {
  display: flex;
  align-items: center;
  gap: 16px;
}

.shell-header__mark {
  display: grid;
  place-items: center;
  width: 52px;
  height: 52px;
  border-radius: 18px;
  color: white;
  background: linear-gradient(145deg, #1537b8, #678cff);
  box-shadow: 0 18px 38px rgba(45, 91, 255, 0.24);
  letter-spacing: 0.08em;
  font-weight: 800;
}

.shell-header strong {
  display: block;
  font-size: 15px;
}

.shell-header p {
  margin: 6px 0 0;
  color: var(--text-soft);
  font-size: 13px;
}

.shell-header__meta {
  justify-content: space-between;
}

.shell-header__path {
  display: flex;
  align-items: center;
  gap: 10px;
  color: var(--text-faint);
  font-size: 12px;
  text-transform: uppercase;
  letter-spacing: 0.12em;
}

.shell-header__path i {
  width: 22px;
  height: 1px;
  background: rgba(17, 24, 39, 0.18);
}

.shell-header__route {
  text-align: right;
}

.shell-body {
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  gap: 20px;
  width: min(calc(100vw - 32px), calc(var(--max-width) + 240px));
  margin: 22px auto 0;
  padding-bottom: 44px;
}

.shell-nav {
  position: sticky;
  top: calc(var(--header-height) + 18px);
  height: fit-content;
}

.shell-nav__stack {
  display: grid;
  gap: 10px;
}

.shell-nav__item {
  display: grid;
  gap: 8px;
  padding: 14px 16px;
  border-radius: 22px;
  color: var(--text-soft);
  background: rgba(255, 255, 255, 0.3);
  transition:
    transform 180ms var(--ease-standard),
    background 180ms var(--ease-standard),
    color 180ms var(--ease-standard);
}

.shell-nav__item div {
  display: flex;
  align-items: center;
  gap: 10px;
}

.shell-nav__item span {
  color: var(--text-faint);
  font-size: 12px;
  letter-spacing: 0.12em;
}

.shell-nav__item.active {
  color: var(--text);
  background: rgba(255, 255, 255, 0.72);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.55);
  transform: translateX(6px);
}

.shell-nav__item.active span {
  color: var(--accent);
}

.shell-main {
  min-width: 0;
}

@media (max-width: 1180px) {
  .shell-header,
  .shell-body {
    grid-template-columns: 1fr;
  }

  .shell-nav {
    position: static;
  }

  .shell-header__meta {
    flex-direction: column;
    align-items: flex-start;
  }

  .shell-header__route {
    text-align: left;
  }
}
</style>

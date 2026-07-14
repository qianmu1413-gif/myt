import { createRouter, createWebHistory } from 'vue-router'
import OverviewView from '../views/OverviewView.vue'
import BatchRegisterView from '../views/BatchRegisterView.vue'
import StreamingView from '../views/StreamingView.vue'
import AccountOpsView from '../views/AccountOpsView.vue'
import NurturingView from '../views/NurturingView.vue'
import InboxView from '../views/InboxView.vue'

const routes = [
  {
    path: '/',
    redirect: '/overview'
  },
  {
    path: '/overview',
    component: OverviewView,
    meta: {
      title: '总览',
      subtitle: '先看资源可用性，再进入批量执行。'
    }
  },
  {
    path: '/batch-register',
    component: BatchRegisterView,
    meta: {
      title: '批量注册',
      subtitle: '按坑位或设备组装注册批次，并实时盯进度。'
    }
  },
  {
    path: '/streaming',
    component: StreamingView,
    meta: {
      title: '投屏控制',
      subtitle: '从截图/投屏进入单机接管，直接触控。'
    }
  },
  {
    path: '/account-ops',
    component: AccountOpsView,
    meta: {
      title: '批量发布',
      subtitle: '围绕可发布账号下发内容模板并回看批次。'
    }
  },
  {
    path: '/nurturing',
    component: NurturingView,
    meta: {
      title: '批量养号',
      subtitle: '只对可执行账号配置搜索/浏览节奏。'
    }
  },
  {
    path: '/inbox',
    component: InboxView,
    meta: {
      title: '私信工作台',
      subtitle: '同步会话、筛席位、追踪消息，不虚构发送能力。'
    }
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 }
  }
})

router.afterEach((to) => {
  const base = '魔云腾 v2'
  document.title = to.meta?.title ? `${to.meta.title} · ${base}` : base
})

export default router

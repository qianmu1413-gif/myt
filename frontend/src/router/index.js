import { createRouter, createWebHistory } from 'vue-router'
import Layout from '../components/Layout.vue'

const Dashboard = () => import('../views/DashboardDelivery.vue')
const AccountWorkbench = () => import('../views/AccountWorkbench.vue')
const MessageCenter = () => import('../views/MessageCenter.vue')
const DeviceManage = () => import('../views/DeviceManage.vue')
const DeviceSlots = () => import('../views/DeviceSlots.vue')
const BackupCenter = () => import('../views/BackupCenter.vue')
const AccountManage = () => import('../views/AccountManage.vue')
const TaskManage = () => import('../views/TaskManage.vue')
const Statistics = () => import('../views/Statistics.vue')
const BatchRegister = () => import('../views/BatchRegister.vue')
const AccountOpsWorkbench = () => import('../views/AccountOpsWorkbench.vue')
const ContentStudio = () => import('../views/ContentStudio.vue')
const StreamingWall = () => import('../views/StreamingWall.vue')
const NurturingCenter = () => import('../views/NurturingCenter.vue')
const LegacyCreatorEntry = () => import('../views/LegacyCreatorEntry.vue')
const FalseNoteReport = () => import('../views/FalseNoteReport.vue')

const routes = [
  {
    path: '/',
    redirect: '/overview'
  },
  {
    path: '/console',
    redirect: '/overview'
  },
  {
    path: '/',
    component: Layout,
    children: [
      {
        path: 'dashboard',
        name: 'AccountWorkbench',
        component: AccountWorkbench,
        meta: {
          section: '核心操作',
          title: '账号工作台',
          subtitle: '筛选账号，再进入发布或养号。',
          fullScreenWorkspace: true,
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'workspace',
        redirect: '/overview'
      },
      {
        path: 'overview',
        name: 'DashboardOverview',
        component: Dashboard,
        meta: {
          section: '核心操作',
          title: '总览看板',
          subtitle: '今日重点、风险和入口。',
          headerMode: 'compact'
        }
      },
      {
        path: 'messages',
        name: 'MessageCenter',
        component: MessageCenter,
        meta: {
          section: '核心操作',
          title: '私信回复',
          subtitle: '集中处理私信回复。',
          fullScreenWorkspace: true,
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'streaming',
        name: 'StreamingWall',
        component: StreamingWall,
        meta: {
          section: '核心操作',
          title: '投屏显示',
          subtitle: '筛设备、开投屏、直接接管。',
          workspaceMode: 'focus',
          headerMode: 'compact'
        }
      },
      {
        path: 'batch-register',
        name: 'BatchRegister',
        component: BatchRegister,
        meta: {
          section: '核心操作',
          title: '批量注册',
          subtitle: '定模式、目标和规模，再启动。',
          workspaceMode: 'focus',
          headerMode: 'compact'
        }
      },
      {
        path: 'batch-register/settings',
        name: 'BatchRegisterSettings',
        component: BatchRegister,
        meta: {
          section: '核心操作',
          title: '注册设置',
          subtitle: '维护注册默认设置。',
          workspaceMode: 'focus',
          headerMode: 'compact'
        }
      },
      {
        path: 'account-ops',
        name: 'AccountOpsWorkbench',
        component: AccountOpsWorkbench,
        meta: {
          section: '核心操作',
          title: '批量发布',
          subtitle: '批量发文、模板和任务监控。',
          fullScreenWorkspace: true,
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'content-studio',
        name: 'ContentStudio',
        component: ContentStudio,
        meta: {
          section: '核心操作',
          title: '内容工坊',
          subtitle: '对标、草稿和发布统一处理。',
          fullScreenWorkspace: true,
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'false-note-reports',
        name: 'FalseNoteReport',
        component: FalseNoteReport,
        meta: {
          section: '核心操作',
          title: '虚假笔记举报',
          subtitle: '核验线索、证据和举报说明。',
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'creator-legacy',
        name: 'LegacyCreatorEntry',
        component: LegacyCreatorEntry,
        meta: {
          section: '核心操作',
          title: '旧版创作台',
          subtitle: '进入创作台。',
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'ai-publish',
        redirect: { path: '/content-studio', query: { tab: 'publish' } }
      },
      {
        path: 'ai-publish-legacy',
        redirect: { path: '/content-studio', query: { tab: 'publish' } }
      },
      {
        path: 'nurturing',
        name: 'NurturingCenter',
        component: NurturingCenter,
        meta: {
          section: '核心操作',
          title: '批量养号',
          subtitle: '选账号、配任务、批量启动。',
          fullScreenWorkspace: true,
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'devices',
        name: 'DeviceManage',
        component: DeviceManage,
        meta: {
          section: '资源支撑',
          title: '云机管理',
          subtitle: '管理云机资源。',
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'device-slots',
        name: 'DeviceSlots',
        component: DeviceSlots,
        meta: {
          section: '资源支撑',
          title: '设备坑位',
          subtitle: '统一维护坑位、订单和设备绑定。',
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'accounts',
        name: 'AccountManage',
        component: AccountManage,
        meta: {
          section: '资源支撑',
          title: '账号资产',
          subtitle: '管理账号资产。',
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'tasks',
        name: 'TaskManage',
        component: TaskManage,
        meta: {
          section: '资源支撑',
          title: '任务中心',
          subtitle: '跟踪任务进度。',
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'backups',
        name: 'BackupCenter',
        component: BackupCenter,
        meta: {
          section: '资源支撑',
          title: '云机备份',
          subtitle: '管理备份和恢复。',
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      },
      {
        path: 'statistics',
        name: 'Statistics',
        component: Statistics,
        meta: {
          section: '资源支撑',
          title: '统计分析',
          subtitle: '查看在线率、任务和风险。',
          headerMode: 'compact',
          hideSectionSwitcher: true
        }
      }
    ]
  }
]

const updateDocumentMeta = (routeMeta = {}) => {
  if (typeof document === 'undefined') {
    return
  }

  const baseTitle = '魔云腾'
  const title = routeMeta.title ? `${routeMeta.title}｜${baseTitle}` : baseTitle
  const description = routeMeta.description || routeMeta.subtitle || '魔云腾企业级云机运营平台，统一管理云机设备、账号资产、任务中心、投屏、批量注册与批量养号链路。'

  document.title = title

  let descriptionMeta = document.querySelector('meta[name="description"]')
  if (!descriptionMeta) {
    descriptionMeta = document.createElement('meta')
    descriptionMeta.setAttribute('name', 'description')
    document.head.appendChild(descriptionMeta)
  }

  descriptionMeta.setAttribute('content', description)
}

const router = createRouter({
  history: createWebHistory(),
  routes,
  scrollBehavior() {
    return { top: 0 }
  }
})

router.afterEach((to) => {
  updateDocumentMeta(to.meta || {})
})

export default router

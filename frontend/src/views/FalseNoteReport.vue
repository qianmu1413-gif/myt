<template>
  <div class="false-report-page">
    <section class="report-head">
      <div class="report-head__copy">
        <span>小红书线索核验</span>
        <h1>虚假笔记举报台</h1>
        <p>把疑似虚假笔记、作者信息、证据链和举报说明放在同一处，提交前先做人工核验。</p>
      </div>

      <div class="report-head__actions">
        <el-button :icon="Plus" type="primary" @click="openAddDialog">新增线索</el-button>
        <el-button :icon="CopyDocument" @click="copyReport" :disabled="!selectedCase">复制文案</el-button>
      </div>
    </section>

    <section class="report-metrics" aria-label="举报线索概览">
      <article v-for="metric in metrics" :key="metric.label" class="report-metric">
        <span>{{ metric.label }}</span>
        <strong>{{ metric.value }}</strong>
        <small>{{ metric.note }}</small>
      </article>
    </section>

    <section class="report-workspace">
      <aside class="report-queue">
        <div class="report-queue__tools">
          <el-input
            v-model="searchText"
            :prefix-icon="Search"
            placeholder="搜索作者、标题、链接"
            clearable
          />

          <div class="report-filter" role="tablist" aria-label="线索筛选">
            <button
              v-for="filter in filters"
              :key="filter.value"
              type="button"
              :class="{ active: activeFilter === filter.value }"
              @click="activeFilter = filter.value"
            >
              {{ filter.label }}
            </button>
          </div>
        </div>

        <div class="case-list">
          <button
            v-for="item in filteredCases"
            :key="item.id"
            type="button"
            class="case-row"
            :class="{ active: selectedId === item.id }"
            @click="selectCase(item.id)"
          >
            <span class="case-row__top">
              <strong>{{ item.author }}</strong>
              <em :class="statusClass(item.status)">{{ statusLabel(item.status) }}</em>
            </span>
            <span class="case-row__title">{{ item.title }}</span>
            <span class="case-row__meta">
              <i :class="severityClass(item.severity)">{{ severityLabel(item.severity) }}</i>
              <span>{{ item.confidence }}% 可信度</span>
            </span>
          </button>

          <div v-if="!filteredCases.length" class="empty-queue">
            <el-icon><Search /></el-icon>
            <span>没有匹配线索</span>
          </div>
        </div>
      </aside>

      <main v-if="selectedCase" class="report-detail">
        <section class="note-panel note-panel--hero">
          <div class="note-panel__head">
            <div>
              <span class="note-panel__eyebrow">当前笔记</span>
              <h2>{{ selectedCase.title }}</h2>
            </div>
            <el-tag :type="statusTagType(selectedCase.status)" effect="light">{{ statusLabel(selectedCase.status) }}</el-tag>
          </div>

          <div class="note-summary">
            <div class="author-block">
              <span class="author-block__avatar">{{ selectedCase.author.slice(0, 1) }}</span>
              <div>
                <strong>{{ selectedCase.author }}</strong>
                <small>小红书号：{{ selectedCase.authorId }}</small>
              </div>
            </div>

            <div class="summary-grid">
              <article>
                <span>疑点类型</span>
                <strong>{{ categoryLabel(selectedCase.category) }}</strong>
              </article>
              <article>
                <span>风险等级</span>
                <strong>{{ severityLabel(selectedCase.severity) }}</strong>
              </article>
              <article>
                <span>创建时间</span>
                <strong>{{ selectedCase.createdAt }}</strong>
              </article>
            </div>
          </div>

          <p class="case-summary">{{ selectedCase.summary }}</p>

          <div class="note-links">
            <a :href="selectedCase.noteUrl" target="_blank" rel="noreferrer">
              <el-icon><Link /></el-icon>
              笔记链接
            </a>
            <a :href="selectedCase.authorUrl" target="_blank" rel="noreferrer">
              <el-icon><User /></el-icon>
              作者主页
            </a>
          </div>
        </section>

        <section class="note-panel">
          <div class="note-panel__head">
            <div>
              <span class="note-panel__eyebrow">核验结果</span>
              <h2>举报依据</h2>
            </div>
            <strong class="confidence-pill">{{ selectedCase.confidence }}%</strong>
          </div>

          <div class="signal-list">
            <button
              v-for="signal in allSignals"
              :key="signal"
              type="button"
              class="signal-chip"
              :class="{ active: selectedCase.signals.includes(signal) }"
              @click="toggleSignal(signal)"
            >
              <el-icon><Select /></el-icon>
              {{ signal }}
            </button>
          </div>

          <div class="readiness-list">
            <article v-for="item in readinessItems" :key="item.label" :class="{ passed: item.passed }">
              <el-icon><CircleCheck /></el-icon>
              <div>
                <strong>{{ item.label }}</strong>
                <span>{{ item.note }}</span>
              </div>
            </article>
          </div>
        </section>

        <section class="note-panel">
          <div class="note-panel__head">
            <div>
              <span class="note-panel__eyebrow">证据链</span>
              <h2>截图、链接和对照材料</h2>
            </div>
            <button type="button" class="text-button" @click="addEvidence">
              <el-icon><Plus /></el-icon>
              添加证据
            </button>
          </div>

          <div class="evidence-table">
            <article v-for="(evidence, index) in selectedCase.evidences" :key="`${selectedCase.id}-${index}`" class="evidence-row">
              <div class="evidence-row__type">{{ evidence.type }}</div>
              <div class="evidence-row__body">
                <strong>{{ evidence.label }}</strong>
                <span>{{ evidence.finding }}</span>
                <small>{{ evidence.source }}</small>
              </div>
              <el-select v-model="evidence.strength" size="small" class="strength-select">
                <el-option label="强" value="strong" />
                <el-option label="中" value="medium" />
                <el-option label="弱" value="weak" />
              </el-select>
            </article>
          </div>
        </section>
      </main>

      <aside v-if="selectedCase" class="report-composer">
        <section class="composer-panel">
          <div class="composer-panel__head">
            <div>
              <span>举报提交</span>
              <h2>说明文案</h2>
            </div>
            <el-icon><DocumentChecked /></el-icon>
          </div>

          <label class="field-label" for="report-reason">平台举报原因</label>
          <el-select id="report-reason" v-model="selectedCase.reportReason" class="reason-select">
            <el-option v-for="reason in reportReasons" :key="reason" :label="reason" :value="reason" />
          </el-select>

          <label class="field-label" for="report-action">希望平台核查</label>
          <el-input
            id="report-action"
            v-model="selectedCase.requestedAction"
            type="textarea"
            :rows="3"
            resize="none"
          />

          <div class="report-copy">
            <pre>{{ generatedReport }}</pre>
          </div>

          <div class="composer-actions">
            <el-button :icon="CopyDocument" type="primary" @click="copyReport">复制举报文案</el-button>
            <el-button :icon="Clock" @click="markStatus('needEvidence')">待补证</el-button>
            <el-button :icon="CircleCheck" @click="markStatus('submitted')">已提交</el-button>
          </div>
        </section>

        <section class="audit-panel">
          <div class="audit-panel__head">
            <el-icon><Warning /></el-icon>
            <strong>提交前检查</strong>
          </div>
          <p>仅提交可核验事实、截图和链接。证据不足时先补证，避免把个人体验差异或观点争议当成虚假信息。</p>
        </section>
      </aside>
    </section>

    <el-dialog v-model="addDialogVisible" title="新增举报线索" width="680px" class="report-dialog">
      <el-form label-position="top">
        <div class="dialog-grid">
          <el-form-item label="作者昵称">
            <el-input v-model="draft.author" placeholder="例如：某某探店" />
          </el-form-item>
          <el-form-item label="小红书号">
            <el-input v-model="draft.authorId" placeholder="作者主页展示的账号 ID" />
          </el-form-item>
        </div>

        <el-form-item label="笔记标题">
          <el-input v-model="draft.title" placeholder="输入疑似虚假笔记标题" />
        </el-form-item>

        <el-form-item label="笔记链接">
          <el-input v-model="draft.noteUrl" placeholder="https://www.xiaohongshu.com/..." />
        </el-form-item>

        <div class="dialog-grid">
          <el-form-item label="疑点类型">
            <el-select v-model="draft.category">
              <el-option v-for="item in categories" :key="item.value" :label="item.label" :value="item.value" />
            </el-select>
          </el-form-item>
          <el-form-item label="风险等级">
            <el-select v-model="draft.severity">
              <el-option label="高" value="high" />
              <el-option label="中" value="medium" />
              <el-option label="低" value="low" />
            </el-select>
          </el-form-item>
        </div>

        <el-form-item label="核心疑点">
          <el-select v-model="draft.signals" multiple collapse-tags collapse-tags-tooltip>
            <el-option v-for="signal in allSignals" :key="signal" :label="signal" :value="signal" />
          </el-select>
        </el-form-item>

        <el-form-item label="线索摘要">
          <el-input v-model="draft.summary" type="textarea" :rows="4" resize="none" />
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="addDialogVisible = false">取消</el-button>
        <el-button type="primary" @click="createCase">保存线索</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import {
  CircleCheck,
  Clock,
  CopyDocument,
  DocumentChecked,
  Link,
  Plus,
  Search,
  Select,
  User,
  Warning
} from '@element-plus/icons-vue'

const STORAGE_KEY = 'moyunteng:false-note-reports:v1'

const filters = [
  { label: '全部', value: 'all' },
  { label: '可提交', value: 'ready' },
  { label: '待补证', value: 'needEvidence' },
  { label: '已提交', value: 'submitted' }
]

const categories = [
  { value: 'false_claim', label: '虚假效果/虚假体验' },
  { value: 'hidden_ad', label: '隐性商业推广' },
  { value: 'fake_identity', label: '身份/资质不实' },
  { value: 'fake_price', label: '价格/优惠不实' },
  { value: 'unsafe_trade', label: '引流交易风险' }
]

const statusMap = {
  pending: { label: '待核验', tone: 'warning', tag: 'warning' },
  ready: { label: '可提交', tone: 'success', tag: 'success' },
  needEvidence: { label: '待补证', tone: 'danger', tag: 'danger' },
  submitted: { label: '已提交', tone: 'muted', tag: 'info' }
}

const severityMap = {
  high: { label: '高风险', tone: 'danger' },
  medium: { label: '中风险', tone: 'warning' },
  low: { label: '低风险', tone: 'muted' }
}

const reportReasons = [
  '虚假不实信息',
  '夸大宣传/误导消费',
  '未标明商业推广',
  '违规引流交易',
  '假冒身份/资质'
]

const allSignals = [
  '夸大功效/结果承诺',
  '前后对比图疑似盗用',
  '未标明广告合作',
  '价格或优惠信息不一致',
  '作者身份/资质无法核验',
  '诱导私信或站外交易',
  '与官方信息明显冲突'
]

const initialCases = [
  {
    id: 'case-001',
    author: '江南探店局',
    authorId: 'rednote_8842',
    authorUrl: 'https://www.xiaohongshu.com/user/profile/example-001',
    title: '三天改善闭口，亲测这个套装太绝了',
    noteUrl: 'https://www.xiaohongshu.com/explore/example-001',
    createdAt: '2026-05-10 10:20',
    category: 'false_claim',
    severity: 'high',
    confidence: 86,
    status: 'ready',
    reportReason: '虚假不实信息',
    summary: '笔记以个人体验形式承诺短期明显效果，但图片来源、功效表述和评论区引导均存在可疑点。',
    requestedAction: '请平台核查笔记中的功效承诺、图片来源和评论区私信引导，必要时要求作者补充真实体验与合作披露。',
    signals: ['夸大功效/结果承诺', '前后对比图疑似盗用', '诱导私信或站外交易'],
    evidences: [
      {
        type: '截图',
        label: '笔记正文截图',
        source: '本地截图 2026-05-10 10:14',
        finding: '正文出现“三天改善”“不用去医院”等确定性表述。',
        strength: 'strong'
      },
      {
        type: '链接',
        label: '相同图片来源',
        source: '图片反搜结果链接',
        finding: '前后对比图与两年前其他平台内容高度相似。',
        strength: 'strong'
      },
      {
        type: '评论',
        label: '私信引导',
        source: '评论区截图',
        finding: '作者多次回复“私我发渠道”，疑似站外交易引导。',
        strength: 'medium'
      }
    ]
  },
  {
    id: 'case-002',
    author: '小城租房日记',
    authorId: 'xhs_726391',
    authorUrl: 'https://www.xiaohongshu.com/user/profile/example-002',
    title: '市中心整租只要 800，房东直租无中介',
    noteUrl: 'https://www.xiaohongshu.com/explore/example-002',
    createdAt: '2026-05-09 18:42',
    category: 'fake_price',
    severity: 'medium',
    confidence: 64,
    status: 'needEvidence',
    reportReason: '夸大宣传/误导消费',
    summary: '标题价格与详情页、评论回复价格不一致，疑似以低价吸引咨询。',
    requestedAction: '请平台核查该房源价格、房源真实性以及是否存在低价引流。',
    signals: ['价格或优惠信息不一致', '诱导私信或站外交易'],
    evidences: [
      {
        type: '截图',
        label: '标题与正文价格不一致',
        source: '本地截图 2026-05-09 18:30',
        finding: '标题写 800 元，正文补充“短租价，长租另算”。',
        strength: 'medium'
      },
      {
        type: '评论',
        label: '评论区二次报价',
        source: '评论区截图',
        finding: '作者回复实际月租为 1800 元起。',
        strength: 'medium'
      }
    ]
  },
  {
    id: 'case-003',
    author: '海边疗愈师安安',
    authorId: 'anan_life_55',
    authorUrl: 'https://www.xiaohongshu.com/user/profile/example-003',
    title: '情绪咨询师亲测，10 分钟解决焦虑',
    noteUrl: 'https://www.xiaohongshu.com/explore/example-003',
    createdAt: '2026-05-08 09:11',
    category: 'fake_identity',
    severity: 'high',
    confidence: 78,
    status: 'pending',
    reportReason: '假冒身份/资质',
    summary: '作者以专业咨询师身份进行强效果承诺，但主页未展示可核验证书，评论区引导付费咨询。',
    requestedAction: '请平台核查作者资质、服务宣传和站外付费引导。',
    signals: ['作者身份/资质无法核验', '夸大功效/结果承诺', '诱导私信或站外交易'],
    evidences: [
      {
        type: '主页',
        label: '资质信息缺失',
        source: '作者主页截图',
        finding: '主页标注“疗愈师”，未展示机构、证书编号或执业信息。',
        strength: 'medium'
      },
      {
        type: '截图',
        label: '强效果表述',
        source: '笔记截图',
        finding: '正文出现“10 分钟解决焦虑”等确定性承诺。',
        strength: 'strong'
      }
    ]
  }
]

const getStoredCases = () => {
  if (typeof window === 'undefined') {
    return initialCases
  }

  try {
    const raw = window.localStorage.getItem(STORAGE_KEY)
    const parsed = raw ? JSON.parse(raw) : null
    return Array.isArray(parsed) && parsed.length ? parsed : initialCases
  } catch (error) {
    console.warn('failed to load report cases', error)
    return initialCases
  }
}

const cases = ref(getStoredCases())
const selectedId = ref(cases.value[0]?.id || '')
const activeFilter = ref('all')
const searchText = ref('')
const addDialogVisible = ref(false)

const draft = reactive({
  author: '',
  authorId: '',
  title: '',
  noteUrl: '',
  category: 'false_claim',
  severity: 'medium',
  summary: '',
  signals: []
})

const selectedCase = computed(() => cases.value.find((item) => item.id === selectedId.value) || cases.value[0])

const filteredCases = computed(() => {
  const keyword = searchText.value.trim().toLowerCase()
  return cases.value.filter((item) => {
    const matchFilter = activeFilter.value === 'all' || item.status === activeFilter.value
    const matchKeyword = !keyword || [
      item.author,
      item.authorId,
      item.title,
      item.noteUrl,
      item.summary
    ].some((value) => String(value || '').toLowerCase().includes(keyword))
    return matchFilter && matchKeyword
  })
})

const metrics = computed(() => {
  const total = cases.value.length
  const ready = cases.value.filter((item) => item.status === 'ready').length
  const needEvidence = cases.value.filter((item) => item.status === 'needEvidence').length
  const submitted = cases.value.filter((item) => item.status === 'submitted').length
  const avgConfidence = total
    ? Math.round(cases.value.reduce((sum, item) => sum + Number(item.confidence || 0), 0) / total)
    : 0

  return [
    { label: '线索总数', value: total, note: '人工录入' },
    { label: '可提交', value: ready, note: '证据较完整' },
    { label: '待补证', value: needEvidence, note: '先补材料' },
    { label: '平均可信度', value: `${avgConfidence}%`, note: `${submitted} 条已提交` }
  ]
})

const readinessItems = computed(() => {
  const item = selectedCase.value
  if (!item) {
    return []
  }

  const strongEvidenceCount = item.evidences.filter((evidence) => evidence.strength === 'strong').length
  return [
    {
      label: '笔记和作者可定位',
      note: item.noteUrl && item.authorId ? '链接与账号信息已记录' : '缺少链接或账号信息',
      passed: Boolean(item.noteUrl && item.authorId)
    },
    {
      label: '虚假点清晰',
      note: item.signals.length >= 2 ? '已选中多个可核查疑点' : '建议至少明确两个疑点',
      passed: item.signals.length >= 2
    },
    {
      label: '证据不少于两条',
      note: `${item.evidences.length} 条材料`,
      passed: item.evidences.length >= 2
    },
    {
      label: '包含强证据',
      note: `${strongEvidenceCount} 条强证据`,
      passed: strongEvidenceCount >= 1
    }
  ]
})

const generatedReport = computed(() => {
  const item = selectedCase.value
  if (!item) {
    return ''
  }

  const signals = item.signals.length ? item.signals.join('、') : '待补充'
  const evidenceText = item.evidences
    .map((evidence, index) => `${index + 1}. ${evidence.label}：${evidence.finding}（来源：${evidence.source}）`)
    .join('\n')

  return [
    `举报原因：${item.reportReason}`,
    `举报对象：${item.author}（小红书号：${item.authorId}）`,
    `笔记标题：${item.title}`,
    `笔记链接：${item.noteUrl}`,
    '',
    `疑似问题：${signals}`,
    `核验摘要：${item.summary}`,
    '',
    '证据材料：',
    evidenceText || '待补充截图、链接或对照材料。',
    '',
    `希望平台核查：${item.requestedAction}`,
    '',
    '说明：以上内容基于人工可核验材料整理，仅提交事实、截图和链接，请平台按社区规则进一步核查。'
  ].join('\n')
})

watch(cases, (value) => {
  if (typeof window === 'undefined') {
    return
  }

  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(value))
}, { deep: true })

const statusLabel = (status) => statusMap[status]?.label || '待核验'
const statusClass = (status) => `tone-${statusMap[status]?.tone || 'muted'}`
const statusTagType = (status) => statusMap[status]?.tag || 'info'
const severityLabel = (severity) => severityMap[severity]?.label || '待评估'
const severityClass = (severity) => `tone-${severityMap[severity]?.tone || 'muted'}`
const categoryLabel = (category) => categories.find((item) => item.value === category)?.label || '未分类'

const selectCase = (id) => {
  selectedId.value = id
}

const toggleSignal = (signal) => {
  const item = selectedCase.value
  if (!item) {
    return
  }

  const index = item.signals.indexOf(signal)
  if (index >= 0) {
    item.signals.splice(index, 1)
  } else {
    item.signals.push(signal)
  }
}

const addEvidence = () => {
  const item = selectedCase.value
  if (!item) {
    return
  }

  item.evidences.push({
    type: '材料',
    label: '新证据',
    source: '待补充来源',
    finding: '待补充核验结论',
    strength: 'weak'
  })
}

const copyReport = async () => {
  if (!generatedReport.value) {
    return
  }

  try {
    await navigator.clipboard.writeText(generatedReport.value)
    ElMessage.success('举报文案已复制')
  } catch (error) {
    const textarea = document.createElement('textarea')
    textarea.value = generatedReport.value
    textarea.setAttribute('readonly', 'readonly')
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    document.execCommand('copy')
    document.body.removeChild(textarea)
    ElMessage.success('举报文案已复制')
  }
}

const markStatus = (status) => {
  if (!selectedCase.value) {
    return
  }

  selectedCase.value.status = status
  ElMessage.success(`已标记为${statusLabel(status)}`)
}

const resetDraft = () => {
  draft.author = ''
  draft.authorId = ''
  draft.title = ''
  draft.noteUrl = ''
  draft.category = 'false_claim'
  draft.severity = 'medium'
  draft.summary = ''
  draft.signals = []
}

const openAddDialog = () => {
  resetDraft()
  addDialogVisible.value = true
}

const createCase = () => {
  if (!draft.author.trim() || !draft.title.trim() || !draft.noteUrl.trim()) {
    ElMessage.warning('请填写作者、标题和笔记链接')
    return
  }

  const now = new Date()
  const createdAt = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')} ${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`
  const id = `case-${Date.now()}`

  const newCase = {
    id,
    author: draft.author.trim(),
    authorId: draft.authorId.trim() || '待补充',
    authorUrl: 'https://www.xiaohongshu.com/',
    title: draft.title.trim(),
    noteUrl: draft.noteUrl.trim(),
    createdAt,
    category: draft.category,
    severity: draft.severity,
    confidence: draft.signals.length >= 2 ? 68 : 45,
    status: draft.signals.length >= 2 ? 'pending' : 'needEvidence',
    reportReason: reportReasons[0],
    summary: draft.summary.trim() || '待补充核验摘要。',
    requestedAction: '请平台核查该笔记是否存在虚假不实、误导宣传或违规引流。',
    signals: [...draft.signals],
    evidences: [
      {
        type: '材料',
        label: '初始线索',
        source: '人工录入',
        finding: draft.summary.trim() || '待补充核验结论',
        strength: 'weak'
      }
    ]
  }

  cases.value.unshift(newCase)
  selectedId.value = id
  addDialogVisible.value = false
  ElMessage.success('线索已保存')
}
</script>

<style scoped>
.false-report-page {
  display: grid;
  gap: 16px;
  color: #17202a;
}

.report-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
  padding: 22px 24px;
  border: 1px solid rgba(23, 32, 42, 0.08);
  border-radius: 8px;
  background: linear-gradient(135deg, #ffffff 0%, #f7faf9 48%, #fff6f5 100%);
  box-shadow: 0 12px 30px rgba(23, 32, 42, 0.05);
}

.report-head__copy {
  min-width: 0;
}

.report-head__copy span,
.note-panel__eyebrow,
.composer-panel__head span {
  display: block;
  color: #7b5560;
  font-size: 12px;
  font-weight: 800;
  letter-spacing: 0;
}

.report-head__copy h1 {
  margin: 6px 0 8px;
  color: #101828;
  font-size: 30px;
  line-height: 1.15;
}

.report-head__copy p {
  max-width: 720px;
  margin: 0;
  color: rgba(23, 32, 42, 0.68);
  font-size: 14px;
  line-height: 1.7;
}

.report-head__actions,
.composer-actions,
.note-links {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.report-metrics {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.report-metric {
  min-width: 0;
  padding: 16px 18px;
  border: 1px solid rgba(23, 32, 42, 0.08);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.94);
}

.report-metric span,
.summary-grid span,
.field-label {
  color: rgba(23, 32, 42, 0.55);
  font-size: 12px;
  font-weight: 700;
}

.report-metric strong {
  display: block;
  margin-top: 8px;
  color: #101828;
  font-size: 28px;
  line-height: 1;
}

.report-metric small {
  display: block;
  margin-top: 8px;
  color: rgba(23, 32, 42, 0.55);
}

.report-workspace {
  display: grid;
  grid-template-columns: minmax(260px, 320px) minmax(0, 1fr) minmax(300px, 360px);
  gap: 14px;
  align-items: start;
}

.report-queue,
.note-panel,
.composer-panel,
.audit-panel {
  min-width: 0;
  border: 1px solid rgba(23, 32, 42, 0.08);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.95);
  box-shadow: 0 10px 24px rgba(23, 32, 42, 0.04);
}

.report-queue {
  position: sticky;
  top: 82px;
  padding: 14px;
}

.report-queue__tools {
  display: grid;
  gap: 12px;
}

.report-filter {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  padding: 3px;
  border: 1px solid rgba(23, 32, 42, 0.08);
  border-radius: 8px;
  background: #f4f6f8;
}

.report-filter button {
  min-width: 0;
  height: 34px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(23, 32, 42, 0.6);
  cursor: pointer;
  font-size: 12px;
  font-weight: 700;
}

.report-filter button.active {
  background: #1f2937;
  color: #ffffff;
}

.case-list,
.report-detail,
.report-composer {
  display: grid;
  gap: 12px;
}

.case-list {
  margin-top: 12px;
}

.case-row {
  width: 100%;
  display: grid;
  gap: 8px;
  padding: 14px;
  border: 1px solid rgba(23, 32, 42, 0.08);
  border-radius: 8px;
  background: #ffffff;
  color: #17202a;
  text-align: left;
  cursor: pointer;
}

.case-row.active {
  border-color: #cf3f54;
  background: #fff7f8;
  box-shadow: inset 3px 0 0 #cf3f54;
}

.case-row__top,
.case-row__meta,
.note-panel__head,
.composer-panel__head,
.audit-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.case-row__top strong,
.author-block strong,
.summary-grid strong,
.evidence-row__body strong,
.readiness-list strong {
  color: #101828;
  font-weight: 800;
}

.case-row__top em,
.case-row__meta i {
  flex: 0 0 auto;
  padding: 4px 8px;
  border-radius: 999px;
  font-style: normal;
  font-size: 11px;
  font-weight: 800;
}

.case-row__title {
  min-width: 0;
  color: rgba(23, 32, 42, 0.78);
  font-size: 13px;
  line-height: 1.5;
}

.case-row__meta {
  color: rgba(23, 32, 42, 0.5);
  font-size: 12px;
}

.tone-success {
  background: #eaf7ee;
  color: #177245;
}

.tone-warning {
  background: #fff4de;
  color: #a56000;
}

.tone-danger {
  background: #fff0f2;
  color: #bd2e45;
}

.tone-muted {
  background: #eef1f4;
  color: #607080;
}

.note-panel {
  padding: 18px;
}

.note-panel--hero {
  background:
    linear-gradient(135deg, rgba(255, 255, 255, 0.96), rgba(255, 249, 246, 0.96)),
    #ffffff;
}

.note-panel__head h2,
.composer-panel__head h2 {
  margin: 4px 0 0;
  color: #101828;
  font-size: 19px;
  line-height: 1.35;
}

.note-summary {
  display: grid;
  grid-template-columns: minmax(220px, 1fr) minmax(0, 1.4fr);
  gap: 14px;
  margin-top: 18px;
}

.author-block {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  padding: 14px;
  border-radius: 8px;
  background: #f7f9fa;
}

.author-block__avatar {
  width: 44px;
  height: 44px;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
  border-radius: 8px;
  background: #17202a;
  color: #ffffff;
  font-weight: 900;
}

.author-block small,
.evidence-row__body small,
.readiness-list span {
  display: block;
  margin-top: 4px;
  color: rgba(23, 32, 42, 0.52);
  font-size: 12px;
}

.summary-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.summary-grid article {
  min-width: 0;
  padding: 14px;
  border-radius: 8px;
  background: #f7f9fa;
}

.summary-grid strong {
  display: block;
  margin-top: 6px;
  font-size: 13px;
  line-height: 1.45;
}

.case-summary {
  margin: 16px 0 0;
  color: rgba(23, 32, 42, 0.72);
  line-height: 1.8;
}

.note-links {
  margin-top: 16px;
}

.note-links a,
.text-button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  padding: 0 12px;
  border: 1px solid rgba(23, 32, 42, 0.1);
  border-radius: 8px;
  background: #ffffff;
  color: #17202a;
  text-decoration: none;
  font-size: 13px;
  font-weight: 700;
}

.text-button {
  cursor: pointer;
}

.confidence-pill {
  padding: 9px 12px;
  border-radius: 999px;
  background: #e7f6f2;
  color: #16735f;
}

.signal-list {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 16px;
}

.signal-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  min-height: 34px;
  padding: 0 12px;
  border: 1px solid rgba(23, 32, 42, 0.1);
  border-radius: 999px;
  background: #ffffff;
  color: rgba(23, 32, 42, 0.66);
  cursor: pointer;
  font-size: 13px;
  font-weight: 700;
}

.signal-chip.active {
  border-color: #cf3f54;
  background: #fff1f3;
  color: #bd2e45;
}

.readiness-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 16px;
}

.readiness-list article {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
  padding: 12px;
  border: 1px solid rgba(23, 32, 42, 0.08);
  border-radius: 8px;
  background: #f8fafb;
}

.readiness-list article :deep(.el-icon) {
  margin-top: 2px;
  color: #9aa5b1;
}

.readiness-list article.passed :deep(.el-icon) {
  color: #177245;
}

.evidence-table {
  display: grid;
  gap: 10px;
  margin-top: 16px;
}

.evidence-row {
  display: grid;
  grid-template-columns: 72px minmax(0, 1fr) 92px;
  gap: 12px;
  align-items: center;
  padding: 12px;
  border: 1px solid rgba(23, 32, 42, 0.08);
  border-radius: 8px;
  background: #fbfcfd;
}

.evidence-row__type {
  display: grid;
  place-items: center;
  min-height: 42px;
  border-radius: 8px;
  background: #edf6f4;
  color: #16735f;
  font-size: 12px;
  font-weight: 900;
}

.evidence-row__body {
  min-width: 0;
}

.evidence-row__body span {
  display: block;
  margin-top: 4px;
  color: rgba(23, 32, 42, 0.68);
  line-height: 1.55;
}

.strength-select {
  width: 92px;
}

.composer-panel {
  position: sticky;
  top: 82px;
  padding: 18px;
}

.composer-panel__head {
  margin-bottom: 16px;
}

.composer-panel__head :deep(.el-icon) {
  width: 38px;
  height: 38px;
  border-radius: 8px;
  background: #fff0f2;
  color: #bd2e45;
}

.field-label {
  display: block;
  margin: 14px 0 8px;
}

.reason-select {
  width: 100%;
}

.report-copy {
  max-height: 360px;
  margin-top: 14px;
  overflow: auto;
  border: 1px solid rgba(23, 32, 42, 0.08);
  border-radius: 8px;
  background: #101828;
}

.report-copy pre {
  margin: 0;
  padding: 14px;
  color: #f7fafc;
  font-family: "SFMono-Regular", Consolas, "Liberation Mono", monospace;
  font-size: 12px;
  line-height: 1.75;
  white-space: pre-wrap;
  word-break: break-word;
}

.composer-actions {
  margin-top: 14px;
}

.composer-actions :deep(.el-button) {
  margin-left: 0;
}

.audit-panel {
  padding: 16px;
  background: #fffaf2;
}

.audit-panel__head {
  justify-content: flex-start;
  color: #8a5400;
}

.audit-panel p {
  margin: 10px 0 0;
  color: rgba(23, 32, 42, 0.66);
  font-size: 13px;
  line-height: 1.75;
}

.empty-queue {
  display: grid;
  place-items: center;
  gap: 8px;
  min-height: 160px;
  color: rgba(23, 32, 42, 0.5);
}

.dialog-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

@media (max-width: 1320px) {
  .report-workspace {
    grid-template-columns: minmax(240px, 300px) minmax(0, 1fr);
  }

  .report-composer {
    grid-column: 1 / -1;
  }

  .composer-panel {
    position: static;
  }
}

@media (max-width: 980px) {
  .report-head,
  .note-summary,
  .report-workspace {
    grid-template-columns: 1fr;
  }

  .report-head {
    display: grid;
  }

  .report-metrics,
  .summary-grid,
  .readiness-list {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .report-queue {
    position: static;
  }
}

@media (max-width: 640px) {
  .report-head {
    padding: 18px;
  }

  .report-head__copy h1 {
    font-size: 24px;
  }

  .report-metrics,
  .summary-grid,
  .readiness-list,
  .dialog-grid {
    grid-template-columns: 1fr;
  }

  .evidence-row {
    grid-template-columns: 1fr;
  }

  .strength-select {
    width: 100%;
  }
}
</style>

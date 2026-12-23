<script setup>
import { computed, onMounted, onUnmounted, ref, watch, watchEffect } from 'vue'
import {
  ArrowDownToLine, ArrowRight, ArrowUpRight, Bot, Check, ChevronRight, CircleAlert, CircleHelp,
  FileArchive, FileInput, Github, Inbox, Layers, ListChecks, LoaderCircle, Moon, Plus, Radar, Search, Sun, Upload, X, Zap,
} from 'lucide-vue-next'
import AuditReport from './AuditReport.vue'
import CodeAgentLogin from './CodeAgentLogin.vue'
import Overview from './Overview.vue'
import ImportDialog from './ImportDialog.vue'
import TaskProgress from './TaskProgress.vue'
import { createNavigation, dashboardUrl, historyUrl, taskUrl } from './navigation.js'

const offlinePackage = import.meta.env.VITE_CODEAGENT_BUNDLE
const scanModes = {
  deep: { label: '深度审计', icon: Layers },
  standard: { label: '标准审计', icon: ListChecks },
  quick: { label: '快速审计', icon: Zap },
  threat: { label: '威胁建模', icon: Radar },
}
const fileInput = ref()
const selectedFile = ref(null)
const dragging = ref(false)
const submitting = ref(false)
const error = ref('')
const jobs = ref([])
const health = ref(null)
const current = ref(null)

const totals = ref(null)
const updated = ref('')
const refreshing = ref(false)
const saving = ref(false)
const serviceError = ref('')
const account = ref()
const dialog = ref()
const importDialog = ref()
const reportView = ref()
const dialogType = ref('')
const dark = ref(document.documentElement.dataset.theme === 'dark')
const toast = ref('')
let refreshId = 0
let timer
let hideToast
let loading = false

const labels = {
  queued: '排队中', running: '审查中', failed: '失败', waiting: '待提交结果', draft: '草稿', completed: '已完成', partial: '部分覆盖',
}

const example = {
  id: 'example', mode: 'audit', name: 'example-service.zip', status: 'partial', scan_mode: 'standard',
  report: {
    partial_reasons: ['仅作展示，不计入看板统计。'],
    metadata: { scope_paths: ['src/release.ts'] }, coverage: { unresolved: [] }, artifact_names: [],
    summary: { found: 1, confirmed: 0, static_confirmed: 0, needs_validation: 1, rejected: 0,
      severity: { critical: 0, high: 0, medium: 0, low: 0, informational: 0 } },
    findings: [{
      verdict: 'needs_validation', fingerprint: 'DEMO-001', title: '发布审计记录可追溯',
      description: '示例中的正式发布记录只保存版本与操作人，缺少关联变更单号。',
      claimed_root_cause: '记录字段可能不完整', blockers: ['变更系统是否另有记录尚待核实。'],
      evidence: [{ file: 'src/release.ts', line: 24, description: '记录版本和操作人。' }], trace: [],
    }],
  },
}

const { route, go, follow, back, field } = createNavigation(() =>
  !submitting.value && !saving.value && !importDialog.value?.busy &&
  (!current.value || reportView.value?.canLeave() !== false))
const page = computed(() => route.value.page)
const scanMode = field('mode', 'standard', [...Object.keys(scanModes), 'codeagent'])
const agentSelected = computed(() => scanMode.value === 'codeagent')
const agentBlocked = computed(() => agentSelected.value && !health.value?.codeagent?.ready)
const promptLogin = computed(() => agentSelected.value && (account.value?.active || account.value?.needsLogin))
const search = field('q')
const status = field('status', 'all', Object.keys(labels))
const retention = computed(() => health.value?.retention_days == null ? '' :
  health.value.retention_days ? '记录保留 ' + health.value.retention_days + ' 天' : '记录保留至手动删除')
const dashboard = computed(() => page.value === 'upload')
const recent = computed(() => dashboard.value ? jobs.value.slice(0, 5) : jobs.value.filter(job =>
  (status.value === 'all' || job.status === status.value) &&
  job.name.toLowerCase().includes(search.value.trim().toLowerCase())))
const limit = computed(() => health.value?.upload_limit_bytes || 0)
const serviceLabel = computed(() => {
  if (serviceError.value) return '服务离线'
  if (!health.value) return '检查服务'
  if (health.value.codeagent?.enabled) return health.value.codeagent.ready ? '桥接已连接' : '桥接未就绪'
  return '服务已就绪'
})
function explain(kind) {
  dialogType.value = kind
  dialog.value.showModal()
}
function toggleTheme() {
  dark.value = !dark.value
  const theme = dark.value ? 'dark' : 'light'
  document.documentElement.dataset.theme = theme
  document.querySelector('meta[name="theme-color"]').content = dark.value ? '#191918' : '#fbfbfa'
  try { localStorage.setItem('sec-agent-appearance', theme) } catch {}
}
function notify(message) {
  toast.value = message
  clearTimeout(hideToast)
  hideToast = setTimeout(() => { toast.value = '' }, 2300)
}

async function request(path, options) {
  const response = await fetch(path, { cache: 'no-store', ...options })
  if (response.status === 204) return
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '请求失败，请重试。')
  return data
}

async function refresh(manual = false, silent = false) {
  if ((loading && !manual) || saving.value) return
  const serial = ++refreshId
  loading = true
  refreshing.value = manual
  try {
    const active = ['audit', 'codeagent'].includes(current.value?.mode) && ['queued','running'].includes(current.value.status)
    const [nextHealth, nextJobs, counts, detail] = await Promise.all([
      request('/api/health'), request('/api/audits'), request('/api/dashboard'),
      active ? request('/api/audits/' + current.value.id).catch(() => null) : null,
    ])
    if (serial !== refreshId) return
    if (detail && current.value?.id === detail.id) current.value = detail
    health.value = nextHealth
    jobs.value = nextJobs
    totals.value = counts
    updated.value = new Date().toLocaleTimeString('zh-CN', { hour12: false })
    serviceError.value = ''
    if (manual && !silent) notify('看板已更新')
  } catch {
    if (serial === refreshId) serviceError.value = '暂时无法连接审计服务，请稍后重试。'
  } finally {
    if (serial === refreshId) {
      loading = false
      refreshing.value = false
    }
  }
}

function pick(file) {
  error.value = ''
  selectedFile.value = null
  if (!file) return
  if (!/\.(zip|tar|tar\.gz|tgz)$/i.test(file.name)) {
    error.value = '请选择 ZIP、TAR、TAR.GZ 或 TGZ 格式的软件包。'
  } else if (!file.size || (limit.value && file.size > limit.value)) {
    error.value = file.size ? '软件包超过服务器设置的上传上限。' : '请选择非空软件包。'
  } else {
    selectedFile.value = file
  }
}

function onPick(event) {
  pick(event.target.files[0])
  event.target.value = ''
}

function onDrop(event) {
  dragging.value = false
  if (!submitting.value) pick(event.dataTransfer.files[0])
}

async function submit() {
  if (!selectedFile.value || submitting.value || !health.value || serviceError.value || agentBlocked.value || promptLogin.value) return
  submitting.value = true
  error.value = ''
  try {
    const mode = agentSelected.value ? 'codeagent' : scanMode.value === 'threat' ? 'threat' : 'audit'
    const params = new URLSearchParams({ filename: selectedFile.value.name, mode })
    if (mode === 'audit') params.set('profile', scanMode.value)
    const job = await request('/api/audits?' + params.toString(), {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: selectedFile.value,
    })
    selectedFile.value = null
    scanMode.value = 'standard'
    show(job)
    await refresh()
  } catch (cause) {
    error.value = cause.message
  } finally {
    submitting.value = false
  }
}


let pendingDetail
async function loadPage() {
  pendingDetail?.abort()
  error.value = ''
  dragging.value = false
  dialog.value?.close()
  importDialog.value?.close()
  window.scrollTo(0, 0)
  const { id } = route.value
  if (id && id === current.value?.id) return
  current.value = null
  if (!id) return
  if (id === 'example') {
    current.value = example
    return
  }
  const controller = new AbortController()
  pendingDetail = controller
  try {
    const job = await request('/api/audits/' + encodeURIComponent(id), { signal: controller.signal })
    if (!controller.signal.aborted) current.value = job
  } catch (cause) {
    if (!controller.signal.aborted) error.value = cause.message || '无法读取任务，请稍后重试。'
  }
}
watch([page, () => route.value.id], loadPage, { immediate: true, flush: 'sync' })
watchEffect(() => {
  const title = { upload: '审计看板', history: '审计记录', report: current.value?.name || '任务详情',
    missing: '页面不存在' }
  document.title = title[page.value] + ' · Sec Agent'
})

function show(job) {
  current.value = job
  go(taskUrl(job.id), { force: true })
}

async function updatedJob(job) {
  if (route.value.id !== job.id) return
  current.value = job
  await refresh(true, true)
}

async function deleted() {
  back(true)
  await refresh(true, true)
  notify('任务已删除')
}

async function imported(job) {
  show(job)
  await refresh(true, true)
  notify(job.duplicate ? '已打开相同报告，未重复计数' : '报告已导入')
}

async function confirm(index, confirmed) {
  if (saving.value) return
  const job = current.value
  saving.value = true
  error.value = ''
  ++refreshId
  loading = false
  refreshing.value = false
  try {
    const data = await request('/api/audits/' + job.id + '/findings/' + index + '/confirmation', {
      method: 'PUT',
      headers: { 'Content-Type':'application/json' },
      body: JSON.stringify({confirmed}),
    })
    job.report.findings[index].review_status = data.review_status
    totals.value = data.totals
    const row = jobs.value.find(item => item.id === job.id)
    const count = job.report.findings.filter(item => item.review_status === 'confirmed').length
    if (row) row.confirmed = count
    if (job.report.summary) job.report.summary.confirmed = count
    notify(confirmed ? '已确认为问题，看板已更新' : '已撤销确认，看板已更新')
  } catch (cause) {
    if (job === current.value) error.value = cause.message
    else notify('确认状态保存失败')
  } finally {
    saving.value = false
  }
}

function size(bytes) {
  if (bytes >= 1024 ** 3) return +(bytes / 1024 ** 3).toFixed(1) + ' GB'
  if (bytes >= 1024 ** 2) return +(bytes / 1024 ** 2).toFixed(1) + ' MB'
  if (bytes >= 1024) return +(bytes / 1024).toFixed(1) + ' KB'
  return bytes + ' B'
}

function time(date) {
  return new Date(date).toLocaleString('zh-CN', { month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hour12:false })
}

onMounted(() => {
  refresh()
  timer = setInterval(() => {
    if (!document.hidden) refresh()
  }, 3500)
})
onUnmounted(() => {
  pendingDetail?.abort()
  clearInterval(timer)
  clearTimeout(hideToast)
})
</script>

<template>
  <header class="topbar">
    <div class="container topbar-inner">
      <a class="brand" aria-label="Sec Agent 首页" :href="dashboardUrl" @click="follow">
        <svg viewBox="0 0 32 32" width="29" height="29" fill="none" stroke="currentColor" stroke-width="1.65" aria-hidden="true">
          <circle cx="16" cy="16" r="14"/>
          <g transform="rotate(-32 16 16)">
            <ellipse cx="16" cy="16" rx="6.9" ry="14"/>
            <path d="M2 16h28M4.6 7.9Q16 11.2 27.4 7.9M4.6 24.1Q16 20.8 27.4 24.1"/>
          </g>
        </svg>
        Sec Agent
      </a>
      <nav aria-label="主菜单">
        <a :aria-current="dashboard ? 'page' : null" :href="dashboardUrl" @click="follow">审计看板</a>
        <a :aria-current="!dashboard ? 'page' : null" :href="historyUrl" @click="follow">审计记录</a>
      </nav>
      <div class="toolbar">
        <CodeAgentLogin v-if="health?.codeagent?.browser_login && !serviceError" ref="account" :request="request"/>
        <button v-else class="service" :title="serviceError || '查看服务状态'" @click="explain('help')">
          <span :class="['indicator', {ready:health && !serviceError && (!health.codeagent?.enabled || health.codeagent.ready)}]"></span>{{ serviceLabel }}
        </button>
        <span class="divider"></span>
        <button class="icon-button" :aria-label="dark?'切换浅色模式':'切换深色模式'" :title="dark?'浅色模式':'深色模式'" @click="toggleTheme">
          <Sun v-if="dark" :size="19"/><Moon v-else :size="19"/>
        </button>
        <button class="icon-button" aria-label="使用帮助" title="使用帮助" @click="explain('help')"><CircleHelp :size="19"/></button>
      </div>
    </div>
  </header>

  <main class="container">
    <p v-if="serviceError" role="alert" class="notice"><CircleAlert :size="16"/>{{ serviceError }}</p>
    <Transition name="page" mode="out-in">
      <AuditReport v-if="page === 'report' && current" ref="reportView" :key="current.id" :current="current"
        :phases="health?.phases" :request="request" @import="importDialog.open(current)"
        @updated="updatedJob" @deleted="deleted"
        :scan-mode-label="scanModes[current.scan_mode]?.label"
        :labels="labels" :saving="saving" :error="error" @back="back()" @confirm="confirm"/>
      <section v-else-if="page === 'report' || page === 'missing'" class="panel empty" key="load">
        <template v-if="page === 'missing' || error">
          <CircleAlert :size="22"/>
          <p role="alert">{{ page === 'missing' ? '页面不存在，请检查链接。' : error }}</p>
          <div class="row">
            <button class="small-link" @click="go(historyUrl, { replace: true })">查看审计记录</button>
            <button v-if="page === 'report'" class="small-link" @click="loadPage()">重试</button>
          </div>
        </template>
        <template v-else><LoaderCircle class="spinning" :size="20"/><span role="status">正在读取任务…</span></template>
      </section>
      <div v-else :key="page">
        <template v-if="dashboard">
          <Overview :totals="totals" :updated="updated" :refreshing="refreshing" @refresh="refresh(true)" @explain="explain('metrics')"/>
          <section class="dropzone" :class="{dragging,chosen:selectedFile}" aria-label="新建审计"
            @dragover.prevent="dragging = !submitting" @dragleave.prevent="dragging = false" @drop.prevent="onDrop">
            <input ref="fileInput" hidden type="file" accept=".zip,.tar,.tar.gz,.tgz" @change="onPick"/>
            <svg class="papers" viewBox="0 0 90 66" width="86" height="63" fill="var(--panel)" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">
              <g class="paper-left" stroke="var(--paper-line)" stroke-width="1.3">
                <rect x="12" y="12" rx="5" width="35" height="44" fill="var(--subtle)"/>
                <path d="M19 21h17M19 27h9M19 33h11M19 39h17"/>
              </g>
              <g class="paper-right" stroke="var(--paper-line)" stroke-width="1.3">
                <rect x="43" y="12" rx="5" width="35" height="44" fill="var(--subtle)"/>
                <path d="M51 21h20M51 27h20M51 33h13M51 39h18"/>
              </g>
              <g stroke="currentColor" stroke-width="1.6">
                <path d="M30 6h20l13 13v32q0 5-5 5H30q-5 0-5-5V11q0-5 5-5Z"/>
                <path d="M50 6v9q0 4 4 4h9"/>
                <path d="m38 29-5 5 5 5m12-10 5 5-5 5m-4-13-4 16" fill="none" stroke-width="2"/>
              </g>
            </svg>
            <div class="upload-body">
              <Transition name="fold" mode="out-in">
                <div v-if="!selectedFile" key="choose">
                  <h2>{{ dragging ? '松开以选择源码包' : '将源码包拖到这里' }}</h2>
                  <p>支持 ZIP、TAR、TAR.GZ、TGZ 格式<template v-if="limit">，最大 {{ size(limit) }}</template></p>
                </div>
                <div v-else key="selected">
                  <h2 class="selected-file" :title="selectedFile.name">{{ dragging ? '松开以替换源码包' : selectedFile.name }}</h2>
                  <p>{{ size(selectedFile.size) }} · 上传包处理后自动清理</p>
                </div>
              </Transition>
              <fieldset class="scan-modes" aria-label="扫描模式" aria-describedby="scan-mode-note" :disabled="submitting">
                <label v-for="(mode, key) in scanModes" :key="key">
                  <input v-model="scanMode" type="radio" name="scan_mode" :value="key"/>
                  <span><component :is="mode.icon" :size="16" aria-hidden="true"/>{{ mode.label }}</span>
                </label>
                <label v-if="health?.codeagent?.enabled" class="agent-mode">
                  <input v-model="scanMode" type="radio" name="scan_mode" value="codeagent"/>
                  <span><Bot :size="17" aria-hidden="true"/>CodeAgent 规范审查</span>
                </label>
              </fieldset>
              <p v-if="promptLogin" id="scan-mode-note" role="status">
                <button class="small-link" @click="account.open()">使用本人的 CodeAgent 账号完成授权<ArrowUpRight :size="15"/></button>
              </p>
              <p v-else-if="agentSelected" id="scan-mode-note" role="status">{{ agentBlocked ? health?.codeagent?.reason || 'CodeAgent 暂不可用' : '按规范分组，将选中的源码文本发送给已配置的 CodeAgent 模型。' }}</p>
              <p v-else id="scan-mode-note">{{ scanMode === 'threat' ? '打开已有威胁模型，或根据项目文件清单生成草稿。' : '六阶段审计由你手动记录进度并提交报告。' }}</p>
              <div v-if="!selectedFile" class="row upload-actions">
                <button class="button primary" @click="fileInput.click()"><Upload :size="16"/>上传源码包</button>
                <a class="button secondary" :href="taskUrl('example')" @click="follow">示例报告<ArrowUpRight :size="16"/></a>
              </div>
              <div v-else class="row upload-actions">
                <button v-if="promptLogin" class="button primary" @click="account.open()">登录 CodeAgent<ArrowUpRight :size="17"/></button>
                <button v-else class="button primary" :disabled="submitting || !health || !!serviceError || agentBlocked" @click="submit">
                  <LoaderCircle v-if="submitting" class="spinning" :size="17"/>{{ submitting ? '正在上传…' : agentSelected ? '启动规范审查' : scanMode === 'threat' ? '打开模型草稿' : '创建审计任务' }}
                  <ArrowRight v-if="!submitting" :size="17"/>
                </button>
                <button class="button secondary" :disabled="submitting" @click="pick(null)"><X :size="17"/>移除文件</button>
              </div>
            </div>
          </section>
          <p class="notice" v-if="error" role="alert"><CircleAlert :size="16"/>{{ error }}</p>
        </template>
        <div v-else class="page-title">
          <div><h1>审计记录</h1><p>共 {{ jobs.length }} 条任务 · {{ retention }}</p></div>
          <div class="row">
            <button class="button secondary" @click="importDialog.open()"><FileInput :size="16"/>导入报告</button>
            <a class="button primary" :href="dashboardUrl" @click="follow"><Plus :size="17"/>新建审计</a>
          </div>
        </div>

        <section class="history-panel">
          <div class="section-bar" v-if="dashboard">
            <h2>最近审计</h2>
            <div class="row">
              <button class="small-link" @click="importDialog.open()"><FileInput :size="15"/>导入报告</button>
              <span class="divider"></span>
              <a class="small-link" :href="historyUrl" @click="follow">查看全部 <ArrowRight :size="15"/></a>
            </div>
          </div>
          <div v-else class="row history-tools">
            <label class="search"><Search :size="17"/><input v-model="search" type="search" aria-label="搜索软件包" placeholder="搜索软件包名称"/></label>
            <select v-model="status" aria-label="筛选任务状态">
              <option value="all">全部状态</option>
              <option v-for="(text,key) in labels" :key="key" :value="key">{{ text }}</option>
            </select>
          </div>
          <p v-if="!dashboard && error" role="alert" class="notice">{{ error }}</p>
          <div class="panel job-list">
            <div class="job-header job-grid">
              <span>软件包名称</span><span>审计状态</span><span>扫描文件</span><span>代码行数</span>
              <span>发现问题</span><span>已确认</span><span>创建时间</span><span></span>
            </div>
            <div v-if="!recent.length" class="empty">
              <Inbox :size="25" :stroke-width="1.45"/>
              <strong v-if="!updated">{{ serviceError ? '审计记录暂不可用' : '正在获取审计记录…' }}</strong>
              <template v-else>
                <strong>{{ jobs.length ? '没有匹配的记录' : '暂无审计记录' }}</strong>
                <span v-if="jobs.length">请尝试其他名称或状态。</span>
              </template>
            </div>
            <a v-for="job in recent" :key="job.id" class="job-row job-grid" :href="taskUrl(job.id)" @click="follow">
              <span class="row job-name"><FileArchive :size="19"/><span>
                <strong :title="job.name">{{ job.name }}</strong>
                <small><template v-if="job.source">导入 · </template>{{ size(job.bytes) }}<template v-if="job.mode === 'threat'"> · 威胁建模</template><template v-else-if="job.mode === 'codeagent'"> · CodeAgent 规范审查</template><template v-else-if="scanModes[job.scan_mode]"> · {{ scanModes[job.scan_mode].label }}</template></small>
              </span></span>
              <span>
                <TaskProgress v-if="job.status === 'running'" :job="job" compact/>
                <span v-else :class="['badge', job.status]">{{ labels[job.status] }}</span>
              </span>
              <span data-title="文件">{{ job.files?.toLocaleString() ?? '—' }}</span>
              <span data-title="行数">{{ job.lines?.toLocaleString() ?? '—' }}</span>
              <span data-title="发现" :class="{highlight:job.found}">{{ job.found ?? '—' }}</span>
              <span data-title="确认">{{ job.confirmed ?? '—' }}</span>
              <span class="job-time">{{ time(job.created_at) }}</span>
              <ChevronRight class="chevron" :size="16"/>
            </a>
          </div>
        </section>
      </div>
    </Transition>
  </main>

  <ImportDialog ref="importDialog" :limit="health?.report_limit_bytes" :request="request" @imported="imported"/>
  <dialog ref="dialog" aria-labelledby="dialog-title" @click.self="dialog.close()">
    <div class="dialog-body">
      <div class="section-bar">
        <h2 id="dialog-title">{{ dialogType === 'metrics' ? '统计口径' : '服务与帮助' }}</h2>
        <button class="icon-button" aria-label="关闭" @click="dialog.close()"><X :size="21"/></button>
      </div>
      <template v-if="dialogType === 'metrics'">
        <p>看板累计完整或部分覆盖的六阶段报告和 CodeAgent 规范审查报告。不同任务分别计数，示例、待提交任务和威胁模型不计入。</p>
        <p>发现问题取自报告的问题列表。打开问题详情点击“确认为问题”后才计入已确认数，可撤销。</p>
        <p>导入报告中的静态确认和待验证项计入发现问题，已排除项和规范偏差单独统计。文件数和行数取自规范记录中已完成的部分。缺少规范记录时只统计台账中的已审路径。</p>
        <p>{{ retention }}。到期后保留累计数，手动删除任务会一并删除该任务的统计。</p>
      </template>
      <template v-else>
        <p class="engine-detail">{{ serviceLabel }}</p>
        <p v-if="serviceError">{{ serviceError }}</p>
        <p>选择或拖入源码包。快速、标准、深度是六阶段审计的三个档位。创建任务后手动记录进度，点击“提交审计结果”关联已有报告。这三个档位不会调用模型。</p>
        <p v-if="health?.codeagent?.browser_login">在页面右上角打开 CodeAgent 登录，在企业域控页面使用本人账号授权。桥接连接状态与个人账号登录状态分别显示。</p>
        <p v-if="health?.codeagent?.enabled">选择“CodeAgent 规范审查”后，服务会分组审查源码并自动生成报告。{{ health.codeagent.reason }}</p>
        <p v-else-if="health?.codeagent">此服务未启用 CodeAgent。请检查部署镜像和服务器登录目录。</p>
        <p>已有六阶段报告也可直接导入。打开审计记录可查看问题、架构分析、企业规范和覆盖范围，确认问题或下载原件。</p>
        <p>选择“威胁建模”后打开模型草稿，可编辑、预览和下载。上传包处理后自动清理。</p>
        <div class="dialog-links">
          <a class="small-link" href="https://github.com/f27691734/sec_agent" target="_blank" rel="noopener noreferrer"><Github :size="16"/> Sec Agent 项目</a>
          <a v-if="offlinePackage" class="small-link" :href="offlinePackage" download><ArrowDownToLine :size="16"/> 下载离线包</a>
        </div>
      </template>
    </div>
  </dialog>
  <Transition name="fold"><div class="toast row" v-if="toast" role="status"><Check :size="17"/>{{ toast }}</div></Transition>
</template>

<script setup>
import { computed, ref, onMounted, onUnmounted } from 'vue'
import {
  ArrowLeft, ArrowRight, Check, ChevronRight, CircleAlert, Download, FileArchive, FileInput,
  FileText, FolderUp, Layers, LoaderCircle, Network, ShieldCheck, Trash2,
} from 'lucide-vue-next'
import ImportDialog from './ImportDialog.vue'
import ImportedReport from './ImportedReport.vue'
import { renderArchitecture } from './architecture'

const modes = { audit: '六阶段审计', threat: '威胁建模' }
const profiles = { quick: '快速', standard: '标准', deep: '深度' }
const statuses = { waiting: '待提交结果', completed: '已完成', partial: '部分覆盖', draft: '草稿' }
const mode = ref('audit')
const profile = ref('standard')
const file = ref(null)
const picker = ref()
const importer = ref()
const history = ref([])
const job = ref(null)
const config = ref(null)
const working = ref(false)
const error = ref('')
const query = ref('')
const dragging = ref(false)
const documentText = ref('')
const preview = ref(false)
const original = ref(false)
const audit = computed(() => mode.value === 'audit')
const path = computed(() => '/api/audits/' + job.value?.id)
const dirty = computed(() => job.value?.mode === 'threat' && job.value.report.content !== documentText.value)
const rendered = computed(() => renderArchitecture(original.value ? job.value.report.original : documentText.value).html)
const records = computed(() => history.value.filter(row => row.mode === mode.value &&
  row.name.toLowerCase().includes(query.value.trim().toLowerCase())))
const date = value => new Date(value).toLocaleString('zh-CN', { hour12: false, dateStyle: 'short', timeStyle: 'short' })
const size = n => n < 1048576 ? Math.ceil(n / 1024) + ' KB' : (n / 1048576).toFixed(1) + ' MB'

async function request(url, options) {
  const res = await fetch(url, { cache: 'no-store', ...options })
  if (res.status === 204) return
  const data = await res.json()
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '请求参数无效，请检查输入。')
  return data
}
async function run(action) {
  if (working.value) return
  working.value = true
  error.value = ''
  try { await action() }
  catch (err) { error.value = err.message }
  finally { working.value = false }
}
async function refresh() {
  history.value = await request('/api/audits')
}
function leave(next) {
  if (working.value || (dirty.value && !window.confirm('尚有未保存的编辑，确定离开？'))) return
  job.value = null
  mode.value = next
  query.value = ''
  error.value = ''
  file.value = null
  profile.value = 'standard'
  run(refresh)
}
function show(data) {
  job.value = data
  mode.value = data.mode
  file.value = null
  error.value = ''
  preview.value = original.value = false
  documentText.value = data.mode === 'threat' ? data.report.content : ''
  window.scrollTo(0, 0)
}
function pick(files) {
  dragging.value = false
  if (working.value || !files.length) return
  const selected = files[0]
  error.value = ''
  file.value = null
  if (files.length !== 1 || !/\.(zip|tar|tar\.gz|tgz)$/i.test(selected.name)) error.value = '请选择一个 ZIP、TAR 或 TGZ 项目包。'
  else if (selected.size > config.value?.upload_limit_bytes) error.value = '项目包超过上传上限。'
  else file.value = selected
}
function create() {
  const params = new URLSearchParams({ mode: mode.value, filename: file.value.name })
  if (audit.value) params.set('profile', profile.value)
  run(async () => show(await request('/api/audits?' + params, {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file.value,
  })))
}
function phase(n) {
  run(async () => { job.value = await request(path.value + '/phase?phase=' + n, { method: 'PUT' }) })
}
function save(final) {
  const body = JSON.stringify({ content: documentText.value, revision: job.value.report.revision, final })
  run(async () => {
    job.value = await request(path.value + '/threat-model', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body,
    })
    preview.value = final
  })
}
function confirmFinding(index, confirmed) {
  run(async () => {
    const reply = await request(path.value + '/findings/' + index + '/confirmation', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirmed }),
    })
    const report = job.value.report
    report.findings[index].review_status = reply.review_status
    report.summary.confirmed = report.findings.filter(f => f.review_status === 'confirmed').length
  })
}
function remove() {
  if (!window.confirm('永久删除该任务及其保存的所有文档？')) return
  run(async () => {
    await request(path.value, { method: 'DELETE' })
    job.value = null
    await refresh()
  })
}
function warn(event) {
  if (dirty.value) { event.preventDefault(); event.returnValue = true }
}
onMounted(() => {
  window.addEventListener('beforeunload', warn)
  run(async () => { config.value = await request('/api/health'); await refresh() })
})
onUnmounted(() => window.removeEventListener('beforeunload', warn))
</script>

<template>
  <header>
    <div class="wrap top">
      <strong class="brand"><ShieldCheck :size="26"/>Sec Agent</strong>
      <nav aria-label="工作模式">
        <button v-for="(label, key) in modes" :key="key" :aria-pressed="mode === key" :disabled="working"
          @click="key !== mode && leave(key)">
          <component :is="key === 'audit' ? Layers : Network" :size="17"/>{{ label }}
        </button>
      </nav>
    </div>
  </header>
  <main class="wrap">
    <p v-if="error" role="alert" class="notice"><CircleAlert :size="18"/>{{ error }}</p>
    <template v-if="!job">
      <div class="section-bar">
        <h1>{{ modes[mode] }}</h1>
        <button v-if="audit" class="button secondary" @click="importer.open()" :disabled="working"><FileInput :size="16"/>导入报告</button>
      </div>
      <section class="panel form">
        <input hidden type="file" ref="picker" accept=".tar,.zip,.tgz,.tar.gz" @change="pick($event.target.files); $event.target.value = ''"/>
        <button class="drop" :class="{dragging}" :disabled="working" @click="picker.click()"
          @dragover.prevent="dragging = true" @dragleave.prevent="dragging = false" @drop.prevent="pick($event.dataTransfer.files)">
          <component :is="file ? FileArchive : FolderUp" :size="32" />
          <strong>{{ file?.name || '拖入项目包，或点击选择文件' }}</strong>
          <span>{{ file ? size(file.size) + ' · 点击更换' : 'ZIP / TAR / TAR.GZ / TGZ' }}</span>
        </button>
        <div class="options">
          <template v-if="audit">
            <h2>审计档位</h2>
            <div class="profiles" role="group" aria-label="审计档位">
              <button v-for="(label, key) in profiles" :key="key" :aria-pressed="profile === key" :disabled="working" @click="profile = key">{{ label }}</button>
            </div>
            <p>登记项目和档位，手动记录阶段、提交报告。不会启动扫描。</p>
          </template>
          <template v-else>
            <h2>威胁模型草稿</h2>
            <p>已有模型将作为编辑副本打开。没有模型时，根据目录和项目清单生成待核实的 Markdown 草稿。</p>
          </template>
          <button class="button primary" :disabled="!file || working || !config" @click="create">
            {{ audit ? '创建审计任务' : '打开模型草稿' }}
            <LoaderCircle v-if="working" class="spinning" :size="17"/><ArrowRight v-else :size="17"/>
          </button>
        </div>
      </section>
      <p class="hint">上传包处理后即清理。{{ config?.retention_days === 0 ? '任务及报告保留至手动删除。' : '任务及报告保留 ' + (config?.retention_days ?? 7) + ' 天。' }}</p>
      <div class="section-bar">
        <h2>{{ audit ? '审计任务' : '模型记录' }} <small>{{ records.length }}</small></h2>
        <input class="search" type="search" aria-label="搜索项目" placeholder="搜索项目名称" v-model="query"/>
      </div>
      <section class="panel history">
        <div v-if="!records.length" class="empty">{{ working ? '正在加载…' : query ? '没有匹配的项目' : '暂无记录' }}</div>
        <button class="record" v-for="row in records" :key="row.id" :disabled="working"
          @click="run(async () => show(await request('/api/audits/' + row.id)))">
          <FileText :size="19"/><span class="grow"><strong>{{ row.name }}</strong>
          <small>{{ date(row.created_at) }} · {{ profiles[row.scan_mode] || modes[row.mode] }}<template v-if="row.found != null"> · 发现问题 {{ row.found }}</template></small></span>
          <span class="badge">{{ statuses[row.status] }}</span><ChevronRight :size="16"/>
        </button>
      </section>
    </template>
    <template v-else>
      <div class="section-bar">
        <button class="small-link" :disabled="working" @click="leave(mode)"><ArrowLeft :size="16"/>返回列表</button>
        <button class="small-link danger" :disabled="working" @click="remove"><Trash2 :size="15"/>删除任务</button>
      </div>
      <div class="section-bar">
        <div><h1>{{ job.name }}</h1>
          <p class="muted">{{ profiles[job.scan_mode] || modes[job.mode] }} · {{ date(job.created_at) }} · {{ statuses[job.status] }}</p>
        </div>
        <div class="row" v-if="audit && job.report">
          <a v-for="(title, fmt) in {zip:'原件 ZIP',json:'JSON',md:'Markdown'}" :key="fmt" class="button secondary"
            :href="path + '/report?format=' + fmt"><Download :size="15"/>{{ title }}</a>
        </div>
      </div>
      <template v-if="audit">
        <section class="panel waiting" v-if="!job.report">
          <h2>当前阶段 · {{ job.phase }} / 6</h2>
          <p>点击阶段名称可更新记录。阶段进度由人工填写，不代表已完成检查。</p>
          <div class="phases">
            <button v-for="(label,i) in config.phases" :key="label" :aria-pressed="job.phase === i+1"
              @click="phase(i+1)" :disabled="working"><small>0{{ i+1 }}</small>{{ label }}</button>
          </div>
          <p class="digest">上传包 SHA-256　{{ job.sha256 }}</p>
          <button class="button primary" :disabled="working" @click="importer.open(job)"><FileInput :size="16"/>提交审计结果</button>
        </section>
        <ImportedReport v-else :key="job.id" :report="job.report" :job-id="job.id" :saving="working" @confirm="confirmFinding"/>
      </template>
      <section v-else class="panel coverage">
        <div class="section-bar">
          <h2>THREAT-MODEL.md <small>v{{ job.report.revision }}</small></h2>
          <div class="row">
            <button v-if="job.report.original" class="small-link" @click="original = !original">{{ original ? '返回工作副本' : '查看原件' }}</button>
            <button v-if="!original" class="small-link" @click="preview = !preview">{{ preview ? '编辑' : '预览' }}</button>
            <a v-if="!dirty" class="button secondary" :href="path + '/report'"><Download :size="15"/>下载模型</a>
          </div>
        </div>
        <p v-if="job.report.original_path">原件来自 {{ job.report.original_path }}，保存仅更新工作副本。</p>
        <article v-if="original || preview" class="model" v-html="rendered"></article>
        <textarea v-else aria-label="威胁模型内容" v-model="documentText" :disabled="working" spellcheck="false"></textarea>
        <div class="row actions" v-if="!original">
          <span class="muted grow">{{ dirty ? '有未保存的更改' : '当前版本已保存' }}</span>
          <button class="button secondary" :disabled="working || !dirty" @click="save(false)">保存草稿</button>
          <button class="button primary" :disabled="working || (!dirty && job.status === 'completed')" @click="save(true)"><Check :size="16"/>确认模型</button>
        </div>
      </section>
    </template>
    <ImportDialog ref="importer" :limit="config?.report_limit_bytes" :request="request" @imported="show"/>
  </main>
</template>

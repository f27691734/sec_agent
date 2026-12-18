<script setup>
import { computed, ref } from 'vue'
import { Activity, ChevronDown, ClipboardPaste, X } from 'lucide-vue-next'
import TaskProgress from './TaskProgress.vue'
import { useNavigation } from './navigation.js'

const props = defineProps({ job: Object, request: Function, disabled: Boolean })
const emit = defineEmits(['updated'])
const stats = computed(() => props.job.agent_activity)
const elapsed = computed(() => props.job.run_elapsed_ms ?? props.job.report?.timings_ms?.total)
const manual = computed(() => props.job.mode === 'audit' && stats.value?.source !== 'bridge')
const running = computed(() => props.job.status === 'running')
const { field, updateQuery } = useNavigation()
const activity = field('activity', '', ['agents', 'calls'], { page: null })
const open = computed(() => !!activity.value)
const tab = computed(() => activity.value || 'agents')
const pageSize = 100
const records = computed(() => stats.value?.[tab.value] ?? [])
const pages = computed(() => Math.ceil(records.value.length / pageSize))
const requested = field('page', '1')
const page = computed({
  get: () => Math.max(1, Math.min(pages.value, Math.floor(Number(requested.value)) || 1)),
  set: value => updateQuery({ page: value > 1 ? value : null }),
})
const rows = computed(() => records.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const peak = computed(() => new Set(stats.value?.peak_agents))
const dialog = ref()
const input = ref('')
const error = ref('')
const saving = ref(false)
defineExpose({ saving })
const day = 86400000

function duration(ms) {
  if (ms == null) return '—'
  const seconds = Math.floor(ms / 1000)
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .map(n => String(n).padStart(2, '0')).join(':')
}
function clock(ms) {
  if (ms == null) return '—'
  const days = Math.floor(ms / day) - Math.floor(stats.value.start_ms / day)
  return duration(ms % day) + (days ? ' +' + days + '天' : '')
}
function position(agent) {
  const { start_ms, window_ms } = stats.value
  const left = 100 * (agent.first - start_ms) / (window_ms || 1)
  return { left: left + '%', width: 100 * agent.span_ms / (window_ms || 1) + '%' }
}
function role(name) {
  return name === '?' ? '未知角色' : name === 'other' ? '其他角色' : name
}
function edit() {
  input.value = error.value = ''
  dialog.value.showModal()
}

// Send only recognized rows. Ignore shell prompts, file paths, totals and other text.
function safeRows(value) {
  const rows = []
  const files = value.match(/===== Recent SubAgent Files =====\s*(\d+)\b/)
  const size = value.match(/===== Recent SubAgent Storage =====\s*(\d+(?:\.\d+)?) MiB\b/)
  if (files && size) rows.push('Recent SubAgent Files ' + files[1] + ' Storage ' + size[1] + ' MiB')
  for (const raw of value.split('\n')) {
    const line = raw.trim().replace(/\s+/g, ' ')
    if (/^D\d+ P\d+ [\d:]+ (general-purpose|general|Explore|Plan|research|other|\?) (A\d+|\?|-)$/.test(line)
        || /^A\d+ (general-purpose|general|Explore|Plan|research|other|\?) calls \d+ events \d+ start [\d:]+ end [\d:]+ span [\d.]+ s$/.test(line)
        || /^Parse statistics *: *\{'bad_time_or_json': \d+\}$/.test(line)) {
      rows.push(line)
    } else if (/^[AD]\d+\b/.test(line)) {
      throw new Error('有无法识别的统计行，请检查角色和时间格式。自定义角色请先替换为 other。')
    }
  }
  if (!rows.some(line => line.startsWith('D'))) throw new Error('未找到 D01 等委派记录，请粘贴脱敏统计。')
  return rows.join('\n')
}
async function submit(clear = false) {
  if (saving.value || props.disabled) return
  if (clear && !window.confirm('清除本任务手动导入的运行统计？审计报告会保留。')) return
  saving.value = true
  error.value = ''
  try {
    const options = clear ? { method: 'DELETE' } :
      { method: 'PUT', headers: { 'Content-Type': 'text/plain' }, body: safeRows(input.value) }
    const job = await props.request('/api/audits/' + props.job.id + '/activity', options)
    emit('updated', job)
    activity.value = clear ? '' : job.agent_activity?.distinct ? 'agents' : 'calls'
    dialog.value.close()
  } catch (err) {
    error.value = err.message
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section class="panel activity" aria-label="运行统计">
    <div class="section-bar heading">
      <div class="row">
        <Activity :size="17" />
        <h2>运行统计</h2>
        <span v-if="stats" class="origin">{{ manual ? '手动导入' : running ? '自动更新' : '自动采集' }}</span>
      </div>
      <button v-if="manual" class="small-link" :disabled="disabled" @click="edit">
        <ClipboardPaste :size="15"/>{{ stats ? '更新统计' : '导入统计' }}
      </button>
      <span v-if="elapsed != null" class="runtime">任务用时　<strong>{{ duration(elapsed) }}</strong></span>
    </div>
    <TaskProgress v-if="running" :job="job"/>
    <template v-if="stats">
      <div class="numbers">
        <div><span>已关联子 Agent</span><strong>{{ stats.distinct }}</strong></div>
        <div><span>委派次数</span><strong>{{ stats.delegations }}</strong></div>
        <div><span>重叠峰值</span><strong>{{ stats.peak || '—' }}</strong></div>
        <div><span>回复事件</span><strong>{{ stats.agents.some(a => a.events != null) ? stats.events.toLocaleString() : '—' }}</strong></div>
        <div><span>观测跨度</span><strong>{{ duration(stats.window_ms) }}</strong></div>
      </div>
      <div class="section-bar summary">
        <div class="row tags">
          <span v-for="(count, name) in stats.roles" :key="name">{{ role(name) }} · {{ count }}</span>
          <span>父会话 · {{ stats.parents }}</span>
          <span>已关联 · {{ stats.mapped }}/{{ stats.delegations }}</span>
          <span v-if="stats.files">{{ manual ? '近期日志' : '子会话日志' }} · {{ stats.files }} 份 / {{ (stats.bytes / 1048576).toFixed(2) }} MiB</span>
        </div>
        <button v-if="stats.delegations" class="small-link" :aria-expanded="open" @click="activity = open ? '' : 'agents'">
          {{ open ? '收起明细' : '查看明细' }}<ChevronDown :size="15"/>
        </button>
      </div>
      <p v-if="stats.missing || stats.unlinked || stats.skipped || stats.mapped < stats.delegations" class="hint">
        <span v-if="stats.missing">缺少完整统计的请求 {{ stats.missing }} 次　</span>
        <span v-if="stats.unlinked">未关联的子会话 {{ stats.unlinked }} 个　</span>
        <span v-if="stats.mapped < stats.delegations">待关联的委派 {{ stats.delegations - stats.mapped }} 次　</span>
        <span v-if="stats.skipped">解析跳过 {{ stats.skipped }} 条</span>
      </p>
      <div v-if="open && stats.delegations" class="details">
        <div class="section-bar">
          <div class="row selector">
            <button :aria-pressed="tab === 'agents'" @click="activity = 'agents'">活动时间线</button>
            <button :aria-pressed="tab === 'calls'" @click="activity = 'calls'">委派记录</button>
          </div>
          <span class="muted">{{ clock(stats.start_ms) }} – {{ clock(stats.end_ms) }} UTC</span>
        </div>
        <template v-if="tab === 'agents'">
          <div v-if="stats.distinct" class="scroll" :key="page">
            <div class="agent-line headings"><span>子 Agent / 角色</span><span>首末回复 · UTC</span><span>活动区间</span><span>时长</span><span>事件</span></div>
            <div v-for="a in rows" :key="a.id" class="agent-line">
              <span class="who"><b>{{ a.id }}</b> {{ role(a.role) }}</span>
              <span class="clocks">{{ a.first == null ? '暂无时间记录' : clock(a.first) + ' – ' + clock(a.last) }}</span>
              <span class="track" aria-hidden="true">
                <i v-if="a.first != null" :style="position(a)" :class="{ peak: peak.has(a.id) }"></i>
              </span>
              <span class="span" :title="a.span_ms != null ? a.span_ms / 1000 + ' 秒' : ''">{{ duration(a.span_ms) }}</span>
              <span class="events">{{ a.events ?? '—' }}</span>
            </div>
          </div>
          <p v-else class="muted">委派尚未关联到子 Agent。</p>
          <p v-if="stats.peak" class="peak-label">首次达到峰值　{{ stats.peak_agents.join(' · ') }}</p>
          <p class="muted">观测跨度从最早的委派或回复算至最后一条记录。重叠按各子 Agent 的首末回复估算，不能据此判断模型同时推理的数量。</p>
        </template>
        <div v-else class="scroll" :key="page">
          <div class="call-line headings"><span>委派</span><span>父会话</span><span>时间 · UTC</span><span>角色</span><span>子 Agent</span></div>
          <div v-for="c in rows" :key="c.id" class="call-line">
            <b>{{ c.id }}</b><span>{{ c.parent }}</span><span>{{ clock(c.at) }}</span><span>{{ role(c.role) }}</span><span>{{ c.agent || '待关联' }}</span>
          </div>
        </div>
        <div v-if="pages > 1" class="row actions pager">
          <button class="small-link" :disabled="page <= 1" @click="page--">上一页</button>
          <span>{{ page }} / {{ pages }}</span>
          <button class="small-link" :disabled="page >= pages" @click="page++">下一页</button>
        </div>
      </div>
    </template>
    <p v-else class="muted empty">{{ manual ? '暂无运行统计，可补录本次任务的脱敏委派和活动记录。' :
      running ? '等待当前任务的会话数据。' : job.status === 'queued' ? '任务正在排队。' : '未收到这次任务的会话统计。' }}</p>
    <dialog ref="dialog" aria-labelledby="activity-title" @close="input = ''" @cancel="saving && $event.preventDefault()">
      <form class="dialog-body" @submit.prevent="submit()">
        <div class="section-bar">
          <h2 id="activity-title">{{ stats ? '更新' : '导入' }}运行统计</h2>
          <button type="button" class="icon-button" aria-label="关闭统计弹窗" :disabled="saving" @click="dialog.close()"><X :size="18"/></button>
        </div>
        <p>请核对任务 <b>{{ job.name }}</b>。粘贴同一次运行的 Delegation Details 和 Agent Activity 脱敏统计，时间使用 UTC。请勿粘贴原始日志。</p>
        <textarea v-model="input" aria-label="脱敏运行统计" required spellcheck="false"
          :placeholder="'D01 P01 09:00:00 Explore A01\nA01 ? calls 1 events 8 start 09:00:10 end 09:01:10 span 60.0 s'"></textarea>
        <p v-if="error" role="alert" class="notice">{{ error }}</p>
        <div class="row actions">
          <button v-if="stats" class="small-link" type="button" :disabled="saving" @click="submit(true)">清除统计</button>
          <button type="submit" class="button primary" :disabled="saving || !input.trim()">{{ stats ? '覆盖统计' : '保存统计' }}</button>
        </div>
      </form>
    </dialog>
  </section>
</template>

<style scoped>
.activity {padding:21px 26px;margin-bottom:20px;font-size:13px;font-variant-numeric:tabular-nums}
.section-bar,.row {flex-wrap:wrap}
.heading {margin:0}
.heading .row {gap:9px}
h2 {font-size:16px}
.origin,.tags span,.selector {font-size:12px;color:var(--soft);background:var(--subtle);border-radius:6px;padding:3px 8px}
.runtime {color:var(--soft)}
.runtime strong {color:var(--text);font-size:15px}
.empty,.hint {margin-top:10px}
.hint {color:var(--amber);font-size:12px}
.numbers {display:grid;grid-template-columns:repeat(4,1fr) 1.15fr;margin:22px 0}
.numbers>div {padding:0 clamp(14px,2.2vw,30px);border-left:1px solid var(--divider)}
.numbers>div:first-child {padding-left:0;border:none}
.numbers span {color:var(--muted)}
.numbers strong {display:block;font-size:24px;line-height:1.4;margin-top:3px;font-weight:550;letter-spacing:-.6px}
.summary {margin:0}
.small-link[aria-expanded=true] svg {transform:rotate(180deg)}
.details {margin-top:18px;padding-top:16px;border-top:1px solid var(--line);animation:appear .22s ease}
.details .section-bar {margin-bottom:10px}
.selector {padding:3px;gap:2px}
.selector button {padding:5px 11px;border-radius:5px}
.selector button[aria-pressed=true] {background:var(--panel);color:var(--text);box-shadow:0 0 0 1px var(--line)}
.scroll {overflow:auto;max-height:490px}
.agent-line,.call-line {display:grid;align-items:center;gap:14px;padding:10px 2px;border-bottom:1px solid var(--divider);color:var(--soft)}
.agent-line {grid-template-columns:174px 165px minmax(90px,1fr) 85px 50px}
.call-line {grid-template-columns:.8fr .9fr 1.25fr 2fr 1fr;min-width:455px}
.agent-line:hover,.call-line:hover {background:var(--subtle)}
.who b {display:inline-block;margin-right:10px;color:var(--text)}
.clocks,.peak-label,.details .muted {font-size:12px}
.span,.events,.call-line :last-child {text-align:right}
.track {position:relative;height:7px;background:var(--subtle);border-radius:4px;overflow:hidden}
.track i {position:absolute;height:100%;background:var(--paper-line);border-radius:4px;min-width:3px;transition:width .3s ease}
.track i.peak {background:var(--soft)}
.headings {position:sticky;top:0;background:var(--panel);z-index:1;color:var(--muted);font-size:12px}
.peak-label,.details p {margin-top:12px;overflow-wrap:anywhere}
dialog {width:min(560px,92vw);overflow-wrap:anywhere}
textarea {display:block;resize:vertical;width:100%;min-height:180px;margin:16px 0;border:1px solid var(--line);color:var(--text);background:var(--subtle);padding:12px;border-radius:10px;font:13px/1.7 monospace}
.actions {justify-content:flex-end}
.pager {margin-top:12px;gap:18px}
dialog .actions .small-link {margin-right:auto;color:var(--danger)}
@media(max-width:860px) {
  .activity {padding:18px}
  .numbers {grid-template-columns:repeat(3,1fr);gap:15px}
  .numbers>div {padding:0;border:none}
  .numbers strong {font-size:20px}
  .agent-line {grid-template-columns:1fr auto;gap:5px}
  .agent-line.headings {display:none}
  .track {grid-column:1/-1;grid-row:3}
  .span {grid-row:1;grid-column:2}
  .events {font-size:12px}
  .events::after {content:" 条事件"}
}
@media(max-width:490px) {
  .numbers {gap:12px;font-size:12px;grid-template-columns:1.4fr 1fr 1fr}
  .numbers>div:last-child {grid-column:span 2}
  .heading .row {gap:5px}
  .origin {padding:2px 4px}
  .dialog-body {padding:16px}
}
</style>

<script setup>
import { computed, ref, watch } from 'vue'
import {
  Activity, ArrowDownToLine, ArrowLeft, BadgeCheck, Check, ChevronRight, CircleAlert, FileArchive,
  RotateCcw,
} from 'lucide-vue-next'

const props = defineProps({ current: Object, labels: Object, saving: Boolean, error: String })
defineEmits(['back','confirm'])
const filter = ref('all')
const expanded = ref(null)
const verdicts = {
  VIOLATION: '疑似不符合', COMPLIANT: '符合',
  INSUFFICIENT_EVIDENCE: '证据不足', NOT_APPLICABLE: '不适用',
}
const states = { completed: '已完成', skipped: '跳过', failed: '失败', partial: '部分有效' }
const levels = [
  { key: 'critical', label: '严重' }, { key: 'high', label: '高危' },
  { key: 'medium', label: '中危' }, { key: 'low', label: '低危' },
]
const filters = [{ key: 'all', label: '全部' }, ...levels]

const active = computed(() => ['queued','running','uploading'].includes(props.current.status))
const report = computed(() => props.current.report)
const standards = computed(() => report.value?.skill?.mode === 'standards')
const findings = computed(() => report.value?.findings || [])
const visible = computed(() => findings.value.map((item,index) => ({item,index}))
  .filter(({item}) => standards.value || filter.value === 'all' || item.severity === filter.value))
const confirmed = computed(() => findings.value.filter(isConfirmed).length)
const skipped = computed(() => Object.entries(report.value?.skipped || {}))
const canConfirm = computed(() => props.current.id !== 'example' && report.value?.is_final !== false &&
  ['completed','partial'].includes(props.current.status))
// A new partial snapshot can reorder findings by severity.
watch(findings, () => { expanded.value = null })
function isConfirmed(item) {
  return item.review_status === 'confirmed'
}
function toggleFilter(key) {
  filter.value = filter.value === key ? 'all' : key
  expanded.value = null
}
</script>

<template>
  <div class="report">
    <button class="small-link backlink" @click="$emit('back')"><ArrowLeft :size="16"/> 返回</button>
    <div class="page-title">
      <div>
        <h1>{{ current.id === 'example' ? '示例审计报告' : '审计报告' }}</h1>
        <p class="row report-name"><FileArchive :size="16"/> {{ current.name }}
          <span class="badge" :class="current.status">{{ current.id === 'example' ? '示例数据' : labels[current.status] }}</span>
        </p>
      </div>
      <div v-if="report && current.id !== 'example'" class="row downloads">
        <a class="button secondary" :href="'/api/audits/' + current.id + '/report?format=json'"><ArrowDownToLine :size="16"/> JSON</a>
        <a class="button primary" :href="'/api/audits/' + current.id + '/report'"><ArrowDownToLine :size="16"/> Markdown</a>
      </div>
    </div>
    <article v-if="active" class="panel status-panel" role="status">
      <Activity :size="22"/><div><h2>{{ current.stage }}</h2>
      <p>任务在后台运行，可从审计记录查看进度。</p></div>
    </article>
    <article v-else-if="current.error" class="panel status-panel failure" role="alert">
      <CircleAlert :size="22"/><div><h2>{{ current.stage }}</h2><p>{{ current.error }}</p></div>
    </article>
    <template v-if="report">
    <section v-if="current.report.artifacts" class="panel coverage">
      <h2>Six-phase Audit</h2>
      <p>运行状态 {{ current.report.run_status }} · 执行验证按审计范围跳过，候选结果待人工确认。</p>
      <p v-for="(_, filename) in current.report.artifacts" :key="filename">
        <a :href="'/api/audits/' + current.id + '/artifacts/' + filename">{{ filename }}</a>
      </p>
      <details v-for="item in current.report.six_phase_findings" :key="item.fingerprint">
        <summary>{{ item.verdict }} · {{ item.title }}</summary>
        <p>{{ item.description }}</p>
        <p v-for="blocker in item.blockers" :key="blocker">{{ blocker }}</p>
        <p v-for="ref in item.evidence" :key="ref.file + ref.line"><code>{{ ref.file }}:{{ ref.line }}</code> {{ ref.description }}</p>
      </details>
    </section>

      <section v-if="!report.artifacts" class="panel findings">
        <div class="panel-heading">
          <div>
            <h2>{{ standards ? '企业规范自查' : '审计结果' }}</h2>
            <p v-if="current.id === 'example'">仅作展示，不计入看板统计。</p>
            <p v-else-if="!canConfirm">阶段性结果 · {{ report.pending_units }} 个单元未返回</p>
            <p v-else>待人工确认 {{ findings.length - confirmed }} 个 · 已确认 {{ confirmed }} 个</p>
          </div>
        </div>
        <p v-if="standards" class="review-meta">按行段核对 10 条规范。偏差不做漏洞评级，复核使用同一模型的新会话。</p>
        <div v-else class="level-filters" role="group" aria-label="按问题级别筛选">
          <button v-for="level in filters" :key="level.key" :aria-pressed="filter === level.key"
                  @click="toggleFilter(level.key)">
            {{ level.label }}
            <span>{{ level.key === 'all' ? findings.length : findings.filter(item => item.severity === level.key).length }}</span>
          </button>
        </div>
        <p v-if="error" role="alert" class="notice">{{ error }}</p>
        <div v-if="!visible.length" class="empty small">
          <component :is="current.status === 'completed' ? Check : CircleAlert" :size="23"/>
          <span>{{ filter === 'all' ? '已返回的结果中暂无问题，请一并查看审计覆盖范围。' : '该级别暂无问题，再次点击可清除筛选。' }}</span>
        </div>
        <div v-for="{item,index} in visible" :key="index" class="finding">
          <button class="finding-title" :aria-expanded="expanded === index" @click="expanded = expanded === index ? null : index">
            <span v-if="standards" class="severity">{{ item.control_id }}</span>
            <span v-else :class="['severity',item.severity]">{{ levels.find(level => level.key === item.severity)?.label }}</span>
            <span><strong>{{ item.title }}</strong><code>{{ item.path }}:{{ item.line }}</code></span>
            <span v-if="canConfirm" :class="['decision', {confirmed:isConfirmed(item)}]">
              <BadgeCheck v-if="isConfirmed(item)" :size="16"/>{{ isConfirmed(item) ? '已确认' : '待确认' }}
            </span>
            <ChevronRight class="chevron" :size="17"/>
          </button>
          <Transition name="fold">
            <div v-if="expanded === index" class="finding-detail">
              <strong>{{ item.control_id || '静态观察' }}</strong><p>{{ item.observation }}</p>
              <p v-for="ref in item.references" :key="ref.path + ref.line">
                <code>{{ ref.path }}:{{ ref.line }} · {{ standards ? '脱敏行' : '行' }} SHA-256 {{ ref.line_sha256 }}</code>
              </p>
              <button v-if="canConfirm" :class="['button',isConfirmed(item)?'secondary':'primary']"
                :disabled="saving" @click="$emit('confirm', index, !isConfirmed(item))">
                <component :is="isConfirmed(item)?RotateCcw:BadgeCheck" :size="17"/>
                {{ saving ? '保存中…' : isConfirmed(item) ? '撤销确认' : '确认为问题' }}
              </button>
            </div>
          </Transition>
        </div>
      </section>
    <section v-if="report.reviewed" class="panel coverage">
      <div class="panel-heading">
        <div><h2>审计覆盖范围</h2><p>{{ current.report.reviewed.length }} / {{ current.report.planned_files }} 个规划文件已审查<span v-if="current.report.reviewed_lines != null"> · {{ current.report.reviewed_lines.toLocaleString() }} 行代码</span></p></div>
      </div>
      <template v-if="current.report.units">
        <p class="review-meta">
          完成 {{ current.report.completed_units }} / {{ current.report.planned_units }} 单元 ·
          证据不足 {{ current.report.status_counts.INSUFFICIENT_EVIDENCE || 0 }} 项 ·
          用时 {{ (current.report.timings_ms.total / 1000).toFixed(1) }} 秒 ·
          security-audit @ {{ current.report.revision.slice(0, 7) }}
        </p>
        <p v-if="report.standards" class="review-meta">
          有效判定 {{ report.standards.completed_checks }} / {{ report.standards.checks }} ·
          待检查 {{ report.standards.pending }} 项 · 已检查 {{ report.standards.completed_lines }} / {{ report.standards.lines }} 行 ·
          行段与复核覆盖{{ report.standards.complete ? '完整' : '有缺口' }}
        </p>
        <details v-for="unit in current.report.units" :key="unit.id">
          <summary v-if="standards">
            {{ unit.id }} · 第 {{ unit.start }}–{{ unit.end }} 行 · {{ states[unit.state] }}
            <template v-if="unit.second_review"> · {{ unit.second_review === 'matched' ? '复核一致' : '复核未通过' }}</template>
          </summary>
          <summary v-else>{{ unit.id }} · {{ states[unit.state] }} · {{ current.report.runtime === 'codeagent' ? 'CodeAgent 文本审查' : unit.skill_loaded ? '已核验原版技能' : '无有效技能回执' }}</summary>
          <p v-for="(call, i) in unit.calls" :key="i" class="review-meta">
            {{ call.model }} · {{ call.duration_ms }} ms · 输入 {{ call.usage?.input_tokens ?? '未报告' }} / 输出 {{ call.usage?.output_tokens ?? '未报告' }} tokens
          </p>
          <p class="review-meta">{{ unit.paths.join('、') }}</p>
          <p v-for="check in unit.checks" :key="check.control_id" class="review-meta">
            <strong>{{ check.control_id }} <template v-if="standards">{{ check.title }}</template> · {{ verdicts[check.status] }}</strong>
            <template v-if="!standards || check.status !== 'NOT_APPLICABLE'">　{{ check.observation }}</template>
          </p>
        </details>
      </template>
      <details><summary>已审文件</summary><ul><li v-for="path in current.report.reviewed" :key="path"><code>{{ path }}</code></li></ul></details>
      <details v-for="(gap, index) in current.report.gaps" :key="index"><summary>{{ gap.reason }}（{{ gap.paths.length }} 个）</summary><ul><li v-for="path in gap.paths" :key="path"><code>{{ path }}</code></li></ul></details>
      <details v-for="[reason, group] in skipped" :key="reason"><summary>Cloudflare 筛除 · {{ reason }}（{{ group.count }} 个）</summary><ul><li v-for="path in group.files" :key="path"><code>{{ path }}</code></li></ul></details>
    </section>
    </template>
  </div>
</template>

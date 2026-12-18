<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import Architecture from './Architecture.vue'
import { useFinding, useNavigation } from './navigation.js'
import { ArrowDownToLine, BadgeCheck, ChevronRight, RotateCcw } from 'lucide-vue-next'

const props = defineProps({ report: Object, jobId: String, saving: Boolean, error: String })
defineEmits(['confirm'])
const metadata = computed(() => props.report.metadata)
const summary = computed(() => props.report.summary)
const coverage = computed(() => props.report.coverage)
const standards = computed(() => props.report.standards)
const tabs = { issues: '安全问题', standards: '企业规范', architecture: '架构分析', coverage: '覆盖与原件' }
const { route, follow, sectionUrl, field } = useNavigation()
const tab = computed(() => Object.hasOwn(tabs, route.value.section) ? route.value.section : 'issues')
const keyword = field('q', '', null, { finding: null })
const confidence = field('confidence', '', ['high', 'medium', 'low'], { finding: null })
const ruleNames = {
  __proto__: null,
  'SC-ORG-01': '敏感信息禁止打印', 'SC-ORG-02': '敏感信息禁止明文存储',
  'SC-ORG-03': '敏感信息必须加密传输', 'SC-ORG-04': '禁止 IPv4 全零监听',
  'SC-ORG-05': '安全用途使用密码学安全随机数', 'SC-ORG-06': '不得仅用注释停用功能',
  'SC-ORG-07': '禁止私有加解密算法', 'SC-ORG-08': '禁止不安全算法和参数',
  'SC-ORG-09': '禁止不安全协议', 'SC-ORG-10': '日志中的个人信息必须脱敏',
}
const rule = field('rule')
const issues = computed(() => (standards.value?.issues ?? []).filter(i => !rule.value || i.rule === rule.value))
watch(rule, () => { issueLimit.value = 30 })
function matches(item) {
  const term = keyword.value.trim().toLowerCase()
  return !term || [item.title, item.fingerprint, item.description, ...item.evidence.map(e => e.file),
    ...item.trace.map(t => t.file)].some(value => value.toLowerCase().includes(term))
}
const verdicts = { all: '全部', static_confirmed: '静态确认', needs_validation: '待验证', rejected: '已排除' }
const severity = { critical: '严重', high: '高危', medium: '中危', low: '低危', informational: '信息' }
const ratings = { high: '高', medium: '中', low: '低', critical: '严重', informational: '信息' }
const states = { planned: '计划中', in_progress: '进行中', covered: '已覆盖', candidate: '有候选项',
  blocked: '受阻', deferred: '延期', out_of_scope: '范围外', not_applicable: '不适用' }
const decisions = { pass: '通过', fail: '不符合', uncertain: '不确定', not_applicable: '不适用', pending: '待处理' }
const traceKinds = { entrypoint: '入口', propagation: '传递', sink: '终点' }
const selected = field('verdict', 'all', Object.keys(verdicts), { finding: null })
const level = field('level', '', Object.keys(severity), { finding: null })
const expanded = useFinding()
const limit = ref(50)
const issueLimit = ref(30)
const unitLimit = ref(50)
const gapLimit = ref(50)
const visible = computed(() => props.report.findings.map((item, index) => ({ item, index }))
  .filter(({ item }) => (selected.value === 'all' || selected.value === item.verdict)
    && (!level.value || item.severity?.overall_severity === level.value)
    && (!confidence.value || item.confidence?.score === confidence.value) && matches(item)))
watch([selected, level, keyword, confidence], () => { limit.value = 50 })
watch(expanded, index => {
  if (index != null) limit.value = Math.max(limit.value, visible.value.findIndex(row => row.index === index) + 1)
}, { immediate: true })
onMounted(() => {
  if (expanded.value != null) document.querySelector('.finding-title[aria-expanded="true"]')?.scrollIntoView({ block: 'nearest' })
})
function select(key) {
  level.value = ''
  confidence.value = ''
  selected.value = key
}
const confirmed = item => item.review_status === 'confirmed'
</script>

<template>
  <nav class="report-tabs" aria-label="报告内容">
    <a v-for="(label, key) in tabs" :key="key" :aria-current="tab === key ? 'page' : null"
      :href="sectionUrl(key)" @click="follow">
      {{ label }}
    </a>
  </nav>
  <p v-if="report.partial_reasons.length" class="summary-warning">{{ report.partial_reasons.join(' · ') }}</p>
  <template v-if="tab === 'architecture'">
    <Architecture v-if="report.artifact_names.includes('architecture.md')" :job-id="jobId"/>
    <section v-else class="panel coverage"><h2>未导入架构文档</h2>
      <p>请将同一次运行的 architecture.md 与 findings.json 一起导入，也可以直接选择运行目录。</p>
    </section>
  </template>
  <section v-if="tab === 'issues'" class="panel findings">
    <div class="panel-heading">
      <div>
        <h2>审计结果</h2>
        <p>发现问题 {{ summary.found }} 个 · 人工确认 {{ summary.confirmed }} 个 · 规范偏差 {{ summary.deviations ?? '—' }}</p>
      </div>
      <select v-if="selected === 'all' || selected === 'static_confirmed'" v-model="level" aria-label="静态确认等级"
        @change="level && (selected = 'static_confirmed')">
        <option value="">静态确认等级</option>
        <option v-for="(label, key) in severity" :key="key" :value="key">{{ label }} · {{ summary.severity[key] }}</option>
      </select>
    </div>
    <div class="query">
      <input v-model="keyword" type="search" class="search" placeholder="搜索问题、指纹或文件路径" aria-label="搜索问题"/>
      <select v-if="selected === 'all' || selected === 'static_confirmed'" v-model="confidence"
        aria-label="置信度" @change="confidence && (selected = 'static_confirmed')">
        <option value="">全部置信度</option>
        <option v-for="key in ['high', 'medium', 'low']" :value="key" :key="key">{{ ratings[key] }}置信度</option>
      </select>
      <span class="muted" aria-live="polite">{{ visible.length }} 条</span>
    </div>
    <div class="level-filters" role="group" aria-label="按审计结论筛选">
      <button v-for="(label, key) in verdicts" :key="key" :aria-pressed="selected === key" @click="select(key)">
        {{ label }} <span>{{ key === 'all' ? report.findings.length : summary[key] }}</span>
      </button>
    </div>
    <p v-if="error" class="notice" role="alert">{{ error }}</p>
    <div v-if="!visible.length" class="empty small">{{ report.findings.length ? '当前筛选条件下没有记录。' : '报告中没有问题记录，请同时查看覆盖情况。' }}</div>
    <div v-for="{ item, index } in visible.slice(0, limit)" :key="item.fingerprint" class="finding">
      <button class="finding-title" :aria-expanded="expanded === index" @click="expanded = expanded === index ? null : index">
        <span :class="['severity', item.severity?.overall_severity]">
          {{ item.severity ? severity[item.severity.overall_severity] : verdicts[item.verdict] }}
        </span>
        <span><strong>{{ item.title }}</strong>
          <code>{{ item.evidence[0].file }}:{{ item.evidence[0].line }}</code>
        </span>
        <span v-if="jobId !== 'example' && item.verdict !== 'rejected'" :class="['decision', {confirmed:confirmed(item)}]">
          <BadgeCheck v-if="confirmed(item)" :size="16"/>{{ confirmed(item) ? '已确认' : '待确认' }}
        </span>
        <ChevronRight class="chevron" :size="17"/>
      </button>
      <Transition name="fold">
        <div v-if="expanded === index" class="finding-detail">
          <strong>{{ verdicts[item.verdict] }} · {{ item.fingerprint }}</strong>
          <p>{{ item.description }}</p>
          <template v-if="item.severity">
            <p>根因　{{ item.root_cause }}</p><p>预期行为　{{ item.intended_behavior }}</p>
            <p v-for="(c, i) in item.conditions" :key="i">条件 · {{ c.kind }}　{{ c.description }}</p>
            <p>可能性 · {{ ratings[item.severity.likelihood.score] }}　{{ item.severity.likelihood.reason }}</p>
            <p>影响 · {{ ratings[item.severity.impact.score] }}　{{ item.severity.impact.reason }}</p>
            <p>置信度 · {{ ratings[item.confidence.score] }}　{{ item.confidence.reason }}</p>
          </template>
          <template v-else>
            <p>推测根因　{{ item.claimed_root_cause }}</p>
            <p v-for="(b, i) in item.blockers" :key="i">缺失事实　{{ b }}</p>
            <p v-if="item.reason">排除原因　{{ item.reason }}</p>
          </template>
          <strong>路径与证据</strong>
          <p v-for="(t, i) in item.trace" :key="i">{{ traceKinds[t.kind] }} · {{ t.scope }}　<code>{{ t.file }}:{{ t.line }}</code>　{{ t.description }}</p>
          <p v-for="(e, i) in item.evidence" :key="'e'+i">证据　<code>{{ e.file }}:{{ e.line }}</code>　{{ e.description }}</p>
          <button v-if="jobId !== 'example' && item.verdict !== 'rejected'" :disabled="saving" :class="['button', confirmed(item) ? 'secondary' : 'primary']"
            @click="$emit('confirm', index, !confirmed(item))">
            <component :is="confirmed(item) ? RotateCcw : BadgeCheck" :size="16"/>
            {{ saving ? '保存中…' : confirmed(item) ? '撤销确认' : '确认为问题' }}
          </button>
        </div>
      </Transition>
    </div>
    <button v-if="visible.length > limit" class="small-link" @click="limit += 50">显示更多（剩余 {{ visible.length - limit }} 条）</button>
  </section>

  <section v-if="tab === 'coverage'" class="panel coverage">
    <h2>审计覆盖范围</h2>
    <p v-if="coverage.units">共 {{ coverage.units }} 个单元 · 台账已审 {{ coverage.reviewed_files }} 个路径
      <span v-for="(n, key) in coverage.counts" :key="key"> · {{ states[key] }} {{ n }}</span>
    </p>
    <p v-if="metadata.scope_paths.length">限定范围　{{ metadata.scope_paths.join('、') }}</p>
    <details v-if="coverage.unresolved.length">
      <summary>未决及范围外单元（{{ coverage.unresolved.length }}）</summary>
      <p v-for="unit in coverage.unresolved.slice(0, unitLimit)" :key="unit.coverage_id">
        {{ unit.coverage_id }} · {{ states[unit.status] }} · {{ unit.starting_paths.join('、') }}　{{ unit.unresolved.join('、') }}
      </p>
      <button v-if="coverage.unresolved.length > unitLimit" class="small-link" @click="unitLimit += 50">显示更多单元</button>
    </details>
    <details>
      <summary>运行信息与原始文件（{{ report.artifact_names.length }}）</summary>
      <p v-if="metadata.repo">项目　{{ metadata.repo }}</p>
      <p v-if="metadata.run_id != null">运行编号　{{ metadata.run_id }}</p>
      <p v-if="metadata.source_ref">版本　{{ metadata.source_ref }}</p>
      <p v-if="metadata.run_status">原始状态　{{ metadata.run_status }}</p>
      <div class="artifacts">
        <a v-for="name in report.artifact_names" :key="name" :href="'/api/audits/' + jobId + '/artifacts/' + name" class="small-link">
          <ArrowDownToLine :size="14"/>{{ name }}
        </a>
      </div>
    </details>
  </section>

  <section v-if="tab === 'standards'" class="panel coverage">
    <div class="section-bar">
      <h2>企业安全规范检查</h2>
      <select v-if="standards" v-model="rule" aria-label="选择规范">
        <option value="">全部规范</option>
        <option v-for="(_, id) in standards.by_rule" :key="id" :value="id">{{ id }}{{ ruleNames[id] ? ' · ' + ruleNames[id] : '' }}</option>
      </select>
    </div>
    <p v-if="!standards">未提供 standards-results.jsonl，无法统计规范偏差。</p>
    <template v-else>
      <p>文本文件 {{ standards.completed_files }} / {{ standards.files }} · 物理行 {{ standards.completed_lines }} / {{ standards.lines }} ·
        规则判定 {{ standards.completed_checks }} / {{ standards.checks }}</p>
      <p>规范偏差 {{ standards.deviations }} · 空文件 {{ standards.empty }} · 非文本 {{ standards.non_text }} · 缺口 {{ standards.gaps.length }}</p>
      <details :open="!!issues.length">
        <summary>偏差与缺失事实（{{ issues.length }} 项判定）</summary>
        <div v-for="(issue, i) in issues.slice(0, issueLimit)" :key="i" class="issue">
          <strong>{{ issue.rule }} {{ ruleNames[issue.rule] }} · {{ decisions[issue.status] }}　{{ issue.path }}:{{ issue.start }}–{{ issue.end }}</strong>
          <p>{{ issue.basis }}</p>
          <p v-if="issue.verified != null">{{ issue.verified ? '已记录独立复核' : '缺少独立复核记录' }}</p>
          <p v-for="(d, j) in issue.deviations" :key="j">第 {{ d.line }} 行　{{ d.fact }}</p>
          <p v-for="(fact, j) in issue.missing" :key="'m'+j">缺失事实　{{ fact }}</p>
        </div>
        <button v-if="issues.length > issueLimit" class="small-link" @click="issueLimit += 30">显示更多判定</button>
      </details>
      <details v-if="standards.gaps.length">
        <summary>覆盖缺口（{{ standards.gaps.length }}）</summary>
        <p v-for="(gap, i) in standards.gaps.slice(0, gapLimit)" :key="i">{{ gap.path }} · {{ gap.reason }}</p>
        <button v-if="standards.gaps.length > gapLimit" class="small-link" @click="gapLimit += 50">显示更多缺口</button>
      </details>
      <details>
        <summary>各规则判定统计</summary>
        <p>规范 SHA-256　{{ standards.policy_sha256 }}</p>
        <p v-if="standards.scope.length">范围　{{ standards.scope.join('、') }}</p>
        <div class="table-wrap"><table>
          <thead><tr><th>规则</th><th v-for="label in decisions" :key="label">{{ label }}</th></tr></thead>
          <tbody><tr v-for="(counts, rule) in standards.by_rule" :key="rule">
            <th scope="row">{{ rule }}{{ ruleNames[rule] ? ' · ' + ruleNames[rule] : '' }}</th><td v-for="(_, key) in decisions" :key="key">{{ counts[key] }}</td>
          </tr></tbody>
        </table></div>
      </details>
    </template>
  </section>
</template>

<style scoped>
.panel-heading {justify-content:space-between;flex-wrap:wrap}
.coverage {overflow-wrap:anywhere}
.report-tabs,.query,.section-bar {display:flex;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:16px}
.report-tabs a {padding:9px 15px;border-radius:10px;color:var(--soft);font-weight:550}
.report-tabs a:hover {background:var(--hover)}
.report-tabs [aria-current],.report-tabs [aria-current]:hover {background:var(--accent);color:var(--ink)}
.summary-warning {color:var(--amber);margin:0 0 16px;font-size:13px}
.query {margin-top:16px;font-size:13px}
.query input {flex:1 1 230px}
select {max-width:100%}
.artifacts {display:flex;flex-wrap:wrap;gap:12px 18px;margin-top:12px}
.artifacts a {font-size:12px}
.issue {padding:12px 16px;background:var(--subtle);border-radius:10px;margin:0 0 12px}
.issue strong {color:var(--soft)}
.table-wrap {overflow:auto}
table {width:100%;text-align:right;border-collapse:collapse;font-variant-numeric:tabular-nums;white-space:nowrap}
td,th {padding:7px 10px;border-bottom:1px solid var(--divider)}
th {font-weight:500;color:var(--soft)}
th:first-child {text-align:left}
</style>

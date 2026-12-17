<script setup>
import { computed, ref, watch } from 'vue'
import { ArrowDownToLine, BadgeCheck, ChevronRight, RotateCcw } from 'lucide-vue-next'

const props = defineProps({ report: Object, jobId: String, saving: Boolean, error: String })
defineEmits(['confirm'])
const { metadata, summary, coverage, standards } = props.report
const verdicts = { all: '全部', static_confirmed: '静态确认', needs_validation: '待验证', rejected: '已排除' }
const severity = { critical: '严重', high: '高危', medium: '中危', low: '低危', informational: '信息' }
const ratings = { high: '高', medium: '中', low: '低', critical: '严重', informational: '信息' }
const states = { planned: '计划中', in_progress: '进行中', covered: '已覆盖', candidate: '有候选项',
  blocked: '受阻', deferred: '延期', out_of_scope: '范围外', not_applicable: '不适用' }
const decisions = { pass: '通过', fail: '不符合', uncertain: '不确定', not_applicable: '不适用', pending: '待处理' }
const traceKinds = { entrypoint: '入口', propagation: '传递', sink: '终点' }
const selected = ref('all')
const level = ref('')
const expanded = ref(null)
const limit = ref(50)
const issueLimit = ref(30)
const unitLimit = ref(50)
const gapLimit = ref(50)
const visible = computed(() => props.report.findings.map((item, index) => ({ item, index }))
  .filter(({ item }) => (selected.value === 'all' || selected.value === item.verdict)
    && (!level.value || item.severity?.overall_severity === level.value)))
watch([selected, level], () => { expanded.value = null; limit.value = 50 })
function select(key) {
  level.value = ''
  selected.value = key
}
const confirmed = item => item.review_status === 'confirmed'
</script>

<template>
  <section class="panel findings">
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
        <span v-if="item.verdict !== 'rejected'" :class="['decision', {confirmed:confirmed(item)}]">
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
          <button v-if="item.verdict !== 'rejected'" :disabled="saving" :class="['button', confirmed(item) ? 'secondary' : 'primary']"
            @click="$emit('confirm', index, !confirmed(item))">
            <component :is="confirmed(item) ? RotateCcw : BadgeCheck" :size="16"/>
            {{ saving ? '保存中…' : confirmed(item) ? '撤销确认' : '确认为问题' }}
          </button>
        </div>
      </Transition>
    </div>
    <button v-if="visible.length > limit" class="small-link" @click="limit += 50">显示更多（剩余 {{ visible.length - limit }} 条）</button>
  </section>

  <section class="panel coverage">
    <h2>审计覆盖范围</h2>
    <p v-if="report.partial_reasons.length" class="incomplete">{{ report.partial_reasons.join(' · ') }}</p>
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

  <section class="panel coverage">
    <h2>企业安全规范检查</h2>
    <p v-if="!standards">未提供 standards-results.jsonl，无法统计规范偏差。</p>
    <template v-else>
      <p>文本文件 {{ standards.completed_files }} / {{ standards.files }} · 物理行 {{ standards.completed_lines }} / {{ standards.lines }} ·
        规则判定 {{ standards.completed_checks }} / {{ standards.checks }}</p>
      <p>规范偏差 {{ standards.deviations }} · 空文件 {{ standards.empty }} · 非文本 {{ standards.non_text }} · 缺口 {{ standards.gaps.length }}</p>
      <details :open="!!standards.issues.length">
        <summary>偏差与缺失事实（{{ standards.issues.length }} 项判定）</summary>
        <div v-for="(issue, i) in standards.issues.slice(0, issueLimit)" :key="i" class="issue">
          <strong>{{ issue.rule }} · {{ decisions[issue.status] }}　{{ issue.path }}:{{ issue.start }}–{{ issue.end }}</strong>
          <p>{{ issue.basis }}</p>
          <p v-for="(d, j) in issue.deviations" :key="j">第 {{ d.line }} 行　{{ d.fact }}</p>
          <p v-for="(fact, j) in issue.missing" :key="'m'+j">缺失事实　{{ fact }}</p>
        </div>
        <button v-if="standards.issues.length > issueLimit" class="small-link" @click="issueLimit += 30">显示更多判定</button>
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
            <th scope="row">{{ rule }}</th><td v-for="(_, key) in decisions" :key="key">{{ counts[key] }}</td>
          </tr></tbody>
        </table></div>
      </details>
    </template>
  </section>
</template>

<style scoped>
.panel-heading {justify-content:space-between;flex-wrap:wrap}
.coverage {overflow-wrap:anywhere}
.coverage .incomplete {color:var(--amber)}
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

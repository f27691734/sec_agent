<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import ControlsReport from './ControlsReport.vue'
import AgentActivity from './AgentActivity.vue'
import ImportedReport from './ImportedReport.vue'
import { renderArchitecture } from './architecture'
import { useNavigation } from './navigation.js'
import {
  Activity, ArrowDownToLine, ArrowLeft, Check, CircleAlert, FileArchive, FileInput, Trash2,
} from 'lucide-vue-next'

const props = defineProps({
  current: Object, labels: Object, scanModeLabel: String, saving: Boolean, error: String,
  phases: Array, request: Function,
})
const emit = defineEmits(['back', 'confirm', 'import', 'updated', 'deleted'])
const report = computed(() => props.current.report)
const path = computed(() => '/api/audits/' + props.current.id)
const example = computed(() => props.current.id === 'example')
const threat = computed(() => props.current.mode === 'threat')
const agent = computed(() => props.current.mode === 'codeagent')
const active = computed(() => ['queued','running'].includes(props.current.status))
const working = ref(false)
const failure = ref('')
const documentText = ref(threat.value ? report.value.content : '')
const { route, setSection } = useNavigation()
const preview = computed(() => route.value.section === 'preview')
const original = computed(() => route.value.section === 'original' && !!report.value?.original)
const activityView = ref()
const dirty = computed(() => threat.value && documentText.value !== report.value.content)
const rendered = computed(() => renderArchitecture(original.value ? report.value.original : documentText.value).html)

function canLeave() {
  return !working.value && !activityView.value?.saving &&
    (!dirty.value || window.confirm('尚有未保存的编辑，确定离开？'))
}
defineExpose({ canLeave })
function warn(event) {
  if (dirty.value) {
    event.preventDefault()
    event.returnValue = true
  }
}
onMounted(() => window.addEventListener('beforeunload', warn))
onUnmounted(() => window.removeEventListener('beforeunload', warn))

async function update(suffix, options) {
  if (working.value || props.saving) return
  working.value = true
  failure.value = ''
  try {
    const data = await props.request(path.value + suffix, options)
    if (options.method === 'DELETE') {
      emit('deleted')
    } else {
      emit('updated', data)
      if (threat.value) setSection(data.status === 'completed' ? 'preview' : '', true)
    }
  } catch (err) {
    failure.value = err.message
  } finally {
    working.value = false
  }
}
function save(final) {
  const body = JSON.stringify({ content: documentText.value, revision: report.value.revision, final })
  update('/threat-model', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body })
}
function remove() {
  if (window.confirm('永久删除该任务及其保存的所有文档？')) update('', { method: 'DELETE' })
}
</script>

<template>
  <div class="report">
    <div class="section-bar">
      <button class="small-link" :disabled="working || saving" @click="$emit('back')"><ArrowLeft :size="16"/>返回列表</button>
      <button v-if="!example" class="small-link danger" :disabled="working || saving || active" @click="remove"><Trash2 :size="15"/>删除任务</button>
    </div>
    <div class="page-title">
      <div>
        <h1>{{ example ? '示例审计报告' : threat ? '威胁建模' : agent ? 'CodeAgent 规范审查' : report ? '审计报告' : '六阶段审计' }}</h1>
        <p class="row report-name"><FileArchive :size="16"/> {{ current.name }}
          <span class="badge" :class="current.status">{{ example ? '示例数据' : labels[current.status] }}</span>
        </p>
        <p v-if="agent">文本规范审查<template v-if="report?.model"> · {{ report.model }}</template></p>
        <p v-else-if="!threat && !example"><template v-if="report">导入自 sn0w1e_skill</template><template v-else>所选模式</template><template v-if="scanModeLabel"> · {{ scanModeLabel }}</template></p>
      </div>
      <div v-if="report && !example && !threat" class="row downloads">
        <a v-if="!agent" class="button secondary" :href="path + '/report?format=zip'"><FileArchive :size="16"/> 原件 ZIP</a>
        <a class="button secondary" :href="path + '/report?format=json'"><ArrowDownToLine :size="16"/> JSON</a>
        <a class="button primary" :href="path + '/report'"><ArrowDownToLine :size="16"/> Markdown</a>
      </div>
    </div>
    <p v-if="failure" class="notice" role="alert">{{ failure }}</p>
    <AgentActivity v-if="!threat && !example" ref="activityView" :job="current" :request="request" :disabled="saving || working"
      @updated="$emit('updated', $event)"/>
    <section v-if="threat" class="panel coverage">
      <div class="section-bar">
        <h2>THREAT-MODEL.md <small>v{{ report.revision }}</small></h2>
        <div class="row">
          <button v-if="report.original" class="small-link" @click="setSection(original ? '' : 'original')">{{ original ? '返回工作副本' : '查看原件' }}</button>
          <button v-if="!original" class="small-link" @click="setSection(preview ? '' : 'preview')">{{ preview ? '编辑' : '预览' }}</button>
          <a v-if="!dirty && !original" class="button secondary" :href="path + '/report'"><ArrowDownToLine :size="15"/>下载模型</a>
        </div>
      </div>
      <p v-if="report.original_path">原件来自 {{ report.original_path }}，保存仅更新工作副本。</p>
      <article v-if="original || preview" class="model" v-html="rendered"></article>
      <textarea v-else aria-label="威胁模型内容" v-model="documentText" :disabled="working" spellcheck="false"></textarea>
      <div class="row actions" v-if="!original">
        <span class="muted">{{ dirty ? '有未保存的更改' : '当前版本已保存' }}</span>
        <button class="button secondary" :disabled="working || !dirty" @click="save(false)">保存草稿</button>
        <button class="button primary" :disabled="working || (!dirty && current.status === 'completed')" @click="save(true)"><Check :size="16"/>确认模型</button>
      </div>
    </section>
    <template v-else-if="agent">
      <article v-if="active" class="panel status-panel" role="status">
        <Activity :size="22"/><div><h2>{{ current.stage }}</h2><p>任务在后台运行，可从审计记录查看进度。</p></div>
      </article>
      <article v-else-if="current.error" class="panel status-panel failure" role="alert">
        <CircleAlert :size="22"/><div><h2>{{ current.stage }}</h2><p>{{ current.error }}</p></div>
      </article>
      <ControlsReport v-if="report" :current="current" :saving="saving || working" :error="error"
        @confirm="(index, value) => $emit('confirm', index, value)"/>
    </template>
    <section v-else-if="!report" class="panel coverage">
      <h2>当前阶段 · {{ current.phase }} / 6</h2>
      <p>点击阶段名称可更新记录。阶段进度由人工填写，不代表已完成检查。</p>
      <div class="phases">
        <button v-for="(label,i) in phases" :key="label" :aria-pressed="current.phase === i+1"
          @click="update('/phase?phase=' + (i+1), { method: 'PUT' })" :disabled="working">
          <small>0{{ i+1 }}</small>{{ label }}
        </button>
      </div>
      <p>上传包 SHA-256　<code>{{ current.sha256 }}</code></p>
      <button class="button primary" :disabled="working" @click="$emit('import')"><FileInput :size="16"/>提交审计结果</button>
    </section>
    <ImportedReport v-else :report="report" :job-id="current.id" :saving="saving || working" :error="error"
      @confirm="(index, value) => $emit('confirm', index, value)"/>
  </div>
</template>

<style scoped>
.danger:hover {color:var(--danger)}
.section-bar,.row {flex-wrap:wrap}
.coverage {overflow-wrap:anywhere}
.phases {display:grid;grid-template-columns:repeat(6,1fr);gap:8px;margin:22px 0}
.phases button {border:1px solid var(--line);border-radius:10px;padding:14px 4px;color:var(--soft);font-size:14px}
.phases button:hover {background:var(--hover)}
.phases button[aria-pressed=true] {background:var(--accent);color:var(--ink);border-color:var(--accent)}
.phases small {display:block;margin-bottom:6px;opacity:.75}
.actions {margin-top:16px;justify-content:flex-end}
.actions span {margin-right:auto;font-size:13px}
textarea {display:block;resize:vertical;min-height:46vh;width:100%;padding:16px;border-radius:10px;
  border:1px solid var(--line);background:var(--subtle);color:var(--text);font:14px/1.8 monospace}
.model {line-height:1.8;font-size:15px}
.model :deep(:is(h1,h2,h3,p)) {margin:1em 0 .6em}
.model :deep(table),.model :deep(pre) {display:block;overflow:auto}
.model :deep(:is(th,td)) {text-align:left;padding:6px 10px;border:1px solid var(--line)}
@media(max-width:850px){.phases {grid-template-columns:repeat(3,1fr)}}
@media(max-width:540px){.phases {grid-template-columns:repeat(2,1fr)}.actions span {width:100%}}
</style>

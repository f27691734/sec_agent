<script setup>
import { computed, ref } from 'vue'
import { FileInput, LoaderCircle, X } from 'lucide-vue-next'

const props = defineProps({ limit: { type: Number, default: 0 }, request: Function })
const emit = defineEmits(['imported'])
const names = ['findings.json', 'run-metadata.json', 'coverage-ledger.json', 'standards-results.jsonl',
  'REPORT.md', 'FINDINGS-DETAIL.md', 'NEEDS-VALIDATION.md', 'architecture.md']
const dialog = ref()
const target = ref(null)
const input = ref()
const folder = ref()
function pickFolder(event) {
  // Never send source files, nested agent replies, logs or other runs.
  const root = Array.from(event.target.files).filter(file =>
    file.webkitRelativePath.split('/').length === 2 && names.includes(file.name))
  event.target.value = ''
  choose(root)
  if (!root.length) error.value = '请选择含 findings.json 的单次运行目录，例如 run-1。'
}
const visible = ref(false)
const files = ref([])
const busy = ref(false)
const error = ref('')
const zipped = computed(() => files.value.length === 1 && /\.zip$/i.test(files.value[0].name))
const bytes = computed(() => files.value.reduce((sum, file) => sum + file.size, 0))
function open(job = null) {
  target.value = job
  error.value = ''
  files.value = []
  visible.value = true
  dialog.value.showModal()
}
defineExpose({ open, busy, close: () => dialog.value.close() })

function pick(event) {
  choose(Array.from(event.target.files))
  event.target.value = ''
}
function choose(chosenFiles) {
  files.value = chosenFiles
  error.value = ''
  if (props.limit && bytes.value > props.limit) {
    error.value = '报告大小超过上限，请精简导入的文件。'
  } else if (!zipped.value) {
    const chosen = new Set(files.value.map(file => file.name))
    if (chosen.size !== files.value.length || files.value.some(file => !names.includes(file.name))) {
      error.value = '请选择同一次审计的原始输出文件，或单独选择一个 ZIP 包。'
    } else if (!chosen.has('findings.json')) {
      error.value = '请同时选择 findings.json。'
    }
  }
}

async function submit() {
  if (busy.value || !files.value.length || error.value) return
  busy.value = true
  try {
    let body = files.value[0]
    if (files.value.length > 1) {
      const contents = {}
      const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true })
      for (const file of files.value) {
        try {
          contents[file.name] = decoder.decode(await file.arrayBuffer())
        } catch {
          throw new Error(file.name + ' 无法按 UTF-8 读取。')
        }
      }
      body = JSON.stringify(contents)
    }
    const filename = zipped.value ? files.value[0].name : 'findings.json'
    const params = new URLSearchParams({ filename })
    if (target.value) params.set('target', target.value.id)
    const job = await props.request('/api/audits/import?' + params, {
      method: 'POST', headers: { 'Content-Type': zipped.value ? 'application/zip' : 'application/json' }, body,
    })
    dialog.value.close()
    emit('imported', job)
  } catch (cause) {
    error.value = cause.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <dialog ref="dialog" aria-labelledby="import-title" @cancel="busy && $event.preventDefault()"
    @close="visible = false" @click.self="!busy && dialog.close()">
    <div class="dialog-body">
      <div class="section-bar">
        <h2 id="import-title">导入报告</h2>
        <button class="icon-button" :disabled="busy" aria-label="关闭导入窗口" @click="dialog.close()"><X :size="21"/></button>
      </div>
      <p v-if="target"><strong>{{ target.name }}</strong> · {{ target.scan_mode }}<br/>请核对项目和版本，提交后不能覆盖此任务的报告。</p>
      <p>选择同一次审计的输出文件，或一个包含这些文件的 ZIP 包。导入只读取结果，不会启动扫描。</p>
      <p><strong>必选</strong>　findings.json<br/>可一并选择运行信息、覆盖台账、规范记录和原始 Markdown 报告。</p>
      <details>
        <summary>可选文件与统计口径</summary>
        <p>run-metadata.json 提供审计档位和运行状态，coverage-ledger.json 提供覆盖情况。统计文件、行数和规范偏差时请带上 standards-results.jsonl。</p>
        <p>可附带 REPORT.md、FINDINGS-DETAIL.md、NEEDS-VALIDATION.md 和 architecture.md。架构文档可在报告页直接阅读。ZIP 内其他文件不会保存。</p>
      </details>
      <input v-if="visible" ref="folder" hidden type="file" webkitdirectory multiple @change="pickFolder"/>
      <button type="button" class="small-link" :disabled="busy" @click="folder.click()">选择运行目录（仅上传当前层的报告文件）</button>
      <input v-if="visible" ref="input" hidden type="file" multiple accept=".zip,.json,.jsonl,.md" @change="pick"/>
      <button class="file-picker" :disabled="busy" @click="input.click()">
        <FileInput :size="20"/>
        <strong>{{ files.length ? '重新选择文件' : '选择报告文件' }}</strong>
        <span class="muted">{{ files.length ? '已选 ' + files.length + ' 个文件 · ' + Math.ceil(bytes / 1024) + ' KB' :
          limit ? '支持多选 · 最大 ' + Math.floor(limit / 1024 ** 2) + ' MiB' : '支持多选或单个 ZIP 包' }}</span>
      </button>
      <p v-if="files.length" class="filenames">{{ files.map(file => file.name).join(' · ') }}</p>
      <p v-if="error" class="import-error" role="alert">{{ error }}</p>
      <button class="button primary" :disabled="!files.length || busy || !!error" @click="submit">
        <LoaderCircle v-if="busy" class="spinning" :size="16"/>{{ busy ? '正在导入…' : '导入并查看' }}
      </button>
    </div>
  </dialog>
</template>

<style scoped>
.file-picker {display:flex;flex-direction:column;gap:6px;align-items:center;width:100%;padding:22px 10px;
  border:1px dashed var(--paper-line);border-radius:12px;background:var(--subtle);margin-top:18px}
.file-picker:hover {border-color:var(--soft)}
.filenames,.file-picker span {font-size:12px}
.filenames {overflow-wrap:anywhere;max-height:110px;overflow:auto}
.dialog-body .import-error {color:var(--danger)}
details {margin-top:10px;font-size:13px;overflow-wrap:anywhere}
summary {color:var(--muted);cursor:pointer}
.primary {margin-top:20px;width:100%}
</style>

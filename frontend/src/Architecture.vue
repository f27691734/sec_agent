<script setup>
import { computed, ref, onMounted, onUnmounted } from 'vue'
import { useNavigation } from './navigation.js'
import { ArrowDownToLine } from 'lucide-vue-next'
import { renderArchitecture } from './architecture'

const props = defineProps({ jobId: { type: String, required: true } })
const url = '/api/audits/' + encodeURIComponent(props.jobId)
const filename = 'architecture.md'
const controller = new AbortController()
const page = ref(null)
const error = ref('')
const raw = ref('')
const { field } = useNavigation()
const format = field('format', '', ['source'])
const source = computed(() => format.value === 'source')
function jump(id) {
  document.getElementById(id)?.scrollIntoView({ block: 'start' })
}
onMounted(async () => {
  try {
    const res = await fetch(url + '/architecture', { signal: controller.signal })
    const body = await res.json()
    if (!res.ok) {
      error.value = body.detail || '无法读取架构文档。'
      return
    }
    raw.value = body.content
    page.value = renderArchitecture(body.content)
  } catch {
    error.value = '架构文档加载失败，请重新打开报告或下载原件。'
  }
})
onUnmounted(() => controller.abort())
</script>

<template>
  <section class="panel coverage">
    <div class="section-bar">
      <h2>架构分析</h2>
      <div class="row">
        <button v-if="page" class="small-link" @click="format = source ? '' : 'source'">{{ source ? '预览' : '原文' }}</button>
        <a class="small-link" :href="url + '/artifacts/' + filename"><ArrowDownToLine :size="15"/> {{ filename }}</a>
      </div>
    </div>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-else-if="!page" role="status">正在读取架构文档…</p>
    <pre v-else-if="source">{{ raw }}</pre>
    <div v-else class="layout" :class="{ indexed: page.headings.length > 1 }">
      <nav v-if="page.headings.length > 1" aria-label="架构目录">
        <strong>文档目录</strong>
        <button v-for="h in page.headings" :key="h.id" :style="{ paddingLeft: Math.min(h.level - 1, 3) * 10 + 'px' }"
          @click="jump(h.id)">{{ h.title }}</button>
      </nav>
      <article v-html="page.html"></article>
    </div>
  </section>
</template>

<style scoped>
.section-bar {flex-wrap:wrap;gap:10px}
.layout {display:grid;gap:24px;grid-template-columns:minmax(0,1fr)}
.indexed {grid-template-columns:minmax(150px,22%) minmax(0,1fr)}
nav {display:flex;flex-direction:column;gap:6px;align-self:start;position:sticky;top:20px;
  background:var(--subtle);border-radius:12px;padding:16px;max-height:65vh;overflow:auto;font-size:13px}
nav button {background:none;border:none;text-align:left;padding:6px 0;color:var(--soft);overflow-wrap:anywhere}
nav button:hover {color:var(--accent);text-decoration:underline}
article {line-height:1.85;font-size:15px;overflow-wrap:anywhere}
article :deep(:is(h1,h2,h3,h4,h5,h6)) {margin:1.4em 0 .55em;font-weight:600;scroll-margin-top:70px}
article :deep(h1) {font-size:22px}
article :deep(:first-child) {margin-top:0}
article :deep(p) {margin-bottom:.8em}
article :deep(ul),article :deep(ol) {padding-left:1.7em}
article :deep(table) {display:block;overflow:auto;border-collapse:collapse;margin:16px 0}
article :deep(th),article :deep(td) {padding:7px 14px;border:1px solid var(--line);text-align:left}
article :deep(th),article :deep(code) {background:var(--subtle)}
article :deep(blockquote) {border-left:3px solid var(--paper-line);margin:1em 0;padding-left:14px;color:var(--soft)}
pre,article :deep(pre) {white-space:pre-wrap;overflow-wrap:anywhere;background:var(--subtle);padding:14px;border-radius:10px}
@media(max-width:720px){.indexed {grid-template-columns:minmax(0,1fr)}nav {position:static;max-height:180px}}
</style>

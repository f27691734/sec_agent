<script setup>
import { computed } from 'vue'
import { Braces, CircleAlert, CircleCheck, Files, Info, RefreshCw } from 'lucide-vue-next'

const props = defineProps({ totals: Object, updated: String, refreshing: Boolean })
defineEmits(['refresh', 'explain'])

const metrics = [
  { key: 'files', label: '累计扫描文件', icon: Files },
  { key: 'lines', label: '累计代码行数', icon: Braces },
  { key: 'found', label: '发现问题', icon: CircleAlert },
  { key: 'confirmed', label: '已确认问题', icon: CircleCheck },
]
const missingLines = computed(() => props.totals?.files_without_lines || 0)
const format = new Intl.NumberFormat('zh-CN')
const cards = computed(() => metrics.map(metric => {
  const count = props.totals?.[metric.key]
  const unknown = metric.key === 'lines' && !count && missingLines.value && missingLines.value === props.totals.files
  return { ...metric, value: count == null || unknown ? '—' : format.format(count) }
}))
</script>

<template>
  <section aria-labelledby="overview-heading" class="overview">
    <div class="section-bar">
      <div class="row">
        <h1 id="overview-heading">审计概览</h1>
        <button class="icon-button minor" aria-label="查看统计口径" title="统计口径" @click="$emit('explain')">
          <Info :size="16"/>
        </button>
      </div>
      <div class="row updated">
        <span v-if="updated">更新于 {{ updated }}</span>
        <button class="icon-button minor" aria-label="刷新看板" title="刷新看板" :disabled="refreshing" @click="$emit('refresh')">
          <RefreshCw :size="15" :class="{spinning:refreshing}"/>
        </button>
      </div>
    </div>
    <div class="panel metrics">
      <article v-for="m in cards" :key="m.key" class="metric" :data-stat="m.key">
        <div class="metric-label">
          <component :is="m.icon" :size="17" :stroke-width="1.65" aria-hidden="true"/>
          {{ m.label }}
        </div>
        <div class="metric-value">
          <strong :key="m.value" :style="{'--chars': m.value.length}">{{ m.value }}</strong>
        </div>
      </article>
    </div>
    <div v-if="totals?.imports" class="import-counts">
      <span>已导入 <strong>{{ format.format(totals.imports.reports) }}</strong> 份报告</span>
      <span>静态确认 <strong>{{ format.format(totals.imports.static_confirmed) }}</strong></span>
      <span>待验证 <strong>{{ format.format(totals.imports.needs_validation) }}</strong></span>
      <span>已排除 <strong>{{ format.format(totals.imports.rejected) }}</strong></span>
      <span :title="totals.imports.with_standards + ' 份报告提供了规范检查记录'">规范偏差
        <strong>{{ totals.imports.deviations == null ? '—' : format.format(totals.imports.deviations) }}</strong>
      </span>
    </div>
    <p v-if="missingLines" class="muted missing-lines">有 {{ format.format(missingLines) }} 个文件未记录行数，累计行数仅含已记录部分。</p>
  </section>
</template>

<style scoped>
.import-counts {display:flex;flex-wrap:wrap;gap:6px 22px;color:var(--muted);font-size:13px;margin:14px 2px 0}
.import-counts strong {color:var(--text);font-variant-numeric:tabular-nums}
</style>

<script setup>
import { shallowRef, watch } from 'vue'
import { estimateProgress, formatRemaining } from './progress.js'

const props = defineProps({ job: Object, compact: Boolean })
const progress = shallowRef()
let anchor

// Both views use the existing job polling. Keep just the current phase boundary
// in this tab so opening a detail or reloading doesn't reset the estimate.
watch(() => props.job, (job, previous) => {
  const key = 'sec-agent-progress:' + job.id
  if (previous?.id !== job.id) {
    anchor = null
    try { anchor = JSON.parse(sessionStorage.getItem(key)) } catch {}
  }
  progress.value = estimateProgress(job, anchor)
  const next = progress.value?.anchor
  if (next && anchor !== next) {
    anchor = next
    try { sessionStorage.setItem(key, JSON.stringify(next)) } catch {}
  }
}, { immediate: true })
</script>

<template>
  <span v-if="progress" :class="compact ? 'ring' : 'estimate'">
    <span class="meter" role="progressbar" aria-label="审查中，预估进度"
      :aria-valuenow="progress.percent" aria-valuemin="0" aria-valuemax="100"
      :title="'预估进度 ' + progress.percent + '%'">
      <svg v-if="compact" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke-width="3"
        aria-hidden="true">
        <circle cx="12" cy="12" r="9.5" stroke="var(--line)"/>
        <circle v-if="progress.percent" cx="12" cy="12" r="9.5" stroke="currentColor"
          transform="rotate(-90 12 12)" pathLength="100" stroke-dasharray="100"
          :stroke-dashoffset="100 - progress.percent"/>
      </svg>
      <strong>{{ progress.percent }}%</strong>
      <span v-if="!compact" class="bar"><i :style="{ width: progress.percent + '%' }"></i></span>
    </span>
    <span v-if="!compact" class="remaining">
      <template v-if="progress.remainingMs">预计剩余 <strong>{{ formatRemaining(progress.remainingMs) }}</strong></template>
      <template v-else>剩余时间估算中</template>
    </span>
  </span>
</template>

<style scoped>
.estimate,.meter {display:flex;align-items:center;gap:12px}
.estimate {gap:18px;margin-top:18px}
.meter {flex:1;color:var(--accent)}
.ring .meter {display:inline-flex;gap:6px;vertical-align:middle}
strong {font-weight:600;color:var(--text)}
.estimate .meter strong {font-size:16px}
.bar {flex:1;height:6px;background:var(--line);border-radius:6px;overflow:hidden}
.bar i {display:block;height:100%;background:currentColor;border-radius:inherit}
.remaining {color:var(--soft);white-space:nowrap}
.remaining strong {margin-left:4px}
@media (prefers-reduced-motion:no-preference) {
  circle {transition:stroke-dashoffset .45s ease}
  .bar i {transition:width .45s ease}
}
@media (max-width:540px) {
  .estimate {gap:10px;font-size:12px}
  .meter {gap:8px}
}
</style>

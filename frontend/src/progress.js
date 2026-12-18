const phases = 6

// A unit is still in progress when its 1-based index first appears in the stage.
function unitShare(job) {
  if (job.stage === '汇总规范判定与源码引用') return 1
  const unit = job.stage?.match(/第\s*(\d+)\s*\/\s*(\d+)\s*单元/)
  if (unit && +unit[1] > 0 && +unit[1] <= +unit[2]) return (unit[1] - 1) / unit[2]
  const { planned_units: total, pending_units: pending, completed_units: completed } = job.report ?? {}
  const done = Number.isInteger(pending) ? total - pending : completed
  if (total > 0 && Number.isInteger(done) && done >= 0 && done <= total) return done / total
  return null
}

export function estimateProgress(job, previous, now = Date.now()) {
  if (job.status !== 'running') return null
  const run = job.run_started_ms ?? previous?.run
  const start = previous?.start ?? run ?? Date.parse(job.created_at)
  const elapsed = job.run_elapsed_ms ?? Math.max(0, now - start)
  const phase = Number(job.phase ?? job.stage?.match(/第\s*([1-6])\s*阶段/)?.[1])
  let share = unitShare(job)
  let anchor = null

  if (share == null && Number.isInteger(phase) && phase >= 1 && phase <= phases) {
    // Without a work count, give each phase the same weight. On a late first
    // observation assume mid-phase, then use observed transitions on later polls.
    const done = phase - 1
    share = done / phases
    if (Number.isFinite(elapsed) && elapsed > 0) {
      const sameRun = previous && (previous.run == null || previous.run === run)
      const samePhase = sameRun && previous.phase === phase
      if (samePhase && previous.run === run && previous.at <= elapsed) {
        anchor = previous
      } else {
        let at = elapsed * done / (done + 0.5)
        if (sameRun && previous.phase === done) at = elapsed
        // List rows omit the runtime. Keep the same fraction when the detail
        // first provides a server clock that excludes time spent in the queue.
        if (samePhase && previous.run == null && run != null && now > previous.start) {
          at = elapsed * Math.min(1, previous.at / (now - previous.start))
        }
        anchor = { run, start: now - elapsed, phase, at }
      }
      if (anchor.at > 0 && done > 0) {
        const average = anchor.at / done
        const fraction = Math.min(0.95, (elapsed - anchor.at) / average)
        share = (done + fraction) / phases
      }
    }
  }

  // Only the server can mark the job finished.
  const percent = Math.min(99, Math.round((share ?? 0) * 100))
  const remainingMs = share > 0 && share < 1 && elapsed > 0 ? elapsed * (1 - share) / share : null
  return { percent, remainingMs, anchor }
}

export function formatRemaining(ms) {
  if (!Number.isFinite(ms) || ms <= 0) return '估算中'
  if (ms < 60000) return '不足 1 分钟'
  const minutes = Math.round(ms / 60000)
  const hours = Math.floor(minutes / 60)
  return [hours && hours + ' 小时', minutes % 60 && minutes % 60 + ' 分钟'].filter(Boolean).join(' ')
}

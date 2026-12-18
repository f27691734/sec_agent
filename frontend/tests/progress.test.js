import test from 'node:test'
import assert from 'node:assert/strict'
import { estimateProgress, formatRemaining } from '../src/progress.js'

const job = { status: 'running', phase: 3, run_started_ms: 1000, run_elapsed_ms: 9756581 }

test('opening a running six-phase task late uses a midpoint estimate, then updates with elapsed time', () => {
  const now = 20000000 // Client and server clocks may differ.
  const initial = estimateProgress(job, null, now)
  assert.equal(initial.percent, 42)
  assert.equal(formatRemaining(initial.remainingMs), '3 小时 48 分钟')
  const later = estimateProgress({ ...job, run_elapsed_ms: job.run_elapsed_ms + 600000 }, initial.anchor, now + 600000)
  assert.equal(later.percent, 44)
  assert.ok(later.remainingMs < initial.remainingMs)
  const row = { status: 'running', stage: '第3阶段 · 候选复核（执行中）' }
  assert.equal(estimateProgress(row, later.anchor, now + 600000).percent, later.percent)
})

test('opening details after watching the list keeps the estimate consistent despite queue time', () => {
  const row = { status: 'running', phase: 3, created_at: new Date(0).toISOString() }
  const initial = estimateProgress(row, null, 10000000)
  const later = estimateProgress(row, initial.anchor, 11000000)
  const detail = estimateProgress(job, later.anchor, 11000000)
  assert.equal(later.percent, 46)
  assert.equal(detail.percent, later.percent)
  assert.equal(estimateProgress(row, detail.anchor, 11000000).percent, detail.percent)
})

test('observed transitions reset the phase clock and a long phase cannot silently finish', () => {
  const first = estimateProgress({ ...job, phase: 1, run_elapsed_ms: 5000 })
  assert.equal(first.percent, 0)
  assert.equal(formatRemaining(first.remainingMs), '估算中')
  const second = estimateProgress({ ...job, phase: 2, run_elapsed_ms: 60000 }, first.anchor)
  assert.equal(second.percent, 17)
  assert.equal(second.remainingMs, 300000)
  const late = estimateProgress({ ...job, phase: 2 }, second.anchor)
  assert.ok(late.percent < 100 / 3)
  const final = estimateProgress({ ...job, phase: 6 })
  assert.equal(estimateProgress({ ...job, phase: 6, run_elapsed_ms: 2e7 }, final.anchor).percent, 99)
})

test('unit counts take precedence and the current unit is not yet done', () => {
  const result = estimateProgress({ ...job, stage: 'CodeAgent 文本规范审查 · 第 3 / 8 单元' })
  assert.equal(result.percent, 25)
  assert.equal(result.remainingMs, job.run_elapsed_ms * 3)
  assert.equal(estimateProgress({ ...job, report: { planned_units: 8, pending_units: 6 } }).percent, 25)
  assert.equal(estimateProgress({ ...job, report: { planned_units: 8, completed_units: 6 } }).percent, 75)
  assert.equal(estimateProgress({ ...job, stage: '汇总规范判定与源码引用' }).percent, 99)
})

test('missing data never produces a bogus time or a progress bar on other statuses', () => {
  const unknown = estimateProgress({ status: 'running', stage: '准备中' })
  assert.equal(unknown.percent, 0)
  assert.equal(unknown.remainingMs, null)
  assert.equal(formatRemaining(30000), '不足 1 分钟')
  assert.equal(formatRemaining(3600000), '1 小时')
  for (const status of ['waiting', 'draft', 'queued', 'completed', 'partial', 'failed']) {
    assert.equal(estimateProgress({ ...job, status }), null)
  }
})

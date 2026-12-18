import test from 'node:test'
import assert from 'node:assert/strict'
import { dashboardUrl, historyUrl, parseRoute, taskUrl } from '../src/navigation.js'

test('the entry page, filtered history and local example have distinct routes', () => {
  assert.equal(parseRoute('').page, 'upload')
  assert.equal(parseRoute(dashboardUrl).page, 'upload')
  const list = parseRoute(historyUrl + '?status=running&q=' + encodeURIComponent('中文 + #1?'))
  assert.equal(list.page, 'history')
  assert.equal(list.params.get('q'), '中文 + #1?')
  assert.equal(list.params.get('status'), 'running')
  assert.equal(taskUrl('example'), '#/example')
  assert.equal(parseRoute('#/example/coverage').id, 'example')
})

test('each report view keeps the task id separate from filters and runtime pagination', () => {
  const id = '0d3caad2-ff96-479c-8958-c921c7ae1bad'
  for (const section of ['issues', 'standards', 'architecture', 'coverage', 'preview', 'original']) {
    const route = parseRoute(taskUrl(id) + '/' + section + '?activity=calls&page=2')
    assert.equal(route.page, 'report')
    assert.equal(route.id, id)
    assert.equal(route.section, section)
    assert.equal(route.params.get('page'), '2')
  }
})

test('invalid routes cannot become API paths', () => {
  for (const path of ['#/audits/../dashboard', '#/audits/%2F', '#/audits/x/unknown', '#/invalid']) {
    const route = parseRoute(path)
    assert.equal(route.page, 'missing')
    assert.equal(route.id, undefined)
  }
})

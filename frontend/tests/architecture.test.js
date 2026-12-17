import test from 'node:test'
import assert from 'node:assert/strict'
import { renderArchitecture } from '../src/architecture.js'

test('duplicate titles receive distinct anchors and GFM tables render', () => {
  const { headings, html } = renderArchitecture('# 模块\n## 模块\n\n| 文件 |\n| --- |\n| a.js |')
  assert.deepEqual(headings.map(h => h.title), ['模块', '模块'])
  assert.notEqual(headings[0].id, headings[1].id)
  assert.match(html, /<table>/)
  for (const { id } of headings) assert.ok(html.includes('id="' + id + '"'))
})

test('imported markdown cannot load remote resources or embed markup', () => {
  const { html } = renderArchitecture([
    '<script>alert(1)</script>', '<img src="https://example.org/a">', '<iframe src="file:///tmp/x">',
    '![x](https://example.org/b)', '[click](https://example.org/c)', '<https://example.org/d>',
    '<svg onload="alert(1)">', '```js', 'document.cookie', '```',
  ].join('\n\n'))
  assert.doesNotMatch(html, /<(script|img|iframe|a|svg)\b/i)
  assert.match(html, /&lt;script&gt;/)
  assert.match(html, /<pre>/)
})

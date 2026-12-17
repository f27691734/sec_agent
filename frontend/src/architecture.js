import MarkdownIt from 'markdown-it'

// No HTML, URLs, images or user-defined IDs from a report enter the page.
const md = new MarkdownIt({ html: false, linkify: false, maxNesting: 24 })
  .disable(['image', 'link', 'autolink', 'reference'])

export function renderArchitecture(content) {
  const env = {}
  const tokens = md.parse(content, env)
  const headings = []
  tokens.forEach((token, i) => {
    if (token.type !== 'heading_open') return
    const id = 'architecture-section-' + headings.length
    token.attrSet('id', id)
    headings.push({ id, title: tokens[i + 1].content, level: Number(token.tag[1]) })
  })
  return { headings, html: md.renderer.render(tokens, md.options, env) }
}

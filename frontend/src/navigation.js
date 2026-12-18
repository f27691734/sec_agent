import { computed, inject, onUnmounted, provide, shallowRef } from 'vue'

const key = Symbol('navigation')
export const dashboardUrl = '#/dashboard'
export const historyUrl = '#/audits'
export const taskUrl = id => id === 'example' ? '#/example' : historyUrl + '/' + encodeURIComponent(id)

export function parseRoute(hash) {
  const [path, query] = (hash || dashboardUrl).split('?')
  const params = new URLSearchParams(query)
  if (path === dashboardUrl) return { page: 'upload', params }
  if (path === historyUrl) return { page: 'history', params }
  const match = path.match(/^#\/(example|audits\/([a-zA-Z0-9_-]+))(?:\/(issues|standards|architecture|coverage|preview|original))?$/)
  if (!match) return { page: 'missing', params }
  return { page: 'report', id: match[2] || 'example', section: match[3] || '', params }
}

function withQuery(path, params) {
  const query = params.toString()
  return query ? path + '?' + query : path
}

// Hash routes work with the existing server, which serves the SPA only at /.
// Keep the originating list entry in history, never the task or report data.
export function createNavigation(canLeave) {
  let hash = location.hash || dashboardUrl
  let entry = history.state?.secAgent ?? { position: 0 }
  const route = shallowRef(parseRoute(hash))

  function commit(next, state, method) {
    hash = next || dashboardUrl
    entry = state
    if (method) history[method]({ secAgent: entry }, '', hash)
    route.value = parseRoute(hash)
  }
  history.replaceState({ secAgent: entry }, '', hash)

  function allowed(next) {
    const target = parseRoute(next)
    return (target.page === route.value.page && target.id === route.value.id) || canLeave()
  }

  function go(next, { replace = false, force = false } = {}) {
    if (next === hash || (!force && !allowed(next))) return
    const state = { position: entry.position + (replace ? 0 : 1) }
    if (parseRoute(next).page === 'report') {
      state.from = route.value.page === 'report' ? entry.from : { hash, position: entry.position }
    }
    commit(next, state, replace ? 'replaceState' : 'pushState')
  }

  function follow(event) {
    // Leave new-tab, new-window and download gestures to the browser.
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    go(event.currentTarget.hash)
  }

  function restore() {
    if (location.hash === hash) return
    const state = history.state?.secAgent
    if (!allowed(location.hash)) {
      // Undo a cancelled Back/Forward without dropping the unsaved editor.
      if (state && state.position !== entry.position) history.go(entry.position - state.position)
      else history.replaceState({ secAgent: entry }, '', hash)
      return
    }
    commit(location.hash, state ?? { position: entry.position + 1 },
      state && location.hash ? null : 'replaceState')
  }
  window.addEventListener('hashchange', restore)
  onUnmounted(() => window.removeEventListener('hashchange', restore))

  function back(deleted = false) {
    if (!deleted && entry.from && entry.from.position < entry.position &&
        entry.position - entry.from.position < history.length) {
      history.go(entry.from.position - entry.position)
      return
    }
    const fallback = route.value.id === 'example' ? dashboardUrl : historyUrl
    go(entry.from?.hash ?? fallback, { replace: true, force: deleted })
  }

  function sectionUrl(section) {
    const path = taskUrl(route.value.id) + (section ? '/' + section : '')
    return withQuery(path, route.value.params)
  }
  function setSection(section, replace = false) {
    go(sectionUrl(section), { replace })
  }

  // Filters replace the current entry so Back never walks through keystrokes.
  function updateQuery(changes) {
    const params = new URLSearchParams(route.value.params)
    for (const [key, value] of Object.entries(changes)) {
      if (value == null || value === '') params.delete(key)
      else params.set(key, value)
    }
    go(withQuery(hash.split('?')[0], params), { replace: true })
  }
  function field(name, fallback = '', choices, reset = {}) {
    return computed({
      get() {
        const value = route.value.params.get(name)
        return value && (!choices || choices.includes(value)) ? value : fallback
      },
      set(value) { updateQuery({ ...reset, [name]: value === fallback ? null : value }) },
    })
  }

  const navigation = { route, go, follow, back, sectionUrl, setSection, updateQuery, field }
  provide(key, navigation)
  return navigation
}

export const useNavigation = () => inject(key)

// Use the same numeric position as the report API, displayed from 1 in links.
export function useFinding() {
  const { field } = useNavigation()
  const number = field('finding')
  return computed({
    get() {
      const value = Number(number.value)
      return Number.isSafeInteger(value) && value > 0 ? value - 1 : null
    },
    set(value) { number.value = value == null ? '' : String(value + 1) },
  })
}

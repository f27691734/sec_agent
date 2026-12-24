'use strict'
const $ = id => document.getElementById(id)
const shell = window.runtime?.WindowMinimise ? window.runtime : null
const token = document.querySelector('meta[name="installer-session"]').content ||
  location.hash.slice(1) || sessionStorage.getItem('session')
if (!shell) {
  if (token) sessionStorage.setItem('session', token)
  history.replaceState(null, '', '/')
} else {
  document.documentElement.classList.add('frameless')
  $('windowControls').hidden = false
  $('minimize').onclick = () => shell.WindowMinimise()
  $('maximize').onclick = () => shell.WindowToggleMaximise()
  $('closeWindow').onclick = async () => { if (loaded) await save(); shell.Quit() }
  $('titlebar').ondblclick = event => {
    if (!event.target.closest('button, #windowControls')) shell.WindowToggleMaximise()
  }
  let resizeTimer
  async function resize() {
    const maximized = await shell.WindowIsMaximised()
    const button = $('maximize')
    document.documentElement.classList.toggle('maximized', maximized)
    button.title = maximized ? '还原' : '最大化'
    button.setAttribute('aria-label', button.title)
  }
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer)
    resizeTimer = setTimeout(resize, 80)
  })
  resize()
}
const panels = ['server', 'source', 'waiting', 'done', 'removed']
let offline = false, checked = '', imageFile, busy = false, toastTimer
const note = msg => {
  $('error').textContent = msg
  $('error').hidden = !msg
  if (msg) $('error').scrollIntoView({block:'nearest'})
}
function show(panel, error = '') {
  note(error)
  panels.forEach(id => $(id).hidden = panel !== id)
  $('uninstall').hidden = !['server','done'].includes(panel)
  document.querySelector('h1').textContent = panel === 'removed' || (panel==='waiting' && $('waitingNote').hidden) ? '卸载 SecLens' : '安装 SecLens'
}
function toast(text) {
  clearTimeout(toastTimer)
  $('toast').textContent = text
  $('toast').hidden = false
  toastTimer = setTimeout(() => $('toast').hidden = true, 2500)
}
const lost = '安装器连接已关闭，请重新打开应用。'
async function api(path, obj, headers = {}) {
  let response
  try {
    response = await fetch('/api/' + path, {method:'POST', headers:{'X-Installer': token, ...headers},
      body: obj ? JSON.stringify(obj) : null, cache:'no-store'})
  } catch { throw new Error(lost) }
  if (!response.ok) throw new Error(lost)
  const value = await response.json()
  if (value.error) throw new Error(value.error)
  return value
}
const settings = () => ({
  host:$('host').value.trim(), sshPort:Number($('sshPort').value), user:$('user').value.trim(),
  work:$('work').value.trim().replace(/\/+$/, ''), port:Number($('port').value),
  bind:$('bind').value === 'host' ? $('host').value.trim() : $('bind').value,
})
function bindNote() {
  const s = settings()
  $('bind').options[1].textContent = (s.host || '服务器 IP') + '　指定网卡'
  $('bindNote').textContent = s.bind === '127.0.0.1' ? '自动建立 SSH 隧道。仅当前电脑可通过隧道访问。' :
    '内网直连会启用 HTTPS，自动生成独立的网页口令。请限制可访问的网段。'
}
$('bind').onchange = $('host').oninput = bindNote
bindNote()
function expand(open) {
  $('advanced').hidden = !open
  $('options').setAttribute('aria-expanded', String(open))
  if (open) $('connect').scrollIntoView({block:'nearest'})
}
$('options').onclick = () => expand($('advanced').hidden)
$('port').oninvalid = () => expand(true)

// Never fill a password from disk into a DOM field. It is used inside Go only.
let saved = false, saving = Promise.resolve(), saveTimer, loaded = false
function savedPassword(value) {
  saved = value
  $('password').required = !value
  $('password').placeholder = value ? '已保存 · 输入可替换' : '输入密码'
  $('reveal').hidden = value && !$('password').value
}
$('password').oninput = () => { $('reveal').hidden = saved && !$('password').value }
async function restore(fill) {
  const p = await api('preferences')
  if (fill && p.server?.Host) {
    const s = p.server
    $('host').value = s.Host
    $('sshPort').value = s.SSHPort
    $('user').value = s.User
    $('work').value = s.Work
    $('port').value = s.Port
    $('bind').value = s.Bind === s.Host && s.Bind !== '127.0.0.1' ? 'host' : s.Bind
    bindNote()
  }
  if (fill && p.image) $('ref').value = p.image
  $('remember').closest('label').hidden = !p.canRemember
  $('remember').checked = p.saved
  savedPassword(p.saved)
}
function save(forget = false) {
  clearTimeout(saveTimer)
  if (!loaded) return saving
  const profile = {...settings(), image:ref(), forget}
  saving = saving.then(() => api('save', profile)).catch(e => note(e.message))
  return saving
}
for (const id of ['host','sshPort','user','work','bind','port','ref']) {
  $(id).addEventListener('input', () => {
    if (['host','sshPort','user'].includes(id) && saved) {
      savedPassword(false)
      $('remember').checked = false
    }
    clearTimeout(saveTimer)
    saveTimer = setTimeout(() => save(), 220)
  })
  $(id).addEventListener('change', () => save())
}
$('remember').onchange = async () => {
  if (!$('remember').checked) {
    savedPassword(false)
    await save(true)
    await restore(false)
  }
}
$('reveal').onclick = () => {
  const mask = $('password').type === 'text'
  $('password').type = mask ? 'password' : 'text'
  $('reveal').setAttribute('aria-label', mask ? '显示密码' : '隐藏密码')
}
function askForKey(key) {
  $('key').textContent = key
  return new Promise(resolve => {
    const dlg = $('verify')
    dlg.returnValue = ''
    dlg.onclose = () => resolve(dlg.returnValue === 'ok')
    $('confirm').onclick = () => dlg.close('ok')
    $('reject').onclick = () => dlg.close()
    dlg.showModal()
  })
}
function mode(local) {
  offline = local
  $('pullView').hidden = local
  $('fileView').hidden = !local
  $('local').setAttribute('aria-pressed', String(local))
  $('online').setAttribute('aria-pressed', String(!local))
  note('')
}
$('online').onclick = () => mode(false)
$('local').onclick = () => mode(true)
function updatePurgeNote() {
  $('purgeNote').textContent = $('purge').checked ?
    '将删除上传的源码、报告和服务器上的登录凭据，无法恢复。' : '默认保留，删除后无法恢复。'
}
$('purge').onchange = updatePurgeNote
function confirmRemoval(plan) {
  return new Promise(resolve => {
    const dlg = $('removeDialog')
    $('removePeer').textContent = plan.peer
    $('removePath').textContent = plan.path
    $('purge').checked = false
    updatePurgeNote()
    dlg.returnValue = ''
    dlg.onclose = () => resolve(dlg.returnValue === 'remove')
    $('dismiss').onclick = $('cancelRemove').onclick = () => dlg.close()
    $('confirmRemove').onclick = () => dlg.close('remove')
    dlg.showModal()
  })
}
async function uninstall(plan) {
  if (!plan.ticket) throw new Error('未能确认安装目录。')
  if (!await confirmRemoval(plan)) {
    await api('cancel-uninstall')
    return
  }
  $('waitingNote').hidden = true
  show('waiting')
  $('progressTitle').textContent = '正在卸载'
  $('progressText').textContent = '正在核对安装目录并移除服务，请保持窗口打开。'
  $('progress').removeAttribute('value')
  try {
    const res = await api('uninstall', {ticket:plan.ticket, purge:$('purge').checked})
    if (!res.removed) throw new Error('未能确认卸载结果，请检查服务器。')
    $('removedDetail').textContent = res.purged ? '程序、审计记录和服务器上的 CodeAgent 登录信息已删除。' :
      '已移除程序。审计记录和 CodeAgent 登录信息已保留在服务器上。'
    show('removed')
  } catch (e) {
    show('server',e.message)
  } finally {
    $('waitingNote').hidden = false
    $('webPassword').value = ''
    $('webPassword').type = 'password'
    $('showPass').setAttribute('aria-label','显示网页口令')
    $('url').value = ''
    $('open').removeAttribute('href')
  }
}
$('returnHome').onclick = () => {
  imageFile = null
  $('archive').value = ''
  $('fileLabel').textContent = '点击选择或拖入镜像包'
  $('fileMeta').textContent = '支持 .tar、.tar.gz、.tgz'
  mode(false)
  show('server')
}
$('server').onsubmit = e => { e.preventDefault(); connect(false) }
$('uninstall').onclick = () => connect(true)
async function connect(removing) {
  if (busy || !loaded) return
  const existing = removing && !$('done').hidden
  if (!existing && !$('server').reportValidity()) return
  busy = true
  note('')
  const s = settings()
  const controls = [...$('server').elements, $('uninstall')]
  controls.forEach(el => el.disabled = true)
  const label = removing ? $('uninstall').lastChild : $('connect').firstChild
  label.nodeValue = removing ? '正在检查…' : '正在连接…'
  try {
    if (existing) {
      await uninstall(await api('prepare-uninstall'))
      return
    }
    await save()
    const request = fingerprint => api('connect', {...s,password:$('password').value,
      saved:saved && !$('password').value,remember:$('remember').checked,uninstall:removing,fingerprint})
    let res = await request()
    if (res.key) {
      if (!await askForKey(res.key)) return
      res = await request(res.key)
    }
    $('password').value = ''
    if (removing) {
      await uninstall(res)
      return
    }
    if (res.url) { complete(res); return }
    if (!res.ready) throw new Error('未能确认连接。')
    $('peer').textContent = s.user+'@'+s.host+'　·　Docker 可用'
    $('dest').textContent = s.work+'/sec-agent-codeagent'
    $('address').textContent = s.bind+':'+s.port
    show('source')
    checked = ''
    if ($('ref').value && !offline) await probe()
  } catch (err) { note(err.message) }
  finally {
    $('password').value = ''
    $('password').type = 'password'
    $('reveal').setAttribute('aria-label','显示密码')
    try { await restore(false) } catch (err) { note(err.message) }
    controls.forEach(el => el.disabled = false)
    label.nodeValue = removing ? '卸载' : '连接并检查'
    busy = false
  }
}
$('back').onclick = async () => {
  if (busy) return
  try { await api('disconnect'); show('server') } catch (e) { note(e.message) }
}
const ref = () => $('ref').value.trim().replace(/^docker pull\s+/,'')
$('ref').oninput = () => {
  checked = ''
  $('probeText').className = ''
  $('probeText').textContent = '由目标服务器检测仓库连通性'
}
async function probe() {
  const image = ref()
  if (!image || /[^\x21-\x7E]/.test(image)) { note('请填写完整的发行镜像地址。'); return false }
  checked = ''
  note('')
  $('probeText').textContent = '正在从服务器检测仓库…'
  $('probeText').className = ''
  const controls = ['probe','install','ref','back','online','local']
  controls.forEach(id => $(id).disabled = true)
  try {
    const {status} = await api('check', null, {'X-Image':image})
    if (status === 'offline') {
      mode(true)
      note('目标服务器无法访问仓库，已切换到本地上传。也可以检查网络或企业 CA 后重试。')
      return false
    }
    $('probeText').textContent = {
      online:'仓库可达，拉取时会核对镜像权限。',auth:'仓库可达，需要服务器已有 Docker 登录权限。',
      unknown:'服务器没有 curl，将直接尝试拉取。'
    }[status]
    if (status !== 'unknown') $('probeText').className = 'success'
    checked = image
    return true
  } catch (e) { $('probeText').textContent = '检测未通过'; note(e.message); return false }
  finally { controls.forEach(id => $(id).disabled = false) }
}
$('probe').onclick = probe
function selectFile(file) {
  if (!file) return
  if (!file.size || !/\.(tar|tar\.gz|tgz)$/i.test(file.name)) {
    imageFile = null
    $('fileLabel').textContent = '点击选择或拖入镜像包'
    $('fileMeta').textContent = '支持 .tar、.tar.gz、.tgz'
    note('请选择 docker save 导出的 .tar、.tar.gz 或 .tgz 文件。')
    return
  }
  imageFile = file
  $('fileLabel').textContent = file.name
  $('fileMeta').textContent = (file.size / 1048576).toFixed(1) + ' MiB · 点击更换'
  note('')
}
$('archive').onchange = e => selectFile(e.target.files[0])
$('drop').ondragover = e => { e.preventDefault(); $('drop').classList.add('drag') }
$('drop').ondragleave = () => $('drop').classList.remove('drag')
$('drop').ondrop = e => {e.preventDefault();$('drop').classList.remove('drag');selectFile(e.dataTransfer.files[0])}
function transfer() {
  return new Promise((resolve,reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST','/api/install')
    xhr.setRequestHeader('X-Installer',token)
    xhr.setRequestHeader('X-Upload','true')
    xhr.responseType = 'json'
    xhr.upload.onprogress = e => {
      if (!e.lengthComputable) return
      if (e.loaded === e.total) {
        $('progress').removeAttribute('value')
        $('progressText').textContent = '正在等待 Docker 完成导入…'
      } else {
        $('progress').value = e.loaded/e.total
        $('progressText').textContent = (100*e.loaded/e.total).toFixed(0)+'% · 通过 SSH 传输镜像'
      }
    }
    xhr.onload = () => xhr.response?.url ? resolve(xhr.response) : reject(new Error(xhr.response?.error || '传输失败，请检查服务器连接。'))
    xhr.onerror = () => reject(new Error('传输中断，请重新连接服务器后再试。'))
    xhr.send(imageFile)
  })
}
$('install').onclick = async () => {
  if (busy) return
  if (offline && !imageFile) { note('请先选择本地镜像。'); return }
  if (!offline && (checked !== ref() || !checked) && !await probe()) return
  busy = true
  show('waiting')
  $('progressTitle').textContent = offline ? '正在上传镜像' : '正在拉取镜像'
  $('progressText').textContent = '由目标服务器准备安装环境…'
  $('progress').removeAttribute('value')
  try {
    const result = offline ? await transfer() : await api('install',null,{'X-Image':ref()})
    complete(result)
  } catch (e) {
    if (!offline && e.message.includes('拉取失败')) mode(true)
    show('source',e.message)
  } finally { busy = false }
}
function complete(res) {
  const url = new URL(res.url)
  if (!['http:','https:'].includes(url.protocol)) throw new Error('访问地址不正确。')
  $('url').value = res.url
  $('open').href = url.href
  if (shell) $('open').onclick = event => {
    event.preventDefault()
    shell.BrowserOpenURL(url.href)
  }
  $('access').hidden = !res.password
  $('webPassword').value = res.password || ''
  $('cert').textContent = res.fingerprint || ''
  $('doneTitle').textContent = res.existing ? '已连接现有服务' : '安装完成'
  $('endNote').textContent = url.protocol === 'http:' ? 'SSH 隧道已连接。使用过程中请保持此窗口打开。重新连接时使用相同的安装设置。' :
    res.existing ? '请使用安装时保存的网页口令。' : '只向受信任的设备开放网页端口。'
  show('done')
}
$('showPass').onclick = () => {
  const show = $('webPassword').type === 'password'
  $('webPassword').type = show ? 'text' : 'password'
  $('showPass').setAttribute('aria-label',show ? '隐藏网页口令' : '显示网页口令')
}
document.querySelectorAll('[data-copy]').forEach(btn => btn.onclick = async () => {
  const id = btn.dataset.copy
  try {
    if (shell) {
      if (!await shell.ClipboardSetText($(id).value)) throw new Error('clipboard')
    } else await navigator.clipboard.writeText($(id).value)
    toast(id==='url' ? '访问地址已复制' : '网页口令已复制')
  }
  catch { note('无法访问剪贴板，请允许浏览器写入剪贴板后重试。') }
})
async function heartbeat(first=false) {
  try {
    const state = await api('state')
    if (first) {
      if (state.image) $('ref').value = state.image
      await restore(true)
      loaded = true
    }
    if (state.step === 2 && !$('waiting').hidden) {
      $('progressTitle').textContent = '正在启动服务'
      $('progressText').textContent = '校验安装文件并检查服务健康状态…'
      $('progress').removeAttribute('value')
    }
  } catch (e) { if (first || !$('done').hidden && $('url').value.startsWith('http:')) note(e.message) }
  setTimeout(() => heartbeat(!loaded),$('waiting').hidden ? 10000 : 1200)
}
heartbeat(true)

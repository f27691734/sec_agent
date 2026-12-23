<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { ArrowUpRight, CheckCircle2, LoaderCircle, LogIn, ShieldCheck, X } from 'lucide-vue-next'

const props = defineProps({ request: { type: Function, required: true } })
const dialog = ref()
const state = ref('idle')
const url = ref('')
const error = ref('')
const loading = ref(false)
const active = computed(() => ['starting', 'waiting', 'cancelling'].includes(state.value))
const needsLogin = ref(true)
const label = computed(() => ({
  completed: '已完成授权', starting: '正在登录', waiting: '等待授权', previous: 'CodeAgent 账号',
})[state.value] || '登录 CodeAgent')
const messages = {
  idle: '使用本人的企业账号登录。密码和验证码只在企业登录页填写。',
  previous: '此实例已有本地凭据，有效期尚未核实。登录过期时可重新授权。',
  starting: '正在获取企业登录链接…',
  waiting: '在新窗口完成域控登录。请保留本页，授权完成后会自动更新。',
  completed: 'CodeAgent 已完成登录。后续使用此实例时将沿用本人的登录状态。',
  required: '登录状态已失效，请重新授权。',
  busy: '其他页面正在登录，或 CodeAgent 仍有任务在运行。请稍后再试。',
  cancelling: '正在停止本次授权请求…',
  cancelled: '已停止本次授权请求，未清理已有凭据。',
  expired: '本次登录已超时，请重新获取链接。',
  untrusted: '未识别到受信任的登录地址，请检查域控域名与回调设置。',
  disabled: '这台设备尚未启用浏览器登录。',
  failed: 'CLI 未确认登录成功。请检查企业网络和 CLI 登录方式后重试。',
}
let timer, serial = 0
async function send(action) {
  clearTimeout(timer)
  const id = ++serial
  loading.value = true
  error.value = ''
  if (action !== 'status') url.value = ''
  try {
    const data = await props.request('/api/codeagent/login/' + action, {
      method: 'POST', headers: { 'X-Sec-Agent': 'login' },
    })
    if (id !== serial) return
    state.value = data.state
    if (['previous', 'completed'].includes(data.state)) needsLogin.value = false
    if (['idle', 'required'].includes(data.state)) needsLogin.value = true
    url.value = ''
    if (dialog.value?.open && data.state === 'waiting' && data.url) {
      const link = new URL(data.url)
      if (link.protocol !== 'https:' || link.username || link.password) throw new Error('登录地址无效。')
      url.value = link.href
    }
    if (active.value) timer = setTimeout(() => send('status'), 1500)
  } catch (cause) {
    if (id !== serial) return
    url.value = ''
    error.value = cause.message || '暂时无法获取登录状态。'
  } finally {
    if (id === serial) loading.value = false
  }
}
function open() {
  dialog.value.showModal()
  send('status')
}
function reset(closed = false) {
  serial++
  clearTimeout(timer)
  loading.value = false
  url.value = ''
  if (closed && active.value) timer = setTimeout(() => send('status'), 1500)
}
defineExpose({ open, needsLogin, active })
onMounted(() => send('status'))
onUnmounted(reset)
</script>

<template>
  <button class="service" title="管理个人 CodeAgent 登录" @click="open">
    <span class="indicator" :class="{ready:state==='completed' && !error}"></span>{{ label }}
  </button>
  <dialog ref="dialog" aria-labelledby="auth-title" @close="reset(true)" @click.self="dialog.close()">
    <div class="dialog-body">
      <div class="section-bar">
        <h2 id="auth-title">CodeAgent 登录</h2>
        <button class="icon-button" aria-label="关闭登录窗口" @click="dialog.close()"><X :size="20"/></button>
      </div>
      <div class="auth-note">
        <CheckCircle2 v-if="state === 'completed' && !error" :size="21" class="success"/>
        <LoaderCircle v-else-if="active && !error" class="spinning" :size="20"/>
        <ShieldCheck v-else :size="21"/>
        <span role="status">{{ error || messages[state] }}</span>
      </div>
      <div class="auth-actions">
        <button v-if="error || state === 'busy'" class="button secondary" :disabled="loading" @click="send('status')">刷新状态</button>
        <template v-else-if="active">
          <button class="button secondary" :disabled="loading || state === 'cancelling'" @click="send('cancel')">取消登录</button>
          <a v-if="url" class="button primary" :href="url" target="_blank"
            rel="noopener noreferrer" referrerpolicy="no-referrer">前往域控登录<ArrowUpRight :size="16"/></a>
        </template>
        <template v-else-if="state !== 'disabled'">
          <button class="button" :class="state === 'completed' ? 'secondary' : 'primary'"
            :disabled="loading" @click="send('start')">
            <LogIn :size="16"/>{{ ['completed','previous'].includes(state) ? '重新授权' : '获取登录链接' }}
          </button>
          <button v-if="state === 'completed'" class="button primary" @click="dialog.close()">完成</button>
        </template>
      </div>
      <p class="fine-print">登录状态属于这套个人实例。请勿共享服务或转发授权链接。</p>
    </div>
  </dialog>
</template>

<style scoped>
.auth-note {display:flex;align-items:flex-start;gap:12px;background:var(--subtle);border-radius:12px;padding:16px;line-height:1.7}
.auth-note svg {margin-top:1px}
.success {color:var(--success)}
.auth-actions {display:flex;flex-wrap:wrap;justify-content:flex-end;gap:10px;margin-top:20px}
.fine-print {font-size:12px}
</style>

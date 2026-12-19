<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Bot, KeyRound, Link2, Play, RefreshCw, ShieldOff, Square } from 'lucide-vue-next'
import {
  createPairingCode,
  createPlatformAccount,
  revokeBrowserDevice,
  type BrowserDevice,
  type PairingCodeResult,
  type PlatformAccount,
} from '@/api/publishing'
import { errorMessage } from '@/api/client'

interface WorkerStatus {
  available: boolean
  version: string | null
  running: boolean
  pid: number | null
  paired: boolean
  lastError: string | null
}

const props = defineProps<{
  workspaceId: string
  devices: BrowserDevice[]
  accounts: PlatformAccount[]
  worker: WorkerStatus | null
}>()
const emit = defineEmits<{
  changed: []
  workerUpdated: [status: WorkerStatus | null]
  notice: [message: string]
}>()

const busy = ref(false)
const error = ref<string | null>(null)
const pairName = ref('办公室电脑')
const pairing = ref<PairingCodeResult | null>(null)
const showPairing = ref(false)
const selectedDeviceId = ref('')
const platform = ref<'WECHAT' | 'XIAOHONGSHU' | 'DOUYIN'>('WECHAT')
const profileKey = ref('wechat-p0')
const accountName = ref('我的公众号')
const platformLabel: Record<string, string> = { WECHAT: '公众号', XIAOHONGSHU: '小红书', DOUYIN: '抖音' }
const deviceStatusLabel: Record<string, string> = { PENDING: '待配对', ACTIVE: '已激活', REVOKED: '已撤销' }
const accountStatusLabel: Record<string, string> = { UNKNOWN: '未验证', READY: '正常', AUTH_REQUIRED: '需登录', LAYOUT_CHANGED: '需更新适配', DISABLED: '已停用' }
const profileDefaults: Record<string, string> = { WECHAT: 'wechat-p0', XIAOHONGSHU: 'xiaohongshu-main', DOUYIN: 'douyin-main' }

const activeDevices = computed(() => props.devices.filter((row) => row.status === 'ACTIVE'))
const enabledAccounts = computed(() => props.accounts.filter((row) => row.status !== 'DISABLED'))
const visibleDevices = computed(() => props.devices.filter((row) => row.status !== 'REVOKED'))
const duplicateBinding = computed(() => props.accounts.find((row) => row.device_id === selectedDeviceId.value && row.platform === platform.value && row.profile_key === profileKey.value.trim()) ?? null)
const selectedDeviceIsActive = computed(() => activeDevices.value.some((row) => row.id === selectedDeviceId.value))
watch(activeDevices, (rows) => { if (!rows.length) showPairing.value = true }, { immediate: true })
const workerTone = computed(() => {
  if (!props.worker) return ''
  if (!props.worker.available) return 'chip--warn'
  return props.worker.running ? 'chip--ok' : 'chip--warn'
})
const workerText = computed(() => {
  if (!props.worker) return '浏览器模式'
  if (!props.worker.available) return 'Worker 未构建'
  if (!props.worker.paired) return '等待配对'
  return props.worker.running ? 'Worker 在线' : 'Worker 已停止'
})

watch(
  () => props.devices,
  (rows) => {
    if (!selectedDeviceId.value || !rows.some((row) => row.id === selectedDeviceId.value && row.status === 'ACTIVE')) {
      selectedDeviceId.value = rows.find((row) => row.status === 'ACTIVE')?.id ?? ''
    }
  },
  { immediate: true },
)
watch(platform, (next, previous) => {
  if (profileKey.value === profileDefaults[previous]) profileKey.value = profileDefaults[next] ?? ''
  if (!accountName.value || accountName.value.startsWith('我的')) accountName.value = `我的${platformLabel[next]}`
})

function accountDevice(account: PlatformAccount) {
  return props.devices.find((device) => device.id === account.device_id) ?? null
}

function accountStatusText(account: PlatformAccount): string {
  if (account.status === 'DISABLED') return '已停用'
  const device = accountDevice(account)
  if (!device || device.status !== 'ACTIVE') return '设备已撤销'
  return accountStatusLabel[account.status] || account.status
}

function accountTone(account: PlatformAccount): string {
  if (account.status === 'DISABLED' || accountDevice(account)?.status !== 'ACTIVE') return 'chip--bad'
  if (account.status === 'READY') return 'chip--ok'
  if (account.status === 'AUTH_REQUIRED') return 'chip--warn'
  return ''
}

function runAction(action: () => Promise<void>) {
  busy.value = true
  error.value = null
  void action()
    .catch((cause) => {
      error.value = errorMessage(cause)
    })
    .finally(() => {
      busy.value = false
    })
}

async function refreshWorker() {
  const bridge = window.xing?.browserWorker
  if (!bridge) {
    emit('workerUpdated', null)
    return
  }
  try {
    emit('workerUpdated', (await bridge.status()) as WorkerStatus)
  } catch {
    emit('workerUpdated', null)
  }
}

function createPairing() {
  runAction(async () => {
    const bridge = window.xing?.browserWorker
    const identity = bridge ? await bridge.identity().catch(() => null) : null
    const result = await createPairingCode(
      props.workspaceId,
      pairName.value,
      identity?.installationId,
    )
    pairing.value = result
    if (bridge) {
      const paired = (await bridge.pair({ code: result.code, deviceName: pairName.value })) as {
        deviceId?: string
      }
      if (paired?.deviceId) selectedDeviceId.value = paired.deviceId
      await bridge.start()
      pairing.value = null
      showPairing.value = false
      await refreshWorker()
      emit('notice', '配对已完成，本机设备已激活，无需再次输入配对码')
      emit('changed')
    } else {
      emit('notice', '配对码已生成，请在桌面端完成配对')
    }
  })
}

function startWorker() {
  runAction(async () => {
    const bridge = window.xing?.browserWorker
    if (!bridge) return
    emit('workerUpdated', (await bridge.start()) as WorkerStatus)
  })
}

function stopWorker() {
  runAction(async () => {
    const bridge = window.xing?.browserWorker
    if (!bridge) return
    emit('workerUpdated', (await bridge.stop()) as WorkerStatus)
  })
}

function revokeDevice(device: BrowserDevice) {
  runAction(async () => {
    await revokeBrowserDevice(props.workspaceId, device.id)
    await refreshWorker()
    emit('notice', `已撤销设备：${device.name}`)
    emit('changed')
  })
}

function bindAccount() {
  if (duplicateBinding.value) {
    error.value = `这个 Profile 已经绑定为「${duplicateBinding.value.display_name}」，无需重复绑定`
    return
  }
  const deviceId =
    activeDevices.value.find((row) => row.id === selectedDeviceId.value)?.id ??
    activeDevices.value[0]?.id
  if (!deviceId) {
    error.value = '当前没有已激活设备，请先等待配对完成并刷新'
    return
  }
  runAction(async () => {
    const row = await createPlatformAccount(props.workspaceId, {
      device_id: deviceId,
      platform: platform.value,
      profile_key: profileKey.value.trim(),
      display_name: accountName.value.trim(),
    })
    emit('notice', `已绑定 ${platformLabel[platform.value]} Profile：${row.display_name}`)
    emit('changed')
  })
}

async function copyPairing() {
  if (pairing.value) await navigator.clipboard?.writeText(pairing.value.code)
}
</script>

<template>
  <aside class="setup">
    <section class="setup__hero">
      <div class="setup__heading">
        <div class="setup__icon"><Bot :size="19" /></div>
        <div>
          <span class="eyebrow">Local Worker</span>
          <h2>本机执行设备</h2>
        </div>
      </div>
      <span class="chip" :class="workerTone">
        <i class="dot" />{{ workerText }}
      </span>
      <p class="setup__copy">
        Chrome Profile 与登录态只保存在本机。XING 只下发任务与内容，不接收 Cookie 或密码。
      </p>
      <div class="setup__actions">
        <button
          v-if="worker?.paired && !worker.running"
          class="btn btn--primary btn--sm"
          :disabled="busy"
          @click="startWorker"
        >
          <Play :size="13" />启动 Worker
        </button>
        <button v-if="worker?.running" class="btn btn--sm" :disabled="busy" @click="stopWorker">
          <Square :size="12" />停止
        </button>
        <button class="btn btn--ghost btn--sm" :disabled="busy" @click="refreshWorker">
          <RefreshCw :size="12" />刷新状态
        </button>
      </div>
      <div v-if="worker?.lastError" class="setup__error">{{ worker.lastError }}</div>
    </section>

    <section class="setup__section">
      <div class="setup__section-head">
        <div>
          <span class="eyebrow">Pairing</span>
          <h3>添加本机</h3>
        </div>
        <KeyRound :size="16" class="muted" />
      </div>
      <div v-if="activeDevices.length && !showPairing" class="setup__paired-note">
        <span>当前工作区已有 {{ activeDevices.length }} 台已激活设备</span>
        <button class="btn btn--ghost btn--sm" @click="showPairing = true">添加其他设备</button>
      </div>
      <div v-else class="setup__pair-form">
        <input v-model="pairName" class="input" placeholder="例如：办公室 Mac / 家中 Windows" />
        <button class="btn btn--primary btn--sm" :disabled="busy" @click="createPairing">
          <Link2 :size="13" />生成配对码
        </button>
      </div>
      <div v-if="pairing" class="setup__pair-code">
        <div>
          <span class="muted">10 分钟内有效，仅可兑换一次</span>
          <strong class="mono">{{ pairing.code }}</strong>
        </div>
        <button class="btn btn--sm" @click="copyPairing">复制</button>
      </div>
      <div v-if="visibleDevices.length" class="setup__devices">
        <div v-for="device in visibleDevices" :key="device.id" class="setup__device">
          <div class="setup__device-main">
            <strong>{{ device.name }}</strong>
            <span class="mono muted">{{ device.agent_version || '未上报版本' }} · {{ device.os || '—' }} · {{ device.token_prefix || '—' }}</span>
          </div>
          <span class="chip" :class="device.status === 'ACTIVE' ? 'chip--ok' : ''">{{ deviceStatusLabel[device.status] || device.status }}</span>
          <button
            v-if="device.status === 'ACTIVE'"
            class="icon-btn"
            title="撤销设备"
            :disabled="busy"
            @click="revokeDevice(device)"
          >
            <ShieldOff :size="14" />
          </button>
        </div>
      </div>
      <div v-else class="setup__empty">还没有配对设备。</div>
    </section>

    <section class="setup__section">
      <div class="setup__section-head">
        <div>
          <span class="eyebrow">Profiles</span>
          <h3>平台账号</h3>
        </div>
        <span class="muted">{{ enabledAccounts.length }} 个可用</span>
      </div>
      <div v-if="enabledAccounts.length" class="setup__accounts">
        <div v-for="account in enabledAccounts" :key="account.id" class="setup__account">
          <div>
            <strong>{{ account.display_name }}</strong>
            <span class="mono muted">{{ platformLabel[account.platform] }} · {{ account.profile_key }} · {{ accountDevice(account)?.name || '未知设备' }}</span>
          </div>
          <span class="chip" :class="accountTone(account)">
            {{ accountStatusText(account) }}
          </span>
        </div>
      </div>
      <div v-else class="setup__empty">还没有可用平台账号。</div>
      <div v-if="activeDevices.length" class="setup__bind">
        <select v-model="selectedDeviceId" class="input">
          <option v-for="device in activeDevices" :key="device.id" :value="device.id">{{ device.name }}</option>
        </select>
        <select v-model="platform" class="input">
          <option value="WECHAT">公众号</option>
          <option value="XIAOHONGSHU">小红书</option>
          <option value="DOUYIN">抖音</option>
        </select>
        <input v-model="profileKey" class="input mono" placeholder="profile key" />
        <input v-model="accountName" class="input" placeholder="账号显示名" />
        <button
          class="btn btn--sm"
          :disabled="busy || !selectedDeviceIsActive || Boolean(duplicateBinding) || !profileKey.trim() || !accountName.trim()"
          @click="bindAccount"
        >
          {{ duplicateBinding ? '该 Profile 已绑定' : '绑定 Profile' }}
        </button>
      </div>
      <p v-if="duplicateBinding" class="setup__duplicate">
        已绑定为「{{ duplicateBinding.display_name }}」，可以直接在发布任务里选择，无需重复绑定。
      </p>
    </section>

    <div v-if="error" class="setup__error">{{ error }}</div>
  </aside>
</template>

<style scoped>
.setup { display: grid; gap: 12px; align-content: start; }
.setup__hero, .setup__section { padding: 18px; border: 1px solid var(--line); border-radius: var(--r-lg); background: var(--surface); box-shadow: var(--shadow-1); }
.setup__hero { background: linear-gradient(145deg, var(--surface), var(--surface-2)); }
.setup__heading { display: flex; align-items: center; gap: 10px; }
.setup__heading h2 { margin-top: 2px; font-family: var(--font-display); font-size: var(--text-lg); }
.setup__icon { width: 38px; height: 38px; display: grid; place-items: center; border-radius: 12px; color: var(--accent-ink); background: var(--accent); }
.setup__copy { margin: 12px 0; color: var(--muted); font-size: var(--text-xs); line-height: 1.65; }
.setup__actions { display: flex; gap: 8px; flex-wrap: wrap; }
.setup__error { margin-top: 10px; padding: 8px 10px; border-radius: var(--r-sm); color: var(--bad); background: var(--bad-soft); font-size: var(--text-xs); }
.setup__section-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 12px; }
.setup__section-head h3 { margin-top: 2px; font-family: var(--font-display); font-size: var(--text-md); }
.setup__pair-form, .setup__bind { display: grid; gap: 8px; }
.setup__pair-form { grid-template-columns: minmax(0, 1fr) auto; }
.setup__duplicate { margin: 8px 0 0; padding: 9px 10px; border-radius: var(--r-sm); background: var(--info-soft); color: var(--info); font-size: var(--text-2xs); }
.setup__paired-note { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 10px 11px; border-radius: var(--r-md); background: var(--ok-soft); color: var(--ok); font-size: var(--text-xs); }
.setup__pair-code { display: flex; justify-content: space-between; align-items: center; margin-top: 10px; padding: 12px; border: 1px dashed var(--accent); border-radius: var(--r-md); background: var(--accent-soft); }
.setup__pair-code div { display: grid; gap: 3px; }
.setup__pair-code strong { font-size: var(--text-lg); color: var(--accent); letter-spacing: 0.08em; }
.setup__devices, .setup__accounts { display: grid; gap: 6px; margin-top: 12px; }
.setup__device, .setup__account { display: flex; align-items: center; gap: 8px; padding: 9px 10px; border: 1px solid var(--line); border-radius: var(--r-sm); }
.setup__device-main, .setup__account > div { display: grid; gap: 2px; min-width: 0; flex: 1; }
.setup__device span, .setup__account span { font-size: var(--text-2xs); }
.setup__empty { padding: 14px; border: 1px dashed var(--line-strong); border-radius: var(--r-md); color: var(--muted); font-size: var(--text-xs); text-align: center; }
.icon-btn { width: 28px; height: 28px; display: grid; place-items: center; border-radius: 7px; color: var(--muted); }
.icon-btn:hover { color: var(--bad); background: var(--bad-soft); }
@media (max-width: 920px) { .setup__pair-form { grid-template-columns: 1fr; } }
</style>
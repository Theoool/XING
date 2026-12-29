<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  createPairingCode,
  createPlatformAccount,
  revokeBrowserDevice,
  type BrowserDevice,
  type PairingCodeResult,
  type PlatformAccount,
} from '@/api/publishing'
import { errorMessage } from '@/api/client'
import BaseSelect from '@/components/BaseSelect.vue'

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
/* BaseSelect 只认字符串：platform 保持原来的联合类型，靠这层转换落到下拉上。 */
const PLATFORM_OPTIONS = [
  { value: 'WECHAT', label: '公众号' },
  { value: 'XIAOHONGSHU', label: '小红书' },
  { value: 'DOUYIN', label: '抖音' },
]
const platformSelect = computed({
  get: () => platform.value,
  set: (value: string) => {
    if (value === 'WECHAT' || value === 'XIAOHONGSHU' || value === 'DOUYIN') platform.value = value
  },
})
const deviceOptions = computed(() => activeDevices.value.map((device) => ({ value: device.id, label: device.name })))
const enabledAccounts = computed(() => props.accounts.filter((row) => row.status !== 'DISABLED'))
const visibleDevices = computed(() => props.devices.filter((row) => row.status !== 'REVOKED'))
const duplicateBinding = computed(() => props.accounts.find((row) => row.device_id === selectedDeviceId.value && row.platform === platform.value && row.profile_key === profileKey.value.trim()) ?? null)
const selectedDeviceIsActive = computed(() => activeDevices.value.some((row) => row.id === selectedDeviceId.value))
watch(activeDevices, (rows) => { if (!rows.length) showPairing.value = true }, { immediate: true })
const workerText = computed(() => {
  if (!props.worker) return '浏览器模式'
  if (!props.worker.available) return 'Worker 未构建'
  if (!props.worker.paired) return '等待配对'
  return props.worker.running ? 'Worker 在线' : 'Worker 已停止'
})

const workerSm = computed<'ok' | 'wait' | 'neutral'>(() => {
  if (!props.worker) return 'neutral'
  if (!props.worker.available) return 'wait'
  return props.worker.running ? 'ok' : 'wait'
})
function accountSm(account: PlatformAccount): 'ok' | 'wait' | 'bad' | 'neutral' {
  if (account.status === 'DISABLED' || accountDevice(account)?.status !== 'ACTIVE') return 'bad'
  if (account.status === 'READY') return 'ok'
  if (account.status === 'AUTH_REQUIRED') return 'wait'
  return 'neutral'
}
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
    <div class="sec-head">
      <h2 class="sec-title">平台与设备</h2>
      <span class="sec-meta">{{ activeDevices.length }} 台设备 · {{ enabledAccounts.length }} 个账号</span>
    </div>

    <div class="sheet-block">
      <div class="ledger">
        <div class="ledger-head lg-setup"><span>名称</span><span>状态</span><span /></div>

        <!-- 本机 Worker -->
        <div class="ledger-row lg-setup">
          <div class="row-main">
            <div class="entry-title">本机 Worker</div>
            <div class="entry-sub">Chrome Profile 与登录态只保存在本机；XING 只下发任务与内容，不接收 Cookie 或密码。</div>
          </div>
          <span class="sm" :class="`sm--${workerSm}`"><i />{{ workerText }}</span>
          <div class="row-action">
            <button v-if="worker?.paired && !worker.running" class="btn btn--inline" :disabled="busy" @click="startWorker">启动</button>
            <button v-if="worker?.running" class="btn btn--text btn--sm" :disabled="busy" @click="stopWorker">停止</button>
            <button class="btn btn--text btn--sm" :disabled="busy" @click="refreshWorker">刷新</button>
          </div>
        </div>

        <!-- 已配对设备 -->
        <div v-for="device in visibleDevices" :key="device.id" class="ledger-row lg-setup">
          <div class="row-main">
            <div class="entry-title">{{ device.name }}</div>
            <div class="entry-meta">
              {{ device.agent_version || '未上报版本' }} · {{ device.os || '—' }} · {{ device.token_prefix || '—' }}
            </div>
          </div>
          <span class="sm" :class="`sm--${device.status === 'ACTIVE' ? 'ok' : device.status === 'REVOKED' ? 'neutral' : 'wait'}`">
            <i />{{ deviceStatusLabel[device.status] || device.status }}
          </span>
          <div class="row-action">
            <button v-if="device.status === 'ACTIVE'" class="btn btn--text btn--sm" :disabled="busy" @click="revokeDevice(device)">撤销</button>
          </div>
        </div>

        <!-- 平台账号 -->
        <div v-for="account in enabledAccounts" :key="account.id" class="ledger-row lg-setup">
          <div class="row-main">
            <div class="entry-title">{{ account.display_name }}</div>
            <div class="entry-meta">
              {{ platformLabel[account.platform] }} · {{ account.profile_key }} · {{ accountDevice(account)?.name || '未知设备' }}
            </div>
          </div>
          <span class="sm" :class="`sm--${accountSm(account)}`"><i />{{ accountStatusText(account) }}</span>
          <div class="row-action" />
        </div>
      </div>
    </div>

    <div v-if="worker?.lastError" class="state-fail" role="alert" style="margin-top: var(--s3)">
      <p>{{ worker.lastError }}</p>
    </div>
    <div v-if="error" class="state-fail" role="alert" style="margin-top: var(--s3)">
      <p>{{ error }}</p>
    </div>

    <!-- 配对 -->
    <div class="setup-block">
      <div class="sec-head"><span class="sec-kicker">添加本机</span></div>
      <div v-if="activeDevices.length && !showPairing" class="row gap-3" style="flex-wrap: wrap">
        <span class="mono">当前工作区已有 {{ activeDevices.length }} 台已激活设备</span>
        <button class="btn btn--text btn--sm" @click="showPairing = true">添加其他设备</button>
      </div>
      <div v-else class="row gap-2" style="flex-wrap: wrap">
        <input v-model="pairName" class="input" style="max-width: 240px" placeholder="例如：办公室 Mac / 家中 Windows" />
        <button class="btn btn--secondary btn--sm" :disabled="busy" @click="createPairing">生成配对码</button>
      </div>
      <div v-if="pairing" class="pair-code">
        <div>
          <span class="mono">10 分钟内有效，仅可兑换一次</span>
          <strong class="mono">{{ pairing.code }}</strong>
        </div>
        <button class="btn btn--text btn--sm" @click="copyPairing">复制</button>
      </div>
    </div>

    <!-- 绑定平台账号 -->
    <div v-if="activeDevices.length" class="setup-block">
      <div class="sec-head"><span class="sec-kicker">绑定平台账号</span></div>
      <div class="setup-bind">
        <BaseSelect v-model="selectedDeviceId" :options="deviceOptions" aria-label="执行设备" />
        <BaseSelect v-model="platformSelect" :options="PLATFORM_OPTIONS" aria-label="平台" />
        <input v-model="profileKey" class="input mono" placeholder="profile key" />
        <input v-model="accountName" class="input" placeholder="账号显示名" />
        <button
          class="btn btn--secondary btn--sm"
          :disabled="busy || !selectedDeviceIsActive || Boolean(duplicateBinding) || !profileKey.trim() || !accountName.trim()"
          @click="bindAccount"
        >
          {{ duplicateBinding ? '该 Profile 已绑定' : '绑定 Profile' }}
        </button>
      </div>
      <p v-if="duplicateBinding" class="mono" style="margin-top: var(--s2)">
        已绑定为「{{ duplicateBinding.display_name }}」，可以直接在发布任务里选择，无需重复绑定。
      </p>
    </div>
  </aside>
</template>

<style scoped>
.setup { min-width: 0; }
.lg-setup { grid-template-columns: minmax(0, 1fr) 112px auto; column-gap: var(--s3-5); }
.setup-block { margin-top: var(--s6); }
.setup-block .sec-head { margin-bottom: var(--s2); }
.setup-bind { display: grid; grid-template-columns: 1fr 1fr; gap: var(--s2); }
.setup-bind .btn { justify-self: start; }
.setup-bind input, .setup-bind select { width: 100%; }
.pair-code {
  display: flex; align-items: center; justify-content: space-between; gap: var(--s3);
  margin-top: var(--s2-5); padding: var(--s2-5) var(--s3); border: 1px solid var(--ink); background: var(--sheet-2);
}
.pair-code strong { display: block; margin-top: var(--s-half); font-size: var(--text-title-sm); letter-spacing: 0.12em; color: var(--ink); }
</style>
<script setup lang="ts">
/** 知识库。这一版只做「放进来 + 读出来」，检索（向量 + 全文）是 W5。
 *
 * 三个刻意的取舍：
 *
 * 1. **字节不经过我们的 API**。先要一个预签名 URL，浏览器直接 PUT 给对象存储，
 *    带进度条。走 fetch 就没有进度事件 —— 一个 20MB 的 PDF 在页面上静默 30 秒，
 *    用户会以为坏了，于是再点一次。
 * 2. **上传不是「一个动作」**。presign → PUT → commit 三段，任何一段失败都能
 *    单独重试，而「传到一半"和"传完了但没解析」在界面上是两种状态。
 * 3. **确认是一条单向路**。解析出来的条目默认 `confirmed=false`：AI 读出来的
 *    东西在被认过之前不是事实。界面上不提供「取消确认」，只在后端拒绝它 ——
 *    撤回一条已被引用为事实的知识，应该是删掉，而不是留个「曾经确认过」。
 */
import {
  AlertTriangle,
  ArrowUpRight,
  Check,
  FileText,
  Link2,
  Loader2,
  RefreshCw,
  Trash2,
  UploadCloud,
} from 'lucide-vue-next'
import { computed, onMounted, onUnmounted, ref } from 'vue'

import { knowledgeApi } from '@/api'
import { errorMessage } from '@/api/client'
import type {
  KnowledgeAsset,
  KnowledgeAssetStatus,
  KnowledgeItemBrief,
  KnowledgeItemKind,
} from '@/api/types'
import { ASSET_STATUS_LABEL, ITEM_KIND_HINT, ITEM_KIND_LABEL } from '@/api/types'
import { relativeTime } from '@/lib/format'
import { useToastStore } from '@/stores/toast'
import { useWorkspaceStore } from '@/stores/workspace'

const ws = useWorkspaceStore()
const toast = useToastStore()

interface UploadJob {
  key: string
  name: string
  size: number
  /** 提交后才有：拿到它才能在解析完成后把这一行收掉。 */
  assetId?: string
  /** 0–1。上传阶段是字节比例，提交阶段直接置 1。 */
  progress: number
  phase: 'uploading' | 'committing' | 'done' | 'error'
  message: string
}

const assets = ref<KnowledgeAsset[]>([])
const items = ref<KnowledgeItemBrief[]>([])
const loading = ref(false)
const loadError = ref('')
const dragging = ref(false)
const jobs = ref<UploadJob[]>([])
const urlInput = ref('')
const importing = ref(false)
const kindFilter = ref<KnowledgeItemKind | 'ALL'>('ALL')
const selectedAsset = ref<string | null>(null)
const confirming = ref<string | null>(null)
const deleting = ref<string | null>(null)

let pollTimer: ReturnType<typeof setTimeout> | null = null
const input = ref<HTMLInputElement | null>(null)

const kindCounts = computed(() => {
  const counts = new Map<string, number>()
  for (const item of items.value) counts.set(item.kind, (counts.get(item.kind) ?? 0) + 1)
  return counts
})

const visibleItems = computed(() =>
  kindFilter.value === 'ALL'
    ? items.value
    : items.value.filter((item) => item.kind === kindFilter.value),
)

const pending = computed(() =>
  assets.value.some((a) => a.status === 'PENDING' || a.status === 'PARSING'),
)

const totalChars = computed(() =>
  assets.value.reduce((sum, asset) => sum + asset.char_count, 0),
)

const unconfirmed = computed(() => items.value.filter((item) => !item.confirmed_by_user).length)

async function load(): Promise<void> {
  if (!ws.currentId) return
  loading.value = true
  loadError.value = ''
  try {
    const query = selectedAsset.value ? { assetId: selectedAsset.value } : {}
    const [assetRows, itemRows] = await Promise.all([
      knowledgeApi.assets(ws.currentId),
      knowledgeApi.items(ws.currentId, query),
    ])
    assets.value = assetRows
    items.value = itemRows
    // 解析已经完成的文件不再挂在「本次上传」里：那一栏是动作，不是结果。
    // 失败的保留 —— 它的原因要在材料列表里读，这里只负责别假装一切正常。
    const settled = new Set(
      assetRows.filter((a) => a.status === 'READY').map((a) => a.id),
    )
    jobs.value = jobs.value.filter((job) => !job.assetId || !settled.has(job.assetId))
  } catch (err) {
    loadError.value = errorMessage(err)
  } finally {
    loading.value = false
    schedulePoll()
  }
}

/** 有任务在解析时才轮询。用 setTimeout 递归而不是 setInterval：
 * interval 在慢请求下会叠加，几次之后同时打三个列表请求。 */
function schedulePoll(): void {
  if (pollTimer) clearTimeout(pollTimer)
  if (!pending.value) return
  pollTimer = setTimeout(() => void load(), 2000)
}

function pick(): void {
  input.value?.click()
}

function onPicked(event: Event): void {
  const target = event.target as HTMLInputElement
  if (target.files) void uploadFiles([...target.files])
  target.value = '' // 同一个文件再选一次也要触发 change
}

function onDrop(event: DragEvent): void {
  dragging.value = false
  const dropped = event.dataTransfer?.files
  if (dropped?.length) void uploadFiles([...dropped])
}

const ACCEPT = '.pdf,.docx,.md,.markdown,.txt,.html,.htm'
const MAX_BYTES = 50 * 1024 * 1024

/** 直传对象存储。必须用 XHR：fetch 没有上传进度事件。 */
function putToStorage(
  url: string,
  file: File,
  headers: Record<string, string>,
  onProgress: (ratio: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', url)
    for (const [name, value] of Object.entries(headers)) xhr.setRequestHeader(name, value)
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total)
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve()
      else reject(new Error(`上传失败（${xhr.status}）：签名过期或对象存储不可达`))
    }
    xhr.onerror = () =>
      reject(new Error('上传中断：检查对象存储端口是否可达（默认 localhost:9000）'))
    xhr.send(file)
  })
}

async function uploadFiles(files: File[]): Promise<void> {
  if (!ws.currentId) return

  for (const file of files) {
    const key = `${file.name}:${file.size}:${Date.now()}`
    if (file.size > MAX_BYTES) {
      jobs.value.unshift({
        key,
        name: file.name,
        size: file.size,
        progress: 0,
        phase: 'error',
        message: '超过 50MB 上限',
      })
      continue
    }

    const job: UploadJob = {
      key,
      name: file.name,
      size: file.size,
      progress: 0,
      phase: 'uploading',
      message: '',
    }
    jobs.value.unshift(job)

    try {
      const ticket = await knowledgeApi.presign(ws.currentId, {
        filename: file.name,
        size_bytes: file.size,
        mime: file.type || 'application/octet-stream',
      })
      job.assetId = ticket.asset_id
      await putToStorage(ticket.upload_url, file, ticket.headers, (ratio) => {
        job.progress = ratio
      })

      job.phase = 'committing'
      job.message = '校验中…'
      const result = await knowledgeApi.commit(ws.currentId, ticket.asset_id)
      job.phase = 'done'
      job.progress = 1
      job.message = result.duplicate ? '已存在，复用上次的解析结果' : '已提交，后台解析中'
      if (result.duplicate) toast.push(`${file.name}：这个文件已经在知识库里了`, 'success')
    } catch (err) {
      job.phase = 'error'
      job.message = errorMessage(err)
    }
  }

  await load()
}

async function importUrl(): Promise<void> {
  const url = urlInput.value.trim()
  if (!url || !ws.currentId) return
  importing.value = true
  try {
    const asset = await knowledgeApi.importUrl(ws.currentId, url)
    toast.push(`已抓取「${asset.filename}」，正在解析`, 'success')
    urlInput.value = ''
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    importing.value = false
  }
}

async function confirmItem(item: KnowledgeItemBrief): Promise<void> {
  if (!ws.currentId) return
  confirming.value = item.id
  try {
    await knowledgeApi.updateItem(ws.currentId, item.id, { confirmed: true })
    item.confirmed_by_user = true
    toast.push('已确认：这条现在可以作为事实被引用', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    confirming.value = null
  }
}

async function changeKind(item: KnowledgeItemBrief, event: Event): Promise<void> {
  if (!ws.currentId) return
  const kind = (event.target as HTMLSelectElement).value as KnowledgeItemKind
  try {
    await knowledgeApi.updateItem(ws.currentId, item.id, { kind })
    item.kind = kind
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  }
}

async function removeAsset(asset: KnowledgeAsset): Promise<void> {
  if (!ws.currentId) return
  if (!window.confirm(`删除「${asset.filename}」？它解析出的条目会一起消失。`)) return
  deleting.value = asset.id
  try {
    await knowledgeApi.remove(ws.currentId, asset.id)
    if (selectedAsset.value === asset.id) selectedAsset.value = null
    await load()
    toast.push('已删除', 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    deleting.value = null
  }
}

function toggleAsset(id: string): void {
  selectedAsset.value = selectedAsset.value === id ? null : id
  void load()
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function statusTone(status: KnowledgeAssetStatus): string {
  if (status === 'READY') return 'text-ok'
  if (status === 'FAILED') return 'text-bad'
  return 'text-muted'
}

onMounted(load)
onUnmounted(() => {
  if (pollTimer) clearTimeout(pollTimer)
})
</script>

<template>
  <div class="mx-auto max-w-[1120px] px-8 py-9 lg:px-10">
    <header class="mb-7 flex flex-wrap items-end justify-between gap-4">
      <div>
        <p class="eyebrow">Knowledge · 知识库</p>
        <h1 class="display mt-2 text-[27px]">只有你有的那些东西。</h1>
        <p class="mt-2 max-w-[560px] text-[13px] leading-relaxed text-ink-2">
          上传的材料会被读成条目，但不会自动变成事实 —— 只有你确认过的，才会被当作依据引用。
        </p>
      </div>
      <div class="flex items-center gap-3">
        <div class="num text-right text-[11px] leading-relaxed text-muted">
          <p>{{ assets.length }} 份材料</p>
          <p>{{ totalChars >= 1000 ? `${Math.round(totalChars / 1000)}k 字` : `${totalChars} 字` }}</p>
          <p v-if="unconfirmed">{{ unconfirmed }} 条待确认</p>
        </div>
        <button class="btn-ghost btn-sm" :disabled="loading" @click="load">
          <RefreshCw :size="12" :class="{ 'animate-spin': loading }" /> 刷新
        </button>
      </div>
    </header>

    <div
      class="mb-5 grid gap-4 lg:grid-cols-[1.35fr_1fr]"
    >
      <!-- 上传区 -->
      <section
        class="surface flex cursor-pointer flex-col items-center justify-center gap-2 px-6 py-8 text-center transition"
        :class="dragging ? 'border-accent bg-accent-soft/40' : 'hover:border-[#cfc6b6]'"
        @click="pick"
        @dragover.prevent="dragging = true"
        @dragleave.prevent="dragging = false"
        @drop.prevent="onDrop"
      >
        <UploadCloud :size="22" class="text-muted" />
        <p class="text-[13px] text-ink">把文件拖进来，或点击选择</p>
        <p class="text-[11px] leading-relaxed text-muted">
          PDF / DOCX / Markdown / TXT / HTML，单份不超过 50MB。字节直传对象存储，不经过 API。
        </p>
        <input ref="input" type="file" multiple :accept="ACCEPT" class="hidden" @change="onPicked" />
      </section>

      <!-- 网页导入 -->
      <section class="surface px-5 py-5">
        <div class="mb-2 flex items-center gap-1.5">
          <Link2 :size="13" class="text-muted" />
          <p class="eyebrow">从链接导入</p>
        </div>
        <p class="mb-3 text-[11.5px] leading-relaxed text-muted">
          抓取正文存为材料，与上传的文件走同一条解析链路。内网地址会被拒绝。
        </p>
        <div class="flex gap-2">
          <input
            v-model="urlInput"
            class="field flex-1 text-[12.5px]"
            placeholder="https://…"
            :disabled="importing"
            @keyup.enter="importUrl"
          />
          <button class="btn-ghost btn-sm shrink-0" :disabled="importing || !urlInput" @click="importUrl">
            <Loader2 v-if="importing" :size="12" class="animate-spin" />
            <ArrowUpRight v-else :size="12" />
            抓取
          </button>
        </div>
      </section>
    </div>

    <!-- 本次上传的进度。和「已有材料」分开放：一个是动作，一个是结果。 -->
    <div v-if="jobs.length" class="mb-5 space-y-2">
      <div
        v-for="job in jobs"
        :key="job.key"
        class="surface flex items-center gap-3 px-4 py-2.5 text-[12px]"
      >
        <FileText :size="13" class="shrink-0 text-muted" />
        <span class="min-w-0 flex-1 truncate text-ink">{{ job.name }}</span>
        <span class="num shrink-0 text-[11px] text-muted">{{ formatSize(job.size) }}</span>

        <div v-if="job.phase === 'uploading' || job.phase === 'committing'" class="w-[120px] shrink-0">
          <div class="h-1 overflow-hidden rounded-full bg-line-soft">
            <div
              class="h-full rounded-full bg-accent transition-all"
              :style="{ width: `${Math.round(job.progress * 100)}%` }"
            />
          </div>
        </div>

        <span
          class="shrink-0 text-[11px]"
          :class="
            job.phase === 'error' ? 'text-bad' : job.phase === 'done' ? 'text-ok' : 'text-muted'
          "
        >
          {{ job.phase === 'uploading' ? `${Math.round(job.progress * 100)}%` : job.message }}
        </span>
      </div>
    </div>

    <div v-if="loadError" class="mb-4 rounded-[var(--radius-card)] border border-[#eccbc6] bg-bad-soft px-5 py-4 text-[12.5px] text-bad">
      {{ loadError }}
    </div>

    <div class="grid gap-6 lg:grid-cols-[330px_1fr]">
      <!-- 材料列表 -->
      <aside class="min-w-0">
        <section class="surface overflow-hidden">
          <div class="flex items-center justify-between border-b border-line-soft px-4 py-3">
            <p class="eyebrow">材料</p>
            <span v-if="pending" class="flex items-center gap-1 text-[10.5px] text-muted">
              <Loader2 :size="10" class="animate-spin" /> 解析与建索引中
            </span>
          </div>

          <p v-if="!assets.length && !loading" class="px-4 py-6 text-[11.5px] leading-relaxed text-muted">
            还没有材料。先传一份你最想让人看到的文档 —— 比如你写过的最好的一篇。
          </p>

          <ul v-else class="divide-y divide-[#ece8df]">
            <li
              v-for="asset in assets"
              :key="asset.id"
              class="group px-4 py-3 transition"
              :class="selectedAsset === asset.id ? 'bg-[#f7f4ee]' : 'hover:bg-[#faf8f4]'"
            >
              <div class="flex items-start gap-2">
                <button class="min-w-0 flex-1 text-left" @click="toggleAsset(asset.id)">
                  <p class="truncate text-[12.5px] text-ink">{{ asset.filename }}</p>
                  <p class="mt-1 flex flex-wrap items-center gap-1.5 text-[10.5px] text-muted">
                    <span :class="statusTone(asset.status)">{{ ASSET_STATUS_LABEL[asset.status] }}</span>
                    <span class="text-[#d5cec2]">·</span>
                    <span class="num">{{ formatSize(asset.size_bytes) }}</span>
                    <template v-if="asset.char_count">
                      <span class="text-[#d5cec2]">·</span>
                      <span class="num">{{ asset.char_count }} 字</span>
                    </template>
                  </p>
                </button>
                <button
                  class="shrink-0 rounded p-1 text-muted opacity-0 transition hover:text-bad group-hover:opacity-100"
                  :disabled="deleting === asset.id"
                  title="删除这份材料"
                  @click="removeAsset(asset)"
                >
                  <Trash2 :size="12" />
                </button>
              </div>

              <p v-if="asset.error" class="mt-1.5 flex items-start gap-1 text-[10.5px] leading-relaxed text-bad">
                <AlertTriangle :size="10" class="mt-0.5 shrink-0" /> {{ asset.error }}
              </p>
            </li>
          </ul>
        </section>

        <p class="mt-2 px-1 text-[10.5px] leading-relaxed text-muted">
          同一个文件传两次不会重复解析 —— 服务端按 sha256 认人。
        </p>
      </aside>

      <!-- 条目 -->
      <section class="min-w-0">
        <div class="mb-3 flex flex-wrap items-center gap-1.5">
          <button
            class="rounded-full border px-3 py-1 text-[11.5px] transition"
            :class="
              kindFilter === 'ALL'
                ? 'border-ink bg-ink text-paper-2'
                : 'border-line text-ink-2 hover:border-[#cfc6b6]'
            "
            @click="kindFilter = 'ALL'"
          >
            全部
            <span class="num ml-0.5 opacity-60">{{ items.length }}</span>
          </button>
          <button
            v-for="(label, kind) in ITEM_KIND_LABEL"
            :key="kind"
            class="rounded-full border px-3 py-1 text-[11.5px] transition"
            :class="
              kindFilter === kind
                ? 'border-ink bg-ink text-paper-2'
                : 'border-line text-ink-2 hover:border-[#cfc6b6]'
            "
            :title="ITEM_KIND_HINT[kind]"
            @click="kindFilter = kind"
          >
            {{ label }}
            <span v-if="kindCounts.get(kind)" class="num ml-0.5 opacity-60">{{
              kindCounts.get(kind)
            }}</span>
          </button>
          <button
            v-if="selectedAsset"
            class="ml-auto text-[11px] text-accent hover:underline"
            @click="toggleAsset(selectedAsset)"
          >
            只看这份材料 · 取消
          </button>
        </div>

        <div
          v-if="!visibleItems.length"
          class="surface px-5 py-10 text-center text-[12px] leading-relaxed text-muted"
        >
          <p v-if="pending">解析完成后，条目会出现在这里。</p>
          <p v-else-if="assets.length">这些材料还没有解析出条目，或者被筛选条件挡住了。</p>
          <p v-else>先上传一份材料。</p>
        </div>

        <ul v-else class="space-y-2.5">
          <li v-for="item in visibleItems" :key="item.id" class="surface px-5 py-4">
            <div class="flex items-start gap-3">
              <div class="min-w-0 flex-1">
                <div class="mb-1 flex flex-wrap items-center gap-2">
                  <span
                    class="rounded-full border px-2 py-0.5 text-[10px]"
                    :class="
                      item.confirmed_by_user
                        ? 'border-[#c9dcc9] bg-ok-soft text-ok'
                        : 'border-line text-muted'
                    "
                  >
                    {{ item.confirmed_by_user ? '已确认' : '待确认' }}
                  </span>
                  <select
                    class="rounded border border-line bg-transparent px-1.5 py-0.5 text-[10.5px] text-ink-2"
                    :value="item.kind"
                    @change="changeKind(item, $event)"
                  >
                    <option v-for="(label, kind) in ITEM_KIND_LABEL" :key="kind" :value="kind">
                      {{ label }}
                    </option>
                  </select>
                  <span class="num text-[10.5px] text-muted">{{ item.char_count }} 字</span>
                  <span class="text-[10.5px] text-muted">{{ relativeTime(item.created_at) }}</span>
                </div>

                <p v-if="item.title" class="font-serif text-[14.5px] text-ink">{{ item.title }}</p>
                <p class="mt-1 text-[12px] leading-relaxed text-ink-2">{{ item.excerpt }}</p>
              </div>

              <button
                v-if="!item.confirmed_by_user"
                class="btn-ghost btn-sm shrink-0"
                :disabled="confirming === item.id"
                @click="confirmItem(item)"
              >
                <Loader2 v-if="confirming === item.id" :size="11" class="animate-spin" />
                <Check v-else :size="11" />
                确认
              </button>
            </div>
          </li>
        </ul>

        <p class="mt-3 px-1 text-[10.5px] leading-relaxed text-muted">
          「确认」是把 AI 读出来的东西升成事实的唯一路径。确认不可撤回 ——
          如果这条是错的，删掉它。
        </p>
      </section>
    </div>
  </div>
</template>

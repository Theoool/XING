import { computed, ref, watch } from 'vue'

import { cancelTask, fetchTasks } from '@/api'
import type { Task } from '@/api/types'
import { useAppStore } from '@/stores/app'

/** 排字房：全站唯一的异步任务真相。
 *  侧栏底部状态、顶条、任务浮纸与设置里的「任务记录」共用同一份数据。 */
const tasks = ref<Task[]>([])
const loading = ref(false)
const loaded = ref(false)
let timer: ReturnType<typeof setInterval> | null = null
let inflight = false
let pollingWs = ''
let watchBound = false
let visibilityBound = false

const RUNNING = ['PENDING', 'READY', 'RUNNING', 'RETRYING', 'WAITING']

function poll(wsId: string) {
  if (!wsId || inflight) return
  inflight = true
  fetchTasks(wsId)
    .then((list) => {
      // 工作区已经切换时丢弃旧响应，避免顶条闪回上一个工作区的任务数。
      if (wsId === pollingWs) tasks.value = list
      loaded.value = true
    })
    .catch(() => undefined)
    .finally(() => {
      inflight = false
      loading.value = false
    })
}

function ensurePolling(wsId: string) {
  if (!wsId) return
  if (timer && pollingWs === wsId) return
  if (timer) clearInterval(timer)
  pollingWs = wsId
  loading.value = true
  poll(wsId)
  timer = setInterval(() => {
    // 桌面端窗口最小化 / 被遮挡时不打空轮询。
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
    poll(pollingWs)
  }, 12_000)
  if (!visibilityBound && typeof document !== 'undefined') {
    visibilityBound = true
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'visible' && pollingWs) poll(pollingWs)
    })
  }
}

export function useTaskCenter() {
  const app = useAppStore()

  if (!watchBound) {
    watchBound = true
    watch(
      () => app.currentWorkspaceId,
      (id) => {
        if (id) ensurePolling(id)
      },
      { immediate: true },
    )
  }

  const running = computed(() => tasks.value.filter((t) => RUNNING.includes(t.status)))
  const failed = computed(() => tasks.value.filter((t) => t.status === 'FAILED'))
  const done = computed(() => tasks.value.filter((t) => t.status === 'SUCCEEDED'))
  const activeCount = computed(() => running.value.length)
  const hasWork = computed(() => running.value.length + failed.value.length + done.value.length > 0)

  function refresh() {
    poll(app.currentWorkspaceId)
  }

  async function stop(task: Task) {
    await cancelTask(app.currentWorkspaceId, task.id).catch((err) => {
      app.toast(err instanceof Error ? err.message : '没能停止任务', 'bad')
    })
    refresh()
  }

  return { tasks, loading, loaded, running, failed, done, activeCount, hasWork, refresh, stop }
}

/** 任务类型 → 中文动作词（浮纸标题里用）。 */
export function taskTypeLabel(type: string): string {
  const map: Record<string, string> = {
    research: '调研',
    outline: '拟纲',
    draft: '起稿',
    review: '终审检查',
    publish: '发布',
    import: '导入',
    collect: '抓取订阅源',
    illustrate: '配图',
    titles: '标题候选',
  }
  return map[type.toLowerCase()] ?? type
}

export function taskTitle(task: Task): string {
  const input = task.input ?? {}
  const title = (input.title ?? input.topic_title ?? input.name ?? input.filename ?? input.url ?? '') as string
  return title ? `${taskTypeLabel(task.task_type)} · ${title}` : `${taskTypeLabel(task.task_type)}任务`
}

export function taskStage(task: Task): string {
  if (task.status === 'FAILED') return task.error?.message ?? '失败'
  if (task.status === 'SUCCEEDED') return '已完成'
  if (task.status === 'CANCELLED') return '已停止 · 已生成的部分保留'
  const stage = (task.output?.stage ?? task.output?.phase ?? '') as string
  if (stage) return stage
  if (task.status === 'PENDING' || task.status === 'READY') return '排队中'
  if (task.status === 'WAITING') return '等待你确认'
  if (task.status === 'RETRYING') return '重试中'
  return '进行中'
}

export function taskElapsed(task: Task): string {
  const start = Date.parse(task.started_at ?? task.created_at)
  const end = task.completed_at ? Date.parse(task.completed_at) : Date.now()
  if (Number.isNaN(start)) return ''
  const sec = Math.max(0, Math.round((end - start) / 1000))
  if (sec < 60) return `${sec}s`
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

export function taskProgress(task: Task): number {
  if (task.status === 'SUCCEEDED' || task.status === 'FAILED') return 100
  const p = task.output?.progress
  if (typeof p === 'number') return Math.max(4, Math.min(100, Math.round(p * 100)))
  if (task.status === 'RUNNING') return 55
  if (task.status === 'WAITING') return 70
  return 12
}

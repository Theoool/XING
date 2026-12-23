import { onBeforeUnmount, onMounted, ref } from 'vue'

export interface WorkerStatus {
  available: boolean
  version: string | null
  running: boolean
  pid: number | null
  paired: boolean
  lastError: string | null
}

interface UseBrowserWorkerOptions {
  onJobEvent?: () => void
}

export function useBrowserWorker(options: UseBrowserWorkerOptions = {}) {
  const worker = ref<WorkerStatus | null>(null)
  let unsubscribe: (() => void) | null = null

  async function refresh() {
    const bridge = window.xing?.browserWorker
    if (!bridge) {
      worker.value = null
      return
    }
    try {
      worker.value = (await bridge.status()) as WorkerStatus
    } catch {
      worker.value = null
    }
  }

  async function startIfNeeded() {
    if (window.xing?.browserWorker && !worker.value?.running && worker.value?.paired) {
      worker.value = (await window.xing.browserWorker.start()) as WorkerStatus
    }
  }

  onMounted(() => {
    unsubscribe = window.xing?.browserWorker?.onEvent((payload) => {
      if (payload.type === 'status' && payload.status && typeof payload.status === 'object') {
        worker.value = payload.status as WorkerStatus
        return
      }
      if (payload.type === 'event') {
        const event = payload.event as Record<string, unknown> | undefined
        if (event && String(event.event).startsWith('job.')) options.onJobEvent?.()
      }
    }) ?? null
    void refresh()
  })

  onBeforeUnmount(() => {
    unsubscribe?.()
  })

  return { worker, refresh, startIfNeeded }
}

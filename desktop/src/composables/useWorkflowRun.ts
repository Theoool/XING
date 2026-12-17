import { onBeforeUnmount, ref, watch, type Ref } from 'vue'

import { isDemo } from '@/api'
import { errorMessage } from '@/api/client'
import {
  fetchWorkflow,
  fetchWorkflowStep,
  performWorkflowAction,
  subscribeWorkflowEvents,
  type WorkflowActionOut,
  type WorkflowActionRequest,
  type WorkflowSnapshot,
  type WorkflowStepDetail,
} from '@/api/workflows'

export type WorkflowConnectionState = 'idle' | 'live' | 'reconnecting' | 'polling' | 'offline'

const TERMINAL = new Set<WorkflowSnapshot['status']>(['DONE', 'FAILED', 'CANCELLED', 'REJECTED'])

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms))
}

/** 一条工作流在前端的唯一状态层：加载、SSE、断线重连、轮询降级与动作提交。 */
export function useWorkflowRun(
  workspaceId: Ref<string>,
  workflowRef: Ref<string>,
) {
  const snapshot = ref<WorkflowSnapshot | null>(null)
  const loading = ref(false)
  const error = ref<string | null>(null)
  const connectionState = ref<WorkflowConnectionState>('idle')
  const acting = ref<string | null>(null)
  const stepDetail = ref<WorkflowStepDetail | null>(null)
  const stepLoading = ref(false)
  const stepError = ref<string | null>(null)

  let disposed = false
  let generation = 0
  let failures = 0
  let streamAbort: AbortController | null = null
  let pollTimer: number | undefined

  const isTerminal = (value: WorkflowSnapshot | null) => !!value && TERMINAL.has(value.status)

  function stopTransports() {
    streamAbort?.abort()
    streamAbort = null
    if (pollTimer !== undefined) {
      window.clearInterval(pollTimer)
      pollTimer = undefined
    }
  }

  function applySnapshot(next: WorkflowSnapshot) {
    snapshot.value = next
    error.value = null
    if (isTerminal(next)) stopTransports()
  }

  async function load() {
    if (!workspaceId.value || !workflowRef.value) return
    if (!snapshot.value) loading.value = true
    error.value = null
    try {
      const next = await fetchWorkflow(workspaceId.value, workflowRef.value)
      applySnapshot(next)
    } catch (cause) {
      error.value = errorMessage(cause)
    } finally {
      loading.value = false
    }
  }

  async function fetchStepDetail(stepKey: string): Promise<WorkflowStepDetail> {
    return fetchWorkflowStep(workspaceId.value, workflowRef.value, stepKey)
  }

  async function loadStep(stepKey: string) {
    if (!stepKey || !workflowRef.value) return
    stepLoading.value = true
    stepError.value = null
    try {
      stepDetail.value = await fetchStepDetail(stepKey)
    } catch (cause) {
      stepError.value = errorMessage(cause)
      stepDetail.value = null
    } finally {
      stepLoading.value = false
    }
  }

  async function act(payload: WorkflowActionRequest): Promise<WorkflowActionOut> {
    acting.value = payload.action
    error.value = null
    try {
      const result = await performWorkflowAction(workspaceId.value, workflowRef.value, payload)
      applySnapshot(result.snapshot)
      const openKey = stepDetail.value?.step.key
      if (openKey) void loadStep(openKey)
      return result
    } catch (cause) {
      error.value = errorMessage(cause)
      throw cause
    } finally {
      acting.value = null
    }
  }

  function startPolling() {
    if (pollTimer !== undefined) return
    connectionState.value = 'polling'
    pollTimer = window.setInterval(() => {
      if (disposed || isTerminal(snapshot.value)) return
      void load()
    }, 5000)
  }

  async function connectLoop(gen: number) {
    while (!disposed && gen === generation && !isTerminal(snapshot.value)) {
      const controller = new AbortController()
      streamAbort = controller
      connectionState.value = failures === 0 ? 'live' : 'reconnecting'
      try {
        await subscribeWorkflowEvents(
          workspaceId.value,
          workflowRef.value,
          {
            onSnapshot: (next) => {
              failures = 0
              connectionState.value = 'live'
              applySnapshot(next)
            },
            onUpdate: (next) => {
              failures = 0
              connectionState.value = 'live'
              applySnapshot(next)
            },
            onDone: (next) => {
              failures = 0
              connectionState.value = 'live'
              applySnapshot(next)
            },
            onHeartbeat: () => {
              if (!isTerminal(snapshot.value)) connectionState.value = 'live'
            },
            onError: () => {
              connectionState.value = 'offline'
            },
          },
          controller.signal,
        )
        if (disposed || gen !== generation || isTerminal(snapshot.value)) break
        failures += 1
      } catch {
        if (disposed || gen !== generation || isTerminal(snapshot.value)) break
        failures += 1
      }
      if (failures >= 3) {
        startPolling()
        return
      }
      connectionState.value = 'reconnecting'
      await sleep(Math.min(8000, 1000 * 2 ** Math.min(failures - 1, 3)))
    }
  }

  function begin() {
    generation += 1
    const gen = generation
    disposed = false
    failures = 0
    stopTransports()
    snapshot.value = null
    stepDetail.value = null
    stepError.value = null
    error.value = null
    connectionState.value = 'idle'
    if (!workspaceId.value || !workflowRef.value) return
    void (async () => {
      await load()
      if (disposed || gen !== generation || isTerminal(snapshot.value)) return
      if (isDemo.value) {
        connectionState.value = 'idle'
        return
      }
      void connectLoop(gen)
    })()
  }

  watch([workspaceId, workflowRef], begin, { immediate: true })

  onBeforeUnmount(() => {
    disposed = true
    generation += 1
    stopTransports()
  })

  return {
    snapshot,
    loading,
    error,
    connectionState,
    acting,
    stepDetail,
    stepLoading,
    stepError,
    refresh: load,
    loadStep,
    fetchStepDetail,
    act,
  }
}

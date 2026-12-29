import { fetchEventSource } from '@microsoft/fetch-event-source'

import { http } from './client'
import { isDemo, withDemo, ws } from './index'

export type WorkflowStepStatus =
  | 'PENDING'
  | 'WAITING'
  | 'RUNNING'
  | 'RETRYING'
  | 'DONE'
  | 'FAILED'
  | 'CANCELLED'
  | 'SKIPPED'

export type WorkflowStatus =
  | 'RUNNING'
  | 'WAITING_HUMAN'
  | 'DONE'
  | 'FAILED'
  | 'CANCELLED'
  | 'REJECTED'

export type WorkflowKind = 'DISCOVERY' | 'PRODUCTION' | 'LEGACY_TOPIC'

export type WorkflowActionId =
  | 'select_topic'
  | 'reject_topic'
  | 'approve'
  | 'request_revision'
  | 'retry_stage'
  | 'cancel'
  | 'restart'

export interface WorkflowStep {
  key: string
  label: string
  status: WorkflowStepStatus
  summary: string
  task_id: string | null
  started_at: string | null
  completed_at: string | null
  duration_ms: number | null
  cost: number | null
  retryable: boolean
  inspectable: boolean
  attempt: number | null
  error: { code?: string; message?: string } | Record<string, unknown> | null
}

export interface WorkflowCandidate {
  id: string
  title: string
  status: string
  angle: string | null
  audience: string | null
  thesis: string | null
  verdict: string | null
  reason: string | null
  trend_score: number | null
  relevance_score: number | null
  potential_score: number | null
  recommended: boolean
  stance_count: number
  evidence_count: number
  can_select: boolean
  blocked_reason: string | null
  blocked_detail: string | null
  gaps: string[]
}

export interface WorkflowAction {
  id: WorkflowActionId
  label: string
  kind: 'primary' | 'secondary' | 'danger'
  requires_input: string[]
}

export interface WorkflowGate {
  type: 'TOPIC_SELECTION' | 'HUMAN_REVIEW' | 'ATTENTION_REQUIRED'
  title: string
  description: string
  blocking_reason: string | null
  actions: WorkflowAction[]
}

export interface WorkflowProgress {
  done: number
  total: number
  percent: number
}

export interface WorkflowArtifacts {
  candidates: WorkflowCandidate[]
  topic_id: string | null
  content_id: string | null
  editorial_run_id: string | null
  next_workflow_id: string | null
  content_type?: string | null
}

export interface WorkflowSnapshot {
  workflow_id: string
  kind: WorkflowKind
  title: string
  status: WorkflowStatus
  phase: string
  summary: string
  progress: WorkflowProgress
  steps: WorkflowStep[]
  gate: WorkflowGate | null
  allowed_actions: WorkflowAction[]
  artifacts: WorkflowArtifacts
  cost_total: number | null
  started_at: string
  updated_at: string
}

export interface WorkflowStepDetail {
  workflow_id: string
  step: WorkflowStep
  summary: string
  result: Record<string, unknown>
  checks: Record<string, unknown>
  context: Record<string, unknown> | null
  trace: Record<string, unknown> | null
  decision: Record<string, unknown> | null
  approval: Record<string, unknown> | null
}

export interface WorkflowActionOut {
  workflow_id: string
  snapshot: WorkflowSnapshot
  redirect_workflow_id: string | null
  message: string | null
}

export interface WorkflowActionRequest {
  action: WorkflowActionId
  topic_id?: string
  rationale?: string
  comment?: string
  reason?: string
  step?: string
  max_chars?: number | null
  content_type?: string
}

export type WorkflowCreatePayload =
  | { seed_type: 'direction'; direction: string; count?: number }
  | { seed_type: 'event'; event_id: string; count?: number }

const now = () => new Date().toISOString()

function demoSeedSnapshot(workflowId: string, direction = 'AI 审批该如何落地'): WorkflowSnapshot {
  const stamp = now()
  const candidates: WorkflowCandidate[] = [
    {
      id: 'topic-demo-1',
      title: 'AI 采用率低，真正缺的是可撤销性',
      status: 'RECOMMENDED',
      angle: '从信任成本而不是准确率切入',
      audience: '要给 AI 审批签字的合规负责人',
      thesis: '缺的不是准确率，而是可撤销性。',
      verdict: 'GROUNDED',
      reason: '立场池里有支持、反对与亲历者三方声音',
      trend_score: 0.78,
      relevance_score: 0.9,
      potential_score: 0.86,
      recommended: true,
      stance_count: 5,
      evidence_count: 4,
      can_select: true,
      blocked_reason: null,
      blocked_detail: null,
      gaps: [],
    },
    {
      id: 'topic-demo-2',
      title: '团队不是不会用 AI，是没人敢为结果负责',
      status: 'CANDIDATE',
      angle: '从审批责任链切入',
      audience: '业务负责人',
      thesis: '工具越强，签字的人越少。',
      verdict: 'WEAK',
      reason: '受众描述偏宽',
      trend_score: 0.66,
      relevance_score: 0.82,
      potential_score: 0.8,
      recommended: false,
      stance_count: 3,
      evidence_count: 3,
      can_select: true,
      blocked_reason: null,
      blocked_detail: null,
      gaps: ['evidence'],
    },
  ]
  return {
    workflow_id: workflowId,
    kind: 'DISCOVERY',
    title: direction,
    status: 'WAITING_HUMAN',
    phase: 'AWAITING_SELECTION',
    summary: '已完成检测与评分，2 个候选可选',
    progress: { done: 3, total: 4, percent: 75 },
    steps: [
      { key: 'expand', label: '展开候选', status: 'DONE', summary: '搜到 9 篇材料，抽出 6 条立场，生成 2 个候选', task_id: 'demo-expand', started_at: stamp, completed_at: stamp, duration_ms: 42000, cost: 0.18, retryable: false, inspectable: true, attempt: null, error: null },
      { key: 'opinion', label: '舆论检测', status: 'DONE', summary: '检测 2 个候选：保留 2 个，拒绝 0 个', task_id: 'demo-opinion', started_at: stamp, completed_at: stamp, duration_ms: 9000, cost: 0.03, retryable: false, inspectable: true, attempt: null, error: null },
      { key: 'score', label: '选题评分', status: 'DONE', summary: '完成 2 个候选评分，推荐 1 个', task_id: 'demo-score', started_at: stamp, completed_at: stamp, duration_ms: 6000, cost: 0.02, retryable: false, inspectable: true, attempt: null, error: null },
      { key: 'select', label: '选定选题', status: 'WAITING', summary: '2 个可选候选，等待选定', task_id: null, started_at: null, completed_at: null, duration_ms: null, cost: null, retryable: false, inspectable: false, attempt: null, error: null },
    ],
    gate: {
      type: 'TOPIC_SELECTION',
      title: '请选择一个选题',
      description: '候选已经过舆论检测和评分，选定后会进入研究、写作与评审。',
      blocking_reason: null,
      actions: [
        { id: 'select_topic', label: '选定并开始创作', kind: 'primary', requires_input: ['topic_id'] },
        { id: 'reject_topic', label: '放弃候选', kind: 'secondary', requires_input: ['topic_id', 'reason'] },
      ],
    },
    allowed_actions: [
      { id: 'select_topic', label: '选定并开始创作', kind: 'primary', requires_input: ['topic_id'] },
      { id: 'reject_topic', label: '放弃候选', kind: 'secondary', requires_input: ['topic_id', 'reason'] },
    ],
    artifacts: { candidates, topic_id: null, content_id: null, editorial_run_id: null, next_workflow_id: null },
    cost_total: 0.23,
    started_at: stamp,
    updated_at: stamp,
  }
}

function demoWorkSnapshot(workflowId: string, status: WorkflowStatus = 'WAITING_HUMAN'): WorkflowSnapshot {
  const stamp = now()
  const humanWaiting = status === 'WAITING_HUMAN'
  const done = status === 'DONE'
  const steps: WorkflowStep[] = [
    { key: 'expand', label: '展开候选', status: 'DONE', summary: '搜到 9 篇材料，抽出 6 条立场，生成 2 个候选', task_id: 'demo-expand', started_at: stamp, completed_at: stamp, duration_ms: 42000, cost: 0.18, retryable: false, inspectable: true, attempt: null, error: null },
    { key: 'opinion', label: '舆论检测', status: 'DONE', summary: '检测 2 个候选：保留 2 个，拒绝 0 个', task_id: 'demo-opinion', started_at: stamp, completed_at: stamp, duration_ms: 9000, cost: 0.03, retryable: false, inspectable: true, attempt: null, error: null },
    { key: 'score', label: '选题评分', status: 'DONE', summary: '完成 2 个候选评分，推荐 1 个', task_id: 'demo-score', started_at: stamp, completed_at: stamp, duration_ms: 6000, cost: 0.02, retryable: false, inspectable: true, attempt: null, error: null },
    { key: 'select', label: '选定选题', status: 'DONE', summary: '已选定：AI 采用率低，真正缺的是可撤销性', task_id: null, started_at: null, completed_at: null, duration_ms: null, cost: null, retryable: false, inspectable: false, attempt: null, error: null },
    { key: 'research', label: '研究取证', status: 'DONE', summary: '检索 12 篇材料，整理 8 条证据', task_id: 'demo-research', started_at: stamp, completed_at: stamp, duration_ms: 51000, cost: 0.31, retryable: false, inspectable: true, attempt: null, error: null },
    { key: 'draft', label: '写作', status: 'DONE', summary: '初稿完成，共 1860 字', task_id: 'demo-write', started_at: stamp, completed_at: stamp, duration_ms: 38000, cost: 0.26, retryable: false, inspectable: true, attempt: null, error: null },
    { key: 'review', label: '评审', status: 'DONE', summary: '评审通过（88 分）', task_id: 'demo-review', started_at: stamp, completed_at: stamp, duration_ms: 14000, cost: 0.08, retryable: false, inspectable: true, attempt: null, error: null },
    { key: 'human', label: '人工终审', status: done ? 'DONE' : humanWaiting ? 'WAITING' : 'PENDING', summary: done ? '人工终审通过' : '等待你终审', task_id: null, started_at: null, completed_at: null, duration_ms: null, cost: null, retryable: false, inspectable: false, attempt: null, error: null },
  ]
  return {
    workflow_id: workflowId,
    kind: 'PRODUCTION',
    title: 'AI 采用率低，真正缺的是可撤销性',
    status,
    phase: done ? 'done' : humanWaiting ? 'human' : 'draft',
    summary: done ? '已完成：可撤销比准确率更重要' : humanWaiting ? '评审已完成，等待人工终审' : '研究完成，正在写作',
    progress: { done: steps.filter((step) => ['DONE', 'SKIPPED'].includes(step.status)).length, total: steps.length, percent: done ? 100 : humanWaiting ? 88 : 50 },
    steps,
    gate: humanWaiting
      ? {
          type: 'HUMAN_REVIEW',
          title: '等待人工终审',
          description: '评审已通过，请查看稿件并决定通过或驳回修订。',
          blocking_reason: null,
          actions: [
            { id: 'approve', label: '通过终审', kind: 'primary', requires_input: ['comment'] },
            { id: 'request_revision', label: '驳回并修订', kind: 'danger', requires_input: ['comment'] },
            { id: 'cancel', label: '中断工作流', kind: 'secondary', requires_input: ['reason'] },
          ],
        }
      : null,
    allowed_actions: humanWaiting
      ? [
          { id: 'approve', label: '通过终审', kind: 'primary', requires_input: ['comment'] },
          { id: 'request_revision', label: '驳回并修订', kind: 'danger', requires_input: ['comment'] },
          { id: 'cancel', label: '中断工作流', kind: 'secondary', requires_input: ['reason'] },
        ]
      : [],
    artifacts: {
      candidates: [],
      topic_id: 'topic-demo-1',
      content_id: 'content-demo-1',
      editorial_run_id: workflowId.replace('work_', ''),
      next_workflow_id: null,
    },
    cost_total: 0.88,
    started_at: stamp,
    updated_at: stamp,
  }
}

const demoSnapshots = new Map<string, WorkflowSnapshot>()

function demoSnapshotFor(workflowId: string): WorkflowSnapshot {
  const cached = demoSnapshots.get(workflowId)
  if (cached) return cached
  const snap = workflowId.startsWith('work_') ? demoWorkSnapshot(workflowId) : demoSeedSnapshot(workflowId)
  demoSnapshots.set(workflowId, snap)
  return snap
}

function demoTrace(stepKey: string): Record<string, unknown> {
  return {
    task_id: `demo-${stepKey}`,
    task_type: stepKey,
    status: 'SUCCEEDED',
    rounds: [
      {
        round: 1,
        query_count: 2,
        result_count: 6,
        new_count: 5,
        source_mix: { MEDIA: 3, UGC: 2 },
        queries: [
          { seq: 1, layer: 'MEDIA', query: 'AI 审批 落地 难点', target: 'AI 审批', provider: 'stub', options: {}, status: 'OK', latency_ms: 420, result_count: 3, new_count: 3, docs: [] },
          { seq: 2, layer: 'DISCUSSION', query: 'AI 审批 亲历 体验', target: 'AI 审批', provider: 'stub', options: {}, status: 'OK', latency_ms: 380, result_count: 3, new_count: 2, docs: [] },
        ],
      },
    ],
    stances: [],
    steps: [],
    summary: { query_count: 2, doc_count: 6, kept_count: 5, stance_count: 6, source_mix: { MEDIA: 3, UGC: 2 }, ugc_ratio: 0.4 },
  }
}

export async function createWorkflow(
  workspaceId: string,
  payload: WorkflowCreatePayload,
): Promise<WorkflowActionOut> {
  return withDemo(
    () => http.post<WorkflowActionOut>(`${ws(workspaceId)}/workflows`, payload),
    () => {
      const workflowId = `seed_demo-${Date.now()}`
      const snapshot = demoSeedSnapshot(workflowId, payload.seed_type === 'direction' ? payload.direction : '事件选题工作流')
      demoSnapshots.set(workflowId, snapshot)
      return { workflow_id: workflowId, snapshot, redirect_workflow_id: null, message: '已开始展开选题' }
    },
  )
}

export async function fetchWorkflow(workspaceId: string, workflowRef: string): Promise<WorkflowSnapshot> {
  return withDemo(
    () => http.get<WorkflowSnapshot>(`${ws(workspaceId)}/workflows/${encodeURIComponent(workflowRef)}`),
    () => demoSnapshotFor(workflowRef),
  )
}

export async function fetchWorkflowStep(
  workspaceId: string,
  workflowRef: string,
  stepKey: string,
): Promise<WorkflowStepDetail> {
  return withDemo(
    () => http.get<WorkflowStepDetail>(`${ws(workspaceId)}/workflows/${encodeURIComponent(workflowRef)}/steps/${encodeURIComponent(stepKey)}`),
    () => {
      const snapshot = demoSnapshotFor(workflowRef)
      const step = snapshot.steps.find((item) => item.key === stepKey) ?? snapshot.steps[0]
      const isContent = ['draft', 'review', 'human'].includes(stepKey)
      return {
        workflow_id: workflowRef,
        step,
        summary: step.summary,
        result: isContent
          ? {
              content_id: 'content-demo-1',
              title: '可撤销比准确率更重要',
              version_number: 2,
              char_count: 1860,
              body: '用户不是不信任模型，是不信任自己无法挽回。\n\n当一个功能出错可以被撤回，审批人才会愿意签字；当一次错误需要三层会议才能修复，准确率再高也不会被采用。\n\n这不是体验细节，而是组织愿不愿意把决策权交出去的问题。',
            }
          : { output: snapshot.artifacts.candidates },
        checks: {
          grounding: { anchors: 6, bandwidth: 0.11, evidence_count: 8, citation_range_ok: true },
          gate: { name: 'G7', passed: true, summary: '评审通过（88 分）', findings: [] },
        },
        context: { used_tokens: 4820, budget: 7000, dropped: { knowledge: 1 }, profile: true, pillars: ['AI 治理'], knowledge: [{ chunk_id: 'chunk-demo', score: 0.81 }], background: 3 },
        trace: stepKey === 'human' || stepKey === 'select' ? null : demoTrace(stepKey),
        decision: null,
        approval: null,
      }
    },
  )
}

export async function performWorkflowAction(
  workspaceId: string,
  workflowRef: string,
  payload: WorkflowActionRequest,
): Promise<WorkflowActionOut> {
  return withDemo(
    () => http.post<WorkflowActionOut>(`${ws(workspaceId)}/workflows/${encodeURIComponent(workflowRef)}/actions`, payload),
    () => {
      if (payload.action === 'select_topic') {
        const newRef = `work_demo-${Date.now()}`
        const snapshot = demoWorkSnapshot(newRef, 'WAITING_HUMAN')
        snapshot.workflow_id = newRef
        demoSnapshots.set(newRef, snapshot)
        return { workflow_id: newRef, snapshot, redirect_workflow_id: newRef, message: '已选定选题，开始创作' }
      }
      const current = demoSnapshotFor(workflowRef)
      if (payload.action === 'approve') {
        const next = demoWorkSnapshot(workflowRef, 'DONE')
        demoSnapshots.set(workflowRef, next)
        return { workflow_id: workflowRef, snapshot: next, redirect_workflow_id: null, message: '已通过终审' }
      }
      if (payload.action === 'request_revision') {
        const next = demoWorkSnapshot(workflowRef, 'RUNNING')
        next.steps = next.steps.map((step) =>
          step.key === 'review' ? { ...step, status: 'RUNNING', summary: '第 1 轮修订：正在修订稿件' } : step.key === 'human' ? { ...step, status: 'PENDING', summary: '已驳回，等待修订' } : step,
        )
        demoSnapshots.set(workflowRef, next)
        return { workflow_id: workflowRef, snapshot: next, redirect_workflow_id: null, message: '已驳回，进入修订' }
      }
      if (payload.action === 'reject_topic') {
        const next = { ...current, status: 'RUNNING' as WorkflowStatus, gate: null, allowed_actions: [], summary: '候选已放弃' }
        demoSnapshots.set(workflowRef, next)
        return { workflow_id: workflowRef, snapshot: next, redirect_workflow_id: null, message: '已放弃候选' }
      }
      if (payload.action === 'cancel') {
        const next = { ...current, status: 'CANCELLED' as WorkflowStatus, gate: null, allowed_actions: [{ id: 'restart' as WorkflowActionId, label: '重新开始', kind: 'primary' as const, requires_input: [] }], summary: '工作流已中断，可以重新开始' }
        demoSnapshots.set(workflowRef, next)
        return { workflow_id: workflowRef, snapshot: next, redirect_workflow_id: null, message: '工作流已中断' }
      }
      if (payload.action === 'retry_stage') {
        const next = { ...current, status: 'RUNNING' as WorkflowStatus, gate: null, summary: '已重新排入当前步骤' }
        demoSnapshots.set(workflowRef, next)
        return { workflow_id: workflowRef, snapshot: next, redirect_workflow_id: null, message: '已重新排入当前步骤' }
      }
      if (payload.action === 'restart') {
        const newRef = `work_demo-${Date.now()}`
        const next = demoWorkSnapshot(newRef, 'RUNNING')
        demoSnapshots.set(newRef, next)
        return { workflow_id: newRef, snapshot: next, redirect_workflow_id: newRef, message: '已重新开始工作流' }
      }
      return { workflow_id: workflowRef, snapshot: current, redirect_workflow_id: null, message: null }
    },
  )
}

export interface WorkflowEventHandlers {
  onSnapshot?: (snapshot: WorkflowSnapshot) => void
  onUpdate?: (snapshot: WorkflowSnapshot) => void
  onDone?: (snapshot: WorkflowSnapshot) => void
  onHeartbeat?: () => void
  onError?: (message: string) => void
  onClose?: () => void
}

export function subscribeWorkflowEvents(
  workspaceId: string,
  workflowRef: string,
  handlers: WorkflowEventHandlers,
  signal: AbortSignal,
): Promise<void> {
  if (isDemo.value) return Promise.resolve()
  return new Promise<void>((resolve, reject) => {
    let finished = false
    void fetchEventSource(
      `/api/v1/workspaces/${workspaceId}/workflows/${encodeURIComponent(workflowRef)}/events`,
      {
        method: 'GET',
        credentials: 'include',
        headers: { Accept: 'text/event-stream' },
        signal,
        openWhenHidden: true,
        async onopen(response) {
          if (!response.ok) throw new Error(`SSE ${response.status}`)
          if (!(response.headers.get('content-type') ?? '').includes('text/event-stream')) {
            throw new Error('SSE content-type mismatch')
          }
        },
        onmessage(message) {
          if (!message.data) return
          let payload: unknown = message.data
          try {
            payload = JSON.parse(message.data)
          } catch {
            payload = message.data
          }
          if (message.event === 'heartbeat') {
            handlers.onHeartbeat?.()
            return
          }
          if (message.event === 'error') {
            const text =
              typeof payload === 'object' && payload && 'message' in payload
                ? String((payload as { message: unknown }).message)
                : '事件流错误'
            handlers.onError?.(text)
            return
          }
          const snapshot = payload as WorkflowSnapshot
          if (message.event === 'snapshot') handlers.onSnapshot?.(snapshot)
          else if (message.event === 'update') handlers.onUpdate?.(snapshot)
          else if (message.event === 'done') {
            finished = true
            handlers.onDone?.(snapshot)
          }
        },
        onclose() {
          if (finished || signal.aborted) {
            resolve()
            return
          }
          handlers.onClose?.()
          reject(new Error('事件流已关闭'))
        },
        onerror(error) {
          if (signal.aborted) {
            resolve()
            return
          }
          handlers.onError?.(error instanceof Error ? error.message : '事件流中断')
          throw error
        },
      },
    ).catch((error) => {
      if (signal.aborted) {
        resolve()
        return
      }
      reject(error)
    })
  })
}

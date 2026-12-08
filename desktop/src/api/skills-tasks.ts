import { http } from './client'
import { withDemo, ws } from './index'
import type { Skill, Task } from './types'

export interface QueueStatus {
  workers_online: number | null
  queued: number
  running: number
  oldest_wait_s: number | null
  stalled: boolean
}

export interface TraceDoc {
  rank: number
  title: string
  url: string | null
  domain: string | null
  source_kind: string
  kind_rule: string
  published_at: string | null
  kept: boolean
  drop_reason: string | null
  source_kind_now: string | null
  kind_rule_now: string | null
}

export interface TraceQuery {
  seq: number
  layer: string
  query: string
  target: string | null
  provider: string
  options: Record<string, unknown>
  status: string
  latency_ms: number
  result_count: number
  new_count: number
  error: string | null
  docs: TraceDoc[]
}

export interface TraceRound {
  round: number
  queries: TraceQuery[]
  query_count: number
  result_count: number
  new_count: number
  source_mix: Record<string, number>
}

export interface TraceStep {
  step_no: number
  call_seq: number
  purpose: string
  status: string
  model: string
  latency_ms: number | null
  input_tokens: number
  output_tokens: number
  cost: number
  system: string | null
  prompt: string | null
  response: string | null
  error: string | null
  truncated: boolean
}

export interface TraceStance {
  id: string
  label: string
  camp: string
  claim: string
  audience: string
  quote: string
  source_kind: string
  domain: string | null
  url: string | null
  title: string | null
}

export interface TaskTrace {
  task_id: string
  task_type: string
  status: string
  attempt: number
  dedup_key: string | null
  created_at: string
  started_at: string | null
  completed_at: string | null
  error: Record<string, unknown> | null
  input: Record<string, unknown>
  output: Record<string, unknown> | null
  run_id: string | null
  agent: string | null
  goal: string | null
  run_status: string | null
  rounds: TraceRound[]
  steps: TraceStep[]
  stances: TraceStance[]
  summary: {
    query_count: number
    doc_count: number
    kept_count: number
    stance_count: number
    source_mix: Record<string, number>
    ugc_ratio: number
  }
}

export interface ToolCall {
  id: string
  tool_id: string
  tool_key: string
  tool_version: number
  status: string
  input: Record<string, unknown>
  output: Record<string, unknown> | null
  error: Record<string, unknown> | null
  latency_ms: number
  cost: number
  created_at: string
}

export interface SkillRun {
  id: string
  workspace_id: string
  run_id: string
  task_id: string | null
  skill_id: string
  skill_key: string
  skill_name: string
  skill_version: number
  status: string
  input: Record<string, unknown>
  output: Record<string, unknown> | null
  error: Record<string, unknown> | null
  step_count: number
  cost: number
  started_at: string
  completed_at: string | null
  created_at: string
  tool_calls: ToolCall[]
}

export async function getQueueStatus(workspaceId: string): Promise<QueueStatus> {
  return withDemo(
    () => http.get<QueueStatus>(`${ws(workspaceId)}/queue/status`),
    () => ({ workers_online: 1, queued: 0, running: 0, oldest_wait_s: null, stalled: false }),
  )
}

/** 任务列表。会话诊断要用它找出「上次为什么没有生成创意」。 */
export async function listTasks(
  workspaceId: string,
  params: { status?: string; task_type?: string; limit?: number } = {},
): Promise<Task[]> {
  const q = new URLSearchParams()
  if (params.status) q.set('status', params.status)
  if (params.task_type) q.set('task_type', params.task_type)
  if (params.limit) q.set('limit', String(params.limit))
  const suffix = q.size ? `?${q.toString()}` : ''
  return withDemo(
    () => http.get<Task[]>(`${ws(workspaceId)}/tasks${suffix}`),
    () => [],
  )
}

export async function retryTask(workspaceId: string, taskId: string, reason?: string): Promise<Task> {
  return withDemo(
    () => http.post<Task>(`${ws(workspaceId)}/tasks/${taskId}/retry${reason ? `?reason=${encodeURIComponent(reason)}` : ''}`, {}),
    () => ({
      id: taskId,
      task_type: 'demo',
      status: 'READY',
      priority: 0,
      input: {},
      output: null,
      error: null,
      depends_on: [],
      dedup_key: null,
      started_at: null,
      completed_at: null,
      created_at: new Date().toISOString(),
    }),
  )
}

export async function getTaskTrail(workspaceId: string, taskId: string): Promise<TaskTrace> {
  return withDemo(
    () => http.get<TaskTrace>(`${ws(workspaceId)}/tasks/${taskId}/trail`),
    () => ({
      task_id: taskId,
      task_type: 'demo',
      status: 'SUCCEEDED',
      attempt: 1,
      dedup_key: null,
      created_at: new Date().toISOString(),
      started_at: new Date().toISOString(),
      completed_at: new Date().toISOString(),
      error: null,
      input: {},
      output: {},
      run_id: null,
      agent: null,
      goal: null,
      run_status: null,
      rounds: [],
      steps: [],
      stances: [],
      summary: { query_count: 0, doc_count: 0, kept_count: 0, stance_count: 0, source_mix: {}, ugc_ratio: 0 },
    }),
  )
}

export async function getSkill(workspaceId: string, key: string): Promise<Skill> {
  return withDemo(
    () => http.get<Skill>(`${ws(workspaceId)}/skills/${key}`),
    () => ({
      key,
      name: key,
      description: '',
      status: 'ACTIVE',
      current_version: 1,
      workspace_id: null,
      version: {
        version: 1,
        definition: {},
        input_schema: {},
        output_schema: {},
        prompt_fragments: {},
        tool_allowlist: [],
        model_policy: {},
        budget: {},
        created_at: new Date().toISOString(),
      },
    }),
  )
}

export async function runSkill(
  workspaceId: string,
  key: string,
  payload: { input: Record<string, unknown>; version?: number | null; goal?: string },
): Promise<{ task_id: string }> {
  return withDemo(
    () => http.post<{ task_id: string }>(`${ws(workspaceId)}/skills/${key}/runs`, payload),
    () => ({ task_id: `demo-skill-${Date.now()}` }),
  )
}

export async function getSkillRun(workspaceId: string, runId: string): Promise<SkillRun> {
  return withDemo(
    () => http.get<SkillRun>(`${ws(workspaceId)}/skill-runs/${runId}`),
    () => ({
      id: runId,
      workspace_id: workspaceId,
      run_id: runId,
      task_id: null,
      skill_id: 'demo',
      skill_key: 'skill.echo',
      skill_name: 'Echo Skill',
      skill_version: 1,
      status: 'SUCCEEDED',
      input: {},
      output: {},
      error: null,
      step_count: 1,
      cost: 0,
      started_at: new Date().toISOString(),
      completed_at: new Date().toISOString(),
      created_at: new Date().toISOString(),
      tool_calls: [],
    }),
  )
}

import { http } from './client'
import { withDemo, ws } from './index'
import type { Task } from './types'

export interface TaskRetry {
  id: string
  task_id: string
  attempt: number
  previous_status: string
  previous_error: Record<string, unknown> | null
  requested_by: string | null
  created_at: string
}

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
  tool_id: string | null
  tool_key: string
  tool_version: number
  status: string
  input: Record<string, unknown>
  output: Record<string, unknown> | null
  error: Record<string, unknown> | null
  latency_ms: number
  cost: string
  created_at: string
}

export interface RecipeRun {
  id: string
  workspace_id: string
  run_id: string
  task_id: string | null
  recipe_id: string
  recipe_key: string
  recipe_name: string
  recipe_version: number
  status: string
  input: Record<string, unknown>
  output: Record<string, unknown> | null
  error: Record<string, unknown> | null
  step_count: number
  cost: string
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

export async function listTaskRetries(workspaceId: string, taskId: string): Promise<TaskRetry[]> {
  return withDemo(
    () => http.get<TaskRetry[]>(`${ws(workspaceId)}/tasks/${taskId}/retries`),
    () => [],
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

export async function runRecipe(
  workspaceId: string,
  key: string,
  payload: { input: Record<string, unknown>; version?: number | null; goal?: string },
): Promise<{ task_id: string }> {
  return withDemo(
    () => http.post<{ task_id: string }>(`${ws(workspaceId)}/recipes/${key}/runs`, payload),
    () => ({ task_id: `demo-recipe-${Date.now()}` }),
  )
}

export async function getRecipeRun(workspaceId: string, runId: string): Promise<RecipeRun> {
  return withDemo(
    () => http.get<RecipeRun>(`${ws(workspaceId)}/recipe-runs/${runId}`),
    () => ({
      id: runId,
      workspace_id: workspaceId,
      run_id: runId,
      task_id: null,
      recipe_id: 'demo',
      recipe_key: 'recipe.echo',
      recipe_name: 'Echo Recipe',
      recipe_version: 1,
      status: 'SUCCEEDED',
      input: {},
      output: {},
      error: null,
      step_count: 1,
      cost: '0',
      started_at: new Date().toISOString(),
      completed_at: new Date().toISOString(),
      created_at: new Date().toISOString(),
      tool_calls: [],
    }),
  )
}

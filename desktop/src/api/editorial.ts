import { http } from './client'
import { ws } from './index'

/** 成稿体裁；决定 writer 的篇幅档位（guide_for）与提示词里的「类型」。 */
export type EditorialContentType = 'ARTICLE' | 'VIDEO_SCRIPT' | 'POST' | 'AUDIO' | 'DIALOGUE' | 'OTHER'

export interface GateFinding {
  code: string
  severity: string
  detail: string
}

export interface EditorialGate {
  name: string
  passed: boolean
  blocking: boolean
  repairable: boolean
  summary: string
  findings: GateFinding[]
}

export interface EditorialTask {
  id: string
  task_type: string
  status: string
}

export interface EditorialRun {
  id: string
  origin: 'TOPIC' | 'CONTENT'
  stage: string
  stage_label: string
  status: 'RUNNING' | 'WAITING_HUMAN' | 'PASSED' | 'FAILED' | 'CANCELLED'
  attempt: number
  max_rounds: number
  max_chars?: number | null
  content_type?: string | null
  topic_id: string | null
  content_id: string | null
  next_action: string
  next_action_label: string
  reason: string
  gate: EditorialGate | null
  tasks: EditorialTask[]
  cost_total: number
  updated_at: string
}

export interface AdvanceResult {
  run: EditorialRun
  action: string
  task_id: string | null
}

export function fetchRuns(workspaceId: string) {
  return http.get<EditorialRun[]>(`${ws(workspaceId)}/editorial/runs`)
}

export function fetchRun(workspaceId: string, runId: string) {
  return http.get<EditorialRun>(`${ws(workspaceId)}/editorial/runs/${runId}`)
}

export function advanceRun(workspaceId: string, runId: string) {
  return http.post<AdvanceResult>(`${ws(workspaceId)}/editorial/runs/${runId}/advance`, {})
}

export function createRun(
  workspaceId: string,
  body: {
    topic_id?: string
    content_id?: string
    max_chars?: number | null
    content_type?: EditorialContentType | string
  },
) {
  return http.post<AdvanceResult>(`${ws(workspaceId)}/editorial/runs`, body)
}

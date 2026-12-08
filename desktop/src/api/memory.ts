import { http } from './client'
import { ws } from './index'

export interface ActivityEvent {
  id: string
  source: string
  event_type: string
  importance: number
  occurred_at: string
  entity_type: string | null
  entity_id: string | null
  task_id: string | null
  payload: Record<string, unknown>
}

export interface TodaySummary {
  day: string
  timezone: string
  event_count: number
  by_source: Record<string, number>
  highlights: ActivityEvent[]
  open_tasks: Array<{
    id: string
    task_type: string
    status: string
    created_at: string
    error: Record<string, unknown> | null
  }>
  pending_approvals: Array<{
    id: string
    content_id: string
    stage: string
    created_at: string
  }>
}

export interface Digest {
  id: string
  digest_date: string
  timezone: string
  summary_md: string
  highlights: Array<{ event_id: string | null; source: string; importance: number; text: string }>
  open_loops: string[]
  event_count: number
  status: string
  model: string | null
  cost: number
  created_at: string
}

export type MemoryKind = 'FACT' | 'PREFERENCE' | 'DECISION' | 'GOAL' | 'ENTITY' | 'RELATION'

export interface MemoryItem {
  id: string
  scope: 'USER' | 'WORKSPACE'
  kind: MemoryKind
  title: string
  content: string
  entities: unknown[]
  valid_from: string
  valid_to: string | null
  superseded_by: string | null
  confidence: number
  importance: number
  source_event_ids: string[]
  status: 'CANDIDATE' | 'ACTIVE' | 'ARCHIVED' | 'DELETED'
  use_count: number
  last_used_at: string | null
  created_at: string
}

export interface MemoryHit {
  memory: MemoryItem
  score: number
  match_path: string
}

export async function fetchToday(workspaceId: string) {
  return http.get<TodaySummary>(`${ws(workspaceId)}/activity/today`)
}

export async function fetchActivity(workspaceId: string, limit = 50) {
  return http.get<ActivityEvent[]>(`${ws(workspaceId)}/activity?limit=${limit}&mine=true`)
}

export async function fetchDigests(workspaceId: string, limit = 3) {
  return http.get<Digest[]>(`${ws(workspaceId)}/digests?limit=${limit}`)
}

export async function rebuildDigest(workspaceId: string) {
  return http.post<Digest>(`${ws(workspaceId)}/digests/rebuild`, {})
}

export async function fetchMemories(workspaceId: string, status = 'ACTIVE') {
  return http.get<MemoryItem[]>(`${ws(workspaceId)}/memories?status=${status}&limit=100`)
}

export async function createMemory(workspaceId: string, payload: {
  title: string
  content: string
  kind: MemoryKind
  importance: number
  scope?: 'USER' | 'WORKSPACE'
}) {
  return http.post<MemoryItem>(`${ws(workspaceId)}/memories`, {
    scope: payload.scope ?? 'USER',
    kind: payload.kind,
    title: payload.title,
    content: payload.content,
    importance: payload.importance,
    confidence: 0.85,
  })
}

export async function deleteMemory(workspaceId: string, memoryId: string) {
  return http.delete(`${ws(workspaceId)}/memories/${memoryId}`)
}

export async function searchMemories(workspaceId: string, query: string, limit = 8) {
  return http.post<MemoryHit[]>(`${ws(workspaceId)}/memories/search`, { query, limit })
}

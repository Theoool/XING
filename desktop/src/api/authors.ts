/** 作者追踪（author tracking）：作者 → 作品 → 快照 → 追爆款。 */
import { http } from './client'
import { ws } from './index/shared'

export type AuthorPlatform = 'douyin' | 'wechat_mp'
export type TrackedAuthorStatus = 'ACTIVE' | 'AUTH_REQUIRED' | 'ERROR' | 'PAUSED'
export type AuthorWorkMediaKind = 'video' | 'images' | 'article'

export interface Author {
  id: string
  workspace_id: string
  platform: AuthorPlatform
  platform_author_id: string
  url: string | null
  nickname: string | null
  avatar_url: string | null
  signature: string | null
  follower_count: number | null
  following_count: number | null
  total_likes: number | null
  work_count: number | null
  status: TrackedAuthorStatus
  sync_interval_seconds: number
  next_sync_at: string | null
  last_sync_at: string | null
  last_success_at: string | null
  consecutive_failures: number
  last_error: Record<string, unknown> | null
  auto_chase: boolean
  created_at: string
  updated_at: string
}

export interface AuthorWork {
  id: string
  author_id: string
  platform: AuthorPlatform
  platform_work_id: string
  url: string
  title: string
  description: string
  cover_key: string | null
  cover_url: string | null
  duration_ms: number | null
  published_at: string | null
  media_kind: AuthorWorkMediaKind
  is_pinned: boolean
  tags: string[]
  is_available: boolean
  first_seen_at: string
  last_seen_at: string
  latest_stats: Record<string, unknown>
}

export interface AuthorWorkSnapshot {
  captured_at: string
  stats: Record<string, unknown>
  source: string
}

export interface AuthorWorksPage {
  items: AuthorWork[]
  next_cursor: string | null
}

export interface AuthorCreateInput {
  url?: string
  platform_author_id?: string
  sync_interval_seconds?: number
  auto_chase?: boolean
}

export interface AuthorUpdateInput {
  sync_interval_seconds?: number
  auto_chase?: boolean
  status?: 'ACTIVE' | 'PAUSED'
}

export interface AuthorSyncQueued {
  job_id: string
}

export interface AuthorChaseResult {
  report_id: string
  task_id: string | null
}

export function listAuthors(workspaceId: string): Promise<Author[]> {
  return http.get<Author[]>(`${ws(workspaceId)}/authors`)
}

export function createAuthor(workspaceId: string, payload: AuthorCreateInput): Promise<Author> {
  return http.post<Author>(`${ws(workspaceId)}/authors`, payload)
}

export function getAuthor(workspaceId: string, authorId: string): Promise<Author> {
  return http.get<Author>(`${ws(workspaceId)}/authors/${authorId}`)
}

export function updateAuthor(
  workspaceId: string,
  authorId: string,
  payload: AuthorUpdateInput,
): Promise<Author> {
  return http.patch<Author>(`${ws(workspaceId)}/authors/${authorId}`, payload)
}

export function deleteAuthor(workspaceId: string, authorId: string): Promise<void> {
  return http.delete<void>(`${ws(workspaceId)}/authors/${authorId}`)
}

export function syncAuthor(workspaceId: string, authorId: string): Promise<AuthorSyncQueued> {
  return http.post<AuthorSyncQueued>(`${ws(workspaceId)}/authors/${authorId}/sync`, {})
}

export function listAuthorWorks(
  workspaceId: string,
  authorId: string,
  cursor?: string,
  limit = 20,
): Promise<AuthorWorksPage> {
  const query = cursor
    ? `?limit=${limit}&cursor=${encodeURIComponent(cursor)}`
    : `?limit=${limit}`
  return http.get<AuthorWorksPage>(`${ws(workspaceId)}/authors/${authorId}/works${query}`)
}

export function listAuthorWorkSnapshots(
  workspaceId: string,
  authorId: string,
  workId: string,
): Promise<AuthorWorkSnapshot[]> {
  return http.get<AuthorWorkSnapshot[]>(
    `${ws(workspaceId)}/authors/${authorId}/works/${workId}/snapshots`,
  )
}

export function chaseAuthorWork(
  workspaceId: string,
  authorId: string,
  workId: string,
): Promise<AuthorChaseResult> {
  return http.post<AuthorChaseResult>(
    `${ws(workspaceId)}/authors/${authorId}/works/${workId}/chase`,
    {},
  )
}
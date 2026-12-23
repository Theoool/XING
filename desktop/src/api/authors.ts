/** 作者追踪（author tracking）：作者 → 作品 → 快照 → 追爆款。 */
import { http } from './client'
import { ws } from './index/shared'
import type { KnowledgeAsset } from './types'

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
  /** 是否已打开该账号的评论采集（POST .../comments/sync 打开）。 */
  collect_comments: boolean
  /** 是不是创作者自己的账号（评论抽题的 owner=self / competitor）。 */
  is_own_account: boolean
  /** 是否转写该账号视频的口播稿（抖音口播稿 → 作品正文）。 */
  collect_transcripts: boolean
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
  /** 正文元信息（列表不带正文文本；文本走 getAuthorWorkBody）。 */
  body_kind: string | null
  body_chars: number | null
  body_fetched_at: string | null
  body_error: string | null
}

export interface AuthorWorkBody {
  work_id: string
  platform: AuthorPlatform
  media_kind: AuthorWorkMediaKind
  url: string
  title: string
  body_kind: string | null
  body_source: string | null
  body_text: string | null
  body_chars: number | null
  body_fetched_at: string | null
  body_error: string | null
}

export interface AuthorWorkBodyFetch {
  queued: boolean
  task_id: string | null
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
  platform?: AuthorPlatform
  /** 公众号按名称添加时的搜索词（worker 调 searchbiz 解析 fakeid）。 */
  nickname?: string
  platform_author_id?: string
  sync_interval_seconds?: number
  auto_chase?: boolean
  is_own_account?: boolean
  collect_transcripts?: boolean
}

export interface AuthorUpdateInput {
  sync_interval_seconds?: number
  auto_chase?: boolean
  is_own_account?: boolean
  collect_transcripts?: boolean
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

export function getAuthorWorkBody(
  workspaceId: string,
  authorId: string,
  workId: string,
): Promise<AuthorWorkBody> {
  return http.get<AuthorWorkBody>(
    `${ws(workspaceId)}/authors/${authorId}/works/${workId}/body`,
  )
}

export function fetchAuthorWorkBody(
  workspaceId: string,
  authorId: string,
  workId: string,
): Promise<AuthorWorkBodyFetch> {
  return http.post<AuthorWorkBodyFetch>(
    `${ws(workspaceId)}/authors/${authorId}/works/${workId}/body/fetch`,
    {},
  )
}

/** 把作品正文（公众号正文 / 口播稿 / 图文 desc）存进知识库：返回知识资产（异步解析）。 */
export function saveWorkBodyToKnowledge(
  workspaceId: string,
  authorId: string,
  workId: string,
): Promise<KnowledgeAsset> {
  return http.post<KnowledgeAsset>(
    `${ws(workspaceId)}/authors/${authorId}/works/${workId}/body/to-knowledge`,
    {},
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
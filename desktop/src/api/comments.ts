/** 评论采集与问题抽取（docs/COMMENT_COLLECTION.md）。
 *
 * ``/workspaces/{ws}/authors/{id}/comments/*``：打开评论采集、读已采评论、
 * 从评论里抽受众问题并写进选题账本（``audience_questions``，source=COMMENT）。
 */
import { http } from './client'
import { withDemo, ws } from './index'

export interface AuthorCommentSync {
  author_id: string
  collect_comments: boolean
  queued: number
  considered: number
}

export interface WorkComment {
  id: string
  work_id: string
  author_id: string
  platform: string
  platform_comment_id: string
  parent_comment_id: string | null
  text: string
  like_count: number | null
  reply_count: number | null
  published_at: string | null
  author_key: string | null
  collected_at: string
}

export interface ExtractedQuestionOut {
  question: string
  audience: string | null
  comment_ids: string[]
}

export interface CommentQuestionExtraction {
  scanned: number
  candidates: number
  extracted: number
  created: number
  merged: number
  questions: ExtractedQuestionOut[]
}

const demoComment: WorkComment = {
  id: 'demo-comment-1',
  work_id: 'demo-work-1',
  author_id: 'demo-author-1',
  platform: 'douyin',
  platform_comment_id: 'c-demo-1',
  parent_comment_id: null,
  text: '这个到底怎么落地？',
  like_count: 12,
  reply_count: 2,
  published_at: '2026-12-21T10:00:00Z',
  author_key: 'demo-author-key',
  collected_at: '2026-12-22T10:00:00Z',
}

/** 打开该账号的评论采集，并给它最近 limit 条作品各排一个采集任务。 */
export async function syncAuthorComments(
  workspaceId: string,
  authorId: string,
  limit = 5,
): Promise<AuthorCommentSync> {
  const qs = new URLSearchParams({ limit: String(limit) })
  return withDemo(
    () => http.post<AuthorCommentSync>(`${ws(workspaceId)}/authors/${authorId}/comments/sync?${qs}`, {}),
    () => ({ author_id: authorId, collect_comments: true, queued: 0, considered: 0 }),
  )
}

/** 该账号已采到的评论（按赞数倒序；可按 work_id 只看一条作品）。 */
export async function listAuthorComments(
  workspaceId: string,
  authorId: string,
  params: { work_id?: string; limit?: number } = {},
): Promise<WorkComment[]> {
  const qs = new URLSearchParams()
  if (params.work_id) qs.set('work_id', params.work_id)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () =>
      http.get<WorkComment[]>(
        `${ws(workspaceId)}/authors/${authorId}/comments${qs.toString() ? `?${qs}` : ''}`,
      ),
    () => [demoComment],
  )
}

/** 从已采评论里抽受众问题并写入选题账本（source=COMMENT）。 */
export async function extractCommentQuestions(
  workspaceId: string,
  authorId: string,
  params: { work_id?: string; limit?: number } = {},
): Promise<CommentQuestionExtraction> {
  const qs = new URLSearchParams()
  if (params.work_id) qs.set('work_id', params.work_id)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () =>
      http.post<CommentQuestionExtraction>(
        `${ws(workspaceId)}/authors/${authorId}/comments/extract-questions${qs.toString() ? `?${qs}` : ''}`,
        {},
      ),
    () => ({
      scanned: 1,
      candidates: 1,
      extracted: 1,
      created: 1,
      merged: 0,
      questions: [{ question: '这个到底怎么落地？', audience: null, comment_ids: ['c-demo-1'] }],
    }),
  )
}

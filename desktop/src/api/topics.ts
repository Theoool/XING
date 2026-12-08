import { http } from './client'
import { withDemo, ws } from './index'

export type TopicStatus = 'CANDIDATE' | 'RECOMMENDED' | 'SELECTED' | 'REJECTED' | 'EXPIRED' | 'USED'
export type ChainPhase =
  | 'EXPANDING'
  | 'CHECKING'
  | 'SCORING'
  | 'AWAITING_SELECTION'
  | 'DEEPENING'
  | 'WRITING'
  | 'REVIEWING'
  | 'DONE'
  | 'FAILED'
  | 'REJECTED'
export type StepStatus =
  | 'PENDING'
  | 'WAITING'
  | 'QUEUED'
  | 'RUNNING'
  | 'RETRYING'
  | 'DONE'
  | 'FAILED'
  | 'CANCELLED'
  | 'SKIPPED'

export interface Topic {
  id: string
  seed_task_id: string | null
  primary_event_id: string | null
  title: string
  description: string | null
  status: TopicStatus | string
  trend_score: number | null
  relevance_score: number | null
  potential_score: number | null
  risk_score: number | null
  discovered_at: string
  selected_at: string | null
  brief: Record<string, unknown> | null
}

export interface TopicRecommendation extends Topic {
  overall_score: number
}

export interface ChainStep {
  key: string
  label: string
  status: StepStatus
  task_id: string | null
  error: Record<string, unknown> | null
  retryable: boolean
  waiting_s: number | null
}

export interface ChainStatus {
  topic_id: string
  seed_task_id: string | null
  phase: ChainPhase
  steps: ChainStep[]
  content_id: string | null
  review: { verdict: 'PASS' | 'FAIL'; score: number; issues: string[] } | null
  can_select: boolean
  select_blocked_reason: string | null
  select_blocked_detail: string | null
  select_gaps: string[]
  select_gap_details: string[]
  failed_step: string | null
  workers_online: number | null
}

/**
 * 「能不能选定、还差什么」。
 *
 * 和 ChainStatus 分开是刻意的：链路回答「走到哪」，这个回答「能不能点」。
 * 界面上判断按钮灰不灰只该看它，别再从七环里推。
 */
export interface TopicReadiness {
  topic_id: string
  status: TopicStatus | string
  can_select: boolean
  reason: string | null
  reason_detail: string | null
  missing: string[]
  missing_details: string[]
  verdict: string | null
  stage: string | null
  thesis: string | null
  stance_count: number
  evidence_count: number
}

const now = () => new Date().toISOString()
const demoTopic: TopicRecommendation = {
  id: 'topic-demo-1',
  seed_task_id: null,
  primary_event_id: null,
  title: 'AI 功能采用率低，真正缺的是可撤销性',
  description: '把准确率叙事换成信任成本叙事，结合 14 个团队的访谈数据。',
  status: 'RECOMMENDED',
  trend_score: 0.82,
  relevance_score: 0.91,
  potential_score: 0.86,
  risk_score: 0.24,
  overall_score: 0.87,
  discovered_at: now(),
  selected_at: null,
  brief: null,
}

export async function recommendTopics(
  workspaceId: string,
  params: { limit?: number; lookback_days?: number } = {},
): Promise<TopicRecommendation[]> {
  const qs = new URLSearchParams()
  if (params.limit) qs.set('limit', String(params.limit))
  if (params.lookback_days) qs.set('lookback_days', String(params.lookback_days))
  return withDemo(
    () => http.post<TopicRecommendation[]>(`${ws(workspaceId)}/topics/recommend${qs.toString() ? `?${qs}` : ''}`, {}),
    () => [demoTopic],
  )
}

export async function createTopicResearch(
  workspaceId: string,
  payload: { seed_type: 'direction'; direction: string } | { seed_type: 'event'; event_id: string },
): Promise<{ task_id: string }> {
  return withDemo(
    () =>
      http.post<{ id: string }>(`${ws(workspaceId)}/tasks`, {
        task_type: 'expand_topics',
        priority: 10,
        input: payload,
        assigned_agent: 'expander',
      }).then((task) => ({ task_id: task.id })),
    () => ({ task_id: `demo-expand-${Date.now()}` }),
  )
}

export async function listTopics(
  workspaceId: string,
  params: { status?: string; limit?: number } = {},
): Promise<Topic[]> {
  const qs = new URLSearchParams()
  if (params.status) qs.set('status', params.status)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () => http.get<Topic[]>(`${ws(workspaceId)}/topics${qs.toString() ? `?${qs}` : ''}`),
    () => [demoTopic],
  )
}

export async function getTopic(workspaceId: string, topicId: string): Promise<Topic> {
  return withDemo(
    () => http.get<Topic>(`${ws(workspaceId)}/topics/${topicId}`),
    () => demoTopic,
  )
}

function demoChain(topicId: string): ChainStatus {
  return {
    topic_id: topicId,
    seed_task_id: null,
    phase: 'AWAITING_SELECTION',
    steps: [
      { key: 'expand', label: '展开候选', status: 'DONE', task_id: null, error: null, retryable: false, waiting_s: null },
      { key: 'opinion', label: '抽取立场', status: 'DONE', task_id: null, error: null, retryable: false, waiting_s: null },
      { key: 'score', label: '战略评分', status: 'DONE', task_id: null, error: null, retryable: false, waiting_s: null },
      { key: 'select', label: '人选', status: 'DONE', task_id: null, error: null, retryable: false, waiting_s: null },
      { key: 'deepen', label: '深入', status: 'PENDING', task_id: null, error: null, retryable: false, waiting_s: null },
      { key: 'write', label: '写作', status: 'PENDING', task_id: null, error: null, retryable: false, waiting_s: null },
      { key: 'review', label: '审核', status: 'PENDING', task_id: null, error: null, retryable: false, waiting_s: null },
    ],
    content_id: null,
    review: null,
    can_select: true,
    select_blocked_reason: null,
    select_blocked_detail: null,
    select_gaps: [],
    select_gap_details: [],
    failed_step: null,
    workers_online: 1,
  }
}

export async function getTopicChain(workspaceId: string, topicId: string): Promise<ChainStatus> {
  return withDemo(
    () => http.get<ChainStatus>(`${ws(workspaceId)}/topics/${topicId}/chain`),
    () => demoChain(topicId),
  )
}

function demoReadiness(topicId: string): TopicReadiness {
  return {
    topic_id: topicId,
    status: 'CANDIDATE',
    can_select: true,
    reason: null,
    reason_detail: null,
    missing: [],
    missing_details: [],
    verdict: 'GROUNDED',
    stage: 'DEEPENED',
    thesis: 'AI 功能采用率低，真正缺的是可撤销性',
    stance_count: 4,
    evidence_count: 9,
  }
}

export async function getTopicReadiness(
  workspaceId: string,
  topicId: string,
): Promise<TopicReadiness> {
  return withDemo(
    () => http.get<TopicReadiness>(`${ws(workspaceId)}/topics/${topicId}/readiness`),
    () => demoReadiness(topicId),
  )
}

export async function retryTopicChain(
  workspaceId: string,
  topicId: string,
  step: 'deepen' | 'write' | 'review',
): Promise<ChainStatus> {
  return withDemo(
    () => http.post<ChainStatus>(`${ws(workspaceId)}/topics/${topicId}/chain/retry`, { step }),
    () => demoChain(topicId),
  )
}

export async function selectTopic(
  workspaceId: string,
  topicId: string,
  payload: { selected_option?: string; rationale?: string },
): Promise<Topic> {
  return withDemo(
    () => http.post<Topic>(`${ws(workspaceId)}/topics/${topicId}/select`, payload),
    () => ({ ...demoTopic, status: 'SELECTED', selected_at: now() }),
  )
}

export async function rejectTopic(
  workspaceId: string,
  topicId: string,
  payload: { reason?: string },
): Promise<Topic> {
  return withDemo(
    () => http.post<Topic>(`${ws(workspaceId)}/topics/${topicId}/reject`, payload),
    () => ({ ...demoTopic, status: 'REJECTED' }),
  )
}

/**
 * 删除选题。
 *
 * 只允许删未选定的：已选定/已使用的选题背后有一篇稿子在写或已发布，
 * 删掉它会切断「这篇稿子为什么被写」这条线索。后端返回 409 时前端
 * 原样展示它的文案，不在这里改写成更含糊的说法。
 */
export async function deleteTopic(workspaceId: string, topicId: string): Promise<void> {
  await withDemo(
    () => http.delete(`${ws(workspaceId)}/topics/${topicId}`),
    () => undefined,
  )
}

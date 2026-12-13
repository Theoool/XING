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
  seed_event_id?: string | null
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
  profile_match_score?: number
  strategy_match_score?: number
  asset_match_score?: number
  style_match_score?: number
  match_reasons?: string[]
  context_missing?: boolean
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
const demoBrief = {
  stage: 'DEEPENED',
  angle: '从信任成本而不是准确率切入',
  audience: '要给 AI 审批签字的合规负责人',
  thesis: 'AI 功能采用率低，真正缺的不是准确率，而是可撤销性。',
  why_now: '监管开始要求可追溯，团队却还在用准确率证明自己值得信任。',
  stances: [{}, {}, {}],
  evidence_refs: [1, 2, 3, 4],
  opinion: { checked: true, verdict: 'GROUNDED' },
}

const demoLead: TopicRecommendation = {
  id: 'topic-demo-5',
  seed_task_id: null,
  primary_event_id: 'event-demo-2',
  title: '「AI 写作已死」话题在社交平台发酵',
  description: '来自外部事件，还没有调研；它只是待调研的匹配线索。',
  status: 'CANDIDATE',
  trend_score: 0.74,
  relevance_score: 0.83,
  potential_score: 0.77,
  risk_score: 0.22,
  overall_score: 0.78,
  discovered_at: now(),
  selected_at: null,
  brief: null,
}

const demoTopics: TopicRecommendation[] = [
  {
    id: 'topic-demo-1',
    seed_task_id: null,
    primary_event_id: null,
    title: 'AI 功能采用率低，真正缺的是可撤销性',
    description: '把准确率叙事换成信任成本叙事，结合 14 个团队的访谈数据。',
    status: 'SELECTED',
    trend_score: 0.82,
    relevance_score: 0.91,
    potential_score: 0.86,
    risk_score: 0.24,
    overall_score: 0.87,
    discovered_at: now(),
    selected_at: now(),
    brief: demoBrief,
  },
  {
    id: 'topic-demo-2',
    seed_task_id: null,
    primary_event_id: null,
    title: '团队不是不会用 AI，是没人敢为结果负责',
    description: '从审批责任链切入，解释为什么工具越强，签字的人越少。',
    status: 'SELECTED',
    trend_score: 0.76,
    relevance_score: 0.88,
    potential_score: 0.81,
    risk_score: 0.21,
    overall_score: 0.84,
    discovered_at: now(),
    selected_at: now(),
    brief: { ...demoBrief, thesis: '团队不是不会用 AI，是没人敢为结果负责。' },
  },
  {
    id: 'topic-demo-3',
    seed_task_id: null,
    primary_event_id: null,
    title: '可撤销性应该写进 AI 产品的验收标准',
    description: '把“能撤回”从体验细节提升为上线门槛。',
    status: 'USED',
    trend_score: 0.7,
    relevance_score: 0.9,
    potential_score: 0.78,
    risk_score: 0.18,
    overall_score: 0.82,
    discovered_at: now(),
    selected_at: now(),
    brief: { ...demoBrief, thesis: '可撤销性应该写进 AI 产品的验收标准。' },
  },
  {
    id: 'topic-demo-4',
    seed_task_id: null,
    primary_event_id: 'event-demo-1',
    title: '监管新规之后，AI 审批流程会怎么变',
    description: '来自热点事件，已经带着来源与立场，等待你判断值不值得写。',
    status: 'RECOMMENDED',
    trend_score: 0.72,
    relevance_score: 0.86,
    potential_score: 0.79,
    risk_score: 0.2,
    overall_score: 0.8,
    discovered_at: now(),
    selected_at: null,
    brief: {
      stage: 'EXPANDED',
      angle: '从审批责任链切入',
      audience: '需要给 AI 审批签字的合规负责人',
      thesis: '监管新规不会让 AI 用得更多，只会让敢签字的人更少。',
      why_now: '新规刚落地，团队还在按旧流程分工。',
      stances: [{}, {}],
      evidence_refs: [1, 2],
      opinion: { checked: true, verdict: 'GROUNDED' },
    },
  },
]

const demoTopic = demoTopics[0]

export async function recommendTopics(
  workspaceId: string,
  params: { limit?: number; lookback_days?: number } = {},
): Promise<TopicRecommendation[]> {
  const qs = new URLSearchParams()
  if (params.limit) qs.set('limit', String(params.limit))
  if (params.lookback_days) qs.set('lookback_days', String(params.lookback_days))
  return withDemo(
    () => http.post<TopicRecommendation[]>(`${ws(workspaceId)}/topics/recommend${qs.toString() ? `?${qs}` : ''}`, {}),
    () => [demoLead, demoTopics[3]],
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

export interface TopicDecision {
  id: string
  strategy_version_id: string | null
  topic_id: string | null
  decision_type: string
  status: string
  selected_option: string | null
  rationale: string | null
  score: number | null
  decided_by: string | null
  decided_at: string | null
  created_at: string
  traces: Record<string, unknown>[]
}

export async function getTopicDecision(
  workspaceId: string,
  topicId: string,
): Promise<TopicDecision | null> {
  return withDemo(
    () => http.get<TopicDecision | null>(`${ws(workspaceId)}/topics/${topicId}/decision`),
    () => null,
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
    () => [...demoTopics],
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
  payload: { selected_option?: string; rationale?: string; enqueue_chain?: boolean },
): Promise<Topic> {
  return withDemo(
    () => http.post<Topic>(`${ws(workspaceId)}/topics/${topicId}/select`, payload),
    () => ({ ...(demoTopics.find((item) => item.id === topicId) ?? demoTopic), status: 'SELECTED', selected_at: now() }),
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

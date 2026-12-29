import { http } from './client'
import { withDemo, ws } from './index'
import { advanceRun, createRun, fetchRuns, type EditorialContentType, type EditorialRun } from './editorial'
import type { ContentItem } from './operations'
import { listTopics, selectTopic, type Topic } from './topics'

export interface WorkSummary {
  run: EditorialRun
  topic: Topic | null
  title: string
  progress: number
  nextLabel: string
}

export interface SourceLead {
  id: string
  title: string
  summary: string | null
  url: string | null
  source_type: string
  source_published_at: string | null
}

export interface WorkDetail {
  run: EditorialRun
  topic: Topic | null
  source_lead?: SourceLead | null
  content: ContentItem | null
}

const now = () => new Date().toISOString()

const demoTopicBase: Topic = {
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
  discovered_at: now(),
  selected_at: null,
  brief: {
    stage: 'DEEPENED',
    angle: '从信任成本而不是准确率切入',
    audience: '要给 AI 审批签字的合规负责人',
    thesis: 'AI 功能采用率低，真正缺的不是准确率，而是可撤销性。',
    why_now: '监管开始要求可追溯，团队却还在用准确率证明自己值得信任。',
    stances: [{}, {}, {}],
    evidence_refs: [1, 2, 3, 4],
    opinion: { checked: true, verdict: 'GROUNDED' },
  },
}

const demoTopic2: Topic = {
  ...demoTopicBase,
  id: 'topic-demo-2',
  title: '团队不是不会用 AI，是没人敢为结果负责',
  status: 'SELECTED',
  selected_at: now(),
  brief: { ...demoTopicBase.brief, thesis: '团队不是不会用 AI，是没人敢为结果负责。' },
}

const demoTopic3: Topic = {
  ...demoTopicBase,
  id: 'topic-demo-3',
  title: '可撤销性应该写进 AI 产品的验收标准',
  status: 'USED',
  selected_at: now(),
  brief: { ...demoTopicBase.brief, thesis: '可撤销性应该写进 AI 产品的验收标准。' },
}

const demoContent: ContentItem = {
  id: 'content-demo-1',
  topic_id: 'topic-demo-1',
  decision_id: null,
  title: '可撤销比准确率更重要',
  content_type: 'ARTICLE',
  status: 'REVIEW',
  current_version_number: 2,
  lock_version: 0,
  created_at: now(),
  updated_at: now(),
  pending_approval: true,
  current_version: {
    id: 'content-version-demo-2',
    version_number: 2,
    title: '可撤销比准确率更重要',
    body: '用户不是不信任模型，是不信任自己无法挽回。\n\n当一个功能出错可以被撤回，审批人才会愿意签字；当一次错误需要三层会议才能修复，准确率再高也不会被采用。\n\n这不是体验细节，而是组织愿不愿意把决策权交出去的问题。',
    metadata: {},
    change_summary: '人工修订',
    created_by: null,
    created_at: now(),
  },
}

function demoRun(overrides: Partial<EditorialRun>): EditorialRun {
  const base: EditorialRun = {
    id: 'run-demo-1',
    origin: 'TOPIC',
    stage: 'research',
    stage_label: '研究取证',
    status: 'RUNNING',
    attempt: 0,
    max_rounds: 2,
    topic_id: 'topic-demo-2',
    content_id: null,
    next_action: 'wait',
    next_action_label: '等待当前阶段完成',
    reason: '正在检索材料、抽取立场并建立证据',
    gate: {
      name: 'G3 证据门禁',
      passed: true,
      blocking: false,
      repairable: false,
      summary: '证据结构完整',
      findings: [],
    },
    tasks: [{ id: 'task-demo-research', task_type: 'deepen_topic', status: 'RUNNING' }],
    cost_total: 0.42,
    updated_at: now(),
  }
  return { ...base, ...overrides }
}

const demoRuns: EditorialRun[] = [
  demoRun({}),
  demoRun({
    id: 'run-demo-2',
    stage: 'human',
    stage_label: '人工终审',
    status: 'WAITING_HUMAN',
    topic_id: 'topic-demo-1',
    content_id: 'content-demo-1',
    next_action: 'ask_human',
    next_action_label: '等待人工终审',
    reason: '评审通过，等待你签字',
    gate: null,
    tasks: [],
    cost_total: 1.86,
  }),
  demoRun({
    id: 'run-demo-3',
    stage: 'done',
    stage_label: '完成',
    status: 'PASSED',
    topic_id: 'topic-demo-3',
    content_id: 'content-demo-1',
    next_action: 'finish',
    next_action_label: '流程完成',
    reason: '人工已通过，成稿已归档',
    gate: null,
    tasks: [],
    cost_total: 2.14,
  }),
]

const demoCandidate: Topic = {
  ...demoTopicBase,
  id: 'topic-demo-4',
  title: '监管新规之后，AI 审批流程会怎么变',
  description: '来自热点事件，已经带着来源与立场，等待你判断值不值得写。',
  status: 'RECOMMENDED',
  selected_at: null,
  primary_event_id: 'event-demo-1',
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
}

const demoTopics = [demoTopicBase, demoTopic2, demoTopic3, demoCandidate]

function stageProgress(run: EditorialRun): number {
  if (run.status === 'PASSED' || run.stage === 'done') return 1
  if (run.stage === 'human') return 0.88
  if (run.stage === 'review' || run.stage === 'revise') return 0.68
  if (run.stage === 'draft') return 0.42
  return 0.18
}

function nextLabel(run: EditorialRun): string {
  if (run.status === 'PASSED' || run.stage === 'done') return '查看成稿'
  if (run.status === 'WAITING_HUMAN') return '去终审'
  if (run.status === 'FAILED') return '处理失败'
  if (run.status === 'CANCELLED') return '重新开始'
  if (run.stage === 'research') return '查看调研'
  if (run.stage === 'draft') return '查看写作'
  if (run.stage === 'review' || run.stage === 'revise') return '查看评审'
  return '继续创作'
}

function toSummary(run: EditorialRun, topics: Topic[]): WorkSummary {
  const topic = topics.find((item) => item.id === run.topic_id) ?? null
  return {
    run,
    topic,
    title: topic?.title ?? `作品 ${run.id.slice(0, 6)}`,
    progress: stageProgress(run),
    nextLabel: nextLabel(run),
  }
}

export function demoWorkList(): WorkSummary[] {
  return demoRuns.map((run) => toSummary(run, demoTopics))
}

function demoWorkDetail(runId: string): WorkDetail {
  const run = demoRuns.find((item) => item.id === runId) ?? demoRuns[0]
  const topic = demoTopics.find((item) => item.id === run.topic_id) ?? demoTopicBase
  return {
    run,
    topic,
    content: run.content_id ? { ...demoContent, id: run.content_id, topic_id: topic.id } : null,
  }
}

export async function fetchWorkList(workspaceId: string): Promise<WorkSummary[]> {
  return withDemo(
    async () => {
      const [runs, topics] = await Promise.all([
        fetchRuns(workspaceId),
        listTopics(workspaceId, { limit: 100 }).catch(() => []),
      ])
      return runs.map((run) => toSummary(run, topics))
    },
    () => demoWorkList(),
  )
}

export async function fetchWorkDetail(workspaceId: string, runId: string): Promise<WorkDetail> {
  return withDemo(
    // 聚合接口会按 topic 兜底找正文；单独 fetchRun 时 content_id 可能为空。
    () => http.get<WorkDetail>(`${ws(workspaceId)}/works/${runId}`),
    () => demoWorkDetail(runId),
  )
}

export async function cancelWork(workspaceId: string, runId: string, reason?: string): Promise<WorkDetail> {
  return withDemo(
    async () => {
      await http.post(`${ws(workspaceId)}/works/${runId}/cancel`, { reason })
      return fetchWorkDetail(workspaceId, runId)
    },
    () => {
      const detail = demoWorkDetail(runId)
      return {
        ...detail,
        run: {
          ...detail.run,
          status: 'CANCELLED',
          reason: reason || '作品已中断',
          next_action: 'wait',
          next_action_label: '重新开始',
        },
      }
    },
  )
}

export async function restartWork(workspaceId: string, runId: string): Promise<WorkDetail> {
  return withDemo(
    () => http.post<WorkDetail>(`${ws(workspaceId)}/works/${runId}/restart`, {}),
    () => {
      const detail = demoWorkDetail(runId)
      return {
        ...detail,
        run: {
          ...detail.run,
          id: `run-local-${Date.now()}`,
          status: 'RUNNING',
          stage: 'research',
          stage_label: '研究取证',
          reason: '重新开始调研',
          next_action: 'wait',
          next_action_label: '等待当前阶段完成',
        },
      }
    },
  )
}

export async function startWorkFromTopic(
  workspaceId: string,
  topicId: string,
  payload: {
    selected_option?: string
    rationale?: string
    max_chars?: number | null
    content_type?: EditorialContentType
  } = {},
): Promise<WorkDetail> {
  const { max_chars, content_type, ...selectPayload } = payload
  const topic = await selectTopic(workspaceId, topicId, {
    ...selectPayload,
    enqueue_chain: false,
  })
  const result = await createRun(workspaceId, {
    topic_id: topic.id,
    max_chars,
    content_type,
  })
  return fetchWorkDetail(workspaceId, result.run.id)
}

export async function createWorkFromSelectedTopic(
  workspaceId: string,
  topicId: string,
  maxChars?: number | null,
  contentType?: EditorialContentType,
): Promise<WorkDetail> {
  const result = await createRun(workspaceId, {
    topic_id: topicId,
    max_chars: maxChars,
    content_type: contentType,
  })
  return fetchWorkDetail(workspaceId, result.run.id)
}

export async function advanceWork(workspaceId: string, runId: string): Promise<WorkDetail> {
  const result = await advanceRun(workspaceId, runId)
  return fetchWorkDetail(workspaceId, result.run.id)
}

export async function approveWork(workspaceId: string, detail: WorkDetail, comment?: string): Promise<WorkDetail> {
  if (detail.content) {
    await import('./operations').then((api) => api.approveContent(workspaceId, detail.content!.id, comment))
  }
  const result = await advanceRun(workspaceId, detail.run.id)
  return fetchWorkDetail(workspaceId, result.run.id)
}

export async function rejectWork(workspaceId: string, detail: WorkDetail, comment: string): Promise<WorkDetail> {
  if (detail.content) {
    await import('./operations').then((api) => api.rejectContent(workspaceId, detail.content!.id, comment))
  }
  const result = await advanceRun(workspaceId, detail.run.id)
  return fetchWorkDetail(workspaceId, result.run.id)
}

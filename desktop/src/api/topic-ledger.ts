/** 选题账本（topic ledger）：受众问题 / 选题卡 / 内容缺口 / 组合体检。
 *
 * 对应后端 ``/workspaces/{ws}/topic-ledger/*``（docs/TOPIC_DECISION_SYSTEM.md）。
 * 读接口走 ``withDemo``：演示模式下用内置样例，不假装写库。
 */
import { http } from './client'
import { withDemo, ws } from './index'

export type CardOrigin = 'DEMAND' | 'ASSET' | 'TRIGGER'
export type CardStatus =
  | 'SUGGESTED'
  | 'SHORTLISTED'
  | 'SELECTED'
  | 'SPIKED'
  | 'EXPIRED'
  | 'ARCHIVED'
export type QuestionStatus = 'OPEN' | 'ANSWERED' | 'ARCHIVED'
export type QuestionOwner = 'self' | 'competitor'
export type QuestionSource =
  | 'MANUAL'
  | 'COMMENT'
  | 'DM'
  | 'SEARCH'
  | 'SIGNAL'
  | 'DISCUSSION'
  | 'OTHER'

export interface AudienceQuestion {
  id: string
  question: string
  audience: string | null
  source: string
  source_ref: Record<string, unknown>
  frequency: number
  status: string
  first_asked_at: string
  last_asked_at: string
  created_at: string
}

export interface TopicCard {
  id: string
  origin: string
  dedupe_key: string
  origin_ref: Record<string, unknown>
  question_id: string | null
  pillar_id: string | null
  series_id: string | null
  title: string
  judgment: string
  counter: string | null
  boundary: string | null
  stakes: string | null
  audience: string | null
  why_me: string | null
  why_now: string | null
  evidence_need: string[]
  status: string
  spike_reason: string | null
  expires_at: string | null
  scheduled_for: string | null
  score: number | null
  score_reason: Record<string, unknown>
  expand_task_id: string | null
  decided_at: string | null
  created_at: string
  updated_at: string
}

export interface LedgerHealthWarning {
  code: string
  message: string
  value: number | null
}

export interface LedgerHealth {
  window_days: number
  total: number
  by_origin: Record<string, number>
  by_status: Record<string, number>
  pending: number
  oldest_pending_days: number | null
  overdue: number
  hot_dependency: number
  evergreen_share: number
  spike_rate: number | null
  warnings: LedgerHealthWarning[]
}

export interface TopicGapItem {
  question_id: string
  question: string
  audience: string | null
  frequency: number
  last_asked_at: string
  similarity: number
  comment_ids: string[]
  author_id: string | null
}

export interface TopicGap {
  competitor_total: number
  open: number
  covered: number
  gaps: number
  items: TopicGapItem[]
}

export interface TopicCardCreateInput {
  origin: CardOrigin
  title: string
  judgment: string
  counter?: string | null
  boundary?: string | null
  stakes?: string | null
  audience?: string | null
  why_me?: string | null
  why_now?: string | null
  pillar_id?: string | null
  series_id?: string | null
  scheduled_for?: string | null
  question_id?: string | null
  evidence_need?: string[]
  expires_at?: string | null
  dedupe_key?: string | null
  origin_ref?: Record<string, unknown>
}

export interface TopicCardUpdateInput {
  status: CardStatus
  reason?: string | null
}

export interface TopicCardPromoteResult {
  card: TopicCard
  task_id: string
  task_type: string
}

export interface AudienceQuestionCreateInput {
  question: string
  audience?: string | null
  source?: QuestionSource
  source_ref?: Record<string, unknown>
}

/* ── 演示样例（只有 dataMode === 'demo' 才会用到） ────────────── */

const demoQuestions: AudienceQuestion[] = [
  {
    id: 'demo-q-1',
    question: '新手到底要不要先买设备？',
    audience: '刚起步的同行',
    source: 'MANUAL',
    source_ref: {},
    frequency: 3,
    status: 'OPEN',
    first_asked_at: '2026-12-20T09:00:00Z',
    last_asked_at: '2026-12-22T11:00:00Z',
    created_at: '2026-12-20T09:00:00Z',
  },
  {
    id: 'demo-q-2',
    question: '怎么才能接到第一条广告？',
    audience: null,
    source: 'COMMENT',
    source_ref: { owner: 'competitor', comment_ids: ['c-demo-1'] },
    frequency: 2,
    status: 'OPEN',
    first_asked_at: '2026-12-21T08:00:00Z',
    last_asked_at: '2026-12-22T08:00:00Z',
    created_at: '2026-12-21T08:00:00Z',
  },
]

const demoCards: TopicCard[] = [
  {
    id: 'demo-card-1',
    origin: 'DEMAND',
    dedupe_key: 'demand:demo-q-1',
    origin_ref: {},
    question_id: 'demo-q-1',
    pillar_id: null,
    series_id: 'demo-series-1',
    title: '设备不是门槛，选题才是',
    judgment: '新手卡住的从来不是设备，是不知道拍什么。',
    counter: '没有好设备就拍不出好内容。',
    boundary: '当画面本身是核心卖点时例外。',
    stakes: '先把第一条拍出来，再谈升级。',
    audience: '刚起步的同行',
    why_me: '我自己第一条视频是用手机拍的。',
    why_now: '读者反复问：要不要先买设备。',
    evidence_need: ['我自己第一条视频的数据'],
    status: 'SUGGESTED',
    spike_reason: null,
    expires_at: null,
    scheduled_for: '2026-12-28',
    score: null,
    score_reason: {},
    expand_task_id: null,
    decided_at: null,
    created_at: '2026-12-22T10:00:00Z',
    updated_at: '2026-12-22T10:00:00Z',
  },
  {
    id: 'demo-card-2',
    origin: 'TRIGGER',
    dedupe_key: 'trigger:demo-1',
    origin_ref: {},
    question_id: null,
    pillar_id: null,
    series_id: null,
    title: '强制 AI 写周报',
    judgment: '强制 AI 写周报不是效率工具，是新的留痕制度。',
    counter: null,
    boundary: null,
    stakes: null,
    audience: null,
    why_me: null,
    why_now: '24 小时内 3 家媒体报道。',
    evidence_need: [],
    status: 'SHORTLISTED',
    spike_reason: null,
    expires_at: '2026-12-25T10:00:00Z',
    scheduled_for: null,
    score: null,
    score_reason: {},
    expand_task_id: null,
    decided_at: null,
    created_at: '2026-12-22T10:00:00Z',
    updated_at: '2026-12-22T10:00:00Z',
  },
]

const demoHealth: LedgerHealth = {
  window_days: 30,
  total: 2,
  by_origin: { DEMAND: 1, ASSET: 0, TRIGGER: 1 },
  by_status: { SUGGESTED: 1, SHORTLISTED: 1 },
  pending: 2,
  oldest_pending_days: 0.2,
  overdue: 0,
  hot_dependency: 0.5,
  evergreen_share: 0.5,
  spike_rate: null,
  warnings: [],
}

const demoGap: TopicGap = {
  competitor_total: 1,
  open: 1,
  covered: 0,
  gaps: 1,
  items: [
    {
      question_id: 'demo-q-2',
      question: '怎么才能接到第一条广告？',
      audience: null,
      frequency: 2,
      last_asked_at: '2026-12-22T08:00:00Z',
      similarity: 0.12,
      comment_ids: ['c-demo-1'],
      author_id: null,
    },
  ],
}

/* ── 受众问题 ─────────────────────────────────────────────────── */

export async function listLedgerQuestions(
  workspaceId: string,
  params: { status?: string; owner?: QuestionOwner; limit?: number } = {},
): Promise<AudienceQuestion[]> {
  const qs = new URLSearchParams()
  if (params.status) qs.set('status', params.status)
  if (params.owner) qs.set('owner', params.owner)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () =>
      http.get<AudienceQuestion[]>(
        `${ws(workspaceId)}/topic-ledger/questions${qs.toString() ? `?${qs}` : ''}`,
      ),
    () => demoQuestions.filter((q) => !params.owner || q.source_ref.owner === params.owner),
  )
}

export async function addLedgerQuestion(
  workspaceId: string,
  payload: AudienceQuestionCreateInput,
): Promise<AudienceQuestion> {
  return withDemo(
    () => http.post<AudienceQuestion>(`${ws(workspaceId)}/topic-ledger/questions`, payload),
    () => ({
      ...demoQuestions[0]!,
      id: `demo-q-${Date.now()}`,
      question: payload.question,
      audience: payload.audience ?? null,
    }),
  )
}

export async function updateLedgerQuestion(
  workspaceId: string,
  questionId: string,
  payload: { status: QuestionStatus },
): Promise<AudienceQuestion> {
  return withDemo(
    () =>
      http.patch<AudienceQuestion>(
        `${ws(workspaceId)}/topic-ledger/questions/${questionId}`,
        payload,
      ),
    () => ({ ...demoQuestions[0]!, id: questionId, status: payload.status }),
  )
}

/* ── 选题卡 ───────────────────────────────────────────────────── */

export async function listTopicCards(
  workspaceId: string,
  params: { status?: string; origin?: CardOrigin; series_id?: string; limit?: number } = {},
): Promise<TopicCard[]> {
  const qs = new URLSearchParams()
  if (params.status) qs.set('status', params.status)
  if (params.origin) qs.set('origin', params.origin)
  if (params.series_id) qs.set('series_id', params.series_id)
  if (params.limit) qs.set('limit', String(params.limit))
  return withDemo(
    () => http.get<TopicCard[]>(`${ws(workspaceId)}/topic-ledger/cards${qs.toString() ? `?${qs}` : ''}`),
    () => demoCards.filter((c) => !params.origin || c.origin === params.origin),
  )
}

export async function createTopicCard(
  workspaceId: string,
  payload: TopicCardCreateInput,
): Promise<TopicCard> {
  return withDemo(
    () => http.post<TopicCard>(`${ws(workspaceId)}/topic-ledger/cards`, payload),
    () => ({ ...demoCards[0]!, id: `demo-card-${Date.now()}`, title: payload.title, judgment: payload.judgment }),
  )
}

export async function updateTopicCard(
  workspaceId: string,
  cardId: string,
  payload: TopicCardUpdateInput,
): Promise<TopicCard> {
  return withDemo(
    () => http.patch<TopicCard>(`${ws(workspaceId)}/topic-ledger/cards/${cardId}`, payload),
    () => ({ ...demoCards[0]!, id: cardId, status: payload.status }),
  )
}

export async function promoteTopicCard(
  workspaceId: string,
  cardId: string,
): Promise<TopicCardPromoteResult> {
  return withDemo(
    () => http.post<TopicCardPromoteResult>(`${ws(workspaceId)}/topic-ledger/cards/${cardId}/promote`, {}),
    () => ({
      card: { ...demoCards[0]!, id: cardId, status: 'SELECTED' },
      task_id: `demo-task-${Date.now()}`,
      task_type: 'expand_topics',
    }),
  )
}

/* ── 体检 / 内容缺口 ──────────────────────────────────────────── */

export async function getLedgerHealth(workspaceId: string, windowDays = 30): Promise<LedgerHealth> {
  const qs = new URLSearchParams({ window_days: String(windowDays) })
  return withDemo(
    () => http.get<LedgerHealth>(`${ws(workspaceId)}/topic-ledger/health?${qs}`),
    () => demoHealth,
  )
}

export async function listTopicGaps(
  workspaceId: string,
  params: { limit?: number; min_frequency?: number } = {},
): Promise<TopicGap> {
  const qs = new URLSearchParams()
  if (params.limit) qs.set('limit', String(params.limit))
  if (params.min_frequency) qs.set('min_frequency', String(params.min_frequency))
  return withDemo(
    () => http.get<TopicGap>(`${ws(workspaceId)}/topic-ledger/gaps${qs.toString() ? `?${qs}` : ''}`),
    () => demoGap,
  )
}
/* ── 系列 / 排期 / 反馈回流 ─────────────────────────────────── */

export type SeriesStatus = 'ACTIVE' | 'PAUSED' | 'ARCHIVED'

export interface TopicSeries {
  id: string
  name: string
  description: string | null
  pillar_id: string | null
  status: string
  cadence_per_week: number
  created_at: string
  updated_at: string
  cards_total: number
  cards_open: number
  cards_scheduled: number
  cards_selected: number
}

export interface TopicSeriesCreateInput {
  name: string
  description?: string | null
  pillar_id?: string | null
  cadence_per_week?: number
}

export interface TopicSeriesUpdateInput {
  name?: string
  description?: string | null
  pillar_id?: string | null
  cadence_per_week?: number
  status?: SeriesStatus
}

export interface TopicCardPlanInput {
  series_id: string | null
  scheduled_for: string | null
}

export interface CalendarCard {
  id: string
  title: string
  judgment: string
  status: string
  origin: string
  series_id: string | null
  series_name: string | null
  pillar_id: string | null
  scheduled_for: string | null
}

export interface CalendarDay {
  day: string
  cards: CalendarCard[]
}

export interface LedgerCalendar {
  start: string
  end: string
  days: CalendarDay[]
  unscheduled: CalendarCard[]
  total_scheduled: number
}

export interface LedgerFeedbackCard {
  card_id: string
  title: string
  origin: string
  series_id: string | null
  series_name: string | null
  pillar_id: string | null
  published_count: number
  views: number
  likes: number
  comments: number
  shares: number
  saves: number
  engagement_rate: number | null
  completion_rate: number | null
  performance: number | null
  outcome: number | null
  last_published_at: string | null
  platform: string | null
}

export interface LedgerFeedbackGroup {
  key: string
  name: string
  published: number
  outcome: number
  factor: number
}

export interface LedgerFeedback {
  window_days: number
  published_cards: number
  total_views: number
  avg_engagement_rate: number | null
  cards: LedgerFeedbackCard[]
  by_series: LedgerFeedbackGroup[]
  by_origin: LedgerFeedbackGroup[]
  by_pillar: LedgerFeedbackGroup[]
}

const demoSeries: TopicSeries[] = [
  {
    id: 'demo-series-1',
    name: '新手起号',
    description: '写给刚起步的同行：先把第一条拍出来。',
    pillar_id: null,
    status: 'ACTIVE',
    cadence_per_week: 2,
    created_at: '2026-12-18T09:00:00Z',
    updated_at: '2026-12-18T09:00:00Z',
    cards_total: 1,
    cards_open: 1,
    cards_scheduled: 1,
    cards_selected: 0,
  },
]

const demoUnscheduled: CalendarCard[] = [
  {
    id: 'demo-card-2',
    title: '强制 AI 写周报',
    judgment: '强制 AI 写周报不是效率工具，是新的留痕制度。',
    status: 'SHORTLISTED',
    origin: 'TRIGGER',
    series_id: null,
    series_name: null,
    pillar_id: null,
    scheduled_for: null,
  },
]

function parseDay(iso: string): Date {
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(y ?? 1970, (m ?? 1) - 1, d ?? 1)
}

function dayISO(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

/** 演示日历按请求区间现算：示例卡落在区间里的第三天，保证周视图只有一行。 */
function buildDemoCalendar(start: string, end: string): LedgerCalendar {
  const days: CalendarDay[] = []
  const cursor = parseDay(start)
  const last = parseDay(end)
  while (cursor.getTime() <= last.getTime() && days.length < 62) {
    days.push({ day: dayISO(cursor), cards: [] })
    cursor.setDate(cursor.getDate() + 1)
  }
  const target = days[Math.min(2, Math.max(0, days.length - 1))]
  if (target) {
    target.cards = [
      {
        id: 'demo-card-1',
        title: '设备不是门槛，选题才是',
        judgment: '新手卡住的从来不是设备，是不知道拍什么。',
        status: 'SUGGESTED',
        origin: 'DEMAND',
        series_id: 'demo-series-1',
        series_name: '新手起号',
        pillar_id: null,
        scheduled_for: target.day,
      },
    ]
  }
  return {
    start,
    end,
    days,
    unscheduled: demoUnscheduled,
    total_scheduled: target ? 1 : 0,
  }
}

const demoFeedback: LedgerFeedback = {
  window_days: 90,
  published_cards: 1,
  total_views: 12000,
  avg_engagement_rate: 0.052,
  cards: [
    {
      card_id: 'demo-card-published',
      title: '第一条视频是用手机拍的',
      origin: 'ASSET',
      series_id: 'demo-series-1',
      series_name: '新手起号',
      pillar_id: null,
      published_count: 1,
      views: 12000,
      likes: 520,
      comments: 48,
      shares: 30,
      saves: 26,
      engagement_rate: 0.052,
      completion_rate: null,
      performance: 0.052,
      outcome: 0.5,
      last_published_at: '2026-12-12T10:00:00Z',
      platform: 'WECHAT',
    },
  ],
  by_series: [
    {
      key: 'demo-series-1',
      name: '新手起号',
      published: 1,
      outcome: 0.5,
      factor: 1.0,
    },
  ],
  by_origin: [{ key: 'ASSET', name: 'ASSET', published: 1, outcome: 0.5, factor: 1.0 }],
  by_pillar: [],
}

export async function listSeries(
  workspaceId: string,
  status?: SeriesStatus,
): Promise<TopicSeries[]> {
  const qs = new URLSearchParams()
  if (status) qs.set('status', status)
  return withDemo(
    () =>
      http.get<TopicSeries[]>(
        `${ws(workspaceId)}/topic-ledger/series${qs.toString() ? `?${qs}` : ''}`,
      ),
    () => demoSeries.filter((row) => !status || row.status === status),
  )
}

export async function createSeries(
  workspaceId: string,
  payload: TopicSeriesCreateInput,
): Promise<TopicSeries> {
  return withDemo(
    () => http.post<TopicSeries>(`${ws(workspaceId)}/topic-ledger/series`, payload),
    () => ({
      ...demoSeries[0]!,
      id: `demo-series-${Date.now()}`,
      name: payload.name,
      description: payload.description ?? null,
      cadence_per_week: payload.cadence_per_week ?? 0,
      cards_total: 0,
      cards_open: 0,
      cards_scheduled: 0,
      cards_selected: 0,
    }),
  )
}

export async function updateSeries(
  workspaceId: string,
  seriesId: string,
  payload: TopicSeriesUpdateInput,
): Promise<TopicSeries> {
  return withDemo(
    () => http.patch<TopicSeries>(`${ws(workspaceId)}/topic-ledger/series/${seriesId}`, payload),
    () => ({ ...demoSeries[0]!, ...payload, id: seriesId }),
  )
}

export async function planTopicCard(
  workspaceId: string,
  cardId: string,
  payload: TopicCardPlanInput,
): Promise<TopicCard> {
  return withDemo(
    () => http.put<TopicCard>(`${ws(workspaceId)}/topic-ledger/cards/${cardId}/plan`, payload),
    () => ({
      ...demoCards[0]!,
      id: cardId,
      series_id: payload.series_id,
      scheduled_for: payload.scheduled_for,
    }),
  )
}

export async function getLedgerCalendar(
  workspaceId: string,
  start: string,
  end: string,
): Promise<LedgerCalendar> {
  const qs = new URLSearchParams({ start, end })
  return withDemo(
    () => http.get<LedgerCalendar>(`${ws(workspaceId)}/topic-ledger/calendar?${qs}`),
    () => buildDemoCalendar(start, end),
  )
}

export async function getLedgerFeedback(
  workspaceId: string,
  windowDays = 90,
): Promise<LedgerFeedback> {
  const qs = new URLSearchParams({ window_days: String(windowDays) })
  return withDemo(
    () => http.get<LedgerFeedback>(`${ws(workspaceId)}/topic-ledger/feedback?${qs}`),
    () => demoFeedback,
  )
}

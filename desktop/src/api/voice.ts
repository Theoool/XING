import { http } from './client'
import { withDemo, ws } from './index'

export interface VoiceExemplar {
  role: string
  text: string
  char_count: number
}

export interface VoiceRules {
  tone?: string
  habits?: string[]
  banned?: string[]
  avoid_patterns?: string[]
  [key: string]: unknown
}

export interface VoiceProfile {
  exists: boolean
  kind: string
  content_type: string
  version_number: number
  confidence: number
  sample_count: number
  fingerprint: Record<string, unknown>
  rules: VoiceRules
  exemplars: VoiceExemplar[]
  locked_fields: string[]
  pending_feedback: number
}

export interface VoicePreview {
  text: string | null
  version_number: number
  confidence: number
}

export interface VoiceFeedbackEvent {
  id: string
  origin: string
  edit_type: string
  scope: string
  signal: string
  before_text: string | null
  after_text: string | null
  confidence: number
  status: string
  created_at: string
}

export interface VoiceEvaluateIssue {
  type?: string
  severity?: string
  description?: string
}

export interface VoiceEvaluateResult {
  verdict: string
  reason: string | null
  distance: number | null
  percentile: number | null
  envelope: Record<string, unknown>
  issues: VoiceEvaluateIssue[]
  content_type: string
  version_number: number
  reference_docs: number
}

export interface VoiceEvaluateInput {
  text?: string
  content_id?: string
  version_number?: number
  content_type?: string
}

export interface VoiceFeedbackResult {
  recorded: boolean
  edit_type: string | null
  signal: string | null
  confidence: number
}

export interface VoiceRulesInput {
  kind?: 'BODY' | 'TITLE'
  content_type?: string
  tone?: string
  habits?: string[]
  banned?: string[]
  avoid_patterns?: string[]
  locked_fields?: string[]
}

const demoProfile: VoiceProfile = {
  exists: true,
  kind: 'BODY',
  content_type: 'GENERAL',
  version_number: 4,
  confidence: 0.95,
  sample_count: 18,
  fingerprint: {},
  rules: {
    tone: '克制、具体、自嘲',
    habits: ['开头先用一个能拍成照片的场景', '一段只讲一件事'],
    banned: ['赋能', '闭环', '抓手'],
    avoid_patterns: ['不是 A 而是 B', '首先 / 其次 / 最后'],
  },
  exemplars: [
    { role: 'OPENING', text: '楼下修鞋摊收了，我才想起那双鞋已经放了三年。', char_count: 24 },
  ],
  locked_fields: ['tone', 'banned'],
  pending_feedback: 1,
}

let demoState: VoiceProfile = JSON.parse(JSON.stringify(demoProfile)) as VoiceProfile
const demoEvents: VoiceFeedbackEvent[] = [
  {
    id: 'voice-feedback-demo-1',
    origin: 'USER_REVISION',
    edit_type: 'VOICE',
    scope: 'sentence',
    signal: 'prefer_concrete_expression',
    before_text: '进行系统性的认知升级',
    after_text: '把这件事想明白',
    confidence: 0.85,
    status: 'PENDING',
    created_at: new Date().toISOString(),
  },
]

function query(params: { kind?: string; content_type?: string }): string {
  const search = new URLSearchParams()
  if (params.kind) search.set('kind', params.kind)
  if (params.content_type) search.set('content_type', params.content_type)
  const text = search.toString()
  return text ? `?${text}` : ''
}

export async function getVoice(
  workspaceId: string,
  params: { kind?: string; content_type?: string } = {},
): Promise<VoiceProfile> {
  return withDemo(
    () => http.get<VoiceProfile>(`${ws(workspaceId)}/voice${query(params)}`),
    () => ({ ...demoState, kind: params.kind ?? 'BODY', content_type: params.content_type ?? 'GENERAL' }),
  )
}

export async function getVoicePreview(
  workspaceId: string,
  params: { kind?: string; content_type?: string } = {},
): Promise<VoicePreview> {
  return withDemo(
    () => http.get<VoicePreview>(`${ws(workspaceId)}/voice/preview${query(params)}`),
    () => ({
      text: [
        '【你的表达习惯】',
        ...(demoState.rules.habits ?? []).map((item) => `- ${item}`),
        '',
        '【硬约束】',
        `语气：${demoState.rules.tone ?? '未设置'}。`,
        `禁用这些词：${(demoState.rules.banned ?? []).join('、') || '无'}。`,
        `少用这些句式：${(demoState.rules.avoid_patterns ?? []).join('；') || '无'}。`,
      ].join('\n'),
      version_number: demoState.version_number,
      confidence: demoState.confidence,
    }),
  )
}

export async function patchVoiceRules(
  workspaceId: string,
  payload: VoiceRulesInput,
): Promise<VoiceProfile> {
  return withDemo(
    () =>
      http.patch<VoiceProfile>(`${ws(workspaceId)}/voice`, {
        kind: payload.kind ?? 'BODY',
        content_type: payload.content_type ?? 'GENERAL',
        ...payload,
      }),
    () => {
      const rules = { ...demoState.rules }
      for (const key of ['tone', 'habits', 'banned', 'avoid_patterns'] as const) {
        if (!(key in payload)) continue
        const value = payload[key]
        if (key === 'tone') {
          const tone = typeof value === 'string' ? value.trim() : ''
          if (tone) rules.tone = tone
          else delete rules.tone
        } else if (Array.isArray(value) && value.length) rules[key] = value
        else delete rules[key]
      }
      demoState = {
        ...demoState,
        version_number: demoState.version_number + 1,
        rules,
        locked_fields: payload.locked_fields ?? demoState.locked_fields,
      }
      return demoState
    },
  )
}

export async function rebuildVoice(
  workspaceId: string,
  payload: { kind?: 'BODY' | 'TITLE'; content_type?: string } = {},
): Promise<{ task_id: string; dedup_key: string }> {
  return withDemo(
    () => http.post(`${ws(workspaceId)}/voice/rebuild`, payload),
    () => ({ task_id: `voice-task-${Date.now()}`, dedup_key: 'voice-demo' }),
  )
}

export async function listVoiceFeedback(
  workspaceId: string,
  status = 'PENDING',
  limit = 50,
): Promise<VoiceFeedbackEvent[]> {
  return withDemo(
    () =>
      http.get<VoiceFeedbackEvent[]>(
        `${ws(workspaceId)}/voice/feedback?status=${encodeURIComponent(status)}&limit=${limit}`,
      ),
    () => demoEvents.filter((item) => item.status === status).slice(0, limit),
  )
}

export async function resolveVoiceFeedback(
  workspaceId: string,
  eventId: string,
  action: 'CONSUME' | 'REJECT',
): Promise<VoiceFeedbackEvent> {
  return withDemo(
    () =>
      http.post<VoiceFeedbackEvent>(`${ws(workspaceId)}/voice/feedback/${eventId}/resolve`, {
        action,
      }),
    () => {
      const event = demoEvents.find((item) => item.id === eventId)
      if (!event) throw new Error('反馈事件不存在')
      event.status = action === 'CONSUME' ? 'CONSUMED' : 'REJECTED'
      return event
    },
  )
}


export async function evaluateVoice(
  workspaceId: string,
  payload: VoiceEvaluateInput,
): Promise<VoiceEvaluateResult> {
  return withDemo(
    () => http.post<VoiceEvaluateResult>(`${ws(workspaceId)}/voice/evaluate`, payload),
    () => ({
      verdict: 'IN_ENVELOPE',
      reason: null,
      distance: 0.31,
      percentile: 0.42,
      envelope: { p50: 0.29, p90: 0.4, docs: 18 },
      issues: [],
      content_type: payload.content_type ?? 'GENERAL',
      version_number: demoState.version_number,
      reference_docs: 18,
    }),
  )
}

export async function addVoiceFeedback(
  workspaceId: string,
  payload: { before: string; after: string; content_id?: string | null; origin?: string },
): Promise<VoiceFeedbackResult> {
  return withDemo(
    () => http.post<VoiceFeedbackResult>(`${ws(workspaceId)}/voice/feedback`, payload),
    () => ({ recorded: true, edit_type: 'VOICE', signal: 'explicit', confidence: 1.0 }),
  )
}

/** 一键追爆款（chase_viral）：提交爆款 → 拆解/角度 → 成稿。 */
import { http } from './client'
import { withDemo, ws } from './index/shared'

export type ViralStatus =
  | 'QUEUED'
  | 'ANALYZING'
  | 'ANGLING'
  | 'ANGLES_READY'
  | 'GENERATING'
  | 'DRAFT_READY'
  | 'FAILED'

export type ViralRisk = 'LOW' | 'MEDIUM' | 'HIGH'

export interface ViralMetrics {
  likes?: number
  comments?: number
  shares?: number
  saves?: number
  views?: number
  followers?: number
  age_hours?: number
}

export interface ViralHook {
  type: string
  pattern: string
  why_it_works: string
}

export interface ViralStructurePart {
  part: string
  role: string
  summary: string
}

export interface ViralGeneCard {
  thesis: string
  hook: ViralHook
  structure: ViralStructurePart[]
  emotion_triggers: string[]
  stance: string
  audience_tension: string
  evidence_types: string[]
  transferable_patterns: string[]
  non_replicable_factors: string[]
  risks: string[]
}

export interface ViralAngle {
  id: string
  title: string
  angle: string
  hook: string
  why_it_fits: string
  differentiation: string
  evidence_needed: string[]
  risk_level: ViralRisk
  similarity_risk: ViralRisk
  score: number
  recommended: boolean
}

export interface ViralReport {
  id: string
  workspace_id: string
  status: ViralStatus
  platform: string
  source_url: string | null
  title: string
  body: string
  author: string | null
  metrics: Record<string, number>
  viral_score: number | null
  tier: string | null
  score_breakdown: Record<string, unknown>
  signals: Record<string, unknown>
  gene_card: ViralGeneCard | null
  angles: ViralAngle[]
  recommended_angle_id: string | null
  selected_angle_id: string | null
  auto_generate: boolean
  content_id: string | null
  analyze_task_id: string | null
  angles_task_id: string | null
  draft_task_id: string | null
  error: Record<string, unknown> | null
  created_at: string
  updated_at: string
}

export interface ViralReportSummary {
  id: string
  status: ViralStatus
  platform: string
  title: string
  author: string | null
  viral_score: number | null
  tier: string | null
  content_id: string | null
  angles_count: number
  created_at: string
  updated_at: string
}

export interface ViralReportCreate {
  platform?: string
  source_url?: string
  title?: string
  body?: string
  author?: string
  metrics?: ViralMetrics
  auto_generate?: boolean
  instruction?: string
  target_chars?: number
}

export interface ViralLinkPreview {
  platform: string
  source_url: string
  final_url: string
  title: string
  body: string
  author: string | null
  metrics: Record<string, number>
  published_at: string | null
  confidence: 'HIGH' | 'MEDIUM' | 'LOW'
  warnings: string[]
  adapter: string
}

function demoReport(workspaceId: string, payload: ViralReportCreate): ViralReport {
  const now = new Date().toISOString()
  const title = payload.title ?? '（演示）爆款拆解'
  const body = payload.body ?? '演示模式不连接后端'
  return {
    id: `viral-demo-${Date.now()}`,
    workspace_id: workspaceId,
    status: 'DRAFT_READY',
    platform: payload.platform ?? 'generic',
    source_url: payload.source_url ?? null,
    title,
    body,
    author: payload.author ?? null,
    metrics: { ...(payload.metrics ?? {}) },
    viral_score: 78.5,
    tier: 'A',
    score_breakdown: { tier: 'A', confidence: 'HIGH', missing: [] },
    signals: { title_chars: title.length, paragraph_count: 3 },
    gene_card: {
      thesis: '（演示数据）先抛反常识判断，再用具体场景证明',
      hook: { type: '反常识', pattern: '先否定常识，再给场景', why_it_works: '让人想确认自己是不是被说中了' },
      structure: [
        { part: '钩子', role: '制造冲突', summary: '先抛反常识结论' },
        { part: '论据', role: '用场景证明', summary: '列出熟悉的生活场景' },
        { part: '收尾', role: '给出行动', summary: '让读者做一个具体改变' },
      ],
      emotion_triggers: ['被理解', '焦虑'],
      stance: '把注意力从工具转回判断本身',
      audience_tension: '知道很多方法却做不出结果',
      evidence_types: ['个人经历', '清单'],
      transferable_patterns: ['反常识开头 + 三个场景', '短句节奏', '结尾给具体动作'],
      non_replicable_factors: ['作者本身的身份背书'],
      risks: ['避免把个案说成普遍规律'],
    },
    angles: [
      { id: 'a1', title: '别再收藏方法了', angle: '从执行阻力切入', hook: '你收藏了几百个方法，为什么一个都没用上？', why_it_fits: '受众正被信息过载困住', differentiation: '把矛头从方法质量转向执行成本', evidence_needed: ['三组用户访谈'], risk_level: 'LOW', similarity_risk: 'LOW', score: 88, recommended: true },
      { id: 'a2', title: '真正的门槛是决策', angle: '从决策疲劳切入', hook: '你不是缺方法，你是缺一个不用再选的机会。', why_it_fits: '和原文立场相反，能形成讨论', differentiation: '提出反方视角', evidence_needed: ['决策疲劳研究'], risk_level: 'MEDIUM', similarity_risk: 'LOW', score: 76, recommended: false },
      { id: 'a3', title: '给刚入行的人一份减法清单', angle: '换人群：只讲新手最该砍掉的三件事', hook: '刚入行的人最该做的不是学更多，而是先删掉三件事。', why_it_fits: '人群更具体、更容易转发', differentiation: '换人群 + 可执行清单', evidence_needed: ['新手误区样本'], risk_level: 'LOW', similarity_risk: 'MEDIUM', score: 70, recommended: false },
    ],
    recommended_angle_id: 'a1',
    selected_angle_id: 'a1',
    auto_generate: true,
    content_id: null,
    analyze_task_id: null,
    angles_task_id: null,
    draft_task_id: null,
    error: null,
    created_at: now,
    updated_at: now,
  }
}

export function createViralReport(workspaceId: string, payload: ViralReportCreate): Promise<ViralReport> {
  return withDemo(
    () => http.post<ViralReport>(`${ws(workspaceId)}/viral-reports`, payload),
    () => demoReport(workspaceId, payload),
  )
}

export function listViralReports(workspaceId: string, limit = 30): Promise<ViralReportSummary[]> {
  return withDemo(
    () => http.get<ViralReportSummary[]>(`${ws(workspaceId)}/viral-reports?limit=${limit}`),
    () => [],
  )
}

export function getViralReport(workspaceId: string, reportId: string): Promise<ViralReport> {
  return withDemo(
    () => http.get<ViralReport>(`${ws(workspaceId)}/viral-reports/${reportId}`),
    () => demoReport(workspaceId, { title: '（演示）爆款拆解', body: '演示模式不连接后端' }),
  )
}

export function generateViralDraft(
  workspaceId: string,
  reportId: string,
  payload: { angle_id?: string; instruction?: string; target_chars?: number } = {},
): Promise<ViralReport> {
  return withDemo(
    () => http.post<ViralReport>(`${ws(workspaceId)}/viral-reports/${reportId}/generate`, payload),
    () => demoReport(workspaceId, { title: '（演示）换个角度重出', body: '演示模式不连接后端' }),
  )
}

function demoLinkPreview(url: string): ViralLinkPreview {
  return {
    platform: /xiaohongshu\.com|xhslink\.com/.test(url) ? 'xiaohongshu' : 'generic',
    source_url: url,
    final_url: url,
    title: '（演示）你收藏了几百个方法，为什么一个都没用上？',
    body: '你收藏了几百个方法，却一个都没用上。不是因为方法不好，而是因为收藏本身让你误以为自己在进步。',
    author: '演示作者',
    metrics: { likes: 12000, comments: 86, shares: 420, saves: 3500, age_hours: 12 },
    published_at: null,
    confidence: 'HIGH',
    warnings: [],
    adapter: 'demo',
  }
}

export function fetchViralLink(workspaceId: string, url: string): Promise<ViralLinkPreview> {
  return withDemo(
    () => http.post<ViralLinkPreview>(`${ws(workspaceId)}/viral-reports/fetch-link`, { url }),
    () => demoLinkPreview(url),
  )
}

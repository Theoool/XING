/** 与后端 `src/xing/schemas` 对齐的渲染层类型。
 *
 * 只声明界面真正用到的字段。多声明一个字段就多一处会过期的契约，
 * 而 TS 在运行时不会替我们验证它 —— 少写反而更安全。
 */

export type AssetType =
  | 'ARTICLE'
  | 'POST'
  | 'SCRIPT'
  | 'NOTE'
  | 'SUMMARY'
  | 'BRIEF'
  | 'TEMPLATE'
  | 'FAQ'
  | 'VARIANT'
  | 'AUDIO'

export type AssetKind = 'SOURCE' | 'DERIVED' | 'COMPOSED'
export type AssetStatus = 'DRAFT' | 'READY' | 'ARCHIVED'

export interface Workspace {
  id: string
  name: string
  status: string
  role?: 'OWNER' | 'ADMIN' | 'EDITOR' | 'VIEWER'
  permissions?: string[]
}

/** `GET /auth/me` 的 `workspaces` 是扁平结构：
 *  WorkspaceOut 的全部字段 + role + permissions（后端直接下发权限，
 *  避免前端按角色再算一遍导致「按钮能点但 403」）。 */
export type Membership = Workspace & { role: string; permissions?: string[] }

export interface Me {
  user: { id: string; email: string; display_name: string }
  workspaces: Membership[]
}

export interface AssetVersion {
  id: string
  version_number: number
  title?: string
  body: string
  metadata?: Record<string, unknown> | null
  change_summary?: string | null
  created_at: string
  created_by: string | null
}

export interface Asset {
  id: string
  title: string
  asset_type: AssetType
  asset_kind: AssetKind
  status: AssetStatus
  summary: string | null
  source_type: string
  source_ref: string | null
  parent_asset_id: string | null
  variant_group_id: string | null
  collection_id: string | null
  current_version_number: number
  created_at: string
  updated_at: string
  ready_at: string | null
  current_version?: AssetVersion | null
  tags?: string[]
}

export interface EventFeedItem {
  id: string
  source_type: string
  external_id: string
  title: string
  summary: string | null
  url: string | null
  source_published_at: string | null
  discovered_at: string
  rss_source_id: string | null
  source_platform?: string | null
  source_kind?: string | null
  fetch_status: string
}

export interface EventClue {
  id: string
  event_id: string
  tier: string
  kind: 'scene' | 'phrase' | null
  status: string
  /** 同一事件 0–2 条线索，0 为最推荐。 */
  clue_index: number
  pillar_id: string | null
  pillar_name: string | null
  headline: string | null
  angle: string | null
  evidence: string | null
  evidence_field: 'title' | 'summary' | 'full_text' | null
  confidence: number
  reason: string | null
}

export interface EventClueResult {
  event_id: string
  clues: EventClue[]
}

export interface HotTopic {
  event_id: string
  title: string
  summary: string | null
  url: string | null
  source_published_at: string | null
  discovered_at: string
  source_type?: string | null
  source_kind?: string | null
  freshness_score: number
  asset_match_score: number
  profile_match_score?: number
  strategy_match_score?: number
  style_match_score?: number
  personal_fit_score?: number
  final_score: number
  suitable: boolean
  fit_reason: string
  matched_asset_ids: string[]
  matched_terms: string[]
}

/** 同题聚合后的发现页线索。创意 ≠ 选题；线索 ≠ 选题。 */
export type LeadTier = 'topic' | 'material' | 'none'

/** 一条判定。tier 三档：能立项 / 只能当素材 / 与你无关。 */
export interface LeadVerdict {
  id?: string
  event_id?: string
  tier: LeadTier
  kind?: 'scene' | 'phrase' | null
  status?: 'NEW' | 'SAVED' | 'RESEARCHING' | 'TOPIC' | 'IGNORED'
  clue_index?: number

  pillar_id: string | null
  pillar_name: string | null
  /** 按标题规则改写过的标题；为空时退回原文标题。 */
  headline: string | null
  angle: string | null
  /** 必须是 title / summary 的原文子串，由后端校验；校验不过的判定不会返回。 */
  evidence: string | null
  evidence_field: 'title' | 'summary' | 'full_text' | null
  confidence: number
  reason: string | null
}

/**
 * 一条线索。事件粒度：一「条」可能合并了多家媒体对同一件事的报道。
 * 没有 verdict 表示还没读过，不等于不能写。
 */
export interface Lead {
  event_id: string
  title: string
  url: string | null
  summary: string | null
  source_names: string[]
  source_count: number
  published_at: string | null
  /** 覆盖度 × 时效，社媒热度只做放大器；热榜势头做温和修正。 */
  heat: number
  social: number
  /** 热榜势头（0~1，0.5 持平）；非热榜来源或缺少参照快照时为 null/缺省。 */
  momentum?: number | null
  profile_match_score?: number
  strategy_match_score?: number
  asset_match_score?: number
  style_match_score?: number
  match_reasons?: string[]
  context_missing?: boolean
  verdict: LeadVerdict | null
  /** 已展开成的选题；不为空时直接跳选题详情。 */
  researching_topic_id: string | null
}

export interface BriefPillar {
  id: string
  name: string
  share: number
  must_have: string[]
  must_not: string[]
  example_angles: string[]
}

/** 判据：把工作区配置编译成的可核对条件。对外展示，让用户知道机器拿什么尺子量。 */
export interface LeadBrief {
  version: string
  identity: string
  pillars: BriefPillar[]
  guards: string[]
  title_rules: Record<string, unknown>
  compiled_by: string
  created_at: string
}

export interface OpinionPoint {
  content_id: string
  title: string
  observed_at: string
  statement: string
  quote: string
}

export type OpinionTrend = 'STABLE' | 'SHIFT' | 'REVERSAL' | 'REFINEMENT'
export type OpinionChangeType = 'SHIFT' | 'REVERSAL' | 'REFINEMENT'

export interface OpinionCluster {
  cluster_key: string
  label: string
  summary: string
  point_count: number
  first_seen_at: string
  last_seen_at: string
  current_statement: string
  trend: OpinionTrend
}

export interface OpinionChange {
  cluster_key: string
  change_type: OpinionChangeType
  reason: string
  before: OpinionPoint
  after: OpinionPoint
}

export interface OpinionAnalysis {
  asset_ids: string[]
  clusters: OpinionCluster[]
  changes: OpinionChange[]
  points: OpinionPoint[]
  warnings: string[]
  recipe_run_id: string | null
  created_at: string
}

export interface ProfileEvidence {
  field?: string
  asset_id: string
  asset_title: string | null
  quote: string
  note?: string | null
  observed_at?: string | null
}

export interface Profile {
  id: string
  workspace_id?: string
  display_name: string
  headline: string | null
  bio?: string | null
  domain?: string | null
  positioning: string | null
  differentiation: string | null
  target_audience: string | null
  audience_pain: string | null
  business_goal: string | null
  voice: Record<string, unknown>
  current_version_number: number
  lock_version?: number
  created_at?: string
  updated_at: string
  evidence?: Record<string, ProfileEvidence[]> | ProfileEvidence[]
  evidence_gaps?: string[]
}

export interface BriefSection {
  heading: string
  purpose: string
  key_points: string[]
  evidence_refs: number[]
  est_chars: number
}

export interface Brief {
  working_title: string
  goal: string
  audience: string
  audience_state: string
  angle: string
  thesis: string
  keywords: string[]
  title_options: string[]
  hook: string
  outline: BriefSection[]
  story_beats: string[]
  style: string
  cta: string
  risks: string[]
  evidence_gaps: string[]
}

export interface Evidence {
  ref: number
  asset_id: string
  asset_title: string
  quote: string
  score?: number
}

export interface FactCheckItem {
  claim: string
  verdict: 'SUPPORTED' | 'CONFLICT' | 'UNVERIFIED'
  evidence_ref: number | null
  note: string
}

/** 与后端 `TaskOut` 一一对应。
 *
 *  ``status`` 必须列全七种：只写 PENDING/RUNNING/SUCCEEDED 这三种会让
 *  ``READY``（排队等 worker 领）被当成「已完成」，界面就会在任务其实
 *  还没开始时告诉用户「好了」。 */
export interface Task {
  id: string
  task_type: string
  status: 'PENDING' | 'READY' | 'RUNNING' | 'WAITING' | 'RETRYING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED'
  priority: number
  input: Record<string, unknown>
  output: Record<string, unknown> | null
  error: { code?: string; message?: string } | null
  depends_on: string[]
  dedup_key: string | null
  max_retries?: number
  available_at?: string
  started_at: string | null
  completed_at: string | null
  created_at: string
}

export interface Draft {
  asset_id: string
  brief_id: string
  title: string
  body: string
  chars: number
  fact_check: FactCheckItem[]
}

export interface Session {
  id: string
  goal: string
  audience: string
  format: string
  status: string
  idea_count: number
  accepted_count: number
  updated_at: string
  resolved_asset_count: number
  topic_id?: string | null
  research_mode?: 'ASSET' | 'TOPIC' | 'HYBRID' | string
}

export interface IdeaEvidence {
  signal_id: string
  asset_id: string
  asset_version: number
  quote: string
  title: string | null
  source_type?: 'CONTENT' | 'OPINION_STANCE' | string
  url?: string | null
}

export interface Idea {
  id: string
  session_id?: string
  rank?: number
  title: string
  one_liner: string
  thesis: string
  angle: string
  why_now: string
  why_you: string
  audience?: string
  format?: string
  type: string
  fit: number
  novelty: number
  risk: number
  effort: number
  status: 'PROPOSED' | 'SELECTED' | 'REJECTED'
  source_assets: { id: string; title: string }[]
  source_asset_ids?: string[]
  evidence_refs?: IdeaEvidence[]
  basis?: Record<string, unknown>
  asset_gap?: Record<string, unknown> | null
}

export interface Recommendation {
  source: 'ASSET' | 'MATCH' | 'HOT'
  id: string
  source_id: string
  title: string
  summary: string | null
  score: number
  fit_score?: number
  momentum_score?: number
  tier: string
  action: 'PROMOTE' | 'RESEARCH' | 'OBSERVE' | 'SAVE'
  reasons: string[]
  promoted_topic_id: string | null
  event_id: string | null
  verdict_id?: string | null
  verdict_status?: 'NEW' | 'SAVED' | 'RESEARCHING' | 'TOPIC' | 'IGNORED' | null
}

export interface AssetPipeline {
  assets_total: number
  assets_with_body: number
  assets_with_atoms: number
  atoms_total: number
  missing_atom_count: number
  missing_atom_asset_ids: string[]
  asset_sessions: number
  asset_signals: number
  asset_ideas: number
  latest_session_id: string | null
  latest_session_status: string | null
  default_audience: string | null
  default_goal: string | null
}

export interface AssetCandidate {
  id: string
  session_id: string
  title: string
  one_liner: string
  thesis: string
  angle: string
  why_now: string
  audience: string
  fit_score: number
  novelty_score: number
  risk_score: number
  effort_score: number
  score: number
  signal_types: string[]
  evidence_count: number
  source_assets: { id: string; title: string }[]
  status: string
  promoted_topic_id: string | null
}

export interface CreativeSignal {
  id: string
  signal_type: string
  text: string
  confidence: number
  evidences: { asset_id: string; asset_version: number; quote: string; title: string | null; source_type?: string; url?: string | null }[]
  created_at: string
}


/** 导入接口返回：资产 + 建了多少块索引。 */
export interface ImportedAsset {
  asset: Asset
  chunks: number
}

export type ImportJobKind = 'URL_BATCH' | 'FILE_BATCH' | 'ZIP' | 'OPML' | 'RSS_ITEMS'
export type ImportJobStatus = 'QUEUED' | 'RUNNING' | 'COMPLETED' | 'PARTIAL' | 'FAILED' | 'CANCELLED'
export type ImportItemStatus = 'PENDING' | 'RUNNING' | 'SUCCEEDED' | 'SKIPPED' | 'FAILED' | 'CANCELLED'
export type ImportSourceKind = 'URL' | 'FILE' | 'RSS_FEED' | 'RSS_ITEM'

/** 批量导入条目。``result``/``meta`` 是开放结构：不同来源携带的字段不同。 */
export interface ImportJobItem {
  id: string
  job_id: string
  source_kind: ImportSourceKind
  source_ref: string
  title: string | null
  status: ImportItemStatus
  content_id: string | null
  mime: string | null
  size_bytes: number | null
  sha256: string | null
  meta: Record<string, unknown>
  result: Record<string, unknown> | null
  error_code: string | null
  error_message: string | null
  attempt: number
  task_id: string | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface ImportJob {
  id: string
  workspace_id: string
  kind: ImportJobKind
  status: ImportJobStatus
  created_by: string
  source_name: string | null
  options: Record<string, unknown>
  total_items: number
  succeeded_items: number
  skipped_items: number
  failed_items: number
  cancelled_items: number
  started_at: string | null
  finished_at: string | null
  cancelled_at: string | null
  created_at: string
  updated_at: string
}

export interface ImportJobDetail extends ImportJob {
  items: ImportJobItem[]
}

/** 回收站条目：比普通资产多删除时间与剩余天数。 */
export interface TrashedAsset extends Asset {
  deleted_at: string
  deleted_by: string | null
  expires_at: string
  days_left: number
}

export interface Collection {
  id: string
  name: string
  description: string | null
  kind: 'SERIES' | 'PROJECT' | 'CLIENT' | 'TOPIC'
  status: 'ACTIVE' | 'ARCHIVED'
  created_at: string
  updated_at: string
}

export interface WorkspaceMember {
  user_id: string
  email: string
  display_name: string
  avatar_url: string | null
  role: 'OWNER' | 'ADMIN' | 'EDITOR' | 'VIEWER'
  joined_at: string
}

export interface WorkspaceInvite {
  id: string
  email: string
  role: 'ADMIN' | 'EDITOR' | 'VIEWER'
  created_at: string
  expires_at: string
}

export interface CreatedInvite {
  invite: WorkspaceInvite
  link: string
}

export interface RecipeVersion {
  version: number
  definition: Record<string, unknown>
  input_schema: Record<string, unknown>
  output_schema: Record<string, unknown>
  prompt_fragments: Record<string, unknown>
  tool_allowlist: string[]
  model_policy: Record<string, unknown>
  budget: Record<string, unknown>
  created_at: string
}

export interface Recipe {
  key: string
  name: string
  description: string
  status: string
  current_version: number
  workspace_id: string | null
  version: RecipeVersion
}

export interface ToolVersion {
  version: number
  input_schema: Record<string, unknown>
  output_schema: Record<string, unknown>
  handler_key: string
  timeout_ms: number
  cost_policy: Record<string, unknown>
  created_at: string
}

export interface Tool {
  key: string
  name: string
  description: string
  kind: string
  side_effect: string
  status: string
  current_version: number
  workspace_id: string | null
  version: ToolVersion
}

/** 知识库文件（预签名上传的对象，不等于内容资产）。 */
export interface KnowledgeAsset {
  id: string
  filename: string
  mime: string
  size_bytes: number
  sha256: string | null
  status: 'PENDING' | 'PARSING' | 'READY' | 'FAILED'
  error: string | null
  char_count: number
  created_at: string
  updated_at: string
}

export interface PresignResult {
  asset_id: string
  upload_url: string
  headers: Record<string, string>
  expires_in: number
  storage_key: string
}


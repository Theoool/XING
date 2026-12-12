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
  user: { id: string; email: string; display_name: string | null }
  workspaces: Membership[]
}

export interface AssetVersion {
  id: string
  version_number: number
  body: string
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

export interface HotTopic {
  event_id: string
  title: string
  summary: string | null
  url: string | null
  source_published_at: string | null
  discovered_at: string
  freshness_score: number
  asset_match_score: number
  final_score: number
  suitable: boolean
  fit_reason: string
  matched_asset_ids: string[]
  matched_terms: string[]
}

/** 同题聚合后的发现页线索。创意 ≠ 选题；线索 ≠ 选题。 */
export interface LeadCluster {
  id: string
  title: string
  summary: string | null
  representative_event_id: string | null
  evidence_url: string | null
  event_count: number
  source_count: number
  platform_count: number
  source_names: string[]
  platforms: string[]
  heat_ranks: Record<string, number>
  first_seen_at: string
  last_seen_at: string
  hot_score: number
  coverage_score: number
  social_score: number
  velocity_score: number
  freshness_score: number
  asset_match_score: number
  strategy_match_score: number
  profile_match_score: number
  relevance_score: number
  match_score: number
  rank_score: number
  match_tier: 'STRONG' | 'EXPLORE' | 'NONE'
  suitable: boolean
  fit_reason: string
  matched_asset_ids: string[]
  matched_terms: string[]
  already_researched: boolean
  topic_id: string | null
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
  skill_run_id: string | null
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

export interface SkillVersion {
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

export interface Skill {
  key: string
  name: string
  description: string
  status: string
  current_version: number
  workspace_id: string | null
  version: SkillVersion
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

/** 与后端 pydantic 契约一一对应的类型。字段名不改写 —— 改名等于再维护一套映射。 */

export type TopicStatus =
  | 'CANDIDATE'
  | 'RECOMMENDED'
  | 'SELECTED'
  | 'REJECTED'
  | 'EXPIRED'
  | 'USED'

export type TaskStatus =
  | 'PENDING'
  | 'READY'
  | 'RUNNING'
  | 'RETRYING'
  | 'SUCCEEDED'
  | 'FAILED'
  | 'CANCELLED'

export interface Workspace {
  id: string
  name: string
  status: string
  created_by: string
  created_at: string
  updated_at: string
}

/** 工作区 + 我在其中的角色与权限。
 *
 * 权限是服务端下发的（不是前端按 role 再算一遍）：两边各存一张表迟早会漂移，
 * 而漂移的表现是「按钮能点，点了 403」。
 */
export interface WorkspaceMembership extends Workspace {
  role: 'OWNER' | 'ADMIN' | 'EDITOR' | 'VIEWER'
  permissions: string[]
}

export interface AuthUser {
  id: string
  email: string
  display_name: string
  avatar_url: string | null
  email_verified_at: string | null
  status: string
  created_at: string
}

export interface Me {
  user: AuthUser
  workspaces: WorkspaceMembership[]
}

export interface AuthSession {
  id: string
  auth_method: 'password' | 'github'
  user_agent: string | null
  ip: string | null
  created_at: string
  last_seen_at: string
  expires_at: string
  current: boolean
}

export interface AuthProviders {
  password: boolean
  github: boolean
}

export interface SearchQuery {
  query?: string
  purpose?: string
}

export interface EvidenceRef {
  event_id: string
  role?: string
  weight?: number
}

/** 展开阶段只有前五个字段，深入后补齐后半部分。stage 是判别式。 */
export interface TopicBrief {
  stage?: 'EXPANDED' | 'DEEPENED'
  angle?: string
  audience?: string
  thesis?: string
  why_now?: string
  seed_grounded?: boolean
  run_id?: string
  differentiator?: string
  outline?: string[]
  counterpoints?: string[]
  evidence_refs?: EvidenceRef[]
  score_reason?: string
  deepened_at?: string
  search?: {
    provider?: string
    degraded?: boolean
    doc_count?: number
    evidence_count?: number
    rejected_quotes?: number
    queries?: SearchQuery[]
    run_id?: string
  }
  /** 这个切面建立在哪些真实舆论立场上（展开阶段写入）。 */
  stances?: {
    label: string
    camp: string
    claim: string
    audience: string
  }[]
  /** 舆论检测结论：未通过（UNGROUNDED）的候选已经是 REJECTED，不可选。 */
  opinion?: {
    checked?: boolean
    verdict?: 'GROUNDED' | 'WEAK' | 'UNGROUNDED'
    reason?: string
    audience_identified?: boolean
    overlap_with?: number[]
    checked_at?: string
    coverage?: {
      doc_count?: number
      source_count?: number
      stance_count?: number
      camp_counts?: Record<string, number>
      missing_camps?: string[]
    }
  }
  /** 采集留痕：补了几轮、补了什么、补完还缺什么（展开阶段写入）。 */
  sources?: {
    provider?: string
    doc_count?: number
    stance_count?: number
    supplement?: {
      rounds?: number
      queries?: string[]
      new_docs?: number
      new_stances?: number
      duplicate_stances?: number
      missing_before?: string[]
      missing_after?: string[]
    }
  }
}

export interface Topic {
  id: string
  /** 产出这条候选的展开任务：取证过程按它查。 */
  seed_task_id: string | null
  primary_event_id: string | null
  title: string
  description: string | null
  status: TopicStatus
  trend_score: number | null
  relevance_score: number | null
  potential_score: number | null
  risk_score: number | null
  discovered_at: string
  selected_at: string | null
  brief: TopicBrief | null
}

export interface Task {
  id: string
  task_type: string
  status: TaskStatus
  priority: number
  input: Record<string, unknown>
  output: Record<string, unknown> | null
  error: { code?: string; message?: string; reason?: string } | null
  depends_on: string[]
  dedup_key: string | null
  started_at: string | null
  completed_at: string | null
  created_at: string
}

export interface ContentVersion {
  id: string
  version_number: number
  title: string
  body: string
  metadata: Record<string, unknown>
  change_summary: string | null
  created_by: string | null
  created_at: string
}

export interface Content {
  id: string
  topic_id: string | null
  decision_id: string | null
  title: string
  content_type: string
  status: string
  current_version_number: number
  lock_version: number
  created_at: string
  updated_at: string
  /** 有一条 CONTENT 阶段的 PENDING 审批在等人处理。不是状态值，是旁注。 */
  pending_approval?: boolean
  current_version: ContentVersion | null
}

/** 资产工作台的资产视图。它复用 content 主表，但字段比旧 Content 更完整。 */
export interface Asset {
  id: string
  topic_id: string | null
  decision_id: string | null
  title: string
  asset_type: string
  asset_kind: string
  summary: string | null
  content_type: string
  status: string
  visibility: string
  language: string
  source_type: string
  source_ref: string | null
  parent_asset_id: string | null
  collection_id: string | null
  ready_at: string | null
  ready_by: string | null
  current_version_number: number
  lock_version: number
  created_at: string
  updated_at: string
  current_version: ContentVersion | null
}

export interface AssetCreate {
  title: string
  body?: string | null
  asset_type?: string
  asset_kind?: string
  summary?: string | null
  source_type?: string
  source_ref?: string | null
  parent_asset_id?: string | null
  collection_id?: string | null
  visibility?: string
  language?: string
}

export interface ContentTag {
  id: string
  dimension: string
  name: string
  description: string | null
  parent_id: string | null
  status: string
  created_at: string
  updated_at: string
}

export interface AssetTag {
  id: string
  dimension: string
  name: string
  description: string | null
  confidence: number
  source: string
}

export interface Collection {
  id: string
  name: string
  description: string | null
  kind: string
  status: string
  created_at: string
  updated_at: string
}

export interface AssetVariantCreate {
  title?: string | null
  asset_type: string
  body?: string | null
  collection_id?: string | null
}

export interface AssetImportOut {
  asset: Asset
  chunks: number
}

export interface ExternalEvent {
  id: string
  source_type: string
  external_id: string
  title: string
  summary: string | null
  url: string | null
  source_published_at: string | null
  discovered_at: string
}

export interface Approval {
  id: string
  content_id: string
  stage: string
  status: string
  reviewer_id: string | null
  comment: string | null
  decided_at: string | null
  created_at: string
}

/** 审核 Agent 写进 tasks.output 的判定。 */
export interface ReviewVerdict {
  verdict: 'PASS' | 'FAIL'
  score: number
  issues: string[]
}

/** 后端派生的链路相位。与 docs/TOPIC_PIPELINE.md §1 的七环对应。 */
export type ServerChainPhase =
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

export type ChainStepStatus =
  | 'PENDING'
  | 'WAITING'
  | 'QUEUED'
  | 'RUNNING'
  | 'RETRYING'
  | 'DONE'
  | 'FAILED'
  | 'CANCELLED'
  | 'SKIPPED'

/** 一步的状态。status 是执行事实，retryable 是「能不能点重跑」。 */
export interface ChainStep {
  key: string
  label: string
  status: ChainStepStatus
  task_id: string | null
  error: { code?: string; message?: string } | null
  retryable: boolean
  /** WAITING 时已等了多久（秒）。后端算，因为「排队」和「没人来领」只能靠时长区分。 */
  waiting_s: number | null
}

/** GET /topics/{id}/chain：链路的唯一真相。 */
export interface ChainStatus {
  topic_id: string
  seed_task_id: string | null
  phase: ServerChainPhase
  steps: ChainStep[]
  content_id: string | null
  review: ReviewVerdict | null
  can_select: boolean
  select_blocked_reason: string | null
  failed_step: string | null
  /** 存活 worker 数。0 表示没人在消费队列：WAITING 不会自己往前走。null = 未知。 */
  workers_online: number | null
}

/** GET /workspaces/{ws}/queue/status：队列堆了多少，以及有没有人在消费。 */
export interface QueueStatus {
  /** 存活 worker 数。null = 心跳读不到（Redis 不可用），此时 stalled 不下结论。 */
  workers_online: number | null
  queued: number
  running: number
  oldest_wait_s: number | null
  stalled: boolean
}

export interface Strategy {
  id: string
  workspace_id: string
  name: string
  status: 'DRAFT' | 'ACTIVE' | 'PAUSED' | 'ARCHIVED'
  current_version_number: number
  lock_version: number
  created_at: string
  updated_at: string
  current_version: StrategyVersion
}

/** 不可变快照。改配置 = 新增一条，不是原地修改。 */
export interface StrategyVersion {
  id: string
  version_number: number
  strategy_config: Record<string, unknown>
  change_summary: string | null
  created_by: string
  created_at: string
}

/** 历史列表条目多一个 is_current：哪一版正在生效由服务端判定，前端不自己比。 */
export interface StrategyVersionHistoryItem extends StrategyVersion {
  is_current: boolean
}

/** 「我是谁」的十个字段。与 `schemas/profile.py::ProfileFields` 逐项对应。 */
export interface IpProfileFields {
  display_name: string
  headline: string | null
  bio: string | null
  domain: string | null
  positioning: string | null
  differentiation: string | null
  target_audience: string | null
  audience_pain: string | null
  business_goal: string | null
  voice: Record<string, unknown>
}

/** 不可变快照 —— 改档案等于新增一条，不是原地修改。 */
export interface IpProfileVersion {
  id: string
  version_number: number
  snapshot: Record<string, unknown>
  change_summary: string | null
  created_by: string
  created_at: string
}

export interface IpProfileVersionHistoryItem extends IpProfileVersion {
  is_current: boolean
}

/** 当前档案：字段取自主表（当前版本的物化投影）。 */
export interface IpProfile extends IpProfileFields {
  id: string
  workspace_id: string
  current_version_number: number
  lock_version: number
  created_at: string
  updated_at: string
  current_version: IpProfileVersion
}

/** `GET /ip-profiles/current`：档案 + 在用支柱，一个加载点。 */
export interface IpProfileDetail extends IpProfile {
  pillars: ContentPillar[]
}

/** 内容支柱。`weight` 是 Decimal，后端序列化成字符串（"0.500"）。 */
export interface ContentPillar {
  id: string
  name: string
  description: string | null
  weight: string
  status: 'ACTIVE' | 'ARCHIVED'
  created_at: string
}

export interface Page<T> {
  items: T[]
  next_cursor: string | null
}

export const TOPIC_STATUS_LABEL: Record<string, string> = {
  CANDIDATE: '候选',
  RECOMMENDED: '推荐',
  SELECTED: '已选定',
  REJECTED: '已否决',
  EXPIRED: '已过期',
  USED: '已使用',
}

export const TASK_STATUS_LABEL: Record<TaskStatus, string> = {
  PENDING: '等待依赖',
  READY: '待领取',
  RUNNING: '执行中',
  RETRYING: '重试中',
  SUCCEEDED: '成功',
  FAILED: '失败',
  CANCELLED: '已取消',
}

export const TASK_TYPE_LABEL: Record<string, string> = {
  expand_topics: '展开选题',
  check_opinion: '舆论检测',
  score_topics: '选题评分',
  deepen_topic: '深入选题',
  write_content: '撰写正文',
  review_content: '审核内容',
  plan_content: '规划内容',
  research_topic: '调研',
}

/** 内容主状态只有 3 个值。「待审」不在状态里，看 approvals 有无 PENDING。 */
export const CONTENT_STATUS_LABEL: Record<string, string> = {
  DRAFT: '草稿',
  READY: '已定稿',
  ARCHIVED: '已归档',
}

export const TERMINAL_TASK_STATUS: TaskStatus[] = ['SUCCEEDED', 'FAILED', 'CANCELLED']

/* ── 取证轨迹 ──────────────────────────────────────────────────────
   一个任务「怎么做的」。四段各自独立：规划、检索、立场、模型步骤。 */

export type SourceKind = 'MEDIA' | 'UGC' | 'OFFICIAL' | 'VESTED' | 'UNKNOWN'

export type TraceLayer = 'MEDIA' | 'DISCUSSION' | 'SUPPLEMENT'

export interface TraceDoc {
  rank: number
  title: string
  url: string | null
  domain: string | null
  source_kind: SourceKind
  /** 命中的分类规则：`domain:zhihu.com` / `suffix:.gov.cn` / `unclassified` */
  kind_rule: string
  published_at: string | null
  kept: boolean
  drop_reason: 'EXCLUDED_PREVIOUS_ROUND' | 'DUPLICATE' | 'OVER_LIMIT' | null
  /** 按今天的分类表重算，仅在它与 `source_kind` 不一致时给出。
   *  轨迹是当时的快照，这个字段回答「规则变过之后会怎么判」。 */
  source_kind_now: SourceKind | null
  /** 现在会命中的规则（如 `pattern:lawyer`）。结论不告诉你该改哪一行，规则才告诉。 */
  kind_rule_now: string | null
}

export interface TraceQuery {
  seq: number
  layer: TraceLayer
  query: string
  target: string | null
  provider: string
  options: {
    topic?: string | null
    time_range?: string | null
    include_domains?: string[]
    exclude_domains?: string[]
  }
  status: 'OK' | 'EMPTY' | 'ERROR'
  latency_ms: number
  result_count: number
  new_count: number
  error: string | null
  docs: TraceDoc[]
}

export interface TraceRound {
  round: number
  queries: TraceQuery[]
  query_count: number
  result_count: number
  new_count: number
  source_mix: Partial<Record<SourceKind, number>>
}

export interface TraceStep {
  step_no: number
  call_seq: number
  purpose: string
  status: string
  model: string
  latency_ms: number | null
  input_tokens: number
  output_tokens: number
  cost: number
  system: string | null
  prompt: string | null
  response: string | null
  error: string | null
  truncated: boolean
}

export interface TraceStance {
  id: string
  label: string
  camp: string
  claim: string
  audience: string
  quote: string
  source_kind: SourceKind
  domain: string | null
  url: string | null
  title: string | null
}

export interface TaskTrace {
  task_id: string
  task_type: string
  status: TaskStatus
  attempt: number
  dedup_key: string | null
  created_at: string
  started_at: string | null
  completed_at: string | null
  error: { code?: string; message?: string } | null
  input: Record<string, unknown>
  output: Record<string, unknown> | null
  run_id: string | null
  agent: string | null
  goal: string | null
  run_status: string | null
  rounds: TraceRound[]
  steps: TraceStep[]
  stances: TraceStance[]
  summary: {
    query_count: number
    doc_count: number
    kept_count: number
    stance_count: number
    source_mix: Partial<Record<SourceKind, number>>
    ugc_ratio: number
  }
}

export const SOURCE_KIND_LABEL: Record<SourceKind, string> = {
  MEDIA: '媒体',
  UGC: '用户发言',
  OFFICIAL: '官方',
  VESTED: '利益相关',
  UNKNOWN: '未分类',
}

export const SOURCE_KIND_HINT: Record<SourceKind, string> = {
  MEDIA: '有人在编辑，但不是在表达自己的处境',
  UGC: '一个个具体的人在说话，带互动量',
  OFFICIAL: '政府、法院、统计、高校等机构口径',
  VESTED: '律所、厂商、咨询、公关稿，立场与生意绑定',
  UNKNOWN: '没认出域名，或能认出但不属于上面任何一类',
}

export const TRACE_LAYER_LABEL: Record<TraceLayer, string> = {
  MEDIA: '媒体层',
  DISCUSSION: '讨论层',
  SUPPLEMENT: '补采',
}

export const DROP_REASON_LABEL: Record<string, string> = {
  EXCLUDED_PREVIOUS_ROUND: '上一轮已有',
  DUPLICATE: '与本轮重复',
  OVER_LIMIT: '超出材料上限',
}

/* ---------------------------------------------------------------- 知识库 */

export type KnowledgeAssetStatus = 'PENDING' | 'PARSING' | 'READY' | 'FAILED'

export interface KnowledgeAsset {
  id: string
  filename: string
  mime: string
  size_bytes: number
  /** 提交前为 null：摘要由服务端在 commit 时读一遍对象算出。 */
  sha256: string | null
  status: KnowledgeAssetStatus
  /** 解析失败的可读原因（「可能是扫描件」这类），成功时为 null。 */
  error: string | null
  char_count: number
  created_at: string
  updated_at: string
}

export interface AssetTicket {
  asset_id: string
  upload_url: string
  /** 必须原样带给对象存储：Content-Type 进了签名。 */
  headers: Record<string, string>
  expires_in: number
  storage_key: string
}

export interface AssetCommit {
  asset: KnowledgeAsset
  /** true = 这个文件之前传过，返回的是既有资产，没有重新解析。 */
  duplicate: boolean
}

export type KnowledgeItemKind =
  | 'EXPERIENCE'
  | 'KNOWLEDGE'
  | 'OPINION'
  | 'CASE'
  | 'PRODUCT'
  | 'BRAND'

/** 列表条目只有开头：一份十万字的文档不该出现在列表响应里。 */
export interface KnowledgeItemBrief {
  id: string
  /** 导入资料来的条目有值；自己写的内容里抽出的原子为 null。 */
  asset_id: string | null
  /** 内容原子的来源内容 id（与 asset_id 二选一）。 */
  source_asset_id: string | null
  kind: KnowledgeItemKind
  title: string | null
  excerpt: string
  char_count: number
  confirmed_by_user: boolean
  visibility: 'PRIVATE' | 'WORKSPACE' | 'PUBLIC'
  created_at: string
}

export interface KnowledgeItem extends Omit<KnowledgeItemBrief, 'excerpt' | 'char_count'> {
  body: string
  confidence: number
  updated_at: string
}

export const ITEM_KIND_LABEL: Record<KnowledgeItemKind, string> = {
  EXPERIENCE: '经历',
  KNOWLEDGE: '知识',
  OPINION: '观点',
  CASE: '案例',
  PRODUCT: '产品',
  BRAND: '品牌',
}

export const ITEM_KIND_HINT: Record<KnowledgeItemKind, string> = {
  EXPERIENCE: '我亲手做过、亲历过的事',
  KNOWLEDGE: '学到的方法、模型、结论',
  OPINION: '我的判断，可能与主流不同',
  CASE: '具体项目/公司/人的经过与结果',
  PRODUCT: '我做的或我在用的东西',
  BRAND: '对外一致的表达与边界',
}

export const ASSET_STATUS_LABEL: Record<KnowledgeAssetStatus, string> = {
  PENDING: '排队中',
  PARSING: '解析中',
  READY: '可检索',
  FAILED: '解析失败',
}

/** 对话与简报。
 *
 * 简报是一份**可以被人改的文档**，不是写作的中间产物 —— 所以它在前端是
 * 一等对象（BriefCard 直接渲染、可直接编辑），而不是埋在正文里的元数据。
 */

export type ConversationKind = 'DRAFT' | 'REVISE' | 'ASK'
export type ConversationStatus = 'OPEN' | 'ARCHIVED'
export type MessageRole = 'user' | 'assistant' | 'system'
export type MessageKind = 'TEXT' | 'BRIEF' | 'SEGMENT' | 'NOTICE'

export interface BriefSection {
  heading: string
  /** 这一节要解决读者的什么疑问（不是「这一节讲什么」）。 */
  purpose: string
  key_points: string[]
  /** 指向正文里的 ``[n]``。空数组是合法的：过渡段不需要证据。 */
  evidence_refs: number[]
  est_chars: number
}

export interface BriefDoc {
  working_title: string
  goal: string
  audience: string
  audience_state: string
  angle: string
  thesis: string
  keywords: string[]
  /** 8~12 个候选标题。只要 3 个时模型会给 3 个同构说法。 */
  title_options: string[]
  hook: string
  outline: BriefSection[]
  story_beats: string[]
  style: string
  cta: string
  /** 哪里可能夸大 / 触及敏感类目 / 缺授权。 */
  risks: string[]
  /** 材料和缺口。显式承认缺什么，比要求「不要编」有效。 */
  evidence_gaps: string[]
}

export interface Conversation {
  id: string
  content_id: string | null
  topic_id: string | null
  kind: ConversationKind
  scope_type: "WORKSPACE" | "ASSET" | null
  scope_id: string | null
  title: string | null
  status: ConversationStatus
  current_brief_message_id: string | null
  created_at: string
  updated_at: string
}

export interface ConversationMessage {
  id: string
  role: MessageRole
  kind: MessageKind
  content: string
  metadata: {
    brief?: BriefDoc
    source?: 'human'
    edited_by?: string
    change_summary?: string | null
    run_id?: string
    error?: string
    [key: string]: unknown
  }
  task_id: string | null
  created_at: string
}

export interface ConversationDetail {
  conversation: Conversation
  messages: ConversationMessage[]
  has_more: boolean
  current_brief: BriefDoc | null
}

export interface AskCitation {
  n: number
  source_type: 'CONTENT' | 'KNOWLEDGE'
  source_id: string
  title: string
  snippet: string
  chunk_id: string
  score: number
}

export interface AskSendOut {
  user_message: ConversationMessage
  assistant_message: ConversationMessage
}

/** 排产结果。前端拿 task_id 去订阅进度。 */
export interface TaskRef {
  task_id: string
  dedup_key: string | null
}

/** 版本里存的段落快照（由服务端切分，前端只负责渲染与回传 hash）。
 *
 * 坐标必须来自服务端：前端自己切一份，两份规则稍有差别就会让「改第三段」
 * 落到第四段上，而两边都不会报错。
 */
export interface SegmentSnapshot {
  index: number
  kind: 'heading' | 'paragraph' | 'list' | 'quote' | 'code' | 'table' | 'rule' | string
  hash: string
  text: string
}

/** 正文里被选中、准备改写的一段。
 *
 * ``ordinal`` 是用户看到的「第几段」（跳过标题），``index`` 是切分器里的下标。
 * 两个都要带：前者给人看，后者给服务端定位。
 */
export interface FocusSegment {
  index: number
  ordinal: number
  hash: string
  version: number
}

/** 从版本 metadata 里取段落快照。没有快照（旧版本）时返回空数组。 */
export function segmentsOf(version: ContentVersion | null | undefined): SegmentSnapshot[] {
  const raw = version?.metadata?.segments
  if (!Array.isArray(raw)) return []
  return raw.filter(
    (row): row is SegmentSnapshot =>
      !!row &&
      typeof row === 'object' &&
      typeof (row as SegmentSnapshot).text === 'string' &&
      typeof (row as SegmentSnapshot).hash === 'string' &&
      typeof (row as SegmentSnapshot).index === 'number',
  )
}

export interface Member {
  user_id: string
  email: string
  display_name: string
  avatar_url: string | null
  role: 'OWNER' | 'ADMIN' | 'EDITOR' | 'VIEWER'
  joined_at: string
}

export interface Invite {
  id: string
  email: string
  role: string
  created_at: string
  expires_at: string
}

export interface InviteCreated {
  invite: Invite
  /** 只在创建时返回一次；库里只有 token 的哈希。 */
  link: string
}

export interface InviteAccepted {
  workspace_id: string
  role: string
  outcome: string
}

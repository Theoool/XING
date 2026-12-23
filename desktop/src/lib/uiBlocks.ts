/** Agent 输出 UI block（v1）：运行时校验 + `@json-render/vue` spec 适配。
 *
 * 契约真源在后端 `src/xing/schemas/agent_ui.py`：
 *   { id, kind, v: 1, title?, props }
 * 这里只做「前端再校验一遍 + 包成 spec 树」，渲染交给 `@json-render/vue` 的 <Renderer>。
 * 未知 kind / 字段不对 → 整块丢弃（不报错、不空白；文本回答照常可读）。
 */

export type AgentBlockKind = 'sources' | 'asset_list' | 'task_list' | 'approval_card'

export interface SourceItem {
  type: string
  id: string
  n?: number | null
  title?: string | null
  label?: string | null
  snippet?: string | null
}

export interface SourcesProps {
  items: SourceItem[]
  truncated?: boolean
}

export interface AssetItem {
  id: string
  title: string
  snippet?: string | null
  kind?: string | null
  score?: number | null
}

export interface AssetListProps {
  items: AssetItem[]
  total?: number | null
  truncated?: boolean
}

export interface TaskItem {
  id: string
  task_type: string
  status: string
  created_at?: string | null
}

export interface TaskListProps {
  items: TaskItem[]
  truncated?: boolean
}

export interface ApprovalCall {
  tool: string
  args: Record<string, unknown>
  summary?: string | null
}

export type ApprovalState = 'pending' | 'approved' | 'rejected'

export interface ApprovalCardProps {
  run_id: string
  question: string
  calls: ApprovalCall[]
  state: ApprovalState
}

interface BlockOf<K extends AgentBlockKind, P> {
  id: string
  kind: K
  v: 1
  title?: string | null
  props: P
}

export type SourcesBlock = BlockOf<'sources', SourcesProps>
export type AssetListBlock = BlockOf<'asset_list', AssetListProps>
export type TaskListBlock = BlockOf<'task_list', TaskListProps>
export type ApprovalCardBlock = BlockOf<'approval_card', ApprovalCardProps>

export type AgentBlock = SourcesBlock | AssetListBlock | TaskListBlock | ApprovalCardBlock

/** 与 `@json-render/vue` catalog 的组件名一一对应（见 components/agent/blockCatalog.ts）。 */
export const BLOCK_TYPE: Record<AgentBlockKind, string> = {
  sources: 'Sources',
  asset_list: 'AssetList',
  task_list: 'TaskList',
  approval_card: 'ApprovalCard',
}

export const BLOCK_STACK_TYPE = 'BlockStack'
export const MAX_BLOCKS_PER_MESSAGE = 6
const MAX_ITEMS = 12
const MAX_TEXT = 400

/** 一条消息一棵 spec 树（json-render 的扁平 element map）。 */
export interface UiSpecElement {
  type: string
  props: Record<string, unknown>
  children?: string[]
}

export interface UiSpec {
  root: string
  elements: Record<string, UiSpecElement>
}

const ROOT_KEY = 'blocks'

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v)
const str = (v: unknown): string | null => (typeof v === 'string' ? v.slice(0, MAX_TEXT) : null)
const num = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null
const flag = (v: unknown): boolean => v === true

function parseSourcesProps(raw: unknown): SourcesProps | null {
  if (!isObj(raw) || !Array.isArray(raw.items)) return null
  const items: SourceItem[] = []
  for (const row of raw.items.slice(0, MAX_ITEMS)) {
    if (!isObj(row) || typeof row.type !== 'string' || typeof row.id !== 'string') continue
    items.push({
      type: row.type,
      id: row.id,
      n: num(row.n),
      title: str(row.title),
      label: str(row.label),
      snippet: str(row.snippet),
    })
  }
  if (!items.length) return null
  return { items, truncated: flag(raw.truncated) }
}

function parseAssetListProps(raw: unknown): AssetListProps | null {
  if (!isObj(raw) || !Array.isArray(raw.items)) return null
  const items: AssetItem[] = []
  for (const row of raw.items.slice(0, MAX_ITEMS)) {
    if (!isObj(row) || typeof row.id !== 'string' || typeof row.title !== 'string') continue
    items.push({
      id: row.id,
      title: row.title,
      snippet: str(row.snippet),
      kind: str(row.kind),
      score: num(row.score),
    })
  }
  if (!items.length) return null
  return { items, total: num(raw.total), truncated: flag(raw.truncated) }
}

function parseTaskListProps(raw: unknown): TaskListProps | null {
  if (!isObj(raw) || !Array.isArray(raw.items)) return null
  const items: TaskItem[] = []
  for (const row of raw.items.slice(0, MAX_ITEMS)) {
    if (!isObj(row) || typeof row.id !== 'string') continue
    if (typeof row.task_type !== 'string' || typeof row.status !== 'string') continue
    items.push({
      id: row.id,
      task_type: row.task_type,
      status: row.status,
      created_at: str(row.created_at),
    })
  }
  if (!items.length) return null
  return { items, truncated: flag(raw.truncated) }
}

function parseApprovalCardProps(raw: unknown): ApprovalCardProps | null {
  if (!isObj(raw) || typeof raw.run_id !== 'string' || typeof raw.question !== 'string') return null
  if (!Array.isArray(raw.calls)) return null
  const calls: ApprovalCall[] = []
  for (const row of raw.calls.slice(0, 4)) {
    if (!isObj(row) || typeof row.tool !== 'string') continue
    const args: Record<string, unknown> = isObj(row.args) ? { ...row.args } : {}
    calls.push({ tool: row.tool, args, summary: str(row.summary) })
  }
  if (!calls.length) return null
  const state: ApprovalState =
    raw.state === 'approved' || raw.state === 'rejected' ? raw.state : 'pending'
  return { run_id: raw.run_id, question: raw.question, calls, state }
}

/** 单块校验：形状不对返回 null（调用方整块丢弃）。 */
export function parseBlock(raw: unknown): AgentBlock | null {
  if (!isObj(raw)) return null
  if (typeof raw.id !== 'string' || !raw.id) return null
  if (raw.v !== 1) return null
  const kind = raw.kind
  const title = str(raw.title)
  if (kind === 'sources') {
    const props = parseSourcesProps(raw.props)
    return props ? { id: raw.id, kind, v: 1, title, props } : null
  }
  if (kind === 'asset_list') {
    const props = parseAssetListProps(raw.props)
    return props ? { id: raw.id, kind, v: 1, title, props } : null
  }
  if (kind === 'task_list') {
    const props = parseTaskListProps(raw.props)
    return props ? { id: raw.id, kind, v: 1, title, props } : null
  }
  if (kind === 'approval_card') {
    const props = parseApprovalCardProps(raw.props)
    return props ? { id: raw.id, kind, v: 1, title, props } : null
  }
  return null
}

/** 同 id 覆盖、新 id 追加（审批卡 pending → approved 重发同一张卡）。 */
export function mergeBlocks(base: AgentBlock[], extra: AgentBlock[]): AgentBlock[] {
  const out = [...base]
  for (const block of extra) {
    const at = out.findIndex((item) => item.id === block.id)
    if (at >= 0) out[at] = block
    else out.push(block)
  }
  return out.slice(0, MAX_BLOCKS_PER_MESSAGE)
}

/** 历史消息的 `metadata.blocks` / 流里的 `ui` 事件 → 可渲染块列表。 */
export function parseBlocks(raw: unknown): AgentBlock[] {
  if (!Array.isArray(raw)) return []
  let out: AgentBlock[] = []
  for (const item of raw) {
    const block = parseBlock(item)
    if (block) out = mergeBlocks(out, [block])
  }
  return out
}

/** 一条消息的 blocks → json-render spec（`BlockStack` 为根，块是叶子）。 */
export function toSpec(blocks: AgentBlock[]): UiSpec | null {
  if (!blocks.length) return null
  const children: string[] = []
  const elements: Record<string, UiSpecElement> = {}
  for (const block of blocks) {
    const base = block.id === ROOT_KEY ? `${block.id}_` : block.id
    let key = base
    let seq = 1
    while (key in elements || key === ROOT_KEY) key = `${base}_${seq++}`
    children.push(key)
    elements[key] = {
      type: BLOCK_TYPE[block.kind],
      props: { title: block.title ?? null, ...block.props },
      children: [],
    }
  }
  elements[ROOT_KEY] = { type: BLOCK_STACK_TYPE, props: {}, children }
  return { root: ROOT_KEY, elements }
}

/** 复制 / 导出用：块的纯文本版（回答文本永远是第一公民，块只是补充）。 */
export function blockToText(block: AgentBlock): string {
  const lines: string[] = []
  if (block.title) lines.push(block.title)
  if (block.kind === 'sources') {
    for (const it of block.props.items) {
      const head = it.title || it.label || it.id
      lines.push(`[${it.n ?? '·'}] ${head}${it.snippet ? ` — ${it.snippet}` : ''}`)
    }
  } else if (block.kind === 'asset_list') {
    for (const it of block.props.items) {
      lines.push(`${it.title}${it.snippet ? ` — ${it.snippet}` : ''}`)
    }
  } else if (block.kind === 'task_list') {
    for (const it of block.props.items) lines.push(`${it.task_type} · ${it.status} · ${it.id.slice(0, 8)}`)
  } else {
    lines.push(block.props.question)
    for (const call of block.props.calls) {
      lines.push(`${call.tool}${call.summary ? ` (${call.summary})` : ''}`)
    }
    lines.push(`状态：${block.props.state}`)
  }
  return lines.join('\n')
}

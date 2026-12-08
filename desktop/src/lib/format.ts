const DAY = 86_400_000

export function relativeTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return '—'
  const diff = Date.now() - t
  if (diff < 60_000) return '刚刚'
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`
  if (diff < DAY) return `${Math.floor(diff / 3_600_000)} 小时前`
  if (diff < DAY * 2) return '昨天'
  if (diff < DAY * 7) return `${Math.floor(diff / DAY)} 天前`
  if (diff < DAY * 30) return `${Math.floor(diff / (DAY * 7))} 周前`
  return shortDate(iso)
}

export function shortDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日`
}

export function fullDate(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(
    d.getDate(),
  ).padStart(2, '0')}`
}

export const STATUS_LABEL: Record<string, string> = {
  DRAFT: '草稿',
  READY: '已定稿',
  ARCHIVED: '已归档',
  PENDING: '排队中',
  RUNNING: '进行中',
  SUCCEEDED: '已完成',
  FAILED: '失败',
  CANCELLED: '已取消',
  PROPOSED: '待评估',
  SELECTED: '已采纳',
  REJECTED: '已拒绝',
}

export const STATUS_TONE: Record<string, string> = {
  DRAFT: 'plain',
  READY: 'ok',
  ARCHIVED: 'plain',
  PENDING: 'plain',
  RUNNING: 'info',
  SUCCEEDED: 'ok',
  FAILED: 'bad',
  CANCELLED: 'plain',
  PROPOSED: 'plain',
  SELECTED: 'accent',
  REJECTED: 'bad',
}

export const TYPE_LABEL: Record<string, string> = {
  ARTICLE: '长文',
  POST: '帖子',
  SCRIPT: '脚本',
  NOTE: '笔记',
  SUMMARY: '摘要',
  BRIEF: '简报',
  TEMPLATE: '模板',
  FAQ: '问答',
  VARIANT: '变体',
  AUDIO: '音频',
}

export const KIND_LABEL: Record<string, string> = {
  SOURCE: '原始',
  DERIVED: '派生',
  COMPOSED: '整理',
}

export const SIGNAL_LABEL: Record<string, string> = {
  THEME: '反复主题',
  POSITION: '立场',
  TENSION: '矛盾',
  GAP: '缺口',
  EVOLUTION: '变化',
  AUDIENCE_PAIN: '受众痛点',
  QUESTION: '疑问',
}

export const IDEA_TYPE_LABEL: Record<string, string> = {
  TOPIC: '选题',
  ANGLE: '角度',
  COMBINE: '组合',
  CONTRAST: '对照',
  FORMAT: '形态',
  REVIVE: '复活',
  AUDIENCE: '受众',
}

export function clamp(n: number, min = 0, max = 1): number {
  return Math.min(max, Math.max(min, n))
}

export function initials(name: string | null | undefined): string {
  if (!name) return 'X'
  return name.trim().slice(0, 1).toUpperCase()
}

export type SocialPlatform = 'wechat' | 'xiaohongshu'
export type CardTemplateId = 'paper' | 'ink' | 'coral' | 'mint'
export type CardRole = 'cover' | 'point' | 'quote' | 'closing' | 'summary'
export type ArticleVisualKind = 'summary' | 'quote' | 'cover'

export interface ContentSource {
  title: string
  summary?: string | null
  body: string
  tags?: string[]
  versionNumber?: number
}

export interface SocialCardData {
  id: string
  role: CardRole
  eyebrow: string
  title: string
  body: string
  footnote: string
}

export interface SocialPack {
  platform: SocialPlatform
  title: string
  body: string
  hashtags: string[]
  cards: SocialCardData[]
  template: CardTemplateId
  sourceFingerprint: string
  sourceVersion: number
  updatedAt: string
}

export interface ContentSegment {
  index: number
  kind: string
  text: string
  hash: string
}

export interface ArticleVisualCard {
  id: string
  kind: ArticleVisualKind
  eyebrow: string
  title: string
  body: string
  bullets: string[]
  anchor: number
  enabled: boolean
}

export interface ArticleVisualConfig {
  template: CardTemplateId
  cards: ArticleVisualCard[]
  sourceFingerprint: string
}

export interface ExtractedInsight {
  headline: string
  detail: string
  sentence: string
  index: number
  score: number
}

export const PLATFORM_META: Record<
  SocialPlatform,
  { name: string; shortName: string; ratio: string; titleLimit: number; bodyLimit: number; summary: string }
> = {
  wechat: {
    name: '微信贴图',
    shortName: '微信',
    ratio: '3:4 · 最多 6 张',
    titleLimit: 18,
    bodyLimit: 600,
    summary: '适合公众号、聊天与朋友圈转发的观点卡组',
  },
  xiaohongshu: {
    name: '小红书贴图',
    shortName: '小红书',
    ratio: '3:4 · 最多 6 张',
    titleLimit: 20,
    bodyLimit: 1000,
    summary: '标题卡 + 判断页 + 收尾互动，发布时可直接配文案',
  },
}

export const CARD_TEMPLATES: Array<{
  id: CardTemplateId
  name: string
  note: string
  bg: string
  ink: string
  accent: string
}> = [
  { id: 'paper', name: '纸感编辑', note: '暖纸 · 墨黑 · 朱砂', bg: '#f4efe5', ink: '#171410', accent: '#b33f26' },
  { id: 'ink', name: '夜读', note: '深墨 · 暖白 · 橙光', bg: '#171410', ink: '#f7f1e7', accent: '#f07c5b' },
  { id: 'coral', name: '珊瑚', note: '杏粉 · 棕墨 · 朱红', bg: '#f8e5db', ink: '#35221d', accent: '#9f3426' },
  { id: 'mint', name: '松针', note: '雾绿 · 松墨 · 翠绿', bg: '#e6eee6', ink: '#1d312a', accent: '#27654d' },
]

const CLOSING_PUNCT = '，。！？；：、）》】”’'
const LEADING_PREFIXES = [
  /^一个(?:反直觉|重要|关键|核心)?的?发现(?:是|在于)[：:，,]?\s*/,
  /^一个(?:反直觉|重要|关键|核心)?的?结论(?:是|在于)[：:，,]?\s*/,
  /^(?:结论|答案|事实|本质|问题)(?:是|在于)[：:，,]?\s*/,
  /^(?:事实上|说白了|换句话说|换句话说就是)[，,：:]\s*/,
]
const SIGNAL_WORDS = [
  '不是', '而是', '真正', '本质', '关键', '核心', '必须', '应该', '反而', '其实',
  '取决于', '意味着', '只有', '才', '阻力', '成本', '判断', '先', '别', '需要',
  '结构', '负担', '责任', '前提', '条件', '另一半', '至少', '风险', '收益', '信任',
  '反直觉', '一键', '数据', '证据', '默认值',
]
const META_CLAUSE_RE = /写过一篇|一篇文章|作者说|文章里|报道|研究显示|数据显示|提到|问中年/
const SCENE_CLAUSE_RE = /^(?:她|他|我)?(?:坐在|背后|桌上|楼下|隔壁|菜市场|镜头|视频里|前几天|去年我访谈|我妈今年)/
const PREDICATE_RE = /是|不是|在于|意味着|归|来自|需要|必须|应该|决定|让|才|反而|取决于|高于|低于|比|没有|不会|不能/
const SCENE_SENTENCE_RE = /(?:藤椅|晾着|搪瓷缸|菜市场|隔壁|桌上|阳台|楼下|写过一篇|一篇文章|作者说|镜头|视频里|前几天)/

export function stripMarkdown(input: string): string {
  return input
    .replace(/\r\n/g, '\n')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/!\[[^\]]*\]\([^)]*\)/g, ' ')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/^>\s?/gm, '')
    .replace(/^[-*+]\s+/gm, '')
    .replace(/^\d+\.\s+/gm, '')
    .replace(/[*_~`]+/g, '')
    .replace(/<[^>]+>/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

function compact(text: string): string {
  return stripMarkdown(text).replace(/\s+/g, ' ').trim()
}

function splitSentences(text: string): string[] {
  const plain = compact(text)
  const chunks = plain.match(/[^。！？!?\n]+[。！？!?]?/g) ?? []
  return chunks.map((item) => item.trim()).filter((item) => item.length >= 8)
}

function scoreClause(clause: string): number {
  let score = 0
  const length = [...clause].length
  if (length >= 10 && length <= 22) score += 4
  else if (length >= 7 && length <= 28) score += 2
  else score -= Math.abs(length - 17) * 0.2
  for (const word of SIGNAL_WORDS) if (clause.includes(word)) score += 2.4
  if (/\d/.test(clause)) score += 1.2
  if (/[「『“"]/.test(clause)) score += 1.5
  if (PREDICATE_RE.test(clause)) score += 2
  if (META_CLAUSE_RE.test(clause)) score -= 6
  if (SCENE_CLAUSE_RE.test(clause)) score -= 5
  if (/^(?:我|我们|你|你们|大家|去年|今年|昨天|今天)/.test(clause)) score -= 1.4
  if (/^(?:这|那|它|其|所以|因此|但|但是|而)$/.test(clause)) score -= 3
  return score
}

function cleanLead(text: string): string {
  let value = compact(text)
  for (const pattern of LEADING_PREFIXES) value = value.replace(pattern, '')
  const colon = value.match(/^(.{1,16})[：:](.+)$/)
  if (
    colon &&
    /^(?:一个.{0,12}(?:发现|结论|问题)|真正的问题|核心|关键|结论|答案|事实|本质|原因|结果|一句话|我发现|答案是|关键是|说白了|这意味着|重点)/.test(colon[1])
  ) {
    value = colon[2]
  }
  return value.trim()
}

export function headlineFrom(sentence: string, limit = 24): string {
  const cleaned = cleanLead(sentence).replace(/^而/, '').replace(/^但(?:是)?/, '')
  const enumeration = cleaned.match(/拆成([一二两三四五六七八\d]+层)/)
  const clauses = cleaned
    .split(/[，,；;。！？!?：:]/)
    .map((item) =>
      item
        .trim()
        .replace(/^(?:而|但|但是|所以|因此|其实|这说明|说明|也就是说|意思是)\s*/, '')
        .replace(/^[「『“"]|[」』”"]$/g, ''),
    )
    .filter((item) => [...item].length >= 6 && !META_CLAUSE_RE.test(item) && !SCENE_CLAUSE_RE.test(item))
  const source = clauses.length ? clauses : [cleaned]
  if (enumeration) {
    return cleaned.includes('成本') ? `成本拆成${enumeration[1]}` : `拆成${enumeration[1]}`
  }
  let best = source[0] ?? ''
  let bestScore = Number.NEGATIVE_INFINITY
  for (let index = 0; index < source.length; index += 1) {
    const clause = source[index]
    const score = scoreClause(clause) - index * 0.25
    if (score > bestScore) {
      best = clause
      bestScore = score
    }
  }
  best = best.replace(/^[「『“"]|[」』”"]$/g, '').replace(/[，,；;。！？!?：:]+$/g, '').trim()
  return truncate(best || cleaned || '一个判断', limit)
}

function truncate(text: string, max: number): string {
  const chars = [...text.trim()]
  if (chars.length <= max) return chars.join('')
  const limit = Math.max(2, max - 1)
  let out = chars.slice(0, limit).join('').replace(/[，,；;：:、\s]+$/g, '')
  while (out.length > 1 && CLOSING_PUNCT.includes(out[out.length - 1])) out = out.slice(0, -1)
  return `${out}…`
}

function detailFrom(sentence: string, headline: string, max = 92): string {
  const cleaned = cleanLead(sentence)
  const bareHeadline = headline.replace(/…$/, '')
  let rest = cleaned
  const at = cleaned.indexOf(bareHeadline)
  if (at >= 0) rest = cleaned.slice(at + bareHeadline.length).replace(/^[，,：:；;\s]+/g, '').trim()
  if ([...rest].length < 22) rest = cleaned
  return truncate(rest, max)
}

export function extractInsights(body: string, limit = 4): ExtractedInsight[] {
  const sentences = splitSentences(body)
  const candidates = sentences.map((sentence, index) => {
    const length = [...sentence].length
    let score = 0
    for (const word of SIGNAL_WORDS) if (sentence.includes(word)) score += 3.4
    if (/\d/.test(sentence)) score += 1.2
    if (SCENE_SENTENCE_RE.test(sentence)) score -= 4.2
    if (length >= 26 && length <= 82) score += 3
    else if (length > 112) score -= 1.4
    score -= index * 0.04
    if (index === 0) score += 0.3
    return {
      sentence,
      index,
      headline: headlineFrom(sentence),
      detail: '',
      score,
    }
  })
  candidates.sort((a, b) => b.score - a.score)
  const picked: typeof candidates = []
  for (const item of candidates) {
    const key = item.headline.slice(0, 7)
    if (picked.some((row) => row.headline.slice(0, 7) === key || row.sentence.slice(0, 18) === item.sentence.slice(0, 18))) continue
    picked.push(item)
    if (picked.length >= limit) break
  }
  if (!picked.length && sentences.length) {
    picked.push({ sentence: sentences[0], index: 0, headline: headlineFrom(sentences[0]), detail: '', score: 0 })
  }
  return picked
    .sort((a, b) => a.index - b.index)
    .map((item) => ({
      sentence: item.sentence,
      index: item.index,
      headline: item.headline,
      detail: detailFrom(item.sentence, item.headline),
      score: item.score,
    }))
}

function deriveTags(source: ContentSource): string[] {
  const raw = [...(source.tags ?? []), source.title]
    .flatMap((item) => item.split(/[\s,，、|｜/·:：#]+/))
    .map((item) => item.trim().replace(/[「」『』“”"']/g, ''))
    .filter((item) => [...item].length >= 2 && [...item].length <= 8)
    .filter((item) => !/^(为什么|怎么|如何|你的|我的|一个|三个|十个|不是|而是|真正|什么|这点|这篇)$/.test(item))
  const seen = new Set<string>()
  const out: string[] = []
  for (const tag of raw) {
    const key = tag.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    out.push(`#${tag}`)
    if (out.length >= 5) break
  }
  return out
}

function shortenTitle(title: string, limit: number): string {
  const cleaned = compact(title).replace(/^[《「“]|[》」”]$/g, '')
  const colon = cleaned.match(/^([^：:｜|]{6,})[：:｜|]/)
  const base = colon ? colon[1] : cleaned
  return truncate(base || '把一件事讲清楚', limit)
}

function buildBody(platform: SocialPlatform, source: ContentSource, insights: ExtractedInsight[], hashtags: string[]): string {
  const hook = compact(source.summary || insights[0]?.sentence || '') || '把长文拆成几张能直接读懂的卡片。'
  if (platform === 'xiaohongshu') {
    const lines = [hook, '', `这期拆成 ${insights.length} 个判断：`]
    insights.forEach((item, index) => {
      lines.push(`${String(index + 1).padStart(2, '0')}｜${item.headline}`, item.detail, '')
    })
    lines.push('你最认同哪一点？评论区接着聊。')
    if (hashtags.length) lines.push('', hashtags.join(' '))
    return truncate(lines.join('\n').trim(), 1000).replace(/…$/, '')
  }
  const lines = [hook, '']
  insights.forEach((item, index) => {
    lines.push(`${index + 1}. ${item.headline}`, item.detail, '')
  })
  lines.push('你怎么看？欢迎在留言里接着聊。')
  if (hashtags.length) lines.push('', hashtags.join(' '))
  return truncate(lines.join('\n').trim(), 600).replace(/…$/, '')
}

export function sourceFingerprint(source: ContentSource): string {
  let hash = 2166136261
  const raw = `${source.title}|${source.versionNumber ?? 0}|${source.body}`
  for (let index = 0; index < raw.length; index += 1) {
    hash ^= raw.charCodeAt(index)
    hash = Math.imul(hash, 16777619)
  }
  return `${(hash >>> 0).toString(36)}-${raw.length}`
}

export function buildSocialPack(
  platform: SocialPlatform,
  source: ContentSource,
  template: CardTemplateId = 'paper',
): SocialPack {
  const wanted = platform === 'xiaohongshu' ? 4 : 3
  const insights = extractInsights(source.body, wanted + 4)
  const points = [...insights]
    .sort((a, b) => b.score - a.score)
    .slice(0, Math.max(1, wanted))
    .sort((a, b) => a.index - b.index)
  const title = shortenTitle(source.title, PLATFORM_META[platform].titleLimit)
  const hashtags = deriveTags(source)
  const stamp = sourceFingerprint(source)
  const tag = hashtags[0]?.replace(/^#/, '') || '观点'
  const coverBody = truncate(
    compact(source.summary || points[0]?.detail || points[0]?.sentence || '把长文拆成几张能直接读懂的卡片。'),
    platform === 'xiaohongshu' ? 78 : 68,
  )
  const cards: SocialCardData[] = [
    {
      id: `${platform}-cover`,
      role: 'cover',
      eyebrow: platform === 'xiaohongshu' ? '小红书 · 图文笔记' : '微信贴图 · 观点',
      title,
      body: coverBody,
      footnote: `XING · ${tag}`,
    },
    ...points.map((item, index) => ({
      id: `${platform}-point-${index + 1}`,
      role: 'point' as const,
      eyebrow: `判断 ${String(index + 1).padStart(2, '0')}`,
      title: item.headline,
      body: item.detail,
      footnote: `${String(index + 1).padStart(2, '0')} / ${String(points.length).padStart(2, '0')}`,
    })),
  ]

  const quote = [...insights]
    .sort((a, b) => b.score - a.score)
    .find((item) => !points.some((point) => point.sentence === item.sentence))
  if (platform === 'wechat' && quote) {
    cards.push({
      id: `${platform}-quote`,
      role: 'quote',
      eyebrow: '一句话记住',
      title: quote.headline,
      body: truncate(quote.sentence, 92),
      footnote: '摘自主文',
    })
  }

  cards.push({
    id: `${platform}-closing`,
    role: 'closing',
    eyebrow: '结尾',
    title: platform === 'xiaohongshu' ? '先收藏，需要时再用' : '把这张转给需要的人',
    body:
      platform === 'xiaohongshu'
        ? '你更认同哪一点？评论区聊聊，也欢迎把下一期想看的主题告诉我。'
        : '你怎么看？欢迎在留言里接着聊。觉得有用，就转给正在遇到这个问题的人。',
    footnote: 'XING 星 · 内容工作台',
  })

  return {
    platform,
    title,
    body: buildBody(platform, source, points, hashtags),
    hashtags,
    cards,
    template,
    sourceFingerprint: stamp,
    sourceVersion: source.versionNumber ?? 1,
    updatedAt: new Date().toISOString(),
  }
}

export function socialPackStorageKey(assetId: string, platform: SocialPlatform): string {
  return `xing.social.pack.v1.${assetId}.${platform}`
}

export function loadSocialPack(
  assetId: string,
  platform: SocialPlatform,
  source: ContentSource,
  preferredTemplate: CardTemplateId = 'paper',
): SocialPack {
  const fallback = buildSocialPack(platform, source, preferredTemplate)
  try {
    const raw = localStorage.getItem(socialPackStorageKey(assetId, platform))
    if (!raw) return fallback
    const saved = JSON.parse(raw) as Partial<SocialPack>
    if (
      saved.platform !== platform ||
      saved.sourceFingerprint !== fallback.sourceFingerprint ||
      !Array.isArray(saved.cards) ||
      !saved.cards.length ||
      typeof saved.title !== 'string' ||
      typeof saved.body !== 'string'
    ) {
      return fallback
    }
    return {
      ...fallback,
      ...saved,
      platform,
      hashtags: Array.isArray(saved.hashtags) ? saved.hashtags.filter((item): item is string => typeof item === 'string') : fallback.hashtags,
      cards: saved.cards.filter((card): card is SocialCardData => Boolean(card && typeof card === 'object' && typeof card.title === 'string')),
      template: saved.template && CARD_TEMPLATES.some((item) => item.id === saved.template) ? saved.template : preferredTemplate,
    }
  } catch {
    return fallback
  }
}

export function saveSocialPack(assetId: string, pack: SocialPack): void {
  try {
    localStorage.setItem(socialPackStorageKey(assetId, pack.platform), JSON.stringify(pack))
  } catch {
    // 本地存储不可用时仍可编辑和导出，不阻断主流程。
  }
}

export function socialPackToMarkdown(pack: SocialPack): { title: string; summary: string; body: string; assetType: 'POST' | 'NOTE' } {
  const platform = PLATFORM_META[pack.platform]
  const labels: Record<CardRole, string> = {
    cover: '封面',
    point: '判断',
    quote: '金句',
    closing: '收尾',
    summary: '速览',
  }
  const lines = [
    `# ${pack.title}`,
    '',
    pack.body,
    '',
    '---',
    '',
    `## ${platform.name} · 贴图脚本（${pack.cards.length} 张）`,
    '',
  ]
  pack.cards.forEach((card, index) => {
    lines.push(`### ${String(index + 1).padStart(2, '0')} · ${labels[card.role] ?? card.eyebrow}`)
    lines.push(`**${card.title}**`, '', card.body, '')
  })
  return {
    title: `【${platform.name}】${pack.title}`,
    summary: `${platform.name}分发包：${pack.cards.length} 张 3:4 贴图，含标题、正文与 ${pack.hashtags.length} 个话题。`,
    body: lines.join('\n').trim(),
    assetType: pack.platform === 'xiaohongshu' ? 'NOTE' : 'POST',
  }
}

export function articleVisualConfigKey(workspaceId: string, contentId: string, versionNumber: number): string {
  return `xing.article.visuals.v1.${workspaceId}.${contentId}.v${versionNumber}`
}

function findFirstHeading(segments: ContentSegment[]): number {
  const index = segments.findIndex((segment) => segment.kind === 'heading')
  return index >= 0 ? index : Math.min(1, Math.max(0, segments.length - 1))
}

export function buildDefaultArticleVisualConfig(
  source: ContentSource,
  segments: ContentSegment[] = [],
): ArticleVisualConfig {
  const insights = extractInsights(source.body, 6)
  const ranked = [...insights].sort((a, b) => b.score - a.score)
  const points = ranked.slice(0, 3)
  const summary = compact(source.summary || ranked[0]?.detail || ranked[0]?.sentence || '') || '从正文自动提炼关键判断。'
  const firstHeading = findFirstHeading(segments)
  const quoteAnchor = Math.max(
    firstHeading + 1,
    Math.min(Math.max(0, segments.length - 2), Math.floor(segments.length * 0.62)),
  )
  const cards: ArticleVisualCard[] = [
    {
      id: 'article-summary',
      kind: 'summary',
      eyebrow: '文中信息图 · 速览',
      title: shortenTitle(source.title, 26),
      body: truncate(summary, 96),
      bullets: points.map((item) => item.headline),
      anchor: firstHeading,
      enabled: true,
    },
  ]
  const lead = ranked[0]
  if (lead) {
    cards.push({
      id: 'article-quote',
      kind: 'quote',
      eyebrow: '文中信息图 · 关键判断',
      title: lead.headline,
      body: truncate(lead.sentence, 118),
      bullets: [],
      anchor: quoteAnchor === firstHeading && segments.length > 2 ? firstHeading + 2 : quoteAnchor,
      enabled: true,
    })
  }
  return {
    template: 'paper',
    cards,
    sourceFingerprint: sourceFingerprint(source),
  }
}

export function loadArticleVisualConfig(
  workspaceId: string,
  contentId: string,
  versionNumber: number,
  source: ContentSource,
  segments: ContentSegment[] = [],
): ArticleVisualConfig {
  const fallback = buildDefaultArticleVisualConfig(source, segments)
  try {
    const raw = localStorage.getItem(articleVisualConfigKey(workspaceId, contentId, versionNumber))
    if (!raw) return fallback
    const saved = JSON.parse(raw) as Partial<ArticleVisualConfig>
    if (
      saved.sourceFingerprint !== fallback.sourceFingerprint ||
      !Array.isArray(saved.cards) ||
      !saved.cards.length
    ) {
      return fallback
    }
    return {
      template: saved.template && CARD_TEMPLATES.some((item) => item.id === saved.template) ? saved.template : 'paper',
      cards: saved.cards
        .filter((card): card is ArticleVisualCard => Boolean(card && typeof card === 'object' && typeof card.title === 'string'))
        .map((card) => ({
          ...card,
          bullets: Array.isArray(card.bullets) ? card.bullets.filter((item): item is string => typeof item === 'string') : [],
          anchor: Number.isFinite(card.anchor) ? card.anchor : 0,
          enabled: card.enabled !== false,
        })),
      sourceFingerprint: fallback.sourceFingerprint,
    }
  } catch {
    return fallback
  }
}

export function saveArticleVisualConfig(
  workspaceId: string,
  contentId: string,
  versionNumber: number,
  config: ArticleVisualConfig,
): void {
  try {
    localStorage.setItem(
      articleVisualConfigKey(workspaceId, contentId, versionNumber),
      JSON.stringify(config),
    )
  } catch {
    // 存不下时继续使用内存态，导出功能不受影响。
  }
}

export function articleVisualSummary(card: ArticleVisualCard): string {
  if (card.kind === 'quote') return `${card.eyebrow} · 金句`
  if (card.kind === 'cover') return `${card.eyebrow} · 题图`
  return `${card.eyebrow} · 要点`
}

export function visualAnchorLabel(anchor: number, segments: ContentSegment[]): string {
  if (!segments.length) return '正文中'
  if (anchor <= 0) return '首段后'
  if (anchor >= segments.length - 1) return '文末'
  const target = segments[anchor]
  if (!target) return `第 ${anchor + 1} 段后`
  if (target.kind === 'heading') return `「${truncate(target.text, 12)}」后`
  return `第 ${anchor + 1} 段后`
}

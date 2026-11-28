/** IP 档案的编辑约定。
 *
 * 与战略不同，档案的字段是**固定十个**，后端有 schema（`ProfileFields`），
 * 不是自由 JSONB。所以这里不提供「加一个字段」——加字段是一次迁移，不是
 * 一次输入。前端能做的只是：按后端顺序排出来、把 null 显示成空、把
 * `voice` 那个嵌套对象交给 JSON 文本域。
 *
 * 另一条贯穿全文件的规则：**保存只提交改过的字段**。后端 PATCH 是「合并进
 * 当前快照」，多传一个没改的字段不会出错，但会让那一版快照看起来像动过它；
 * 而快照是历史，历史不该有噪音。
 */

import type { IpProfileFields } from '@/api/types'
import { stableStringify } from '@/lib/json'

/** 后端能版本化的字段，顺序照 `schemas/profile.py`。 */
export const PROFILE_FIELD_KEYS = [
  'display_name',
  'headline',
  'bio',
  'domain',
  'positioning',
  'differentiation',
  'target_audience',
  'audience_pain',
  'business_goal',
  'voice',
] as const

export type ProfileFieldKey = (typeof PROFILE_FIELD_KEYS)[number]

/** 前端的编辑形态。后端不关心，只影响控件。 */
export type ProfileFieldKind = 'text' | 'textarea' | 'json'

export interface ProfileFieldSpec {
  key: ProfileFieldKey
  label: string
  hint: string
  kind: ProfileFieldKind
  /** 分组只影响呈现顺序：先「我是谁」，再「我判断什么」，最后「怎么写」。 */
  group: string
  rows?: number
  placeholder?: string
  /** 必填项空值时禁止保存 —— 后端也会拦，但那时错误在 422 里，指不到具体输入框。 */
  required?: boolean
}

export const PROFILE_FIELDS: ProfileFieldSpec[] = [
  {
    key: 'display_name',
    label: '姓名 / 署名',
    hint: '文章结尾署的那个名字。它在每一版快照里都要有值',
    kind: 'text',
    group: '身份',
    required: true,
    placeholder: '王志远',
  },
  {
    key: 'headline',
    label: '一句话头衔',
    hint: '别人在作者卡上看到的第一句。写事实，不写形容词',
    kind: 'text',
    group: '身份',
    placeholder: '独立开发者 / 长期写 AI 工具',
  },
  {
    key: 'domain',
    label: '领域',
    hint: '一个词就够。写成三个并列的词等于没有领域',
    kind: 'text',
    group: '身份',
    placeholder: 'AI 工具与开发者生态',
  },
  {
    key: 'bio',
    label: '经历',
    hint: '做过什么，最好带时间和结果。写作时会拿它当「我有资格谈这个」的依据',
    kind: 'textarea',
    group: '身份',
    rows: 3,
  },
  {
    key: 'positioning',
    label: '定位',
    hint: '写给谁、替他们解决哪个判断。不是「我做什么」，是「你因此能决定什么」',
    kind: 'textarea',
    group: '判断',
    rows: 3,
  },
  {
    key: 'differentiation',
    label: '差异',
    hint: '同类作者都会写的东西里，你偏不写的那部分',
    kind: 'textarea',
    group: '判断',
    rows: 3,
  },
  {
    key: 'target_audience',
    label: '目标读者',
    hint: '具体到「他在什么处境下会点开」。越具体，选题越不容易发散',
    kind: 'textarea',
    group: '读者',
    rows: 2,
  },
  {
    key: 'audience_pain',
    label: '读者的困境',
    hint: '他们现在卡在哪。选题的钩子从这里来',
    kind: 'textarea',
    group: '读者',
    rows: 2,
  },
  {
    key: 'business_goal',
    label: '这门生意的目标',
    hint: '咨询、课程、产品、找同伴 —— 决定内容要不要结尾带行动',
    kind: 'textarea',
    group: '读者',
    rows: 2,
  },
  {
    key: 'voice',
    label: '语气配置',
    hint: '一个 JSON 对象，例如 {"tone": "克制", "banned": ["赋能", "闭环"]}。形状由提示词组装方决定，后端不强校验',
    kind: 'json',
    group: '语气',
    rows: 4,
  },
]

/** 编辑中的草稿：所有字段都是字符串（`voice` 是 JSON 文本）。
 *
 * 不直接编辑 `IpProfileFields` 是因为 `<textarea>` 绑定的是字符串，
 * 而 `voice` 需要一个「中间态」：用户打字打到一半时它不是合法 JSON，
 * 但仍然要留在输入框里。把它放在 ref 里、解析放在保存前，是目前最省事
 * 又不丢用户输入的做法。
 */
export type ProfileDraft = Record<ProfileFieldKey, string>

export function emptyDraft(): ProfileDraft {
  return {
    display_name: '',
    headline: '',
    bio: '',
    domain: '',
    positioning: '',
    differentiation: '',
    target_audience: '',
    audience_pain: '',
    business_goal: '',
    voice: '{}',
  }
}

function asText(value: unknown): string {
  return value == null ? '' : String(value)
}

/** 后端档案 -> 草稿。`voice` 缩进展开，方便直接改。 */
export function toDraft(profile: IpProfileFields): ProfileDraft {
  return {
    display_name: asText(profile.display_name),
    headline: asText(profile.headline),
    bio: asText(profile.bio),
    domain: asText(profile.domain),
    positioning: asText(profile.positioning),
    differentiation: asText(profile.differentiation),
    target_audience: asText(profile.target_audience),
    audience_pain: asText(profile.audience_pain),
    business_goal: asText(profile.business_goal),
    voice: JSON.stringify(profile.voice ?? {}, null, 2),
  }
}

/** 解析 `voice`。非法时抛带标签的错误，界面能指到那个框。 */
export function parseVoice(text: string): Record<string, unknown> {
  const trimmed = text.trim()
  if (!trimmed) return {}
  let parsed: unknown
  try {
    parsed = JSON.parse(trimmed)
  } catch {
    throw new Error('语气配置不是合法 JSON')
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('语气配置必须是一个 JSON 对象，例如 {"tone": "克制"}')
  }
  return parsed as Record<string, unknown>
}

/** 键序无关的 JSON 文本，只用于比较「这一项到底改没改」。
 *
 * 不能直接 `JSON.stringify`：`{"a":1,"b":2}` 与 `{"b":2,"a":1}` 是同一个对象，
 * 但字符串不同 —— 那样每次保存都会把 voice 当成改动过。
 */
function stableJson(value: unknown): string {
  return stableStringify(value, 0)
}

/** 草稿 -> 只含改动字段的 PATCH 体。
 *
 * - 文本字段：`trim()` 后比较；清空即 `null`（后端把 null 当作「删掉这句话」，
 *   而不是「没传」，所以这里必须显式传 null，不能省略键）。
 * - `voice`：解析后比对象；空文本 = `{}`（`voice` 是 NOT NULL，置 null 没有意义）。
 */
export function changedFields(profile: IpProfileFields, draft: ProfileDraft): Record<string, unknown> {
  const changes: Record<string, unknown> = {}

  for (const key of PROFILE_FIELD_KEYS) {
    if (key === 'voice') {
      const next = parseVoice(draft.voice)
      const current = profile.voice ?? {}
      if (stableJson(next) !== stableJson(current)) changes.voice = next
      continue
    }

    const next = draft[key].trim()
    const current = asText(profile[key])
    if (next === current) continue
    // display_name 是 NOT NULL，清空它没有语义 —— 留给调用方拦（见 `validateDraft`）。
    changes[key] = next === '' ? null : next
  }

  return changes
}

/** 保存前的本地校验。返回第一条错误，没有错误返回 null。 */
export function validateDraft(draft: ProfileDraft): string | null {
  if (!draft.display_name.trim()) return '姓名不能为空 —— 每一版档案都要能署上它'
  if (draft.display_name.trim().length > 100) return '姓名最多 100 个字符'
  if (draft.headline.trim().length > 200) return '头衔最多 200 个字符'
  if (draft.domain.trim().length > 100) return '领域最多 100 个字符'
  try {
    parseVoice(draft.voice)
  } catch (err) {
    return err instanceof Error ? err.message : '语气配置不合法'
  }
  return null
}

/** 整份快照（用于 `addVersion`，即「以某一版为底稿」后整体提交）。 */
export function toSnapshot(draft: ProfileDraft): Record<string, unknown> {
  return {
    display_name: draft.display_name.trim(),
    headline: draft.headline.trim() || null,
    bio: draft.bio.trim() || null,
    domain: draft.domain.trim() || null,
    positioning: draft.positioning.trim() || null,
    differentiation: draft.differentiation.trim() || null,
    target_audience: draft.target_audience.trim() || null,
    audience_pain: draft.audience_pain.trim() || null,
    business_goal: draft.business_goal.trim() || null,
    voice: parseVoice(draft.voice),
  }
}

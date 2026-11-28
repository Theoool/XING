<script setup lang="ts">
/** 版本历史 + 逐版对比。
 *
 * 战略页和 IP 档案页共用：两者都是「不可变快照 + 指针」，交互也一样。
 * 抽出来的时候没有把它做成泛型容器 —— 只约定三个字段（版本号、说明、
 * 快照），调用方把自己那套字段名映射成 `snapshot` 再传进来。
 *
 * 对比刻意做成**字段级**而不是 JSON 逐行：这个面板只有 296px 宽，逐行 diff
 * 会把一行 JSON 折成三行，加号和减号对不上，反而看不出改了什么。字段级
 * 一行一个字段，改动用字符级高亮（`diffChars`）标出来 —— 中文没有空格，
 * 按词切会把整句判成「全改了」，按字切才是对的。
 */
import { diffChars } from 'diff'
import { ArrowDownToLine, ChevronDown, ChevronRight } from 'lucide-vue-next'
import { ref } from 'vue'

import { relativeTime } from '@/lib/format'
import type { HistoryVersion } from '@/lib/history'
import { stableStringify } from '@/lib/json'

const props = withDefaults(
  defineProps<{
    versions: HistoryVersion[]
    title?: string
    emptyText?: string
    reuseLabel?: string
    /** 侧栏脚注，说明「对比」和「以此为底稿」各自做什么。 */
    footnote?: string
    /** 字段的展示顺序。不传就按快照里的键序（jsonb 的键序，不代表语义顺序）。 */
    order?: readonly string[]
  }>(),
  {
    title: '版本历史',
    emptyText: '还没有版本记录。',
    reuseLabel: '以此为底稿',
    footnote: '「对比」只读；「以此为底稿」只把旧快照载入编辑器，不写库 —— 保存才会生成新版本。',
    order: undefined,
  },
)

const emit = defineEmits<{ use: [version: HistoryVersion] }>()

interface DiffPart {
  kind: 'add' | 'del' | 'ctx'
  text: string
}

interface FieldDiff {
  key: string
  parts: DiffPart[]
  /** 值太长只比前半段，避免一整段被替换时渲染成一大团红绿。 */
  truncated: boolean
}

/** 展开状态按版本 id 记，重载历史时不丢用户展开的那一版。 */
const expanded = ref<Set<string>>(new Set())

/** 一份快照的 diff 只需算一次；翻来覆去点开同一个不重复算。 */
const cache = new Map<string, FieldDiff[]>()

/** 单侧最多比这么多字符。超出的部分不参与对比，只提示「已截断」。 */
const SIDE_LIMIT = 280

function toggle(id: string): void {
  const next = new Set(expanded.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  expanded.value = next
}

function valueText(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  // 对象/数组压成一行：这里要的是「值变成了什么」，不是它的缩进。
  return stableStringify(value, 0)
}

function clip(text: string): { text: string; clipped: boolean } {
  return text.length > SIDE_LIMIT
    ? { text: text.slice(0, SIDE_LIMIT), clipped: true }
    : { text, clipped: false }
}

/** 和「上一版」（列表里更旧的那一条）比。
 *
 * 不和「最早那版」比：用户的问题是「这次改了什么」，不是「一年来改了什么」。
 */
function diffFor(current: HistoryVersion, previous: HistoryVersion | undefined): FieldDiff[] {
  if (!previous) return []
  const key = `${previous.id}:${current.id}`
  const cached = cache.get(key)
  if (cached) return cached

  const before = previous.snapshot ?? {}
  const after = current.snapshot ?? {}
  // 两边键的并集：删掉的字段也要出现在差异里，否则「我明明删了一行」会没有痕迹。
  const present = new Set([...Object.keys(after), ...Object.keys(before)])
  const ordered = [
    ...(props.order ?? []).filter((name) => present.has(name)),
    ...[...present].filter((name) => !(props.order ?? []).includes(name)),
  ]

  const fields: FieldDiff[] = []
  for (const name of ordered) {
    const left = clip(valueText(before[name]))
    const right = clip(valueText(after[name]))
    if (left.text === right.text && left.clipped === right.clipped) continue

    const parts: DiffPart[] = diffChars(left.text, right.text).map((part) => ({
      kind: part.added ? 'add' : part.removed ? 'del' : 'ctx',
      text: part.value,
    }))
    fields.push({ key: name, parts, truncated: left.clipped || right.clipped })
  }

  cache.set(key, fields)
  return fields
}

function partClass(kind: DiffPart['kind']): string {
  if (kind === 'add') return 'rounded-sm bg-ok-soft px-0.5 text-[#2f6b46]'
  if (kind === 'del') return 'rounded-sm bg-bad-soft px-0.5 text-[#9c3f36] line-through'
  return 'text-ink-2'
}
</script>

<template>
  <section class="surface p-4">
    <div class="mb-2.5 flex items-center justify-between">
      <p class="eyebrow">{{ props.title }}</p>
      <span class="text-[10.5px] text-muted">不可修改</span>
    </div>

    <p v-if="!props.versions.length" class="text-[11.5px] leading-relaxed text-muted">
      {{ props.emptyText }}
    </p>

    <ol v-else class="space-y-2">
      <li
        v-for="(item, index) in props.versions"
        :key="item.id"
        class="rounded-md border border-line-soft px-2.5 py-2"
        :class="item.is_current ? 'bg-ok-soft/50' : ''"
      >
        <div class="flex items-center gap-1.5">
          <span class="num text-[11.5px] text-ink">v{{ item.version_number }}</span>
          <span v-if="item.is_current" class="text-[10px] text-ok">现行</span>
          <span class="ml-auto text-[10px] text-muted">{{ relativeTime(item.created_at) }}</span>
        </div>

        <p class="mt-1 text-[11.5px] leading-relaxed text-ink-2">
          {{ item.change_summary || '（未写说明）' }}
        </p>

        <div class="mt-1.5 flex items-center gap-3">
          <button
            v-if="index < props.versions.length - 1"
            class="inline-flex items-center gap-1 text-[10.5px] text-ink-2 hover:text-accent"
            @click="toggle(item.id)"
          >
            <component :is="expanded.has(item.id) ? ChevronDown : ChevronRight" :size="10" />
            与 v{{ props.versions[index + 1].version_number }} 的差异
          </button>
          <span v-else class="text-[10.5px] text-muted">最早一版</span>

          <button
            v-if="!item.is_current"
            class="ml-auto inline-flex items-center gap-1 text-[10.5px] text-accent hover:underline"
            @click="emit('use', item)"
          >
            <ArrowDownToLine :size="10" /> {{ props.reuseLabel }}
          </button>
        </div>

        <!-- 差异：绿色是新增，红色删除线是删掉的字。没有改动时明说，
             免得用户以为按钮没反应。 -->
        <div
          v-if="expanded.has(item.id) && index < props.versions.length - 1"
          class="mt-2 rounded border border-line-soft bg-paper px-2 py-1.5"
        >
          <p
            v-if="!diffFor(item, props.versions[index + 1]).length"
            class="text-[10.5px] leading-relaxed text-muted"
          >
            内容与 v{{ props.versions[index + 1].version_number }} 完全一致（只改了说明）。
          </p>
          <ul v-else class="space-y-1">
            <li
              v-for="field in diffFor(item, props.versions[index + 1])"
              :key="field.key"
              class="text-[10.5px] leading-[1.65]"
            >
              <span class="font-mono text-muted">{{ field.key }}</span>
              <span class="ml-1.5 break-words">
                <span v-for="(part, partIndex) in field.parts" :key="partIndex" :class="partClass(part.kind)">{{
                  part.text
                }}</span>
              </span>
              <span v-if="field.truncated" class="text-muted">…（过长，已截断显示）</span>
            </li>
          </ul>
        </div>
      </li>
    </ol>

    <p class="mt-3 border-t border-line-soft pt-2.5 text-[10.5px] leading-relaxed text-muted">
      {{ props.footnote }}
    </p>
  </section>
</template>

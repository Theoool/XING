<script setup lang="ts">
/** 简报卡：一份**可以被人改的文档**。
 *
 * 这是「先写简报再写正文」这条方法论在前端的落点。它不是正文的前置表单：
 * 用户要能在这上面直接指着第三节说「这个论证是错的」，而不必等 1800 字
 * 写出来才说「不像我」。
 *
 * 两个刻意的设计：
 *
 * 1. **编辑是真的编辑**，不是只读预览。字段级输入 + 分节编辑 + 增删节，
 *    因为「改一句论点」和「砍掉第二节」都是真实的写作行为。
 * 2. **约束在提交前就挡住**。``title_options`` 8~12 个、``outline`` 3~6 节是
 *    后端契约（超了 422）。在这里禁用保存并说明原因，比让用户点了保存再吃
 *    一个校验错误好。
 *
 * ``source='human'`` 的简报会显示「你改过」——「模型给的」和「我改过的」在
 * 视觉上必须能分开，否则下次重生成会覆盖掉用户的心血而毫无提示。
 */
import { Check, Pencil, Plus, Sparkles, Trash2, X } from 'lucide-vue-next'
import { computed, ref, watch } from 'vue'

import type { BriefDoc, BriefSection } from '@/api/types'

const props = withDefaults(
  defineProps<{
    brief: BriefDoc
    /** 是否来自人工编辑（决定角标）。 */
    editedByHuman?: boolean
    /** 有变更说明时展示（「标题更准」这类一句话）。 */
    changeSummary?: string | null
    /** 正在生成中：禁用操作，避免对着旧简报点「写正文」。 */
    busy?: boolean
    /** 是否显示「写正文」按钮。对话里的历史简报不显示，只有当前那份显示。 */
    canDraft?: boolean
    /** 正在写正文的任务已提交。 */
    drafting?: boolean
  }>(),
  {
    editedByHuman: false,
    changeSummary: null,
    busy: false,
    canDraft: false,
    drafting: false,
  },
)

const emit = defineEmits<{
  save: [brief: BriefDoc, changeSummary: string]
  draft: []
}>()

const TITLE_MIN = 8
const TITLE_MAX = 12
const SECTION_MIN = 3
const SECTION_MAX = 6

const editing = ref(false)
const draft = ref<BriefDoc>(clone(props.brief))
const summary = ref('')

/** 只在「不在编辑」时跟随外部更新 —— 否则用户改到一半被一次刷新冲掉。 */
watch(
  () => props.brief,
  (next) => {
    if (!editing.value) draft.value = clone(next)
  },
  { deep: true },
)

function clone(brief: BriefDoc): BriefDoc {
  return JSON.parse(JSON.stringify(brief)) as BriefDoc
}

function startEdit(): void {
  draft.value = clone(props.brief)
  summary.value = ''
  editing.value = true
}

function cancel(): void {
  editing.value = false
  draft.value = clone(props.brief)
}

/** 提交前的问题清单。空数组 = 可以保存。 */
const problems = computed(() => {
  const list: string[] = []
  const d = draft.value
  if (!d.working_title.trim()) list.push('工作标题不能为空')
  if (d.title_options.length < TITLE_MIN) list.push(`候选标题至少 ${TITLE_MIN} 个`)
  if (d.title_options.length > TITLE_MAX) list.push(`候选标题最多 ${TITLE_MAX} 个`)
  if (d.outline.length < SECTION_MIN) list.push(`大纲至少 ${SECTION_MIN} 节`)
  if (d.outline.length > SECTION_MAX) list.push(`大纲最多 ${SECTION_MAX} 节`)
  for (const [i, section] of d.outline.entries()) {
    if (!section.heading.trim()) list.push(`第 ${i + 1} 节缺标题`)
    if (!section.purpose.trim()) list.push(`第 ${i + 1} 节没写「要解决什么疑问」`)
  }
  return list
})

function save(): void {
  if (problems.value.length) return
  emit('save', clone(draft.value), summary.value.trim())
  editing.value = false
}

function addSection(): void {
  if (draft.value.outline.length >= SECTION_MAX) return
  const section: BriefSection = {
    heading: '',
    purpose: '',
    key_points: [],
    evidence_refs: [],
    est_chars: 300,
  }
  draft.value.outline.push(section)
}

function removeSection(index: number): void {
  if (draft.value.outline.length <= SECTION_MIN) return
  draft.value.outline.splice(index, 1)
}

/** 点候选标题 = 采用它。候选列表保留，因为「换回来」也应该是免费动作。 */
function adoptTitle(title: string): void {
  if (editing.value) draft.value.working_title = title
  else if (title !== props.brief.working_title) {
    emit('save', { ...clone(props.brief), working_title: title }, '换用候选标题')
  }
}

/** 列表型字段在编辑态用「一行一条」的 textarea，比 chip 增删器省一半点击。 */
function toLines(items: string[]): string {
  return items.join('\n')
}

function fromLines(text: string): string[] {
  return text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}

function toRefs(refs: number[]): string {
  return refs.join(', ')
}

function fromRefs(text: string): number[] {
  return text
    .split(/[,，\s]+/)
    .map((part) => Number.parseInt(part.trim(), 10))
    .filter((n) => Number.isInteger(n) && n > 0)
}

const totalChars = computed(() =>
  props.brief.outline.reduce((sum, section) => sum + (section.est_chars || 0), 0),
)
</script>

<template>
  <article class="rounded-card border border-line bg-paper-2 p-4">
    <!-- 头部：角标 + 操作 -->
    <header class="mb-3 flex items-start gap-2">
      <div class="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
        <span
          class="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium"
          :class="
            editedByHuman
              ? 'bg-warn-soft text-warn'
              : 'bg-accent-soft text-accent'
          "
        >
          <Sparkles v-if="!editedByHuman" class="size-3" />
          <Pencil v-else class="size-3" />
          {{ editedByHuman ? '你改过' : '模型生成' }}
        </span>
        <span v-if="changeSummary" class="text-[11px] text-muted">{{ changeSummary }}</span>
        <span class="text-[11px] text-muted">
          {{ brief.outline.length }} 节 · 约 {{ totalChars }} 字
        </span>
      </div>

      <div v-if="!editing" class="flex shrink-0 items-center gap-1">
        <button
          v-if="canDraft"
          type="button"
          class="inline-flex items-center gap-1 rounded-md bg-accent px-2.5 py-1 text-xs font-medium text-white disabled:opacity-50"
          :disabled="busy || drafting"
          @click="emit('draft')"
        >
          {{ drafting ? '已排队…' : '按这份写正文' }}
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-ink-2 hover:bg-paper disabled:opacity-50"
          :disabled="busy"
          @click="startEdit"
        >
          <Pencil class="size-3" />
          改
        </button>
      </div>
    </header>

    <!-- 读态 -->
    <template v-if="!editing">
      <h3 class="font-serif text-lg leading-snug text-ink">{{ brief.working_title }}</h3>

      <dl class="mt-2 grid gap-x-4 gap-y-1 text-[13px] sm:grid-cols-2">
        <div>
          <dt class="text-muted">这篇要完成</dt>
          <dd class="text-ink-2">{{ brief.goal }}</dd>
        </div>
        <div>
          <dt class="text-muted">写给谁</dt>
          <dd class="text-ink-2">{{ brief.audience }}</dd>
        </div>
        <div class="sm:col-span-2">
          <dt class="text-muted">读者现在卡在哪</dt>
          <dd class="text-ink-2">{{ brief.audience_state }}</dd>
        </div>
        <div>
          <dt class="text-muted">切入角度</dt>
          <dd class="text-ink-2">{{ brief.angle }}</dd>
        </div>
        <div>
          <dt class="text-muted">核心论点</dt>
          <dd class="font-medium text-ink">{{ brief.thesis }}</dd>
        </div>
      </dl>

      <details class="group mt-3">
        <summary class="cursor-pointer text-xs text-muted hover:text-ink-2">
          候选标题（{{ brief.title_options.length }}）· 开头钩子
        </summary>
        <div class="mt-2 flex flex-wrap gap-1.5">
          <button
            v-for="title in brief.title_options"
            :key="title"
            type="button"
            class="rounded-full border px-2 py-0.5 text-[11px] transition"
            :class="
              title === brief.working_title
                ? 'border-accent bg-accent-soft text-accent'
                : 'border-line text-ink-2 hover:border-accent hover:text-accent'
            "
            :disabled="busy"
            @click="adoptTitle(title)"
          >
            {{ title }}
          </button>
        </div>
        <p v-if="brief.hook" class="mt-2 text-[13px] text-ink-2">
          <span class="text-muted">开头：</span>{{ brief.hook }}
        </p>
      </details>

      <ol class="mt-3 space-y-2.5">
        <li
          v-for="(section, index) in brief.outline"
          :key="index"
          class="rounded-md border border-line-soft bg-paper px-3 py-2"
        >
          <div class="flex items-baseline gap-2">
            <span class="text-[11px] font-mono text-muted">{{ index + 1 }}</span>
            <h4 class="text-sm font-medium text-ink">{{ section.heading }}</h4>
            <span class="ml-auto shrink-0 text-[11px] text-muted">{{ section.est_chars }} 字</span>
          </div>
          <p class="mt-1 text-[12px] text-ink-2">
            <span class="text-muted">要解决：</span>{{ section.purpose }}
          </p>
          <p v-if="section.key_points.length" class="mt-0.5 text-[12px] text-ink-2">
            <span class="text-muted">要点：</span>{{ section.key_points.join('；') }}
          </p>
          <p v-if="section.evidence_refs.length" class="mt-0.5 text-[12px] text-accent">
            引用证据 {{ section.evidence_refs.map((r) => `[${r}]`).join(' ') }}
          </p>
        </li>
      </ol>

      <div v-if="brief.risks.length || brief.evidence_gaps.length" class="mt-3 grid gap-2 text-[12px]">
        <p v-if="brief.risks.length" class="rounded-md bg-warn-soft px-2 py-1.5 text-warn">
          <span class="font-medium">风险：</span>{{ brief.risks.join('；') }}
        </p>
        <p v-if="brief.evidence_gaps.length" class="rounded-md bg-paper px-2 py-1.5 text-ink-2">
          <span class="font-medium">材料缺口：</span>{{ brief.evidence_gaps.join('；') }}
        </p>
      </div>

      <p class="mt-2 text-[11px] text-muted">
        风格：{{ brief.style }}　行动引导：{{ brief.cta }}
      </p>
    </template>

    <!-- 编辑态 -->
    <form v-else class="space-y-3" @submit.prevent="save">
      <label class="block">
        <span class="text-[11px] text-muted">工作标题</span>
        <input v-model="draft.working_title" class="field" maxlength="120" />
      </label>

      <div class="grid gap-2 sm:grid-cols-2">
        <label class="block">
          <span class="text-[11px] text-muted">这篇要完成什么</span>
          <textarea v-model="draft.goal" class="field-auto" maxlength="300" />
        </label>
        <label class="block">
          <span class="text-[11px] text-muted">写给谁</span>
          <textarea v-model="draft.audience" class="field-auto" maxlength="300" />
        </label>
      </div>

      <label class="block">
        <span class="text-[11px] text-muted">读者现在卡在哪（空的简报会让文章对着空气说话）</span>
        <textarea v-model="draft.audience_state" class="field-auto" maxlength="600" />
      </label>

      <div class="grid gap-2 sm:grid-cols-2">
        <label class="block">
          <span class="text-[11px] text-muted">切入角度</span>
          <textarea v-model="draft.angle" class="field-auto" maxlength="300" />
        </label>
        <label class="block">
          <span class="text-[11px] text-muted">核心论点（一句话）</span>
          <textarea v-model="draft.thesis" class="field-auto" maxlength="400" />
        </label>
      </div>

      <label class="block">
        <span class="text-[11px] text-muted">
          候选标题（一行一个，{{ TITLE_MIN }}~{{ TITLE_MAX }} 个，当前
          {{ draft.title_options.length }}）
        </span>
        <textarea
          :value="toLines(draft.title_options)"
          class="field-auto"
          @input="draft.title_options = fromLines(($event.target as HTMLTextAreaElement).value)"
        />
      </label>

      <label class="block">
        <span class="text-[11px] text-muted">开头钩子</span>
        <textarea v-model="draft.hook" class="field-auto" maxlength="600" />
      </label>

      <!-- 分节 -->
      <div class="space-y-2">
        <div class="flex items-center justify-between">
          <span class="text-[11px] text-muted">
            大纲（{{ SECTION_MIN }}~{{ SECTION_MAX }} 节，当前 {{ draft.outline.length }}）
          </span>
          <button
            type="button"
            class="inline-flex items-center gap-1 rounded-md border border-line px-2 py-0.5 text-[11px] text-ink-2 hover:bg-paper-2 disabled:opacity-40"
            :disabled="draft.outline.length >= SECTION_MAX"
            @click="addSection"
          >
            <Plus class="size-3" />
            加一节
          </button>
        </div>

        <div
          v-for="(section, index) in draft.outline"
          :key="index"
          class="rounded-md border border-line-soft bg-paper px-3 py-2"
        >
          <div class="flex items-center gap-2">
            <span class="text-[11px] font-mono text-muted">{{ index + 1 }}</span>
            <input
              v-model="section.heading"
              class="field h-7 py-1 flex-1"
              placeholder="节标题"
              maxlength="80"
            />
            <input
              v-model.number="section.est_chars"
              type="number"
              min="0"
              class="field h-7 py-1 w-20 text-right"
              title="期望字数"
            />
            <button
              type="button"
              class="text-muted hover:text-bad disabled:opacity-30"
              :disabled="draft.outline.length <= SECTION_MIN"
              title="删掉这一节"
              @click="removeSection(index)"
            >
              <Trash2 class="size-3.5" />
            </button>
          </div>
          <textarea
            v-model="section.purpose"
            class="field-auto mt-1.5"
            placeholder="这一节要解决读者的什么疑问（不是「这一节讲什么」）"
            maxlength="300"
          />
          <textarea
            :value="toLines(section.key_points)"
            class="field-auto mt-1.5"
            placeholder="要点，一行一条"
            @input="
              section.key_points = fromLines(($event.target as HTMLTextAreaElement).value)
            "
          />
          <input
            :value="toRefs(section.evidence_refs)"
            class="field mt-1.5 h-7 py-1"
            placeholder="引用证据编号，如 1, 3（没有就留空）"
            @input="
              section.evidence_refs = fromRefs(($event.target as HTMLInputElement).value)
            "
          />
        </div>
      </div>

      <div class="grid gap-2 sm:grid-cols-2">
        <label class="block">
          <span class="text-[11px] text-muted">风险（一行一条）</span>
          <textarea
            :value="toLines(draft.risks)"
            class="field-auto"
            @input="draft.risks = fromLines(($event.target as HTMLTextAreaElement).value)"
          />
        </label>
        <label class="block">
          <span class="text-[11px] text-muted">材料缺口（一行一条，越具体越好）</span>
          <textarea
            :value="toLines(draft.evidence_gaps)"
            class="field-auto"
            @input="
              draft.evidence_gaps = fromLines(($event.target as HTMLTextAreaElement).value)
            "
          />
        </label>
      </div>

      <div class="grid gap-2 sm:grid-cols-2">
        <label class="block">
          <span class="text-[11px] text-muted">风格</span>
          <input v-model="draft.style" class="field h-8 py-1" maxlength="300" />
        </label>
        <label class="block">
          <span class="text-[11px] text-muted">行动引导</span>
          <input v-model="draft.cta" class="field h-8 py-1" maxlength="300" />
        </label>
      </div>

      <label class="block">
        <span class="text-[11px] text-muted">变更说明（给下一次的自己看）</span>
        <input v-model="summary" class="field h-8 py-1" maxlength="300" placeholder="例如：第三节的论证换成成本视角" />
      </label>

      <p v-if="problems.length" class="rounded-md bg-bad-soft px-2 py-1.5 text-[12px] text-bad">
        {{ problems.join('；') }}
      </p>

      <div class="flex items-center gap-2">
        <button
          type="submit"
          class="inline-flex items-center gap-1 rounded-md bg-accent px-3 py-1.5 text-xs font-medium text-white disabled:opacity-50"
          :disabled="problems.length > 0 || busy"
        >
          <Check class="size-3.5" />
          保存为新版本
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1 rounded-md border border-line px-3 py-1.5 text-xs text-ink-2 hover:bg-paper"
          @click="cancel"
        >
          <X class="size-3.5" />
          取消
        </button>
        <span class="text-[11px] text-muted">保存会新增一份，旧的留在对话里</span>
      </div>
    </form>
  </article>
</template>

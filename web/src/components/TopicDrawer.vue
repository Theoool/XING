<script setup lang="ts">
import {
  ArrowUpRight,
  ExternalLink,
  FileSearch,
  Layers,
  Route as RouteIcon,
  ShieldQuestion,
  X,
} from 'lucide-vue-next'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { RouterLink } from 'vue-router'

import { eventsApi } from '@/api'
import type { EvidenceRef, ExternalEvent, Topic } from '@/api/types'
import ScoreMeter from '@/components/ScoreMeter.vue'
import StatusChip from '@/components/StatusChip.vue'
import { formatDate } from '@/lib/format'
import {
  boxOf,
  CARD_RADIUS,
  clamp,
  DUR,
  EASE_EMPHASIS,
  inViewport,
  reducedMotion,
  transformOf,
  type Box,
} from '@/lib/motion'
import { useWorkspaceStore } from '@/stores/workspace'

const props = defineProps<{
  topic: Topic | null
  open: boolean
  busy?: boolean
  /** 触发它的那张卡：抽屉从它的矩形长出来，收起时飞回它。 */
  origin?: HTMLElement | null
}>()

const emit = defineEmits<{
  close: []
  select: [topic: Topic]
  reject: [topic: Topic]
}>()

// 证据原文按租户取：worker 是 BYPASSRLS，接口这一层必须带对 workspace。
const ws = useWorkspaceStore()
const resolved = ref<Array<{ ref: EvidenceRef; event: ExternalEvent | null }>>([])
const loadingEvidence = ref(false)

const brief = computed(() => props.topic?.brief ?? {})
const deepened = computed(() => brief.value.stage === 'DEEPENED')
const selected = computed(() => props.topic?.status === 'SELECTED')

const ROLE_LABEL: Record<string, string> = {
  PRIMARY: '主证',
  SUPPORTING: '旁证',
  CONTRADICTING: '反证',
  BACKGROUND: '背景',
}

const CAMP_LABEL: Record<string, string> = {
  SUPPORT: '支持',
  OPPOSE: '反对',
  CONDITIONAL: '有条件',
  EXPERIENCE: '亲历者',
  OBSERVER: '旁观',
}

const opinion = computed(() => brief.value.opinion ?? null)
// 补采留痕：缺口是「缺了哪个阵营」，补采是「为它又跑了一轮，补到什么」。
const supplement = computed(() => brief.value.sources?.supplement ?? null)
// 检测没跑完就不能选定（后端 409 OPINION_PENDING），界面不提供注定失败的按钮。
const pending = computed(() => !opinion.value?.checked)
const blocked = computed(
  () => props.topic?.status === 'REJECTED' || pending.value || opinion.value?.verdict === 'UNGROUNDED',
)
const opinionMeta = computed(() => {
  switch (opinion.value?.verdict) {
    case 'GROUNDED':
      return { label: '舆论成立', tone: 'border-[#cfe0d5] bg-ok-soft text-ok' }
    case 'WEAK':
      return { label: '切面偏弱', tone: 'border-[#e7d6bd] bg-warn-soft text-warn' }
    case 'UNGROUNDED':
      return { label: '未通过', tone: 'border-[#e8c4bd] bg-bad-soft text-bad' }
    default:
      return { label: '待检测', tone: 'border-line bg-transparent text-muted' }
  }
})

const PURPOSE_LABEL: Record<string, string> = {
  FACT: '事实',
  DATA: '数据',
  COUNTER: '反例',
  CONTEXT: '背景',
}

watch(
  () => [props.open, props.topic?.id] as const,
  async ([open, id]) => {
    // 只在打开时锁滚动。还原放到 after-leave：收起动画还在飞的时候就把
    // 滚动条放回来，页面会横向抖一下。
    if (open) document.body.style.overflow = 'hidden'
    if (!open || !id) return

    resolved.value = []
    const refs = props.topic?.brief?.evidence_refs ?? []
    if (!refs.length || !ws.currentId) return

    loadingEvidence.value = true
    try {
      const rows = await Promise.allSettled(
        refs.map((item) => eventsApi.get(ws.currentId as string, item.event_id)),
      )
      resolved.value = refs.map((item, i) => {
        const result = rows[i]
        return { ref: item, event: result?.status === 'fulfilled' ? result.value : null }
      })
    } finally {
      loadingEvidence.value = false
    }
  },
  { immediate: true },
)

// ── 连续过渡：卡片 → 抽屉 ────────────────────────────────────────
// 运动主体就是这块 aside 本身：起点量被点卡片的矩形，终点量它自己的静止矩形，
// 全程只用 transform 平移+缩放。不用快照交叉淡化，所以文字是真文本，
// 放大过程中不会发虚；圆角按缩放比反向补偿，视觉半径从 10px 收到 0。
//
// 面板里的正文在位移过半（50%）后才淡入：先让人看清"卡片长成了面板"，
// 再读内容。退场时反过来，前 30% 先把内容淡掉，留一块干净的面板往回缩。
//
// 注意：钩子里不能用模板 ref。v-if 卸载时 ref 会先被清空，leave 拿到的是
// null —— 那会让兜底分支同步 done()，元素直接消失、动画一秒都不放。
// 所以一律从钩子收到的根元素往下查。

const heading = ref<HTMLElement | null>(null)

let restBox: Box | null = null
let fromEl: HTMLElement | null = null
let animations: Animation[] = []

function sheetOf(root: Element): HTMLElement | null {
  return root instanceof HTMLElement ? root.querySelector<HTMLElement>('[data-sheet]') : null
}

function scrimOf(root: Element): HTMLElement | null {
  return root instanceof HTMLElement ? root.querySelector<HTMLElement>('[data-scrim]') : null
}

/** aside 的直接子元素。退场时它们一起淡掉，只留面板在变形。 */
function partsOf(sheet: HTMLElement): HTMLElement[] {
  return Array.from(sheet.children).filter(
    (node): node is HTMLElement => node instanceof HTMLElement,
  )
}

function stopAnimations(): void {
  for (const item of animations) item.cancel()
  animations = []
}

/** 落点回到触发它的那颗按钮，而不是卡片本身：卡片不可聚焦。 */
function restoreFocus(): void {
  if (!fromEl || !fromEl.isConnected) return
  const target = fromEl.querySelector<HTMLElement>('button') ?? fromEl
  target.focus({ preventScroll: true })
}

function onEnter(el: Element, done: () => void): void {
  const sheet = sheetOf(el)
  if (!sheet) {
    done()
    return
  }
  stopAnimations()
  sheet.style.transform = ''
  sheet.style.borderRadius = ''
  fromEl = props.origin ?? null
  // 此刻还没上 transform，量到的就是末态几何。
  restBox = boxOf(sheet)

  const reduce = reducedMotion()
  scrimOf(el)?.animate([{ opacity: 0 }, { opacity: 1 }], {
    duration: reduce ? DUR.reduced : DUR.scrimIn,
    easing: 'linear',
    fill: 'both',
  })

  const target = fromEl?.isConnected ? boxOf(fromEl) : null
  const canFly = Boolean(target) && restBox.w > 0 && inViewport(target as Box)

  if (reduce || !canFly) {
    // 减弱动态效果、或起点已被重绘/滚出屏幕：只淡入，不做位移。
    const anim = sheet.animate([{ opacity: 0 }, { opacity: 1 }], {
      duration: reduce ? DUR.reduced : DUR.sheetIn,
      easing: 'linear',
      fill: 'both',
    })
    animations.push(anim)
    anim.onfinish = () => {
      done()
      heading.value?.focus({ preventScroll: true })
    }
    return
  }

  const box = target as Box
  const sx = clamp(box.w / restBox.w, 0.2, 1)
  const sy = clamp(box.h / restBox.h, 0.1, 1)

  const flight = sheet.animate(
    [
      {
        // 原点必须是左上角：默认的居中会让首帧偏移半个尺寸差，看起来像
        // "面板从卡片下方冒出来"而不是"卡片长成面板"。
        transformOrigin: 'top left',
        transform: `translate(${box.x - restBox.x}px, ${box.y - restBox.y}px) scale(${sx}, ${sy})`,
        borderRadius: `${CARD_RADIUS / sx}px / ${CARD_RADIUS / sy}px`,
      },
      { transformOrigin: 'top left', transform: 'none', borderRadius: '0px / 0px' },
    ],
    { duration: DUR.sheetIn, easing: EASE_EMPHASIS, fill: 'both' },
  )
  animations.push(flight)

  for (const part of partsOf(sheet)) {
    const fade = part.animate([{ opacity: 0 }, { opacity: 1 }], {
      duration: DUR.sheetContent,
      delay: Math.round(DUR.sheetIn * 0.5),
      easing: 'linear',
      fill: 'both',
    })
    animations.push(fade)
  }

  flight.onfinish = () => {
    done()
    heading.value?.focus({ preventScroll: true })
  }
}

function onLeave(el: Element, done: () => void): void {
  const sheet = sheetOf(el)
  if (!sheet) {
    done()
    return
  }
  // 从当前帧接管：连点两次时抽屉可能正飞到一半，不能等它落位再往回走。
  const current = transformOf(sheet)
  // 先把上一段动画挪开（不取消），新的建好之后再收尾 —— 顺序反了会有一个
  // 空帧：旧动画刚被取消、新动画还没接上，元素会闪回静止态。
  const stale = animations
  animations = []

  // 量静止矩形：先摘掉内联 transform，量完立刻还原（同一任务内，不会闪）。
  const inline = sheet.style.transform
  sheet.style.transform = 'none'
  restBox = boxOf(sheet)
  sheet.style.transform = inline

  const reduce = reducedMotion()
  const target = fromEl?.isConnected ? boxOf(fromEl) : null
  const canFly = Boolean(target) && restBox.w > 0 && inViewport(target as Box)
  const duration = reduce ? DUR.reduced : canFly ? DUR.sheetOut : DUR.scrimOut

  scrimOf(el)?.animate([{ opacity: 1 }, { opacity: 0 }], {
    duration,
    easing: 'linear',
    fill: 'both',
  })

  if (reduce || !canFly) {
    const anim = sheet.animate([{ opacity: 1 }, { opacity: 0 }], {
      duration,
      easing: 'linear',
      fill: 'both',
    })
    animations.push(anim)
    anim.onfinish = () => {
      done()
      restoreFocus()
    }
    for (const item of stale) item.cancel()
    return
  }

  const box = target as Box
  const sx = clamp(box.w / restBox.w, 0.2, 1)
  const sy = clamp(box.h / restBox.h, 0.1, 1)

  const flight = sheet.animate(
    [
      {
        transformOrigin: 'top left',
        transform: `translate(${current.x}px, ${current.y}px) scale(${current.scaleX}, ${current.scaleY})`,
        borderRadius: '0px / 0px',
      },
      {
        transformOrigin: 'top left',
        transform: `translate(${box.x - restBox.x}px, ${box.y - restBox.y}px) scale(${sx}, ${sy})`,
        borderRadius: `${CARD_RADIUS / sx}px / ${CARD_RADIUS / sy}px`,
      },
    ],
    { duration: DUR.sheetOut, easing: EASE_EMPHASIS, fill: 'both' },
  )
  animations.push(flight)

  for (const part of partsOf(sheet)) {
    const fade = part.animate(
      [
        { opacity: 1, offset: 0 },
        { opacity: 0, offset: 0.3 },
        { opacity: 0, offset: 1 },
      ],
      { duration: DUR.sheetOut, easing: 'linear', fill: 'both' },
    )
    animations.push(fade)
  }

  flight.onfinish = () => {
    done()
    restoreFocus()
  }

  // 新动画已经在跑了，这时取消旧动画不会产生可见变化。
  for (const item of stale) item.cancel()
}

function onAfterLeave(): void {
  // 滚动的解禁放在动画真正结束后，否则收起途中页面会抖一下。
  document.body.style.overflow = ''
  stopAnimations()
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault()
    emit('close')
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) window.addEventListener('keydown', onKeydown)
    else window.removeEventListener('keydown', onKeydown)
  },
)

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  document.body.style.overflow = ''
  stopAnimations()
})
</script>

<template>
  <Teleport to="body">
    <Transition :css="false" @enter="onEnter" @leave="onLeave" @after-leave="onAfterLeave">
      <div v-if="open && topic" class="fixed inset-0 z-90 flex justify-end">
        <div
          data-scrim
          class="absolute inset-0 bg-[#17130f]/35 backdrop-blur-[2px]"
          @click="emit('close')"
        />

        <aside
          data-sheet
          role="dialog"
          aria-modal="true"
          aria-labelledby="topic-drawer-title"
          class="relative flex h-full w-full max-w-[560px] flex-col border-l border-line bg-paper shadow-[-24px_0_60px_rgba(23,19,15,0.16)]"
        >
          <header class="flex items-start gap-3 border-b border-line-soft px-6 py-5">
            <div class="min-w-0 flex-1">
              <div class="mb-2 flex items-center gap-2">
                <p class="eyebrow">Candidate / 候选</p>
                <StatusChip :status="topic.status" kind="topic" />
              </div>
              <h2
                id="topic-drawer-title"
                ref="heading"
                tabindex="-1"
                class="display text-[20px] leading-snug font-semibold outline-none"
              >
                {{ topic.title }}
              </h2>
            </div>
            <button class="btn-ghost btn-sm !px-2" @click="emit('close')">
              <X :size="15" />
            </button>
          </header>

          <div class="flex-1 overflow-y-auto px-6 py-5">
            <div class="grid grid-cols-3 gap-4">
              <ScoreMeter label="相关性" :value="topic.relevance_score" />
              <ScoreMeter label="潜力" :value="topic.potential_score" tone="accent" />
              <ScoreMeter label="时效" :value="topic.trend_score" tone="gold" />
            </div>

            <section v-if="opinion?.checked" class="mt-5 rounded-[10px] border border-line bg-paper-2 px-4 py-3">
              <div class="flex items-center justify-between gap-3">
                <div class="flex items-center gap-1.5">
                  <ShieldQuestion :size="13" class="text-muted" />
                  <p class="eyebrow">舆论检测</p>
                </div>
                <span class="chip" :class="opinionMeta.tone">{{ opinionMeta.label }}</span>
              </div>
              <p
                v-if="opinion.reason && opinion.verdict !== 'GROUNDED'"
                class="mt-2 text-[12px] leading-relaxed text-ink-2"
              >
                {{ opinion.reason }}
              </p>
              <p v-if="opinion.coverage" class="mt-2 text-[11px] leading-relaxed text-muted">
                材料 {{ opinion.coverage.doc_count ?? 0 }} 篇 · 来源
                {{ opinion.coverage.source_count ?? 0 }} 个 · 立场
                {{ opinion.coverage.stance_count ?? 0 }} 条
                <span v-if="opinion.coverage.missing_camps?.length">
                  · 缺
                  {{
                    opinion.coverage.missing_camps
                      .map((camp) => CAMP_LABEL[camp] ?? camp)
                      .join('、')
                  }}
                </span>
              </p>
              <p v-if="supplement?.rounds" class="mt-1 text-[11px] leading-relaxed text-muted">
                为缺口补采 1 轮：新收材料 {{ supplement.new_docs ?? 0 }} 篇 · 从中抽到立场
                {{ supplement.new_stances ?? 0 }} 条
                <span v-if="supplement.missing_after?.length">
                  · 仍缺
                  {{
                    supplement.missing_after.map((camp) => CAMP_LABEL[camp] ?? camp).join('、')
                  }}
                </span>
              </p>
              <!-- 「这几个数字是怎么来的」不该靠猜：每条 query 的参数、每篇材料的
                   去留都在取证页里。没有 seed_task_id 的老数据不显示入口，而不是给个死链。 -->
              <RouterLink
                v-if="topic?.seed_task_id"
                :to="`/w/${ws.currentId}/trails/${topic.seed_task_id}`"
                class="mt-2 inline-flex items-center gap-1 text-[11px] text-accent transition hover:underline"
                @click="emit('close')"
              >
                <RouteIcon :size="11" /> 看这次检索的取证过程
              </RouterLink>
            </section>

            <section v-if="brief.stances?.length" class="mt-7">
              <div class="mb-3 flex items-center gap-1.5">
                <ShieldQuestion :size="13" class="text-muted" />
                <p class="eyebrow">舆论基座</p>
              </div>
              <ul class="space-y-2">
                <li
                  v-for="(stance, i) in brief.stances"
                  :key="i"
                  class="rounded-[10px] border border-line px-3.5 py-2.5"
                >
                  <div class="flex items-center gap-2">
                    <span class="chip border-line text-muted">
                      {{ CAMP_LABEL[stance.camp] ?? stance.camp }}
                    </span>
                    <span class="text-[13px] font-medium text-ink">{{ stance.label }}</span>
                  </div>
                  <p class="mt-1.5 text-[12px] leading-relaxed text-ink-2">{{ stance.claim }}</p>
                  <p class="mt-1 text-[11px] leading-relaxed text-muted">
                    谁在说：{{ stance.audience }}
                  </p>
                </li>
              </ul>
            </section>

            <section v-if="brief.thesis" class="mt-6">
              <p class="eyebrow mb-2">核心论点</p>
              <p
                class="border-l-2 border-accent pl-3.5 font-serif text-[16px] leading-[1.8] text-ink"
              >
                {{ brief.thesis }}
              </p>
            </section>

            <section class="mt-5 grid grid-cols-1 gap-4">
              <div>
                <p class="eyebrow mb-1">目标读者</p>
                <p class="text-[13px] leading-relaxed text-ink-2">
                  {{ brief.audience || '—' }}
                </p>
              </div>
              <div v-if="brief.angle">
                <p class="eyebrow mb-1">切入角度</p>
                <p class="text-[13px] leading-relaxed text-ink-2">{{ brief.angle }}</p>
              </div>
              <div v-if="brief.why_now">
                <p class="eyebrow mb-1">为什么是现在</p>
                <p class="text-[13px] leading-relaxed text-ink-2">{{ brief.why_now }}</p>
              </div>
              <div v-if="brief.differentiator">
                <p class="eyebrow mb-1">与同类内容的不同</p>
                <p class="text-[13px] leading-relaxed text-ink-2">{{ brief.differentiator }}</p>
              </div>
            </section>

            <section v-if="brief.outline?.length" class="mt-7">
              <div class="mb-3 flex items-center gap-1.5">
                <Layers :size="13" class="text-muted" />
                <p class="eyebrow">论证结构</p>
              </div>
              <ol class="space-y-2.5">
                <li
                  v-for="(line, i) in brief.outline"
                  :key="i"
                  class="flex gap-2.5 text-[13px] leading-[1.75] text-ink-2"
                >
                  <span class="num mt-[3px] shrink-0 font-serif text-[12px] text-[#b9b0a1]">
                    {{ String(i + 1).padStart(2, '0') }}
                  </span>
                  <span>{{ line }}</span>
                </li>
              </ol>
            </section>

            <section v-if="brief.counterpoints?.length" class="mt-7">
              <div class="mb-3 flex items-center gap-1.5">
                <ShieldQuestion :size="13" class="text-muted" />
                <p class="eyebrow">反例与回应</p>
              </div>
              <div class="space-y-2">
                <p
                  v-for="(line, i) in brief.counterpoints"
                  :key="i"
                  class="rounded-md border border-[#e8e0d0] bg-[#faf6ec] px-3 py-2.5 text-[12.5px] leading-[1.75] text-[#6b5a34]"
                >
                  {{ line }}
                </p>
              </div>
            </section>

            <section class="mt-7">
              <div class="mb-3 flex items-center justify-between">
                <div class="flex items-center gap-1.5">
                  <FileSearch :size="13" class="text-muted" />
                  <p class="eyebrow">证据 · {{ resolved.length }}</p>
                </div>
                <span v-if="loadingEvidence" class="pulse-dot text-[11px] text-muted">
                  读取来源…
                </span>
              </div>

              <p
                v-if="!resolved.length"
                class="rounded-md border border-dashed border-line px-3 py-4 text-[12px] leading-relaxed text-muted"
              >
                {{
                  deepened
                    ? '这一步没有留下可用的证据引用。'
                    : '还没有深入过。选定之后才会检索材料、抽取原文并挂上证据。'
                }}
              </p>

              <ul v-else class="space-y-2.5">
                <li
                  v-for="row in resolved"
                  :key="row.ref.event_id"
                  class="rounded-md border border-line-soft bg-white/60 px-3 py-2.5"
                >
                  <div class="mb-1 flex items-center gap-1.5">
                    <span
                      class="chip border-[#e6ded0] bg-[#f4efe4] px-1.5 py-0 text-[10px] text-[#7a6a4d]"
                    >
                      {{ ROLE_LABEL[row.ref.role ?? 'SUPPORTING'] ?? row.ref.role }}
                    </span>
                    <span class="truncate text-[12.5px] font-medium text-ink">
                      {{ row.event?.title ?? '来源不可用' }}
                    </span>
                  </div>
                  <p class="line-clamp-3 text-[12px] leading-[1.7] text-[#6a6257]">
                    {{ row.event?.summary ?? '这条证据指向的事件已经被删除，或不属于当前工作区。' }}
                  </p>
                  <div class="mt-1.5 flex items-center gap-2 text-[10.5px] text-muted">
                    <span v-if="row.event?.source_published_at">
                      {{ formatDate(row.event.source_published_at) }}
                    </span>
                    <a
                      v-if="row.event?.url"
                      :href="row.event.url"
                      target="_blank"
                      rel="noreferrer noopener"
                      class="ml-auto inline-flex items-center gap-1 text-accent hover:underline"
                    >
                      原文 <ExternalLink :size="10" />
                    </a>
                  </div>
                </li>
              </ul>
            </section>

            <section v-if="brief.search?.queries?.length" class="mt-7">
              <p class="eyebrow mb-2">检索记录</p>
              <div class="space-y-1.5">
                <div
                  v-for="(item, i) in brief.search.queries"
                  :key="i"
                  class="flex items-start gap-2 text-[11.5px] text-[#6a6257]"
                >
                  <span
                    class="chip shrink-0 border-line bg-[#f1eee7] px-1.5 py-0 text-[10px] text-muted"
                  >
                    {{ PURPOSE_LABEL[item.purpose ?? ''] ?? item.purpose ?? '检索' }}
                  </span>
                  <span class="leading-relaxed">{{ item.query }}</span>
                </div>
              </div>
              <p class="mt-2 text-[10.5px] text-muted">
                {{ brief.search.provider }} · 材料 {{ brief.search.doc_count ?? 0 }} 条 ·
                入库证据 {{ brief.search.evidence_count ?? 0 }} 条
                <span v-if="brief.search.rejected_quotes">
                  · 引文机检丢弃 {{ brief.search.rejected_quotes }} 条
                </span>
                <span v-if="brief.search.degraded" class="text-warn"> · 本次检索已降级</span>
              </p>
            </section>
          </div>

          <footer class="flex items-center gap-3 border-t border-line-soft bg-[#f8f5ef] px-6 py-4">
            <p class="flex-1 text-[11.5px] leading-relaxed text-muted">
              {{
                selected
                  ? '已选定，链条会自动深入并生成初稿。'
                  : '选定后会检索材料、抽取证据，再交给写作与审核。'
              }}
            </p>
            <button
              v-if="!selected"
              class="btn-ghost btn-sm"
              :disabled="busy"
              @click="emit('reject', topic)"
            >
              不要这个
            </button>
            <button
              v-if="!selected"
              class="btn-accent"
              :disabled="busy || blocked"
              @click="emit('select', topic)"
            >
              <template v-if="pending">检测还没完成</template>
              <template v-else-if="blocked">舆论检测未通过</template>
              <template v-else>选定这篇 <ArrowUpRight :size="14" /></template>
            </button>
            <!-- 已选定的题：重新接上链路看进度（刷新后前端状态会丢，后端还在跑）。 -->
            <button v-else class="btn-ghost" :disabled="busy" @click="emit('select', topic)">
              看进度
            </button>
          </footer>
        </aside>
      </div>
    </Transition>
  </Teleport>
</template>

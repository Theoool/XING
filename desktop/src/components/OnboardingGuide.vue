<script setup lang="ts">
/**
 * 新用户上手引导。
 *
 * 三条设计原则：
 *
 * 1. **进度来自真实数据，不是勾选状态。** 每一步的完成条件是「库里有没有
 *    这件事」，而不是「用户点没点过那个按钮」。点过但失败的操作不算完成 ——
 *    否则引导会在一个空库上宣称「你已经写完了第一篇」。
 * 2. **不挡路。** 它是一张可以整块关掉的卡片，不是遮罩式教程。第二次进入
 *    应用时用户已经在干活，不该再被四步引导按住。
 * 3. **关掉之后能找回来。** 设置页有「重新查看上手引导」，因为跳过的代价
 *    不应该等于永久丢失。
 */
import { ArrowRight, Check, ChevronRight, X } from 'lucide-vue-next'
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'

const props = defineProps<{
  assets: number
  /** 至少跑过一次信号挖掘的会话数。 */
  minedSessions: number
  /** 已采纳过创意的会话数。 */
  decidedSessions: number
  /** 已经写出初稿的资产数（READY）。 */
  ready: number
}>()

const router = useRouter()
const STORAGE_KEY = 'xing.onboarding.dismissed'
const dismissed = ref(localStorage.getItem(STORAGE_KEY) === '1')

interface Step {
  key: string
  title: string
  hint: string
  done: boolean
  action: string
  to: string
}

const steps = computed<Step[]>(() => [
  {
    key: 'assets',
    title: '放进来第一批材料',
    hint: props.assets ? `${props.assets} 篇资产已入库` : '上传文件、贴一段文字，或者从订阅里导入',
    done: props.assets > 0,
    action: '去资产库',
    to: '/library',
  },
  {
    key: 'mine',
    title: '从材料里挖信号',
    hint: props.minedSessions ? `${props.minedSessions} 次挖掘已完成` : '挑几篇资产，让系统找出矛盾、空白和变化',
    done: props.minedSessions > 0,
    action: '去创作台',
    to: '/studio',
  },
  {
    key: 'decide',
    title: '采纳一个值得写的角度',
    hint: props.decidedSessions ? `${props.decidedSessions} 个会话已定题` : '看几条创意，选一个你真有话说的',
    done: props.decidedSessions > 0,
    action: '看创意',
    to: '/studio',
  },
  {
    key: 'draft',
    title: '写出第一版初稿',
    hint: props.ready ? `${props.ready} 篇已署名` : '简报确认后一键生成，再逐段改',
    done: props.ready > 0,
    action: '看初稿',
    to: '/library',
  },
])

const doneCount = computed(() => steps.value.filter((s) => s.done).length)
const current = computed(() => steps.value.find((s) => !s.done) ?? null)
const allDone = computed(() => doneCount.value === steps.value.length)

function dismiss() {
  dismissed.value = true
  localStorage.setItem(STORAGE_KEY, '1')
}

function go(step: Step) {
  void router.push(step.to)
}
</script>

<template>
  <section v-if="!dismissed && !allDone" class="guide">
    <header class="guide__head">
      <div>
        <span class="eyebrow">上手</span>
        <h2 class="guide__title">
          {{ current ? `第 ${doneCount + 1} 步 · ${current.title}` : '准备就绪' }}
        </h2>
        <p class="guide__sub">
          {{ current?.hint || '四步都完成了。接下来去创作台开始新的一轮。' }}
        </p>
      </div>
      <div class="row gap-2">
        <button v-if="current" class="btn btn--sm btn--primary" @click="go(current)">
          {{ current.action }}<ArrowRight :size="13" />
        </button>
        <button class="icon-btn" aria-label="关闭引导" title="不再显示（可在设置里重新打开）" @click="dismiss">
          <X :size="14" />
        </button>
      </div>
    </header>

    <ol class="guide__steps">
      <li v-for="(step, index) in steps" :key="step.key" class="guide__step" :class="{ 'is-done': step.done, 'is-now': current?.key === step.key }">
        <span class="guide__dot">
          <Check v-if="step.done" :size="11" :stroke-width="2.6" />
          <template v-else>{{ index + 1 }}</template>
        </span>
        <div class="grow" style="min-width: 0">
          <span class="guide__label">{{ step.title }}</span>
          <span class="guide__hint">{{ step.hint }}</span>
        </div>
        <button v-if="!step.done" class="guide__go" @click="go(step)">
          <ChevronRight :size="13" />
        </button>
      </li>
    </ol>
  </section>
</template>

<style scoped>
.guide {
  border: 1px solid var(--line);
  border-radius: 12px;
  background: var(--surface);
  padding: 16px 18px 6px;
}
.guide__head { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px; }
.guide__title { margin: 4px 0 2px; font-size: var(--text-base); font-weight: 600; color: var(--ink); }
.guide__sub { font-size: var(--text-xs); color: var(--muted); line-height: 1.6; }
.guide__steps { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 14px 0 10px; padding: 0; list-style: none; }
.guide__step { display: flex; align-items: flex-start; gap: 8px; padding: 10px 10px 12px; border-radius: 8px; border: 1px solid transparent; }
.guide__step.is-now { border-color: var(--line); background: var(--surface-2); }
.guide__step.is-done { opacity: 0.55; }
.guide__dot {
  flex: none; width: 18px; height: 18px; border-radius: 50%; display: grid; place-items: center;
  font-size: 10px; font-family: var(--font-mono); color: var(--ink-3); border: 1px solid var(--line);
}
.guide__step.is-done .guide__dot { background: var(--ok, #3f9d6b); border-color: transparent; color: #fff; }
.guide__step.is-now .guide__dot { border-color: var(--ink-3); color: var(--ink); }
.guide__label { display: block; font-size: var(--text-xs); font-weight: 600; color: var(--ink); }
.guide__hint { display: block; margin-top: 2px; font-size: var(--text-2xs); color: var(--muted); line-height: 1.5; }
.guide__go { flex: none; border: 0; background: transparent; color: var(--ink-3); cursor: pointer; padding: 2px; }
.guide__go:hover { color: var(--ink); }
</style>

<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { RefreshCw, RotateCcw, Route } from 'lucide-vue-next'

import AsyncStatePanel from '@/components/AsyncStatePanel.vue'
import InspectorDrawer from '@/components/InspectorDrawer.vue'
import { errorMessage } from '@/api/client'
import { getTopicChain, retryTopicChain, type ChainStatus, type ChainStep } from '@/api/topics'
import { getTaskTrail } from '@/api/recipes-tasks'

const props = defineProps<{ workspaceId: string; topicId: string }>()

const open = ref(false)
const chain = ref<ChainStatus | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const busyStep = ref('')
const trail = ref<Record<string, unknown> | null>(null)
let timer: number | undefined

const stepTone = (step: ChainStep) => {
  if (step.status === 'DONE') return 'chip--ok'
  if (step.status === 'FAILED') return 'chip--bad'
  if (['RUNNING', 'QUEUED', 'RETRYING'].includes(step.status)) return 'chip--info'
  return 'chip--plain'
}

async function load() {
  if (!props.workspaceId || !props.topicId) return
  loading.value = true
  error.value = null
  try {
    chain.value = await getTopicChain(props.workspaceId, props.topicId)
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    loading.value = false
  }
}

async function retry(step: string) {
  if (!['deepen', 'write', 'review'].includes(step)) return
  busyStep.value = step
  try {
    chain.value = await retryTopicChain(
      props.workspaceId,
      props.topicId,
      step as 'deepen' | 'write' | 'review',
    )
    await load()
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busyStep.value = ''
  }
}

async function showTrail(step: ChainStep) {
  if (!step.task_id) return
  busyStep.value = step.key
  try {
    trail.value = (await getTaskTrail(props.workspaceId, step.task_id)) as unknown as Record<string, unknown>
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    busyStep.value = ''
  }
}

function schedule() {
  window.clearInterval(timer)
  if (!open.value) return
  timer = window.setInterval(() => {
    if (!chain.value || ['DONE', 'FAILED', 'REJECTED'].includes(chain.value.phase)) return
    void load()
  }, 3000)
}

watch(open, (value) => {
  if (value) {
    void load()
    schedule()
  } else {
    window.clearInterval(timer)
    trail.value = null
  }
})

onBeforeUnmount(() => window.clearInterval(timer))
</script>

<template>
  <section class="chain-block">
    <div class="row" style="justify-content: space-between; align-items: flex-start; gap: 12px">
      <div>
        <span class="eyebrow">链路</span>
        <h3>{{ chain?.phase ?? '七环状态' }}</h3>
      </div>
      <button class="btn btn--sm" @click="open = true">
        <Route :size="13" />查看链路
      </button>
    </div>
    <p class="muted" style="font-size: var(--text-xs)">
      {{ chain?.failed_step ? `失败环节：${chain.failed_step}` : '调研、写作、评审走到哪一步，失败可单独重跑。' }}
    </p>

    <InspectorDrawer
      :open="open"
      title="选题链路"
      subtitle="七环状态与失败恢复"
      :width="430"
      @close="open = false"
    >
      <AsyncStatePanel :loading="loading" :error="error" :empty="!chain" @retry="load">
        <div v-if="chain" class="col gap-3">
          <div class="chain-meta">
            <span class="chip chip--info">{{ chain.phase }}</span>
            <span v-if="chain.workers_online != null" class="chip chip--plain">
              worker {{ chain.workers_online }} 在线
            </span>
            <span v-if="chain.failed_step" class="chip chip--bad">失败 {{ chain.failed_step }}</span>
          </div>
          <article v-for="step in chain.steps" :key="step.key" class="chain-step">
            <div class="row gap-2">
              <span class="mono">{{ step.key }}</span>
              <span class="chip" :class="stepTone(step)">{{ step.status }}</span>
              <span class="grow" />
              <span class="muted" style="font-size: var(--text-2xs)">{{ step.label }}</span>
            </div>
            <p v-if="step.error" class="chain-error">{{ step.error.message ?? JSON.stringify(step.error) }}</p>
            <div class="row gap-2">
              <button
                v-if="['deepen', 'write', 'review'].includes(step.key) && (step.status === 'FAILED' || step.retryable)"
                class="btn btn--sm"
                :disabled="busyStep === step.key"
                @click="retry(step.key)"
              >
                <RotateCcw :size="12" />重跑
              </button>
              <button
                v-if="step.task_id"
                class="btn btn--sm btn--ghost"
                :disabled="busyStep === step.key"
                @click="showTrail(step)"
              >
                <RefreshCw :size="12" />轨迹
              </button>
            </div>
          </article>
          <pre v-if="trail" class="chain-trail">{{ JSON.stringify(trail, null, 2) }}</pre>
        </div>
      </AsyncStatePanel>
    </InspectorDrawer>
  </section>
</template>

<style scoped>
.chain-block { display: grid; gap: 10px; }
.chain-block h3 { margin: 3px 0 0; font-family: var(--font-display); font-size: var(--text-md); }
.chain-meta { display: flex; flex-wrap: wrap; gap: 6px; }
.chain-step { display: grid; gap: 7px; padding: 10px 12px; border: 1px solid var(--line); border-radius: var(--r-md); }
.chain-error { margin: 0; color: var(--bad); font-size: var(--text-xs); }
.chain-trail { margin: 0; padding: 10px; max-height: 260px; overflow: auto; background: var(--surface-2); border-radius: var(--r-sm); font-size: 10px; }
</style>

<script setup lang="ts">
import { useAppStore } from '@/stores/app'
import { ref, watch } from 'vue'
import { History, Lightbulb, Sparkles, Trash2 } from 'lucide-vue-next'

import AsyncStatePanel from '@/components/AsyncStatePanel.vue'
import InspectorDrawer from '@/components/InspectorDrawer.vue'
import { errorMessage } from '@/api/client'
import { deleteCreativeIdea, deleteCreativeSession, fetchIdeas, fetchSessions, fetchSignals } from '@/api'
import type { CreativeSignal, Idea, Session } from '@/api/types'

const app = useAppStore()
const props = defineProps<{ workspaceId: string }>()

const open = ref(false)
const sessions = ref<Session[]>([])
const selected = ref<Session | null>(null)
const signals = ref<CreativeSignal[]>([])
const ideas = ref<Idea[]>([])
const loading = ref(false)
const detailLoading = ref(false)
const error = ref<string | null>(null)

async function load() {
  loading.value = true
  error.value = null
  try {
    sessions.value = await fetchSessions(props.workspaceId)
    if (!selected.value && sessions.value[0]) await choose(sessions.value[0])
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    loading.value = false
  }
}

async function choose(session: Session) {
  selected.value = session
  detailLoading.value = true
  try {
    const [signalRows, ideaRows] = await Promise.all([
      fetchSignals(props.workspaceId, session.id).catch(() => []),
      fetchIdeas(props.workspaceId, session.id).catch(() => []),
    ])
    signals.value = signalRows
    ideas.value = ideaRows
  } catch (cause) {
    error.value = errorMessage(cause)
  } finally {
    detailLoading.value = false
  }
}

async function removeSession(session: Session) {
  const ok = await app.confirm({ title: '删除会话', body: `删除会话「${session.goal || '未命名'}」及其未采纳创意？`, confirmText: '删除', danger: true })
  if (!ok) return
  try {
    await deleteCreativeSession(props.workspaceId, session.id)
    if (selected.value?.id === session.id) {
      selected.value = null
      signals.value = []
      ideas.value = []
    }
    await load()
  } catch (cause) {
    error.value = errorMessage(cause)
  }
}

async function removeIdea(idea: Idea) {
  const ok = await app.confirm({ title: '删除创意', body: `删除创意「${idea.title}」？`, confirmText: '删除', danger: true })
  if (!ok) return
  try {
    await deleteCreativeIdea(props.workspaceId, idea.id)
    if (selected.value) await choose(selected.value)
  } catch (cause) {
    error.value = errorMessage(cause)
  }
}

watch(open, (value) => {
  if (value) void load()
})
</script>

<template>
  <section class="session-entry">
    <button class="btn btn--sm" @click="open = true">
      <History :size="13" />会话历史
    </button>
    <InspectorDrawer
      :open="open"
      title="资产派生会话"
      subtitle="信号与创意为什么出现"
      :width="520"
      @close="open = false"
    >
      <AsyncStatePanel
        :loading="loading"
        :error="error"
        :empty="!sessions.length"
        empty-title="还没有资产会话"
        empty-body="先在上方运行一次资产派生，系统会保留信号、创意与证据。"
        @retry="load"
      >
        <div class="session-layout">
          <div class="session-list">
            <button
              v-for="session in sessions"
              :key="session.id"
              class="session-row"
              :class="{ 'is-on': selected?.id === session.id }"
              @click="choose(session)"
            >
              <strong>{{ session.goal || '未命名会话' }}</strong>
              <span class="mono muted">{{ session.status }} · {{ session.idea_count }} 创意</span>
              <span class="session-del" role="button" tabindex="0" @click.stop="removeSession(session)" @keydown.enter.stop="removeSession(session)">
                <Trash2 :size="11" />
              </span>
            </button>
          </div>
          <div v-if="selected" class="session-detail">
            <div class="row gap-2" style="flex-wrap: wrap">
              <span class="chip chip--plain">{{ selected.format }}</span>
              <span class="chip chip--info">{{ selected.status }}</span>
              <span class="chip chip--plain">{{ selected.resolved_asset_count }} 篇资产</span>
            </div>
            <p class="muted" style="font-size: var(--text-caption)">受众：{{ selected.audience || '未填写' }}</p>

            <div v-if="detailLoading" class="muted" style="font-size: var(--text-caption)">读取信号与创意中…</div>
            <template v-else>
              <div class="session-section">
                <span class="eyebrow"><Sparkles :size="12" />信号 {{ signals.length }}</span>
                <p v-if="!signals.length" class="muted">还没有信号。</p>
                <div v-for="signal in signals" :key="signal.id" class="session-signal">
                  <span class="chip chip--plain">{{ signal.signal_type }}</span>
                  <p>{{ signal.text }}</p>
                  <small class="muted">{{ signal.evidences.length }} 条引证 · 置信 {{ signal.confidence }}</small>
                </div>
              </div>
              <div class="session-section">
                <span class="eyebrow"><Lightbulb :size="12" />创意 {{ ideas.length }}</span>
                <p v-if="!ideas.length" class="muted">还没有创意。</p>
                <div v-for="idea in ideas" :key="idea.id" class="session-idea">
                  <div class="row" style="justify-content: space-between">
                    <strong>{{ idea.title }}</strong>
                    <button class="icon-btn" aria-label="删除创意" @click="removeIdea(idea)"><Trash2 :size="11" /></button>
                  </div>
                  <p>{{ idea.thesis }}</p>
                  <small class="muted">{{ idea.status }} · 拟合 {{ idea.fit }} · 新颖 {{ idea.novelty }}</small>
                </div>
              </div>
            </template>
          </div>
        </div>
      </AsyncStatePanel>
    </InspectorDrawer>
  </section>
</template>

<style scoped>
.session-entry { display: flex; justify-content: flex-end; }
.session-layout { display: grid; grid-template-columns: 190px minmax(0, 1fr); gap: var(--s3); }
.session-list { display: grid; align-content: start; gap: var(--s1-5); }
.session-row { text-align: left; padding: var(--s2-5) var(--s2-5); border: 1px solid var(--line); border-radius: var(--r-md); background: var(--surface); display: grid; gap: var(--s1); }
.session-row.is-on { border-color: var(--accent); background: var(--accent-soft); }
.session-row strong { font-size: var(--text-caption); }
.session-del { margin-top: var(--s-half); color: var(--muted); width: fit-content; }
.session-del:hover { color: var(--bad); }
.session-row span { font-size: var(--text-micro); }
.session-detail { display: grid; gap: var(--s2-5); min-width: 0; }
.session-section { display: grid; gap: var(--s2); padding-top: var(--s2); border-top: 1px solid var(--line); }
.session-signal, .session-idea { padding: var(--s2-5) var(--s2-5); border: 1px solid var(--line); border-radius: var(--r-sm); display: grid; gap: var(--s1-5); }
.session-signal p, .session-idea p { margin: 0; font-size: var(--text-caption); line-height: 1.6; }
.session-idea strong { font-size: var(--text-caption); }
.session-section .eyebrow { display: inline-flex; align-items: center; gap: var(--s1-5); }
@container viewport (width < 720px) { .session-layout { grid-template-columns: 1fr; } }
</style>

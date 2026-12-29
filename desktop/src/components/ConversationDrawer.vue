<script setup lang="ts">
import { X } from 'lucide-vue-next'
import { AnimatePresence, Motion } from 'motion-v'

import BaseTabs from '@/components/BaseTabs.vue'
import BlockList from '@/components/agent/BlockList.vue'
import { useConversationChat } from '@/composables/useConversationChat'
import { relativeTime } from '@/lib/format'

/** 全局抽屉：问资产（带资产范围）/ 助手（可执行、带记忆）。
 *  不离开当前工作、不遮挡纸页阅读（透明遮罩），引用在抽屉内浮纸展开。
 *  进出动效由 motion-v 驱动（原来是 v-if + CSS drawerIn，关闭时没有退出动画）。 */
const EASE_ENTER = [0.16, 1, 0.3, 1] as const
const EASE_EXIT = [0.4, 0, 1, 1] as const
const drawerMotion = {
  initial: { opacity: 0, x: 16 },
  animate: { opacity: 1, x: 0, transition: { duration: 0.2, ease: EASE_ENTER } },
  exit: { opacity: 0, x: 16, transition: { duration: 0.16, ease: EASE_EXIT } },
}

const {
  app, mode, showMemory, bodyEl, inputEl, draft, sending, loading, historyOpen, agentMode, intentText,
  messages, savingId, conversations, activeId, activeScopeLabel, placeholder, msgHtml, memory,
  openAsk, openAgent, createNew, send, stop, onInputKey, saveAsAsset, copy, retry,
  onBlockRoute, onBlockPrompt, decideApproval, citePop, onBodyClick, openCitation, setMode,
} = useConversationChat()

const MODE_TABS = [
  { value: 'ask', label: '问资产' },
  { value: 'agent', label: '助手' },
]
function onModeChange(value: string) {
  if (value === 'ask' || value === 'agent') setMode(value)
}
</script>

<template>
  <AnimatePresence>
    <Motion
      v-if="app.drawerMode"
      key="drawer"
      as="aside"
      class="drawer"
      role="dialog"
      aria-modal="true"
      aria-label="问资产与助手"
      v-bind="drawerMotion"
    >
    <div class="drawer-head">
      <BaseTabs
        :model-value="mode"
        :items="MODE_TABS"
        variant="seg"
        :list-style="{ gap: '0' }"
        aria-label="对话模式"
        @update:model-value="onModeChange"
      />
      <div class="drawer-tools">
        <button class="btn btn--text btn--sm" @click="historyOpen = !historyOpen">
          {{ activeId ? '最近 ▾' : '会话 ▾' }}
        </button>
        <button class="btn btn--text btn--sm" @click="createNew">新建</button>
        <button class="icon-btn" aria-label="关闭抽屉" @click="app.closeDrawer()">
          <X :size="16" :stroke-width="1.5" />
        </button>
      </div>
    </div>

    <div v-if="historyOpen && !showMemory" class="drawer-history">
      <div class="dh-label">{{ mode === 'ask' ? '问答会话' : '助手会话' }}</div>
      <button
        v-for="c in conversations"
        :key="c.id"
        class="dh-item"
        :class="{ active: c.id === activeId }"
        @click="mode === 'ask' ? openAsk(c.id) : openAgent(c.id)"
      >
        <span class="ellip">{{ c.title }}</span>
        <span class="mono">{{ relativeTime(c.updated_at) }}</span>
      </button>
      <div v-if="!conversations.length" class="dh-label">还没有会话</div>
    </div>

    <div ref="bodyEl" class="drawer-body" @click="onBodyClick">
      <!-- 记忆（助手抽屉的第三个标签） -->
      <template v-if="showMemory">
        <p class="mem-lead">记忆由助手在对话中自动积累，只读为主；删除需要确认。</p>
        <div v-if="memory.loading" class="mono" style="padding: var(--s2) 0">载入中…</div>
        <div class="mem-sec">
          <div class="label">今天</div>
          <div v-for="e in memory.today?.highlights ?? []" :key="e.id" class="mem-item">
            <span class="mono">{{ relativeTime(e.occurred_at) }}</span>
            <span>{{ String(e.payload?.summary ?? e.payload?.text ?? e.event_type) }}</span>
          </div>
          <div v-if="!memory.today?.highlights?.length" class="mem-item">
            <span class="mono">—</span><span>今天还没有可摘要的活动。</span>
          </div>
        </div>
        <div class="mem-sec">
          <div class="label">摘要</div>
          <div v-for="d in memory.digests" :key="d.id" class="mem-item">
            <span class="mono">{{ d.digest_date }}</span>
            <span>{{ d.summary_md || d.highlights?.map((h) => h.text).slice(0, 3).join('；') || '（无摘要）' }}</span>
          </div>
          <div v-if="!memory.digests.length" class="mem-item"><span class="mono">—</span><span>还没有周摘要。</span></div>
        </div>
        <div class="mem-sec">
          <div class="label">长期事实</div>
          <div v-for="m in memory.items" :key="m.id" class="mem-item">
            <span class="mono">{{ m.kind }}</span>
            <span><b>{{ m.title }}</b> · {{ m.content }}</span>
          </div>
          <div v-if="!memory.items.length" class="mem-item"><span class="mono">—</span><span>还没有沉淀出长期事实。</span></div>
        </div>
      </template>

      <!-- 对话流 -->
      <template v-else>
        <div v-if="!messages.length && !loading" class="drawer-empty">
          <p class="mem-lead">
            {{ mode === 'ask' ? '就你的资产提问，回答会带可回溯的引用。' : '让助手读资产、查热榜、给出下一步。' }}
          </p>
        </div>
        <template v-for="m in messages" :key="m.clientKey ?? m.id">
          <div v-if="m.role === 'user'" class="msg-user">
            <div class="q">{{ m.content }}</div>
            <div class="t mono">{{ relativeTime(m.createdAt) }}</div>
          </div>
          <div v-else class="answer">
            <details v-if="m.progress?.length || intentText" class="process">
              <summary>
                过程 · {{ m.progress?.length ?? 0 }} 次工具调用{{ intentText ? ` · ${intentText}` : '' }}
              </summary>
              <div class="pl">
                <div v-if="intentText">意图：{{ intentText }}</div>
                <div v-for="(p, i) in m.progress ?? []" :key="i">
                  {{ p.status === 'done' ? (p.ok ? '✓' : '✕') : '…' }} {{ p.tool }}
                </div>
              </div>
            </details>
            <div v-if="m.content" v-html="msgHtml(m)" />
            <div v-else-if="m.streaming" class="typing">
              {{ mode === 'agent' ? '正在读取资产与热榜…' : '正在检索资产…' }}
            </div>
            <div v-if="m.streaming && m.content" class="caret" aria-hidden="true" />
            <BlockList
              v-if="m.blocks?.length"
              :blocks="m.blocks"
              :on-route="onBlockRoute"
              :on-prompt="onBlockPrompt"
              :on-resume="decideApproval"
            />
            <div v-if="m.error" class="field__error" role="alert">{{ m.error }}</div>
            <div v-else-if="m.stopped" class="mono">已停止生成</div>
            <div v-if="!m.streaming && !m.error && m.content" class="answer-actions">
              <button v-if="mode === 'ask'" :disabled="savingId === m.id" @click="saveAsAsset(m)">
                {{ savingId === m.id ? '保存中…' : '保存为资产' }}
              </button>
              <button @click="copy(m)">复制</button>
              <button @click="retry(m)">重试</button>
            </div>
          </div>
        </template>
      </template>

      <div v-if="citePop" class="cite-pop" :style="{ left: citePop.left + 'px', top: citePop.top + 'px' }">
        <div class="cp-k">引用 [{{ citePop.c.n }}]</div>
        <div class="cp-t">{{ citePop.c.title }}</div>
        <div class="cp-q">{{ citePop.c.snippet }}</div>
        <div class="cp-a">
          <button class="link" @click="openCitation(citePop.c)">在资产库中打开 →</button>
        </div>
      </div>
    </div>

    <div class="drawer-foot">
      <template v-if="showMemory">
        <div class="mem-tabs">
          <button @click="app.drawerTab = 'chat'">对话</button>
          <button class="active" @click="app.drawerTab = 'memory'">记忆</button>
        </div>
        <div class="mono" style="padding: var(--s1) 0 var(--s-half)">只读视图 · 删除记忆需在对话里确认</div>
      </template>
      <template v-else>
        <div v-if="mode === 'agent'" class="mem-tabs">
          <button class="active" @click="app.drawerTab = 'chat'">对话</button>
          <button @click="app.drawerTab = 'memory'">记忆</button>
        </div>
        <div class="ask-input">
          <textarea
            ref="inputEl"
            v-model="draft"
            rows="1"
            :placeholder="placeholder"
            @keydown="onInputKey"
          />
          <div class="ask-tools">
            <button v-if="mode === 'agent'" class="tool" @click="agentMode = agentMode === 'read' ? 'act' : 'read'">
              {{ agentMode === 'act' ? '工具 · 可读写' : '工具 · 只读' }}
            </button>
            <span v-else class="tool" title="会话创建时固定，新的会话默认覆盖整个工作区资产">
              资产范围 · {{ activeScopeLabel }}
            </span>
            <button v-if="sending" class="send" @click="stop">停止</button>
            <button v-else class="send" @click="send">
              发送 <span style="font-family: var(--font-mono); font-weight: var(--fw-regular)">Enter</span>
            </button>
          </div>
        </div>
      </template>
    </div>
    </Motion>
  </AnimatePresence>
</template>

<style scoped>
/* 抽屉内容列是 agent 输出 block 的容器刻度（@container drawer）—— 见 styles/agent-blocks.css */
.drawer-body {
  container-type: inline-size;
  container-name: drawer;
}
.drawer-history {
  flex: none;
  max-height: 220px;
  overflow-y: auto;
  border-bottom: 1px solid var(--rule);
  padding: var(--s1-5) 0;
  background: var(--sheet-2);
}
.dh-label {
  padding: var(--s1-5) var(--s5-5) var(--s1);
  font-family: var(--font-mono);
  font-size: var(--text-label);
  letter-spacing: 0.1em;
  color: var(--ink-3);
}
.dh-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--s3);
  width: 100%;
  height: 32px;
  padding: 0 var(--s5-5);
  font-size: var(--text-body-sm);
  color: var(--ink-2);
  text-align: left;
}
.dh-item:hover,
.dh-item.active {
  background: var(--sheet);
  color: var(--ink);
}
.drawer-empty {
  padding: var(--s1-5) 0;
}
.caret {
  display: inline-block;
  width: 2px;
  height: 15px;
  margin-left: var(--s-half);
  vertical-align: -2px;
  background: var(--cinnabar);
  animation: caretBlink 1s steps(1) infinite;
}
.answer :deep(.ah) {
  font-family: var(--font-sans);
  font-size: var(--text-body-sm);
  font-weight: var(--fw-semibold);
  color: var(--ink);
  margin: var(--s3-5) 0 var(--s1-5);
}
.answer :deep(code) {
  font-family: var(--font-mono);
  font-size: var(--text-sub);
  background: var(--sheet-2);
  padding: 1px var(--s1);
}
.answer :deep(ul) {
  list-style: disc;
  padding-left: var(--s5);
  margin: 0 0 var(--s3-5);
}
.answer :deep(ul li) {
  margin-bottom: var(--s1-5);
  font-family: var(--font-serif);
  font-size: var(--text-lead);
  line-height: 1.75;
}
.answer :deep(blockquote) {
  margin: 0 0 var(--s3-5);
  padding-left: var(--s3-5);
  border-left: 2px solid var(--rule-strong);
  color: var(--ink-2);
}
.ts-actions button:hover {
  color: var(--ink);
}
</style>

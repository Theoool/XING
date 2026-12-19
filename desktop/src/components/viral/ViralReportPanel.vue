<script setup lang="ts">
import { NButton, NEmpty } from 'naive-ui'
import { ArrowRight, RefreshCw } from 'lucide-vue-next'

import type { ViralAngle, ViralReport, ViralReportSummary, ViralRisk } from '@/api/viral'
import { relativeTime } from '@/lib/format'
import ViralVideoPanel from './ViralVideoPanel.vue'

const STATUS_TEXT: Record<string, string> = {
  QUEUED: '排队中',
  TRANSCRIBING: '正在提取视频字幕',
  STRUCTURING: '正在分析视频结构',
  ANALYZING: '正在拆解爆款',
  ANGLING: '正在生成追法角度',
  ANGLES_READY: '角度已就绪，正在出稿',
  GENERATING: '正在写成稿',
  DRAFT_READY: '成稿已就绪',
  FAILED: '处理失败',
}

const RISK_TEXT: Record<ViralRisk, string> = { LOW: '低', MEDIUM: '中', HIGH: '高' }

defineProps<{
  current: ViralReport | null
  reports: ViralReportSummary[]
  isPending: boolean
  loadingList: boolean
  generatingAngle: string
  errorText: string
  failureText: string
  platformLabel: (platform: string) => string
}>()

const emit = defineEmits<{
  (e: 'choose-angle', angle: ViralAngle): void
  (e: 'select-report', reportId: string): void
  (e: 'open-draft'): void
  (e: 'refresh'): void
}>()

function statusText(status: string): string {
  return STATUS_TEXT[status] ?? status
}

function relativeTimeOrDash(value: string | null | undefined): string {
  return value ? relativeTime(value) : '—'
}
</script>

<template>
  <section class="viral-result">
    <div v-if="!current" class="viral-card viral-empty">
      <NEmpty description="还没有追爆款报告">
        <template #extra>
          <span class="viral-card__hint">在左边粘贴一条爆款，或者从下面的历史里选一条。</span>
        </template>
      </NEmpty>
    </div>

    <template v-else>
      <div class="viral-card">
        <header class="viral-head">
          <div class="grow">
            <div class="viral-head__tags">
              <span class="status-pill" :data-status="current.status">{{ statusText(current.status) }}</span>
              <span v-if="current.tier" class="tier-pill" :data-tier="current.tier">{{ current.tier }}</span>
              <span v-if="current.viral_score !== null" class="viral-score">
                {{ current.viral_score }}<small> / 100</small>
              </span>
            </div>
            <h2 class="viral-head__title">{{ current.title }}</h2>
            <p class="viral-head__meta">
              {{ current.media_kind === 'VIDEO' ? '视频 · ' : '' }}{{ platformLabel(current.platform) }} ·
              {{ relativeTimeOrDash(current.updated_at) }}
            </p>
          </div>
          <NButton v-if="current.content_id" type="primary" size="small" @click="emit('open-draft')">
            打开成稿 <ArrowRight :size="14" />
          </NButton>
        </header>

        <div v-if="isPending" class="viral-progress">
          <span class="viral-progress__dot" />{{ statusText(current.status) }}… 完成后会自动刷新
        </div>
        <div v-if="current.status === 'FAILED'" class="viral-error">{{ failureText }}</div>
        <div v-if="errorText" class="viral-error">{{ errorText }}</div>
      </div>

      <ViralVideoPanel v-if="current.media_kind === 'VIDEO'" :current="current" />

      <div v-if="current.gene_card" class="viral-card">
        <h3 class="viral-card__title">爆款基因卡</h3>
        <p class="viral-thesis">{{ current.gene_card.thesis }}</p>
        <dl class="gene-grid">
          <div>
            <dt>钩子类型</dt>
            <dd>{{ current.gene_card.hook.type }}</dd>
          </div>
          <div>
            <dt>钩子套路</dt>
            <dd>{{ current.gene_card.hook.pattern }}</dd>
          </div>
          <div class="span2">
            <dt>为什么有效</dt>
            <dd>{{ current.gene_card.hook.why_it_works }}</dd>
          </div>
        </dl>
        <ol class="gene-structure">
          <li v-for="(part, index) in current.gene_card.structure" :key="index">
            <strong>{{ part.part }}</strong>
            <span class="gene-role">{{ part.role }}</span>
            <p>{{ part.summary }}</p>
          </li>
        </ol>
        <div class="chip-row">
          <span v-for="trigger in current.gene_card.emotion_triggers" :key="trigger" class="chip">
            {{ trigger }}
          </span>
        </div>
        <p class="gene-line"><b>立场：</b>{{ current.gene_card.stance }}</p>
        <p class="gene-line"><b>受众张力：</b>{{ current.gene_card.audience_tension }}</p>
        <p class="gene-line">
          <b>可迁移套路：</b>{{ current.gene_card.transferable_patterns.join('；') }}
        </p>
        <p v-if="current.gene_card.risks.length" class="gene-line gene-line--warn">
          <b>风险：</b>{{ current.gene_card.risks.join('；') }}
        </p>
      </div>

      <div v-if="current.angles.length" class="viral-card">
        <h3 class="viral-card__title">3 个追法 · 换角度不搬运</h3>
        <div class="angle-list">
          <article
            v-for="angle in current.angles"
            :key="angle.id"
            class="angle"
            :class="{ 'is-active': current.selected_angle_id === angle.id }"
          >
            <header class="angle__head">
              <h4>{{ angle.title }}</h4>
              <span v-if="angle.recommended" class="rec-badge">推荐</span>
              <span class="angle__score">{{ angle.score }}</span>
            </header>
            <p class="angle__angle">{{ angle.angle }}</p>
            <p class="angle__line"><b>钩子：</b>{{ angle.hook }}</p>
            <p class="angle__line"><b>为什么适合：</b>{{ angle.why_it_fits }}</p>
            <p class="angle__line"><b>差异化：</b>{{ angle.differentiation }}</p>
            <div class="chip-row">
              <span class="chip" :data-risk="angle.risk_level">风险 {{ RISK_TEXT[angle.risk_level] }}</span>
              <span class="chip" :data-risk="angle.similarity_risk">
                同质 {{ RISK_TEXT[angle.similarity_risk] }}
              </span>
            </div>
            <p v-if="angle.evidence_needed.length" class="angle__line">
              <b>需要补的材料：</b>{{ angle.evidence_needed.join('；') }}
            </p>
            <NButton
              size="small"
              :type="angle.recommended ? 'primary' : 'default'"
              :secondary="!angle.recommended"
              :loading="generatingAngle === angle.id"
              :disabled="isPending"
              @click="emit('choose-angle', angle)"
            >
              用这个角度出稿
            </NButton>
          </article>
        </div>
      </div>
    </template>

    <div class="viral-card">
      <header class="viral-recent__head">
        <h3 class="viral-card__title">最近追过</h3>
        <NButton size="tiny" quaternary :loading="loadingList" @click="emit('refresh')">
          <template #icon><RefreshCw :size="12" /></template>
          刷新
        </NButton>
      </header>
      <div v-if="!reports.length" class="viral-card__hint">还没有记录</div>
      <ul v-else class="recent-list">
        <li v-for="item in reports" :key="item.id">
          <button
            class="recent-item"
            :class="{ 'is-active': current?.id === item.id }"
            @click="emit('select-report', item.id)"
          >
            <span class="recent-item__title">{{ item.title }}</span>
            <span class="recent-item__meta">
              {{ statusText(item.status) }}<template v-if="item.tier"> · {{ item.tier }}</template> ·
              {{ relativeTimeOrDash(item.created_at) }}
            </span>
          </button>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.viral-result {
  display: flex;
  flex-direction: column;
  gap: var(--s4);
  min-width: 0;
}

.viral-card {
  border: 1px solid var(--line);
  border-radius: 10px;
  background: var(--surface);
  padding: var(--s4);
}

.viral-card__title {
  font-family: var(--font-display);
  font-size: var(--text-lg);
}

.viral-card__hint {
  color: var(--muted);
  font-size: var(--text-xs);
  line-height: 1.6;
}

.viral-empty {
  padding: var(--s10) var(--s4);
  text-align: center;
}

.grow { flex: 1; min-width: 0; }

.viral-error {
  margin-top: var(--s2);
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--bad-soft);
  color: var(--bad);
  font-size: var(--text-xs);
  line-height: 1.5;
}

.viral-head {
  display: flex;
  gap: var(--s3);
  align-items: flex-start;
}

.viral-head__tags {
  display: flex;
  align-items: center;
  gap: var(--s2);
  margin-bottom: 6px;
}

.viral-head__title {
  font-family: var(--font-display);
  font-size: var(--text-xl);
  line-height: 1.35;
}

.viral-head__meta {
  margin-top: 4px;
  color: var(--muted);
  font-size: var(--text-xs);
}

.status-pill {
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--surface-3);
  color: var(--ink-2);
  font-size: var(--text-2xs);
}

.status-pill[data-status='DRAFT_READY'] { background: var(--ok-soft); color: var(--ok); }
.status-pill[data-status='FAILED'] { background: var(--bad-soft); color: var(--bad); }
.status-pill[data-status='QUEUED'],
.status-pill[data-status='ANALYZING'],
.status-pill[data-status='ANGLING'],
.status-pill[data-status='ANGLES_READY'],
.status-pill[data-status='GENERATING'] { background: var(--info-soft); color: var(--info); }

.tier-pill {
  padding: 2px 8px;
  border-radius: 6px;
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
  font-size: var(--text-2xs);
}

.viral-score {
  font-family: var(--font-mono);
  font-size: var(--text-md);
  color: var(--ink);
}

.viral-score small {
  color: var(--muted);
  font-size: var(--text-2xs);
}

.viral-progress {
  display: flex;
  align-items: center;
  gap: var(--s2);
  margin-top: var(--s3);
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--info-soft);
  color: var(--info);
  font-size: var(--text-xs);
}

.viral-progress__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--info);
  animation: viral-pulse 1s ease-in-out infinite;
}

@keyframes viral-pulse {
  50% { opacity: 0.3; }
}

.viral-thesis {
  margin: var(--s2) 0 var(--s3);
  font-size: var(--text-md);
  font-weight: 600;
  line-height: 1.6;
}

.gene-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--s2) var(--s4);
  margin: 0 0 var(--s3);
}

.gene-grid dt {
  color: var(--muted);
  font-size: var(--text-2xs);
}

.gene-grid dd {
  margin: 2px 0 0;
  font-size: var(--text-sm);
  line-height: 1.55;
}

.span2 { grid-column: span 2; }

.gene-structure {
  margin: 0 0 var(--s3);
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: var(--s2);
}

.gene-structure li { font-size: var(--text-sm); }

.gene-role {
  margin-left: var(--s2);
  color: var(--muted);
  font-size: var(--text-2xs);
}

.gene-structure p {
  margin: 2px 0 0;
  color: var(--ink-2);
  line-height: 1.55;
}

.gene-line {
  margin: 6px 0 0;
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--ink-2);
}

.gene-line--warn { color: var(--warn); }

.chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: var(--s2);
}

.chip {
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--ink-3);
  font-size: var(--text-2xs);
}

.chip[data-risk='HIGH'] { background: var(--bad-soft); color: var(--bad); }
.chip[data-risk='MEDIUM'] { background: var(--warn-soft); color: var(--warn); }
.chip[data-risk='LOW'] { background: var(--ok-soft); color: var(--ok); }

.angle-list {
  display: flex;
  flex-direction: column;
  gap: var(--s3);
  margin-top: var(--s3);
}

.angle {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: var(--s3);
  display: flex;
  flex-direction: column;
  gap: 4px;
  align-items: flex-start;
}

.angle.is-active { border-color: var(--accent-line); background: var(--surface-2); }

.angle__head {
  display: flex;
  align-items: center;
  gap: var(--s2);
  width: 100%;
}

.angle__head h4 {
  font-size: var(--text-md);
  flex: 1;
}

.rec-badge {
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--accent);
  color: var(--accent-ink);
  font-size: var(--text-2xs);
}

.angle__score {
  font-family: var(--font-mono);
  color: var(--ink-3);
  font-size: var(--text-sm);
}

.angle__angle { font-size: var(--text-sm); color: var(--ink); }

.angle__line {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--ink-2);
  line-height: 1.55;
}

.angle .n-button { margin-top: var(--s2); }

.viral-recent__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: var(--s2);
}

.recent-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.recent-item {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 2px;
  text-align: left;
  border: 1px solid transparent;
  border-radius: 6px;
  padding: 8px 10px;
  background: transparent;
  cursor: pointer;
}

.recent-item:hover { background: var(--surface-2); }
.recent-item.is-active { border-color: var(--accent-line); background: var(--accent-soft); }

.recent-item__title {
  font-size: var(--text-sm);
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.recent-item__meta { font-size: var(--text-2xs); color: var(--muted); }
</style>

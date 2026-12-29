<script setup lang="ts">
import { computed } from 'vue'
import type { ViralReport } from '@/api/viral'

const props = defineProps<{ current: ViralReport }>()

const transcript = computed(() => props.current.transcript)
const structure = computed(() => props.current.video_structure)

function fmtMs(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

function fmtSec(sec: number): string {
  return fmtMs(Math.round(sec * 1000))
}
</script>

<template>
  <div v-if="transcript || structure" class="viral-video">
    <div v-if="transcript" class="viral-card">
      <header class="vv-head">
        <h3 class="viral-card__title">视频字幕</h3>
        <span class="vv-meta">
          {{ fmtMs(transcript.duration_ms) }} · {{ transcript.segments.length }} 段
          <template v-if="transcript.language"> · {{ transcript.language }}</template>
        </span>
      </header>
      <ol class="vv-segs">
        <li v-for="(seg, index) in transcript.segments" :key="index" class="vv-seg">
          <span class="vv-time">{{ fmtMs(seg.start_ms) }}–{{ fmtMs(seg.end_ms) }}</span>
          <span class="vv-text">{{ seg.text }}</span>
        </li>
      </ol>
    </div>

    <div v-if="structure" class="viral-card">
      <header class="vv-head">
        <h3 class="viral-card__title">视频结构卡</h3>
      </header>
      <p class="viral-thesis">{{ structure.thesis }}</p>

      <dl class="gene-grid">
        <div>
          <dt>前 3 秒钩子</dt>
          <dd>{{ structure.hook.type }}</dd>
        </div>
        <div>
          <dt>首句</dt>
          <dd>“{{ structure.hook.first_sentence }}”</dd>
        </div>
        <div class="span2">
          <dt>为什么留得住人</dt>
          <dd>{{ structure.hook.why_it_works }}</dd>
        </div>
      </dl>

      <ol class="vv-beats">
        <li v-for="(beat, index) in structure.beats" :key="index" class="vv-beat">
          <div class="vv-beat__head">
            <span class="vv-time">{{ fmtSec(beat.start_s) }}–{{ fmtSec(beat.end_s) }}</span>
            <strong>{{ beat.role }}</strong>
          </div>
          <p>{{ beat.summary }}</p>
          <blockquote v-if="beat.quote">“{{ beat.quote }}”</blockquote>
        </li>
      </ol>

      <p class="gene-line"><b>节奏：</b>{{ structure.pacing_note }}</p>
      <div v-if="structure.emotion_arc.length" class="chip-row">
        <span v-for="item in structure.emotion_arc" :key="item" class="chip">{{ item }}</span>
      </div>
      <p class="gene-line"><b>留人手法：</b>{{ structure.retention_devices.join('；') }}</p>
      <p class="gene-line">
        <b>可迁移模板：</b>{{ structure.transferable_templates.join('；') }}
      </p>
      <p v-if="structure.cta" class="gene-line"><b>结尾引导：</b>{{ structure.cta }}</p>
      <p v-if="structure.risks.length" class="gene-line gene-line--warn">
        <b>风险：</b>{{ structure.risks.join('；') }}
      </p>
    </div>
  </div>
</template>

<style scoped>
.viral-video {
  display: flex;
  flex-direction: column;
  gap: var(--s4);
}

.viral-card {
  border: 1px solid var(--line);
  border-radius: var(--r-none);
  background: var(--surface);
  padding: var(--s4);
}

.viral-card__title {
  font-family: var(--font-display);
  font-size: var(--text-title-sm);
}

.vv-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--s2);
  margin-bottom: var(--s2);
}

.vv-meta {
  color: var(--muted);
  font-size: var(--text-label);
}

.vv-segs {
  list-style: none;
  margin: 0;
  padding: 0;
  max-height: 280px;
  overflow: auto;
  display: flex;
  flex-direction: column;
  gap: var(--s1-5);
}

.vv-seg {
  display: flex;
  gap: var(--s2);
  font-size: var(--text-body-sm);
  line-height: 1.55;
}

.vv-time {
  flex: none;
  font-family: var(--font-mono);
  font-size: var(--text-label);
  color: var(--muted);
  padding-top: var(--s-half);
  min-width: 78px;
}

.vv-text {
  color: var(--ink-2);
}

.viral-thesis {
  margin: var(--s2) 0 var(--s3);
  font-size: var(--text-lead);
  font-weight: var(--fw-semibold);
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
  font-size: var(--text-label);
}

.gene-grid dd {
  margin: var(--s-half) 0 0;
  font-size: var(--text-body-sm);
  line-height: 1.55;
}

.span2 { grid-column: span 2; }

.vv-beats {
  list-style: none;
  margin: 0 0 var(--s3);
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--s2);
}

.vv-beat {
  border-left: 2px solid var(--accent-line);
  padding-left: var(--s3);
}

.vv-beat__head {
  display: flex;
  align-items: center;
  gap: var(--s2);
  font-size: var(--text-body-sm);
}

.vv-beat p {
  margin: var(--s-half) 0 0;
  color: var(--ink-2);
  font-size: var(--text-body-sm);
  line-height: 1.55;
}

.vv-beat blockquote {
  margin: var(--s1) 0 0;
  color: var(--muted);
  font-size: var(--text-caption);
  line-height: 1.55;
}

.gene-line {
  margin: var(--s1-5) 0 0;
  font-size: var(--text-body-sm);
  line-height: 1.6;
  color: var(--ink-2);
}

.gene-line--warn { color: var(--warn); }

.chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: var(--s1-5);
  margin-top: var(--s2);
}

.chip {
  padding: 1px var(--s2);
  border-radius: var(--r-full);
  background: var(--surface-2);
  color: var(--ink-3);
  font-size: var(--text-label);
}
</style>

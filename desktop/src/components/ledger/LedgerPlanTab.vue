<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { computed, reactive, ref } from 'vue'

import { describeError } from '@/api/client'
import { queryKeys } from '@/api/queryKeys'
import {
  getLedgerCalendar,
  planTopicCard,
  type CalendarCard,
  type LedgerCalendar,
} from '@/api/topic-ledger'

const props = defineProps<{ workspaceId: string }>()

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
const STATUS_TEXT: Record<string, string> = {
  SUGGESTED: '待处理',
  SHORTLISTED: '已入选',
  SELECTED: '已选定',
  EXPIRED: '已过期',
}

function toISO(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function mondayOf(d: Date): Date {
  const copy = new Date(d.getFullYear(), d.getMonth(), d.getDate())
  copy.setDate(copy.getDate() - ((copy.getDay() + 6) % 7))
  return copy
}

function addDays(d: Date, n: number): Date {
  const copy = new Date(d.getFullYear(), d.getMonth(), d.getDate())
  copy.setDate(copy.getDate() + n)
  return copy
}

const weekStart = ref<Date>(mondayOf(new Date()))
const range = computed(() => ({
  start: toISO(weekStart.value),
  end: toISO(addDays(weekStart.value, 6)),
}))

function shiftWeek(delta: number) {
  weekStart.value = addDays(weekStart.value, delta * 7)
}
function goToday() {
  weekStart.value = mondayOf(new Date())
}

const queryClient = useQueryClient()
function invalidate() {
  void queryClient.invalidateQueries({ queryKey: queryKeys.ledger.all(props.workspaceId) })
}

const calendarQuery = useQuery({
  queryKey: computed(() =>
    queryKeys.ledger.calendar(props.workspaceId, range.value.start, range.value.end),
  ),
  queryFn: () => getLedgerCalendar(props.workspaceId, range.value.start, range.value.end),
  enabled: computed(() => !!props.workspaceId),
})
const calendar = computed<LedgerCalendar | null>(() => calendarQuery.data.value ?? null)

const busyId = ref('')
const actionError = ref('')
const draftDates = reactive<Record<string, string>>({})

async function applyPlan(card: CalendarCard, scheduledFor: string | null) {
  if (busyId.value) return
  busyId.value = card.id
  actionError.value = ''
  try {
    await planTopicCard(props.workspaceId, card.id, {
      series_id: card.series_id,
      scheduled_for: scheduledFor,
    })
    invalidate()
  } catch (error) {
    actionError.value = describeError(error)
  } finally {
    busyId.value = ''
  }
}

function scheduleBacklog(card: CalendarCard) {
  const day = draftDates[card.id]
  if (!day) {
    actionError.value = '先选一个日期，再排期'
    return
  }
  void applyPlan(card, day)
}
</script>

<template>
  <div>
    <div class="plan-bar">
      <div class="plan-nav">
        <button type="button" class="btn btn--text btn--sm" @click="shiftWeek(-1)">‹ 上一周</button>
        <button type="button" class="btn btn--text btn--sm" @click="goToday">本周</button>
        <button type="button" class="btn btn--text btn--sm" @click="shiftWeek(1)">下一周 ›</button>
      </div>
      <span class="plan-range">{{ range.start }} → {{ range.end }}</span>
    </div>

    <p v-if="actionError" class="inline-error">{{ actionError }}</p>

    <p v-if="calendarQuery.isLoading.value" class="lede">正在加载排期…</p>
    <div v-else class="week-grid" aria-label="本周排期">
      <div v-for="(day, index) in calendar?.days ?? []" :key="day.day" class="day-col">
        <div class="day-head">
          <span class="day-wd">{{ WEEKDAYS[index] }}</span>
          <span class="day-date">{{ day.day.slice(5) }}</span>
        </div>
        <div v-if="!day.cards.length" class="day-empty">—</div>
        <div v-for="card in day.cards" :key="card.id" class="plan-card">
          <div class="pc-title clamp-2">{{ card.title }}</div>
          <div class="pc-meta">
            <span v-if="card.series_name">{{ card.series_name }}</span>
            <span v-else class="pc-dim">未挂系列</span>
            <span class="pc-dim">{{ STATUS_TEXT[card.status] ?? card.status }}</span>
          </div>
          <button
            type="button"
            class="btn btn--text btn--sm"
            :disabled="busyId === card.id"
            @click="applyPlan(card, null)"
          >
            取消排期
          </button>
        </div>
      </div>
    </div>

    <section class="backlog">
      <h3 class="backlog-title">待排期（已入选 / 已选定，还没有日期）</h3>
      <p v-if="!calendar?.unscheduled.length" class="lede">没有待排期的卡。</p>
      <div v-for="card in calendar?.unscheduled ?? []" :key="card.id" class="backlog-row">
        <div class="row-main">
          <div class="entry-title clamp-2">{{ card.title }}</div>
          <div class="entry-sub clamp-2">{{ card.judgment }}</div>
          <div class="entry-meta">
            <span v-if="card.series_name">{{ card.series_name }}</span>
            <span v-else>未挂系列</span>
            <span> · {{ STATUS_TEXT[card.status] ?? card.status }}</span>
          </div>
        </div>
        <input v-model="draftDates[card.id]" type="date" class="input-line day-input" />
        <button
          type="button"
          class="btn btn--inline btn--sm"
          :disabled="busyId === card.id"
          @click="scheduleBacklog(card)"
        >
          排期
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.plan-bar { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); margin-bottom: var(--s3); }
.plan-nav { display: flex; gap: var(--s1); }
.plan-range { font-family: var(--font-mono); font-size: var(--text-caption); color: var(--ink-3); }
.inline-error { margin: 0 0 var(--s2-5); font-size: var(--text-body-sm); color: var(--claret); }
.lede { padding: var(--s3) 0; font-size: var(--text-body-sm); color: var(--ink-3); }
.week-grid { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: var(--s2); }
.day-col { min-height: 120px; padding: var(--s2); border: 1px solid var(--rule); background: var(--paper, transparent); }
.day-head { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: var(--s1-5); }
.day-wd { font-size: var(--text-caption); color: var(--ink-3); }
.day-date { font-family: var(--font-mono); font-size: var(--text-caption); color: var(--ink-4); }
.day-empty { font-size: var(--text-caption); color: var(--ink-4); }
.plan-card { padding: var(--s1-5) 0; border-top: 1px solid var(--rule); }
.plan-card:first-of-type { border-top: none; }
.pc-title { font-size: var(--text-body-sm); line-height: 1.4; color: var(--ink); }
.pc-meta { display: flex; flex-wrap: wrap; gap: var(--s1); margin-top: var(--s1); font-size: var(--text-caption); color: var(--ink-3); }
.pc-dim { color: var(--ink-4); }
.backlog { margin-top: var(--s5-5); padding-top: var(--s3-5); border-top: 1px solid var(--rule); }
.backlog-title { margin: 0 0 var(--s2); font-size: var(--text-body-sm); font-weight: var(--fw-medium); color: var(--ink-2); }
.backlog-row { display: grid; grid-template-columns: minmax(0, 1fr) 130px auto; align-items: center; gap: var(--s2-5); padding: var(--s2-5) 0; border-bottom: 1px solid var(--rule); }
.day-input { height: 32px; }
</style>

import type { EditorialRun } from '@/api/editorial'
import type { Topic } from '@/api/topics'

export type FlowStepKey = 'discover' | 'topic' | 'work' | 'done'

export const FLOW_STEPS: { key: FlowStepKey; no: string; label: string; hint: string }[] = [
  { key: 'discover', no: '01', label: '发现线索', hint: '外面在发生什么' },
  { key: 'topic', no: '02', label: '判断选题', hint: '这件事值不值得写' },
  { key: 'work', no: '03', label: '推进作品', hint: '研究、写作、评审' },
  { key: 'done', no: '04', label: '完成成稿', hint: '签字、归档、可引用' },
]

export const WORK_STAGES = [
  { key: 'research', label: '研究', hint: '检索材料、抽立场、建证据' },
  { key: 'draft', label: '写作', hint: '按简报写出第一版' },
  { key: 'review', label: '评审', hint: '门禁检查事实与引用' },
  { key: 'human', label: '终审', hint: '你看稿、签字或驳回' },
] as const

export type WorkStageKey = (typeof WORK_STAGES)[number]['key']


/** 一条 topic 是否已经完成“从线索变成选题”的最小证据。
 *
 * 旧 `topics/recommend` 会把未调研的外部事件直接插成 CANDIDATE：
 * 没有 seed_task_id、没有 brief、没有 thesis。这种行只是线索占位，
 * 不能出现在选题池，否则同一个事件会同时出现在“发现”和“选题”。
 */
export function isTopicCandidate(topic: Topic): boolean {
  const facts = topicFacts(topic)
  return Boolean(topic.seed_task_id || facts.stage || facts.thesis || facts.verdict)
}

export interface TopicFacts {
  stage: string | null
  thesis: string | null
  angle: string | null
  audience: string | null
  whyNow: string | null
  verdict: string | null
  stanceCount: number
  evidenceCount: number
}

export function topicFacts(topic: Topic | null | undefined): TopicFacts {
  const brief = (topic?.brief ?? {}) as Record<string, unknown>
  const opinion = (brief.opinion ?? {}) as Record<string, unknown>
  const stances = Array.isArray(brief.stances) ? brief.stances : []
  const evidence = Array.isArray(brief.evidence_refs) ? brief.evidence_refs : []
  const text = (value: unknown) => (typeof value === 'string' && value.trim() ? value.trim() : null)
  return {
    stage: text(brief.stage),
    thesis: text(brief.thesis),
    angle: text(brief.angle),
    audience: text(brief.audience),
    whyNow: text(brief.why_now),
    verdict: opinion.checked && text(opinion.verdict) ? text(opinion.verdict) : null,
    stanceCount: stances.length,
    evidenceCount: evidence.length,
  }
}

export function runActive(run: EditorialRun | null | undefined): boolean {
  return !!run && (run.status === 'RUNNING' || run.status === 'WAITING_HUMAN')
}

export function runDone(run: EditorialRun | null | undefined): boolean {
  return !!run && (run.status === 'PASSED' || run.stage === 'done')
}

export function stageIndex(run: EditorialRun | null | undefined): number {
  if (!run) return 0
  if (runDone(run)) return WORK_STAGES.length
  if (run.stage === 'human') return 3
  if (run.stage === 'review' || run.stage === 'revise') return 2
  if (run.stage === 'draft') return 1
  return 0
}

export type ChipTone = 'plain' | 'accent' | 'ok' | 'warn' | 'bad' | 'info'

export function topicDisplayStatus(topic: Topic, run?: EditorialRun | null): { label: string; tone: ChipTone; detail: string } {
  if (runDone(run)) return { label: '已完稿', tone: 'ok', detail: '终审已通过，成稿可查看' }
  if (run?.status === 'WAITING_HUMAN') return { label: '待终审', tone: 'warn', detail: '评审已通过，等你签字' }
  if (run?.status === 'FAILED') return { label: '需要处理', tone: 'bad', detail: run.reason }
  if (run?.status === 'CANCELLED') return { label: '已中断', tone: 'plain', detail: '作品已中断，可以重新开始' }
  if (run?.status === 'RUNNING') {
    const labels: Record<string, string> = {
      research: '调研中',
      draft: '写作中',
      review: '评审中',
      revise: '修订中',
      human: '待终审',
    }
    return { label: labels[run.stage] ?? run.stage_label, tone: 'info', detail: run.reason }
  }
  if (topic.status === 'SELECTED') return { label: '待开始创作', tone: 'accent', detail: '选题已定，还没有启动作品流程' }
  if (topic.status === 'USED') return { label: '已完稿', tone: 'ok', detail: '这篇已经产生成稿' }
  if (topic.status === 'REJECTED') return { label: '已放弃', tone: 'plain', detail: '已记录拒绝原因' }
  if (topic.status === 'EXPIRED') return { label: '已过期', tone: 'plain', detail: '线索时效已过' }

  const facts = topicFacts(topic)
  if (facts.verdict === 'GROUNDED' || facts.verdict === 'WEAK') {
    return { label: '可判断', tone: 'accent', detail: '调研与舆论检测已完成，可以做取舍' }
  }
  if (facts.stage) return { label: '调研完成', tone: 'info', detail: '材料已回来，等待做判断' }
  return { label: '待调研', tone: 'plain', detail: '现在还只是一条线索' }
}

export function nextActionLabel(topic: Topic, run?: EditorialRun | null): string {
  if (runDone(run)) return '查看成稿'
  if (run?.status === 'FAILED') return '处理失败'
  if (run?.status === 'CANCELLED') return '重新开始'
  if (runActive(run)) return '继续创作'
  if (topic.status === 'SELECTED') return '开始创作'
  if (topicFacts(topic).stage) return '判断这条'
  return '先做调研'
}

export function verdictLabel(verdict: string | null): string {
  if (verdict === 'GROUNDED') return '有据'
  if (verdict === 'WEAK') return '偏弱'
  if (verdict === 'UNGROUNDED') return '无据'
  return '未检测'
}

export function stageLabelForRun(run: EditorialRun): string {
  if (runDone(run)) return '完成'
  if (run.stage === 'revise') return '修订'
  return WORK_STAGES.find((item) => item.key === run.stage)?.label ?? run.stage_label
}

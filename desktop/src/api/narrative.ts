import { http } from './client'
import { ws } from './index'

/** 叙事决策层 v3：写作前定「怎么讲」——2–3 个 opening_type 互不相同的骨架。 */

export interface NarrativeSection {
  function: string
  purpose: string
}

export interface NarrativeSkeleton {
  id: string
  name: string
  opening_type: string
  sections: NarrativeSection[]
  perspective: string
  closing: string
  rationale?: string | null
}

export interface NarrativePlan {
  skeletons: NarrativeSkeleton[]
  chosen_id: string | null
  generated_at?: string | null
  source?: string
}

export function getTopicNarrative(workspaceId: string, topicId: string): Promise<NarrativePlan> {
  return http.get<NarrativePlan>(`${ws(workspaceId)}/topics/${topicId}/narrative`)
}

export function planTopicNarrative(workspaceId: string, topicId: string): Promise<NarrativePlan> {
  return http.post<NarrativePlan>(`${ws(workspaceId)}/topics/${topicId}/narrative/plan`, {})
}

export function chooseTopicNarrative(
  workspaceId: string,
  topicId: string,
  skeletonId: string,
): Promise<NarrativePlan> {
  return http.post<NarrativePlan>(`${ws(workspaceId)}/topics/${topicId}/narrative/choose`, {
    skeleton_id: skeletonId,
  })
}

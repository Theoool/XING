import { http } from './client'
import { withDemo, ws } from './index'

export type TopicKnowledgeRelation = 'SUPPORTS' | 'CONTRASTS' | 'CONTEXT' | 'SOURCE'
export type TopicKnowledgeState = 'PENDING' | 'CONFIRMED' | 'REJECTED'

export interface TopicKnowledge {
  topic_id: string
  item_id: string
  relation: TopicKnowledgeRelation
  weight: number
  state: TopicKnowledgeState
  note: string | null
  created_at: string
  item_title: string | null
  item_kind: string
  item_library: string
  quote: string | null
  source_grade: string | null
  source: string | null
}

const demoRows = new Map<string, TopicKnowledge[]>()

function demoKey(workspaceId: string, topicId: string) {
  return `${workspaceId}:${topicId}`
}

export async function listTopicKnowledge(
  workspaceId: string,
  topicId: string,
): Promise<TopicKnowledge[]> {
  return withDemo(
    () => http.get<TopicKnowledge[]>(`${ws(workspaceId)}/topics/${topicId}/knowledge`),
    () => demoRows.get(demoKey(workspaceId, topicId)) ?? [],
  )
}

export async function attachTopicKnowledge(
  workspaceId: string,
  topicId: string,
  payload: {
    item_id: string
    relation?: TopicKnowledgeRelation
    weight?: number
    note?: string | null
  },
): Promise<TopicKnowledge> {
  return withDemo(
    () => http.post<TopicKnowledge>(`${ws(workspaceId)}/topics/${topicId}/knowledge`, {
      relation: 'SUPPORTS',
      weight: 1,
      note: null,
      ...payload,
    }),
    () => {
      const row: TopicKnowledge = {
        topic_id: topicId,
        item_id: payload.item_id,
        relation: payload.relation ?? 'SUPPORTS',
        weight: payload.weight ?? 1,
        state: 'PENDING',
        note: payload.note ?? null,
        created_at: new Date().toISOString(),
        item_title: '演示知识条目',
        item_kind: 'OPINION',
        item_library: 'OPINION',
        quote: '这是一条用于演示的引用。',
        source_grade: 'SECONDARY',
        source: 'DEMO',
      }
      const key = demoKey(workspaceId, topicId)
      demoRows.set(key, [...(demoRows.get(key) ?? []), row])
      return row
    },
  )
}

export async function updateTopicKnowledge(
  workspaceId: string,
  topicId: string,
  itemId: string,
  payload: {
    relation?: TopicKnowledgeRelation
    state: TopicKnowledgeState
    note?: string | null
  },
): Promise<TopicKnowledge> {
  return withDemo(
    () => http.patch<TopicKnowledge>(
      `${ws(workspaceId)}/topics/${topicId}/knowledge/${itemId}`,
      payload,
    ),
    () => {
      const key = demoKey(workspaceId, topicId)
      const rows = [...(demoRows.get(key) ?? [])]
      const index = rows.findIndex((row) => row.item_id === itemId)
      if (index < 0) throw new Error('知识关系不存在')
      rows[index] = { ...rows[index], ...payload }
      demoRows.set(key, rows)
      return rows[index]
    },
  )
}

export async function unlinkTopicKnowledge(
  workspaceId: string,
  topicId: string,
  itemId: string,
  relation: TopicKnowledgeRelation = 'SUPPORTS',
): Promise<void> {
  await withDemo(
    () => http.delete(
      `${ws(workspaceId)}/topics/${topicId}/knowledge/${itemId}?relation=${relation}`,
    ),
    () => {
      const key = demoKey(workspaceId, topicId)
      demoRows.set(key, (demoRows.get(key) ?? []).filter((row) => row.item_id !== itemId))
    },
  )
}

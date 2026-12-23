import { http } from './client'
import { demoLeads } from './demo'
import { withDemo, ws } from './index'
import type { Lead } from './types'
import { demoTopics, type Topic } from './topics'
import { demoWorkList } from './work'

export interface TodayWork {
  id: string
  origin: 'TOPIC' | 'CONTENT'
  stage: string
  stage_label: string
  status: string
  topic_id: string | null
  content_id: string | null
  title: string
  progress: number
  next_label: string
  reason: string | null
  updated_at: string
}

export interface WorkspaceToday {
  generated_at: string
  works: TodayWork[]
  topics: Topic[]
  leads: Lead[]
}

function demoToday(): WorkspaceToday {
  return {
    generated_at: new Date().toISOString(),
    works: demoWorkList().map((item) => ({
      id: item.run.id,
      origin: item.run.origin,
      stage: item.run.stage,
      stage_label: item.run.stage_label,
      status: item.run.status,
      topic_id: item.run.topic_id,
      content_id: item.run.content_id,
      title: item.title,
      progress: item.progress,
      next_label: item.nextLabel,
      reason: item.run.reason || null,
      updated_at: item.run.updated_at,
    })),
    topics: demoTopics,
    leads: demoLeads.slice(0, 50),
  }
}

export async function fetchToday(workspaceId: string): Promise<WorkspaceToday> {
  return withDemo(
    () => http.get<WorkspaceToday>(`${ws(workspaceId)}/today`),
    demoToday,
  )
}

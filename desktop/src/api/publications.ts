import { http } from './client'
import { withDemo, ws } from './index'

export type AgeBucket = '1H' | '6H' | '24H' | '72H' | '7D' | '30D'

export interface Publication {
  id: string
  content_id: string
  production_id: string
  platform: string
  status: string
  publish_url: string | null
  external_post_id: string | null
  published_at: string | null
  created_at: string
}

export interface PerformanceSnapshot {
  id: string
  publication_id: string
  age_bucket: AgeBucket
  captured_at: string
  views: number
  likes: number
  comments: number
  shares: number
  saves: number
  followers_gained: number
  watch_time_ms: number
  completion_rate: number | null
  engagement_rate: number | null
}

export interface PublicationInput {
  platform: string
  publish_url?: string | null
  external_post_id?: string | null
  published_at?: string | null
}

export interface MetricsInput {
  age_bucket: AgeBucket
  views: number
  likes: number
  comments: number
  shares: number
  saves: number
  followers_gained: number
  watch_time_ms: number
  completion_rate?: number | null
  raw_metrics?: Record<string, unknown>
}

const demoPublications = new Map<string, Publication[]>()
const demoMetrics = new Map<string, PerformanceSnapshot[]>()

export async function listPublications(
  workspaceId: string,
  contentId: string,
): Promise<Publication[]> {
  return withDemo(
    () => http.get<Publication[]>(
      `${ws(workspaceId)}/contents/${contentId}/publications?limit=50`,
    ),
    () => demoPublications.get(contentId) ?? [],
  )
}

export async function registerPublication(
  workspaceId: string,
  contentId: string,
  payload: PublicationInput,
): Promise<Publication> {
  return withDemo(
    () => http.post<Publication>(`${ws(workspaceId)}/contents/${contentId}/publish`, payload),
    () => {
      const row: Publication = {
        id: `pub-${Date.now()}`,
        content_id: contentId,
        production_id: `prod-${Date.now()}`,
        platform: payload.platform,
        status: 'PUBLISHED',
        publish_url: payload.publish_url ?? null,
        external_post_id: payload.external_post_id ?? null,
        published_at: payload.published_at ?? new Date().toISOString(),
        created_at: new Date().toISOString(),
      }
      demoPublications.set(contentId, [row, ...(demoPublications.get(contentId) ?? [])])
      return row
    },
  )
}

export async function listPublicationMetrics(
  workspaceId: string,
  publicationId: string,
): Promise<PerformanceSnapshot[]> {
  return withDemo(
    () => http.get<PerformanceSnapshot[]>(
      `${ws(workspaceId)}/publications/${publicationId}/metrics`,
    ),
    () => demoMetrics.get(publicationId) ?? [],
  )
}

export async function recordPublicationMetrics(
  workspaceId: string,
  publicationId: string,
  payload: MetricsInput,
): Promise<PerformanceSnapshot> {
  return withDemo(
    () => http.post<PerformanceSnapshot>(
      `${ws(workspaceId)}/publications/${publicationId}/metrics`,
      payload,
    ),
    () => {
      const views = payload.views || 0
      const interactions =
        payload.likes + payload.comments + payload.shares + payload.saves
      const row: PerformanceSnapshot = {
        id: `snap-${Date.now()}`,
        publication_id: publicationId,
        age_bucket: payload.age_bucket,
        captured_at: new Date().toISOString(),
        views,
        likes: payload.likes,
        comments: payload.comments,
        shares: payload.shares,
        saves: payload.saves,
        followers_gained: payload.followers_gained,
        watch_time_ms: payload.watch_time_ms,
        completion_rate: payload.completion_rate ?? null,
        engagement_rate: views ? interactions / views : null,
      }
      const rows = (demoMetrics.get(publicationId) ?? []).filter(
        (item) => item.age_bucket !== payload.age_bucket,
      )
      demoMetrics.set(publicationId, [...rows, row])
      return row
    },
  )
}

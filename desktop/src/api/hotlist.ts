/** 热榜：公共数据，读接口不带 workspace；「调研」才写进当前 workspace。 */
import { http } from './client'

export interface HotlistPlatform {
  platform: string
  name: string
  category: string
  enabled: boolean
  item_count: number
  status: 'OK' | 'STALE' | 'ERROR' | 'PAUSED'
  updated_at: string | null
  last_error: string | null
}

export interface HotlistItem {
  id: string
  rank: number
  title: string
  url: string
  heat: number | null
  heat_text: string | null
  is_new: boolean
  prev_rank: number | null
  published_at: string | null
}

export interface HotlistBoard {
  platform: string
  name: string
  category: string
  updated_at: string | null
  items: HotlistItem[]
}

export interface HotlistResearch {
  event_id: string
  task_id: string
  created: boolean
}

export function fetchHotlistPlatforms(): Promise<HotlistPlatform[]> {
  return http.get<HotlistPlatform[]>('/hotlist/platforms')
}

export function fetchHotlistItems(platform: string, limit = 50): Promise<HotlistBoard> {
  const query = new URLSearchParams({ platform, limit: String(limit) })
  return http.get<HotlistBoard>(`/hotlist/items?${query.toString()}`)
}

export function researchHotlistItem(workspaceId: string, itemId: string): Promise<HotlistResearch> {
  return http.post<HotlistResearch>(
    `/workspaces/${workspaceId}/hotlist/${itemId}/research`,
  )
}

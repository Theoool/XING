import { http } from './client'
import { withDemo, ws } from './index'

export interface QualityMetric {
  key: string
  label: string
  value: number | null
  numerator: number | null
  denominator: number | null
  target: number | null
}

export interface QualityDaily {
  day: string
  wago: number
  active_creators: number
  adoption_rate: number | null
  export_users: number
  inserted_variants: number
}

export interface QualityStats {
  period_start: string
  period_end: string
  metrics: QualityMetric[]
  daily: QualityDaily[]
}

export interface CostBucket {
  key: string
  label: string
  calls: number
  input_tokens: number
  output_tokens: number
  total_tokens: number
  cost: number
}

export interface CostDaily {
  day: string
  calls: number
  total_tokens: number
  cost: number
}

export interface CostStats {
  period_start: string
  period_end: string
  currency: string
  calls: number
  input_tokens: number
  output_tokens: number
  total_tokens: number
  total_cost: number
  avg_cost_per_call: number
  by_day: CostDaily[]
  by_model: CostBucket[]
  by_purpose: CostBucket[]
  by_task_type: CostBucket[]
  by_agent: CostBucket[]
}

const now = new Date().toISOString()
const demoQuality: QualityStats = {
  period_start: now,
  period_end: now,
  metrics: [
    { key: 'draft_adoption', label: '初稿采纳率', value: 0.68, numerator: 17, denominator: 25, target: 0.7 },
    { key: 'citation_accuracy', label: '引用准确率', value: 0.86, numerator: 43, denominator: 50, target: 0.9 },
    { key: 'avg_rework', label: '平均返工', value: 1.6, numerator: null, denominator: null, target: 1.5 },
  ],
  daily: [],
}
const demoCost: CostStats = {
  period_start: now,
  period_end: now,
  currency: 'USD',
  calls: 128,
  input_tokens: 210000,
  output_tokens: 54000,
  total_tokens: 264000,
  total_cost: 3.42,
  avg_cost_per_call: 0.0267,
  by_day: [],
  by_model: [{ key: 'qwen3.7-flash', label: 'qwen3.7-flash', calls: 128, input_tokens: 210000, output_tokens: 54000, total_tokens: 264000, cost: 3.42 }],
  by_purpose: [{ key: 'generate', label: 'generate', calls: 128, input_tokens: 210000, output_tokens: 54000, total_tokens: 264000, cost: 3.42 }],
  by_task_type: [],
  by_agent: [],
}

export async function fetchQualityStats(workspaceId: string): Promise<QualityStats> {
  return withDemo(
    () => http.get<QualityStats>(`${ws(workspaceId)}/analytics/quality`),
    () => demoQuality,
  )
}

export async function fetchCostStats(workspaceId: string): Promise<CostStats> {
  return withDemo(
    () => http.get<CostStats>(`${ws(workspaceId)}/analytics/cost`),
    () => demoCost,
  )
}

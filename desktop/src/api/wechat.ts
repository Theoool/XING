import { downloadRequest, http } from './client'
import { withDemo, ws } from './index'

export interface WechatTemplate {
  id: string
  name: string
  tagline: string
  description: string
  tags: string[]
  accent: string
  paper: string
}

const fallbackTemplates: WechatTemplate[] = [
  {
    id: 'paper',
    name: '纸感编辑',
    tagline: '米白纸面 · 朱红判断线',
    description: 'XING 默认版式，适合深度分析与长文。',
    tags: ['深度长文', '品牌稿', '分析'],
    accent: '#bf4327',
    paper: '#f7f3ea',
  },
]

export async function listWechatTemplates(workspaceId: string): Promise<WechatTemplate[]> {
  return withDemo(
    () => http.get<WechatTemplate[]>(`${ws(workspaceId)}/wechat/templates`),
    () => fallbackTemplates,
  )
}

function query(params: {
  template: string
  withTitle: boolean
  withSummary: boolean
}): string {
  return new URLSearchParams({
    template: params.template,
    with_title: String(params.withTitle),
    with_summary: String(params.withSummary),
  }).toString()
}

export async function fetchWechatHtml(
  workspaceId: string,
  assetId: string,
  params: { template: string; withTitle: boolean; withSummary: boolean },
): Promise<string> {
  return http.text(
    `${ws(workspaceId)}/assets/${assetId}/export/wechat?${query(params)}`,
  )
}

export async function downloadWechatHtml(
  workspaceId: string,
  assetId: string,
  params: { template: string; withTitle: boolean; withSummary: boolean },
): Promise<{ blob: Blob; filename: string }> {
  return downloadRequest(
    `${ws(workspaceId)}/assets/${assetId}/export/wechat?${query(params)}`,
  )
}

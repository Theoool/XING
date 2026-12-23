import { ref } from 'vue'

/** 旁批检查器：全站「查看但不想离开列表」的统一落点。
 *  右侧 400px 浮纸，覆盖纸页不挤压列表；URL 写 ?item=<id>，可刷新可后退。 */

export type StatusCls = 'todo' | 'wait' | 'ok' | 'bad' | 'neutral'

export interface InspectorQuote {
  quote: string
  ref?: string | number
  src?: string
}

export interface InspectorLog {
  time: string
  text: string
}

export interface InspectorSection {
  label: string
  text?: string
  quotes?: InspectorQuote[]
  logs?: InspectorLog[]
}

export interface InspectorAction {
  label: string
  kbd?: string
  /** inline = 朱砂行内主操作；text = 次要文字操作 */
  kind?: 'inline' | 'text'
  run: () => void
}

export interface InspectorPayload {
  id: string
  kicker?: string
  title: string
  statusWord?: string
  statusCls?: StatusCls
  meta?: string
  sections?: InspectorSection[]
  actions?: InspectorAction[]
}

export const inspector = ref<InspectorPayload | null>(null)

export function openInspector(payload: InspectorPayload) {
  inspector.value = payload
}

export function closeInspector() {
  inspector.value = null
}

export function useInspector() {
  return { inspector, openInspector, closeInspector }
}

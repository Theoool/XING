/** 版本历史的共用形状。
 *
 * 战略与 IP 档案都存「不可变快照 + 指针」，前端只需要这三个字段就能画
 * 历史与差异。放在独立文件里而不是组件内：`<script setup>` 不允许 ES 导出，
 * 视图从 `.vue` 里 import 类型会很别扭。
 */
export interface HistoryVersion {
  id: string
  version_number: number
  change_summary: string | null
  created_at: string
  is_current: boolean
  snapshot: Record<string, unknown>
}

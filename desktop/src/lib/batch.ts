import type { Component } from 'vue'

/** 批量操作条上的单个动作。 */
export interface BatchActionItem {
  key: string
  label: string
  icon?: Component
  /** 危险动作（删除 / 中断）用 claret 文本，不放主按钮位。 */
  danger?: boolean
  disabled?: boolean
  busy?: boolean
}

export interface BatchRunResult {
  requested: number
  succeeded: number
  failed: number
}

/**
 * 逐项复用现有单条接口执行批量动作，最多同时跑 concurrency 个。
 *
 * 单条失败不打断整批（例如其中一条资产没有写权限），调用方只需要根据
 * succeeded / failed 给出准确的批注条文案。后端若后续提供真正的批量接口，
 * 只需要换掉调用方传入的 worker，不需要改这个调度逻辑。
 */
export async function runBatchItems<T>(
  items: readonly T[],
  worker: (item: T) => Promise<unknown>,
  concurrency = 4,
): Promise<BatchRunResult> {
  let cursor = 0
  let succeeded = 0
  let failed = 0
  const total = items.length
  const lanes = Math.max(1, Math.min(concurrency, total || 1))

  async function lane(): Promise<void> {
    while (cursor < total) {
      const item = items[cursor++]
      try {
        await worker(item)
        succeeded += 1
      } catch {
        failed += 1
      }
    }
  }

  await Promise.all(Array.from({ length: lanes }, () => lane()))
  return { requested: total, succeeded, failed }
}

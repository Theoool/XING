import { describe, expect, it } from 'vitest'

import { runBatchItems } from './batch'

describe('runBatchItems', () => {
  it('keeps going when one item fails and reports accurate counts', async () => {
    const seen: number[] = []
    const out = await runBatchItems([1, 2, 3, 4], async (item) => {
      seen.push(item)
      if (item === 2) throw new Error('boom')
    }, 2)

    expect(out).toEqual({ requested: 4, succeeded: 3, failed: 1 })
    expect(seen.sort()).toEqual([1, 2, 3, 4])
  })

  it('handles an empty batch without hanging', async () => {
    const out = await runBatchItems([], async () => undefined)
    expect(out).toEqual({ requested: 0, succeeded: 0, failed: 0 })
  })
})

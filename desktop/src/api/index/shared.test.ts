import { afterEach, describe, expect, it, vi } from 'vitest'

import { dataMode, isDemo, probeBackend, setDataMode, withDemo, ws } from './shared'

afterEach(() => {
  setDataMode('live')
  vi.unstubAllGlobals()
})

describe('API data mode', () => {
  it('only uses demo fallback when the user explicitly selected demo mode', async () => {
    setDataMode('live')
    await expect(
      withDemo(
        async () => 'live',
        () => 'demo',
      ),
    ).resolves.toBe('live')

    setDataMode('demo')
    expect(isDemo.value).toBe(true)
    expect(dataMode.value).toBe('demo')
    await expect(
      withDemo(
        async () => {
          throw new Error('network should not be called')
        },
        () => 'demo',
      ),
    ).resolves.toBe('demo')
  })

  it('probeBackend rejects HTML fallback and accepts JSON ping', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        status: 200,
        headers: new Headers({ 'content-type': 'text/html' }),
      }),
    )
    await expect(probeBackend()).resolves.toBe(false)

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        status: 200,
        headers: new Headers({ 'content-type': 'application/json' }),
      }),
    )
    await expect(probeBackend()).resolves.toBe(true)
  })

  it('builds tenant-scoped workspace paths', () => {
    expect(ws('abc')).toBe('/workspaces/abc')
  })
})

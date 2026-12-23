import { afterEach, describe, expect, it, vi } from 'vitest'

import { setDataMode } from './index/shared'
import { fetchToday, type WorkspaceToday } from './today'

afterEach(() => {
  setDataMode('live')
  vi.unstubAllGlobals()
})

describe('fetchToday', () => {
  it('uses a single aggregate request', async () => {
    const payload: WorkspaceToday = {
      generated_at: '2026-12-20T00:00:00Z',
      works: [],
      topics: [],
      leads: [],
    }
    const fetchMock = vi.fn().mockResolvedValue({
      status: 200,
      ok: true,
      headers: new Headers({ 'content-type': 'application/json' }),
      text: async () => JSON.stringify(payload),
    })
    vi.stubGlobal('fetch', fetchMock)
    setDataMode('live')

    await expect(fetchToday('ws-1')).resolves.toEqual(payload)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/workspaces/ws-1/today')
  })

  it('keeps the demo dashboard usable without a backend', async () => {
    setDataMode('demo')
    const payload = await fetchToday('ws-1')
    expect(payload.works.length).toBeGreaterThan(0)
    expect(payload.topics.length).toBeGreaterThan(0)
    expect(payload.leads.length).toBeGreaterThan(0)
  })
})

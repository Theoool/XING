import { afterEach, describe, expect, it, vi } from 'vitest'

import { setDataMode } from './index/shared'
import {
  createSeries,
  createTopicCard,
  getLedgerCalendar,
  getLedgerFeedback,
  getLedgerHealth,
  listLedgerQuestions,
  listSeries,
  listTopicCards,
  listTopicGaps,
  planTopicCard,
  promoteTopicCard,
  updateLedgerQuestion,
  updateSeries,
  updateTopicCard,
} from './topic-ledger'

function jsonResponse(payload: unknown) {
  return {
    status: 200,
    ok: true,
    headers: new Headers({ 'content-type': 'application/json' }),
    text: async () => JSON.stringify(payload),
  }
}

afterEach(() => {
  setDataMode('live')
  vi.unstubAllGlobals()
})

describe('topic-ledger api', () => {
  it('builds ledger URLs and query params', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([]))
    vi.stubGlobal('fetch', fetchMock)
    setDataMode('live')

    await listTopicCards('ws-1', { origin: 'DEMAND' })
    await listLedgerQuestions('ws-1', { owner: 'competitor', limit: 10 })
    await getLedgerHealth('ws-1')
    await listTopicGaps('ws-1', { min_frequency: 2 })

    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/workspaces/ws-1/topic-ledger/cards?origin=DEMAND')
    expect(fetchMock.mock.calls[1]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/topic-ledger/questions?owner=competitor&limit=10',
    )
    expect(fetchMock.mock.calls[2]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/topic-ledger/health?window_days=30',
    )
    expect(fetchMock.mock.calls[3]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/topic-ledger/gaps?min_frequency=2',
    )
  })

  it('builds series / plan / calendar / feedback calls', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: 'x' }))
    vi.stubGlobal('fetch', fetchMock)
    setDataMode('live')

    await listSeries('ws-1')
    await createSeries('ws-1', { name: '新手起号', cadence_per_week: 2 })
    await updateSeries('ws-1', 's-1', { status: 'PAUSED' })
    await planTopicCard('ws-1', 'c-1', { series_id: 's-1', scheduled_for: '2026-12-28' })
    await getLedgerCalendar('ws-1', '2026-12-21', '2026-12-27')
    await getLedgerFeedback('ws-1')

    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/workspaces/ws-1/topic-ledger/series')
    expect(fetchMock.mock.calls[1]?.[0]).toBe('/api/v1/workspaces/ws-1/topic-ledger/series')
    expect(fetchMock.mock.calls[1]?.[1]?.method).toBe('POST')
    expect(fetchMock.mock.calls[2]?.[0]).toBe('/api/v1/workspaces/ws-1/topic-ledger/series/s-1')
    expect(fetchMock.mock.calls[2]?.[1]?.method).toBe('PATCH')
    expect(fetchMock.mock.calls[3]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/topic-ledger/cards/c-1/plan',
    )
    expect(fetchMock.mock.calls[3]?.[1]?.method).toBe('PUT')
    expect(fetchMock.mock.calls[4]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/topic-ledger/calendar?start=2026-12-21&end=2026-12-27',
    )
    expect(fetchMock.mock.calls[5]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/topic-ledger/feedback?window_days=90',
    )
  })

  it('posts card create / transition / promote with the right methods', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse({ id: 'card-1' }))
    vi.stubGlobal('fetch', fetchMock)
    setDataMode('live')

    await createTopicCard('ws-1', { origin: 'DEMAND', title: '标题', judgment: '一句可被反驳的判断' })
    await updateTopicCard('ws-1', 'card-1', { status: 'SPIKED', reason: '不写' })
    await promoteTopicCard('ws-1', 'card-1')
    await updateLedgerQuestion('ws-1', 'q-1', { status: 'ANSWERED' })

    expect(fetchMock.mock.calls[0]?.[0]).toBe('/api/v1/workspaces/ws-1/topic-ledger/cards')
    expect(fetchMock.mock.calls[0]?.[1]?.method).toBe('POST')
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toMatchObject({ origin: 'DEMAND' })

    expect(fetchMock.mock.calls[1]?.[0]).toBe('/api/v1/workspaces/ws-1/topic-ledger/cards/card-1')
    expect(fetchMock.mock.calls[1]?.[1]?.method).toBe('PATCH')
    expect(JSON.parse(String(fetchMock.mock.calls[1]?.[1]?.body))).toEqual({
      status: 'SPIKED',
      reason: '不写',
    })

    expect(fetchMock.mock.calls[2]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/topic-ledger/cards/card-1/promote',
    )
    expect(fetchMock.mock.calls[2]?.[1]?.method).toBe('POST')

    expect(fetchMock.mock.calls[3]?.[0]).toBe('/api/v1/workspaces/ws-1/topic-ledger/questions/q-1')
    expect(fetchMock.mock.calls[3]?.[1]?.method).toBe('PATCH')
  })

  it('keeps demo data usable without a backend', async () => {
    setDataMode('demo')
    const cards = await listTopicCards('ws-1')
    const questions = await listLedgerQuestions('ws-1')
    const gaps = await listTopicGaps('ws-1')
    expect(cards.length).toBeGreaterThan(0)
    expect(questions.length).toBeGreaterThan(0)
    expect(gaps.items.length).toBeGreaterThan(0)
  })
})

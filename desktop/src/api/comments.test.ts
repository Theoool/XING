import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  extractCommentQuestions,
  listAuthorComments,
  syncAuthorComments,
} from './comments'
import { setDataMode } from './index/shared'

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

describe('comments api', () => {
  it('hits the author comment-sync endpoints', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse([]))
    vi.stubGlobal('fetch', fetchMock)
    setDataMode('live')

    await syncAuthorComments('ws-1', 'author-1', 3)
    await listAuthorComments('ws-1', 'author-1', { work_id: 'work-1', limit: 20 })
    await extractCommentQuestions('ws-1', 'author-1')

    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/authors/author-1/comments/sync?limit=3',
    )
    expect(fetchMock.mock.calls[0]?.[1]?.method).toBe('POST')

    expect(fetchMock.mock.calls[1]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/authors/author-1/comments?work_id=work-1&limit=20',
    )
    expect(fetchMock.mock.calls[1]?.[1]?.method ?? 'GET').toBe('GET')

    expect(fetchMock.mock.calls[2]?.[0]).toBe(
      '/api/v1/workspaces/ws-1/authors/author-1/comments/extract-questions',
    )
    expect(fetchMock.mock.calls[2]?.[1]?.method).toBe('POST')
  })

  it('keeps demo data usable without a backend', async () => {
    setDataMode('demo')
    const synced = await syncAuthorComments('ws-1', 'author-1')
    const comments = await listAuthorComments('ws-1', 'author-1')
    const result = await extractCommentQuestions('ws-1', 'author-1')
    expect(synced.collect_comments).toBe(true)
    expect(comments.length).toBeGreaterThan(0)
    expect(result.extracted).toBeGreaterThan(0)
  })
})

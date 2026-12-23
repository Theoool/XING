import { describe, expect, it } from 'vitest'

import { queryKeys } from './queryKeys'

describe('queryKeys', () => {
  it('scopes every workspace resource under one workspace prefix', () => {
    expect(queryKeys.today('ws-1')).toEqual(['workspace', 'ws-1', 'today'])
    expect(queryKeys.publishing.jobs('ws-1')).toEqual(['workspace', 'ws-1', 'publishing', 'jobs'])
    expect(queryKeys.insight.profile('ws-1')).toEqual(['workspace', 'ws-1', 'insight', 'profile'])
    expect(queryKeys.settings.members('ws-1')).toEqual(['workspace', 'ws-1', 'settings', 'members'])
  })

  it('keeps workspace caches isolated and allows prefix invalidation', () => {
    expect(queryKeys.publishing.all('ws-1')).not.toEqual(queryKeys.publishing.all('ws-2'))
    expect(queryKeys.publishing.all('ws-1').every((part, index) => queryKeys.publishing.jobs('ws-1')[index] === part)).toBe(true)
    expect(queryKeys.topics.all('ws-1')).toEqual(['workspace', 'ws-1', 'topics'])
  })
})

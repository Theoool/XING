import { describe, expect, it } from 'vitest'

import * as api from '..'

describe('API facade', () => {
  it('keeps domain endpoints reachable from @/api after module split', () => {
    const expected = [
      'fetchMe',
      'listAssets',
      'fetchLeads',
      'fetchSessions',
      'fetchTasks',
      'importUrl',
      'presignKnowledge',
      'listMembers',
      'listRecipes',
    ]
    for (const name of expected) {
      expect(typeof (api as Record<string, unknown>)[name], name).toBe('function')
    }
  })
})

/**
 * Vue Query 的 key 工厂。
 *
 * 所有页面通过同一个前缀结构读写缓存：`['workspace', wsId, domain, …]`。
 * 失效时既能精确清一个资源，也能一眼看出哪些页面会共享同一份服务端状态。
 */

export const queryKeys = {
  workspace: (workspaceId: string) => ['workspace', workspaceId] as const,
  today: (workspaceId: string) => ['workspace', workspaceId, 'today'] as const,

  works: {
    all: (workspaceId: string) => ['workspace', workspaceId, 'works'] as const,
    list: (workspaceId: string) => ['workspace', workspaceId, 'works', 'list'] as const,
    detail: (workspaceId: string, workId: string) =>
      ['workspace', workspaceId, 'works', 'detail', workId] as const,
  },

  topics: {
    all: (workspaceId: string) => ['workspace', workspaceId, 'topics'] as const,
    list: (workspaceId: string, status = 'all', limit = 100) =>
      ['workspace', workspaceId, 'topics', 'list', status, limit] as const,
    detail: (workspaceId: string, topicId: string) =>
      ['workspace', workspaceId, 'topics', 'detail', topicId] as const,
    board: (workspaceId: string) =>
      ['workspace', workspaceId, 'topics', 'board'] as const,
    readiness: (workspaceId: string, topicId: string) =>
      ['workspace', workspaceId, 'topics', 'readiness', topicId] as const,
    decision: (workspaceId: string, topicId: string) =>
      ['workspace', workspaceId, 'topics', 'decision', topicId] as const,
  },

  ledger: {
    all: (workspaceId: string) => ['workspace', workspaceId, 'ledger'] as const,
    cards: (workspaceId: string, origin = 'ALL') =>
      ['workspace', workspaceId, 'ledger', 'cards', origin] as const,
    questions: (workspaceId: string, owner = 'ALL') =>
      ['workspace', workspaceId, 'ledger', 'questions', owner] as const,
    health: (workspaceId: string) => ['workspace', workspaceId, 'ledger', 'health'] as const,
    gaps: (workspaceId: string, minFrequency = 1) =>
      ['workspace', workspaceId, 'ledger', 'gaps', minFrequency] as const,
    series: (workspaceId: string) => ['workspace', workspaceId, 'ledger', 'series'] as const,
    calendar: (workspaceId: string, start = '', end = '') =>
      ['workspace', workspaceId, 'ledger', 'calendar', start, end] as const,
    feedback: (workspaceId: string, windowDays = 90) =>
      ['workspace', workspaceId, 'ledger', 'feedback', windowDays] as const,
  },

  leads: {
    all: (workspaceId: string) => ['workspace', workspaceId, 'leads'] as const,
    list: (workspaceId: string, kind = 'hot', limit = 50, hours?: number) =>
      ['workspace', workspaceId, 'leads', 'list', kind, limit, hours ?? 'default'] as const,
  },

  publishing: {
    all: (workspaceId: string) => ['workspace', workspaceId, 'publishing'] as const,
    devices: (workspaceId: string) =>
      ['workspace', workspaceId, 'publishing', 'devices'] as const,
    accounts: (workspaceId: string) =>
      ['workspace', workspaceId, 'publishing', 'accounts'] as const,
    jobs: (workspaceId: string) => ['workspace', workspaceId, 'publishing', 'jobs'] as const,
    assets: (workspaceId: string) => ['workspace', workspaceId, 'publishing', 'assets'] as const,
    details: (workspaceId: string, jobIds: string[]) =>
      ['workspace', workspaceId, 'publishing', 'details', jobIds] as const,
    job: (workspaceId: string, jobId: string) =>
      ['workspace', workspaceId, 'publishing', 'job', jobId] as const,
    collections: (workspaceId: string, jobId: string) =>
      ['workspace', workspaceId, 'publishing', 'collections', jobId] as const,
  },

  insight: {
    all: (workspaceId: string) => ['workspace', workspaceId, 'insight'] as const,
    hot: (workspaceId: string, limit = 20) =>
      ['workspace', workspaceId, 'insight', 'hot', limit] as const,
    profile: (workspaceId: string) =>
      ['workspace', workspaceId, 'insight', 'profile'] as const,
    pillars: (workspaceId: string, profileId: string) =>
      ['workspace', workspaceId, 'insight', 'pillars', profileId] as const,
    versions: (workspaceId: string, profileId: string) =>
      ['workspace', workspaceId, 'insight', 'versions', profileId] as const,
    opinionMap: (workspaceId: string) =>
      ['workspace', workspaceId, 'insight', 'opinion-map'] as const,
    opinionAnalysis: (workspaceId: string) =>
      ['workspace', workspaceId, 'insight', 'opinion-analysis'] as const,
    style: (workspaceId: string) =>
      ['workspace', workspaceId, 'insight', 'style-profile'] as const,
  },

  settings: {
    all: (workspaceId: string) => ['workspace', workspaceId, 'settings'] as const,
    tasks: (workspaceId: string) =>
      ['workspace', workspaceId, 'settings', 'tasks'] as const,
    queue: (workspaceId: string) =>
      ['workspace', workspaceId, 'settings', 'queue'] as const,
    members: (workspaceId: string) =>
      ['workspace', workspaceId, 'settings', 'members'] as const,
    invites: (workspaceId: string) =>
      ['workspace', workspaceId, 'settings', 'invites'] as const,
    archivedWorkspaces: () => ['settings', 'archived-workspaces'] as const,
    registry: (workspaceId: string) =>
      ['workspace', workspaceId, 'settings', 'registry'] as const,
    sessions: () => ['settings', 'auth-sessions'] as const,
    trail: (workspaceId: string, taskId: string) =>
      ['workspace', workspaceId, 'settings', 'trail', taskId] as const,
  },

  models: {
    all: (workspaceId: string) => ['workspace', workspaceId, 'models'] as const,
    presets: () => ['models', 'presets'] as const,
    userConnections: () => ['models', 'connections', 'user'] as const,
    workspaceConnections: (workspaceId: string) =>
      ['workspace', workspaceId, 'models', 'connections'] as const,
    settings: (workspaceId: string) =>
      ['workspace', workspaceId, 'models', 'settings'] as const,
  },

  voice: {
    all: (workspaceId: string) => ['workspace', workspaceId, 'voice'] as const,
    detail: (workspaceId: string) =>
      ['workspace', workspaceId, 'voice', 'detail', 'BODY', 'GENERAL'] as const,
    preview: (workspaceId: string) =>
      ['workspace', workspaceId, 'voice', 'preview', 'BODY', 'GENERAL'] as const,
    feedback: (workspaceId: string) =>
      ['workspace', workspaceId, 'voice', 'feedback', 'PENDING', 20] as const,
  },
} as const

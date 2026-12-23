import { describe, expect, it } from 'vitest'

import { KEEP_ALIVE_VIEWS, viewCacheKey, viewName } from './viewCache'

describe('viewCache', () => {
  it('读取 SFC 组件名：显式 name 优先，其次 <script setup> 的 __name', () => {
    expect(viewName({ name: 'Explicit', __name: 'Inferred' })).toBe('Explicit')
    expect(viewName({ __name: 'LibraryView' })).toBe('LibraryView')
    expect(viewName({ __asyncResolved: { __name: 'DiscoverView' } })).toBe('DiscoverView')
    // RouterView 的 slot 给的是 VNode，不是组件定义本身
    expect(viewName({ __v_isVNode: true, type: { __name: 'LibraryView' } })).toBe('LibraryView')
    expect(viewName(null)).toBe('UnknownView')
    expect(viewName(undefined)).toBe('UnknownView')
  })

  it('缓存键由视图名与工作区组成：换工作区等于新实例', () => {
    const view = { __name: 'DiscoverView' }
    expect(viewCacheKey(view, 'ws-1')).toBe('DiscoverView:ws-1')
    expect(viewCacheKey(view, 'ws-2')).toBe('DiscoverView:ws-2')
    expect(viewCacheKey(view, 'ws-1')).not.toBe(viewCacheKey(view, 'ws-2'))
    // 无工作区时也要有稳定的键，避免 key 变 undefined 触发意外重挂载
    expect(viewCacheKey(view, null)).toBe('DiscoverView:no-workspace')
  })

  it('只缓存列表型主视图，实时/编辑类页面不进缓存名单', () => {
    expect(KEEP_ALIVE_VIEWS).toContain('HomeView')
    expect(KEEP_ALIVE_VIEWS).toContain('LibraryView')
    expect(KEEP_ALIVE_VIEWS).not.toContain('PublishingView')
    expect(KEEP_ALIVE_VIEWS).not.toContain('SettingsView')
    expect(KEEP_ALIVE_VIEWS).not.toContain('ReaderView')
  })
})

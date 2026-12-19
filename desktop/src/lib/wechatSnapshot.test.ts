import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { IllustrationList } from '@/api/illustrations'

const illustrationsApi = vi.hoisted(() => ({ fetchIllustrations: vi.fn() }))
vi.mock('@/api/illustrations', () => illustrationsApi)

const cardApi = vi.hoisted(() => ({
  renderCardDataUrl: vi.fn(async () => 'data:image/png;base64,Q0FSRA=='),
}))
vi.mock('./cardRenderer', () => cardApi)

import { splitArticleSegments } from './articleMarkdown'
import { loadArticleVisualConfig, saveArticleVisualConfig } from './contentStudio'
import { buildWechatSnapshot, currentWechatThemeId } from './wechatSnapshot'

function media(url: string, caption: string) {
  return {
    id: `media-${caption}`,
    provider: 'library',
    source_type: 'LIBRARY',
    source_domain: null,
    source_page_url: null,
    author: null,
    license_type: 'owned',
    license_url: null,
    attribution_text: '',
    caption,
    alt_text: caption,
    tags: [],
    width: 1200,
    height: 800,
    ai_generated: false,
    created_at: '2026-12-18T00:00:00Z',
    url,
    thumb_url: url,
  }
}

function illustrationList(): IllustrationList {
  return {
    content_id: 'content-1',
    version_number: 2,
    version_id: 'version-1',
    plan_id: 'plan-1',
    slots: [
      {
        id: 'slot-cover',
        content_id: 'content-1',
        content_version_id: 'version-1',
        slot_key: 'cover',
        role: 'COVER',
        anchor_segment_index: null,
        anchor_segment_hash: null,
        anchor_text: null,
        purpose: '',
        search_brief: '',
        visual_brief: '',
        search_queries: [],
        source_preference: '',
        style_key: '',
        aspect_ratio: '16:9',
        status: 'SELECTED',
        selected_candidate_id: 'candidate-cover',
        candidates: [
          {
            id: 'candidate-cover',
            media_asset_id: 'media-cover',
            source_type: 'LIBRARY',
            score: 1,
            reason: '',
            rank: 1,
            status: 'SELECTED',
            vision_score: null,
            vision_reason: null,
            media: media('data:image/png;base64,Q09WRVI=', '封面图'),
          },
        ],
      },
      {
        id: 'slot-inline',
        content_id: 'content-1',
        content_version_id: 'version-1',
        slot_key: 'inline-1',
        role: 'INLINE',
        anchor_segment_index: 1,
        anchor_segment_hash: null,
        anchor_text: null,
        purpose: '',
        search_brief: '',
        visual_brief: '',
        search_queries: [],
        source_preference: '',
        style_key: '',
        aspect_ratio: '16:9',
        status: 'SELECTED',
        selected_candidate_id: 'candidate-inline',
        candidates: [
          {
            id: 'candidate-inline',
            media_asset_id: 'media-inline',
            source_type: 'WEB',
            score: 1,
            reason: '',
            rank: 1,
            status: 'SELECTED',
            vision_score: null,
            vision_reason: null,
            media: media('data:image/png;base64,SU5MSU5F', '段落配图'),
          },
        ],
      },
    ],
  } as IllustrationList
}

describe('buildWechatSnapshot', () => {
  beforeEach(() => {
    localStorage.clear()
    illustrationsApi.fetchIllustrations.mockReset().mockResolvedValue(illustrationList())
    cardApi.renderCardDataUrl.mockClear()
  })

  it('builds a WeChat-ready snapshot with styles, cover, inline and visual-card images', async () => {
    const result = await buildWechatSnapshot({
      workspaceId: 'ws-1',
      contentId: 'content-1',
      versionNumber: 2,
      title: '一篇成稿',
      summary: '这是导语。',
      body: '## 第一节\n\n第一段有 **加粗** 与 `代码`。\n\n第二段正文。',
    })

    expect(result.themeId).toBe('default')
    expect(result.illustrationCount).toBe(2)
    expect(result.visualCount).toBe(2)
    expect(result.imageCount).toBe(4)
    expect(result.html).toContain('<h2')
    expect(result.html).toContain('<strong')
    expect(result.html).toContain('<code')
    expect(result.html).toContain('data-xing-visual="cover"')
    expect(result.html).toContain('data-xing-visual="illustration"')
    expect(result.html).toContain('data:image/png;base64,Q09WRVI=')
    expect(result.html).toContain('data:image/png;base64,SU5MSU5F')
    expect(result.html).toContain('data:image/png;base64,Q0FSRA==')
    expect(cardApi.renderCardDataUrl).toHaveBeenCalledTimes(2)

    const doc = new DOMParser().parseFromString(result.html, 'text/html')
    const root = doc.body.querySelector('section')!
    const children = Array.from(root.children) as HTMLElement[]
    expect(children[0]!.getAttribute('data-xing-visual')).toBe('cover')
    expect(children[1]!.textContent).toContain('这是导语。')
    expect(children[2]!.tagName).toBe('H2')
    const firstParagraphIndex = children.findIndex((el) => el.textContent?.includes('第一段有'))
    expect(firstParagraphIndex).toBeGreaterThan(0)
    expect(children[firstParagraphIndex + 1]!.getAttribute('data-xing-visual')).toBe('illustration')
  })


  it('keeps illustration anchors aligned with backend segments across block types', async () => {
    const body = [
      '## 标题',
      '',
      '第一段',
      '',
      '- 列表一',
      '- 列表二',
      '',
      '> 引用',
      '',
      '```ts',
      'const a = 1',
      '```',
      '',
      '| 指标 | 数值 |',
      '| --- | --- |',
      '| 阅读 | 100 |',
      '',
      '---',
    ].join('\n')
    const source = { title: '复杂成稿', summary: '', body, versionNumber: 2 }
    const config = loadArticleVisualConfig('ws-1', 'content-complex', 2, source, splitArticleSegments(body))
    saveArticleVisualConfig('ws-1', 'content-complex', 2, {
      ...config,
      cards: config.cards.map((card) => ({ ...card, enabled: false })),
    })
    const base = illustrationList()
    illustrationsApi.fetchIllustrations.mockResolvedValue({
      ...base,
      slots: [
        {
          ...base.slots[1]!,
          anchor_segment_index: 4,
        },
      ],
    })

    const result = await buildWechatSnapshot({
      workspaceId: 'ws-1',
      contentId: 'content-complex',
      versionNumber: 2,
      title: '复杂成稿',
      body,
    })

    expect(result.visualCount).toBe(0)
    expect(result.illustrationCount).toBe(1)
    const doc = new DOMParser().parseFromString(result.html, 'text/html')
    const root = doc.body.querySelector('section')!
    const children = Array.from(root.children) as HTMLElement[]
    const codeIndex = children.findIndex((el) => Boolean(el.querySelector('code')))
    expect(codeIndex).toBeGreaterThan(0)
    expect(children[codeIndex + 1]!.getAttribute('data-xing-visual')).toBe('illustration')
  })

  it('drops a leading H1 duplicate while keeping later illustration anchors aligned', async () => {
    const body = '# 一篇成稿\n\n第一段。\n\n第二段。'
    const source = { title: '一篇成稿', summary: '', body, versionNumber: 2 }
    const config = loadArticleVisualConfig('ws-1', 'content-title', 2, source, splitArticleSegments(body))
    saveArticleVisualConfig('ws-1', 'content-title', 2, {
      ...config,
      cards: config.cards.map((card) => ({ ...card, enabled: false })),
    })
    const base = illustrationList()
    illustrationsApi.fetchIllustrations.mockResolvedValue({
      ...base,
      slots: [{ ...base.slots[1]!, anchor_segment_index: 2 }],
    })

    const result = await buildWechatSnapshot({
      workspaceId: 'ws-1',
      contentId: 'content-title',
      versionNumber: 2,
      title: '一篇成稿',
      body,
    })

    const doc = new DOMParser().parseFromString(result.html, 'text/html')
    const root = doc.body.querySelector('section')!
    expect(root.querySelector('h2')).toBeNull()
    const children = Array.from(root.children) as HTMLElement[]
    const secondParagraph = children.findIndex((el) => el.textContent?.includes('第二段'))
    expect(secondParagraph).toBeGreaterThan(-1)
    expect(children[secondParagraph + 1]!.getAttribute('data-xing-visual')).toBe('illustration')
  })

  it('falls back to a safe theme id when local storage has no saved theme', () => {
    localStorage.setItem('xing:wechat-theme', 'not-a-theme')
    expect(currentWechatThemeId()).toBe('default')
  })

  it('still returns formatting HTML when illustration loading fails', async () => {
    illustrationsApi.fetchIllustrations.mockRejectedValue(new Error('offline'))
    const result = await buildWechatSnapshot({
      workspaceId: 'ws-1',
      contentId: 'content-1',
      versionNumber: 2,
      title: '一篇成稿',
      body: '## 第一节\n\n正文段落。',
    })
    expect(result.illustrationCount).toBe(0)
    expect(result.visualCount).toBe(2)
    expect(result.html).toContain('<h2')
  })
})

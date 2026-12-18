import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { IllustrationList, IllustrationSlot } from '@/api/illustrations'

const illustrationsApi = vi.hoisted(() => ({ fetchIllustrations: vi.fn() }))
vi.mock('@/api/illustrations', () => illustrationsApi)

import ArticleReader from './ArticleReader.vue'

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

function slot(overrides: Partial<IllustrationSlot>): IllustrationSlot {
  return {
    id: 'slot-1',
    content_id: 'content-1',
    content_version_id: 'version-1',
    slot_key: 'slot-key',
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
    selected_candidate_id: null,
    candidates: [],
    ...overrides,
  }
}

const body = '## 第一节\n\n第一段有 **加粗** 和 [链接](https://example.com)。\n\n第二段正文。'

function illustrationList(): IllustrationList {
  return {
    content_id: 'content-1',
    version_number: 2,
    version_id: 'version-1',
    plan_id: 'plan-1',
    slots: [
      slot({
        id: 'slot-cover',
        role: 'COVER',
        anchor_segment_index: null,
        selected_candidate_id: 'candidate-cover',
        candidates: [
          {
            id: 'candidate-cover',
            media_asset_id: 'media-cover',
            source_type: 'LIBRARY',
            score: 0.9,
            reason: '',
            rank: 1,
            status: 'SELECTED',
            vision_score: null,
            vision_reason: null,
            media: media('https://example.com/cover.jpg', '封面图'),
          },
        ],
      }),
      slot({
        id: 'slot-inline',
        anchor_segment_index: 1,
        selected_candidate_id: 'candidate-inline',
        candidates: [
          {
            id: 'candidate-inline',
            media_asset_id: 'media-inline',
            source_type: 'WEB',
            score: 0.8,
            reason: '',
            rank: 1,
            status: 'SELECTED',
            vision_score: null,
            vision_reason: null,
            media: media('https://example.com/inline.jpg', '段落配图'),
          },
        ],
      }),
    ],
  }
}

describe('ArticleReader', () => {
  beforeEach(() => {
    localStorage.clear()
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
    illustrationsApi.fetchIllustrations.mockReset().mockResolvedValue(illustrationList())
  })

  it('renders typeset markdown and anchored illustrations instead of raw markdown text', async () => {
    const wrapper = mount(ArticleReader, {
      props: {
        workspaceId: 'ws-1',
        contentId: 'content-1',
        versionNumber: 2,
        title: '一篇成稿',
        body,
        showMeta: true,
        density: 'compact',
      },
    })
    await flushPromises()

    expect(wrapper.find('h2').text()).toBe('第一节')
    expect(wrapper.find('strong').text()).toBe('加粗')
    expect(wrapper.find('a').attributes('href')).toBe('https://example.com')
    expect(wrapper.text()).not.toContain('**加粗**')
    expect(wrapper.text()).toContain('第一段有')

    const sources = wrapper.findAll('img').map((img) => img.attributes('src'))
    expect(sources).toContain('https://example.com/cover.jpg')
    expect(sources).toContain('https://example.com/inline.jpg')
    expect(wrapper.findAll('.article-reader__figure')).toHaveLength(1)
    expect(illustrationsApi.fetchIllustrations).toHaveBeenCalledWith('ws-1', 'content-1', 2)
  })

  it('falls back to anchor_text when the segment index is unavailable', async () => {
    illustrationsApi.fetchIllustrations.mockResolvedValue({
      ...illustrationList(),
      slots: [
        slot({
          id: 'slot-by-text',
          anchor_segment_index: null,
          anchor_text: '第二段正文',
          selected_candidate_id: 'candidate-inline',
          candidates: [
            {
              id: 'candidate-inline',
              media_asset_id: 'media-inline',
              source_type: 'WEB',
              score: 0.8,
              reason: '',
              rank: 1,
              status: 'SELECTED',
              vision_score: null,
              vision_reason: null,
              media: media('https://example.com/fallback.jpg', '兜底配图'),
            },
          ],
        }),
      ],
    })

    const wrapper = mount(ArticleReader, {
      props: {
        workspaceId: 'ws-1',
        contentId: 'content-1',
        versionNumber: 2,
        title: '一篇成稿',
        body,
      },
    })
    await flushPromises()

    const sources = wrapper.findAll('img').map((img) => img.attributes('src'))
    expect(sources).toContain('https://example.com/fallback.jpg')
  })

  it('can drop a leading H1 that duplicates the page title', async () => {
    const wrapper = mount(ArticleReader, {
      props: {
        workspaceId: 'ws-1',
        contentId: 'content-1',
        versionNumber: 2,
        title: '一篇成稿',
        body: '# 一篇成稿\n\n## 小节\n\n正文段落。',
        dropLeadingTitle: true,
      },
    })
    await flushPromises()

    const headings = wrapper.findAll('.md-heading').map((node) => node.text())
    expect(headings).toEqual(['小节'])
  })

  it('still renders the article when illustration loading fails', async () => {
    illustrationsApi.fetchIllustrations.mockRejectedValue(new Error('offline'))
    const wrapper = mount(ArticleReader, {
      props: {
        workspaceId: 'ws-1',
        contentId: 'content-1',
        versionNumber: 2,
        title: '一篇成稿',
        body,
      },
    })
    await flushPromises()

    expect(wrapper.find('h2').text()).toBe('第一节')
    expect(wrapper.findAll('img')).toHaveLength(0)
  })
})

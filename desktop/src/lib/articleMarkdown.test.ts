import { describe, expect, it } from 'vitest'

import {
  articleStats,
  parseArticle,
  parseMarkdownBlocks,
  safeHref,
  safeImageSrc,
  splitArticleSegments,
} from './articleMarkdown'

describe('splitArticleSegments', () => {
  it('matches the backend rule: blank lines split blocks, fenced code stays whole', () => {
    const markdown = [
      '## 小标题',
      '',
      '第一段。',
      '',
      '```ts',
      'const a = 1',
      '',
      'const b = 2',
      '```',
      '',
      '> 一段引用',
      '',
      '- 列表一',
      '- 列表二',
      '',
      '| 指标 | 数值 |',
      '| --- | --- |',
      '| 阅读 | 10 |',
      '',
      '---',
    ].join('\n')

    const segments = splitArticleSegments(markdown)
    expect(segments.map((segment) => segment.kind)).toEqual([
      'heading',
      'paragraph',
      'code',
      'quote',
      'list',
      'table',
      'rule',
    ])
    expect(segments.map((segment) => segment.index)).toEqual([0, 1, 2, 3, 4, 5, 6])
    expect(segments[2].text).toContain('const b = 2')
  })

  it('reuses backend-provided segments so illustration anchors stay aligned', () => {
    const parsed = parseArticle('ignored fallback body', [
      { index: 0, kind: 'heading', text: '## 标题', hash: 'h0' },
      { index: 1, kind: 'paragraph', text: '正文 **重点**', hash: 'h1' },
    ])
    expect(parsed).toHaveLength(2)
    expect(parsed[0].blocks[0].type).toBe('heading')
    expect(parsed[1].blocks[0].type).toBe('paragraph')
  })
})

describe('parseMarkdownBlocks', () => {
  it('renders semantic markdown as structured blocks and inline nodes', () => {
    const blocks = parseMarkdownBlocks(
      '第一段 **加粗** 和 *斜体*、`code`、[官网](https://example.com/a) 与 ![图](https://example.com/p.png "标题")。',
    )
    expect(blocks).toHaveLength(1)
    const paragraph = blocks[0]
    if (paragraph.type !== 'paragraph') throw new Error('expected paragraph')
    expect(paragraph.inlines).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ type: 'strong' }),
        expect.objectContaining({ type: 'em' }),
        expect.objectContaining({ type: 'code', text: 'code' }),
        expect.objectContaining({ type: 'link', href: 'https://example.com/a' }),
        expect.objectContaining({
          type: 'image',
          src: 'https://example.com/p.png',
          alt: '图',
          title: '标题',
        }),
      ]),
    )
  })

  it('treats a standalone markdown image as a figure block', () => {
    const blocks = parseMarkdownBlocks('![说明](https://example.com/a.png)')
    expect(blocks).toEqual([
      { type: 'image', src: 'https://example.com/a.png', alt: '说明', title: '' },
    ])
  })

  it('parses lists, blockquotes, tables, code and rules', () => {
    const blocks = parseMarkdownBlocks(
      [
        '> 引用 **重点**',
        '',
        '- 一',
        '- 二',
        '',
        '| 指标 | 数值 |',
        '| :--- | ---: |',
        '| 阅读 | 100 |',
        '',
        '```ts',
        'const x = 1',
        '```',
        '',
        '---',
      ].join('\n'),
    )
    expect(blocks.map((block) => block.type)).toEqual([
      'blockquote',
      'list',
      'table',
      'code',
      'rule',
    ])
    const list = blocks[1]
    if (list.type !== 'list') throw new Error('expected list')
    expect(list.items).toHaveLength(2)
    const table = blocks[2]
    if (table.type !== 'table') throw new Error('expected table')
    expect(table.header).toHaveLength(2)
    expect(table.rows[0]).toHaveLength(2)
    expect(table.align).toEqual(['left', 'right'])
  })

  it('drops unsafe links and image sources', () => {
    expect(safeHref('https://example.com')).toBe('https://example.com')
    expect(safeHref('javascript:alert(1)')).toBeNull()
    expect(safeHref('data:text/html,<script>')).toBeNull()
    expect(safeImageSrc('https://example.com/a.png')).toBe('https://example.com/a.png')
    expect(safeImageSrc('data:image/png;base64,AAAA')).not.toBeNull()
    expect(safeImageSrc('javascript:alert(1)')).toBeNull()

    const blocks = parseMarkdownBlocks(
      '[点我](javascript:alert(1)) ![坏图](javascript:alert(1))',
    )
    if (blocks[0]?.type !== 'paragraph') throw new Error('expected paragraph')
    expect(JSON.stringify(blocks[0])).not.toContain('javascript:')
    expect(JSON.stringify(blocks[0])).toContain('点我')
    expect(JSON.stringify(blocks[0])).toContain('坏图')
  })

  it('computes reading stats from visible text', () => {
    const stats = articleStats('# 标题\n\n第一段正文')
    expect(stats.chars).toBe(7)
    expect(stats.minutes).toBe(1)
  })
})

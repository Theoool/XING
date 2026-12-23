import { describe, expect, it } from 'vitest'

import { BLOCK_TYPE, blockToText, mergeBlocks, parseBlock, parseBlocks, toSpec } from './uiBlocks'

const sources = {
  id: 'sources_a1',
  kind: 'sources',
  v: 1,
  title: '2 条依据',
  props: {
    items: [
      { type: 'task', id: 't1', n: 1, title: 'write_content' },
      { type: 'content_chunk', id: 'c1', n: 2, title: '标题', snippet: '一段摘要' },
    ],
    truncated: false,
  },
}

const approval = {
  id: 'approval_card_r1',
  kind: 'approval_card',
  v: 1,
  title: '等待你确认',
  props: {
    run_id: 'r1',
    question: '以下写操作需要你确认后才会执行',
    calls: [{ tool: 'task.create', args: { task_type: 'plan_content' }, summary: 'task_type=plan_content' }],
    state: 'pending',
  },
}

describe('uiBlocks.parseBlock', () => {
  it('接受白名单 kind，保留字段并归一化可选值', () => {
    const block = parseBlock(sources)
    expect(block).not.toBeNull()
    expect(block?.kind).toBe('sources')
    if (block?.kind !== 'sources') throw new Error('expected sources block')
    expect(block.props.items[0]).toMatchObject({ type: 'task', id: 't1', n: 1 })
    expect(block.props.items).toHaveLength(2)
    expect(parseBlock(approval)?.kind).toBe('approval_card')
  })

  it('未知 kind / 缺字段 / 版本不对 / 非对象一律丢弃', () => {
    expect(parseBlock({ id: 'b1', kind: 'iframe', v: 1, props: {} })).toBeNull()
    expect(parseBlock({ ...sources, v: 2 })).toBeNull()
    expect(parseBlock({ id: 'b1', kind: 'sources', v: 1, props: { items: [] } })).toBeNull()
    expect(parseBlock({ id: 'b1', kind: 'asset_list', v: 1, props: { items: [{ id: 'x' }] } })).toBeNull()
    expect(parseBlock({ ...approval, props: { ...approval.props, calls: [] } })).toBeNull()
    expect(parseBlock(null)).toBeNull()
    expect(parseBlock('x')).toBeNull()
  })

  it('字符串里的标签只会当作文本（渲染走插值），并截断超长文本', () => {
    const block = parseBlock({
      ...sources,
      title: '<script>alert(1)</script>',
      props: {
        items: [{ type: 'task', id: 't1', n: 1, title: 'x'.repeat(1000) }],
      },
    })
    expect(block?.title).toBe('<script>alert(1)</script>')
    if (block?.kind !== 'sources') throw new Error('expected sources block')
    expect(block.props.items[0].title?.length).toBe(400)
  })

  it('approval_card 的 state 只认三种值', () => {
    const block = parseBlock({ ...approval, props: { ...approval.props, state: 'weird' } })
    expect(block?.kind === 'approval_card' && block.props.state).toBe('pending')
  })
})

describe('uiBlocks.parseBlocks / mergeBlocks', () => {
  it('同 id 覆盖、新 id 追加，并且一条消息最多 6 块', () => {
    const first = parseBlocks([sources, approval])
    expect(first.map((b) => b.id)).toEqual(['sources_a1', 'approval_card_r1'])
    const decided = { ...approval, props: { ...approval.props, state: 'approved' } }
    const merged = mergeBlocks(first, [parseBlock(decided)!])
    expect(merged).toHaveLength(2)
    expect(merged[1].kind === 'approval_card' && merged[1].props.state).toBe('approved')

    const many = Array.from({ length: 8 }, (_, i) => ({ ...sources, id: `s_${i}` }))
    expect(parseBlocks(many)).toHaveLength(6)
    expect(parseBlocks('not-array')).toEqual([])
    expect(parseBlocks([sources, null, { nope: true }])).toHaveLength(1)
  })
})

describe('uiBlocks.toSpec', () => {
  it('一条消息一棵 spec 树：BlockStack 为根，块是叶子', () => {
    const spec = toSpec(parseBlocks([sources, approval]))
    expect(spec).not.toBeNull()
    expect(spec!.root).toBe('blocks')
    const root = spec!.elements.blocks
    expect(root.type).toBe('BlockStack')
    expect(root.children).toEqual(['sources_a1', 'approval_card_r1'])
    expect(spec!.elements.sources_a1.type).toBe(BLOCK_TYPE.sources)
    expect(spec!.elements.sources_a1.props).toMatchObject({ title: '2 条依据', truncated: false })
    expect(spec!.elements.approval_card_r1.type).toBe('ApprovalCard')
    expect(spec!.elements.approval_card_r1.children).toEqual([])
  })

  it('没有块就没有 spec；块 id 撞上根 key 时自动改名', () => {
    expect(toSpec([])).toBeNull()
    const spec = toSpec(parseBlocks([{ ...sources, id: 'blocks' }]))
    expect(spec!.elements.blocks.type).toBe('BlockStack')
    expect(spec!.elements.blocks.children).toEqual(['blocks_'])
    expect(spec!.elements.blocks_.type).toBe('Sources')
  })
})

describe('uiBlocks.blockToText', () => {
  it('块能退化成纯文本（复制 / 导出 / 渲染失败兜底）', () => {
    expect(blockToText(parseBlock(sources)!)).toContain('[1] write_content')
    expect(blockToText(parseBlock(approval)!)).toContain('task.create (task_type=plan_content)')
    expect(blockToText(parseBlock(approval)!)).toContain('状态：pending')
  })
})

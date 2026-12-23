import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'

import type { AgentBlock } from '@/lib/uiBlocks'

import BlockList from './BlockList.vue'

const sources: AgentBlock = {
  id: 'sources_a1',
  kind: 'sources',
  v: 1,
  title: '1 条依据',
  props: { items: [{ type: 'task', id: 't1', n: 1, title: 'write_content' }], truncated: false },
}

const assets: AgentBlock = {
  id: 'asset_list_a1',
  kind: 'asset_list',
  v: 1,
  title: '命中 1 篇内容',
  props: {
    items: [{ id: 'c1', title: '标题 A', snippet: '摘要', kind: 'CONTENT', score: 0.9 }],
    total: 1,
    truncated: false,
  },
}

const approval: AgentBlock = {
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

describe('BlockList（@json-render/vue 渲染）', () => {
  it('经 catalog + Renderer 渲染出块内容', () => {
    const wrapper = mount(BlockList, { props: { blocks: [sources, assets] } })
    expect(wrapper.text()).toContain('SOURCES')
    expect(wrapper.text()).toContain('write_content')
    expect(wrapper.text()).toContain('ASSETS')
    expect(wrapper.text()).toContain('标题 A')
    expect(wrapper.findAll('button.ab-hit')).toHaveLength(1)
  })

  it('点资产行走 route（内容 → /library/:id）', async () => {
    const onRoute = vi.fn()
    const wrapper = mount(BlockList, { props: { blocks: [assets], onRoute } })
    await wrapper.find('button.ab-hit').trigger('click')
    expect(onRoute).toHaveBeenCalledWith('/library/c1')
  })

  it('审批卡：批准 → onResume(runId, true)；已裁决的卡不再出按钮', async () => {
    const onResume = vi.fn().mockResolvedValue(undefined)
    const wrapper = mount(BlockList, { props: { blocks: [approval], onResume } })
    const buttons = wrapper.findAll('.ab-actions button')
    expect(buttons.map((b) => b.text())).toEqual(['批准', '拒绝'])
    await buttons[0].trigger('click')
    expect(onResume).toHaveBeenCalledWith('r1', true)

    const decided = { ...approval, props: { ...approval.props, state: 'approved' as const } }
    const done = mount(BlockList, { props: { blocks: [decided] } })
    expect(done.findAll('.ab-actions')).toHaveLength(0)
    expect(done.text()).toContain('已批准')
  })
})

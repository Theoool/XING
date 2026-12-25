import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import BatchActionBar from './BatchActionBar.vue'

describe('BatchActionBar', () => {
  it('renders nothing without a selection', () => {
    const wrapper = mount(BatchActionBar, {
      props: { selectedCount: 0, visibleCount: 4, allSelected: false, actions: [] },
    })
    expect(wrapper.find('.batch-action-bar').exists()).toBe(false)
  })

  it('shows selected count, toggles all and emits the clicked action', async () => {
    const wrapper = mount(BatchActionBar, {
      props: {
        selectedCount: 2,
        visibleCount: 5,
        allSelected: false,
        unit: '项资产',
        actions: [
          { key: 'ARCHIVE', label: '归档' },
          { key: 'TRASH', label: '移入回收站', danger: true },
        ],
      },
    })

    expect(wrapper.text()).toContain('已选 2 项资产')
    expect(wrapper.text()).toContain('全选当前 5 项资产')

    const buttons = wrapper.findAll('.batch-action-bar__act')
    expect(buttons).toHaveLength(2)
    await buttons[1]!.trigger('click')
    expect(wrapper.emitted('action')?.[0]).toEqual(['TRASH'])

    await wrapper.find('.batch-action-bar__select').trigger('click')
    expect(wrapper.emitted('toggle-all')).toHaveLength(1)

    await wrapper.setProps({ allSelected: true })
    expect(wrapper.find('.batch-action-bar__select').text()).toBe('取消全选')

    await wrapper.find('.batch-action-bar__clear').trigger('click')
    expect(wrapper.emitted('clear')).toHaveLength(1)
  })

  it('disables all actions when the list is read-only', async () => {
    const wrapper = mount(BatchActionBar, {
      props: {
        selectedCount: 1,
        visibleCount: 1,
        allSelected: true,
        disabled: true,
        actions: [{ key: 'DELETE', label: '删除', danger: true }],
      },
    })
    const action = wrapper.find('.batch-action-bar__act')
    expect(action.attributes('disabled')).toBeDefined()
    await action.trigger('click')
    expect(wrapper.emitted('action')).toBeUndefined()
  })
})

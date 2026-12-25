import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import BatchCheckBox from './BatchCheckBox.vue'

describe('BatchCheckBox', () => {
  it('exposes mixed state for partial selection and emits toggle', async () => {
    const wrapper = mount(BatchCheckBox, {
      props: { checked: false, indeterminate: true, label: '全选当前资产' },
    })
    expect(wrapper.attributes('role')).toBe('checkbox')
    expect(wrapper.attributes('aria-checked')).toBe('mixed')
    await wrapper.trigger('click')
    expect(wrapper.emitted('toggle')).toHaveLength(1)
  })

  it('does not toggle when disabled', async () => {
    const wrapper = mount(BatchCheckBox, {
      props: { checked: false, disabled: true, label: '选择资产' },
    })
    await wrapper.trigger('click')
    expect(wrapper.emitted('toggle')).toBeUndefined()
  })
})

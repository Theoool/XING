import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import StatusChip from './StatusChip.vue'

describe('StatusChip', () => {
  it('renders a custom label while keeping the semantic tone', () => {
    const wrapper = mount(StatusChip, { props: { status: 'READY', label: '可发布' } })
    expect(wrapper.text()).toContain('可发布')
    // v3.1：状态 = 6px 墨点 + 状态词，不再使用描边 pill
    expect(wrapper.classes()).toEqual(expect.arrayContaining(['sm', 'sm--ok']))
    expect(wrapper.find('i').exists()).toBe(true)
  })

  it('falls back to a neutral state mark when the status is unknown', () => {
    const wrapper = mount(StatusChip, { props: { status: 'SOMETHING_NEW' } })
    expect(wrapper.classes()).toContain('sm--neutral')
    expect(wrapper.text()).toContain('SOMETHING_NEW')
  })
})

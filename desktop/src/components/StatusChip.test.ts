import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import StatusChip from './StatusChip.vue'

describe('StatusChip', () => {
  it('renders a custom label while keeping the semantic tone', () => {
    const wrapper = mount(StatusChip, { props: { status: 'READY', label: '可发布' } })
    expect(wrapper.text()).toContain('可发布')
    expect(wrapper.classes()).toContain('chip')
  })
})

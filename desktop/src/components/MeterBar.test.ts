import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import MeterBar from './MeterBar.vue'

describe('MeterBar', () => {
  it('clamps values to the 0-100% visual range', async () => {
    const wrapper = mount(MeterBar, { props: { value: 140 } })
    expect(wrapper.find('.meter__fill').attributes('style')).toContain('width: 100%')
    await wrapper.setProps({ value: -10 })
    expect(wrapper.find('.meter__fill').attributes('style')).toContain('width: 0%')
  })
})

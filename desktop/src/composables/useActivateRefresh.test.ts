import { mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { KeepAlive, defineComponent, h, nextTick, ref } from 'vue'

import { useActivateRefresh } from './useActivateRefresh'

const Child = defineComponent({
  name: 'Child',
  props: { onRefresh: { type: Function, required: true } },
  setup(props) {
    useActivateRefresh(() => props.onRefresh())
    return () => null
  },
})

function makeHost(onRefresh: () => void) {
  return defineComponent({
    setup() {
      const show = ref(true)
      return { show }
    },
    render() {
      return h(KeepAlive, null, {
        default: () => (this.show ? h(Child, { onRefresh }) : null),
      })
    },
  })
}

describe('useActivateRefresh', () => {
  it('首次挂载不重复刷新，重新激活后刷新一次', async () => {
    const onRefresh = vi.fn()
    const wrapper = mount(makeHost(onRefresh))
    const vm = wrapper.vm as unknown as { show: boolean }
    await nextTick()
    expect(onRefresh).not.toHaveBeenCalled()

    // 切到别的页面（KeepAlive 缓存组件），再切回来
    vm.show = false
    await nextTick()
    expect(onRefresh).not.toHaveBeenCalled()

    vm.show = true
    await nextTick()
    expect(onRefresh).toHaveBeenCalledTimes(1)

    // 再离开再回来，每次激活各刷新一次
    vm.show = false
    await nextTick()
    vm.show = true
    await nextTick()
    expect(onRefresh).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })
})

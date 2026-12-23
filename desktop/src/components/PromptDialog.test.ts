import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it } from 'vitest'

import PromptDialog from './PromptDialog.vue'

describe('PromptDialog', () => {
  it('prefills the default value and emits confirm with the edited text', async () => {
    const wrapper = mount(PromptDialog, {
      props: { open: true, title: '重写这一段', defaultValue: '更具体', confirmText: '开始重写' },
      attachTo: document.body,
    })
    await nextTick()
    await nextTick()

    const input = document.body.querySelector('.modal input') as HTMLInputElement
    expect(input.value).toBe('更具体')
    input.value = '更具体，保留引用'
    input.dispatchEvent(new Event('input'))
    await nextTick()

    ;(document.body.querySelector('.modal-foot .btn--primary') as HTMLButtonElement).click()
    expect(wrapper.emitted('confirm')?.[0]).toEqual(['更具体，保留引用'])
    wrapper.unmount()
  })

  it('closes on Escape without emitting confirm', async () => {
    const wrapper = mount(PromptDialog, {
      props: { open: true, title: '驳回', multiline: true },
      attachTo: document.body,
    })
    await nextTick()
    await nextTick()

    expect(document.body.querySelector('.modal textarea')).not.toBeNull()
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toBeTruthy()
    expect(wrapper.emitted('confirm')).toBeFalsy()
    wrapper.unmount()
  })
})

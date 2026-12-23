import { defineComponent, h, type PropType } from 'vue'

/** Naive UI 的最小替身：只覆盖桌面端还在用到的几种控件。
 *  v3.1 要求业务视图只用 Base* + token —— 把 `from 'naive-ui'` 换成
 *  `from '@/components/ui/naive-shim'` 即可让旧模板落到 Signal Print 的按钮、
 *  输入、标签与弹窗上，不必逐个文件重写模板。 */

const btnClass = (p: Record<string, unknown>) => {
  const cls: string[] = ['btn']
  if (p.type === 'primary') cls.push('btn--primary')
  else if (p.type === 'error') cls.push('btn--danger-solid')
  else if (p.type === 'warning') cls.push('btn--danger')
  else if (p.secondary) cls.push('btn--secondary')
  else if (p.tertiary || p.quaternary || p.ghost || p.text) cls.push('btn--text')
  if (p.size === 'small' || p.size === 'tiny') cls.push('btn--sm')
  if (p.block) cls.push('btn--block')
  return cls
}

export const NButton = defineComponent({
  name: 'NButton',
  props: {
    type: String,
    secondary: Boolean,
    tertiary: Boolean,
    quaternary: Boolean,
    ghost: Boolean,
    text: Boolean,
    dashed: Boolean,
    size: String,
    loading: Boolean,
    disabled: Boolean,
    block: Boolean,
    circle: Boolean,
    strong: Boolean,
    focusable: Boolean,
  },
  emits: ['click'],
  setup(props, { slots, emit }) {
    return () =>
      h(
        'button',
        {
          type: 'button',
          class: [...btnClass(props), props.loading ? 'is-loading' : ''],
          disabled: props.disabled || props.loading,
          onClick: (e: MouseEvent) => emit('click', e),
        },
        [slots.icon ? h('span', { class: 'btn__ico' }, slots.icon()) : null, slots.default?.()],
      )
  },
})

export const NTag = defineComponent({
  name: 'NTag',
  props: { type: String, size: String, round: Boolean, bordered: Boolean, strong: Boolean },
  setup(props, { slots }) {
    return () =>
      h(
        'span',
        {
          class: [
            'chip',
            props.type === 'success' ? 'chip--ok' : '',
            props.type === 'warning' ? 'chip--warn' : '',
            props.type === 'error' ? 'chip--bad' : '',
            props.type === 'info' ? 'chip--info' : '',
          ],
        },
        slots.default?.(),
      )
  },
})

export const NEmpty = defineComponent({
  name: 'NEmpty',
  props: { description: String },
  setup(props, { slots }) {
    return () =>
      h('div', { class: 'empty' }, [
        slots.icon ? h('div', { class: 'empty__icon' }, slots.icon()) : null,
        h('div', { class: 'empty__title' }, props.description ?? '还没有内容'),
        slots.default?.(),
        slots.extra ? h('div', { style: 'margin-top:10px' }, slots.extra()) : null,
      ])
  },
})

export const NSkeleton = defineComponent({
  name: 'NSkeleton',
  props: { text: Boolean, round: Boolean, animated: Boolean, height: String, width: String },
  setup(props) {
    return () =>
      h('div', {
        class: 'skeleton',
        style: { height: props.height ?? '16px', width: props.width ?? '100%' },
      })
  },
})

export const NProgress = defineComponent({
  name: 'NProgress',
  props: { type: String, percentage: { type: Number, default: 0 }, height: { type: [Number, String], default: 2 }, color: String, showIndicator: Boolean, processing: Boolean },
  setup(props) {
    return () =>
      h('div', { class: 'meter', style: { height: '2px' } }, [
        h('div', {
          class: 'meter__fill',
          style: { width: `${Math.max(0, Math.min(100, props.percentage))}%`, background: props.color ?? 'var(--ink)' },
        }),
      ])
  },
})

export const NSpin = defineComponent({
  name: 'NSpin',
  props: { size: String },
  setup(_props, { slots }) {
    return () => (slots.default ? slots.default() : h('span', { class: 'mono' }, '载入中…'))
  },
})

export const NInput = defineComponent({
  name: 'NInput',
  props: {
    value: { type: [String, Number], default: '' },
    type: { type: String, default: 'text' },
    placeholder: String,
    size: String,
    rows: { type: [Number, String], default: 3 },
    autosize: [Boolean, Object],
    disabled: Boolean,
    readonly: Boolean,
    clearable: Boolean,
    maxlength: [Number, String],
    showCount: Boolean,
  },
  emits: ['update:value', 'keyup', 'keydown', 'blur', 'focus'],
  setup(props, { emit, attrs }) {
    return () => {
      const common = {
        class: props.type === 'textarea' ? 'textarea' : 'input',
        value: props.value ?? '',
        placeholder: props.placeholder,
        disabled: props.disabled,
        readonly: props.readonly,
        onInput: (e: Event) => emit('update:value', (e.target as HTMLInputElement).value),
        onKeyup: (e: KeyboardEvent) => emit('keyup', e),
        onKeydown: (e: KeyboardEvent) => emit('keydown', e),
        onBlur: (e: FocusEvent) => emit('blur', e),
        onFocus: (e: FocusEvent) => emit('focus', e),
        ...attrs,
      }
      if (props.type === 'password' || props.type === 'email' || props.type === 'number' || props.type === 'text') {
        return h('input', { ...common, type: props.type, style: 'width:100%' })
      }
      return h('textarea', { ...common, rows: props.rows, style: 'width:100%' })
    }
  },
})

export const NInputNumber = defineComponent({
  name: 'NInputNumber',
  props: { value: [Number, String], placeholder: String, size: String, min: Number, max: Number, disabled: Boolean },
  emits: ['update:value'],
  setup(props, { emit }) {
    return () =>
      h('input', {
        class: 'input',
        type: 'number',
        value: props.value ?? '',
        placeholder: props.placeholder,
        min: props.min,
        max: props.max,
        disabled: props.disabled,
        onInput: (e: Event) => {
          const raw = (e.target as HTMLInputElement).value
          emit('update:value', raw === '' ? null : Number(raw))
        },
      })
  },
})

export const NSelect = defineComponent({
  name: 'NSelect',
  props: {
    value: [String, Number],
    options: { type: Array as PropType<Array<{ label?: string; value?: string | number; [k: string]: unknown }>>, default: () => [] },
    placeholder: String,
    size: String,
    disabled: Boolean,
    clearable: Boolean,
  },
  emits: ['update:value'],
  setup(props, { emit }) {
    return () =>
      h(
        'select',
        {
          class: 'select',
          disabled: props.disabled,
          value: props.value ?? '',
          onChange: (e: Event) => emit('update:value', (e.target as HTMLSelectElement).value),
        },
        [
          props.placeholder ? h('option', { value: '', disabled: true }, props.placeholder) : null,
          ...props.options.map((o) => h('option', { value: o.value ?? '', selected: o.value === props.value }, o.label ?? String(o.value ?? ''))),
        ],
      )
  },
})

export const NModal = defineComponent({
  name: 'NModal',
  props: { show: Boolean, title: String, preset: String, maskClosable: { type: Boolean, default: true } },
  emits: ['update:show'],
  setup(props, { slots, emit, attrs }) {
    return () => {
      if (!props.show) return null
      const rawStyle = typeof attrs.style === 'string' ? attrs.style : ''
      const m = /width:\s*(\d+)px/.exec(rawStyle)
      const width = m ? Number(m[1]) : 560
      return h('div', { class: 'modal-scrim', onMousedown: (e: MouseEvent) => { if (e.target === e.currentTarget) emit('update:show', false) } }, [
        h('div', { class: 'modal', style: { width: `min(${width}px, calc(100vw - 48px))` }, role: 'dialog', 'aria-modal': 'true' }, [
          h('div', { class: 'modal-head' }, [
            h('div', { class: 'mh' }, [h('h2', { class: 'modal-title' }, props.title ?? '')]),
            h('button', { class: 'icon-btn', 'aria-label': '关闭', onClick: () => emit('update:show', false) }, '×'),
          ]),
          h('div', { class: 'modal-body' }, slots.default?.()),
          slots.footer ? h('div', { class: 'modal-foot' }, slots.footer()) : null,
        ]),
      ])
    }
  },
})

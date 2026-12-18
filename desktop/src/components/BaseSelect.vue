<script setup lang="ts">
import { ChevronDown } from 'lucide-vue-next'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'

/** 自绘下拉框。
 *
 * 原生 <select> 的展开列表由系统绘制，Windows 下是一块灰白菜单，与纸面主题
 * 完全割裂，CSS 也改不到。所以这里用 button + 绝对定位的 listbox 自己画，
 * 代价是要自己处理键盘、外部点击和滚动。
 *
 * 菜单 Teleport 到 body 并固定定位：模态框的 body 是 overflow:auto，
 * 在它内部绝对定位的下拉会被裁掉一半。
 */
type Opt = { value: string; label: string }

const props = withDefaults(
  defineProps<{
    modelValue: string
    options: readonly (Opt | string)[]
    placeholder?: string
    disabled?: boolean
    width?: string
    size?: 'sm' | 'md'
  }>(),
  { placeholder: '请选择', disabled: false, width: '', size: 'md' },
)
const emit = defineEmits<{ 'update:modelValue': [string] }>()

const open = ref(false)
const active = ref(-1)
const btn = ref<HTMLButtonElement | null>(null)
const menu = ref<HTMLElement | null>(null)
const pos = ref({ top: 0, left: 0, width: 0 })

const items = computed<Opt[]>(() =>
  props.options.map((o) => (typeof o === 'string' ? { value: o, label: o } : o)),
)
const current = computed(() => items.value.find((o) => o.value === props.modelValue))

function place() {
  const el = btn.value
  if (!el) return
  const r = el.getBoundingClientRect()
  const wanted = Math.min(260, items.value.length * 31 + 10)
  const below = window.innerHeight - r.bottom
  const top = below < wanted + 12 ? Math.max(8, r.top - wanted - 4) : r.bottom + 4
  pos.value = { top, left: r.left, width: r.width }
}

function scrollActive() {
  void nextTick(() => {
    menu.value?.querySelector<HTMLElement>('.bsel__opt--active')?.scrollIntoView({ block: 'nearest' })
  })
}

function close() {
  open.value = false
  active.value = -1
}

function toggle() {
  if (props.disabled) return
  if (open.value) {
    close()
    return
  }
  place()
  open.value = true
  active.value = Math.max(
    0,
    items.value.findIndex((o) => o.value === props.modelValue),
  )
  scrollActive()
}

function pick(o: Opt) {
  emit('update:modelValue', o.value)
  close()
  void nextTick(() => btn.value?.focus())
}

function onKey(e: KeyboardEvent) {
  if (props.disabled) return
  if (!open.value) {
    if (e.key === 'Enter' || e.key === ' ' || e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      toggle()
    }
    return
  }
  if (e.key === 'Escape') {
    e.preventDefault()
    close()
  } else if (e.key === 'Tab') {
    close()
  } else if (e.key === 'ArrowDown') {
    e.preventDefault()
    active.value = Math.min(items.value.length - 1, active.value + 1)
    scrollActive()
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    active.value = Math.max(0, active.value - 1)
    scrollActive()
  } else if (e.key === 'Enter') {
    e.preventDefault()
    const o = items.value[active.value]
    if (o) pick(o)
  }
}

function onDocDown(e: MouseEvent) {
  const t = e.target as Node
  if (btn.value?.contains(t) || menu.value?.contains(t)) return
  close()
}

function bind() {
  document.addEventListener('mousedown', onDocDown, true)
  window.addEventListener('scroll', close, true)
  window.addEventListener('resize', close)
}
function unbind() {
  document.removeEventListener('mousedown', onDocDown, true)
  window.removeEventListener('scroll', close, true)
  window.removeEventListener('resize', close)
}

watch(open, (v) => (v ? bind() : unbind()))
onBeforeUnmount(unbind)

defineExpose({ close })
</script>

<template>
  <div class="bsel" :class="{ 'bsel--open': open, 'bsel--disabled': disabled }" :style="width ? { width } : undefined">
    <button
      ref="btn"
      type="button"
      class="bsel__btn"
      :class="`bsel__btn--${size}`"
      :disabled="disabled"
      :aria-expanded="open"
      aria-haspopup="listbox"
      @click="toggle"
      @keydown="onKey"
    >
      <span class="bsel__label" :class="{ 'bsel__label--empty': !current }">{{ current?.label ?? placeholder }}</span>
      <ChevronDown class="bsel__chev" :size="14" :stroke-width="1.8" />
    </button>

    <Teleport to="body">
      <Transition name="bsel">
        <div
          v-if="open"
          ref="menu"
          class="bsel__menu"
          role="listbox"
          :style="{ top: `${pos.top}px`, left: `${pos.left}px`, width: `${pos.width}px` }"
        >
        <button
          v-for="(o, i) in items"
          :key="o.value"
          type="button"
          class="bsel__opt"
          :class="{ 'bsel__opt--active': i === active, 'bsel__opt--sel': o.value === modelValue }"
          role="option"
          :aria-selected="o.value === modelValue"
          @mouseenter="active = i"
          @click="pick(o)"
        >
            {{ o.label }}
          </button>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>

<style scoped>
.bsel {
  display: inline-block;
  min-width: 0;
  vertical-align: middle;
}

.bsel__btn {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  height: 35px;
  padding: 0 10px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  background: var(--surface);
  color: var(--ink);
  font-family: inherit;
  font-size: var(--text-sm);
  text-align: left;
  cursor: pointer;
  transition: border-color var(--t-fast), box-shadow var(--t-fast);
}

.bsel__btn:hover:not(:disabled) {
  border-color: var(--ink-3);
}

.bsel--open .bsel__btn,
.bsel__btn:focus-visible {
  outline: none;
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-soft);
}

.bsel__btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.bsel__btn--sm {
  height: 28px;
  padding: 0 8px;
  font-size: var(--text-xs);
}

.bsel__label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.bsel__label--empty {
  color: var(--muted);
}

.bsel__chev {
  flex: none;
  color: var(--muted);
  transition: transform var(--t-fast);
}

.bsel--open .bsel__chev {
  transform: rotate(180deg);
}

.bsel__menu {
  position: fixed;
  z-index: 90;
  max-height: 260px;
  overflow-y: auto;
  padding: 4px;
  background: var(--surface);
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  box-shadow: var(--shadow-3);
}

.bsel-enter-active,
.bsel-leave-active {
  transition: opacity 110ms ease-out, transform 110ms ease-out;
}

.bsel-enter-from,
.bsel-leave-to {
  opacity: 0;
  transform: translateY(-3px);
}

.bsel__opt {
  display: block;
  width: 100%;
  padding: 6px 9px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--ink);
  font-family: inherit;
  font-size: var(--text-sm);
  text-align: left;
  cursor: pointer;
}

.bsel__opt--active {
  background: var(--surface-2);
}

.bsel__opt--sel {
  color: var(--accent);
  font-weight: 500;
}
</style>

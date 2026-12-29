<script setup lang="ts">
/**
 * 统一下拉框（reka-ui Select 原语）。
 *
 * 原生 <select> 的展开列表由系统绘制，Windows 下是一块灰白菜单，与纸面主题割裂；
 * 自己画又要接管键盘、typeahead、外部点击、滚动与定位。所以这里交给 reka Select：
 * Trigger / Portal / Content(popper) / Viewport / Item / ItemText / ItemIndicator。
 *
 * 对外 API 不变：modelValue / options / placeholder / disabled / width / size +
 * update:modelValue；类名沿用 bsel / bsel__btn / bsel__label / bsel__opt。
 */
import { ChevronDown } from 'lucide-vue-next'
import {
  SelectContent,
  SelectItem,
  SelectItemIndicator,
  SelectItemText,
  SelectPortal,
  SelectRoot,
  SelectTrigger,
  SelectValue,
  SelectViewport,
} from 'reka-ui'
import { computed, ref } from 'vue'

type Opt = { value: string; label: string }

/** reka 不允许 SelectItem 的 value 为空字符串（空串在它那里表示「清空、显示 placeholder」），
 *  但调用点里有 { value: '', label: '全部' } 这种选项，所以内部换一个哨兵值。 */
const EMPTY = '\u0000empty'
const toInner = (v: string) => (v === '' ? EMPTY : v)
const fromInner = (v: unknown) => (v === EMPTY || v == null ? '' : String(v))

const props = withDefaults(
  defineProps<{
    modelValue: string
    options: readonly (Opt | string)[]
    placeholder?: string
    disabled?: boolean
    width?: string
    size?: 'sm' | 'md'
    ariaLabel?: string
  }>(),
  { placeholder: '请选择', disabled: false, width: '', size: 'md', ariaLabel: undefined },
)
const emit = defineEmits<{ 'update:modelValue': [string] }>()

const open = ref(false)

const items = computed<Opt[]>(() =>
  props.options.map((o) => (typeof o === 'string' ? { value: o, label: o } : o)),
)
const current = computed(() => items.value.find((o) => o.value === props.modelValue))

function onValueChange(value: unknown) {
  emit('update:modelValue', fromInner(value))
}

function close() {
  open.value = false
}

defineExpose({ close })
</script>

<template>
  <SelectRoot
    v-model:open="open"
    :model-value="toInner(props.modelValue)"
    :disabled="props.disabled"
    @update:model-value="onValueChange"
  >
    <div class="bsel" :class="{ 'bsel--open': open, 'bsel--disabled': props.disabled }" :style="props.width ? { width: props.width } : undefined">
      <SelectTrigger class="bsel__btn" :class="`bsel__btn--${props.size}`" :aria-label="props.ariaLabel">
        <span class="bsel__label" :class="{ 'bsel__label--empty': !current }">
          <SelectValue :placeholder="props.placeholder" />
        </span>
        <ChevronDown class="bsel__chev" :size="14" :stroke-width="1.8" />
      </SelectTrigger>

      <SelectPortal>
        <SelectContent
          class="bsel__menu"
          position="popper"
          :side-offset="4"
          :collision-padding="8"
          align="start"
        >
          <SelectViewport class="bsel__viewport">
            <SelectItem
              v-for="o in items"
              :key="o.value"
              class="bsel__opt"
              :class="{ 'bsel__opt--sel': o.value === props.modelValue }"
              :value="toInner(o.value)"
              :text-value="o.label"
            >
              <SelectItemText class="bsel__opt-text">{{ o.label }}</SelectItemText>
              <SelectItemIndicator class="bsel__opt-mark" />
            </SelectItem>
          </SelectViewport>
        </SelectContent>
      </SelectPortal>

      <!-- 镜像的原生 select：给表单/测试一个可读的 value，也是 reka 自己在 form 里的做法。
           视觉与交互全部交给上面的 reka Trigger，这个元素对键盘和读屏都隐藏。 -->
      <select
        class="bsel__mirror"
        :value="props.modelValue"
        :disabled="props.disabled"
        tabindex="-1"
        aria-hidden="true"
        @change="onValueChange(($event.target as HTMLSelectElement).value)"
      >
        <option v-for="o in items" :key="o.value" :value="o.value">{{ o.label }}</option>
      </select>
    </div>
  </SelectRoot>
</template>

<!-- 样式在 signal.css「浮层：下拉框 bsel」一节：reka 的下拉内容由组件内部渲染，
     scoped 的 data-v 属性到不了那一层，规则写在 <style scoped> 里不会生效。 -->

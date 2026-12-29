<script setup lang="ts">
/**
 * 标签页 / 分段控件的统一封装（reka-ui Tabs 原语）。
 *
 * 左右箭头切换、roving tabindex、`aria-selected`、`data-state` 都由 reka 的
 * TabsRoot / TabsList / TabsTrigger 负责，这里只做两件事：
 *  1. 把项目里两套视觉（下划线 `.tabs/.tab` 与分段 `.seg/.seg-item`）映射成类名，
 *     并允许调用方覆盖成 `.segmented / .platform-switch / .av-tabs` 这类既有视觉；
 *  2. 在 `data-state="active"` 之外再挂一个 `.active` 兼容类 —— signal.css 的样式靠它。
 *
 * 面板内容仍由调用方用 `v-if` 驱动：项目里不少「标签」其实是筛选按钮组，没有 tabpanel。
 */
import { TabsList, TabsRoot, TabsTrigger } from 'reka-ui'
import { computed } from 'vue'

type TabItem = {
  value: string
  label: string
  /** 标签右侧的计数（渲染成 .cnt，沿用既有样式） */
  count?: number | string
  disabled?: boolean
}

const props = withDefaults(
  defineProps<{
    modelValue: string
    items: readonly TabItem[]
    /** tab = 下划线标签；seg = 分段 */
    variant?: 'tab' | 'seg'
    ariaLabel?: string
    /** 覆盖列表 / 单项 / 选中项类名（默认按 variant 取） */
    listClass?: string
    itemClass?: string
    activeClass?: string
    /** 少数调用点在标签条上自带内联留白（如详情面板的 padding） */
    listStyle?: Record<string, string>
  }>(),
  { variant: 'tab', ariaLabel: undefined, listClass: '', itemClass: '', activeClass: 'active', listStyle: undefined },
)
const emit = defineEmits<{ 'update:modelValue': [string] }>()

const listClassNames = computed(() => props.listClass || (props.variant === 'seg' ? 'seg' : 'tabs'))
const itemClassNames = computed(() => props.itemClass || (props.variant === 'seg' ? 'seg-item' : 'tab'))

function onUpdate(value: unknown) {
  emit('update:modelValue', String(value ?? ''))
}
</script>

<template>
  <TabsRoot :model-value="props.modelValue" @update:model-value="onUpdate">
    <TabsList :class="listClassNames" :style="props.listStyle" :aria-label="props.ariaLabel">
      <TabsTrigger
        v-for="item in props.items"
        :key="item.value"
        :value="item.value"
        :disabled="item.disabled"
        :class="[itemClassNames, { [props.activeClass]: item.value === props.modelValue }]"
      >
        <slot name="item" :item="item">
          {{ item.label }}<span v-if="item.count !== undefined" class="cnt">{{ item.count }}</span>
        </slot>
      </TabsTrigger>
      <slot name="right" />
    </TabsList>
  </TabsRoot>
</template>

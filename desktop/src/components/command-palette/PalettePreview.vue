<script setup lang="ts">
/**
 * 命令面板右栏预览：显示当前高亮命令的组 / 标题 / 说明 + 键位图例。
 *
 * 选中项由 cmdk 的 store 说了算，用 `useCommandState` 读出来（必须在 CommandRoot 内部
 * 渲染，所以单独拆成子组件——同一 setup 里 inject 不到自己 provide 的值）。
 */
import { useCommandState } from 'cmdk-vue'
import { computed } from 'vue'

interface PaletteRow {
  value: string
  label: string
  desc: string
  group: string
}

const props = defineProps<{ rows: readonly PaletteRow[] }>()

const selectedValue = useCommandState(state => state.value)
const active = computed(() => props.rows.find(r => r.value === selectedValue.value))
</script>

<template>
  <aside class="pal-preview">
    <template v-if="active">
      <div class="pal-kicker">{{ active.group }}</div>
      <div class="pal-title">{{ active.label }}</div>
      <div class="pal-desc">{{ active.desc }}</div>
    </template>
    <template v-else>
      <div class="pal-kicker">没有匹配的命令</div>
      <div class="pal-desc">直接问资产：它会在你的资产库里检索并给出引用。</div>
    </template>
    <div class="pal-keys">
      <div class="pal-keyrow"><span>选择</span><span><span class="kbd">↑</span> <span class="kbd">↓</span></span></div>
      <div class="pal-keyrow"><span>执行</span><span><span class="kbd">Enter</span></span></div>
      <div class="pal-keyrow"><span>关闭</span><span><span class="kbd">Esc</span></span></div>
    </div>
  </aside>
</template>

<script setup lang="ts">
withDefaults(defineProps<{ title: string; sub?: string; eyebrow?: string; display?: boolean }>(), {
  sub: '',
  eyebrow: '',
  display: false,
})
</script>

<template>
  <header class="masthead">
    <div v-if="eyebrow" class="kicker">{{ eyebrow }}</div>
    <div class="mast-row">
      <h1 :class="display ? 'h-display' : 'h-page'">{{ title }}</h1>
      <div v-if="$slots.actions" class="mast-actions"><slot name="actions" /></div>
    </div>
    <p v-if="sub" class="deck">{{ sub }}</p>
  </header>
</template>

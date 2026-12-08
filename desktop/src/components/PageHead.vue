<script setup lang="ts">
withDefaults(defineProps<{ title: string; sub?: string; eyebrow?: string }>(), {
  sub: '',
  eyebrow: '',
})
</script>

<template>
  <header class="page-head">
    <div class="grow">
      <div v-if="eyebrow" class="eyebrow" style="margin-bottom: 8px">{{ eyebrow }}</div>
      <h1 class="page-head__title">{{ title }}</h1>
      <p v-if="sub" class="page-head__sub">{{ sub }}</p>
    </div>
    <div v-if="$slots.actions" class="page-head__actions">
      <slot name="actions" />
    </div>
  </header>
</template>

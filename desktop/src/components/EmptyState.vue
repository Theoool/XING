<script setup lang="ts">
withDefaults(defineProps<{ title: string; body?: string }>(), { body: '' })
</script>

<template>
  <div class="empty">
    <div class="empty__icon">
      <slot name="icon" />
    </div>
    <div class="empty__title">{{ title }}</div>
    <p v-if="body" class="empty__body">{{ body }}</p>
    <slot name="action" />
  </div>
</template>

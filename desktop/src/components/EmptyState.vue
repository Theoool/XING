<script setup lang="ts">
withDefaults(defineProps<{ title: string; body?: string }>(), { body: '' })
</script>

<template>
  <div class="empty-manuscript">
    <div class="empty__icon"><slot name="icon" /></div>
    <h3>{{ title }}</h3>
    <p v-if="body">{{ body }}</p>
    <div v-if="$slots.action" style="margin-top: var(--s3-5)"><slot name="action" /></div>
  </div>
</template>

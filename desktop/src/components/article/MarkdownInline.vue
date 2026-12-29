<script setup lang="ts">
import type { ArticleInline } from '@/lib/articleMarkdown'

withDefaults(defineProps<{ nodes: ArticleInline[] }>(), { nodes: () => [] })

function linkTarget(href: string): string | undefined {
  return href.startsWith('#') ? undefined : '_blank'
}
</script>

<template>
  <template v-for="(node, index) in nodes" :key="index">
    <template v-if="node.type === 'text'">{{ node.text }}</template>
    <strong v-else-if="node.type === 'strong'" class="md-inline-strong">
      <MarkdownInline :nodes="node.children" />
    </strong>
    <em v-else-if="node.type === 'em'" class="md-inline-em">
      <MarkdownInline :nodes="node.children" />
    </em>
    <del v-else-if="node.type === 'del'" class="md-inline-del">
      <MarkdownInline :nodes="node.children" />
    </del>
    <code v-else-if="node.type === 'code'" class="md-inline-code">{{ node.text }}</code>
    <br v-else-if="node.type === 'break'" />
    <a
      v-else-if="node.type === 'link'"
      class="md-inline-link"
      :href="node.href"
      :title="node.title || undefined"
      :target="linkTarget(node.href)"
      :rel="linkTarget(node.href) ? 'noopener noreferrer' : undefined"
    >
      <MarkdownInline :nodes="node.children" />
    </a>
    <sup v-else-if="node.type === 'ref'" class="md-inline-ref">{{ node.text }}</sup>
    <img
      v-else-if="node.type === 'image'"
      class="md-inline-image"
      :src="node.src"
      :alt="node.alt"
      :title="node.title || undefined"
      loading="lazy"
      decoding="async"
      referrerpolicy="no-referrer"
    />
  </template>
</template>

<style scoped>
.md-inline-strong { font-weight: var(--fw-bold); color: var(--ink); }
.md-inline-em { font-style: italic; }
.md-inline-del { color: var(--muted); text-decoration: line-through; }
.md-inline-code {
  padding: 1px var(--s1-5);
  border: 1px solid var(--line);
  border-radius: var(--r-none);
  background: var(--surface-2);
  color: var(--ink-2);
  font-family: var(--font-mono);
  font-size: 0.88em;
}
.md-inline-link {
  color: var(--accent);
  text-decoration: underline;
  text-decoration-color: var(--accent-line);
  text-underline-offset: 3px;
}
.md-inline-link:hover { text-decoration-color: var(--accent); }
.md-inline-ref {
  margin-left: 1px;
  color: var(--accent);
  font-family: var(--font-ui);
  font-size: 0.72em;
  font-weight: var(--fw-semibold);
  line-height: 0;
  vertical-align: super;
}
.md-inline-image {
  max-width: 100%;
  border-radius: var(--r-sm);
  vertical-align: middle;
  margin: var(--s-half) 0;
}
</style>

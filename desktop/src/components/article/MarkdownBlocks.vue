<script setup lang="ts">
import type { ArticleAlign, ArticleBlock } from '@/lib/articleMarkdown'

import MarkdownInline from './MarkdownInline.vue'

defineOptions({ name: 'MarkdownBlocks' })

withDefaults(defineProps<{ blocks: ArticleBlock[] }>(), { blocks: () => [] })

function headingTag(depth: number): string {
  if (depth <= 2) return 'h2'
  if (depth === 3) return 'h3'
  return 'h4'
}

function headingClass(depth: number): string {
  if (depth <= 1) return 'md-h1'
  if (depth === 2) return 'md-h2'
  if (depth === 3) return 'md-h3'
  return 'md-h4'
}

function alignStyle(align: ArticleAlign | null | undefined): Record<string, string> {
  return align ? { textAlign: align } : {}
}
</script>

<template>
  <div class="md-blocks">
    <template v-for="(block, index) in blocks" :key="index">
      <component
        :is="headingTag(block.depth)"
        v-if="block.type === 'heading'"
        class="md-heading"
        :class="headingClass(block.depth)"
      >
        <MarkdownInline :nodes="block.inlines" />
      </component>

      <p v-else-if="block.type === 'paragraph'" class="md-p">
        <MarkdownInline :nodes="block.inlines" />
      </p>

      <figure v-else-if="block.type === 'image'" class="md-figure">
        <img
          :src="block.src"
          :alt="block.alt"
          :title="block.title || undefined"
          loading="lazy"
          decoding="async"
          referrerpolicy="no-referrer"
        />
        <figcaption v-if="block.alt || block.title">{{ block.title || block.alt }}</figcaption>
      </figure>

      <blockquote v-else-if="block.type === 'blockquote'" class="md-quote">
        <MarkdownBlocks :blocks="block.blocks" />
      </blockquote>

      <component
        :is="block.ordered ? 'ol' : 'ul'"
        v-else-if="block.type === 'list'"
        class="md-list"
        :class="{ 'is-task': block.items.some((item) => item.checked !== null) }"
        :start="block.ordered && block.start !== 1 ? block.start : undefined"
      >
        <li
          v-for="(item, itemIndex) in block.items"
          :key="itemIndex"
          class="md-list__item"
          :class="{ 'is-task': item.checked !== null }"
        >
          <span
            v-if="item.checked !== null"
            class="md-check"
            :class="{ 'is-done': item.checked }"
            aria-hidden="true"
          >{{ item.checked ? '✓' : '' }}</span>
          <MarkdownBlocks class="md-list__content" :blocks="item.blocks" />
        </li>
      </component>

      <div v-else-if="block.type === 'table'" class="md-table-wrap">
        <table class="md-table">
          <thead>
            <tr>
              <th v-for="(cell, cellIndex) in block.header" :key="cellIndex" :style="alignStyle(block.align[cellIndex])">
                <MarkdownInline :nodes="cell" />
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, rowIndex) in block.rows" :key="rowIndex">
              <td v-for="(cell, cellIndex) in row" :key="cellIndex" :style="alignStyle(block.align[cellIndex])">
                <MarkdownInline :nodes="cell" />
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <pre v-else-if="block.type === 'code'" class="md-code"><span v-if="block.lang" class="md-code__lang">{{ block.lang }}</span><code>{{ block.text }}</code></pre>

      <hr v-else-if="block.type === 'rule'" class="md-hr" />
    </template>
  </div>
</template>

<style scoped>
.md-blocks { display: block; }

.md-heading {
  font-family: var(--font-ui);
  font-weight: var(--fw-bold);
  color: var(--ink);
  letter-spacing: -0.005em;
}
.md-h1 {
  margin: 1.45em 0 0.55em;
  font-size: calc(var(--article-size, 15px) * 1.56);
  line-height: 1.32;
}
.md-h2 {
  margin: 1.55em 0 0.6em;
  padding-left: 0.62em;
  border-left: 3px solid var(--accent);
  font-size: calc(var(--article-size, 15px) * 1.3);
  line-height: 1.4;
}
.md-h3 {
  margin: 1.35em 0 0.5em;
  font-size: calc(var(--article-size, 15px) * 1.13);
  line-height: 1.48;
}
.md-h4 {
  margin: 1.2em 0 0.42em;
  color: var(--ink-2);
  font-size: var(--article-size, 15px);
  line-height: 1.5;
}

.md-p {
  margin: 0 0 var(--article-para-gap, 1.05em);
  color: var(--ink-2);
  font-family: var(--font-display);
  font-size: var(--article-size, 15px);
  line-height: var(--article-line, 1.92);
  letter-spacing: 0.012em;
  overflow-wrap: break-word;
}

.md-quote {
  margin: 1.25em 0;
  padding: var(--s3) var(--s3-5);
  border-left: 3px solid var(--accent-line);
  border-radius: 0 var(--r-sm) var(--r-sm) 0;
  background: color-mix(in srgb, var(--accent) 6%, var(--surface-2));
  color: var(--ink-2);
}
.md-quote :deep(.md-blocks) { display: grid; gap: var(--s1-5); }
.md-quote :deep(.md-p) { margin: 0; font-size: calc(var(--article-size, 15px) * 0.96); }

.md-list {
  margin: 0 0 var(--article-para-gap, 1.05em);
  padding-left: 1.4em;
  color: var(--ink-2);
  font-family: var(--font-display);
  font-size: var(--article-size, 15px);
  line-height: var(--article-line, 1.88);
}
.md-list.is-task { padding-left: 0; list-style: none; }
.md-list__item { padding-left: 0.1em; }
.md-list__item + .md-list__item { margin-top: 0.35em; }
.md-list__item.is-task { display: flex; align-items: flex-start; gap: var(--s2); }
.md-list__item :deep(.md-p) {
  margin: 0 0 0.35em;
  font-size: inherit;
  line-height: inherit;
  letter-spacing: 0.01em;
}
.md-list__item :deep(.md-blocks > :first-child) { margin-top: 0; }
.md-list__item :deep(.md-blocks > :last-child) { margin-bottom: 0; }
.md-list__item :deep(.md-list) { margin: 0.35em 0 0.2em; }
.md-list__item :deep(.md-h2),
.md-list__item :deep(.md-h3),
.md-list__item :deep(.md-h4) { font-size: calc(var(--article-size, 15px) * 1.08); margin: 0.4em 0 0.25em; }
.md-check {
  display: inline-grid;
  place-items: center;
  width: 16px;
  height: 16px;
  flex: none;
  margin-top: 0.42em;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-none);
  background: var(--surface);
  color: var(--accent-ink);
  font-family: var(--font-ui);
  font-size: var(--text-label);
  line-height: 1;
}
.md-check.is-done { border-color: var(--accent); background: var(--accent); }

.md-figure { margin: 1.5em 0; }
.md-figure img {
  display: block;
  width: 100%;
  max-height: 440px;
  object-fit: contain;
  border-radius: var(--r-md);
  background: var(--surface-2);
}
.md-figure figcaption {
  margin-top: var(--s2);
  color: var(--muted);
  font-family: var(--font-ui);
  font-size: var(--text-label);
  line-height: 1.55;
  text-align: center;
}

.md-table-wrap {
  margin: 1.3em 0;
  overflow-x: auto;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface);
}
.md-table {
  width: 100%;
  border-collapse: collapse;
  color: var(--ink-2);
  font-family: var(--font-ui);
  font-size: calc(var(--article-size, 15px) * 0.9);
  line-height: 1.62;
}
.md-table th {
  background: var(--surface-2);
  color: var(--ink);
  font-weight: var(--fw-semibold);
  text-align: left;
}
.md-table th,
.md-table td {
  padding: var(--s2-5) var(--s3);
  border-bottom: 1px solid var(--line);
  vertical-align: top;
}
.md-table tbody tr:last-child td { border-bottom: none; }

.md-code {
  position: relative;
  margin: 1.25em 0;
  padding: var(--s3) var(--s3-5);
  overflow-x: auto;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--surface-2);
  color: var(--ink-2);
  font-family: var(--font-mono);
  font-size: var(--text-caption);
  line-height: 1.7;
  white-space: pre;
}
.md-code__lang {
  display: block;
  margin-bottom: var(--s1-5);
  color: var(--muted);
  font-family: var(--font-ui);
  font-size: var(--text-micro);
  letter-spacing: 0.08em;
  text-transform: uppercase;
}

.md-hr {
  height: 1px;
  margin: 1.8em 0;
  border: 0;
  background: linear-gradient(90deg, transparent, var(--line-strong), transparent);
}
</style>

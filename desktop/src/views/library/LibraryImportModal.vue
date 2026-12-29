<script setup lang="ts">
import { computed, inject } from 'vue'
import { Archive, FileText, FileUp, FolderClosed, Upload } from 'lucide-vue-next'
import BaseModal from '@/components/BaseModal.vue'
import BaseCheckbox from '@/components/BaseCheckbox.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import BaseTabs from '@/components/BaseTabs.vue'
import { LIBRARY_CONTEXT } from './context'

const controller = inject(LIBRARY_CONTEXT)
if (!controller) throw new Error('LibraryImportModal must be used inside LibraryView')
const { IMPORT_TERMINAL, MAX_TEXT_CHARS, MAX_UPLOAD_MB, batchJob, batchProgressPercent, batchStatusText, cancelBatch, closeBatch, collectionMoveOptions, formatSize, importArchive, importFileValue, importFilesValue, importForm, importMode, importModes, importOpen, importOpmlValue, importRssLoading, importRssRows, importRssSelected, importStatus, importUrlValue, importUrlsText, importZipValue, importing, itemStatusLabel, onDropFile, onFilePicked, onFilesPicked, onOpmlPicked, onZipPicked, pickFile, pickFiles, pickOpml, pickZip, retryFailedBatch, selectAllRssItems, setImportMode, submitImport, toggleRssSelection, fileInput, filesInput, zipInput, opmlInput } = controller

/* 导入方式标签：图标按 key 查表，BaseTabs 的 items 只用 value/label。 */
const importModeItems = computed(() => importModes.map((m) => ({ value: m.key, label: m.label })))
function importModeIcon(key: string) {
  return importModes.find((m) => m.key === key)?.icon ?? FileText
}
function onImportModeChange(value: string) {
  const hit = importModes.find((m) => m.key === value)
  if (hit) setImportMode(hit.key)
}
</script>

<template>
  <BaseModal
    :open="importOpen"
    title="导入资产"
    subtitle="粘贴正文、上传文件，或导入网页和订阅。"
    :width="680"
    @close="importOpen = false"
  >
    <div class="col gap-4">
      <BaseTabs
        :model-value="importMode"
        :items="importModeItems"
        list-class="segmented"
        item-class="segmented__item"
        active-class="is-active"
        :list-style="{ alignSelf: 'flex-start', flexWrap: 'wrap' }"
        aria-label="导入方式"
        @update:model-value="onImportModeChange"
      >
        <template #item="{ item }">
          <component :is="importModeIcon(item.value)" :size="13" :stroke-width="1.8" />
          {{ item.label }}
        </template>
      </BaseTabs>

      <template v-if="importMode === 'text'">
        <div class="field">
          <label class="field__label">标题</label>
          <input v-model="importForm.title" class="input" placeholder="例如：为什么你的 AI 功能没人用" />
        </div>
        <div class="field">
          <label class="field__label">正文</label>
          <textarea
            v-model="importForm.text"
            class="textarea"
            rows="12"
            placeholder="粘贴 Markdown 或纯文本。单篇上限 200 万字符。"
          />
          <span class="field__hint" :class="{ 'text-danger': importForm.text.length > MAX_TEXT_CHARS }">
            {{ importForm.text.length }} / {{ MAX_TEXT_CHARS.toLocaleString() }} 字符
          </span>
        </div>
      </template>

      <template v-else-if="importMode === 'file'">
        <input ref="fileInput" type="file" hidden accept=".pdf,.docx,.md,.markdown,.txt,.html,.htm" @change="onFilePicked" />
        <button class="dropzone" type="button" @click="pickFile" @dragover.prevent @drop.prevent="onDropFile">
          <Upload :size="22" :stroke-width="1.5" />
          <strong>{{ importFileValue ? importFileValue.name : '选择或拖入文件' }}</strong>
          <span v-if="importFileValue" class="mono muted">{{ formatSize(importFileValue.size) }}</span>
          <span v-else>支持 PDF / DOCX / Markdown / 纯文本 / HTML，单篇上限 {{ MAX_UPLOAD_MB }}MB</span>
        </button>
        <div class="field">
          <label class="field__label">标题<em class="muted" style="font-style: normal; font-weight: var(--fw-regular)">（默认取文件名）</em></label>
          <input v-model="importForm.title" class="input" placeholder="导入后可以在详情里改" />
        </div>
        <label class="checkline">
          <BaseCheckbox v-model="importArchive" aria-label="同时归档原件到知识库" />
          <span>
            同时归档原件到知识库
            <em>原文件会单独保存，不影响正文导入</em>
          </span>
        </label>
      </template>

      <template v-else-if="importMode === 'url'">
        <div class="field">
          <label class="field__label">网页地址</label>
          <input v-model="importUrlValue" class="input" placeholder="https://example.com/article" spellcheck="false" />
          <span class="field__hint">会自动提取正文和标题。</span>
        </div>
      </template>

      <template v-else-if="importMode === 'urls'">
        <div class="field">
          <label class="field__label">网页地址列表</label>
          <textarea
            v-model="importUrlsText"
            class="textarea"
            rows="8"
            placeholder="每行一个 URL，例如：&#10;https://example.com/article-1&#10;https://example.com/article-2"
            spellcheck="false"
          />
          <span class="field__hint">
            最多 200 个。同批次或已导入的地址会自动跳过。
          </span>
        </div>
      </template>

      <template v-else-if="importMode === 'files'">
        <input ref="filesInput" type="file" hidden multiple @change="onFilesPicked" />
        <button class="dropzone" type="button" @click="pickFiles">
          <FileUp :size="22" :stroke-width="1.5" />
          <strong>{{ importFilesValue.length ? `已选择 ${importFilesValue.length} 个文件` : '选择多个文件' }}</strong>
          <span v-if="importFilesValue.length" class="mono muted">
            {{ formatSize(importFilesValue.reduce((sum, file) => sum + file.size, 0)) }}
          </span>
          <span v-else>单文件 ≤ {{ MAX_UPLOAD_MB }}MB，总大小 ≤ 200MB，最多 50 个</span>
        </button>
        <div v-if="importFilesValue.length" class="batch-file-list">
          <span v-for="file in importFilesValue.slice(0, 6)" :key="file.name" class="truncate">
            {{ file.name }} · {{ formatSize(file.size) }}
          </span>
          <span v-if="importFilesValue.length > 6" class="muted">
            还有 {{ importFilesValue.length - 6 }} 个…
          </span>
        </div>
      </template>

      <template v-else-if="importMode === 'zip'">
        <input ref="zipInput" type="file" hidden accept=".zip,application/zip" @change="onZipPicked" />
        <button class="dropzone" type="button" @click="pickZip">
          <Archive :size="22" :stroke-width="1.5" />
          <strong>{{ importZipValue ? importZipValue.name : '选择 ZIP 压缩包' }}</strong>
          <span v-if="importZipValue" class="mono muted">{{ formatSize(importZipValue.size) }}</span>
          <span v-else>最多展开 200 个文件，解压后总大小 ≤ 200MB，拒绝路径穿越</span>
        </button>
      </template>

      <template v-else-if="importMode === 'opml'">
        <input ref="opmlInput" type="file" hidden accept=".opml,.xml,text/xml,application/xml" @change="onOpmlPicked" />
        <button class="dropzone" type="button" @click="pickOpml">
          <FolderClosed :size="22" :stroke-width="1.5" />
          <strong>{{ importOpmlValue ? importOpmlValue.name : '选择 OPML 订阅列表' }}</strong>
          <span v-if="importOpmlValue" class="mono muted">{{ formatSize(importOpmlValue.size) }}</span>
          <span v-else>解析 OPML 里的 feed 地址，已存在的订阅源会自动跳过</span>
        </button>
      </template>

      <template v-else-if="importMode === 'rss'">
        <div class="batch-rss-head">
          <label class="field__label">未导入的 RSS 内容</label>
          <button
            v-if="importRssRows.length"
            class="btn btn--sm btn--ghost"
            type="button"
            @click="selectAllRssItems"
          >
            {{ importRssSelected.length === importRssRows.length ? '取消全选' : '全选' }}
          </button>
        </div>
        <div v-if="importRssLoading" class="import-status"><span class="dot" />正在加载 RSS 条目…</div>
        <div v-else-if="!importRssRows.length" class="field__hint">
          没有待导入的 RSS 内容。请先在「运营 → RSS」采集，或确认是否都已导入。
        </div>
        <div v-else class="batch-rss-list">
          <label v-for="row in importRssRows" :key="row.id" class="batch-rss-row">
            <BaseCheckbox
              :model-value="importRssSelected.includes(row.id)"
              :aria-label="`选择 ${row.title}`"
              @update:model-value="toggleRssSelection(row.id)"
            />
            <span class="batch-rss-row__text">
              <strong>{{ row.title }}</strong>
              <em>{{ row.source_name || 'RSS' }}<template v-if="row.summary"> · {{ row.summary }}</template></em>
            </span>
          </label>
        </div>
        <span v-if="importRssRows.length" class="field__hint">
          已选 {{ importRssSelected.length }} / {{ importRssRows.length }} 条，最多 200 条。
        </span>
      </template>

      <div
        v-if="['text', 'file', 'url', 'urls', 'files', 'zip'].includes(importMode)"
        class="field"
      >
        <label class="field__label">归入集合<em class="muted" style="font-style: normal; font-weight: var(--fw-regular)">（可选）</em></label>
        <BaseSelect v-model="importForm.collection_id" :options="collectionMoveOptions" />
      </div>

      <div v-if="batchJob" class="batch-panel">
        <div class="batch-panel__head">
          <strong>{{ batchStatusText }}</strong>
          <span class="mono muted">
            {{ batchJob.succeeded_items }} 成功 · {{ batchJob.skipped_items }} 跳过 ·
            {{ batchJob.failed_items }} 失败 · {{ batchJob.cancelled_items }} 取消
          </span>
        </div>
        <div class="batch-progress"><span :style="{ width: `${batchProgressPercent}%` }" /></div>
        <div class="batch-items">
          <div v-for="item in batchJob.items.slice(0, 8)" :key="item.id" class="batch-item">
            <span class="batch-item__dot" :class="`is-${item.status.toLowerCase()}`" />
            <span class="truncate">{{ item.title || item.source_ref }}</span>
            <span class="batch-item__status">{{ itemStatusLabel(item.status) }}</span>
          </div>
          <span v-if="batchJob.items.length > 8" class="field__hint">
            还有 {{ batchJob.items.length - 8 }} 条，完整明细见批次详情。
          </span>
        </div>
        <div class="batch-actions">
          <button
            v-if="!IMPORT_TERMINAL.has(batchJob.status)"
            class="btn btn--sm"
            @click="cancelBatch"
          >
            取消批次
          </button>
          <button
            v-if="batchJob.failed_items && IMPORT_TERMINAL.has(batchJob.status)"
            class="btn btn--sm"
            @click="retryFailedBatch"
          >
            重试失败项
          </button>
          <button
            v-if="IMPORT_TERMINAL.has(batchJob.status)"
            class="btn btn--sm btn--primary"
            @click="closeBatch"
          >
            完成
          </button>
        </div>
      </div>

      <div v-if="importStatus" class="import-status">
        <span class="dot" />
        {{ importStatus }}
      </div>
    </div>
    <template #footer>
      <button class="btn" @click="batchJob ? closeBatch() : (importOpen = false)">
        {{ batchJob ? '关闭' : '取消' }}
      </button>
      <button
        v-if="!batchJob"
        class="btn btn--primary"
        :disabled="importing
          || (importMode === 'text' && (!importForm.title.trim() || !importForm.text.trim() || importForm.text.length > MAX_TEXT_CHARS))
          || (importMode === 'file' && (!importFileValue || importFileValue.size > MAX_UPLOAD_MB * 1024 * 1024))
          || (importMode === 'url' && !importUrlValue.trim())
          || (importMode === 'urls' && !importUrlsText.trim())
          || (importMode === 'files' && !importFilesValue.length)
          || (importMode === 'zip' && !importZipValue)
          || (importMode === 'opml' && !importOpmlValue)
          || (importMode === 'rss' && !importRssSelected.length)"
        @click="submitImport"
      >
        {{ importing
          ? '处理中…'
          : importMode === 'file'
            ? '导入'
            : importMode === 'url'
              ? '导入'
              : ['urls', 'files', 'zip', 'opml', 'rss'].includes(importMode)
                ? '开始导入'
                : '导入' }}
      </button>
    </template>
  </BaseModal>
</template>

<style scoped>
.dropzone {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--s1-5);
  width: 100%;
  min-height: 132px;
  padding: var(--s5);
  border: 1px dashed var(--rule-strong);
  background: var(--sheet-2);
  color: var(--ink-2);
  font-size: var(--text-body-sm);
  text-align: center;
  transition: border-color var(--dur-1), background var(--dur-1), color var(--dur-1);
}
.dropzone:hover {
  border-color: var(--ink);
  background: var(--paper);
  color: var(--ink);
}
.dropzone strong {
  font-size: var(--text-body-lg);
  font-weight: var(--fw-semibold);
  color: var(--ink);
}
.dropzone svg {
  color: var(--ink-3);
}
.checkline {
  display: flex;
  align-items: flex-start;
  gap: var(--s2-5);
  font-size: var(--text-body-sm);
  line-height: 1.6;
  color: var(--ink-2);
  cursor: pointer;
}
.checkline input {
  margin-top: var(--s1);
  accent-color: var(--cinnabar);
}
.checkline em {
  display: block;
  margin-top: var(--s-half);
  font-style: normal;
  font-size: var(--text-caption);
  color: var(--ink-3);
}
.text-danger {
  color: var(--claret);
}
.import-status {
  display: flex;
  align-items: center;
  gap: var(--s2);
  padding: var(--s2-5) var(--s3);
  border-left: 2px solid var(--ink);
  background: var(--sheet-2);
  font-size: var(--text-body-sm);
  color: var(--ink-2);
}
.batch-file-list {
  display: flex;
  flex-wrap: wrap;
  gap: var(--s1-5) var(--s3-5);
  font-family: var(--font-mono);
  font-size: var(--text-label);
  color: var(--ink-3);
}
.batch-rss-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--s3);
}
.batch-rss-list {
  max-height: 220px;
  overflow-y: auto;
  border-top: 1px solid var(--ink);
}
.batch-rss-row {
  display: flex;
  align-items: flex-start;
  gap: var(--s2-5);
  padding: var(--s2-5) var(--s-half);
  border-bottom: 1px solid var(--rule);
  cursor: pointer;
}
.batch-rss-row:hover {
  background: var(--sheet-2);
}
.batch-rss-row input {
  margin-top: var(--s1);
  accent-color: var(--cinnabar);
}
.batch-rss-row__text {
  display: flex;
  flex-direction: column;
  gap: var(--s-half);
  min-width: 0;
  font-size: var(--text-body-sm);
  line-height: 1.5;
}
.batch-rss-row__text strong {
  font-weight: var(--fw-medium);
  color: var(--ink);
}
.batch-rss-row__text em {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-style: normal;
  font-size: var(--text-caption);
  color: var(--ink-3);
}
.batch-panel {
  padding: var(--s3-5) var(--s4);
  border: 1px solid var(--ink);
  background: var(--paper);
}
.batch-panel__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--s3);
  flex-wrap: wrap;
  margin-bottom: var(--s2-5);
  font-size: var(--text-body-sm);
  color: var(--ink);
}
.batch-progress {
  height: 4px;
  background: var(--sheet-3);
  overflow: hidden;
}
.batch-progress span {
  display: block;
  height: 100%;
  background: var(--cinnabar);
  transition: width var(--dur-2) linear;
}
.batch-items {
  display: flex;
  flex-direction: column;
  margin-top: var(--s2-5);
}
.batch-item {
  display: flex;
  align-items: center;
  gap: var(--s2-5);
  min-height: 30px;
  border-bottom: 1px solid var(--rule);
  font-size: var(--text-sub);
  color: var(--ink-2);
}
.batch-item > .truncate {
  flex: 1;
  min-width: 0;
}
.batch-item__dot {
  width: 6px;
  height: 6px;
  flex: none;
  border-radius: 50%;
  background: var(--ink-3);
}
.batch-item__dot.is-succeeded {
  background: var(--moss);
}
.batch-item__dot.is-failed {
  background: var(--claret);
}
.batch-item__dot.is-running,
.batch-item__dot.is-pending {
  background: var(--ochre);
}
.batch-item__status {
  flex: none;
  font-family: var(--font-mono);
  font-size: var(--text-label);
  color: var(--ink-3);
}
.batch-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--s2);
  margin-top: var(--s3);
}
</style>

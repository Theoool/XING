<script setup lang="ts">
import { inject, ref, watch } from 'vue'
import { FileText, FileUp, FolderClosed, FolderPlus, Archive, Loader2, RotateCcw, Trash2, Upload, X } from 'lucide-vue-next'
import BaseModal from '@/components/BaseModal.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ResourcePermissionsModal from '@/components/ResourcePermissionsModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import ArticleVisualWorkspace from '@/components/ArticleVisualWorkspace.vue'
import SocialStudioModal from '@/components/SocialStudioModal.vue'
import WechatExportModal from '@/components/WechatExportModal.vue'
import { LIBRARY_CONTEXT } from './context'

const controller = inject(LIBRARY_CONTEXT)
if (!controller) throw new Error('LibraryModals must be used inside LibraryView')
const { IMPORT_TERMINAL, MAX_TEXT_CHARS, MAX_UPLOAD_MB, TAG_DIMENSION_OPTIONS, app, archiveOne, archiveTagRow, askEmpty, askPurge, assetTagIds, assetVersions, batchJob, batchProgressPercent, batchStatusText, canWrite, cancelBatch, closeBatch, closePending, collectionBusy, collectionForm, collectionKindLabel, collectionKindOptions, collectionMoveOptions, collectionOpen, collections, createNewCollection, createNewTag, deleteOne, detail, editCollectionName, editingCollection, extraBusy, filterByCollection, formatSize, fullDate, illustrationOpen, illustrationRefreshKey, importArchive, importFileValue, importFilesValue, importForm, importMode, importModes, importOpen, importOpmlValue, importRssLoading, importRssRows, importRssSelected, importStatus, importUrlValue, importUrlsText, importZipValue, importing, itemStatusLabel, newTagForm, onDropFile, onFilePicked, onFilesPicked, onOpmlPicked, onStudioSaved, onZipPicked, openCollectionPermissions, pending, pendingCopy, permissionTarget, permissionsOpen, pickFile, pickFiles, pickOpml, pickZip, restoreOne, retryFailedBatch, runPending, saveAssetTags, saveRename, saveVersion, selectAllRssItems, setImportMode, startRename, studioOpen, studioPlatform, submitImport, tagRows, tagsOpen, toggleRssSelection, trashLoading, trashOpen, trashRows, versionForm, versionsOpen, wechatOpen } = controller
const selectedVersionId = ref('')

watch(versionsOpen, (open) => {
  if (open) selectedVersionId.value = ''
})

function pickVersion(v: { id: string; version_number: number; body: string; title?: string | null }) {
  selectedVersionId.value = v.id
  versionForm.value.title = v.title || detail.value?.title || versionForm.value.title
  versionForm.value.body = v.body
  versionForm.value.summary = ''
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
        <div class="segmented" style="align-self: flex-start; flex-wrap: wrap">
          <button
            v-for="m in importModes"
            :key="m.key"
            class="segmented__item"
            :class="{ 'is-active': importMode === m.key }"
            @click="setImportMode(m.key)"
          >
            <component :is="m.icon" :size="13" :stroke-width="1.8" />
            {{ m.label }}
          </button>
        </div>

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
            <label class="field__label">标题<em class="muted" style="font-style: normal; font-weight: 400">（默认取文件名）</em></label>
            <input v-model="importForm.title" class="input" placeholder="导入后可以在详情里改" />
          </div>
          <label class="checkline">
            <input v-model="importArchive" type="checkbox" />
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
              <input
                type="checkbox"
                :checked="importRssSelected.includes(row.id)"
                @change="toggleRssSelection(row.id)"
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
          <label class="field__label">归入集合<em class="muted" style="font-style: normal; font-weight: 400">（可选）</em></label>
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

    <BaseModal
      :open="collectionOpen"
      title="集合管理"
      subtitle="用集合整理资产，不影响正文和版本。"
      :width="640"
      @close="collectionOpen = false"
    >
      <div class="col gap-4">
        <div class="create-row">
          <input v-model="collectionForm.name" class="input" placeholder="新集合名称" />
          <BaseSelect v-model="collectionForm.kind" :options="collectionKindOptions" width="104px" />
          <button class="btn btn--primary" :disabled="collectionBusy || !collectionForm.name.trim()" @click="createNewCollection">
            <FolderPlus :size="14" />创建
          </button>
        </div>
        <input v-model="collectionForm.description" class="input" placeholder="描述（可选）" />

        <div class="mgmt-list">
          <div v-for="c in collections" :key="c.id" class="mgmt-row">
            <div class="grow" style="min-width: 0">
              <div class="row gap-2">
                <input
                  v-if="editingCollection === c.id"
                  v-model="editCollectionName"
                  class="input"
                  style="height: 28px"
                  @keyup.enter="saveRename(c)"
                />
                <strong v-else class="truncate">{{ c.name }}</strong>
                <span class="chip chip--plain">{{ collectionKindLabel[c.kind] }}</span>
                <span v-if="c.status === 'ARCHIVED'" class="chip chip--warn">已归档</span>
              </div>
              <span class="mgmt-row__sub">{{ c.description || '没有描述' }}</span>
            </div>
            <button class="link" @click="filterByCollection(c)">筛选</button>
            <button v-if="editingCollection === c.id" class="link" @click="saveRename(c)">保存</button>
            <button v-else class="link" @click="startRename(c)">重命名</button>
            <button v-if="canWrite" class="link" @click="openCollectionPermissions(c)">权限</button>
            <button v-if="c.status === 'ACTIVE'" class="link" @click="archiveOne(c)">归档</button>
            <button class="link link--danger" @click="deleteOne(c)">删除</button>
          </div>
          <div v-if="!collections.length" class="empty" style="padding: var(--s6)">
            <FolderClosed :size="18" />
            <span>还没有集合</span>
          </div>
        </div>
      </div>
    </BaseModal>

    <BaseModal
      :open="trashOpen"
      title="回收站"
      subtitle="删除的资产保留 30 天；恢复后回到资产库，原版本与引用关系不变。"
      :width="620"
      @close="trashOpen = false"
    >
      <div class="col gap-3">
        <div v-if="trashLoading" class="col gap-2">
          <div v-for="i in 4" :key="i" class="skeleton" style="height: 46px" />
        </div>
        <EmptyState v-else-if="!trashRows.length" title="回收站是空的" body="删除的资产会在这里保留 30 天。">
          <template #icon><Trash2 :size="18" :stroke-width="1.6" /></template>
        </EmptyState>
        <div v-else class="mgmt-list">
          <div v-for="row in trashRows" :key="row.id" class="mgmt-row">
            <FileText :size="15" style="color: var(--ink-3); flex: none" />
            <div class="grow" style="min-width: 0">
              <span class="truncate" style="display: block; font-size: var(--text-sm)">{{ row.title }}</span>
              <span class="mgmt-row__sub">删除于 {{ fullDate(row.deleted_at) }} · {{ row.days_left }} 天后清理</span>
            </div>
            <button class="btn btn--sm" @click="restoreOne(row)">
              <RotateCcw :size="13" />恢复
            </button>
            <button class="btn btn--sm btn--ghost" title="永久删除，无法恢复" @click="askPurge(row)">
              <X :size="13" />彻底删除
            </button>
          </div>
        </div>
      </div>
      <template #footer>
        <span class="muted" style="font-size: var(--text-xs); margin-right: auto">
          彻底删除不可恢复；30 天后系统也会自动清理。
        </span>
        <button class="btn" @click="trashOpen = false">关闭</button>
        <button class="btn btn--danger" :disabled="!trashRows.length" @click="askEmpty">
          清空回收站
        </button>
      </template>
    </BaseModal>

    <WechatExportModal
      :workspace-id="app.currentWorkspaceId"
      :asset-id="detail?.id ?? ''"
      :content-id="detail?.id ?? ''"
      :version-number="detail?.current_version_number ?? 1"
      :title="detail?.title ?? '公众号排版'"
      :summary="detail?.summary ?? ''"
      :body="detail?.current_version?.body ?? ''"
      :open="wechatOpen && !!detail"
      @close="wechatOpen = false"
    />

    <BaseModal
      :open="illustrationOpen && !!detail"
      title="文中信息图"
      subtitle="管理文中信息图和自动配图。"
      :width="1120"
      @close="illustrationOpen = false"
    >
      <ArticleVisualWorkspace
        v-if="detail"
        :workspace-id="app.currentWorkspaceId"
        :content-id="detail.id"
        :version-number="detail.current_version_number"
        :title="detail.title"
        :body="detail.current_version?.body ?? ''"
        :visible="illustrationOpen"
        @changed="illustrationRefreshKey++"
      />
    </BaseModal>

    <SocialStudioModal
      :workspace-id="app.currentWorkspaceId"
      :asset-id="detail?.id ?? ''"
      :platform="studioPlatform"
      :title="detail?.title ?? ''"
      :summary="detail?.summary ?? ''"
      :body="detail?.current_version?.body ?? ''"
      :tags="detail?.tags ?? []"
      :version-number="detail?.current_version_number ?? 1"
      :collection-id="detail?.collection_id ?? null"
      :can-save="canWrite"
      :open="studioOpen && !!detail"
      @close="studioOpen = false"
      @saved="onStudioSaved"
    />

    <ConfirmDialog
      :open="pending !== null"
      :title="pendingCopy.title"
      :body="pendingCopy.body"
      :confirm-text="pendingCopy.confirmText"
      :danger="pendingCopy.danger"
      :on-confirm="runPending"
      @close="closePending"
    />

    <BaseModal :open="versionsOpen" title="版本历史" subtitle="每次人工修改都新增一版，旧版永远保留。" :width="760" @close="versionsOpen = false">
      <div class="version-layout">
        <div class="version-list">
          <button
            v-for="v in assetVersions"
            :key="v.id"
            type="button"
            class="version-item"
            :class="{ 'is-on': selectedVersionId === v.id }"
            :title="`载入 v${v.version_number} 到右侧，可另存为新版本`"
            @click="pickVersion(v)"
          >
            <span class="mono">v{{ v.version_number }}</span>
            <span class="grow">{{ fullDate(v.created_at) }}</span>
          </button>
          <div v-if="!assetVersions.length" class="muted" style="font-size: var(--text-xs)">还没有版本记录</div>
        </div>
        <div class="col gap-3 grow">
          <div class="field"><label class="field__label">标题</label><input v-model="versionForm.title" class="input" /></div>
          <div class="field"><label class="field__label">正文</label><textarea v-model="versionForm.body" class="textarea mono" rows="14" /></div>
          <div class="field"><label class="field__label">变更说明</label><input v-model="versionForm.summary" class="input" placeholder="为什么改？" /></div>
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="versionsOpen = false">关闭</button>
        <button class="btn btn--primary" :disabled="!canWrite || extraBusy === 'version' || !versionForm.body.trim()" @click="saveVersion"><Loader2 v-if="extraBusy === 'version'" :size="14" class="spin" />保存为新版本</button>
      </template>
    </BaseModal>

    <BaseModal :open="tagsOpen" title="管理标签" subtitle="单个资产最多 8 个标签；归档标签不会删除历史。" :width="620" @close="tagsOpen = false">
      <div class="col gap-4">
        <div class="row gap-2"><input v-model="newTagForm.name" class="input grow" placeholder="新标签名称" /><BaseSelect v-model="newTagForm.dimension" :options="TAG_DIMENSION_OPTIONS" width="110px" /><button class="btn btn--sm" :disabled="!canWrite || !newTagForm.name.trim()" @click="createNewTag">创建</button></div>
        <div class="tag-picker">
          <label v-for="tag in tagRows.filter((t) => t.status === 'ACTIVE')" :key="tag.id" class="tag-choice">
            <input v-model="assetTagIds" type="checkbox" :value="tag.id" />
            <span>{{ tag.name }}</span><em>{{ tag.dimension }}</em>
            <button class="link link--danger" type="button" @click.prevent="archiveTagRow(tag)">归档</button>
          </label>
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="tagsOpen = false">取消</button>
        <button class="btn btn--primary" :disabled="!canWrite || extraBusy === 'tags'" @click="saveAssetTags">保存标签</button>
      </template>
    </BaseModal>
    <ResourcePermissionsModal
      :open="permissionsOpen"
      :resource-type="permissionTarget?.type ?? 'CONTENT'"
      :resource-id="permissionTarget?.id ?? ''"
      :resource-title="permissionTarget?.title"
      @close="permissionsOpen = false"
    />
</template>

<style scoped>
.dropzone {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  width: 100%;
  min-height: 132px;
  padding: 20px;
  border: 1px dashed var(--rule-strong);
  background: var(--sheet-2);
  color: var(--ink-2);
  font-size: 13px;
  text-align: center;
  transition: border-color var(--dur-1), background var(--dur-1), color var(--dur-1);
}
.dropzone:hover {
  border-color: var(--ink);
  background: var(--paper);
  color: var(--ink);
}
.dropzone strong {
  font-size: 14px;
  font-weight: 600;
  color: var(--ink);
}
.dropzone svg {
  color: var(--ink-3);
}
.checkline {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink-2);
  cursor: pointer;
}
.checkline input {
  margin-top: 3px;
  accent-color: var(--cinnabar);
}
.checkline em {
  display: block;
  margin-top: 2px;
  font-style: normal;
  font-size: 12px;
  color: var(--ink-3);
}
.text-danger {
  color: var(--claret);
}
.import-status {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-left: 2px solid var(--ink);
  background: var(--sheet-2);
  font-size: 13px;
  color: var(--ink-2);
}
.batch-file-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-family: var(--font-mono);
  font-size: 11.5px;
  color: var(--ink-3);
}
.batch-rss-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.batch-rss-list {
  max-height: 220px;
  overflow-y: auto;
  border-top: 1px solid var(--ink);
}
.batch-rss-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 9px 2px;
  border-bottom: 1px solid var(--rule);
  cursor: pointer;
}
.batch-rss-row:hover {
  background: var(--sheet-2);
}
.batch-rss-row input {
  margin-top: 3px;
  accent-color: var(--cinnabar);
}
.batch-rss-row__text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  font-size: 13px;
  line-height: 1.5;
}
.batch-rss-row__text strong {
  font-weight: 500;
  color: var(--ink);
}
.batch-rss-row__text em {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-style: normal;
  font-size: 12px;
  color: var(--ink-3);
}
.batch-panel {
  padding: 14px 16px;
  border: 1px solid var(--ink);
  background: var(--paper);
}
.batch-panel__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  font-size: 13px;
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
  margin-top: 10px;
}
.batch-item {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 30px;
  border-bottom: 1px solid var(--rule);
  font-size: 12.5px;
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
  font-size: 11px;
  color: var(--ink-3);
}
.batch-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 12px;
}
.create-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.create-row > .input {
  flex: 1;
  min-width: 0;
}
.mgmt-list {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--ink);
}
.mgmt-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 52px;
  padding: 9px 2px;
  border-bottom: 1px solid var(--rule);
  font-size: 13px;
}
.mgmt-row .link {
  flex: none;
  font-size: 12px;
}
.mgmt-row__sub {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.version-layout {
  display: flex;
  gap: 20px;
  align-items: flex-start;
}
.version-list {
  width: 200px;
  flex: none;
  border-top: 1px solid var(--ink);
}
.version-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 9px 8px;
  border-bottom: 1px solid var(--rule);
  font-size: 12.5px;
  color: var(--ink-2);
  text-align: left;
  transition: background var(--dur-1), color var(--dur-1);
}
.version-item:hover {
  background: var(--sheet-2);
  color: var(--ink);
}
.version-item.is-on {
  background: var(--ink);
  color: var(--paper);
}
.version-item.is-on .mono {
  color: var(--paper);
}
.tag-picker {
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 260px;
  overflow-y: auto;
  border-top: 1px solid var(--rule);
}
.tag-choice {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 2px;
  border-bottom: 1px solid var(--rule);
  font-size: 13px;
  color: var(--ink-2);
  cursor: pointer;
}
.tag-choice em {
  font-family: var(--font-mono);
  font-size: 11px;
  font-style: normal;
  color: var(--ink-3);
}
.tag-choice .link {
  margin-left: auto;
  font-size: 12px;
}
</style>

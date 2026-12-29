<script setup lang="ts">
import { inject, ref, watch } from 'vue'
import { FileText, FolderClosed, FolderPlus, Loader2, RotateCcw, Trash2, X } from 'lucide-vue-next'
import BaseModal from '@/components/BaseModal.vue'
import BaseCheckbox from '@/components/BaseCheckbox.vue'
import BaseSelect from '@/components/BaseSelect.vue'
import ConfirmDialog from '@/components/ConfirmDialog.vue'
import ResourcePermissionsModal from '@/components/ResourcePermissionsModal.vue'
import EmptyState from '@/components/EmptyState.vue'
import ArticleVisualWorkspace from '@/components/ArticleVisualWorkspace.vue'
import SocialStudioModal from '@/components/SocialStudioModal.vue'
import WechatExportModal from '@/components/WechatExportModal.vue'
import { LIBRARY_CONTEXT } from './context'
import LibraryImportModal from './LibraryImportModal.vue'

const controller = inject(LIBRARY_CONTEXT)
if (!controller) throw new Error('LibraryModals must be used inside LibraryView')
const {
  TAG_DIMENSION_OPTIONS, app, archiveOne, archiveTagRow, askEmpty, askPurge, assetTagIds, assetVersions, canWrite, closePending,
  collectionBusy, collectionForm, collectionKindLabel, collectionKindOptions, collectionOpen, collections, createNewCollection, createNewTag, deleteOne, detail,
  editCollectionName, editingCollection, extraBusy, filterByCollection, fullDate, illustrationOpen, illustrationRefreshKey, newTagForm, onStudioSaved, openCollectionPermissions,
  pending, pendingCopy, permissionTarget, permissionsOpen, restoreOne, runPending, saveAssetTags, saveRename, saveVersion, startRename,
  studioOpen, studioPlatform, tagRows, tagsOpen, trashLoading, trashOpen, trashRows, versionForm, versionsOpen, wechatOpen,
} = controller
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
    <LibraryImportModal />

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
              <span class="truncate" style="display: block; font-size: var(--text-body-sm)">{{ row.title }}</span>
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
        <span class="muted" style="font-size: var(--text-caption); margin-right: auto">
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
          <div v-if="!assetVersions.length" class="muted" style="font-size: var(--text-caption)">还没有版本记录</div>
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
            <BaseCheckbox v-model="assetTagIds" :value="tag.id" :aria-label="`选择标签 ${tag.name}`" />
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
.create-row {
  display: flex;
  align-items: center;
  gap: var(--s2);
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
  gap: var(--s2-5);
  min-height: 52px;
  padding: var(--s2-5) var(--s-half);
  border-bottom: 1px solid var(--rule);
  font-size: var(--text-body-sm);
}
.mgmt-row .link {
  flex: none;
  font-size: var(--text-caption);
}
.mgmt-row__sub {
  display: block;
  margin-top: var(--s-half);
  font-size: var(--text-caption);
  color: var(--ink-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.version-layout {
  display: flex;
  gap: var(--s5);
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
  gap: var(--s2-5);
  width: 100%;
  padding: var(--s2-5) var(--s2);
  border-bottom: 1px solid var(--rule);
  font-size: var(--text-sub);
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
  gap: var(--s-half);
  max-height: 260px;
  overflow-y: auto;
  border-top: 1px solid var(--rule);
}
.tag-choice {
  display: flex;
  align-items: center;
  gap: var(--s2-5);
  padding: var(--s2) var(--s-half);
  border-bottom: 1px solid var(--rule);
  font-size: var(--text-body-sm);
  color: var(--ink-2);
  cursor: pointer;
}
.tag-choice em {
  font-family: var(--font-mono);
  font-size: var(--text-label);
  font-style: normal;
  color: var(--ink-3);
}
.tag-choice .link {
  margin-left: auto;
  font-size: var(--text-caption);
}
</style>

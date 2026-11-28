<script setup lang="ts">
/** 「我是谁」。战略管方向，这里管身份。
 *
 * 三个刻意的取舍：
 * 1. 没有「设置页」的感觉 —— 改一处字段就是新增一版，所以每一处的改动都要
 *    配一句说明，页面上把这件事写在保存按钮旁边，而不是藏在弹窗里。
 * 2. 保存只提交**改过的字段**（`changedFields`）。PATCH 会合并进当前快照，
 *    多传没改的字段不会出错，但那版快照会看起来像动过它们，而快照是历史。
 * 3. 支柱可以改名/改权重/归档，但不能删。历史选题的 `fit_reason` 存的是
 *    支柱名字，删了它那些引用就指向虚空。
 */
import { AlertTriangle, Archive, Loader2, Plus, Save, UserRound } from 'lucide-vue-next'
import { computed, onMounted, ref, watch } from 'vue'

import { ipProfilesApi } from '@/api'
import { ApiError, errorMessage } from '@/api/client'
import type {
  ContentPillar,
  IpProfileDetail,
  IpProfileFields,
  IpProfileVersionHistoryItem,
} from '@/api/types'
import VersionHistory from '@/components/VersionHistory.vue'
import { formatDate } from '@/lib/format'
import type { HistoryVersion } from '@/lib/history'
import {
  PROFILE_FIELDS,
  PROFILE_FIELD_KEYS,
  changedFields,
  emptyDraft,
  toDraft,
  toSnapshot,
  validateDraft,
  type ProfileDraft,
  type ProfileFieldKey,
  type ProfileFieldSpec,
} from '@/lib/profile'
import { useToastStore } from '@/stores/toast'
import { useWorkspaceStore } from '@/stores/workspace'

const wss = useWorkspaceStore()
const toast = useToastStore()

const loading = ref(true)
const loadError = ref<string | null>(null)
const profile = ref<IpProfileDetail | null>(null)
const draft = ref<ProfileDraft>(emptyDraft())
const summary = ref('')
const saving = ref(false)
const versions = ref<IpProfileVersionHistoryItem[]>([])

const creating = ref(false)
const createName = ref('')
const createHeadline = ref('')
const createPositioning = ref('')

const pillars = ref<ContentPillar[]>([])
const newPillarName = ref('')
const newPillarWeight = ref('0.25')
const addingPillar = ref(false)
const pillarBusy = ref<string | null>(null)

/** 按后端顺序分组。用 Map 而不是对象：分组顺序就是用户读的顺序。 */
const fieldGroups = computed(() => {
  const groups = new Map<string, ProfileFieldSpec[]>()
  for (const spec of PROFILE_FIELDS) {
    const bucket = groups.get(spec.group) ?? []
    bucket.push(spec)
    groups.set(spec.group, bucket)
  }
  return [...groups.entries()].map(([name, fields]) => ({ name, fields }))
})

/** 只含改动字段。`voice` 不是合法 JSON 时返回 null —— 那时保存必须先被拦住。 */
const changes = computed<Record<string, unknown> | null>(() => {
  if (!profile.value) return null
  try {
    return changedFields(profile.value, draft.value)
  } catch {
    return null
  }
})
const changedKeys = computed(() => new Set(Object.keys(changes.value ?? {})))
const dirty = computed(() => changedKeys.value.size > 0)
const voiceInvalid = computed(() => profile.value !== null && changes.value === null)

const historyItems = computed<HistoryVersion[]>(() =>
  versions.value.map((item) => ({
    id: item.id,
    version_number: item.version_number,
    change_summary: item.change_summary,
    created_at: item.created_at,
    is_current: item.is_current,
    snapshot: item.snapshot,
  })),
)

function fieldChanged(key: ProfileFieldKey): boolean {
  return changedKeys.value.has(key)
}

async function load(): Promise<void> {
  const workspaceId = wss.currentId
  if (!workspaceId) return
  loading.value = true
  loadError.value = null
  try {
    const current = await ipProfilesApi.current(workspaceId)
    profile.value = current
    draft.value = toDraft(current)
    pillars.value = current.pillars
    summary.value = ''
    await loadVersions(current.id)
  } catch (err) {
    // 404 不是错误，是「还没建」。这两种状态在页面上长得完全不同。
    if (err instanceof ApiError && err.status === 404) {
      profile.value = null
      pillars.value = []
      versions.value = []
    } else {
      loadError.value = errorMessage(err)
    }
  } finally {
    loading.value = false
  }
}

async function loadVersions(profileId: string): Promise<void> {
  const workspaceId = wss.currentId
  if (!workspaceId) return
  try {
    versions.value = await ipProfilesApi.versions(workspaceId, profileId)
  } catch {
    // 历史读不到不该挡住编辑：它只是参考。
    versions.value = []
  }
}

async function create(): Promise<void> {
  const workspaceId = wss.currentId
  const name = createName.value.trim()
  if (!workspaceId || !name) return

  creating.value = true
  try {
    await ipProfilesApi.create(workspaceId, {
      display_name: name,
      headline: createHeadline.value.trim() || null,
      positioning: createPositioning.value.trim() || null,
    })
    createName.value = ''
    createHeadline.value = ''
    createPositioning.value = ''
    toast.push('档案已建立为 v1；之后每次修改都会新增一版', 'success')
    await load()
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    creating.value = false
  }
}

async function save(): Promise<void> {
  const workspaceId = wss.currentId
  const current = profile.value
  if (!workspaceId || !current) return

  const invalid = validateDraft(draft.value)
  if (invalid) {
    toast.push(invalid, 'error')
    return
  }
  if (!dirty.value) {
    toast.push('没有改动', 'error')
    return
  }
  if (!summary.value.trim()) {
    toast.push('写一句变更说明 —— 以后只有它能解释「这版为什么存在」', 'error')
    return
  }
  const payload = changes.value
  if (!payload) {
    toast.push('语气配置不是合法 JSON', 'error')
    return
  }

  saving.value = true
  try {
    const updated = await ipProfilesApi.patch(workspaceId, current.id, payload, summary.value.trim())
    profile.value = { ...updated, pillars: current.pillars }
    draft.value = toDraft(updated)
    summary.value = ''
    toast.push(`已保存为 v${updated.current_version_number}`, 'success')
    await loadVersions(updated.id)
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

function discard(): void {
  if (!profile.value) return
  draft.value = toDraft(profile.value)
  summary.value = ''
}

/** 「以某一版为底稿」：只载入编辑器，不写库；保存时按整体快照提交。 */
function useVersion(item: HistoryVersion): void {
  draft.value = toDraft(item.snapshot as unknown as IpProfileFields)
  summary.value = ''
  toast.push(`已载入 v${item.version_number}；保存会按这份快照生成新版本`, 'success')
}

/** 载入旧版后如果直接保存，PATCH 只会带上「和当前版不同的字段」，
 *  等于把旧版里那些字段搬回来 —— 语义正确。但用户可能想要的是「整份都回到那一版」，
 *  连当时是 null 的字段也一起回去。所以这条路径显式走整体提交。 */
async function saveSnapshot(): Promise<void> {
  const workspaceId = wss.currentId
  const current = profile.value
  if (!workspaceId || !current) return
  const invalid = validateDraft(draft.value)
  if (invalid) {
    toast.push(invalid, 'error')
    return
  }
  if (!summary.value.trim()) {
    toast.push('写一句变更说明 —— 以后只有它能解释「这版为什么存在」', 'error')
    return
  }
  saving.value = true
  try {
    const updated = await ipProfilesApi.addVersion(
      workspaceId,
      current.id,
      toSnapshot(draft.value),
      summary.value.trim(),
    )
    profile.value = { ...updated, pillars: current.pillars }
    draft.value = toDraft(updated)
    summary.value = ''
    toast.push(`已整体提交为 v${updated.current_version_number}`, 'success')
    await loadVersions(updated.id)
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    saving.value = false
  }
}

// ---------------- 内容支柱 ----------------

async function addPillar(): Promise<void> {
  const workspaceId = wss.currentId
  const current = profile.value
  const name = newPillarName.value.trim()
  if (!workspaceId || !current || !name) return

  const weight = Number(newPillarWeight.value)
  if (!Number.isFinite(weight) || weight < 0 || weight > 1) {
    toast.push('权重是 0 到 1 之间的小数', 'error')
    return
  }

  addingPillar.value = true
  try {
    const created = await ipProfilesApi.addPillar(workspaceId, current.id, { name, weight })
    pillars.value = [...pillars.value, created].sort((a, b) => Number(b.weight) - Number(a.weight))
    newPillarName.value = ''
    toast.push(`已加入支柱「${created.name}」`, 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    addingPillar.value = false
  }
}

/** 一个输入框改完就提交一次。失败时重新拉列表 —— 界面上那个值已经是错的，
 *  留在那里等于把用户的错觉持久化。 */
async function patchPillar(pillar: ContentPillar, body: Record<string, unknown>): Promise<void> {
  const workspaceId = wss.currentId
  const current = profile.value
  if (!workspaceId || !current) return

  pillarBusy.value = pillar.id
  try {
    const updated = await ipProfilesApi.updatePillar(workspaceId, current.id, pillar.id, body)
    pillars.value = pillars.value
      .map((item) => (item.id === updated.id ? updated : item))
      .sort((a, b) => Number(b.weight) - Number(a.weight))
  } catch (err) {
    toast.push(errorMessage(err), 'error')
    try {
      pillars.value = await ipProfilesApi.pillars(workspaceId, current.id)
    } catch {
      /* 连列表都读不回来就保持现状，用户刷新页面即可。 */
    }
  } finally {
    pillarBusy.value = null
  }
}

async function archivePillar(pillar: ContentPillar): Promise<void> {
  const workspaceId = wss.currentId
  const current = profile.value
  if (!workspaceId || !current) return

  pillarBusy.value = pillar.id
  try {
    await ipProfilesApi.archivePillar(workspaceId, current.id, pillar.id)
    pillars.value = pillars.value.filter((item) => item.id !== pillar.id)
    toast.push(`「${pillar.name}」已归档；选题不会再往这个方向推`, 'success')
  } catch (err) {
    toast.push(errorMessage(err), 'error')
  } finally {
    pillarBusy.value = null
  }
}

onMounted(() => void load())
watch(
  () => wss.currentId,
  () => {
    profile.value = null
    void load()
  },
)
</script>

<template>
  <div class="mx-auto max-w-[1180px] px-8 py-9 lg:px-10">
    <header class="mb-7 flex flex-wrap items-end justify-between gap-4">
      <div>
        <p class="eyebrow">IP Profile · 我是谁</p>
        <h1 class="display mt-2 text-[29px] leading-tight">档案是判断的起点，不是个人简介。</h1>
        <p class="mt-2.5 max-w-[680px] text-[13px] leading-relaxed text-ink-2">
          选题评分要知道「这对谁有用」，写作要知道「用什么口吻、什么身份说」。这些答案都在这里，
          所以改档案不是改设置 —— 每改一次就多一版快照，历史原样留着，谁也改不动它。
        </p>
      </div>
      <div class="text-right">
        <p class="eyebrow mb-1.5">版本</p>
        <p class="text-[12.5px] text-ink-2">
          <template v-if="profile">
            v{{ profile.current_version_number }} · {{ formatDate(profile.current_version.created_at) }}
          </template>
          <template v-else>还没有档案</template>
        </p>
      </div>
    </header>

    <div v-if="loading" class="flex items-center gap-2 py-10 text-[12.5px] text-muted">
      <Loader2 :size="13" class="animate-spin" /> 正在读取档案…
    </div>

    <div v-else-if="loadError" class="surface p-6">
      <p class="text-[13px] text-bad">{{ loadError }}</p>
      <button class="btn-ghost btn-sm mt-3" @click="load">重试</button>
    </div>

    <!-- 没有档案：这是唯一需要「建立」而不是「修改」的时刻 -->
    <section v-else-if="!profile" class="surface max-w-[620px] p-6">
      <p class="eyebrow">第一步</p>
      <p class="mt-2 text-[13px] leading-relaxed text-ink-2">
        一个工作区只有一份档案。先写下署名和一句话头衔，其余的可以之后再补 ——
        空着的字段不会让流程失败，但评分会少一个依据。
      </p>

      <div class="mt-4 space-y-3">
        <div>
          <label class="mb-1 block text-[11px] text-ink-2">姓名 / 署名 <span class="text-accent">*</span></label>
          <input
            v-model="createName"
            maxlength="100"
            placeholder="王志远"
            class="field"
            @keydown.enter="create"
          />
        </div>
        <div>
          <label class="mb-1 block text-[11px] text-ink-2">一句话头衔</label>
          <input v-model="createHeadline" maxlength="200" placeholder="独立开发者 / 长期写 AI 工具" class="field" />
        </div>
        <div>
          <label class="mb-1 block text-[11px] text-ink-2">定位</label>
          <textarea
            v-model="createPositioning"
            rows="2"
            placeholder="写给需要做判断的人：AI 落地与组织阻力"
            class="field resize-y"
          />
        </div>
      </div>

      <button class="btn-accent btn-sm mt-4" :disabled="creating || !createName.trim()" @click="create">
        <Loader2 v-if="creating" :size="12" class="animate-spin" />
        <UserRound v-else :size="12" />
        建立档案（v1）
      </button>
    </section>

    <div v-else class="grid gap-5 lg:grid-cols-[minmax(0,1fr)_296px]">
      <div class="min-w-0">
        <section class="surface p-5">
          <div class="mb-4 border-b border-line-soft pb-3">
            <h2 class="text-[15px] font-medium">{{ profile.display_name }}</h2>
            <p class="mt-1 text-[11.5px] text-muted">
              v{{ profile.current_version.version_number }} ·
              {{ profile.current_version.change_summary || '（未写说明）' }} ·
              {{ formatDate(profile.current_version.created_at) }}
            </p>
          </div>

          <p class="mb-4 flex items-start gap-2 rounded-md bg-paper px-3 py-2 text-[11.5px] leading-relaxed text-ink-2">
            <AlertTriangle :size="13" class="mt-0.5 shrink-0 text-warn" />
            <span>
              这份档案会进入选题评分与写作提示词。保存会新增一版，不会改动历史；
              标着「已改」的字段才会被提交 —— 没动过的字段不会在版本里留下痕迹。
            </span>
          </p>

          <div v-for="group in fieldGroups" :key="group.name" class="mb-5 last:mb-0">
            <p class="eyebrow mb-2">{{ group.name }}</p>
            <div class="space-y-3">
              <div v-for="spec in group.fields" :key="spec.key">
                <div class="mb-1 flex items-center gap-2">
                  <label class="text-[11.5px] text-ink-2">
                    {{ spec.label }}
                    <span v-if="spec.required" class="text-accent">*</span>
                  </label>
                  <span
                    v-if="fieldChanged(spec.key)"
                    class="rounded bg-warn-soft px-1.5 py-0.5 text-[10px] text-[#7a5a1e]"
                  >
                    已改
                  </span>
                </div>

                <input
                  v-if="spec.kind === 'text'"
                  v-model="draft[spec.key]"
                  :placeholder="spec.placeholder"
                  :maxlength="spec.key === 'display_name' ? 100 : 200"
                  class="field"
                />
                <textarea
                  v-else
                  v-model="draft[spec.key]"
                  :rows="spec.rows ?? 3"
                  :placeholder="spec.placeholder"
                  spellcheck="false"
                  class="field w-full resize-y"
                  :class="spec.kind === 'json' ? 'font-mono text-[11.5px] leading-relaxed' : 'leading-relaxed'"
                />

                <p v-if="spec.key === 'voice' && voiceInvalid" class="mt-1 text-[10.5px] text-bad">
                  这段不是合法 JSON 对象，保存会被拦下
                </p>
                <p v-else class="mt-1 text-[10.5px] leading-relaxed text-muted">{{ spec.hint }}</p>
              </div>
            </div>
          </div>

          <div class="mt-5 border-t border-line-soft pt-3">
            <label class="mb-1.5 block text-[11px] text-ink-2">
              变更说明 <span class="text-accent">*</span>
            </label>
            <input
              v-model="summary"
              maxlength="200"
              placeholder="这次改了什么，为什么改。例如：把读者从「开发者」收窄到「做技术决策的人」"
              class="field"
            />
            <div class="mt-3 flex flex-wrap items-center gap-2">
              <button
                class="btn-accent btn-sm"
                :disabled="saving || !dirty || voiceInvalid"
                @click="save"
              >
                <Loader2 v-if="saving" :size="12" class="animate-spin" />
                <Save v-else :size="12" />
                保存为 v{{ profile.current_version.version_number + 1 }}
              </button>
              <button class="btn-ghost btn-sm" :disabled="saving" @click="saveSnapshot">
                整份提交（含清空）
              </button>
              <button class="btn-ghost btn-sm" :disabled="!dirty" @click="discard">放弃改动</button>
              <span v-if="!dirty" class="text-[11px] text-muted">还没有改动</span>
            </div>
            <p class="mt-2 text-[10.5px] leading-relaxed text-muted">
              默认只提交改过的字段（删掉一句话就传 null）。要把整份档案连同「当时是空的那些字段」
              一起恢复成某个样子，用「整份提交」。
            </p>
          </div>
        </section>

        <!-- 内容支柱：选题按权重偏向这些方向 -->
        <section class="surface mt-4 p-5">
          <div class="mb-1 flex items-center justify-between">
            <p class="eyebrow">内容支柱</p>
            <span class="text-[10.5px] text-muted">按权重排序</span>
          </div>
          <p class="mb-3 text-[11.5px] leading-relaxed text-muted">
            选题会按权重偏向这些方向。归档等于「不再往这里推」，但它曾经存在过 ——
            历史选题的理由还指着它的名字。
          </p>

          <div v-if="!pillars.length" class="rounded-md border border-dashed border-line px-3 py-4 text-center text-[11.5px] text-muted">
            还没有支柱。没有支柱时选题完全自由，也就没有「偏题」这回事。
          </div>

          <ul v-else class="space-y-2">
            <li
              v-for="pillar in pillars"
              :key="pillar.id"
              class="rounded-md border border-line-soft bg-paper/60 px-3 py-2"
            >
              <div class="flex items-center gap-2">
                <input
                  :value="pillar.name"
                  maxlength="60"
                  class="min-w-0 flex-1 rounded border border-transparent bg-transparent px-1 py-0.5 text-[12.5px] text-ink outline-none hover:border-line focus:border-accent/50 focus:bg-white"
                  @change="
                    (event) =>
                      patchPillar(pillar, {
                        name: (event.target as HTMLInputElement).value.trim() || pillar.name,
                      })
                  "
                />
                <input
                  :value="Number(pillar.weight).toFixed(2)"
                  type="number"
                  min="0"
                  max="1"
                  step="0.05"
                  class="w-[62px] rounded border border-line/70 bg-white px-1 py-0.5 text-right text-[11px] text-ink-2 outline-none focus:border-accent/50"
                  title="权重 0–1"
                  @change="
                    (event) => {
                      const next = Number((event.target as HTMLInputElement).value)
                      if (!Number.isFinite(next) || next < 0 || next > 1) {
                        toast.push('权重是 0 到 1 之间的小数', 'error')
                        return
                      }
                      patchPillar(pillar, { weight: next })
                    }
                  "
                />
                <button
                  class="rounded p-1 text-muted transition hover:bg-bad-soft hover:text-bad disabled:opacity-40"
                  title="归档这个方向"
                  :disabled="pillarBusy === pillar.id"
                  @click="archivePillar(pillar)"
                >
                  <Loader2 v-if="pillarBusy === pillar.id" :size="12" class="animate-spin" />
                  <Archive v-else :size="12" />
                </button>
              </div>
              <input
                :value="pillar.description ?? ''"
                placeholder="一句话说明这条支柱写什么（可留空）"
                class="mt-1 w-full rounded border border-transparent bg-transparent px-1 py-0.5 text-[11.5px] text-ink-2 outline-none hover:border-line focus:border-accent/50 focus:bg-white"
                @change="
                  (event) =>
                    patchPillar(pillar, {
                      description: (event.target as HTMLInputElement).value.trim() || null,
                    })
                "
              />
            </li>
          </ul>

          <div class="mt-3 flex flex-wrap items-center gap-2">
            <input
              v-model="newPillarName"
              maxlength="60"
              placeholder="新支柱，例如「AI 工具实测」"
              class="field max-w-[260px]"
              @keydown.enter="addPillar"
            />
            <input
              v-model="newPillarWeight"
              type="number"
              min="0"
              max="1"
              step="0.05"
              class="w-[70px] rounded-md border border-line bg-white px-2 py-1.5 text-right text-[12px] text-ink outline-none focus:border-accent/50"
              title="权重 0–1"
            />
            <button
              class="btn-ghost btn-sm"
              :disabled="addingPillar || !newPillarName.trim()"
              @click="addPillar"
            >
              <Loader2 v-if="addingPillar" :size="12" class="animate-spin" />
              <Plus v-else :size="12" />
              添加
            </button>
          </div>
        </section>
      </div>

      <aside class="min-w-0">
        <VersionHistory
          :versions="historyItems"
          :order="PROFILE_FIELD_KEYS"
          empty-text="还没有版本记录。"
          footnote="「以此为底稿」只把旧快照载入编辑器，不写库 —— 保存才会生成新版本。"
          @use="useVersion"
        />

        <section class="surface mt-4 p-4">
          <p class="eyebrow mb-2">这份档案被谁读</p>
          <ul class="space-y-1.5 text-[11.5px] leading-relaxed text-ink-2">
            <li>· 选题评分：判断「这对我的读者有用吗」</li>
            <li>· 展开：候选方向要符合定位与差异</li>
            <li>· 写作：署名、口吻、以及哪些词不能用</li>
            <li>· 支柱：决定选题在几个方向之间怎么分配</li>
          </ul>
        </section>
      </aside>
    </div>
  </div>
</template>

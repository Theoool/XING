<script setup lang="ts">
/**
 * 命令面板：全站唯一全局入口。动词优先、双栏：左结果 / 右预览与键位。
 *
 * 键盘导航（↑↓ / Home / End / Enter）、选中态、aria-activedescendant 交给 cmdk-vue；
 * 显隐与焦点陷阱交给 reka-ui Dialog；进出动效由 motion-v 驱动（reka 的 forceMount +
 * AnimatePresence，与 BaseModal 同一套写法）；动作定义与过滤口径保持原样。
 */
import { CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandRoot } from 'cmdk-vue'
import { AnimatePresence, Motion } from 'motion-v'
import { DialogContent, DialogOverlay, DialogPortal, DialogRoot } from 'reka-ui'
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { listAssets } from '@/api'
import { listTopics } from '@/api/topics'
import type { Asset } from '@/api/types'
import type { Topic } from '@/api/topics'
import { useAppStore } from '@/stores/app'
import PalettePreview from './command-palette/PalettePreview.vue'

/** 面板里的一行。`key` 是 cmdk 的 item value（必须唯一），也是右栏预览的查表键。 */
interface Item {
  key: string
  group: string
  label: string
  desc: string
  kbd?: string
  run: () => void
}

const app = useAppStore()
const router = useRouter()

const query = ref('')
const assets = ref<Asset[]>([])
const topics = ref<Topic[]>([])

function close() {
  app.paletteOpen = false
  query.value = ''
}

function go(path: string) {
  close()
  void router.push(path)
}

const allItems = computed<Item[]>(() => {
  const acts: Item[] = [
    { key: 'new-topic', group: '动作', label: '新建选题', desc: '打开浮弹：方向 / 角度 / 读者 / 来源证据。', run: () => go('/topics?new=1') },
    { key: 'new-publish', group: '动作', label: '新建发布', desc: '选择资产与平台，在排字房后台创建发布任务。', run: () => go('/publishing?new=1') },
    { key: 'import', group: '动作', label: '导入资产', desc: '把文档、链接或旧稿收进资产库。', run: () => go('/library?import=1') },
    { key: 'ask', group: '动作', label: '问资产', desc: '不离开当前页，对资产库提问并得到可回溯的引用。', kbd: app.modKey('/'), run: () => { close(); app.openDrawer('ask') } },
    { key: 'agent', group: '动作', label: '唤起助手', desc: '不离开当前页，让助手读写资产并执行。', kbd: app.modKey('J'), run: () => { close(); app.openDrawer('agent') } },
    { key: 'theme', group: '动作', label: app.theme === 'light' ? '切换到墨夜主题' : '切换到留白主题', desc: '外观改动即时生效，可在设置里恢复。', run: () => { app.toggleTheme(); close() } },
    { key: 'focus', group: '动作', label: '打开快捷键速查', desc: '全部键盘语法与记法说明。', kbd: '?', run: () => { close(); app.helpOpen = true } },
  ]

  const nav: Item[] = [
    { key: 'nav-home', group: '前往', label: '今天', desc: '唯一聚合页：现在做哪个、为什么、点哪里。', kbd: 'G T', run: () => go('/') },
    { key: 'nav-discover', group: '前往', label: '发现', desc: '信号：推荐 / 热榜 / 追爆款 / 作者。', kbd: 'G D', run: () => go('/discover') },
    { key: 'nav-topics', group: '前往', label: '选题', desc: '判断：证据 / 调研 / 判断。', kbd: 'G S', run: () => go('/topics') },
    { key: 'nav-works', group: '前往', label: '创作', desc: '落笔：进行中的作品与工作流。', kbd: 'G W', run: () => go('/work') },
    { key: 'nav-library', group: '前往', label: '资产', desc: '沉淀：成稿 / 素材 / 知识条目 / 集合 / 回收站。', kbd: 'G L', run: () => go('/library') },
    { key: 'nav-publishing', group: '前往', label: '发布', desc: '交付：队列 / 审批 / 平台与设备。', kbd: 'G P', run: () => go('/publishing') },
    { key: 'nav-insight', group: '前往', label: '洞察', desc: '复盘：热点 / 画像 / 观点。', kbd: 'G I', run: () => go('/insight') },
    { key: 'nav-operations', group: '前往', label: '运营', desc: '治理：战略 / 审核 / 订阅源 / 决策。', kbd: 'G O', run: () => go('/operations') },
    { key: 'nav-settings', group: '前往', label: '设置', desc: '外观 / 模型与连接 / 账号 / 成员 / 任务记录。', run: () => go('/settings') },
  ]

  const assetHits: Item[] = assets.value.slice(0, 5).map((a) => ({
    key: `asset-${a.id}`,
    group: '资产',
    label: a.title,
    desc: `资产 · ${a.status ?? '草稿'}`,
    run: () => go(`/library/${a.id}`),
  }))
  const topicHits: Item[] = topics.value.slice(0, 5).map((t) => ({
    key: `topic-${t.id}`,
    group: '选题',
    label: t.title,
    desc: `选题 · ${t.status}`,
    run: () => go(`/topics/${t.id}`),
  }))
  return [...acts, ...nav, ...assetHits, ...topicHits]
})

/** 空查询只给「动作 4 条 + 前往 5 条」的快捷入口；有查询时全量参与过滤。 */
const visible = computed<Item[]>(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) {
    const quick = allItems.value.filter((i) => i.group === '动作').slice(0, 4)
    const navHome = allItems.value.filter((i) => i.group === '前往').slice(0, 5)
    return [...quick, ...navHome]
  }
  return allItems.value
    .filter((i) => `${i.label} ${i.desc} ${i.group}`.toLowerCase().includes(q))
    .slice(0, 22)
})

/** 按组归拢后渲染（组序跟随 visible 的顺序）。 */
const groups = computed(() => {
  const out: { label: string; items: Item[] }[] = []
  visible.value.forEach((item) => {
    const last = out[out.length - 1]
    if (last && last.label === item.group) last.items.push(item)
    else out.push({ label: item.group, items: [item] })
  })
  return out
})

function runItem(item: Item) {
  close()
  item.run()
}

function askInstead() {
  const q = query.value.trim()
  close()
  app.openDrawer('ask')
  if (q) setTimeout(() => window.dispatchEvent(new CustomEvent('desk:ask-prefill', { detail: q })), 60)
}

function onOpenChange(open: boolean) {
  if (!open) app.paletteOpen = false
}

/** 面板从上方 6px 落下、260ms 进入 / 160ms 退出；遮罩只淡入淡出。
 *  与 BaseModal 同一套曲线，取 signal.css 的 --ease-enter / --ease-exit。
 *  Motion 会用行内 transform 接管位移，所以水平居中（原本的 translateX(-50%)）也一并写进 x。 */
const EASE_ENTER = [0.16, 1, 0.3, 1] as const
const EASE_EXIT = [0.4, 0, 1, 1] as const
const scrimMotion = {
  initial: { opacity: 0 },
  animate: { opacity: 1, transition: { duration: 0.16, ease: EASE_ENTER } },
  exit: { opacity: 0, transition: { duration: 0.16, ease: EASE_EXIT } },
}
const panelMotion = {
  initial: { opacity: 0, y: -6, x: '-50%' },
  animate: { opacity: 1, y: 0, x: '-50%', transition: { duration: 0.26, ease: EASE_ENTER } },
  exit: { opacity: 0, y: -6, x: '-50%', transition: { duration: 0.16, ease: EASE_EXIT } },
}

watch(
  () => app.paletteOpen,
  async (open) => {
    if (!open) return
    query.value = ''
    const wsId = app.currentWorkspaceId
    if (wsId) {
      const [assetRows, topicRows] = await Promise.all([
        listAssets(wsId, { limit: 60 }).catch(() => []),
        listTopics(wsId, { limit: 100 }).catch(() => []),
      ])
      assets.value = assetRows
      topics.value = topicRows
    }
  },
)
</script>

<template>
  <DialogRoot :open="app.paletteOpen" @update:open="onOpenChange">
    <DialogPortal>
      <AnimatePresence>
        <DialogOverlay v-if="app.paletteOpen" key="palette-scrim" as-child force-mount class="palette-scrim">
          <Motion v-bind="scrimMotion" />
        </DialogOverlay>
        <DialogContent v-if="app.paletteOpen" key="palette" as-child force-mount aria-label="命令面板">
          <Motion class="palette" v-bind="panelMotion">
            <CommandRoot
              label="命令面板"
              :loop="true"
              :vim-bindings="false"
              @update:value="query = $event"
            >
              <div class="palette-input">
                <CommandInput
                  :value="query"
                  placeholder="要做什么？"
                  @update:value="query = $event"
                  @keydown.esc.prevent="close"
                />
                <span class="kbd">Esc</span>
              </div>
              <div class="palette-body">
                <CommandList class="pal-results">
                  <CommandGroup
                    v-for="g in groups"
                    :key="g.label"
                    :value="g.label"
                  >
                    <div class="pal-group-label">{{ g.label === '最近' ? '继续上次' : g.label }}</div>
                    <CommandItem
                      v-for="item in g.items"
                      :key="item.key"
                      class="pal-item"
                      :value="item.key"
                      :keywords="[item.label, item.desc, item.group]"
                      :on-select="() => runItem(item)"
                    >
                      <span class="pal-label">{{ item.label }}</span>
                      <span v-if="item.kbd" class="kbd">{{ item.kbd }}</span>
                    </CommandItem>
                  </CommandGroup>
                  <CommandEmpty class="pal-empty">
                    没有找到「{{ query }}」<br />
                    <button type="button" @click="askInstead">问资产：{{ query }} →</button>
                  </CommandEmpty>
                </CommandList>
                <PalettePreview :rows="visible.map((i) => ({ value: i.key, label: i.label, desc: i.desc, group: i.group }))" />
              </div>
            </CommandRoot>
          </Motion>
        </DialogContent>
      </AnimatePresence>
    </DialogPortal>
  </DialogRoot>
</template>

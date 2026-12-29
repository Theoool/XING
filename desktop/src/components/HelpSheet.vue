<script setup lang="ts">
import { X } from 'lucide-vue-next'

import { useAppStore } from '@/stores/app'

const app = useAppStore()
const props = defineProps<{ open: boolean }>()
const emit = defineEmits<{ 'update:open': [boolean] }>()

function close() {
  emit('update:open', false)
}
</script>

<template>
  <div v-if="props.open" class="help-wrap" @click.self="close">
    <div class="help-slip" role="dialog" aria-modal="true" aria-label="快捷键速查">
      <div style="display: flex; align-items: flex-start; justify-content: space-between; gap: var(--s4)">
        <div>
          <div class="help-title">快捷键</div>
          <div class="help-desc">{{ app.isMac ? '记法：⌘ 为 Command，⌥ 为 Option。' : '记法：Ctrl 为控制键，Alt 为 Alt 键。' }}按 Esc 关闭。</div>
        </div>
        <button class="icon-btn" aria-label="关闭快捷键速查" @click="close"><X :size="16" :stroke-width="1.5" /></button>
      </div>
      <div class="help-grid">
        <div class="help-group">
          <div class="gl">前往</div>
          <div class="help-row"><span>今天</span><span class="keys"><span class="kbd">G</span><span class="kbd">T</span></span></div>
          <div class="help-row"><span>发现</span><span class="keys"><span class="kbd">G</span><span class="kbd">D</span></span></div>
          <div class="help-row"><span>选题</span><span class="keys"><span class="kbd">G</span><span class="kbd">S</span></span></div>
          <div class="help-row"><span>创作</span><span class="keys"><span class="kbd">G</span><span class="kbd">W</span></span></div>
          <div class="help-row"><span>资产</span><span class="keys"><span class="kbd">G</span><span class="kbd">L</span></span></div>
          <div class="help-row"><span>发布 / 洞察 / 运营</span><span class="keys"><span class="kbd">G</span><span class="kbd">P</span><span class="kbd">I</span><span class="kbd">O</span></span></div>
        </div>
        <div class="help-group">
          <div class="gl">操作</div>
          <div class="help-row"><span>选中下一行 / 上一行</span><span class="keys"><span class="kbd">J</span><span class="kbd">K</span></span></div>
          <div class="help-row"><span>打开选中项</span><span class="keys"><span class="kbd">Enter</span></span></div>
          <div class="help-row"><span>勾选 / 取消勾选</span><span class="keys"><span class="kbd">X</span></span></div>
          <div class="help-row"><span>原位判断：推进 / 否决</span><span class="keys"><span class="kbd">1</span><span class="kbd">2</span></span></div>
          <div class="help-row"><span>撤销最近一次判断或删除</span><span class="keys"><span class="kbd">{{ app.modKey('Z') }}</span></span></div>
          <div class="help-row"><span>提交当前主操作</span><span class="keys"><span class="kbd">{{ app.modKey('Enter') }}</span></span></div>
        </div>
        <div class="help-group">
          <div class="gl">浮层</div>
          <div class="help-row"><span>命令面板</span><span class="keys"><span class="kbd">{{ app.modKey('K') }}</span></span></div>
          <div class="help-row"><span>问资产</span><span class="keys"><span class="kbd">{{ app.modKey('/') }}</span></span></div>
          <div class="help-row"><span>助手</span><span class="keys"><span class="kbd">{{ app.modKey('J') }}</span></span></div>
          <div class="help-row"><span>排字房任务浮纸</span><span class="keys"><span class="kbd">{{ app.altKey('T') }}</span></span></div>
          <div class="help-row"><span>聚焦查询行搜索</span><span class="keys"><span class="kbd">/</span></span></div>
          <div class="help-row"><span>逐层退出</span><span class="keys"><span class="kbd">Esc</span></span></div>
        </div>
        <div class="help-group">
          <div class="gl">编辑与窗口</div>
          <div class="help-row"><span>专注模式开 / 关</span><span class="keys"><span class="kbd">{{ app.modKey('.') }}</span></span></div>
          <div class="help-row"><span>展开 / 收起侧栏</span><span class="keys"><span class="kbd">{{ app.modKey('B') }}</span></span></div>
          <div class="help-row"><span>快捷键速查</span><span class="keys"><span class="kbd">?</span></span></div>
          <div class="help-row"><span>行内编辑保存 / 取消</span><span class="keys"><span class="kbd">Enter</span><span class="kbd">Esc</span></span></div>
        </div>
      </div>
    </div>
  </div>
</template>

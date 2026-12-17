import { nextTick, ref, type Ref } from 'vue'

/** 聊天滚动条：贴底时才自动跟随；用户往上翻看历史时绝不抢滚动。 */
export function useChatScroll(el: Ref<HTMLElement | null>) {
  /** 是否贴底（用户没有往上翻）。 */
  const pinned = ref(true)
  /** 没贴底时又有新内容到达 —— 界面据此显示「回到底部」。 */
  const hasNewBelow = ref(false)

  function measure() {
    const node = el.value
    if (!node) return
    const distance = node.scrollHeight - node.scrollTop - node.clientHeight
    pinned.value = distance < 64
    if (pinned.value) hasNewBelow.value = false
  }

  function _scroll(force = false) {
    const node = el.value
    if (!node) return
    if (!force && !pinned.value) {
      hasNewBelow.value = true
      return
    }
    node.scrollTop = node.scrollHeight
    pinned.value = true
    hasNewBelow.value = false
  }

  /** 内容增长时调用：贴底就跟随，翻到上面就看新内容提示。 */
  function scrollToBottom(force = false) {
    if (force) {
      pinned.value = true
      hasNewBelow.value = false
    }
    void nextTick(() => _scroll(force))
  }

  /** 切换会话 / 首屏：无条件定位到底部。 */
  function jumpToBottom() {
    pinned.value = true
    hasNewBelow.value = false
    void nextTick(() => {
      const node = el.value
      if (node) node.scrollTop = node.scrollHeight
    })
  }

  return { pinned, hasNewBelow, onScroll: measure, scrollToBottom, jumpToBottom }
}

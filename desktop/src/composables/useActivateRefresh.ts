import { onActivated } from 'vue'

/**
 * KeepAlive 视图重新激活时刷新数据。
 *
 * 首次激活（初始挂载、工作区切换重建）不触发：那时 onMounted / useQuery 已经取过数。
 * 之后再进入该视图才拉一次最新数据，避免缓存页面长期停在旧快照上。
 */
export function useActivateRefresh(refresh: () => unknown): void {
  let firstActivation = true
  onActivated(() => {
    if (firstActivation) {
      firstActivation = false
      return
    }
    void refresh()
  })
}

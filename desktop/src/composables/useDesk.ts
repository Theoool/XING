/** 书桌的「选择模型」与行级动作注册。
 *
 *  选中（selected）≠ 勾选（checked）：
 *  - 单击行 / J K = 选中：行底 --sheet-2 + 左侧 3px 朱砂竖线；
 *  - X = 勾选：行首出现方形勾选框，≥1 条时底部浮出批量条。
 *  这里用 DOM 记号而不是每页各自维护下标，是为了让任何 Ledger 页面
 *  只要给行加上 .ledger-row / .row-simple 就能直接获得同一套键盘语法。 */

export interface DeskRowHandlers {
  /** 1：对当前选中行执行主要判断（推进 / 调研 / 继续） */
  advance?: (id: string) => void
  /** 2：次要判断（否决 / 忽略） */
  veto?: (id: string) => void
  /** Enter：打开选中行（检查器 / 工作流） */
  open?: (id: string) => void
  /** ⌘Enter：提交当前页面的主操作 */
  submit?: () => void
  /** 批量条动作：勾选 ≥ 1 行时底部浮出 */
  batch?: Array<{ label: string; run: (ids: string[]) => void }>
  /** 受控勾选：页面用 useBatchSelection 管理状态时，X 键交给页面切换。 */
  toggleCheck?: (id: string) => void
  /** 受控勾选的已选数量，Esc 与批量条据此判断是否处于批量态。 */
  checkedCount?: () => number
  /** 清空受控勾选。 */
  clearChecks?: () => void
  /** 该页没有批量动作：X 键不产生勾选（避免留下点不掉的无主勾选框）。 */
  noBatch?: boolean
}

let handlers: DeskRowHandlers = {}

export function setDeskHandlers(h: DeskRowHandlers) {
  handlers = h
}

export function clearDeskHandlers() {
  handlers = {}
}

export function getDeskHandlers(): DeskRowHandlers {
  return handlers
}

let selEl: HTMLElement | null = null

export function visibleRows(): HTMLElement[] {
  const nodes = Array.from(
    document.querySelectorAll<HTMLElement>('.view.active .ledger-row, .view.active .row-simple'),
  )
  return nodes.filter((el) => el.offsetParent !== null && !el.hasAttribute('data-no-select'))
}

export function selectedRow(): HTMLElement | null {
  if (selEl && !document.body.contains(selEl)) selEl = null
  return selEl
}

export function selectedRowId(): string | null {
  return selectedRow()?.dataset.rowId ?? null
}

export function selectRow(el: HTMLElement, scroll = true) {
  if (selEl && selEl !== el) selEl.classList.remove('selected')
  selEl = el
  el.classList.add('selected')
  if (scroll) el.scrollIntoView({ block: 'nearest' })
}

export function clearSelection() {
  if (selEl) selEl.classList.remove('selected')
  selEl = null
}

export function moveSelection(delta: number) {
  const rows = visibleRows()
  if (!rows.length) return
  const cur = selEl ? rows.indexOf(selEl) : -1
  const next = cur < 0 ? (delta > 0 ? 0 : rows.length - 1) : Math.min(rows.length - 1, Math.max(0, cur + delta))
  selectRow(rows[next])
}

export function toggleCheckOnSelection() {
  if (handlers.noBatch) return
  const el = selectedRow()
  if (!el || !el.dataset.rowId) return
  if (handlers.toggleCheck) {
    handlers.toggleCheck(el.dataset.rowId)
    window.dispatchEvent(new CustomEvent('desk:checked-change'))
    return
  }
  const on = !el.classList.contains('checked')
  el.classList.toggle('checked', on)
  window.dispatchEvent(new CustomEvent('desk:checked-change'))
}

export function checkedCount(): number {
  if (handlers.checkedCount) return handlers.checkedCount()
  return checkedRows().length
}

export function checkedRows(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('.view.active .ledger-row.checked, .view.active .row-simple.checked'))
}

export function clearChecked() {
  if (handlers.clearChecks) {
    handlers.clearChecks()
    window.dispatchEvent(new CustomEvent('desk:checked-change'))
    return
  }
  for (const el of checkedRows()) el.classList.remove('checked')
  window.dispatchEvent(new CustomEvent('desk:checked-change'))
}

export function activateSelected() {
  const el = selectedRow()
  if (!el) return
  const id = el.dataset.rowId ?? ''
  if (handlers.open) {
    handlers.open(id)
    return
  }
  const inner = el.querySelector<HTMLElement>('[data-row-primary], .btn--inline')
  inner?.click()
}

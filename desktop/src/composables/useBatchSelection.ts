import { computed, ref, toValue, watch, type MaybeRefOrGetter } from 'vue'

/** 可批量管理的行：至少要有稳定 id。 */
export interface BatchRow {
  id: string
}

/**
 * 列表批量勾选状态。
 *
 * 勾选只对「当前看得见的行」生效：筛选、切页签或数据刷新后，已经不在
 * 可见列表里的 id 会自动清掉，避免批量动作作用到看不见的行上。
 * 默认取 row.id；没有扁平 id 的聚合行（例如作品用 run.id）可传 getId。
 */
export function useBatchSelection<T>(
  rows: MaybeRefOrGetter<readonly T[]>,
  getId: (row: T) => string = (row) => (row as BatchRow).id,
) {
  const selectedIds = ref<string[]>([])

  const visibleRows = computed<T[]>(() => [...toValue(rows)])
  const visibleIds = computed(() => new Set(visibleRows.value.map(getId)))
  const visibleCount = computed(() => visibleRows.value.length)
  const selectedSet = computed(() => new Set(selectedIds.value))
  const selectedCount = computed(() => selectedIds.value.length)
  const visibleSelectedCount = computed(
    () => visibleRows.value.filter((row) => selectedSet.value.has(getId(row))).length,
  )
  const allSelected = computed(
    () => visibleCount.value > 0 && visibleSelectedCount.value === visibleCount.value,
  )
  const someSelected = computed(
    () => visibleSelectedCount.value > 0 && !allSelected.value,
  )
  const selectedRows = computed(() =>
    visibleRows.value.filter((row) => selectedSet.value.has(getId(row))),
  )
  const hasSelection = computed(() => selectedCount.value > 0)

  watch(visibleIds, (ids) => {
    if (selectedIds.value.every((id) => ids.has(id))) return
    selectedIds.value = selectedIds.value.filter((id) => ids.has(id))
  })

  function isSelected(id: string): boolean {
    return selectedSet.value.has(id)
  }

  function toggle(id: string): void {
    if (selectedSet.value.has(id)) {
      selectedIds.value = selectedIds.value.filter((item) => item !== id)
    } else if (visibleIds.value.has(id)) {
      selectedIds.value = [...selectedIds.value, id]
    }
  }

  function toggleAll(): void {
    const visible = visibleRows.value.map(getId)
    if (allSelected.value) {
      const removing = new Set(visible)
      selectedIds.value = selectedIds.value.filter((id) => !removing.has(id))
      return
    }
    const merged = [...selectedIds.value]
    for (const id of visible) {
      if (!merged.includes(id)) merged.push(id)
    }
    selectedIds.value = merged
  }

  function clear(): void {
    if (!selectedIds.value.length) return
    selectedIds.value = []
  }

  return {
    selectedIds,
    selectedRows,
    visibleRows,
    visibleCount,
    selectedSet,
    selectedCount,
    visibleSelectedCount,
    allSelected,
    someSelected,
    hasSelection,
    isSelected,
    toggle,
    toggleAll,
    clear,
  }
}

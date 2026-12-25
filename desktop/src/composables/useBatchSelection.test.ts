import { computed, nextTick, ref } from 'vue'
import { describe, expect, it } from 'vitest'

import { useBatchSelection } from './useBatchSelection'

interface Row {
  id: string
  visible: boolean
}

describe('useBatchSelection', () => {
  it('toggles rows and selects only the currently visible list', async () => {
    const rows = ref<Row[]>([
      { id: 'a', visible: true },
      { id: 'b', visible: true },
      { id: 'c', visible: true },
    ])
    const visible = computed(() => rows.value.filter((row) => row.visible))
    const batch = useBatchSelection(visible)

    batch.toggle('a')
    expect(batch.selectedCount.value).toBe(1)
    expect(batch.isSelected('a')).toBe(true)

    // 不在当前可见列表里的 id 不允许被勾选。
    batch.toggle('hidden')
    expect(batch.selectedCount.value).toBe(1)

    batch.toggleAll()
    expect(batch.allSelected.value).toBe(true)
    expect(batch.selectedIds.value).toEqual(['a', 'b', 'c'])

    batch.toggleAll()
    expect(batch.selectedCount.value).toBe(0)
    expect(batch.allSelected.value).toBe(false)
  })

  it('drops selected ids that are filtered out of view', async () => {
    const rows = ref<Row[]>([
      { id: 'a', visible: true },
      { id: 'b', visible: true },
    ])
    const visible = computed(() => rows.value.filter((row) => row.visible))
    const batch = useBatchSelection(visible)

    batch.toggleAll()
    expect(batch.selectedIds.value).toEqual(['a', 'b'])

    rows.value = [
      { id: 'a', visible: true },
      { id: 'b', visible: false },
    ]
    await nextTick()
    expect(batch.selectedIds.value).toEqual(['a'])
    expect(batch.someSelected.value).toBe(false)
    expect(batch.visibleCount.value).toBe(1)
  })

  it('supports aggregate rows that expose an id through a getter', () => {
    const rows = ref([
      { run: { id: 'run-1' }, title: '第一篇' },
      { run: { id: 'run-2' }, title: '第二篇' },
    ])
    const batch = useBatchSelection(rows, (row) => row.run.id)

    batch.toggle('run-2')
    expect(batch.selectedIds.value).toEqual(['run-2'])
    expect(batch.selectedRows.value.map((row) => row.title)).toEqual(['第二篇'])

    batch.clear()
    expect(batch.hasSelection.value).toBe(false)
  })
})

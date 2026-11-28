/** 与键序无关的 JSON 文本。
 *
 * 两处用途，同一个理由：**同一个对象不该有两种写法**。
 * 1. 版本对比：PostgreSQL 的 jsonb 会按自己的规则重排键（先比长度再比字节），
 *    两版内容相同但键序不同时，逐行 diff 会凭空多出几行「改动」。
 * 2. 「这一项改没改」：`JSON.stringify` 受插入顺序影响，直接比较会把没动过的
 *    对象判成改动。
 *
 * 所以排序在这里做一次，而不是散落在各个调用点。
 */

function sortDeep(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortDeep)
  if (value && typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, item]) => item !== undefined)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .map(([key, item]) => [key, sortDeep(item)] as const)
    return Object.fromEntries(entries)
  }
  return value
}

export function stableStringify(value: unknown, indent = 2): string {
  return JSON.stringify(sortDeep(value), null, indent) ?? 'null'
}

/** 页面切换的进退场。
 *
 * 为什么不用 View Transitions API：它给的是整屏快照，没给共享元素时等于一次
 * 全屏交叉淡化 —— 侧栏、背景、滚动条都会被拍进快照里一起淡，闪一下反而更廉价。
 * 这里要的是"内容区换了一页"，其余不动，所以直接对内容区的顶层子元素做
 * transform + opacity，代价小也可控。
 *
 * 退场时间只有 90ms，且必须等它走完才允许路由提交 —— 否则新页面一挂载，
 * 旧节点就被移除了，退场根本看不见。
 */

import { DUR, EASE_EMPHASIS, reducedMotion } from './motion'
import type { RouteLocationNormalized } from 'vue-router'

let host: HTMLElement | null = null

/** 入场只有在「刚刚真的退场过」时才允许播。
 *  同一视图内的路由变化（写作台 → 成稿详情）不走退场，也就不会误播入场 ——
 *  否则会变成"只淡入不淡出"，页面反而闪一下。 */
let armed = false

/** 由 App.vue 在挂载时登记内容区容器。 */
export function bindPageHost(el: HTMLElement | null): void {
  host = el
}

/** 内容区的顶层元素。视图是 fragment 时会有多个，一起处理。 */
function layers(): HTMLElement[] {
  if (!host) return []
  return Array.from(host.children).filter(
    (node): node is HTMLElement => node instanceof HTMLElement,
  )
}

/** 同一个视图内部的路由变化（写作台 ↔ 成稿详情）不换页，不该放换页动画。
 *
 * 用路由上显式标注的 meta.view 判断，而不是比较组件对象：同一个组件被两条
 * 路由引用时，两条记录各自的 loader 是不同的函数实例，比较永远不相等。
 */
export function sameView(a: RouteLocationNormalized, b: RouteLocationNormalized): boolean {
  const left = a.meta.view
  const right = b.meta.view
  return typeof left === 'string' && left === right
}

/** 旧页面淡出。调用方必须 await，让路由延后提交。 */
export async function leavePage(): Promise<void> {
  const nodes = layers()
  if (!nodes.length) return
  armed = true
  // 减弱动态效果：不做淡出，直接把"允许入场"的许可交出去，
  // 由入场那一步补一个 150ms 的淡入。
  if (reducedMotion()) return
  await Promise.all(
    nodes.map((node) => {
      const anim = node.animate([{ opacity: 1 }, { opacity: 0 }], {
        duration: DUR.pageOut,
        easing: 'linear',
        fill: 'both',
      })
      // 被后续导航取消时不能 reject 到 await 外面去。
      return anim.finished.catch(() => undefined)
    }),
  )
}

/** 新页面入场。只做小幅上移 + 淡入：桌面端不需要"滑进来"。 */
export function enterPage(): void {
  if (!armed) return
  armed = false
  const nodes = layers()
  if (!nodes.length) return
  const reduce = reducedMotion()
  for (const node of nodes) {
    const anim = node.animate(
      reduce
        ? [{ opacity: 0 }, { opacity: 1 }]
        : [
            { opacity: 0, transform: 'translateY(6px)' },
            { opacity: 1, transform: 'none' },
          ],
      {
        duration: reduce ? DUR.reduced : DUR.pageIn,
        easing: reduce ? 'linear' : EASE_EMPHASIS,
        fill: 'both',
      },
    )
    // 结束后交还给真实样式：fill 会一直挂着一个 transform，虽然值是 none，
    // 但没必要让每页都常驻一条动画。
    anim.onfinish = () => anim.cancel()
  }
}

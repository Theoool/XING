/** 动效参数的单一来源。
 *
 * 两个理由：
 * 1. 时长散落在各处（200 / 150 / 420ms）会让同一个产品里的动作看起来不是一家人；
 * 2. 减弱动态效果如果只写在 CSS 里，由 JS 驱动的动画会整体漏掉 —— 而连续过渡
 *    必须测量起止矩形，只能写在 JS 里。
 *
 * 时长按规范折算到桌面端：手机端的三分之二，键盘触发时再短。桌面端本就不该
 * 有"满屏滑入"那种幅度。
 */

export const EASE_EMPHASIS = 'cubic-bezier(.32, .72, 0, 1)'
export const EASE_OUT = 'cubic-bezier(.16, 1, .3, 1)'

export const DUR = {
  /** 页面退场：只做淡出，位移留给入场。太长会显得"卡了一下"。 */
  pageOut: 90,
  /** 页面入场：位移幅度小（6px），桌面端要快。 */
  pageIn: 210,
  /** 卡片 → 抽屉：起点是卡片矩形，终点是整块面板。 */
  sheetIn: 320,
  /** 收起比展开快：用户已经知道结果，不需要再确认一次。 */
  sheetOut: 280,
  /** 面板内正文的淡入，接在位移过半之后。 */
  sheetContent: 140,
  scrimIn: 180,
  scrimOut: 160,
  /** 减弱动态效果下唯一保留的过渡：淡入淡出。 */
  reduced: 150,
} as const

/** 卡片圆角。抽屉要按缩放比反向补偿，否则展开过程中圆角会被"抹平"。 */
export const CARD_RADIUS = 10

export function reducedMotion(): boolean {
  if (typeof window === 'undefined' || !window.matchMedia) return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

export interface Box {
  x: number
  y: number
  w: number
  h: number
}

export function boxOf(el: Element): Box {
  const rect = el.getBoundingClientRect()
  return { x: rect.left, y: rect.top, w: rect.width, h: rect.height }
}

/** 元素当前的视觉变换（可能正处在上一段动画的半途）。 */
export function transformOf(el: Element): { scaleX: number; scaleY: number; x: number; y: number } {
  const value = getComputedStyle(el).transform
  if (!value || value === 'none') return { scaleX: 1, scaleY: 1, x: 0, y: 0 }
  const m = new DOMMatrixReadOnly(value)
  return { scaleX: m.a, scaleY: m.d, x: m.e, y: m.f }
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value))
}

/** 目标是否还在视口里。滚出屏幕的卡片不该再被"飞回去"。 */
export function inViewport(box: Box): boolean {
  const vh = window.innerHeight || 0
  const vw = window.innerWidth || 0
  return box.y + box.h > 0 && box.y < vh && box.x + box.w > 0 && box.x < vw
}

/* 响应式验收矩阵（调研稿 desktop/docs/RESPONSIVE_UI.md §5 的落地）：
 * 用本地 Chromium 打开构建产物，按视口矩阵逐路由检查横向裁切、浮层边界与 rail 抽屉行为，
 * 截图写到 .shots/responsive/。只用于设计走查，不参与打包。
 * 用法：npm run build && npm run preview（:4174），再 node scripts/responsive-matrix.cjs
 */
const { chromium } = require('playwright-core')
const path = require('node:path')
const os = require('node:os')
const fs = require('node:fs')

const exe = path.join(
  process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'),
  'ms-playwright',
  'chromium-1248',
  'chrome-win64',
  'chrome.exe',
)

const viewports = [
  { name: 'design', width: 1440, height: 920 },
  { name: 'min', width: 1080, height: 680 },
  { name: 'zoom125', width: 864, height: 544 },
  { name: 'zoom150', width: 720, height: 453 },
  { name: 'zoom200', width: 540, height: 340 },
  { name: 'browser768', width: 768, height: 1024 },
]

const routes = [
  ['home', '#/'],
  ['discover', '#/discover'],
  ['topics', '#/topics'],
  ['works', '#/work'],
  ['library', '#/library'],
  ['publishing', '#/publishing'],
  ['insight', '#/insight'],
  ['operations', '#/operations'],
  ['settings', '#/settings'],
]

const base = process.env.BASE || 'http://localhost:4174/'
const shotDir = path.join('.shots', 'responsive')
fs.mkdirSync(shotDir, { recursive: true })

/** 页面内的横向越界检测：排除放在 overflow-x:auto 容器里的合法滚动内容与已收起的 rail。 */
function auditPage() {
  const vw = window.innerWidth
  const vp = document.querySelector('.viewport')
  const offenders = []
  const scrollable = (el) => {
    for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
      const ox = getComputedStyle(p).overflowX
      if (ox === 'auto' || ox === 'scroll') return true
    }
    return false
  }
  for (const el of document.querySelectorAll('.viewport *')) {
    const cs = getComputedStyle(el)
    if (cs.display === 'none' || cs.visibility === 'hidden' || cs.opacity === '0') continue
    const r = el.getBoundingClientRect()
    if (r.width <= 0 || r.height <= 0) continue
    if (scrollable(el)) continue
    if (r.right > vw + 1 || r.left < -1) {
      offenders.push({
        tag: el.tagName.toLowerCase(),
        cls: (el.className && String(el.className).slice(0, 60)) || '',
        left: Math.round(r.left),
        right: Math.round(r.right),
      })
      if (offenders.length >= 8) break
    }
  }
  const closedRail = document.querySelector('.app.rail-collapsed .rail')
  const railVisible = closedRail ? closedRail.getBoundingClientRect().right > 1 : false
  return {
    vw,
    vpOverflow: vp ? vp.scrollWidth - vp.clientWidth : 0,
    docOverflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    railVisible,
    offenders,
  }
}

;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const failures = []
  let shots = 0

  for (const vp of viewports) {
    const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height } })
    const page = await context.newPage()

    // 先进入演示数据（每个 context 独立 localStorage）
    await page.goto(base + '#/', { waitUntil: 'domcontentloaded' })
    await page.waitForTimeout(900)
    const demo = page.getByRole('button', { name: /演示数据/ })
    if (await demo.count()) {
      await demo.click().catch(() => {})
      await page.waitForTimeout(700)
    }

    for (const [name, hash] of routes) {
      await page.goto(base + hash, { waitUntil: 'domcontentloaded' })
      await page.waitForTimeout(650)
      const audit = await page.evaluate(auditPage)
      const tag = `${vp.name}@${vp.width}x${vp.height}`
      const file = path.join(shotDir, `${name}@${vp.width}x${vp.height}.png`)
      await page.screenshot({ path: file })
      shots++
      const bad = audit.vpOverflow > 1 || audit.docOverflow > 1 || audit.railVisible || audit.offenders.length
      if (bad) {
        failures.push({
          route: `${name} ${tag}`,
          vpOverflow: audit.vpOverflow,
          docOverflow: audit.docOverflow,
          railVisible: audit.railVisible,
          offenders: audit.offenders,
        })
      }
      console.log(
        `${bad ? 'FAIL' : 'ok  '} ${name.padEnd(11)} ${tag.padEnd(22)} vp+${audit.vpOverflow} doc+${audit.docOverflow}` +
          (audit.offenders.length ? ` offenders=${JSON.stringify(audit.offenders)}` : ''),
      )
    }

    // rail 抽屉行为：窄屏下打开 -> 遮罩 + 焦点进入 -> Esc 关闭并归还焦点
    if (vp.width < 1024) {
      await page.goto(base + '#/', { waitUntil: 'domcontentloaded' })
      await page.waitForTimeout(500)
      const trigger = page.locator('.top-dir')
      if (await trigger.count()) {
        await trigger.click()
        await page.waitForTimeout(350)
        const open = await page.evaluate(() => ({
          open: document.querySelector('.app')?.classList.contains('rail-open') ?? false,
          scrim: Boolean(document.querySelector('.rail-scrim')),
          inRail: Boolean(document.querySelector('.rail')?.contains(document.activeElement)),
          railRight: Math.round(document.querySelector('.rail')?.getBoundingClientRect().right ?? 0),
        }))
        if (open.open && open.scrim && open.inRail) {
          await page.screenshot({ path: path.join(shotDir, `rail-open@${vp.width}x${vp.height}.png`) })
        }
        await page.keyboard.press('Escape')
        await page.waitForTimeout(300)
        const closed = await page.evaluate(() => ({
          open: document.querySelector('.app')?.classList.contains('rail-open') ?? false,
          scrim: Boolean(document.querySelector('.rail-scrim')),
          focusOnTrigger: document.activeElement?.classList.contains('top-dir') ?? false,
        }))
        const ok = open.open && open.scrim && open.inRail && open.railRight > 100 && !closed.open && !closed.scrim && closed.focusOnTrigger
        console.log(`${ok ? 'ok  ' : 'FAIL'} rail-drawer ${vp.name}@${vp.width}x${vp.height} ${JSON.stringify({ open, closed })}`)
        if (!ok) failures.push({ route: `rail-drawer ${vp.name}@${vp.width}x${vp.height}`, open, closed })
      }
    }

    await context.close()
  }

  await browser.close()
  console.log(`\n${shots} shots -> ${shotDir}`)
  if (failures.length) {
    console.log(`\n${failures.length} FAILURES:`)
    for (const f of failures) console.log(JSON.stringify(f))
    process.exit(1)
  }
  console.log('all responsive checks passed')
})()

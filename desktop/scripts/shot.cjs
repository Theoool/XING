/* 截图脚本：用本地 Chromium 打开构建产物，逐页截图。
 * 只用于设计走查，不参与打包。 */
const { chromium } = require('playwright-core')
const path = require('node:path')
const os = require('node:os')

const exe = path.join(
  process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'),
  'ms-playwright',
  'chromium-1248',
  'chrome-win64',
  'chrome.exe',
)

const pages = [
  ['home', '#/'],
  ['discover', '#/discover'],
  ['discover-asset', '#/discover?tab=asset'],
  ['hotlist', '#/hotlist'],
  ['topics', '#/topics'],
  ['works', '#/work'],
  ['work-detail', '#/work/run-demo-2'],
  ['library', '#/library'],
  ['library-knowledge', '#/library/knowledge'],
  ['insight-profile', '#/insight?tab=profile'],
  ['settings', '#/settings'],
]

;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
  const base = process.env.BASE || 'http://localhost:4174/'

  await page.goto(base + '#/', { waitUntil: 'networkidle' })
  await page.waitForTimeout(500)
  await page.screenshot({ path: '.shots/login.png' })

  const demo = page.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) {
    await demo.click()
    await page.waitForTimeout(600)
  }

  for (const [name, hash] of pages) {
    await page.goto(base + hash, { waitUntil: 'networkidle' })
    await page.waitForTimeout(700)
    await page.screenshot({ path: `.shots/${name}.png`, fullPage: false })
    console.log('shot', name)
  }

  // 深色主题
  await page.goto(base + '#/', { waitUntil: 'networkidle' })
  await page.evaluate(() => {
    document.documentElement.dataset.theme = 'dark'
  })
  await page.waitForTimeout(400)
  await page.screenshot({ path: '.shots/home-dark.png' })

  // 命令面板
  await page.keyboard.press('Control+k')
  await page.waitForTimeout(400)
  await page.screenshot({ path: '.shots/palette.png' })

  await browser.close()
})()

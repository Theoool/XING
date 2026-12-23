const { chromium } = require('playwright-core')
const path = require('node:path')
const os = require('node:os')
const exe = path.join(process.env.LOCALAPPDATA || path.join(os.homedir, 'AppData', 'Local'), 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
const base = 'http://localhost:4174/'
;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  await page.goto(base + '#/', { waitUntil: 'networkidle' }); await page.waitForTimeout(600)
  const demo = page.getByRole('button', { name: /演示数据|用演示/ })
  if (await demo.count()) { await demo.first().click(); await page.waitForTimeout(600) }
  for (const tab of ['strategy', 'review', 'rss', 'decisions', 'dashboard']) {
    await page.goto(`${base}#/operations?tab=${tab}`, { waitUntil: 'networkidle' }).catch(() => {})
    await page.waitForTimeout(700)
    await page.screenshot({ path: `.shots/v3/ops-${tab}.png` })
  }
  await page.goto(base + '#/discover', { waitUntil: 'networkidle' }); await page.waitForTimeout(600)
  await page.getByRole('button', { name: /筛选/ }).first().click(); await page.waitForTimeout(300)
  await page.screenshot({ path: '.shots/v3/x-filter.png' })
  await page.keyboard.press('Escape')
  await page.goto(base + '#/topics', { waitUntil: 'networkidle' }); await page.waitForTimeout(700)
  await page.keyboard.press('j'); await page.keyboard.press('x'); await page.waitForTimeout(300)
  await page.screenshot({ path: '.shots/v3/x-batch.png' })
  console.log('errors:', errors.slice(0, 5).join(' || ') || 'none')
  await browser.close()
})().catch((e) => { console.error(e); process.exit(1) })

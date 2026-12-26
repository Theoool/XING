const { chromium } = require('playwright-core')
const path = require('node:path')
const os = require('node:os')
const fs = require('node:fs')

const exe = path.join(process.env.LOCALAPPDATA || path.join(os.homedir, 'AppData', 'Local'), 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
const base = process.env.BASE || 'http://localhost:4174/'
const outDir = process.env.OUT || '.shots/v3'
fs.mkdirSync(outDir, { recursive: true })

const pages = (process.env.PAGES || 'home,discover,topics,work,library,publishing,insight,operations,settings,login').split(',')

;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
  await page.goto(base + '#/', { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)
  if (pages.includes('login')) { await page.screenshot({ path: `${outDir}/login.png` }) }
  const demo = page.getByRole('button', { name: /演示数据|用演示/ })
  if (await demo.count()) { await demo.first().click(); await page.waitForTimeout(900) }
  const map = { home: '#/', discover: '#/discover', topics: '#/topics', work: '#/work', library: '#/library', publishing: '#/publishing', insight: '#/insight', operations: '#/operations', settings: '#/settings' }
  for (const name of pages) {
    if (!map[name]) continue
    await page.goto(base + map[name], { waitUntil: 'networkidle' }).catch(() => {})
    await page.waitForTimeout(900)
    await page.screenshot({ path: `${outDir}/${name}.png` })
    console.log('shot', name)
  }
  if (errors.length) console.log('ERRORS:\n' + errors.slice(0, 15).join('\n'))
  await browser.close()
})().catch((e) => { console.error(e); process.exit(1) })

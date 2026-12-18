const { chromium } = require('playwright-core')
const path = require('node:path')
const os = require('node:os')
const exe = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
const base = 'http://localhost:5174/'
const pages = [
  ['home', '#/'],
  ['discover', '#/discover'],
  ['discover-asset', '#/discover?tab=asset'],
  ['hotlist', '#/hotlist'],
  ['topics', '#/topics'],
  ['works', '#/work'],
  ['library', '#/library'],
  ['library-knowledge', '#/library/knowledge'],
  ['insight-profile', '#/insight?tab=profile'],
  ['settings', '#/settings'],
  ['ask', '#/ask'],
  ['agent', '#/agent'],
  ['memory', '#/memory'],
  ['operations', '#/operations'],
]
;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 })
  const errors = []
  page.on('pageerror', e => errors.push('pageerror: ' + e.message))
  await page.goto(base + '#/', { waitUntil: 'domcontentloaded' })
  await page.waitForTimeout(1500)
  console.log('URL after load:', page.url())
  const title = await page.title()
  console.log('title:', title)
  const loginText = await page.locator('body').innerText().catch(()=> '')
  console.log('body snippet:', loginText.slice(0, 300).replace(/\n/g, ' | '))
  const demo = page.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) {
    await demo.click()
    await page.waitForTimeout(800)
    console.log('clicked demo')
  }
  const outDir = '.shots/audit-20261218'
  const fs = require('node:fs'); fs.mkdirSync(outDir, { recursive: true })
  for (const [name, hash] of pages) {
    try {
      await page.goto(base + hash, { waitUntil: 'domcontentloaded' })
      await page.waitForTimeout(1200)
      await page.screenshot({ path: `${outDir}/${name}.png`, fullPage: false })
      const txt = await page.locator('body').innerText()
      fs.writeFileSync(`${outDir}/${name}.txt`, txt)
      console.log('shot', name, 'len', txt.length)
    } catch (e) { console.log('fail', name, e.message) }
  }
  console.log('errors:', errors.slice(0, 10))
  await browser.close()
})()

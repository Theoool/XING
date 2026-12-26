const { chromium } = require('playwright-core')
const path = require('node:path')
const exe = path.join(process.env.LOCALAPPDATA, 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')

;(async () => {
  const b = await chromium.launch({ executablePath: exe, headless: true })
  const p = await b.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
  const errors = []
  p.on('pageerror', (e) => errors.push(e.message))

  await p.goto('http://localhost:4174/#/', { waitUntil: 'networkidle' })
  const demo = p.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) { await demo.click(); await p.waitForTimeout(500) }

  await p.goto('http://localhost:4174/#/studio', { waitUntil: 'networkidle' })
  await p.waitForTimeout(1200)
  await p.screenshot({ path: '.shots/studio-draft.png' })

  await p.locator('.stepper__item').nth(3).click()
  await p.waitForTimeout(400)
  await p.screenshot({ path: '.shots/studio-check.png' })

  await p.locator('.stepper__item').nth(4).click()
  await p.waitForTimeout(400)
  await p.screenshot({ path: '.shots/studio-variant.png' })

  await p.locator('.stepper__item').nth(1).click()
  await p.waitForTimeout(400)
  await p.screenshot({ path: '.shots/studio-brief.png' })

  await p.goto('http://localhost:4174/#/library', { waitUntil: 'networkidle' })
  await p.waitForTimeout(600)
  await p.locator('.list-row').first().click()
  await p.waitForTimeout(500)
  await p.screenshot({ path: '.shots/library-detail.png' })

  await p.getByRole('button', { name: /^导入/ }).first().click()
  await p.waitForTimeout(400)
  await p.screenshot({ path: '.shots/import-modal.png' })
  await p.keyboard.press('Escape')

  await p.goto('http://localhost:4174/#/studio?new=1', { waitUntil: 'networkidle' })
  await p.waitForTimeout(500)
  await p.screenshot({ path: '.shots/new-session.png' })

  console.log('errors', errors)
  await b.close()
})()

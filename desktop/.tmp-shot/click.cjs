const { chromium } = require('playwright-core')
const path = require('node:path')
const os = require('node:os')
const exe = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
const sleep = (ms) => new Promise(r => setTimeout(r, ms))
;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  page.on('pageerror', (e) => console.log('[pageerror]', e.message))
  page.on('response', (r) => { if (r.url().includes('/api/v1/creative')) console.log('[api]', r.status(), r.request().method(), r.url().replace('http://localhost:4174','')) })
  await page.goto('http://localhost:4174/#/', { waitUntil: 'networkidle' })
  await sleep(600)
  const email = page.locator('input[type=email]')
  if (await email.count()) {
    await email.fill('designer@xing-demo.com')
    await page.locator('input[type=password]').fill('XingDemo2026')
    await page.getByRole('button', { name: /^登录$/ }).click()
    await sleep(2500)
  }
  await page.goto('http://localhost:4174/#/studio', { waitUntil: 'networkidle' })
  await sleep(1500)
  const title = () => page.locator('.doc__title').innerText().catch(() => '(none)')
  const goal = () => page.locator('header .page-head__title').innerText().catch(() => '(none)')
  for (let round = 0; round < 2; round++) {
    const n = await page.locator('button.session').count()
    for (let i = 0; i < n; i++) {
      const before = page.url()
      const beforeTitle = await title()
      await page.locator('button.session').nth(i).click()
      await sleep(900)
      const after = page.url()
      const afterTitle = await title()
      const on = await page.locator('button.session.is-on').innerText().catch(() => '(none)')
      console.log(`r${round} click ${i}: url ${before.split('#')[1]} -> ${after.split('#')[1]} | title ${JSON.stringify(beforeTitle.slice(0,24))} -> ${JSON.stringify(afterTitle.slice(0,24))} | on ${JSON.stringify(on.replace(/\s+/g,' ').slice(0,20))}`)
    }
  }
  await page.screenshot({ path: '.tmp-shot/studio-after.png' })
  await browser.close()
})()

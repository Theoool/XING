const { chromium } = require('playwright-core')
const path = require('node:path')
const os = require('node:os')
const exe = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
const sleep = (ms) => new Promise(r => setTimeout(r, ms))
;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  page.on('pageerror', (e) => console.log('[pageerror]', e.message))
  page.on('response', (r) => { if (r.url().includes('/api/v1/') && r.request().method() !== 'GET') console.log('[api]', r.status(), r.request().method(), r.url().replace('http://localhost:4174','')) })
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
  await sleep(1200)
  await page.locator('button.session').nth(0).click()
  await sleep(1000)
  const btn = page.getByRole('button', { name: /用这些信号重新生成创意/ })
  console.log('retry button visible', await btn.isVisible())
  await btn.click()
  const started = Date.now()
  let last = ''
  while (Date.now() - started < 150000) {
    await sleep(3000)
    const text = await page.locator('.pane--center').innerText()
    const ideas = await page.locator('button.idea').count()
    const short = text.slice(0, 120).replace(/\s+/g, ' ')
    if (short !== last) { console.log(`[${Math.round((Date.now()-started)/1000)}s] ideas=${ideas} :: ${short}`); last = short }
    if (ideas > 0) break
    if (await page.getByText('上次生成没有通过机检：').count() && Date.now() - started > 20000) {
      // still the empty state after a retry -> keep waiting for a fresh failure message
    }
  }
  const ideas = await page.locator('button.idea').count()
  console.log('FINAL ideas=', ideas, 'url=', page.url().split('#')[1])
  console.log((await page.locator('.pane--center').innerText()).slice(0, 700))
  await page.screenshot({ path: '.tmp-shot/fix-retry.png' })
  await browser.close()
})()

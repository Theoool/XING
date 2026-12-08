const { chromium } = require('playwright-core')
const path = require('node:path')
const os = require('node:os')
const exe = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
const sleep = (ms) => new Promise(r => setTimeout(r, ms))
;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  page.on('pageerror', (e) => console.log('[pageerror]', e.message))
  await page.goto('http://localhost:4174/#/', { waitUntil: 'networkidle' })
  await sleep(600)
  const email = page.locator('input[type=email]')
  if (await email.count()) {
    await email.fill('designer@xing-demo.com')
    await page.locator('input[type=password]').fill('XingDemo2026')
    await page.getByRole('button', { name: /^登录$/ }).click()
    await sleep(2500)
  }
  await page.goto('http://localhost:4174/#/studio/01a24bf6-6a38-71db-8674-68084e508305', { waitUntil: 'networkidle' })
  await sleep(1200)
  await page.getByRole('button', { name: /用这些信号重新生成创意/ }).click()
  const started = Date.now()
  let ideas = 0
  while (Date.now() - started < 150000) {
    await sleep(3000)
    ideas = await page.locator('button.idea').count()
    const empty = await page.locator('.pane--center').innerText()
    console.log(`[${Math.round((Date.now()-started)/1000)}s] ideas=${ideas} status=${empty.slice(0,40).replace(/\s+/g,' ')}`)
    if (ideas > 0) break
    if (!/正在重新生成|正在挖/.test(await page.locator('body').innerText())) {
      if (Date.now() - started > 15000) break
    }
  }
  console.log('FINAL ideas=', ideas)
  console.log((await page.locator('.pane--center').innerText()).slice(0, 500))
  await page.screenshot({ path: '.tmp-shot/fix-retry2.png' })
  await browser.close()
})()

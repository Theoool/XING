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
  await page.goto('http://localhost:4174/#/studio', { waitUntil: 'networkidle' })
  await sleep(1500)
  // 1. empty session state
  await page.locator('button.session').nth(0).click()
  await sleep(1200)
  console.log('--- newest session center ---')
  console.log((await page.locator('.pane--center').innerText()).slice(0, 900))
  await page.screenshot({ path: '.tmp-shot/fix-empty.png' })

  // 2. click same row again (previously a silent no-op)
  await page.locator('button.session').nth(0).click()
  await sleep(900)
  console.log('same-row reload heading:', await page.locator('.doc__title').innerText().catch(()=> ''))

  // 3. rapid click: last click wins
  const n = await page.locator('button.session').count()
  for (let i = 0; i < n; i++) { await page.locator('button.session').nth(i).click({ noWaitAfter: true }); await sleep(60) }
  await sleep(1500)
  const lastGoal = (await page.locator('button.session').nth(n-1).innerText()).replace(/\s+/g,' ').slice(0,20)
  console.log('rapid: url', page.url().split('#')[1], '| heading', JSON.stringify((await page.locator('.doc__title').innerText().catch(()=> '')).slice(0,30)), '| last clicked', JSON.stringify(lastGoal))
  await page.screenshot({ path: '.tmp-shot/fix-rapid.png' })
  await browser.close()
})()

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
  await page.getByRole('button', { name: /采纳这个方向/ }).click()
  const started = Date.now()
  let last = ''
  while (Date.now() - started < 180000) {
    await sleep(3000)
    const text = (await page.locator('.pane--center').innerText()).slice(0, 90).replace(/\s+/g, ' ')
    const stage = await page.locator('.stepper .is-on, .stepper [aria-current]').count().catch(()=>0)
    const done = await page.locator('.doc__title').innerText().catch(()=> '')
    if (text !== last) { console.log(`[${Math.round((Date.now()-started)/1000)}s] ${text}`); last = text }
    const body = await page.locator('body').innerText()
    if (/初稿已生成|落为新资产/.test(body)) { console.log('DRAFT READY'); break }
    if (/采纳失败|写稿失败/.test(body) && Date.now()-started > 20000) { console.log('FAILED TEXT:', body.slice(0,300)); break }
  }
  console.log('--- final ---')
  console.log((await page.locator('.pane--center').innerText()).slice(0, 600))
  await page.screenshot({ path: '.tmp-shot/fix-adopt.png' })
  await browser.close()
})()

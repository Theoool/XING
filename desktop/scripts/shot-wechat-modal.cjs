/* 公众号排版弹窗走查：登录 → 资产库 → 第一篇 → 排版导出 */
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

;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const page = await browser.newPage({ viewport: { width: 1440, height: 940 }, deviceScaleFactor: 2 })
  page.on('console', (msg) => {
    if (msg.type() === 'error') console.log('console error:', msg.text())
  })

  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)

  const email = page.locator('input[type="email"]')
  if (await email.count()) {
    await email.fill('designer@xing-demo.com')
    await page.locator('input[type="password"]').fill('XingDemo2026')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForTimeout(1600)
  }

  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(1200)
  const rows = page.locator('.list-row')
  console.log('rows', await rows.count())
  if (await rows.count()) {
    await rows.first().click()
    await page.waitForTimeout(1000)
  }

  const exportBtn = page.getByRole('button', { name: '排版导出' })
  console.log('export buttons', await exportBtn.count())
  await exportBtn.first().click()
  await page.waitForSelector('.wechat-layout', { timeout: 10000 })
  await page.waitForTimeout(2500)
  await page.screenshot({ path: '.shots/wechat-modal-paper.png' })

  const tech = page.locator('.wechat-card', { hasText: '橙心' })
  if (await tech.count()) {
    await tech.click()
    await page.waitForTimeout(1800)
    await page.screenshot({ path: '.shots/wechat-modal-tech.png' })
  }
  console.log('done')
  await browser.close()
})()

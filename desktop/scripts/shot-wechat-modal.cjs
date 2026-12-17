/* 公众号排版弹窗走查：登录或演示模式 → 资产库 → 第一篇 → 排版导出 */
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
  await page.waitForTimeout(700)
  if (await page.locator('input[type="email"]').count()) {
    await page.locator('input[type="email"]').fill('designer@xing-demo.com')
    await page.locator('input[type="password"]').fill('XingDemo2026')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForTimeout(1500)
  }
  const demo = page.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) {
    await demo.click()
    await page.waitForTimeout(900)
  }
  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(900)
  await page.locator('.list-row').first().click()
  await page.waitForTimeout(700)

  await page.getByRole('button', { name: /排版导出/ }).click()
  await page.waitForSelector('.wx-layout', { timeout: 10000 })
  await page.waitForTimeout(1800)
  await page.screenshot({ path: '.shots/wechat-modal-paper.png' })

  const orange = page.locator('.theme-card', { hasText: '橙心' })
  if (await orange.count()) {
    await orange.click()
    await page.waitForTimeout(1400)
    await page.screenshot({ path: '.shots/wechat-modal-orange.png' })
  }
  console.log('done')
  await browser.close()
})()

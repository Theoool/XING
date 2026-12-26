/* 简报编辑 + 任务条的视觉与行为走查 */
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
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
  const base = process.env.BASE || 'http://localhost:4174/'
  const errors = []
  page.on('pageerror', (e) => errors.push(String(e)))

  await page.goto(base + '#/', { waitUntil: 'networkidle' })
  const demo = page.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) await demo.click()
  await page.waitForTimeout(500)

  await page.goto(base + '#/studio', { waitUntil: 'networkidle' })
  await page.waitForTimeout(800)

  // 进简报阶段
  await page.locator('.stepper__item').nth(1).click()
  await page.waitForTimeout(400)
  await page.screenshot({ path: '.shots/brief-read.png' })

  // 改一个字段 → 出现保存按钮
  const thesis = page.locator('.brief-field__v').nth(3)
  await thesis.click()
  await thesis.fill('签字失效的责任不在签字人，在没给签字人退路的那套流程。')
  await page.waitForTimeout(300)
  await page.screenshot({ path: '.shots/brief-dirty.png' })

  const saveBtn = page.getByRole('button', { name: /保存（/ })
  console.log('dirty save button:', await saveBtn.count())
  console.log('primary disabled:', await page.locator('.doc__actions .btn--primary').isDisabled())

  await saveBtn.click()
  await page.waitForTimeout(700)
  await page.screenshot({ path: '.shots/brief-saved.png' })
  const kicker = await page.locator('.doc__kicker').first().innerText()
  console.log('kicker:', kicker.replace(/\s+/g, ' '))
  console.log('still dirty:', await page.getByRole('button', { name: /保存（/ }).count())

  console.log('errors:', errors)
  await browser.close()
})()

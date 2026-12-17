/* 验证「平台变体 -> 贴图工坊 -> 编辑 -> 复制/下载 -> 保存到资产库」闭环 */
const { chromium } = require('playwright-core')
const path = require('node:path')
const os = require('node:os')
const fs = require('node:fs')

const exe = path.join(
  process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'),
  'ms-playwright',
  'chromium-1248',
  'chrome-win64',
  'chrome.exe',
)

async function enterDemo(page) {
  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(500)
  const demo = page.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) {
    await demo.click()
    await page.waitForTimeout(800)
  }
  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(600)
}

;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const context = await browser.newContext({
    viewport: { width: 1440, height: 940 },
    permissions: ['clipboard-read', 'clipboard-write'],
    acceptDownloads: true,
  })
  const page = await context.newPage()
  await enterDemo(page)
  await page.locator('.list-row').first().click()
  await page.waitForSelector('.inspector__tabs')
  await page.locator('.inspector__tabs button', { hasText: '变体' }).click()
  await page.waitForSelector('.variant-home')

  await page.locator('.variant-format', { hasText: '小红书贴图' }).click()
  await page.waitForSelector('.studio')
  const pages = await page.locator('.thumb').count()
  if (pages < 4) throw new Error(`贴图数量异常：${pages}`)

  await page.locator('.thumb').nth(1).click()
  const editorTitle = page.locator('.editor textarea').first()
  await editorTitle.fill('这是编辑后的判断标题')
  await page.waitForTimeout(150)
  if ((await editorTitle.inputValue()) !== '这是编辑后的判断标题') throw new Error('编辑器标题未更新')

  await page.locator('.template-option').nth(2).click()
  await page.getByRole('button', { name: /复制发布文案/ }).click()
  await page.waitForTimeout(300)
  const clipText = await page.evaluate(() => navigator.clipboard.readText())
  if (!clipText.trim()) throw new Error('发布文案没有进入剪贴板')

  await page.getByRole('button', { name: /复制当前图/ }).click()
  await page.waitForTimeout(500)
  const clipTypes = await page.evaluate(async () => (await navigator.clipboard.read())[0]?.types ?? [])
  if (!clipTypes.includes('image/png')) throw new Error(`剪贴板没有 PNG：${clipTypes.join(',')}`)

  const downloadPromise = page.waitForEvent('download', { timeout: 15000 })
  await page.getByRole('button', { name: /下载整套 ZIP/ }).click()
  const download = await downloadPromise
  const zipPath = await download.path()
  if (!zipPath || fs.statSync(zipPath).size < 100_000) throw new Error('贴图 ZIP 生成异常')

  await page.getByRole('button', { name: /保存到资产库/ }).click()
  await page.waitForTimeout(450)
  await page.keyboard.press('Escape')
  await page.waitForSelector('.variant-row')
  const savedTitle = (await page.locator('.variant-row strong').first().textContent()) ?? ''
  if (!savedTitle.includes('小红书贴图')) throw new Error(`分发包未保存：${savedTitle}`)

  console.log({ pages, clipTypes, zipBytes: fs.statSync(zipPath).size, savedTitle })
  console.log('social studio QA ok')
  await browser.close()
})().catch((error) => {
  console.error(error)
  process.exit(1)
})

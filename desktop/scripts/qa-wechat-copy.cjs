/* 验证「切换模板 -> 预览变化 -> 复制内联 HTML」整条链路 */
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

async function readClipboard(page) {
  return page.evaluate(async () => {
    const items = await navigator.clipboard.read()
    const item = items.find((row) => row.types.includes('text/html'))
    if (!item) return { html: '', types: items[0]?.types ?? [] }
    return { html: await (await item.getType('text/html')).text(), types: item.types }
  })
}

async function previewSignature(page) {
  return page.evaluate(() => {
    const frame = document.querySelector('.wechat-preview iframe')
    const doc = frame?.contentDocument
    const h2 = doc?.querySelector('h2')
    const style = h2 ? getComputedStyle(h2) : null
    return [
      frame?.getAttribute('srcdoc')?.length ?? 0,
      style ? style.borderBottomColor : '',
      style ? style.backgroundColor : '',
      doc?.querySelector('h1')?.textContent?.slice(0, 8) ?? '',
    ].join('|')
  })
}

;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const context = await browser.newContext({
    viewport: { width: 1440, height: 940 },
    permissions: ['clipboard-read', 'clipboard-write'],
  })
  const page = await context.newPage()

  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(700)
  if (await page.locator('input[type="email"]').count()) {
    await page.locator('input[type="email"]').fill('designer@xing-demo.com')
    await page.locator('input[type="password"]').fill('XingDemo2026')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForTimeout(1500)
  }
  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(900)
  await page.locator('.list-row').first().click()
  await page.waitForTimeout(700)
  await page.getByRole('button', { name: '排版导出' }).click()
  await page.waitForSelector('.wechat-layout')

  const defaultText = await previewSignature(page)
  await page.locator('.wechat-card', { hasText: '橙心' }).click()
  await page.waitForTimeout(500)
  const orangeText = await previewSignature(page)
  if (defaultText === orangeText) throw new Error('切换模板后预览没有变化')

  const h2Color = await page
    .frameLocator('.wechat-preview iframe')
    .locator('h2')
    .first()
    .evaluate((el) => getComputedStyle(el).borderBottomColor)
    .catch(() => '')
  console.log('h2 border', h2Color)

  await page.getByRole('button', { name: /复制到公众号/ }).click()
  await page.waitForTimeout(700)
  const orange = await readClipboard(page)

  await page.locator('.wechat-card', { hasText: '派' }).click()
  await page.waitForTimeout(500)
  await page.getByRole('button', { name: /复制到公众号/ }).click()
  await page.waitForTimeout(700)
  const pie = await readClipboard(page)

  await page.locator('.wechat-toggle input').uncheck()
  await page.waitForTimeout(400)
  await page.getByRole('button', { name: /复制到公众号/ }).click()
  await page.waitForTimeout(700)
  const noTitle = await readClipboard(page)

  const result = {
    previewChanged: defaultText !== orangeText,
    orangeTagged: orange.html.includes('data-wenyan-theme="orangeheart"'),
    pieTagged: pie.html.includes('data-wenyan-theme="pie"'),
    differentHtml: orange.html !== pie.html,
    inlineStyle: pie.html.includes('style="'),
    withTitleH1: orange.html.includes('<h1'),
    noTitleH1: noTitle.html.includes('<h1'),
    liSection: pie.html.includes('<li') ? pie.html.includes('<section>') : true,
  }
  console.log(result)
  if (
    !result.previewChanged ||
    !result.orangeTagged ||
    !result.pieTagged ||
    !result.differentHtml ||
    !result.inlineStyle ||
    !result.withTitleH1 ||
    result.noTitleH1
  ) {
    throw new Error('clipboard QA failed')
  }
  console.log('clipboard QA ok')
  await browser.close()
})()

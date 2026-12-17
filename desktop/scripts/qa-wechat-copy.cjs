/* 验证「切换模板 -> 预览变化 -> 复制内联图文 -> 仅复制文字」整条链路 */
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

async function readClipboardHtml(page) {
  return page.evaluate(async () => {
    const items = await navigator.clipboard.read()
    const item = items.find((row) => row.types.includes('text/html'))
    if (!item) return { html: '', types: items[0]?.types ?? [] }
    return { html: await (await item.getType('text/html')).text(), types: item.types }
  })
}

async function previewSignature(page) {
  return page.evaluate(() => {
    const frame = document.querySelector('.wx-phone iframe')
    const srcdoc = frame?.getAttribute('srcdoc') ?? ''
    return `${srcdoc.length}|${srcdoc.includes('orangeheart')}|${srcdoc.includes('data:image/png;base64')}`
  })
}

async function ensureApp(page) {
  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(600)
  const email = page.locator('input[type="email"]')
  if (await email.count()) {
    await email.fill('designer@xing-demo.com')
    await page.locator('input[type="password"]').fill('XingDemo2026')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForTimeout(1400)
  }
  const demo = page.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) {
    await demo.click()
    await page.waitForTimeout(900)
  }
  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(700)
}

;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  const context = await browser.newContext({
    viewport: { width: 1440, height: 940 },
    permissions: ['clipboard-read', 'clipboard-write'],
  })
  const page = await context.newPage()
  await ensureApp(page)
  if (!(await page.locator('.list-row').count())) throw new Error('资产库没有可测试的成稿')

  await page.locator('.list-row').first().click()
  await page.waitForSelector('.inspector__tabs')
  const articleTitle = (await page.locator('.inspector__title').textContent())?.trim() ?? ''
  await page.getByRole('button', { name: /排版导出/ }).click()
  await page.waitForSelector('.wx-layout')
  await page.waitForSelector('.wx-phone iframe')
  await page.waitForTimeout(500)

  const defaultSig = await previewSignature(page)
  await page.locator('.theme-card', { hasText: '橙心' }).click()
  await page.waitForTimeout(900)
  const orangeSig = await previewSignature(page)
  if (defaultSig === orangeSig) throw new Error('切换模板后预览没有变化')

  await page.getByRole('button', { name: /复制图文到公众号/ }).click()
  await page.waitForTimeout(800)
  const full = await readClipboardHtml(page)
  if (!full.html.includes('style="')) throw new Error('剪贴板 HTML 没有内联样式')
  if (full.html.includes('<style')) throw new Error('剪贴板 HTML 仍含有被微信丢弃的 style 标签')
  if (!full.html.includes('data:image/png;base64')) throw new Error('剪贴板 HTML 没有内嵌文中信息图')
  if (articleTitle && !full.html.includes(articleTitle.slice(0, 6))) throw new Error('剪贴板 HTML 不包含文章标题')

  const visualToggle = page.locator('.toggle-row', { hasText: '内嵌文中信息图' }).locator('input')
  await visualToggle.uncheck()
  await page.waitForTimeout(900)
  await page.getByRole('button', { name: /仅复制文字/ }).click()
  await page.waitForTimeout(700)
  const textOnly = await readClipboardHtml(page)
  if (textOnly.html.includes('data:image/png;base64')) throw new Error('仅复制文字仍带入了信息图')

  console.log({
    previewChanged: defaultSig !== orangeSig,
    inlineStyles: (full.html.match(/style="/g) || []).length,
    embeddedImages: (full.html.match(/data:image\/png;base64/g) || []).length,
    textOnlyImages: (textOnly.html.match(/data:image\/png;base64/g) || []).length,
  })
  console.log('wechat export QA ok')
  await browser.close()
})().catch((error) => {
  console.error(error)
  process.exit(1)
})

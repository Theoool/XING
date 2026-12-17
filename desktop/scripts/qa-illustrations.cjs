/* 防止「自动配图」和「文中信息图」再次分裂或互相覆盖。
 * 运行前需启动桌面端 dev server（默认 http://localhost:5174）。
 */
const { chromium } = require('playwright-core')
const os = require('node:os')
const path = require('node:path')

const exe =
  process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH ||
  path.join(
    process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'),
    'ms-playwright',
    'chromium-1248',
    'chrome-win64',
    'chrome.exe',
  )

async function login(page) {
  await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
  await page.waitForTimeout(600)
  if (await page.locator('input[type="email"]').count()) {
    await page.locator('input[type="email"]').fill('designer@xing-demo.com')
    await page.locator('input[type="password"]').fill('XingDemo2026')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await page.waitForTimeout(1400)
  }
}

;(async () => {
  const browser = await chromium.launch({ executablePath: exe, headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 980 } })
    await login(page)

    await page.goto('http://localhost:5174/#/library', { waitUntil: 'networkidle' })
    await page.waitForTimeout(900)
    await page.locator('.list-row').first().click()
    await page.waitForTimeout(500)

    const footerLabels = (await page.locator('.inspector__foot button').allTextContents()).map((x) => x.trim())
    if (!footerLabels.includes('文中信息图') || footerLabels.includes('配图')) {
      throw new Error(`资产库入口应收敛为「文中信息图」：${footerLabels.join(' / ')}`)
    }

    await page.getByRole('button', { name: '文中信息图', exact: true }).click()
    await page.waitForSelector('.article-visual-workspace', { timeout: 10000 })
    await page.waitForSelector('.visual-workspace', { timeout: 10000 })
    const tabs = await page.locator('.av-tab').allTextContents()
    if (!tabs.some((x) => x.includes('信息图')) || !tabs.some((x) => x.includes('自动配图'))) {
      throw new Error('文中信息图弹窗缺少 信息图 / 自动配图 切换')
    }

    await page.locator('.av-tab', { hasText: '自动配图' }).click()
    await page.waitForSelector('.illustration-panel', { timeout: 10000 })
    const autoCopy = await page.locator('.illustration-panel').innerText()
    if (!autoCopy.includes('先搜素材库') || !autoCopy.includes('自动配图')) {
      throw new Error('自动配图模式没有正常渲染')
    }

    await page.locator('.av-tab', { hasText: '信息图' }).click()
    await page.waitForSelector('.visual-workspace', { timeout: 10000 })
    const infoCopy = await page.locator('.visual-workspace').innerText()
    if (!infoCopy.includes('文中信息图')) throw new Error('信息图模式没有正常渲染')
    await page.locator('button[aria-label="关闭"]').last().click()
    await page.waitForTimeout(300)

    await page.goto('http://localhost:5174/#/work', { waitUntil: 'networkidle' })
    await page.waitForTimeout(1000)
    await page.locator('button.work-row', { hasText: '去终审' }).first().click()
    await page.waitForTimeout(1300)
    if (!(await page.getByRole('button', { name: '文中信息图', exact: true }).count())) {
      throw new Error('工作流缺少「文中信息图」入口')
    }
    if (await page.getByRole('button', { name: '配图', exact: true }).count()) {
      throw new Error('工作流仍然暴露了独立的「配图」入口')
    }
    if (!(await page.locator('.illustrated-body').count())) {
      throw new Error('成稿正文没有渲染 IllustratedBody')
    }
    await page.getByRole('button', { name: '文中信息图', exact: true }).click()
    await page.waitForSelector('.article-visual-workspace', { timeout: 10000 })
    if ((await page.locator('.av-tab').count()) !== 2) throw new Error('工作流弹窗缺少双模式切换')

    console.log({
      singleEntry: true,
      infoMode: true,
      autoIllustrationMode: true,
      mergedBody: true,
      workflowEntry: true,
    })
    console.log('illustration coexistence QA ok')
  } finally {
    await browser.close()
  }
})().catch((error) => {
  console.error(error)
  process.exitCode = 1
})

const { chromium } = require('playwright-core')
const path = require('node:path')
const exe = path.join(process.env.LOCALAPPDATA, 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')

;(async () => {
  const b = await chromium.launch({ executablePath: exe, headless: true })
  const p = await b.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
  const errors = []
  p.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
  p.on('pageerror', (e) => errors.push('PAGEERROR ' + e.message))

  await p.goto('http://localhost:4174/#/', { waitUntil: 'networkidle' })
  await p.fill('input[type=email]', 'designer@xing-demo.com')
  await p.fill('input[type=password]', 'XingDemo2026')
  await p.getByRole('button', { name: /^登录/ }).click()
  await p.waitForTimeout(2500)
  await p.screenshot({ path: '.shots/live-home.png' })
  console.log('url after login:', p.url())
  console.log('demo badge:', await p.locator('.chip--warn', { hasText: '演示数据' }).count())
  console.log('user:', await p.locator('.rail__user').innerText())

  // 打开创作台并切换阶段
  await p.goto('http://localhost:4174/#/studio', { waitUntil: 'networkidle' })
  await p.waitForTimeout(1200)
  await p.screenshot({ path: '.shots/live-studio.png' })

  console.log('errors:', errors.slice(0, 6))
  await b.close()
})()

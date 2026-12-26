const { chromium } = require('playwright-core')
const path = require('node:path')
const exe = path.join(process.env.LOCALAPPDATA, 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
;(async () => {
  const b = await chromium.launch({ executablePath: exe, headless: true })
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } })
  const errors=[]; p.on('pageerror',e=>errors.push(e.message))
  await p.goto('http://localhost:4174/#/', { waitUntil: 'networkidle' })
  // forgot
  const forgot = p.getByRole('button', { name: /忘记密码/ }); if (await forgot.count()) { await forgot.click(); await p.waitForTimeout(200) }
  console.log('forgot h2', await p.locator('.auth__title').innerText())
  await p.fill('input[type=email]', 'audit@example.com')
  await p.getByRole('button', { name: /发送重置邮件/ }).click(); await p.waitForTimeout(500)
  // reset via query
  await p.goto('http://localhost:4174/#/?reset=demo-token-12345', { waitUntil: 'networkidle' }); await p.waitForTimeout(300)
  console.log('reset h2', await p.locator('.auth__title').innerText())
  await p.fill('input[type=password]', 'NewPass2026')
  await p.getByRole('button', { name: /设置新密码/ }).click(); await p.waitForTimeout(500)
  // verify via query
  await p.goto('http://localhost:4174/#/?verify=demo-token-12345', { waitUntil: 'networkidle' }); await p.waitForTimeout(300)
  console.log('verify h2', await p.locator('.auth__title').innerText())
  await p.getByRole('button', { name: /验证邮箱/ }).click(); await p.waitForTimeout(500)
  console.log('errors', errors)
  await b.close()
})()

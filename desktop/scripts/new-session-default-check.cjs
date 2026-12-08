const { chromium } = require('playwright-core')
const path = require('node:path')
const exe = path.join(process.env.LOCALAPPDATA, 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
;(async () => {
  const b = await chromium.launch({ executablePath: exe, headless: true })
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } })
  const errors=[]; p.on('pageerror',e=>errors.push(e.message))
  // Live empty workspace
  await p.goto('http://localhost:4174/#/', { waitUntil: 'networkidle' })
  const login=p.getByRole('button',{name:/^登录/}); if(await login.count()){await p.fill('input[type=email]','designer@xing-demo.com');await p.fill('input[type=password]','XingDemo2026');await login.click();await p.waitForTimeout(1500)}
  await p.goto('http://localhost:4174/#/studio?new=1',{waitUntil:'networkidle'}); await p.waitForTimeout(500)
  console.log('live modal', await p.locator('.modal').count())
  console.log('live toast', await p.locator('.toast').innerText().catch(()=>'none'))
  // Demo mode
  await p.goto('http://localhost:4174/#/',{waitUntil:'networkidle'})
  const demo=p.getByRole('button',{name:/用演示数据看看/}); if(await demo.count()){await demo.click();await p.waitForTimeout(400)}
  await p.goto('http://localhost:4174/#/studio?new=1',{waitUntil:'networkidle'}); await p.waitForTimeout(500)
  const checked=await p.locator('.picker__row input[type=checkbox]:checked').count()
  console.log('demo checked assets',checked)
  console.log('errors',errors)
  await b.close()
})()

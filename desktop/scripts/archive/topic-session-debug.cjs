const { chromium } = require('playwright-core')
const path = require('node:path')
const exe = path.join(process.env.LOCALAPPDATA, 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
const topic='01a24bf5-1923-74cd-9a64-b946aa36058d'
;(async () => {
  const b = await chromium.launch({ executablePath: exe, headless: true })
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } })
  const errors=[]; p.on('pageerror',e=>errors.push('PAGEERR '+e.message)); p.on('console',m=>{if(m.type()==='error')errors.push('CONSOLE '+m.text())})
  await p.goto('http://localhost:4174/#/', { waitUntil: 'networkidle' })
  const login=p.getByRole('button',{name:/^登录/}); if(await login.count()){await p.fill('input[type=email]','designer@xing-demo.com');await p.fill('input[type=password]','XingDemo2026');await login.click();await p.waitForTimeout(1500)}
  await p.goto(`http://localhost:4174/#/studio?new=1&topic=${topic}&goal=${encodeURIComponent('从选题开创作')}`,{waitUntil:'networkidle'}); await p.waitForTimeout(5000)
  console.log('modal',await p.locator('.modal').count(),'overlay',await p.locator('.modal-overlay').count())
  console.log((await p.locator('body').innerText()).slice(-800).replace(/\s+/g,' '))
  console.log('errors',errors.slice(0,10))
  await b.close()
})()

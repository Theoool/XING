const { chromium } = require('playwright-core')
const path = require('node:path')
const exe = path.join(process.env.LOCALAPPDATA, 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
;(async () => {
  const b = await chromium.launch({ executablePath: exe, headless: true })
  const p = await b.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
  const errors = []
  p.on('pageerror', e => errors.push('PAGEERROR ' + e.message))
  p.on('console', m => { if (m.type() === 'error') errors.push('CONSOLE ' + m.text()) })
  await p.goto('http://localhost:4174/#/', { waitUntil: 'networkidle' })
  const demo = p.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) { await demo.click(); await p.waitForTimeout(500) }
  const routes = [
    ['topics','#/topics'],['ask','#/ask'],['strategy','#/operations?tab=strategy'],['review','#/operations?tab=review'],['rss','#/operations?tab=rss'],['decisions','#/operations?tab=decisions'],['dashboard','#/operations?tab=dashboard'],['knowledge','#/library/knowledge'],['revise','#/revise/a-1'],['account','#/settings?tab=account'],['workspace','#/settings?tab=workspace'],['capabilities','#/settings?tab=capabilities'],['tasks','#/settings?tab=tasks']
  ]
  for (const [name, hash] of routes) {
    await p.goto('http://localhost:4174/' + hash, { waitUntil: 'networkidle' })
    await p.waitForTimeout(700)
    await p.screenshot({ path: `.shots/full-${name}.png` })
    console.log(name, (await p.locator('body').innerText()).slice(0, 60).replace(/\s+/g,' '))
  }
  console.log('errors', errors.slice(0, 20))
  await b.close()
})()

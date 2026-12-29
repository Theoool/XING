const { chromium } = require('playwright-core')
const path = require('node:path'); const os = require('node:os')
const exe = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(),'AppData','Local'),'ms-playwright','chromium-1248','chrome-win64','chrome.exe')
;(async () => {
  const b = await chromium.launch({ executablePath: exe, headless: true })
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } })
  await p.goto('http://localhost:4174/', { waitUntil: 'networkidle' }); await p.waitForTimeout(400)
  const demo = p.getByRole('button', { name: /试用演示数据/ })
  if (await demo.count()) { await demo.click(); await p.waitForTimeout(900) }

  // Settings page inputs
  await p.goto('http://localhost:4174/#/settings', { waitUntil: 'networkidle' }); await p.waitForTimeout(900)
  const inputs = await p.locator('input:not([type=hidden])').count()
  console.log('settings inputs:', inputs)
  const first = p.locator('input:not([type=hidden])').first()
  const box = await first.boundingBox().catch(()=>null)
  console.log('first input box:', JSON.stringify(box))
  if (box) {
    const el = await p.evaluate(() => {
      const i = document.querySelector('input:not([type=hidden])')
      const r = i.getBoundingClientRect()
      const top = document.elementFromPoint(r.x + 5, r.y + 5)
      return { tag: top?.tagName, cls: top?.className, disabled: i.disabled, readOnly: i.readOnly }
    })
    console.log('elementFromPoint:', JSON.stringify(el))
  }
  await first.click().catch(e=>console.log('click err', e.message.slice(0,100)))
  await p.keyboard.type('hello')
  console.log('typed:', await first.inputValue().catch(()=>'n/a'))
  await b.close()
})()

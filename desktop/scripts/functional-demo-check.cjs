const { chromium } = require('playwright-core')
const path = require('node:path')
const exe = path.join(process.env.LOCALAPPDATA, 'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
;(async () => {
  const b = await chromium.launch({ executablePath: exe, headless: true })
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } })
  const errors = []
  p.on('pageerror', e => errors.push('PAGEERROR ' + e.message))
  p.on('console', m => { if (m.type()==='error') errors.push('CONSOLE ' + m.text()) })
  await p.goto('http://localhost:4174/#/', { waitUntil: 'networkidle' })
  const demo = p.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) { await demo.click(); await p.waitForTimeout(500) }

  // Ask
  await p.goto('http://localhost:4174/#/ask', { waitUntil: 'networkidle' }); await p.waitForTimeout(400)
  await p.getByRole('button', { name: /新建问答/ }).click()
  await p.locator('input[placeholder*="AI 采用率"]').fill('演示新问答')
  await p.getByRole('button', { name: /创建并打开/ }).click(); await p.waitForTimeout(400)
  await p.locator('.composer textarea').fill('演示提问')
  await p.getByRole('button', { name: /^发送$/ }).click(); await p.waitForTimeout(600)
  console.log('ask messages', await p.locator('.msg').count())
  await p.keyboard.press('Escape')

  // Topics
  await p.goto('http://localhost:4174/#/topics', { waitUntil: 'networkidle' }); await p.waitForTimeout(500)
  await p.getByRole('button', { name: /选定这条/ }).click(); await p.waitForTimeout(300)
  await p.getByRole('button', { name: /确认选定/ }).click(); await p.waitForTimeout(500)
  console.log('topic toast', await p.locator('.toast').count().catch(()=>0))
  await p.keyboard.press('Escape')

  // Strategy
  await p.goto('http://localhost:4174/#/operations?tab=strategy', { waitUntil: 'networkidle' }); await p.waitForTimeout(400)
  await p.getByRole('button', { name: /^新建$/ }).click()
  await p.locator('.modal input.input').first().fill('演示战略')
  await p.getByRole('button', { name: /^创建$/ }).last().click(); await p.waitForTimeout(500)
  await p.keyboard.press('Escape')

  // Review
  await p.goto('http://localhost:4174/#/operations?tab=review', { waitUntil: 'networkidle' }); await p.waitForTimeout(400)
  const pass = p.getByRole('button', { name: /通过/ }); if (await pass.count()) { await pass.click(); await p.waitForTimeout(400) }
  await p.keyboard.press('Escape')

  // RSS
  await p.goto('http://localhost:4174/#/operations?tab=rss', { waitUntil: 'networkidle' }); await p.waitForTimeout(400)
  await p.getByRole('button', { name: /添加源/ }).click()
  await p.locator('.modal input.input').nth(0).fill('演示 RSS')
  await p.locator('.modal input.input').nth(2).fill('https://example.com/demo.xml')
  await p.getByRole('button', { name: /^保存$/ }).last().click(); await p.waitForTimeout(500)
  await p.keyboard.press('Escape')

  // Decision
  await p.goto('http://localhost:4174/#/operations?tab=decisions', { waitUntil: 'networkidle' }); await p.waitForTimeout(400)
  await p.getByRole('button', { name: /^记录$/ }).click()
  await p.locator('.modal input.input').nth(1).fill('演示决策')
  await p.getByRole('button', { name: /^记录$/ }).last().click(); await p.waitForTimeout(500)
  await p.keyboard.press('Escape')

  // Knowledge
  await p.goto('http://localhost:4174/#/library/knowledge', { waitUntil: 'networkidle' }); await p.waitForTimeout(400)
  await p.locator('.knowledge-detail input.input').first().fill('演示知识标题')
  await p.getByRole('button', { name: /^保存$/ }).click(); await p.waitForTimeout(400)

  // Account
  await p.goto('http://localhost:4174/#/settings?tab=account', { waitUntil: 'networkidle' }); await p.waitForTimeout(400)
  await p.getByRole('button', { name: /保存资料/ }).click(); await p.waitForTimeout(400)

  // Workspace
  await p.goto('http://localhost:4174/#/settings?tab=workspace', { waitUntil: 'networkidle' }); await p.waitForTimeout(300)
  await p.getByRole('button', { name: /保存名称/ }).click(); await p.waitForTimeout(400)

  // Capabilities
  await p.goto('http://localhost:4174/#/settings?tab=capabilities', { waitUntil: 'networkidle' }); await p.waitForTimeout(500)
  await p.getByRole('button', { name: /^运行$/ }).first().click(); await p.waitForTimeout(300)
  console.log('skill modal', await p.locator('.modal').count())
  await p.keyboard.press('Escape')

  // Tasks
  await p.goto('http://localhost:4174/#/settings?tab=tasks', { waitUntil: 'networkidle' }); await p.waitForTimeout(500)
  const trail = p.getByRole('button', { name: /取证/ }).first(); if (await trail.count()) { await trail.click(); await p.waitForTimeout(400); console.log('trail modal', await p.locator('.modal').count()) }
  await p.keyboard.press('Escape')

  console.log('errors', errors.slice(0, 20))
  await b.close()
})()

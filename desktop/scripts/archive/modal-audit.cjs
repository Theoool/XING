const { chromium } = require('playwright-core')
const path = require('node:path'); const os = require('node:os')
const exe = path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'),
  'ms-playwright', 'chromium-1248', 'chrome-win64', 'chrome.exe')
const BASE = process.env.BASE || 'http://localhost:5174/'

// [页面 hash, 触发按钮精确名, 说明]
const CASES = [
  ['#/studio', '新建', '新建创作'],
  ['#/library', '导入', '导入资产'],
  ['#/topics', '新建调研', '新建选题调研'],
  ['#/topics', '选定这条', '选定选题'],
  ['#/topics', '拒绝', '拒绝选题'],
  ['#/ask', '新建问答', '新建问答'],
  ['#/operations', '新建', '新建战略'],
  ['#/library', '导出', '导出'],
]

const nModal = (p) => p.locator('.overlay').count()

async function closeByX(p) {
  const btn = p.locator('.overlay .modal__head .icon-btn').first()
  if (!(await btn.count())) return 'no-btn'
  await btn.click({ timeout: 2500 }).catch(() => {})
  await p.waitForTimeout(400)
  return (await nModal(p)) === 0 ? 'ok' : 'FAIL'
}
async function closeByEsc(p) {
  await p.keyboard.press('Escape')
  await p.waitForTimeout(400)
  return (await nModal(p)) === 0 ? 'ok' : 'FAIL'
}
async function closeByOverlay(p) {
  const box = await p.locator('.overlay').boundingBox()
  if (!box) return 'no-box'
  await p.mouse.click(box.x + 10, box.y + box.height - 10)
  await p.waitForTimeout(400)
  return (await nModal(p)) === 0 ? 'ok' : 'FAIL'
}

;(async () => {
  const b = await chromium.launch({ executablePath: exe, headless: true })
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } })
  const errs = []
  p.on('pageerror', (e) => errs.push('PAGEERROR ' + e.message.slice(0, 130)))
  p.on('console', (m) => { if (m.type() === 'error') errs.push('CONSOLE ' + m.text().slice(0, 110)) })

  await p.goto(BASE + '#/', { waitUntil: 'networkidle' })
  const demo = p.getByRole('button', { name: /用演示数据看看/ })
  if (await demo.count()) { await demo.click(); await p.waitForTimeout(700) }

  const rows = []
  for (const [hash, label, note] of CASES) {
    await p.goto(BASE + hash, { waitUntil: 'networkidle' }).catch(() => {})
    await p.waitForTimeout(800)
    // 清掉可能残留的遮罩
    await p.evaluate(() => document.querySelectorAll('.overlay').forEach((e) => e.remove()))

    const btn = p.getByRole('button', { name: new RegExp(`^${label}$`) }).first()
    if (!(await btn.count())) {
      rows.push({ note, state: '找不到按钮', x: '-', esc: '-', ov: '-' })
      continue
    }
    await btn.click({ timeout: 3000 }).catch(() => {})
    await p.waitForTimeout(600)
    if (!(await nModal(p))) {
      rows.push({ note, state: '点击后无模态框', x: '-', esc: '-', ov: '-' })
      continue
    }
    const title = await p.locator('.overlay .modal h2').first().innerText().catch(() => '?')

    const x = await closeByX(p)
    let esc = '-', ov = '-'
    if (x === 'ok') {
      await btn.click({ timeout: 3000 }).catch(() => {})
      await p.waitForTimeout(500)
      if (await nModal(p)) esc = await closeByEsc(p)
    }
    if (esc === 'ok') {
      await btn.click({ timeout: 3000 }).catch(() => {})
      await p.waitForTimeout(500)
      if (await nModal(p)) ov = await closeByOverlay(p)
    }
    rows.push({ note: `${note}（${title.slice(0, 10)}）`, state: '已打开', x, esc, ov })

    await p.evaluate(() => document.querySelectorAll('.overlay').forEach((e) => e.remove()))
  }

  console.log('\n场景                          X      Esc    遮罩')
  console.log('-'.repeat(58))
  for (const r of rows) {
    console.log(`${r.note.padEnd(28)} ${String(r.x).padEnd(6)} ${String(r.esc).padEnd(6)} ${r.ov}`)
  }
  const bad = rows.filter((r) => r.x !== 'ok' || r.esc === 'FAIL' || r.ov === 'FAIL')
  console.log(`\n异常 ${bad.length} / ${rows.length}`)
  if (errs.length) console.log('\n' + [...new Set(errs)].slice(0, 10).join('\n'))
  await b.close()
})()

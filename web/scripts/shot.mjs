/** 用本机 Chrome 截图指定路径，并回收控制台错误。
 *
 * 为什么需要它：typecheck 与 build 只能证明「能编译」，证明不了「能渲染」。
 * 取证页是纯数据展示，最容易死的地方是运行时（字段缺失、表格越界、
 * 空数组上取 [0]），这些在构建阶段全是绿的。
 *
 * 用法：node scripts/shot.mjs <url> <out.png> [session-token]
 *
 * 第三个参数是会话 token（登录接口下发的 xing_session）。认证接通后
 * X-User-ID 已经不再被接受，截图需要真实会话，否则拿到的永远是登录页。
 */
import { launch } from 'puppeteer-core'
import { mkdirSync } from 'node:fs'
import { dirname } from 'node:path'

const [, , url, out, asUser] = process.argv
if (!url || !out) {
  console.error('usage: node scripts/shot.mjs <url> <out.png> [X-User-ID]')
  process.exit(2)
}

const browser = await launch({
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  headless: true,
  args: ['--no-sandbox', '--disable-dev-shm-usage'],
})

const page = await browser.newPage()
await page.setViewport({ width: 1440, height: 1000, deviceScaleFactor: 2 })
if (asUser) {
  // 同一个 token 两种携带方式都认。这里用 Cookie，最接近浏览器的真实行为。
  await page.setCookie(
    { name: 'xing_session', value: asUser, domain: 'localhost', path: '/' },
    { name: 'xing_session', value: asUser, domain: '127.0.0.1', path: '/' },
  )
}

const problems = []
page.on('console', (msg) => {
  if (msg.type() === 'error' || msg.type() === 'warning') {
    problems.push(`[${msg.type()}] ${msg.text()}`)
  }
})
page.on('pageerror', (err) => problems.push(`[pageerror] ${err.message}`))
page.on('requestfailed', (req) =>
  problems.push(`[requestfailed] ${req.url()} :: ${req.failure()?.errorText}`),
)

const resp = await page.goto(url, { waitUntil: 'networkidle2', timeout: 45000 })
await new Promise((r) => setTimeout(r, 1200))

const title = await page.title()
const text = await page.evaluate(() => document.body.innerText.slice(0, 600))

mkdirSync(dirname(out), { recursive: true })
await page.screenshot({ path: out, fullPage: true })

await browser.close()

console.log(JSON.stringify({ status: resp?.status(), title, text, problems }, null, 2))

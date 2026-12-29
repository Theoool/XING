/* GitHub OAuth 的桌面端回环回调。
 *
 * 单独抽出来是为了能被 `node scripts/oauth-test.cjs` 直接测：
 * 回环端口、ticket、错误回传、超时清理这些逻辑一旦写错，
 * 表现是「浏览器显示成功，但应用一直转圈」，很难靠手点定位。
 *
 * 流程：
 *   1. 起 127.0.0.1:<随机端口>/callback
 *   2. 后端生成授权 URL，并把回环地址记进 state
 *   3. 系统浏览器完成授权，后端 302 回来时带一次性 ticket
 *   4. renderer 用 ticket 走本地 /api 代理换 Cookie
 */

const http = require('node:http')
const { URL } = require('node:url')

const CALLBACK_PATH = '/callback'
const DEFAULT_TIMEOUT_MS = 5 * 60 * 1000

const PAGE_HEADERS = {
  'content-type': 'text/html; charset=utf-8',
  'cache-control': 'no-store',
  'content-security-policy': "default-src 'none'; style-src 'unsafe-inline'",
  'referrer-policy': 'no-referrer',
  'x-content-type-options': 'nosniff',
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function oauthPage(title, message) {
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(title)}</title>
<style>
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         background: #f6f4ee; color: #1d1b18;
         font: 15px/1.7 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; }
  main { max-width: 420px; padding: 40px 28px; text-align: center; }
  h1 { margin: 0 0 8px; font-size: 22px; }
  p { margin: 0; color: #6b655c; }
</style>
</head>
<body><main><h1>${escapeHtml(title)}</h1><p>${escapeHtml(message)}</p></main></body>
</html>`
}

async function readProblem(response) {
  const text = await response.text()
  try {
    const problem = JSON.parse(text)
    return problem.detail || problem.title || `HTTP ${response.status}`
  } catch {
    return text || `HTTP ${response.status}`
  }
}

function createGithubDesktopLogin({ getApiBase, openExternal, timeoutMs = DEFAULT_TIMEOUT_MS }) {
  let activeFlow = null

  async function login() {
    if (activeFlow) throw new Error('GitHub 登录正在进行中，请完成当前授权窗口')

    let timer = null
    let settle = () => {}
    let closeFlow = () => {}
    let resolveFlow = () => {}
    let rejectFlow = () => {}

    const server = http.createServer((req, res) => {
      // 只接受回环 Host，避免 DNS rebinding 把浏览器请求引到这里。
      const address = server.address()
      const expectedHost = address && typeof address === 'object' ? `127.0.0.1:${address.port}` : ''
      if (expectedHost && req.headers.host !== expectedHost) {
        res.writeHead(403, { 'content-type': 'text/plain; charset=utf-8' })
        res.end('Forbidden')
        return
      }

      const url = new URL(req.url, 'http://127.0.0.1')
      if (req.method !== 'GET' || url.pathname !== CALLBACK_PATH) {
        res.writeHead(404, { 'content-type': 'text/plain; charset=utf-8' })
        res.end('Not found')
        return
      }

      const error = url.searchParams.get('error')
      const ticket = url.searchParams.get('ticket')

      if (error) {
        res.writeHead(400, PAGE_HEADERS)
        res.end(oauthPage('授权未完成', 'GitHub 没有完成这次授权，请回到 XING 重试。'))
        settle(rejectFlow, new Error('GitHub 授权未完成'))
        return
      }
      if (!ticket) {
        res.writeHead(400, PAGE_HEADERS)
        res.end(oauthPage('回调无效', '缺少登录票据，请回到 XING 重试。'))
        // 不结束流程：可能只是浏览器或安全扫描器误触。
        return
      }

      res.writeHead(200, PAGE_HEADERS)
      res.end(oauthPage('授权完成', '正在返回 XING，请稍候。'))
      settle(resolveFlow, { ticket })
    })

    const result = new Promise((resolve, reject) => {
      let done = false
      resolveFlow = resolve
      rejectFlow = reject

      settle = (fn, value) => {
        if (done) return
        done = true
        if (timer) clearTimeout(timer)
        if (server.listening) server.close()
        if (activeFlow?.server === server) activeFlow = null
        fn(value)
      }
      closeFlow = () => {
        if (done) return
        done = true
        if (timer) clearTimeout(timer)
        if (server.listening) server.close()
        if (activeFlow?.server === server) activeFlow = null
      }
    })
    // 回调可能在 openExternal 返回前就结束；先挂一个空 catch，
    // 避免 Node 把「已拒绝但还没被 login 返回」当成 unhandledRejection。
    result.catch(() => {})

    await new Promise((resolve, reject) => {
      server.once('error', reject)
      server.listen(0, '127.0.0.1', resolve)
    })

    const { port } = server.address()
    const redirectUri = `http://127.0.0.1:${port}${CALLBACK_PATH}`
    activeFlow = {
      server,
      cancel: () => settle(rejectFlow, new Error('GitHub 登录已取消')),
    }
    timer = setTimeout(
      () => settle(rejectFlow, new Error('GitHub 登录超时，请重试')),
      timeoutMs,
    )

    let authorizeUrl
    try {
      const apiBase = String(getApiBase()).replace(/\/$/, '')
      const response = await fetch(
        `${apiBase}/api/v1/auth/oauth/github/desktop/start`,
        {
          method: 'POST',
          headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
          body: JSON.stringify({ redirect_uri: redirectUri }),
          signal: AbortSignal.timeout(15_000),
        },
      )
      if (!response.ok) throw new Error(await readProblem(response))
      const payload = await response.json()
      authorizeUrl = payload?.authorize_url
    } catch (err) {
      closeFlow()
      throw err
    }

    if (
      typeof authorizeUrl !== 'string' ||
      !authorizeUrl.startsWith('https://github.com/')
    ) {
      closeFlow()
      throw new Error('后端返回的 GitHub 授权地址不合法')
    }

    try {
      await openExternal(authorizeUrl)
    } catch (err) {
      closeFlow()
      throw err
    }

    return result
  }

  function cancel() {
    activeFlow?.cancel?.()
  }

  return { login, cancel }
}

module.exports = { createGithubDesktopLogin, CALLBACK_PATH }

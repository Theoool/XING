const assert = require('node:assert/strict')
const http = require('node:http')

const { createGithubDesktopLogin } = require('../electron/oauth.cjs')

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => resolve(server.address().port))
  })
}

function close(server) {
  return new Promise((resolve) => server.close(resolve))
}

function get(url) {
  return new Promise((resolve, reject) => {
    http
      .get(url, (response) => {
        response.resume()
        response.on('end', resolve)
      })
      .on('error', reject)
  })
}

async function withFakeApi(handler, run) {
  const server = http.createServer(handler)
  const port = await listen(server)
  try {
    return await run(`http://127.0.0.1:${port}`)
  } finally {
    await close(server)
  }
}

function startHandler(store, authorizeUrl) {
  return (req, res) => {
    if (req.method === 'POST' && req.url === '/api/v1/auth/oauth/github/desktop/start') {
      let body = ''
      req.on('data', (chunk) => {
        body += chunk
      })
      req.on('end', () => {
        store.redirectUri = JSON.parse(body).redirect_uri
        res.writeHead(200, { 'content-type': 'application/json' })
        res.end(JSON.stringify({ authorize_url: authorizeUrl }))
      })
      return
    }
    res.writeHead(404, { 'content-type': 'text/plain' })
    res.end('not found')
  }
}

async function testSuccess() {
  const store = {}
  await withFakeApi(
    startHandler(
      store,
      'https://github.com/login/oauth/authorize?client_id=test&state=test',
    ),
    async (apiBase) => {
      const oauth = createGithubDesktopLogin({
        getApiBase: () => apiBase,
        openExternal: async () => {
          assert.match(store.redirectUri, /^http:\/\/127\.0\.0\.1:\d+\/callback$/)
          await get(`${store.redirectUri}?ticket=test-ticket`)
        },
        timeoutMs: 5000,
      })
      assert.deepEqual(await oauth.login(), { ticket: 'test-ticket' })
    },
  )
  console.log('ok: loopback ticket')
}

async function testCancelFromGithub() {
  const store = {}
  await withFakeApi(
    startHandler(
      store,
      'https://github.com/login/oauth/authorize?client_id=test&state=test',
    ),
    async (apiBase) => {
      const oauth = createGithubDesktopLogin({
        getApiBase: () => apiBase,
        openExternal: async () => {
          await get(`${store.redirectUri}?error=access_denied`)
        },
        timeoutMs: 5000,
      })
      await assert.rejects(() => oauth.login(), /授权未完成/)
    },
  )
  console.log('ok: github cancel relay')
}

async function testCancelFromApp() {
  const store = {}
  await withFakeApi(
    startHandler(
      store,
      'https://github.com/login/oauth/authorize?client_id=test&state=test',
    ),
    async (apiBase) => {
      const oauth = createGithubDesktopLogin({
        getApiBase: () => apiBase,
        openExternal: async () => {
          setImmediate(() => oauth.cancel())
        },
        timeoutMs: 5000,
      })
      await assert.rejects(() => oauth.login(), /已取消/)
    },
  )
  console.log('ok: app cancel')
}

async function testRejectsBadAuthorizeUrl() {
  const store = {}
  await withFakeApi(
    startHandler(store, 'https://evil.example/authorize'),
    async (apiBase) => {
      let opened = false
      const oauth = createGithubDesktopLogin({
        getApiBase: () => apiBase,
        openExternal: async () => {
          opened = true
        },
        timeoutMs: 5000,
      })
      await assert.rejects(() => oauth.login(), /授权地址不合法/)
      assert.equal(opened, false)
    },
  )
  console.log('ok: rejects non-github url')
}

async function main() {
  await testSuccess()
  await testCancelFromGithub()
  await testCancelFromApp()
  await testRejectsBadAuthorizeUrl()
  console.log('oauth flow ok')
}

main().catch((error) => {
  console.error(error)
  process.exit(1)
})

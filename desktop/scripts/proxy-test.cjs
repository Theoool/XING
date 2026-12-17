/* 代理 Cookie 改写的最小回归。运行：node scripts/proxy-test.cjs */
const assert = require('node:assert')
const http = require('node:http')
const https = require('node:https')
const {
  isAllowedAppNavigation,
  isHttpUrl,
  rewriteSetCookieHeader,
  sanitizeSettingsPatch,
  transportForUrl,
} = require('../electron/net.cjs')

const raw = 'xing_session=abc; HttpOnly; Max-Age=2591999; Path=/; SameSite=lax'
assert.strictEqual(rewriteSetCookieHeader([raw])[0], raw, '无 Domain 时应原样保留')

const withDomain = 'xing_session=abc; Domain=localhost; Path=/; HttpOnly; Secure; SameSite=None'
const out = rewriteSetCookieHeader(withDomain)
assert.ok(!/domain=/i.test(out), 'Domain 必须被移除')
assert.ok(!/secure/i.test(out), 'Secure 必须被移除（本地 http）')
assert.ok(/SameSite=Lax/i.test(out), 'SameSite=None 必须降级为 Lax')
assert.ok(out.startsWith('xing_session=abc'), 'Cookie 值不能被破坏')

assert.strictEqual(transportForUrl('https://api.example.com', { http, https }), https)
assert.strictEqual(transportForUrl('http://localhost:8000', { http, https }), http)
assert.throws(() => transportForUrl('file:///etc/passwd', { http, https }))
assert.ok(isHttpUrl('https://example.com/a'))
assert.ok(!isHttpUrl('file:///etc/passwd'))
assert.ok(!isHttpUrl('javascript:alert(1)'))
assert.ok(isAllowedAppNavigation('http://127.0.0.1:43210/#/home', 'http://127.0.0.1:43210'))
assert.ok(!isAllowedAppNavigation('https://evil.example/', 'http://127.0.0.1:43210'))
assert.deepStrictEqual(sanitizeSettingsPatch({ theme: 'dark', apiBase: 'https://evil.example' }), {
  theme: 'dark',
})
assert.deepStrictEqual(sanitizeSettingsPatch({ apiBase: 'https://evil.example' }), {})

console.log('desktop bridge/network guards: ok')

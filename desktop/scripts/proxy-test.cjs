/* 代理 Cookie 改写的最小回归。运行：node scripts/proxy-test.cjs */
const assert = require('node:assert')
const { rewriteSetCookieHeader } = require('../electron/net.cjs')

const raw = 'xing_session=abc; HttpOnly; Max-Age=2591999; Path=/; SameSite=lax'
assert.strictEqual(rewriteSetCookieHeader([raw])[0], raw, '无 Domain 时应原样保留')

const withDomain = 'xing_session=abc; Domain=localhost; Path=/; HttpOnly; Secure; SameSite=None'
const out = rewriteSetCookieHeader(withDomain)
assert.ok(!/domain=/i.test(out), 'Domain 必须被移除')
assert.ok(!/secure/i.test(out), 'Secure 必须被移除（本地 http）')
assert.ok(/SameSite=Lax/i.test(out), 'SameSite=None 必须降级为 Lax')
assert.ok(out.startsWith('xing_session=abc'), 'Cookie 值不能被破坏')

console.log('proxy cookie rewrite: ok')

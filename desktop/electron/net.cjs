/* 主进程里与网络相关的小工具。
 *
 * 单独抽出来是为了能被 `node scripts/proxy-test.cjs` 直接测：
 * Cookie 改写这类逻辑写在 main.cjs 里就只能靠「手动开窗口点登录」验证，
 * 而它一旦写错，表现是「登录成功但下一次请求 401」——最难查的那种。
 */

/** 把后端下发的 Set-Cookie 改写成当前 origin 可用的形式。
 *
 * 后端在 localhost:8000 上会下发 `Domain=localhost` 的 Cookie；代理后页面
 * origin 是 127.0.0.1:<随机端口>，浏览器会直接丢弃跨域 Cookie。
 * 同时去掉 `Secure`（本地 http）与 `SameSite=None`（要求 Secure 才生效）。
 */
function rewriteSetCookie(raw) {
  return String(raw)
    .replace(/;\s*Domain=[^;]+/gi, '')
    .replace(/;\s*Secure/gi, '')
    .replace(/;\s*SameSite=None/gi, '; SameSite=Lax')
}

/** Node 的 `set-cookie` 在响应头里是数组，兼容单值。 */
function rewriteSetCookieHeader(value) {
  if (!value) return value
  return Array.isArray(value) ? value.map(rewriteSetCookie) : rewriteSetCookie(value)
}

module.exports = { rewriteSetCookie, rewriteSetCookieHeader }

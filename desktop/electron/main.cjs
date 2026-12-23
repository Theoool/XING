/* XING 桌面端主进程。
 *
 * 两个决定值得写下来：
 *
 * 1. 渲染层用 `http://127.0.0.1:<随机端口>` 加载，而不是 `file://`。
 *    file:// 下 Cookie、fetch、ES module 都会被安全策略拦；而且后端用
 *    HttpOnly Cookie 认证，必须有一个真实的 origin 才能登录。
 *    于是主进程起一个只监听回环地址的静态服务器，同时把 /api 代理到后端 ——
 *    渲染层看到的永远是同源，界面代码不需要知道 CORS 是什么。
 *
 * 2. 窗口自绘标题栏（frame: false）。桌面产品里系统标题栏会把「编辑部」
 *    的气质打断，而自绘只多 30 行 IPC。macOS 保留红绿灯位置，用
 *    trafficLightPosition 让它们落在自绘栏里。
 */
const { app, BrowserWindow, ipcMain, shell, Menu, nativeTheme, dialog, clipboard, nativeImage, screen } = require('electron')
const http = require('node:http')
const https = require('node:https')
const fs = require('node:fs')
const fsp = require('node:fs/promises')
const path = require('node:path')
const { URL } = require('node:url')

const {
  isAllowedAppNavigation,
  isHttpUrl,
  rewriteSetCookieHeader,
  sanitizeSettingsPatch,
  transportForUrl,
} = require('./net.cjs')
const { createGithubDesktopLogin } = require('./oauth.cjs')
const { BrowserWorkerController } = require('./browser-worker.cjs')

const isDev = Boolean(process.env.XING_DEV_URL)
const DEFAULT_API = process.env.XING_API_BASE || 'http://localhost:8000'

/** 设置存 userData/settings.json。不用 electron-store，省一个依赖。 */
const settingsPath = () => path.join(app.getPath('userData'), 'settings.json')

function readSettings() {
  try {
    return JSON.parse(fs.readFileSync(settingsPath(), 'utf8'))
  } catch {
    return {}
  }
}

function writeSettings(patch) {
  const next = { ...readSettings(), ...patch }
  fs.mkdirSync(path.dirname(settingsPath()), { recursive: true })
  fs.writeFileSync(settingsPath(), JSON.stringify(next, null, 2))
  return next
}

const savedApiBase = readSettings().apiBase
let apiBase = isHttpUrl(savedApiBase) ? savedApiBase : DEFAULT_API

/* ── 静态服务器 + API 代理 ─────────────────────────────────────── */

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.woff2': 'font/woff2',
  '.ico': 'image/x-icon',
  '.map': 'application/json',
}

function writeUpstreamError(res, target, err) {
  if (res.headersSent) {
    res.destroy()
    return
  }
  res.writeHead(502, { 'content-type': 'application/json; charset=utf-8' })
  res.end(
    JSON.stringify({
      code: 'UPSTREAM_UNAVAILABLE',
      detail: `无法连接后端 ${target}：${err?.message || '未知错误'}`,
      status: 502,
    }),
  )
}

function proxy(req, res, target) {
  let url
  let upstream
  try {
    url = new URL(req.url, target)
    const transport = transportForUrl(url.toString(), { http, https })
    const headers = { ...req.headers, host: url.host }
    upstream = transport.request(
      {
        hostname: url.hostname,
        port: url.port || undefined,
        path: url.pathname + url.search,
        method: req.method,
        headers,
      },
      (up) => {
        const out = { ...up.headers }
        // 后端下发的是 localhost 域的 Cookie，代理后必须改写成当前 origin，
        // 否则浏览器会把它丢掉 —— 表现为「登录成功但下一次请求 401」。
        if (out['set-cookie']) out['set-cookie'] = rewriteSetCookieHeader(out['set-cookie'])
        res.writeHead(up.statusCode || 502, out)
        up.pipe(res)
      },
    )
  } catch (err) {
    writeUpstreamError(res, target, err)
    return
  }
  upstream.on('error', (err) => writeUpstreamError(res, target, err))
  req.pipe(upstream)
}

function startServer(root) {
  return new Promise((resolve, reject) => {
    const server = http.createServer(async (req, res) => {
      if (req.url.startsWith('/api/')) return proxy(req, res, apiBase)

      const pathname = decodeURIComponent(req.url.split('?')[0])
      let file = path.join(root, pathname === '/' ? 'index.html' : pathname)
      // 目录穿越保护：解析后的路径必须仍在 dist 内。
      if (!path.resolve(file).startsWith(path.resolve(root))) {
        res.writeHead(403).end('Forbidden')
        return
      }
      try {
        let stat = await fsp.stat(file).catch(() => null)
        if (!stat || stat.isDirectory()) {
          file = path.join(root, 'index.html')
          stat = await fsp.stat(file)
        }
        res.writeHead(200, {
          'content-type': MIME[path.extname(file)] || 'application/octet-stream',
          'cache-control': 'no-cache',
          'content-length': stat.size,
        })
        fs.createReadStream(file).pipe(res)
      } catch {
        res.writeHead(404).end('Not found')
      }
    })
    server.on('error', reject)
    // 默认随机端口；XING_PORT 只用于本地排查（固定端口才好用 curl 验代理）。
    server.listen(Number(process.env.XING_PORT) || 0, '127.0.0.1', () =>
      resolve(server.address().port),
    )
  })
}

/* ── 窗口 ─────────────────────────────────────────────────────── */

let win = null

const browserWorker = new BrowserWorkerController({
  app,
  apiBase,
  notify: (payload) => {
    if (win && !win.isDestroyed()) win.webContents.send('browser-worker:event', payload)
  },
})
let appPort = 0

/** 还原上次窗口位置：尺寸不得小于最小窗口；坐标必须落在某个显示器的
 *  可见工作区内，否则换显示器 / 拔掉外接屏后窗口会「打开在屏幕外」。 */
function restoredWindowBounds(saved) {
  const fallback = { width: 1440, height: 920 }
  if (!saved || typeof saved !== 'object') return fallback
  const width = Number.isFinite(saved.width) ? Math.max(1080, Math.round(saved.width)) : fallback.width
  const height = Number.isFinite(saved.height) ? Math.max(680, Math.round(saved.height)) : fallback.height
  const bounds = { width, height }
  if (!Number.isFinite(saved.x) || !Number.isFinite(saved.y)) return bounds
  const x = Math.round(saved.x)
  const y = Math.round(saved.y)
  const visible = screen.getAllDisplays().some(({ workArea }) => {
    const overlapX = Math.min(x + width, workArea.x + workArea.width) - Math.max(x, workArea.x)
    const overlapY = Math.min(y + height, workArea.y + workArea.height) - Math.max(y, workArea.y)
    // 顶部 46px 是自绘标题栏：必须落在屏幕内，否则窗口拖不回来。
    const titleVisible = y >= workArea.y - 8 && y <= workArea.y + workArea.height - 80
    return overlapX >= 160 && overlapY >= 120 && titleVisible
  })
  if (visible) Object.assign(bounds, { x, y })
  return bounds
}

async function createWindow() {
  const saved = readSettings().window
  const savedState = saved && typeof saved === 'object' ? saved : {}
  win = new BrowserWindow({
    ...restoredWindowBounds(savedState),
    minWidth: 1080,
    minHeight: 680,
    show: false,
    // macOS 必须保留原生 frame 才能显示红绿灯；titleBarStyle: hiddenInset 会把它
    // 收进自绘顶栏。Windows / Linux 用无边框窗口 + 自绘三键。
    frame: process.platform !== 'darwin',
    autoHideMenuBar: true,
    titleBarStyle: process.platform === 'darwin' ? 'hiddenInset' : 'hidden',
    trafficLightPosition: { x: 14, y: 12 },
    backgroundColor: nativeTheme.shouldUseDarkColors ? '#0B0B0C' : '#FFFFFF',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  })
  // 自绘标题栏时不需要原生菜单栏；Alt 键也不应把系统菜单翻出来。
  // macOS 的菜单在屏幕顶部全局栏，不受这里影响。
  if (process.platform !== 'darwin') win.setMenuBarVisibility(false)

  if (savedState.maximized) win.maximize()

  let shown = false
  const reveal = () => {
    if (shown || !win || win.isDestroyed()) return
    shown = true
    win.show()
  }
  win.once('ready-to-show', reveal)
  // 页面加载失败时 ready-to-show 可能永远不触发；兜底把窗口显示出来，
  // 至少让用户看到错误页而不是一个没有界面的后台进程。
  win.webContents.once('did-fail-load', () => reveal())

  // 设计走查用：XING_SHOT=<png 路径> 时渲染完截图并退出，不参与正常启动。
  if (process.env.XING_SHOT) {
    win.webContents.once('did-finish-load', async () => {
      await new Promise((r) => setTimeout(r, 1500))
      const image = await win.webContents.capturePage()
      fs.writeFileSync(process.env.XING_SHOT, image.toPNG())
      app.quit()
    })
  }

  let target = process.env.XING_DEV_URL
  if (!target) {
    appPort = await startServer(path.join(__dirname, '..', 'dist'))
    target = `http://127.0.0.1:${appPort}/`
  }
  win.loadURL(target)

  win.on('close', () => {
    if (win.isDestroyed()) return
    // 最大化时 getBounds() 返回的是铺满屏幕后的尺寸；必须存 normal bounds，
    // 否则下次启动会以「普通窗口但和屏幕一样大」的样子打开。
    const b = win.getNormalBounds()
    writeSettings({ window: { ...b, maximized: win.isMaximized() } })
  })

  // 应用只能留在自己的 origin。外链一律走系统浏览器，避免外部页面继承 preload。
  const allowedOrigin = new URL(target).origin
  const handleNavigation = (event, url) => {
    if (isAllowedAppNavigation(url, allowedOrigin)) return
    event.preventDefault()
    if (isHttpUrl(url)) shell.openExternal(url)
  }
  win.webContents.on('will-navigate', handleNavigation)
  win.webContents.on('will-redirect', handleNavigation)
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (isHttpUrl(url)) shell.openExternal(url)
    return { action: 'deny' }
  })

  win.on('maximize', () => win.webContents.send('window:state', { maximized: true }))
  win.on('unmaximize', () => win.webContents.send('window:state', { maximized: false }))
  win.on('enter-full-screen', () => win.webContents.send('window:state', { maximized: true }))
  win.on('leave-full-screen', () => win.webContents.send('window:state', { maximized: win.isMaximized() }))
}

/* ── 菜单 ─────────────────────────────────────────────────────── */

function buildMenu() {
  const send = (channel) => () => win?.webContents.send(channel)
  const template = [
    ...(process.platform === 'darwin'
      ? [{ role: 'appMenu' }]
      : []),
    {
      label: '文件',
      submenu: [
        { label: '导入资产…', accelerator: 'CmdOrCtrl+I', click: send('menu:import') },
        { label: '新建创作', accelerator: 'CmdOrCtrl+N', click: send('menu:new-session') },
        { type: 'separator' },
        { label: '导出整库', click: send('menu:export') },
        { type: 'separator' },
        { role: 'close', label: '关闭窗口' },
      ],
    },
    { role: 'editMenu', label: '编辑' },
    {
      label: '视图',
      submenu: [
        { label: '命令面板', accelerator: 'CmdOrCtrl+K', click: send('menu:palette') },
        { label: '切换主题', accelerator: 'CmdOrCtrl+Shift+L', click: send('menu:theme') },
        { type: 'separator' },
        { role: 'reload', label: '重新载入' },
        { role: 'toggleDevTools', label: '开发者工具' },
        { type: 'separator' },
        { role: 'resetZoom', label: '实际大小' },
        { role: 'zoomIn', label: '放大' },
        { role: 'zoomOut', label: '缩小' },
        { role: 'togglefullscreen', label: '全屏' },
      ],
    },
    {
      label: '帮助',
      submenu: [
        { label: '接口状态', click: send('menu:diagnostics') },
        {
          label: '打开 API 文档',
          click: () => shell.openExternal(`${apiBase}/docs`),
        },
      ],
    },
  ]
  Menu.setApplicationMenu(Menu.buildFromTemplate(template))
}

/* ── OAuth：系统浏览器 + 本机回环回调 ─────────────────────────── */

/** 打包后走主进程代理（Cookie 会被改写到应用 origin）；开发期直连后端。 */
function localApiBase() {
  if (appPort) return `http://127.0.0.1:${appPort}`
  return apiBase.replace(/\/$/, '')
}

const githubOauth = createGithubDesktopLogin({
  getApiBase: localApiBase,
  openExternal: (url) => shell.openExternal(url),
})

/* ── IPC ──────────────────────────────────────────────────────── */

ipcMain.handle('app:info', () => ({
  version: app.getVersion(),
  platform: process.platform,
  apiBase,
  dev: isDev,
  userData: app.getPath('userData'),
}))

ipcMain.handle('window:minimize', () => win?.minimize())
ipcMain.handle('window:toggle-maximize', () => {
  if (!win) return false
  if (win.isMaximized()) win.unmaximize()
  else win.maximize()
  return win.isMaximized()
})
ipcMain.handle('window:close', () => win?.close())
ipcMain.handle('window:is-maximized', () => Boolean(win?.isMaximized()))

ipcMain.handle('shell:open-external', (_e, url) => {
  if (isHttpUrl(url)) return shell.openExternal(url)
  return undefined
})

ipcMain.handle('settings:get', () => readSettings())

ipcMain.handle('oauth:github', () => githubOauth.login())

ipcMain.handle('settings:set', (_e, patch) => {
  // 安全配置（例如 apiBase）只能在主进程启动环境中设置，渲染层只能保存主题。
  return writeSettings(sanitizeSettingsPatch(patch))
})

ipcMain.handle('browser-worker:status', () => browserWorker.status())

ipcMain.handle('browser-worker:identity', () => browserWorker.identity())

ipcMain.handle('browser-worker:pair', async (_e, payload) => {
  const code = typeof payload?.code === 'string' ? payload.code : ''
  const deviceName = typeof payload?.deviceName === 'string' ? payload.deviceName : ''
  return await browserWorker.pair({ code, deviceName })
})

ipcMain.handle('browser-worker:start', () => browserWorker.start())
ipcMain.handle('browser-worker:stop', () => browserWorker.stop())
ipcMain.handle('clipboard:write-html', (_e, payload) => {
  const html = typeof payload?.html === 'string' ? payload.html : ''
  const text = typeof payload?.text === 'string' ? payload.text : ''
  if (!html) return false
  clipboard.write({ html, text })
  return true
})

ipcMain.handle('clipboard:write-image', (_e, dataUrl) => {
  if (typeof dataUrl !== 'string' || !dataUrl.startsWith('data:image/png;base64,')) return false
  const image = nativeImage.createFromDataURL(dataUrl)
  if (image.isEmpty()) return false
  clipboard.writeImage(image)
  return true
})

ipcMain.handle('file:save', async (_e, payload) => {
  const name = typeof payload?.name === 'string' ? path.basename(payload.name) : 'xing-export'
  const result = await dialog.showSaveDialog(win, {
    defaultPath: name,
    filters: [
      { name: 'Markdown', extensions: ['md'] },
      { name: 'ZIP', extensions: ['zip'] },
      { name: '全部文件', extensions: ['*'] },
    ],
  })
  if (result.canceled || !result.filePath) return { saved: false }
  const data = payload?.data
  const bytes = data instanceof ArrayBuffer ? Buffer.from(new Uint8Array(data)) : Buffer.from(data ?? [])
  await fsp.writeFile(result.filePath, bytes)
  return { saved: true, path: result.filePath }
})

ipcMain.handle('dialog:open-files', async () => {
  const result = await dialog.showOpenDialog(win, {
    properties: ['openFile', 'multiSelections'],
    filters: [
      { name: '文稿', extensions: ['md', 'markdown', 'txt', 'docx', 'pdf'] },
      { name: '全部文件', extensions: ['*'] },
    ],
  })
  if (result.canceled) return []
  // 只回传元信息：正文解析在后端做，渲染层不该读文件系统。
  return Promise.all(
    result.filePaths.map(async (p) => {
      const stat = await fsp.stat(p)
      return { path: p, name: path.basename(p), size: stat.size }
    }),
  )
})

/* ── 生命周期 ─────────────────────────────────────────────────── */

if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (win) {
      if (win.isMinimized()) win.restore()
      win.focus()
    }
  })

  app.whenReady().then(async () => {
    buildMenu()
    await createWindow()
    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) createWindow()
    })
  })

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit()
  })

  app.on('before-quit', () => {
    browserWorker.stop()
    githubOauth.cancel()
  })
}

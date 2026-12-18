/* 本地 Browser Worker 子进程管理。
 *
 * 浏览器自动化不放在 Electron renderer，也不与主进程共享生命周期：
 * 主进程只负责生成配对码、启动/停止 Worker 和转发结构化状态事件。
 */
const { spawn } = require('node:child_process')
const fs = require('node:fs')
const os = require('node:os')
const path = require('node:path')
const { randomUUID } = require('node:crypto')

function defaultProfilesRoot() {
  if (process.platform === 'win32') {
    return path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'XING', 'browser-profiles')
  }
  if (process.platform === 'darwin') {
    return path.join(os.homedir(), 'Library', 'Application Support', 'XING', 'browser-profiles')
  }
  const dataHome = process.env.XDG_DATA_HOME || path.join(os.homedir(), '.local', 'share')
  return path.join(dataHome, 'xing', 'browser-profiles')
}

function workerRoot({ isPackaged, resourcesPath }) {
  if (isPackaged) return path.join(resourcesPath, 'browser-worker')
  return path.resolve(__dirname, '..', '..', 'browser-worker')
}

function parseLastJson(text) {
  const raw = (text || '').trim()
  if (!raw) return null
  try {
    return JSON.parse(raw)
  } catch {
    const brace = raw.lastIndexOf('{')
    if (brace >= 0) {
      try {
        return JSON.parse(raw.slice(brace))
      } catch {
        return null
      }
    }
    return null
  }
}

class BrowserWorkerController {
  constructor({ app, apiBase, notify }) {
    this.app = app
    this.apiBase = apiBase
    this.notify = notify || (() => {})
    this.child = null
    this.lastEvent = null
    this.lastError = null
    this.stopping = false
    this.root = workerRoot({ isPackaged: app.isPackaged, resourcesPath: process.resourcesPath })
    this.entry = path.join(this.root, 'dist', 'cli.js')
  }

  availability() {
    const available = fs.existsSync(this.entry)
    let version = null
    try {
      version = JSON.parse(fs.readFileSync(path.join(this.root, 'package.json'), 'utf8')).version
    } catch {
      // Optional display metadata.
    }
    return { available, version, entry: this.entry }
  }

  paired() {
    return fs.existsSync(path.join(defaultProfilesRoot(), '.device-auth.json'))
  }

  identity() {
    const file = path.join(defaultProfilesRoot(), '.device-identity.json')
    try {
      const saved = JSON.parse(fs.readFileSync(file, 'utf8'))
      if (typeof saved.installationId === 'string' && saved.installationId) {
        return { installationId: saved.installationId }
      }
    } catch {
      // Create a stable identity on first desktop pairing.
    }
    const installationId = randomUUID()
    fs.mkdirSync(path.dirname(file), { recursive: true })
    fs.writeFileSync(file, JSON.stringify({ version: 1, installationId }, null, 2) + '\n', 'utf8')
    return { installationId }
  }

  status() {
    const availability = this.availability()
    return {
      ...availability,
      running: Boolean(this.child && this.child.exitCode === null),
      pid: this.child && this.child.exitCode === null ? this.child.pid : null,
      paired: this.paired(),
      lastEvent: this.lastEvent,
      lastError: this.lastError,
    }
  }

  nodeSpawn(args, options = {}) {
    return spawn(process.execPath, args, {
      cwd: this.root,
      env: { ...process.env, ELECTRON_RUN_AS_NODE: '1' },
      windowsHide: true,
      ...options,
    })
  }

  async pair({ code, deviceName }) {
    const availability = this.availability()
    if (!availability.available) {
      throw new Error('本地 Browser Worker 尚未构建，请先在 browser-worker 目录执行 npm run build')
    }
    if (!code || typeof code !== 'string') {
      throw new Error('缺少配对码')
    }
    const args = [
      this.entry,
      'pair',
      code.trim(),
      '--api-base',
      this.apiBase,
      '--device-name',
      typeof deviceName === 'string' && deviceName.trim() ? deviceName.trim() : os.hostname(),
    ]
    return await new Promise((resolve, reject) => {
      const child = this.nodeSpawn(args, { stdio: ['ignore', 'pipe', 'pipe'] })
      let stdout = ''
      let stderr = ''
      const timer = setTimeout(() => {
        child.kill('SIGTERM')
        reject(new Error('配对超时，请检查后端是否运行'))
      }, 45_000)
      child.stdout.setEncoding('utf8')
      child.stderr.setEncoding('utf8')
      child.stdout.on('data', (chunk) => {
        stdout += chunk
      })
      child.stderr.on('data', (chunk) => {
        stderr += chunk
      })
      child.once('error', (error) => {
        clearTimeout(timer)
        reject(error)
      })
      child.once('exit', (codeValue) => {
        clearTimeout(timer)
        const payload = parseLastJson(stdout)
        if (codeValue === 0 && payload && payload.paired) {
          this.lastError = null
          resolve({ ...payload, status: this.status() })
          return
        }
        const failure = parseLastJson(stderr)
        reject(new Error(failure?.message || stderr.trim() || `Worker 配对失败（退出码 ${codeValue}）`))
      })
    })
  }

  start() {
    const availability = this.availability()
    if (!availability.available) {
      throw new Error('本地 Browser Worker 尚未构建')
    }
    if (this.child && this.child.exitCode === null) {
      return this.status()
    }
    if (!this.paired()) {
      throw new Error('本机尚未配对，请先生成并兑换配对码')
    }
    this.stopping = false
    this.lastError = null
    const child = this.nodeSpawn([this.entry, 'worker', 'run'], { stdio: ['ignore', 'pipe', 'pipe'] })
    this.child = child
    let stdoutBuffer = ''
    let stderrBuffer = ''
    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')
    child.stdout.on('data', (chunk) => {
      stdoutBuffer += chunk
      const lines = stdoutBuffer.split(/\r?\n/)
      stdoutBuffer = lines.pop() || ''
      for (const line of lines) {
        if (!line.trim().startsWith('{')) continue
        try {
          const event = JSON.parse(line)
          this.lastEvent = event
          this.notify({ type: 'event', event })
        } catch {
          // Ignore non-protocol output from third-party libraries.
        }
      }
    })
    child.stderr.on('data', (chunk) => {
      stderrBuffer += chunk
      const lines = stderrBuffer.split(/\r?\n/)
      stderrBuffer = lines.pop() || ''
      for (const line of lines) {
        if (!line.trim()) continue
        const failure = parseLastJson(line)
        this.lastError = failure?.message || line.trim()
        this.notify({ type: 'error', message: this.lastError })
      }
    })
    child.once('exit', (code, signal) => {
      this.child = null
      if (!this.stopping && code !== 0) {
        this.lastError = this.lastError || `Worker 意外退出（code=${code}, signal=${signal || 'none'}）`
      }
      this.notify({ type: 'status', status: this.status() })
    })
    this.notify({ type: 'status', status: this.status() })
    return this.status()
  }

  stop() {
    this.stopping = true
    if (this.child && this.child.exitCode === null) {
      this.child.kill('SIGTERM')
      setTimeout(() => {
        if (this.child && this.child.exitCode === null) this.child.kill('SIGKILL')
      }, 5_000).unref()
    }
    return this.status()
  }
}

module.exports = { BrowserWorkerController }
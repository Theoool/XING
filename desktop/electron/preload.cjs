/* 预加载：渲染层能碰到的原生能力，只有下面这几个。
 * 不暴露 ipcRenderer 本体 —— 一旦暴露，渲染层就能发任意通道，
 * 等于把主进程的全部权限交出去。 */
const { contextBridge, ipcRenderer } = require('electron')

const on = (channel) => (handler) => {
  const listener = (_event, payload) => handler(payload)
  ipcRenderer.on(channel, listener)
  return () => ipcRenderer.removeListener(channel, listener)
}

contextBridge.exposeInMainWorld('xing', {
  isDesktop: true,
  info: () => ipcRenderer.invoke('app:info'),

  window: {
    minimize: () => ipcRenderer.invoke('window:minimize'),
    toggleMaximize: () => ipcRenderer.invoke('window:toggle-maximize'),
    close: () => ipcRenderer.invoke('window:close'),
    isMaximized: () => ipcRenderer.invoke('window:is-maximized'),
    onState: on('window:state'),
  },

  settings: {
    get: () => ipcRenderer.invoke('settings:get'),
    set: (patch) => ipcRenderer.invoke('settings:set', patch),
  },

  oauth: {
    github: () => ipcRenderer.invoke('oauth:github'),
  },

  browserWorker: {
    status: () => ipcRenderer.invoke('browser-worker:status'),
    identity: () => ipcRenderer.invoke('browser-worker:identity'),
    pair: (payload) => ipcRenderer.invoke('browser-worker:pair', payload),
    start: () => ipcRenderer.invoke('browser-worker:start'),
    stop: () => ipcRenderer.invoke('browser-worker:stop'),
    onEvent: on('browser-worker:event'),
  },

  openExternal: (url) => ipcRenderer.invoke('shell:open-external', url),
  saveFile: (name, data) => ipcRenderer.invoke('file:save', { name, data }),
  pickFiles: () => ipcRenderer.invoke('dialog:open-files'),
  clipboard: {
    writeHtml: (html, text) => ipcRenderer.invoke('clipboard:write-html', { html, text }),
    writeImage: (dataUrl) => ipcRenderer.invoke('clipboard:write-image', dataUrl),
  },

  menu: {
    onImport: on('menu:import'),
    onNewSession: on('menu:new-session'),
    onExport: on('menu:export'),
    onPalette: on('menu:palette'),
    onTheme: on('menu:theme'),
    onDiagnostics: on('menu:diagnostics'),
  },
})

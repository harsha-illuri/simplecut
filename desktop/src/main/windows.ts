import { join } from 'node:path'
import { BrowserWindow, nativeTheme, shell } from 'electron'
import type { RecordingsTarget, SettingsPane } from '../shared/types'

const testing = process.env.SIMPLECUT_TEST === '1'
const mac = process.platform === 'darwin'
// `bg` and `text` from the tokens, for what draws before the page does
const colors = () => nativeTheme.shouldUseDarkColors ? { ground: '#0e0e0e', words: '#f5f5f5' } : { ground: '#f0f0f0', words: '#141414' }
const overlay = () => ({ color: colors().ground, symbolColor: colors().words, height: 48 })

function make(page: string, hash: string, options: Electron.BrowserWindowConstructorOptions): BrowserWindow {
  const window = new BrowserWindow({
    useContentSize: true, backgroundColor: colors().ground, show: !testing,  // tests run without taking over the screen
    ...options,
    webPreferences: {
      preload: join(import.meta.dirname, '../preload/index.cjs'),
      sandbox: true, contextIsolation: true, nodeIntegration: false,
      backgroundThrottling: false,  // the film keeps playing when another window covers it
      autoplayPolicy: 'no-user-gesture-required',
    },
  })
  // A window only ever shows the app. A song's page opens in the browser.
  window.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://')) void shell.openExternal(url)
    return { action: 'deny' }
  })
  window.webContents.on('will-navigate', (e) => e.preventDefault())
  window.on('page-title-updated', (e) => e.preventDefault())
  const dev = process.env.ELECTRON_RENDERER_URL
  if (dev) void window.loadURL(`${dev}/${page}.html#${hash}`)
  else void window.loadFile(join(import.meta.dirname, `../renderer/${page}.html`), { hash })
  return window
}

let main: BrowserWindow | null = null
let settings: BrowserWindow | null = null

export function openMain(): BrowserWindow {
  if (main) { main.show(); return main }
  main = make(process.env.SIMPLECUT_PAGE ?? 'index', '', {
    title: 'SimpleCut', width: 1440, height: 900, minWidth: 1280, minHeight: 800,
    titleBarStyle: 'hidden', trafficLightPosition: { x: 20, y: 28 }, titleBarOverlay: mac ? true : overlay(),
  })
  main.on('closed', () => { main = null })
  return main
}

export function openSettings(pane?: SettingsPane): void {
  if (settings) {
    if (pane) settings.webContents.send('pane', pane)
    if (!testing) settings.show()
    return
  }
  settings = make('index', pane ? `settings/${pane}` : 'settings', { title: 'Settings', width: 920, height: 720, minWidth: 860, minHeight: 600, fullscreenable: false })
  settings.on('closed', () => { settings = null })
}

const recordings = new Map<string, BrowserWindow>()
export function openRecordings(target: RecordingsTarget, title: string): void {
  const hash = `recordings/${encodeURIComponent(JSON.stringify(target))}`
  const key = JSON.stringify([target.event, target.project, target.take])
  const have = recordings.get(key)
  if (have) { if (!testing) have.show(); return }
  const window = make('index', hash, { title, width: 1320, height: 820, minWidth: 1100, minHeight: 680 })
  recordings.set(key, window)
  window.on('closed', () => recordings.delete(key))
}

export function followTheme(): void {
  nativeTheme.on('updated', () => {
    for (const w of BrowserWindow.getAllWindows()) w.setBackgroundColor(colors().ground)
    if (!mac) main?.setTitleBarOverlay(overlay())
  })
}

/** Send something to every window, or to all but the one it came from. */
export function tell(channel: string, value: unknown, except?: BrowserWindow | null): void {
  for (const w of BrowserWindow.getAllWindows()) if (w !== except && !w.isDestroyed()) w.webContents.send(channel, value)
}

export const onlySettingsLeft = (): boolean => !main && !recordings.size

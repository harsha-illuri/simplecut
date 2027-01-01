import { join } from 'node:path'
import { BrowserWindow, nativeTheme, shell } from 'electron'

const testing = process.env.SIMPLECUT_TEST === '1'
const mac = process.platform === 'darwin'
// `bg` and `text` from the tokens, for what draws before the page does
const colors = () => nativeTheme.shouldUseDarkColors ? { ground: '#0e0e0e', words: '#f5f5f5' } : { ground: '#f0f0f0', words: '#141414' }
const overlay = () => ({ color: colors().ground, symbolColor: colors().words, height: 48 })

function make(page: string, options: Electron.BrowserWindowConstructorOptions): BrowserWindow {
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
  // Chromium on Windows draws a hidden window once a second, so there a test's window is shown, but can't be seen or pressed.
  // On Linux it's the same, and nothing hides one that is shown: tests run on a screen of their own there (xvfb-run).
  if (testing && process.platform === 'linux') window.showInactive()
  if (testing && process.platform === 'win32') { window.setOpacity(0); window.setIgnoreMouseEvents(true); window.setSkipTaskbar(true); window.showInactive() }
  // A window only ever shows the app. A song's page opens in the browser.
  window.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://')) void shell.openExternal(url)
    return { action: 'deny' }
  })
  window.webContents.on('will-navigate', (e) => e.preventDefault())
  window.on('page-title-updated', (e) => e.preventDefault())
  const dev = process.env.ELECTRON_RENDERER_URL
  if (dev) void window.loadURL(`${dev}/${page}.html`)
  else void window.loadFile(join(import.meta.dirname, `../renderer/${page}.html`))
  return window
}

let main: BrowserWindow | null = null

export function openMain(): BrowserWindow {
  if (main) { main.show(); return main }
  main = make(process.env.SIMPLECUT_PAGE ?? 'index', {
    title: 'SimpleCut', width: 1440, height: 900, minWidth: 1280, minHeight: 800,
    titleBarStyle: 'hidden', trafficLightPosition: { x: 20, y: 28 }, titleBarOverlay: mac ? true : overlay(),
  })
  main.on('closed', () => { main = null })
  return main
}

export function followTheme(): void {
  nativeTheme.on('updated', () => {
    for (const w of BrowserWindow.getAllWindows()) w.setBackgroundColor(colors().ground)
    if (!mac) main?.setTitleBarOverlay(overlay())
  })
}

/** Send something to the window. */
export function tell(channel: string, value: unknown): void {
  for (const w of BrowserWindow.getAllWindows()) if (!w.isDestroyed()) w.webContents.send(channel, value)
}

export const closed = (): boolean => !main

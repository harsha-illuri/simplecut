import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { app, ipcMain, nativeTheme } from 'electron'

/** Dark, light, or whatever the computer uses. Kept with the app, not the library: it's about this screen. */
export type Appearance = 'system' | 'dark' | 'light'
const isAppearance = (v: unknown): v is Appearance => v === 'system' || v === 'dark' || v === 'light'

export function setUpAppearance(): void {
  const file = join(app.getPath('userData'), 'appearance.json')
  try {
    const saved: unknown = JSON.parse(readFileSync(file, 'utf8'))
    if (isAppearance(saved)) nativeTheme.themeSource = saved
  } catch { /* not chosen yet: follow the computer */ }
  ipcMain.handle('appearance', () => nativeTheme.themeSource)
  ipcMain.handle('set-appearance', (_, value: unknown) => {
    if (!isAppearance(value)) throw new Error('Not an appearance')
    nativeTheme.themeSource = value
    mkdirSync(app.getPath('userData'), { recursive: true })
    writeFileSync(file, JSON.stringify(value))
  })
}

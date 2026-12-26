import { Menu, type MenuItemConstructorOptions } from 'electron'
import type { MenuCommand } from '../shared/types'
import { openMain, openSettings } from './windows'

export function setUpMenu(): void {
  const mac = process.platform === 'darwin'
  const ask = (command: MenuCommand) => () => {
    const window = openMain()
    if (window.webContents.isLoading()) window.webContents.once('did-finish-load', () => window.webContents.send('menu', command))
    else window.webContents.send('menu', command)
  }
  const settings: MenuItemConstructorOptions = { label: 'Settings…', accelerator: 'CmdOrCtrl+,', click: () => openSettings() }
  Menu.setApplicationMenu(Menu.buildFromTemplate([
    ...(mac ? [{ role: 'appMenu', submenu: [{ role: 'about' }, { label: 'Check for Updates…', click: ask('updates') }, { type: 'separator' }, settings, { type: 'separator' }, { role: 'services' }, { type: 'separator' }, { role: 'hide' }, { role: 'hideOthers' }, { role: 'unhide' }, { type: 'separator' }, { role: 'quit' }] } satisfies MenuItemConstructorOptions] : []),
    { label: 'File', submenu: [
      { label: 'New Film…', accelerator: 'CmdOrCtrl+N', click: ask('new-project') },
      { label: 'New Event…', accelerator: 'Shift+CmdOrCtrl+N', click: ask('new-event') },
      { label: 'Back', accelerator: 'CmdOrCtrl+[', click: ask('back') },
      { type: 'separator' },
      ...(mac ? [] : [settings, { type: 'separator' } as const]),
      { role: 'close' }, ...(mac ? [] : [{ role: 'quit' } as const]),
    ] },
    { role: 'editMenu' },
    { label: 'View', submenu: [{ role: 'togglefullscreen' }, ...(process.env.ELECTRON_RENDERER_URL ? [{ role: 'reload' }, { role: 'toggleDevTools' }] as const : [])] },
    { role: 'windowMenu' },
    { role: 'help', submenu: [{ label: 'Welcome to SimpleCut', click: ask('welcome') }, ...(mac ? [] : [{ label: 'Check for Updates…', click: ask('updates') }])] },
  ]))
}

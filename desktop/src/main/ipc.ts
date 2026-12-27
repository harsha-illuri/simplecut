import { basename, join } from 'node:path'
import { app, BrowserWindow, dialog, ipcMain, type IpcMainInvokeEvent, shell } from 'electron'
import type { OnlineStatus, Machine, MachineList, Place, RecordingsTarget, SettingsPane, VideoFile } from '../shared/types'
import { type Config, config, inside, saveConfig } from './config'
import type { Engine, EngineState, Reply } from './engine'
import { findVideos, lengthOf, missing, placeOf, saveCopy, SONGS, trash, VIDEOS } from './files'
import { key, setKey } from './keys'
import { allowFile, allowFolder } from './media'
import { download, look, setUpdates, updates } from './updates'
import { openRecordings, openSettings, tell } from './windows'

/** Everything a window may ask for. The preload turns each into a function of the same name. */

const OPENVERSE = { id: 'openverse.client-id', secret: 'openverse.client-secret' }

/** Hand the engine the keys this computer keeps; it holds them in memory only. */
export async function pushKeys(engine: Engine): Promise<void> {
  const list = await engine.get<MachineList>('machines')
  for (const m of list?.machines ?? []) {
    const k = m.key ? null : key(m.id)
    if (k) await engine.request('PUT', `machines/${m.id}/key`, { key: k })
  }
  const [client_id, client_secret] = [key(OPENVERSE.id), key(OPENVERSE.secret)]
  if (client_id && client_secret && !(await engine.get<OnlineStatus>('music/online/status'))?.connected) await engine.request('PUT', 'music/online/credentials', { client_id, client_secret })
}

export function makeHandlers(engine: Engine) {
  type Win = BrowserWindow | null
  const pick = async (win: Win, options: Electron.OpenDialogOptions): Promise<string[]> => {
    const got = await (win ? dialog.showOpenDialog(win, options) : dialog.showOpenDialog(options))
    return got.canceled ? [] : got.filePaths
  }
  const restart = async (change: Partial<Config>) => {
    saveConfig(change)
    allowFolder(config().library)
    await engine.restart()
  }
  return {
    request: async (win: Win, method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown): Promise<Reply> => {
      const reply = await engine.request(method, path, body)
      if (method !== 'GET' && reply.status >= 200 && reply.status < 300) tell('changed', path, win)
      return reply
    },
    engineState: (_: Win): { state: EngineState; active: typeof engine.active } => ({ state: engine.state, active: engine.active }),
    restartEngine: (_: Win): Promise<void> => engine.restart(),
    config: (_: Win): Config & { home: string; inside: boolean } => ({ ...config(), home: app.getPath('home'), inside: !!inside() && config().engineDir === inside() }),
    changeConfig: (_: Win, change: Partial<Pick<Config, 'library' | 'engineDir' | 'port'>>): Promise<void> => restart(change),

    updates: (_: Win) => updates(),
    lookForUpdate: (_: Win): Promise<boolean> => look(),
    setUpdates: (_: Win, on: boolean): void => setUpdates(on === true),
    downloadUpdate: (_: Win): Promise<void> => download(),

    openSettings: (_: Win, pane?: SettingsPane): void => openSettings(pane),
    openRecordings: (_: Win, target: RecordingsTarget, title: string): void => openRecordings(target, title),
    /** Words for the film's own window, from the recordings window. */
    tellFilm: (win: Win, project: string, notice: string): void => tell('film-notice', { project, notice }, win),

    chooseFolder: async (win: Win, start: string | null, button: string): Promise<string | null> =>
      (await pick(win, { properties: ['openDirectory', 'createDirectory'], buttonLabel: button, ...(start ? { defaultPath: start } : {}) }))[0] ?? null,
    chooseVideos: async (win: Win): Promise<string[]> => {
      // Windows can't offer files and folders in one panel.
      if (process.platform === 'darwin') return pick(win, { properties: ['openFile', 'openDirectory', 'multiSelections'], filters: [{ name: 'Videos', extensions: VIDEOS }] })
      return pick(win, { properties: ['openDirectory', 'multiSelections'] })
    },
    chooseLuts: (win: Win): Promise<string[]> => pick(win, { properties: ['openFile', 'multiSelections'], buttonLabel: 'Add', filters: [{ name: 'LUTs', extensions: ['cube', '3dl'] }] }),
    chooseMusic: async (win: Win): Promise<string[]> => process.platform === 'darwin'
      ? pick(win, { properties: ['openFile', 'openDirectory', 'multiSelections'], filters: [{ name: 'Music', extensions: SONGS }] })
      : pick(win, { properties: ['openDirectory', 'multiSelections'] }),

    findVideos: async (_: Win, paths: string[]): Promise<VideoFile[]> => {
      const found = await findVideos(paths)
      for (const v of found) allowFile(v.path)
      return found
    },
    placeOf: (_: Win, paths: string[]): Promise<Place> => placeOf(paths, config().library),
    lengthOf: (_: Win, path: string): Promise<number | null> => lengthOf(path),
    missing: (_: Win, paths: string[]): Promise<string[]> => missing(paths),
    /** UI tests can't drag from the Finder, so they hand the New Event sheet its footage. */
    testFootage: (_: Win): string[] => process.env.SIMPLECUT_UITEST_FOOTAGE ? [process.env.SIMPLECUT_UITEST_FOOTAGE] : [],

    show: (_: Win, path: string): void => shell.showItemInFolder(path),
    play: async (_: Win, path: string): Promise<void> => { if (path.endsWith('.mp4')) await shell.openPath(path) },
    trash: (_: Win, paths: string[]): Promise<void> => trash(paths, config().library),
    /** Copy the film somewhere people will find it. */
    saveCopy: async (win: Win, project: string, title: string): Promise<void> => {
      const from = join(config().library, 'projects', basename(project), 'render', 'plan.mp4')
      const options = { defaultPath: join(app.getPath('videos'), `${title.replace(/[/\\:]/g, '-')}.mp4`), filters: [{ name: 'Film', extensions: ['mp4'] }] }
      const got = await (win ? dialog.showSaveDialog(win, options) : dialog.showSaveDialog(options))
      if (got.canceled || !got.filePath) return
      await saveCopy(from, got.filePath)
      shell.showItemInFolder(got.filePath)
    },

    // Keys are kept here and handed to the engine; no window gets one back.
    addMachine: async (win: Win, machine: { name: string; url: string; model: string; remote: boolean }, apiKey: string): Promise<Reply> => {
      const r = await engine.request('POST', 'machines', machine)
      if (r.status < 300 && r.status >= 200 && apiKey) await keepKey((r.data as Machine).id, apiKey)
      tell('changed', 'machines', win)
      return r
    },
    setMachineKey: (_: Win, id: string, apiKey: string | null): Promise<void> => keepKey(id, apiKey),
    connectOpenverse: async (win: Win, email: string): Promise<Reply> => {
      const r = await engine.request('POST', 'music/online/register', { email })
      if (r.status !== 200) return r
      const got = r.data as { client_id: string; client_secret: string }
      setKey(OPENVERSE.id, got.client_id)
      setKey(OPENVERSE.secret, got.client_secret)
      tell('changed', 'music/online', win)
      return { status: 200, data: null }
    },
    disconnectOpenverse: async (win: Win): Promise<void> => {
      setKey(OPENVERSE.id, null)
      setKey(OPENVERSE.secret, null)
      await engine.request('PUT', 'music/online/credentials', { client_id: null, client_secret: null })
      tell('changed', 'music/online', win)
    },
  }

  async function keepKey(id: string, value: string | null): Promise<void> {
    setKey(id, value || null)
    await engine.request('PUT', `machines/${id}/key`, { key: value || null })
  }
}

export type Handlers = ReturnType<typeof makeHandlers>

export function listen(handlers: Handlers): void {
  for (const [name, handler] of Object.entries(handlers)) {
    ipcMain.handle(name, (e: IpcMainInvokeEvent, ...args: unknown[]) => {
      if (e.senderFrame !== e.sender.mainFrame) throw new Error('Not a window of this app')
      return (handler as (win: BrowserWindow | null, ...args: unknown[]) => unknown)(BrowserWindow.fromWebContents(e.sender), ...args)
    })
  }
}


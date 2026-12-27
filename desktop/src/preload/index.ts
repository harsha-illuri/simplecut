import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { Appearance } from '../main/appearance'
import type { EngineState } from '../main/engine'
import type { Handlers } from '../main/ipc'
import type { Job, MenuCommand, SettingsPane, Updates } from '../shared/types'

/** Everything the window may ask of the Mac or PC it runs on. */

type Rest<F> = F extends (win: never, ...args: infer A) => infer R ? (...args: A) => Promise<Awaited<R>> : never
type Asks = { [K in keyof Handlers]: Rest<Handlers[K]> }
const names: Record<keyof Handlers, true> = {
  request: true, engineState: true, restartEngine: true, config: true, changeConfig: true, openSettings: true, openRecordings: true, tellFilm: true, chooseFolder: true, chooseVideos: true, chooseLuts: true,
  chooseMusic: true, findVideos: true, placeOf: true, lengthOf: true, missing: true, testFootage: true, show: true, play: true, trash: true, saveCopy: true, addMachine: true, setMachineKey: true,
  connectOpenverse: true, disconnectOpenverse: true, updates: true, lookForUpdate: true, setUpdates: true, downloadUpdate: true,
}
const asks = Object.fromEntries(Object.keys(names).map((n) => [n, (...args: unknown[]) => ipcRenderer.invoke(n, ...args)])) as Asks

interface Heard { 'engine-state': EngineState; jobs: Job[]; 'job-finished': Job; changed: string; 'film-notice': { project: string; notice: string }; menu: MenuCommand; pane: SettingsPane; updates: Updates }

const desktop = {
  ...asks,
  platform: process.platform,
  appearance: (): Promise<Appearance> => ipcRenderer.invoke('appearance'),
  setAppearance: (a: Appearance): Promise<void> => ipcRenderer.invoke('set-appearance', a),
  /** Where a file dropped on the window is. */
  pathOf: (file: File): string => webUtils.getPathForFile(file),
  on: <K extends keyof Heard>(channel: K, hear: (value: Heard[K]) => void): (() => void) => {
    const listener = (_: unknown, value: Heard[K]) => hear(value)
    ipcRenderer.on(channel, listener)
    return () => { ipcRenderer.off(channel, listener) }
  },
}

export type Desktop = typeof desktop
contextBridge.exposeInMainWorld('desktop', desktop)

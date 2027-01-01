import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'
import { app } from 'electron'

/** Where the engine and the library are. The environment wins (tests, development), then what Settings saved, then what
 * the first Mac app was set to, so both open the same library. */
export interface Config { engineDir: string; library: string; port: number; endpoint: string }
/** What the app keeps for itself, beside where things are. */
interface Saved extends Config { /** Look for a newer SimpleCut. */ updates: boolean }

const file = () => join(app.getPath('userData'), 'config.json')

export function saved(): Partial<Saved> {
  try { return JSON.parse(readFileSync(file(), 'utf8')) as Partial<Saved> } catch { return {} }
}

/** A setting of the SwiftUI app, or nothing. */
function fromMacApp(key: string): string | undefined {
  if (process.platform !== 'darwin' || process.env.SIMPLECUT_TEST === '1') return undefined
  try { return execFileSync('/usr/bin/defaults', ['read', 'dev.simplecut.app', key], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim() || undefined } catch { return undefined }
}

/** The same as the engine's own (spike/system.py). */
const defaultLibrary = () => join(process.platform === 'darwin' ? join(homedir(), 'Library/Application Support')
  : process.platform === 'linux' ? process.env.XDG_DATA_HOME?.startsWith('/') ? process.env.XDG_DATA_HOME : join(homedir(), '.local/share')
  : process.env.LOCALAPPDATA ?? app.getPath('appData'), 'SimpleCut')

/** Put here by install.sh, which is how SimpleCut comes to Linux; run again, it updates it. */
export const installed = process.platform === 'linux' && process.env.SIMPLECUT_INSTALLED === '1'

/** The repo this app was built in, when it was. */
function repo(): string {
  const dir = resolve(app.getAppPath(), '..')
  return existsSync(join(dir, 'engine', '__main__.py')) ? dir : ''
}

/** The engine inside the installed app (scripts/engine.sh, or scripts/engine.py on Windows), with its own Python and ffmpeg. */
export const inside = (): string => app.isPackaged ? join(process.resourcesPath, 'engine') : ''

export function config(): Config {
  const env = process.env
  const own = saved()
  if (env.SIMPLECUT_TEST === '1' && !env.SIMPLECUT_LIBRARY) return { engineDir: '', library: join(app.getPath('userData'), 'no-library'), port: 0, endpoint: '' }  // never the real one
  return {
    engineDir: env.SIMPLECUT_ENGINE_DIR ?? own.engineDir ?? (inside() || (fromMacApp('engineDir') ?? repo())),
    library: env.SIMPLECUT_LIBRARY ?? own.library ?? fromMacApp('library') ?? defaultLibrary(),
    port: Number(env.SIMPLECUT_PORT ?? own.port ?? fromMacApp('port') ?? 8765),
    endpoint: env.SIMPLECUT_ENDPOINT ?? own.endpoint ?? '',
  }
}

export function saveConfig(change: Partial<Saved>): void {
  mkdirSync(app.getPath('userData'), { recursive: true })
  writeFileSync(file(), JSON.stringify({ ...saved(), ...change }))
}

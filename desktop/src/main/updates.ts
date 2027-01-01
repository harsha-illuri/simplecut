import { app, net, shell } from 'electron'
import type { NewVersion, Updates } from '../shared/types'
import { installed, saveConfig, saved } from './config'
import { tell } from './windows'

/** Is there a newer SimpleCut? Asks GitHub's list of releases when the app opens and once a day after that, unless it's
 * turned off in Settings › Privacy. The request says nothing about the person or their films. It never downloads or
 * installs anything: Download opens the browser, on Linux at the release's page (install.sh gets it). */

const REPO = 'harsha-illuri/simplecut', PAGE = `https://github.com/${REPO}/releases/`
const testing = process.env.SIMPLECUT_TEST === '1'
const LATEST = testing ? process.env.SIMPLECUT_UPDATES ?? '' : `https://api.github.com/repos/${REPO}/releases/latest`
const DAY = 24 * 3600_000

const parts = (v: string): number[] | null => /^v?(\d+)\.(\d+)\.(\d+)$/.exec(v)?.slice(1).map(Number) ?? null
export function newer(than: string, version: string): boolean {
  const [a, b] = [parts(than), parts(version)]
  if (!a || !b) return false
  const at = a.findIndex((n, i) => n !== b[i])
  return at >= 0 && b[at]! > a[at]!
}

interface Release { tag_name?: unknown; body?: unknown; html_url?: unknown; assets?: { name?: unknown; browser_download_url?: unknown }[] }
/** What GitHub said, if it is a version newer than this one. Only addresses in our own releases are ever opened. */
export function read(r: Release, current: string): NewVersion | null {
  if (typeof r.tag_name !== 'string' || !newer(current, r.tag_name)) return null
  const ours = (u: unknown): u is string => typeof u === 'string' && u.startsWith(PAGE)
  const ending = { win32: '.exe', darwin: '.dmg' }[process.platform as string]
  const file = ending ? r.assets?.find((a) => typeof a.name === 'string' && a.name.endsWith(ending) && ours(a.browser_download_url)) : undefined
  const url = file?.browser_download_url ?? r.html_url
  if (!ours(url)) return null
  return { version: r.tag_name.replace(/^v/, ''), notes: typeof r.body === 'string' ? r.body.slice(0, 20_000) : '', url }
}

let found: NewVersion | null = null
const on = () => saved().updates !== false
export const updates = (): Updates => ({ current: app.getVersion(), on: on(), found })

/** Look now. False when GitHub couldn't be asked. */
export async function look(): Promise<boolean> {
  if (!LATEST) return false
  try {
    const r = await net.fetch(LATEST, { headers: { Accept: 'application/vnd.github+json', 'User-Agent': 'SimpleCut' }, credentials: 'omit', cache: 'no-store', signal: AbortSignal.timeout(20_000) })
    if (r.status !== 404 && !r.ok) return false  // 404: nothing released yet
    found = r.ok ? read(await r.json() as Release, app.getVersion()) : null
    tell('updates', updates())
    return true
  } catch { return false }
}

export function setUpdates(value: boolean): void {
  saveConfig({ updates: value })
  if (!value) found = null
  tell('updates', updates())
  if (value) void look()
}

export const download = async (): Promise<void> => { if (found) await shell.openExternal(found.url) }

export function followUpdates(): void {
  if (!testing && !app.isPackaged && !installed) return  // a copy run from its source updates with git
  const daily = () => { if (on()) void look() }
  daily()
  setInterval(daily, DAY)
}

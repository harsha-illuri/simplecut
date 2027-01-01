import { execFile } from 'node:child_process'
import { access, copyFile, readdir, realpath, stat, statfs } from 'node:fs/promises'
import { basename, dirname, extname, join, relative, sep } from 'node:path'
import { shell } from 'electron'
import type { Place, VideoFile } from '../shared/types'
import { toolPath } from './engine'

/** What the engine reads (spike/ingest.py VIDEO_EXTS). */
export const VIDEOS = ['mp4', 'mov', 'm4v', 'mts', 'mkv']
export const SONGS = ['mp3', 'm4a', 'wav', 'aac', 'flac', 'aif', 'aiff', 'ogg']
const isVideo = (name: string) => VIDEOS.includes(extname(name).slice(1).toLowerCase()) && !name.startsWith('.')

/** The videos among some files and inside some folders, in name order. Hidden files and packages are left out. */
export async function findVideos(paths: string[]): Promise<VideoFile[]> {
  const out = new Map<string, VideoFile>()
  const add = async (path: string, folder: string) => {
    if (!isVideo(basename(path)) || out.has(path)) return
    const s = await stat(path).catch(() => null)
    if (s?.isFile()) out.set(path, { path, name: basename(path), bytes: s.size, folder })
  }
  const walk = async (dir: string, root: string): Promise<void> => {
    const entries = await readdir(dir, { withFileTypes: true }).catch(() => [])
    entries.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }))
    for (const e of entries) {
      if (e.name.startsWith('.') || /\.(app|bundle|photoslibrary|fcpbundle|imovielibrary)$/i.test(e.name)) continue
      if (e.isDirectory()) await walk(join(dir, e.name), root)
      else await add(join(dir, e.name), relative(root, dir))
    }
  }
  for (const p of paths) {
    const root = await realpath(p).catch(() => null)
    if (!root) continue
    if ((await stat(root)).isDirectory()) await walk(root, root)
    else await add(root, '')
  }
  return [...out.values()]
}

/** What copying some videos into the library would mean: whether they're on another drive, and if they'd fit. */
export async function placeOf(paths: string[], library: string): Promise<Place> {
  let home = library
  while (!await exists(home) && dirname(home) !== home) home = dirname(home)
  const [here, disk] = await Promise.all([stat(home), statfs(home)])
  const APFS = 26  // copies there share the original's space
  let sameDisk = process.platform === 'darwin' && disk.type === APFS
  let drive: string | null = null
  for (const dir of new Set(paths.map((p) => dirname(p)))) {
    const there = await stat(dir).catch(() => null)
    if (!there || there.dev === here.dev) continue
    sameDisk = false
    drive = /^\/Volumes\/([^/]+)/.exec(dir)?.[1] ?? /^(?:\/run\/media\/[^/]+|\/media\/[^/]+|\/mnt)\/([^/]+)/.exec(dir)?.[1] ?? /^([A-Z]:)/i.exec(dir)?.[1] ?? drive
  }
  return { drive, sameDisk, free: disk.bavail * disk.bsize }
}

export const exists = (path: string): Promise<boolean> => access(path).then(() => true, () => false)

export async function missing(paths: string[]): Promise<string[]> {
  const there = await Promise.all(paths.map(exists))
  return paths.filter((_, i) => !there[i])
}

/** The library's own copies of videos go to the Trash; nothing outside the library ever does. */
export async function trash(paths: string[], library: string): Promise<void> {
  const root = await realpath(library) + sep
  for (const p of paths) {
    const real = await realpath(p).catch(() => null)
    if (real?.startsWith(root)) await shell.trashItem(real)
  }
}

export const saveCopy = (from: string, to: string): Promise<void> => copyFile(from, to)

// MARK: ffmpeg, which the engine needs too

let running = 0
const waiting: (() => void)[] = []
/** A few at a time, so a page of pictures doesn't take the whole computer. */
async function tool(program: 'ffmpeg' | 'ffprobe', args: string[]): Promise<Buffer | null> {
  if (running >= 6) await new Promise<void>((r) => waiting.push(r))
  running++
  try {
    return await new Promise((done) => {
      execFile(program, args, { encoding: 'buffer', maxBuffer: 32 << 20, timeout: 20_000, windowsHide: true, env: { ...process.env, PATH: toolPath } }, (e, out) => done(e || !out.length ? null : out))
    })
  } finally {
    running--
    waiting.shift()?.()
  }
}

const frames = new Map<string, Promise<Buffer | null>>()
/** A file's name inside ffmpeg's filters, whatever its folder is called (spike/ingest.py filter_path). */
const inFilter = (path: string) => path.replaceAll('\\', '/').replace(/[\\':]/g, '\\$&').replace(/[\\'[\],;]/g, '\\$&')

/** One frame of a video as a JPEG, in the colors of some LUT files, kept in memory for as long as it's in use. */
export function frame(path: string, at: number, width: number, luts: string[] = []): Promise<Buffer | null> {
  const key = [path, at.toFixed(2), width, ...luts].join('@')
  const have = frames.get(key)
  if (have) { frames.delete(key); frames.set(key, have); return have }
  const made = tool('ffmpeg', ['-v', 'error', '-ss', at.toFixed(3), '-i', path, '-frames:v', '1', '-an', '-vf', [`scale=${width}:-2`, ...luts.map((l) => `lut3d=file=${inFilter(l)}:interp=trilinear`)].join(','), '-q:v', '4', '-f', 'image2pipe', '-c:v', 'mjpeg', '-pix_fmt', 'yuvj420p', '-'])
  frames.set(key, made)
  void made.then((b) => { if (!b) frames.delete(key) })
  if (frames.size > 1500) frames.delete(frames.keys().next().value!)
  return made
}

export async function lengthOf(path: string): Promise<number | null> {
  const out = await tool('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path])
  const s = Number(out?.toString())
  return s > 0 ? s : null
}

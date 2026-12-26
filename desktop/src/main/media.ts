import { createReadStream } from 'node:fs'
import { stat } from 'node:fs/promises'
import { extname, isAbsolute, resolve, sep } from 'node:path'
import { Readable } from 'node:stream'
import { protocol } from 'electron'
import { frame } from './files'

/**
 * Pictures and sound for the windows, and only from files they may show: the library, videos the person just chose,
 * and files the engine named.
 *   media://local/<path>              the file itself, in ranges
 *   media://frame/<path>?at=2.5&w=320 one frame of it
 *   media://cover/<song id>           a song's cover, through the engine
 */

const TYPES: Record<string, string> = {
  '.mp4': 'video/mp4', '.m4v': 'video/mp4', '.mov': 'video/quicktime', '.mkv': 'video/x-matroska', '.mts': 'video/mp2t',
  '.m4a': 'audio/mp4', '.aac': 'audio/aac', '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.flac': 'audio/flac', '.ogg': 'audio/ogg', '.aif': 'audio/aiff', '.aiff': 'audio/aiff',
  '.jpg': 'image/jpeg', '.png': 'image/png',
}

const roots = new Set<string>()
const files = new Set<string>()
export const allowFolder = (dir: string): void => { roots.add(resolve(dir) + sep) }
export const allowFile = (path: string): void => { files.add(path) }

export function registerScheme(): void {
  protocol.registerSchemesAsPrivileged([{ scheme: 'media', privileges: { standard: true, secure: true, supportFetchAPI: true, stream: true, corsEnabled: true } }])
}

const no = (status: number) => new Response(null, { status })

export function serveMedia(cover: (id: string) => Promise<Response>): void {
  protocol.handle('media', async (request) => {
    const url = new URL(request.url)
    const named = decodeURIComponent(url.pathname).slice(1)
    if (url.host === 'cover') {
      const res = await cover(named).catch(() => null)
      return res?.ok ? new Response(res.body, { headers: { 'content-type': res.headers.get('content-type') ?? 'image/jpeg', 'cache-control': 'max-age=86400' } }) : no(404)
    }
    const path = resolve(isAbsolute(named) ? named : `/${named}`)
    const type = TYPES[extname(path).toLowerCase()]
    if (!type || !(files.has(path) || [...roots].some((r) => path.startsWith(r)))) return no(403)
    if (url.host === 'frame') {
      const width = Math.min(1920, Math.max(32, Number(url.searchParams.get('w')) || 320))
      const picture = await frame(path, Math.max(0, Number(url.searchParams.get('at')) || 0), width)
      return picture ? new Response(new Uint8Array(picture), { headers: { 'content-type': 'image/jpeg', 'cache-control': 'max-age=3600' } }) : no(404)
    }
    const size = await stat(path).then((s) => s.size, () => -1)
    if (size < 0) return no(404)
    const range = /^bytes=(\d+)-(\d*)$/.exec(request.headers.get('range') ?? '')
    const start = range ? Number(range[1]) : 0
    const end = Math.min(size - 1, range?.[2] ? Number(range[2]) : size - 1)
    const headers: Record<string, string> = { 'content-type': type, 'accept-ranges': 'bytes', 'access-control-allow-origin': '*', 'access-control-expose-headers': 'content-range, content-length, accept-ranges' }
    if (start > end) return new Response(null, { status: 416, headers: { ...headers, 'content-range': `bytes */${size}` } })
    headers['content-length'] = String(end - start + 1)
    if (range) headers['content-range'] = `bytes ${start}-${end}/${size}`
    const body = Readable.toWeb(createReadStream(path, { start, end })) as ReadableStream
    return new Response(body, { status: range ? 206 : 200, headers })
  })
}

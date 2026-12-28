// Synthetic recordings for the player test, encoded like the engine's proxies (720p, 30 fps, a keyframe a second).
// Every frame carries its recording's number and its own frame number as a row of black and white squares, and every
// recording hums at its own pitch, so a test can tell exactly what is on screen and what is heard.
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

export const dir = fileURLToPath(new URL('./media/', import.meta.url))
export const SECONDS = 60
export const takes = [0, 1, 2, 3, 4, 5].map((n) => ({
  n, file: `${dir}take${n}.mp4`, tone: 400 + 200 * n, size: n === 3 ? '404x720' : '1280x720', silent: n === 5,
}))
export const songs = [{ file: `${dir}song0.m4a`, tone: 3000, seconds: 45 }, { file: `${dir}song1.m4a`, tone: 3600, seconds: 200 }]
export const BIT = 20

const ff = (...args) => execFileSync('ffmpeg', ['-v', 'error', '-y', ...args])

export function make() {
  mkdirSync(dir, { recursive: true })
  for (const t of takes) {
    if (existsSync(t.file)) continue
    const bits = [...Array(16).keys()].map((i) => {
      const on = i < 12 ? `mod(floor(n/${2 ** i}),2)` : String((t.n >> (i - 12)) & 1)
      return `drawbox=x=iw/2-160+${i * BIT}:y=ih/2-10:w=${BIT}:h=${BIT}:color=white:t=fill:enable='${on}'`
    })
    const sound = t.silent ? 'anullsrc=r=48000:cl=stereo' : `sine=f=${t.tone}:r=48000,volume=0.8,aformat=channel_layouts=stereo`
    ff('-f', 'lavfi', '-i', `testsrc2=s=${t.size}:r=30:d=${SECONDS}`, '-f', 'lavfi', '-i', sound, '-t', String(SECONDS),
      '-vf', ['drawbox=x=iw/2-180:y=ih/2-30:w=360:h=60:color=black:t=fill', ...bits, 'format=yuv420p'].join(','),
      '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-g', '30', '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', t.file)
  }
  for (const s of songs) {
    if (!existsSync(s.file)) ff('-f', 'lavfi', '-i', `sine=f=${s.tone}:r=48000,volume=2,aformat=channel_layouts=stereo`, '-t', String(s.seconds), '-c:a', 'aac', '-b:a', '192k', s.file)
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) make()

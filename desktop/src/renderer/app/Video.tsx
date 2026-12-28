import { type Ref, type RefObject, useEffect, useImperativeHandle, useRef, useState } from 'react'
import { IconButton, Slider } from '../components'
import { Painter } from '../../player/picture'
import type { Framing } from '../../shared/types'
import { file } from './api'
import { timecode } from './words'

/** One video file, played as it is: a click or Space plays, the line under it scrubs. */
export interface VideoControl { toggle: () => void; play: () => void; pause: () => void; /** Plays, then twice and four times as fast. */ faster: () => void; seek: (t: number) => void; readonly at: number }

/** What a video is shown with: a clip's color, and its framing on the film's frame. */
export interface Shown { look?: string; view?: Framing }

export function Video({ path, shown, start = 0, ref, scrub = true, fill, onTime, onSize, 'data-testid': id }: { path: string | null; start?: number; ref?: Ref<VideoControl>; scrub?: boolean; /** Takes the room there is, instead of 16:9. */ fill?: boolean; onTime?: (t: number) => void; shown?: Shown; /** The picture's own size, once it's known. */ onSize?: (width: number, height: number) => void; 'data-testid'?: string }) {
  const video = useRef<HTMLVideoElement>(null)
  const [playing, setPlaying] = useState(false), [at, setAt] = useState(start), [length, setLength] = useState(0), [broken, setBroken] = useState<string | null>(null)
  const time = (t: number) => { setAt(t); onTime?.(t) }
  const control: VideoControl = {
    toggle: () => { const v = video.current; if (v) { if (v.paused) { v.playbackRate = 1; void v.play().catch(() => {}) } else v.pause() } },
    play: () => { void video.current?.play().catch(() => {}) }, pause: () => video.current?.pause(),
    faster: () => { const v = video.current; if (!v) return; if (v.paused) { v.playbackRate = 1; void v.play().catch(() => {}) } else v.playbackRate = Math.min(v.playbackRate * 2, 4) },
    seek: (t) => { const v = video.current; if (v) { v.currentTime = Math.max(0, Math.min(t, v.duration || t)); time(v.currentTime) } },
    get at() { return video.current?.currentTime ?? 0 },
  }
  useImperativeHandle(ref, () => control)
  // The place moves with every frame while it plays, not four times a second.
  useEffect(() => { if (!playing) return; let id = requestAnimationFrame(function go() { if (video.current) time(video.current.currentTime); id = requestAnimationFrame(go) }); return () => cancelAnimationFrame(id) }, [playing])
  const canvas = usePainted(video, path, shown)
  if (!path) return <div className="video-box" />
  return <div className={fill ? 'video-fill' : 'stack'} style={{ gap: 'var(--space-2)' }}>
    <div className="video-box" onClick={control.toggle}>
      {broken === path ? <p>This {window.desktop.platform === 'darwin' ? 'Mac' : 'computer'} can't play this format here. SimpleCut can still read it.</p>
        : <video key={path} ref={video} src={file(path)} crossOrigin="anonymous" preload={shown ? 'auto' : 'metadata'} data-testid={id} onError={() => setBroken(path)} onLoadedMetadata={(e) => { setLength(e.currentTarget.duration); onSize?.(e.currentTarget.videoWidth, e.currentTarget.videoHeight); if (start) e.currentTarget.currentTime = start }}
          onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onTimeUpdate={(e) => time(e.currentTarget.currentTime)} />}
      {broken !== path && <canvas ref={canvas} hidden data-testid="paintedVideo" />}
    </div>
    {scrub && broken !== path && <div className="row dense" style={{ flexWrap: 'nowrap' }}><IconButton icon={playing ? 'pause' : 'play'} label={playing ? 'Pause' : 'Play'} onClick={control.toggle} />
      <div className="grow"><Slider label="Position" hideLabel max={length || 1} step={0.05} value={Math.min(at, length || 1)} format={timecode} onChange={control.seek} /></div></div>}
  </div>
}

const FILM = [1280, 720] as const
const fitOnFilm = (w: number, h: number) => Math.min(FILM[0] / w, FILM[1] / h)
/** How much to zoom, in percent, so a video of this size leaves no bars on the film's frame. */
export const zoomToFill = (w: number, h: number) => Math.ceil(Math.max(FILM[0] / w, FILM[1] / h) / fitOnFilm(w, h) * 100)

/** Draws the video's frames over it with a color and a framing, as the film's player does. Hidden when there's nothing to change. */
function usePainted(video: RefObject<HTMLVideoElement | null>, path: string | null, shown: Shown | undefined): RefObject<HTMLCanvasElement | null> {
  const canvas = useRef<HTMLCanvasElement>(null), painter = useRef<Painter | null>(null), still = useRef<OffscreenCanvas | null>(null), want = useRef(shown)
  want.current = shown
  const draw = useRef(() => {
    const v = video.current, c = canvas.current, { look, view } = want.current ?? {}
    if (!c || !v) return
    // The video itself goes out of sight while its painted picture is up: on the film's frame it can have another shape.
    const show = (painted: boolean) => { c.hidden = !painted; v.style.opacity = painted ? '0' : '' }
    if (!look && !view) { show(false); return }
    if (v.readyState < 2 || !v.videoWidth) return
    const p = painter.current ??= new Painter(...FILM), s = still.current ??= new OffscreenCanvas(1, 1)
    // Framing starts from the whole picture on the film's frame, so an upright video is made to fit first, as in the player.
    const fit = view ? fitOnFilm(v.videoWidth, v.videoHeight) : 1, w = Math.round(v.videoWidth * fit), h = Math.round(v.videoHeight * fit)
    if (s.width !== w || s.height !== h) { s.width = w; s.height = h }
    s.getContext('2d')!.drawImage(v, 0, 0, w, h)
    if (view) p.size(...FILM); else p.size(w, h)
    const painted = p.paint(s, look, view)
    if (!painted) { show(false); return }
    if (c.width !== painted.width || c.height !== painted.height) { c.width = painted.width; c.height = painted.height }
    c.getContext('2d')!.drawImage(painted, 0, 0)
    show(true)
  })
  const key = JSON.stringify(shown ?? null)
  useEffect(() => {
    let old = false
    if (shown?.look) painter.current ??= new Painter(...FILM)
    void (painter.current?.ready(shown?.look) ?? Promise.resolve()).then(() => { if (!old) draw.current() })
    return () => { old = true }
  }, [key])  // eslint-disable-line
  useEffect(() => {
    const v = video.current
    if (!v) return
    let id = v.requestVideoFrameCallback(function next() { draw.current(); id = v.requestVideoFrameCallback(next) })
    const now = () => draw.current()
    v.addEventListener('loadeddata', now)
    v.addEventListener('seeked', now)
    return () => { v.cancelVideoFrameCallback(id); v.removeEventListener('loadeddata', now); v.removeEventListener('seeked', now) }
  }, [path])  // eslint-disable-line
  useEffect(() => () => { painter.current?.destroy(); painter.current = null }, [])
  return canvas
}

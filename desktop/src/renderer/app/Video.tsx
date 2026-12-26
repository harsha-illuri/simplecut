import { type Ref, useEffect, useImperativeHandle, useRef, useState } from 'react'
import { IconButton, Slider } from '../components'
import { file } from './api'
import { timecode } from './words'

/** One video file, played as it is: a click or Space plays, the line under it scrubs. */
export interface VideoControl { toggle: () => void; play: () => void; pause: () => void; /** Plays, then twice and four times as fast. */ faster: () => void; seek: (t: number) => void; readonly at: number }

export function Video({ path, start = 0, ref, scrub = true, fill, onTime, 'data-testid': id }: { path: string | null; start?: number; ref?: Ref<VideoControl>; scrub?: boolean; /** Takes the room there is, instead of 16:9. */ fill?: boolean; onTime?: (t: number) => void; 'data-testid'?: string }) {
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
  if (!path) return <div className="video-box" />
  return <div className={fill ? 'video-fill' : 'stack'} style={{ gap: 'var(--space-2)' }}>
    <div className="video-box" onClick={control.toggle}>
      {broken === path ? <p>This {window.desktop.platform === 'darwin' ? 'Mac' : 'computer'} can't play this format here. SimpleCut can still read it.</p>
        : <video key={path} ref={video} src={file(path)} preload="metadata" data-testid={id} onError={() => setBroken(path)} onLoadedMetadata={(e) => { setLength(e.currentTarget.duration); if (start) e.currentTarget.currentTime = start }}
          onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onTimeUpdate={(e) => time(e.currentTarget.currentTime)} />}
    </div>
    {scrub && broken !== path && <div className="row dense" style={{ flexWrap: 'nowrap' }}><IconButton icon={playing ? 'pause' : 'play'} label={playing ? 'Pause' : 'Play'} onClick={control.toggle} />
      <div className="grow"><Slider label="Position" hideLabel max={length || 1} step={0.05} value={Math.min(at, length || 1)} format={timecode} onChange={control.seek} /></div></div>}
  </div>
}

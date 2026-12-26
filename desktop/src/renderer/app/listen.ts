import { signal } from './signal'

/** One song plays at a time, whoever asked: a track of ours from where its beat gets going, or a song online. */
export const playing = signal<string | null>(null)
let sound: HTMLAudioElement | null = null, until: ReturnType<typeof setTimeout> | undefined

export function stop(): void {
  clearTimeout(until)
  sound?.pause()
  sound = null
  playing.set(null)
}

/** `taste` starts a quarter in and stops after 30 seconds. */
export function listen(id: string, url: string, taste = false): void {
  if (playing.get() === id) { stop(); return }
  stop()
  const a = sound = new Audio(url)
  a.volume = 0.8
  a.onended = stop
  a.onerror = () => { if (sound === a) stop() }
  if (taste) {
    a.onloadedmetadata = () => { a.currentTime = Math.min(a.duration * 0.25, 45) }
    until = setTimeout(stop, 30_000)
  }
  playing.set(id)
  void a.play().catch(() => { if (sound === a) stop() })
}

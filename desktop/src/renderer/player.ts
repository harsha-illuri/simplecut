import type { Film } from '../player/film'
import { FilmPlayer } from '../player/player'
import duckWorklet from '../player/duck.worklet.js?url'

// The player test page: a canvas, Play and a slider. The real screens replace it in phase 1.
const canvas = document.querySelector<HTMLCanvasElement>('#film')!
const button = document.querySelector<HTMLButtonElement>('#play')!
const slider = document.querySelector<HTMLInputElement>('#at')!
const label = document.querySelector<HTMLSpanElement>('#time')!

const player = new FilmPlayer(canvas)
const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`
const update = () => {
  slider.max = String(player.duration)
  slider.value = String(player.time)
  label.textContent = `${clock(player.time)} / ${clock(player.duration)}`
  button.textContent = player.playing ? 'Pause' : 'Play'
}
player.onframe = update
player.onend = update
button.onclick = async () => { if (player.playing) player.pause(); else await player.play(); update() }
slider.oninput = () => void player.seek(Number(slider.value)).then(update)

declare global { interface Window { player: FilmPlayer; duckWorklet: string; open_: (f: Film) => Promise<void> } }
window.player = player
window.duckWorklet = duckWorklet
window.open_ = async (f) => { await player.load(f); update() }

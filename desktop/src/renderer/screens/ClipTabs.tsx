import { type ReactNode, useEffect, useRef, useState } from 'react'
import { Button, Checkbox, LookTile, menuButton, More, Notice, SegmentedControl, Slider, Stepper, TextField, ToggleButton } from '../components'
import type { ClipColor, ClipTitle, ColorSlider, Framing, Look } from '../../shared/types'
import { frame, useData } from '../app/api'
import { lookOf } from '../app/film'
import { chapterTitle } from '../app/words'
import type { Pos, Shared } from './Cut'

/** What can be done to one clip's picture: its color, its framing and speed, and words over it. Dragging a slider shows
 * at once in the film; letting go saves it. */

type Panels = Shared
const idOf = (p: Pos) => `${p.chapter}.${p.index}`

/** Values being dragged, on top of what's saved. `show` tries them in the player, `save` writes them down. */
function useDraft<T extends object>(show: (draft: T) => void, save: (draft: T) => Promise<void>) {
  const [draft, setDraft] = useState<T>({} as T), last = useRef<T>({} as T)
  const drag = (to: T) => { last.current = { ...last.current, ...to }; setDraft(last.current); show(last.current) }
  const commit = async (to?: T) => {
    if (to) drag(to)
    const mine = last.current
    if (!Object.keys(mine).length) return
    await save(mine)
    if (last.current === mine) { last.current = {} as T; setDraft(last.current) }  // unless another slider moved meanwhile
  }
  return { draft, drag, commit }
}

// MARK: color

const LOOKS: [Look | null, string][] = [[null, 'As filmed'], ['warm', 'Warm'], ['cool', 'Cool'], ['vivid', 'Vivid'], ['soft', 'Soft'], ['film', 'Film'], ['bw', 'B & W']]
const FIRST: [ColorSlider, string][] = [['exposure', 'Exposure'], ['contrast', 'Contrast'], ['temperature', 'Warmth'], ['saturation', 'Saturation']]
const LIGHT: [ColorSlider, string][] = [['highlights', 'Highlights'], ['shadows', 'Shadows'], ['whites', 'Whites'], ['blacks', 'Blacks']]
const TONE: [ColorSlider, string][] = [['vibrance', 'Vibrance'], ['tint', 'Tint'], ['hue', 'Hue']]
const signed = (v: number) => v > 0 ? `+${v}` : v < 0 ? `−${-v}` : '0'

/** Something tried in the picture before it's saved: `look` for the player, `view` for the framing. */
export interface Tried { look?: string; view?: Framing }

/** The color of a clip, or of a whole recording. `onTry` shows a change at once, null goes back to what's saved. */
export function ColorControls({ saved, picture, busy, onTry, onSave, onAuto, onReset, autoTitle, children }: {
  saved: ClipColor; picture: { path?: string | null; at: number }; busy: boolean; autoTitle: string; children?: ReactNode
  onTry: (does: Tried | null) => void; onSave: (values: Partial<ClipColor>) => Promise<void>; onAuto: (on: boolean) => void; onReset: () => void
}) {
  const [before, setBefore] = useState(false)
  const { draft, drag, commit } = useDraft<Partial<ClipColor>>((d) => { setBefore(false); onTry({ look: lookOf({ ...saved, ...d }) }) }, onSave)
  const now = { ...saved, ...draft }, changed = !!lookOf(now)
  const slider = ([k, name]: [ColorSlider, string]) => <Slider key={k} label={name} min={-100} max={100} origin={0} value={now[k] ?? 0} format={signed} data-testid={`color-${k}`}
    onChange={(v) => drag({ [k]: v })} onCommit={(v) => { if (v !== (saved[k] ?? 0)) void commit({ [k]: v }) }} />
  return <>
    <div className="row nowrap"><ToggleButton on={!!saved.auto} icon="suggest" disabled={busy} title={autoTitle} data-testid="autoColor" onChange={(on) => { setBefore(false); onAuto(on) }}>Auto</ToggleButton>
      <ToggleButton on={before} disabled={!changed} title="See it as it was filmed" data-testid="colorBefore" onChange={(on) => { setBefore(on); onTry(on ? { look: undefined } : null) }}>Before</ToggleButton><span className="grow" />
      <Button size="sm" variant="ghost" flush="end" disabled={!changed || busy} data-testid="colorReset" onClick={() => { setBefore(false); onReset() }}>Reset</Button></div>
    <div className="swaps" role="radiogroup" aria-label="Look">{LOOKS.map(([look, name]) => <LookTile key={name} name={name} selected={(now.look ?? null) === look} disabled={busy} data-testid={`look-${look ?? 'none'}`}
      image={frame(picture.path, picture.at, 240, { look: lookOf({ ...saved, look }) })} onClick={() => void commit({ look })} />)}</div>
    <div className="sliders dense">{FIRST.map(slider)}</div>
    <More label="More sliders"><div className="sliders dense">{[...LIGHT, ...TONE].map(slider)}</div></More>
    {children}
  </>
}

export function ClipColorTab({ at, film, edit, busy }: Panels) {
  const { clip, pos, proxy } = at, id = idOf(pos)
  const applyTo = (label: string, to: 'recording' | 'chapter' | 'film') => ({ label, onSelect: () => void edit({ op: 'copy_color', ...pos, to }, pos) })
  return <ColorControls saved={clip.color ?? {}} picture={{ path: proxy, at: (clip.take_in + clip.take_out) / 2 }} busy={busy} autoTitle="SimpleCut evens out this clip's light and color"
    onTry={(does) => film.try(id, does)} onSave={(values) => edit({ op: 'color', ...pos, values }, pos)}
    onAuto={(on) => void edit({ op: 'auto_color', ...pos, on }, pos)} onReset={() => void edit({ op: 'color', ...pos, reset: true }, pos)}>
    <span className="grow" />
    <Button wide data-testid="copyColor" {...menuButton('Use this color for', [applyTo('All clips from this recording', 'recording'), applyTo('All clips in this chapter', 'chapter'), applyTo('The whole film', 'film')])}>Use this color for…</Button>
  </ColorControls>
}

// MARK: framing, speed, shake

const SPEEDS = [0.25, 0.5, 1, 2, 4]
const SPEED_NAMES: Record<number, string> = { 0.25: '¼×', 0.5: '½×', 1: '1×', 2: '2×', 4: '4×' }

/** The framing of a clip, or of a whole recording. `fill`: the zoom that covers the film's frame. */
export function FrameControls({ saved, fill, busy, onTry, onSave }: { saved: Framing; fill: number | null; busy: boolean; onTry: (view: Framing) => void; onSave: (values: Framing) => Promise<void> }) {
  const whole = (d: Framing) => { const { zoom = 100, x = 0, y = 0, turn = 0 } = { ...saved, ...d }; return { zoom, x, y, turn } }
  const { draft, drag, commit } = useDraft<Framing>((d) => onTry(whole(d)), (d) => onSave(whole(d)))
  const now = whole(draft), room = now.zoom > 100 || now.turn !== 0
  const slider = (k: keyof Framing, name: string, min: number, max: number, format: (v: number) => string, more: { step?: number; disabled?: boolean } = {}) => <Slider label={name} min={min} max={max} origin={k === 'zoom' ? 100 : 0} value={now[k]} format={format} data-testid={`frame-${k}`} {...more}
    onChange={(v) => drag({ [k]: v })} onCommit={(v) => { if (v !== whole({})[k]) void commit({ [k]: v }) }} />
  return <>
    <div className="row between"><h3 className="type-control-label">Framing</h3><Button size="sm" variant="ghost" flush="end" disabled={!Object.keys(saved).length || busy} data-testid="frameReset" onClick={() => void onSave({})}>Reset</Button></div>
    <div className="sliders dense">{slider('zoom', 'Zoom', 100, 400, (v) => `${v}%`)}
      {slider('x', 'Left, right', -100, 100, signed, { disabled: !room })}{slider('y', 'Up, down', -100, 100, signed, { disabled: !room })}
      {slider('turn', 'Straighten', -20, 20, (v) => `${signed(v)}°`, { step: 0.5 })}</div>
    {fill !== null && fill > 101 && fill <= 400 && now.zoom < fill && <Button wide icon="expand" disabled={busy} title="Zoom in until there are no bars beside it" data-testid="fillFrame" onClick={() => void commit({ zoom: fill })}>Fill the frame</Button>}
  </>
}

export function ClipFrameTab({ at, film, edit, busy }: Panels) {
  const { clip, pos } = at, id = idOf(pos), can = useData<{ steady: boolean }>('abilities')?.steady, [steadying, setSteadying] = useState(false), speed = clip.speed ?? 1
  const steady = async (on: boolean) => { setSteadying(on); await edit({ op: 'steady', ...pos, on }, pos); setSteadying(false) }
  return <>
    <FrameControls saved={clip.frame ?? {}} fill={film.covers(id)} busy={busy} onTry={(view) => film.try(id, { view, look: lookOf(clip.color) })} onSave={(values) => edit({ op: 'frame', ...pos, values }, pos)} />
    <h3 className="type-control-label">Speed</h3>
    <SegmentedControl label="Speed" value={speed} options={SPEEDS.map((value) => ({ value, label: SPEED_NAMES[value]! }))} data-testid="speed" onChange={(v) => void edit({ op: 'speed', ...pos, speed: v }, pos)} />
    {speed !== 1 && <p className="note quiet" data-testid="speedNote">{SPEEDS.includes(speed) ? '' : `${speed}×. `}Plays without its own sound; the music goes on.{speed < 1 ? ' Smoothest with footage filmed at 60 frames a second or more.' : ''}</p>}
    <h3 className="type-control-label">Shake</h3>
    <Checkbox label={steadying ? 'Steadying…' : 'Steady this clip'} checked={!!clip.steady || steadying} disabled={busy || can === false} data-testid="steady" onChange={(on) => void steady(on)} />
    <p className="note quiet">{can === false ? "This computer's ffmpeg can't do this." : 'Zooms in a little to make up for the movement. Takes a few seconds.'}</p>
  </>
}

// MARK: words

export function ClipTitleTab({ at, plan, edit, busy, seek, film }: Panels) {
  const { clip, pos } = at, t = clip.title, [text, setText] = useState(t?.text ?? ''), [note, setNote] = useState(t?.note ?? '')
  useEffect(() => { setText(t?.text ?? ''); setNote(t?.note ?? '') }, [t?.text, t?.note])
  const save = async (to: Partial<ClipTitle> = {}) => {
    const next = { text: text.trim(), note: note.trim(), place: t?.place ?? 'middle', seconds: t?.seconds ?? 4, ...to } as const
    if (next.text === (t?.text ?? '') && next.note === (t?.note ?? '') && (!t || next.place === t.place && next.seconds === t.seconds)) return
    await edit({ op: 'title', ...pos, ...next }, pos)
    if (!film.moving && film.now < at.start + 1) seek(at.start + 1)  // the words have faded in by then
  }
  const enter = { onBlur: () => void save(), onKeyDown: (e: { key: string; currentTarget: HTMLElement }) => { if (e.key === 'Enter') e.currentTarget.blur() }, maxLength: 80 }
  const chapter = chapterTitle(plan.chapters[pos.chapter]!.name)
  return <>
    <TextField label="Title" value={text} onChange={setText} placeholder={pos.chapter + pos.index === 0 ? plan.title : chapter} data-testid="titleText" {...enter} />
    <TextField label="Smaller line" value={note} onChange={setNote} placeholder="A date, a place…" data-testid="titleNote" {...enter} />
    {!text && <Button size="sm" disabled={busy} style={{ alignSelf: 'flex-start' }} data-testid="titleChapter" onClick={() => void save({ text: chapter })}>Use “{chapter}”</Button>}
    {t ? <><div className="field"><span className="label">Where</span><SegmentedControl label="Where the title goes" value={t.place} options={[{ value: 'middle', label: 'Middle' }, { value: 'corner', label: 'Corner' }]} data-testid="titlePlace" onChange={(place) => void save({ place })} /></div>
      <div className="row between"><span className="label">For how long</span><Stepper label="Seconds the title shows" value={t.seconds} min={1} max={20} format={(v) => `${v} s`} data-testid="titleSeconds" onChange={(seconds) => void save({ seconds })} /></div>
      {t.seconds > at.length && <Notice>The clip is {at.length.toFixed(1)} s long, so the title ends with it.</Notice>}
      <span className="grow" /><Button wide variant="danger" icon="trash" disabled={busy} data-testid="titleRemove" onClick={() => void edit({ op: 'title', ...pos, text: '' }, pos)}>Remove the title</Button></>
      : <p className="note quiet">Fades in over the start of this clip.</p>}
  </>
}

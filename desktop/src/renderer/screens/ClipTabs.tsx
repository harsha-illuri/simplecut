import { type ReactNode, useEffect, useRef, useState } from 'react'
import { Button, Checkbox, LookTile, menuButton, More, Notice, Picture, PressRow, SegmentedControl, Sheet, Slider, Stepper, TextField, ToggleButton } from '../components'
import { errorText, isActive } from '../../shared/jobs'
import type { ClipColor, ClipTitle, ColorSlider, Framing, Look, TitleTheme } from '../../shared/types'
import { act, frame, useData } from '../app/api'
import { alone, asSet, lookOf, ownFrame } from '../app/film'
import { chapterTitle } from '../app/words'
import { begins, CARD_READS, OPENING_READS, type Pos, type Shared } from './Cut'
import { TakeLut } from './Luts'
import { ChapterCards, PaintOffer, titlePicture, useOffers } from './Titles'

/** What can be done to one clip's picture: its color, its framing and speed, and words over it. Dragging a slider shows
 * at once in the film; letting go saves it. */

type Panels = Shared
/** How long a title shows unless it's changed. */
const SECONDS: Record<ClipTitle['place'], number> = { middle: 4, corner: 4, card: 3, opening: 5 }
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
export function ColorControls({ saved, picture, busy, onTry, onSave, onAuto, onReset, autoTitle, lut, children }: {
  saved: ClipColor; picture: { path?: string | null; at: number }; busy: boolean; autoTitle: string; /** The camera's LUT, which comes before all of this. */ lut?: ReactNode; children?: ReactNode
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
    {lut}
    <div className="sliders dense">{FIRST.map(slider)}</div>
    <More label="More sliders"><div className="sliders dense">{[...LIGHT, ...TONE].map(slider)}</div></More>
    {children}
  </>
}

export function ClipColorTab({ project, at, film, edit, busy }: Panels) {
  const { clip, pos, proxy } = at, id = idOf(pos)
  const applyTo = (label: string, to: 'recording' | 'chapter' | 'film') => ({ label, onSelect: () => void edit({ op: 'copy_color', ...pos, to }, pos) })
  return <ColorControls saved={clip.color ?? {}} picture={{ path: proxy, at: (clip.take_in + clip.take_out) / 2 }} busy={busy} autoTitle="SimpleCut evens out this clip's light and color" lut={<TakeLut project={project.id} take={clip.take} />}
    onTry={(does) => film.try(id, does)} onSave={(values) => edit({ op: 'color', ...pos, values }, pos)}
    onAuto={(on) => void edit({ op: 'auto_color', ...pos, on }, pos)} onReset={() => void edit({ op: 'color', ...pos, reset: true }, pos)}>
    <span className="grow" />
    <Button wide data-testid="copyColor" {...menuButton('Use this color for', [applyTo('All clips from this recording', 'recording'), applyTo('All clips in this chapter', 'chapter'), applyTo('The whole film', 'film')])}>Use this color for…</Button>
  </ColorControls>
}

// MARK: framing, speed, shake

const SPEEDS = [0.25, 0.5, 1, 2, 4]
const SPEED_NAMES: Record<number, string> = { 0.25: '¼×', 0.5: '½×', 1: '1×', 2: '2×', 4: '4×' }

/** The framing of a clip, or of a whole recording. `fill`: the zoom that covers the film's frame. `auto`: whether it frames
 * itself, in a film that isn't wide. */
export function FrameControls({ saved, fill, busy, auto, onTry, onSave }: { saved: Framing; fill: number | null; busy: boolean; auto?: boolean; onTry: (view: Framing) => void; onSave: (values: Framing) => Promise<void> }) {
  const whole = (d: Framing) => { const { zoom = 100, x = 0, y = 0, turn = 0 } = { ...saved, ...d }; return { zoom, x, y, turn } }
  const { draft, drag, commit } = useDraft<Framing>((d) => onTry(whole(d)), (d) => onSave(whole(d)))
  const now = whole(draft), room = now.zoom > 100 || now.turn !== 0
  const slider = (k: 'zoom' | 'x' | 'y' | 'turn', name: string, min: number, max: number, format: (v: number) => string, more: { step?: number; disabled?: boolean } = {}) => <Slider label={name} min={min} max={max} origin={k === 'zoom' ? 100 : 0} value={now[k]} format={format} data-testid={`frame-${k}`} {...more}
    onChange={(v) => drag({ [k]: v })} onCommit={(v) => { if (v !== whole({})[k]) void commit({ [k]: v }) }} />
  return <>
    <div className="row between"><h3 className="type-control-label">Framing</h3>{auto === undefined ? <Button size="sm" variant="ghost" flush="end" disabled={!Object.keys(saved).length || busy} data-testid="frameReset" onClick={() => void onSave({})}>Reset</Button>
      : <ToggleButton on={auto} icon="suggest" disabled={busy} title="SimpleCut keeps people, animals and what the clip is about in the picture" data-testid="autoFrame" onChange={(on) => void onSave(on ? {} : whole({}))}>Auto</ToggleButton>}</div>
    {auto && <p className="note quiet">The picture follows who or what matters. Move a slider to set it yourself.</p>}
    <div className="sliders dense">{slider('zoom', 'Zoom', 100, 400, (v) => `${Math.round(v)}%`)}
      {slider('x', 'Left, right', -100, 100, (v) => signed(Math.round(v)), { disabled: !room })}{slider('y', 'Up, down', -100, 100, (v) => signed(Math.round(v)), { disabled: !room })}
      {slider('turn', 'Straighten', -20, 20, (v) => `${signed(v)}°`, { step: 0.5 })}</div>
    {fill !== null && fill > 101 && fill <= 400 && now.zoom < fill && <Button wide icon="expand" disabled={busy} title="Zoom in until there are no bars beside it" data-testid="fillFrame" onClick={() => void commit({ zoom: fill })}>Fill the frame</Button>}
  </>
}

export function ClipFrameTab({ project: p, at, film, edit, busy }: Panels) {
  const { clip, pos } = at, id = idOf(pos), can = useData<{ steady: boolean }>('abilities')?.steady, [steadying, setSteadying] = useState(false), speed = clip.speed ?? 1
  const own = ownFrame(at.clip.frame, p.aspect), fill = film.covers(idOf(at.pos))
  const steady = async (on: boolean) => { setSteadying(on); await edit({ op: 'steady', ...pos, on }, pos); setSteadying(false) }
  return <>
    <FrameControls saved={own ?? asSet(at.line?.view, fill)} fill={fill} auto={p.aspect === 'wide' ? undefined : !own} busy={busy} onTry={(view) => film.try(id, { view, look: lookOf(clip.color) })} onSave={(values) => edit({ op: 'frame', ...pos, values }, pos)} />
    <h3 className="type-control-label">Speed</h3>
    <SegmentedControl label="Speed" value={speed} options={SPEEDS.map((value) => ({ value, label: SPEED_NAMES[value]! }))} data-testid="speed" onChange={(v) => void edit({ op: 'speed', ...pos, speed: v }, pos)} />
    {speed !== 1 && <p className="note quiet" data-testid="speedNote">{SPEEDS.includes(speed) ? '' : `${speed}×. `}Plays without its own sound; the music goes on.{speed < 1 ? ' Smoothest with footage filmed at 60 frames a second or more.' : ''}</p>}
    <h3 className="type-control-label">Shake</h3>
    <Checkbox label={steadying ? 'Steadying…' : 'Steady this clip'} checked={!!clip.steady || steadying} disabled={busy || can === false} data-testid="steady" onChange={(on) => void steady(on)} />
    <p className="note quiet">{can === false ? "This computer's ffmpeg can't do this." : 'Zooms in a little to make up for the movement. Takes a few seconds.'}</p>
  </>
}

// MARK: words

/** The pictures a title can have, by theme. */
export const useThemes = () => useData<TitleTheme[]>('titles/themes') ?? []
export const themePicture = (key?: string) => key && `media://theme/${key}`
export const named = (themes: TitleTheme[], key?: string) => { const t = themes.find((x) => x.key === key); return t && (t.key.startsWith('own-') ? `Made for “${t.name}”` : `${t.name}, ${t.style === 'paper' ? 'cut paper' : 'painted'}`) }

export function ThemeSheet({ value, plain, onChoose, onClose }: { value?: string; /** Words over a clip can do without. */ plain: boolean; onChoose: (key?: string) => void; onClose: () => void }) {
  const themes = useThemes(), groups = [...new Set(themes.map((t) => t.group))], [group, setGroup] = useState('all')
  return <Sheet open title={plain ? 'Lettering' : 'Choose a picture'} width={880} onClose={onClose} note={plain ? 'The title takes its lettering from a theme.' : 'It moves behind your words, and sets their lettering.'} actions={<Button data-testid="themesClose" onClick={onClose}>Close</Button>}>
    <div className="theme-groups"><SegmentedControl label="Kind of film" value={group} options={[{ value: 'all', label: 'All' }, ...groups.map((g) => ({ value: g, label: g }))]} data-testid="themeGroup" onChange={setGroup} /></div>
    <div className="themes" role="radiogroup" aria-label="Pictures">
      {plain && group === 'all' && <Button className="theme-plain" data-testid="theme-none" onClick={() => onChoose(undefined)}>Plain</Button>}
      {themes.filter((t) => group === 'all' || t.group === group).map((t) => <LookTile key={t.key} name={t.name} image={themePicture(t.key)} selected={t.key === value} title={named(themes, t.key)} data-testid={`theme-${t.key}`} onClick={() => onChoose(t.key)} />)}</div>
  </Sheet>
}

/** Every chapter's name at once: over its first clip, or on a card before it. Beside the storyboard, and with a clip's title. */
export function ChapterNames({ project, plan, edit, busy, label = 'Chapter names' }: Pick<Shared, 'project' | 'plan' | 'edit' | 'busy'> & { label?: string }) {
  const themes = useThemes(), [choosing, setChoosing] = useState(false)
  // the film's own opening stands in for its first chapter's name
  const firsts = plan.chapters.flatMap((c, i) => c.slots[0] && !(i === 0 && c.slots[0].title?.place === 'opening') ? [c.slots[0].title] : [])
  const opening = plan.chapters[0]?.slots[0]?.title, cards = firsts.filter((t) => t?.place === 'card'), theme = cards[0]?.theme ?? (opening?.place === 'opening' ? opening.theme : undefined)
  const several = new Set(cards.map((t) => t?.theme)).size > 1
  const names = !firsts.length || !firsts.every(Boolean) ? 'off' : cards.length ? 'card' : 'corner'
  const show = (to: string) => { if (to === 'off') void edit({ op: 'titles', on: false }); else if (to === 'card' && !theme) setChoosing(true); else void edit({ op: 'titles', on: true, place: to as 'corner' | 'card', ...(to === 'card' && { theme }) }) }
  return <><div className="field"><span className="label">{label}</span><SegmentedControl label={label} value={names} options={[{ value: 'off', label: 'Off' }, { value: 'corner', label: 'On clips' }, { value: 'card', label: 'Cards' }]} data-testid="chapterNames" onChange={show} /></div>
    {names === 'card' && <div className="row nowrap"><span className="pic theme-now"><Picture src={themePicture(theme)} /></span><span className="grow clip-text soft" data-testid="cardTheme">{several ? 'One each' : named(themes, theme)}</span><Button size="sm" disabled={busy} data-testid="cardThemeChange" onClick={() => setChoosing(true)}>Change</Button></div>}
    <ChapterCards project={project} plan={plan} busy={busy} />
    {choosing && <ThemeSheet value={several ? undefined : theme} plain={false} onClose={() => setChoosing(false)} onChoose={(t) => { setChoosing(false); if (t) void edit({ op: 'titles', on: true, place: 'card', theme: t }) }} />}</>
}

/** An AI on another machine may have to load first, and that takes longer than the answer. */
function Waiting({ since }: { since?: number | null }) {
  const [now, setNow] = useState(() => Date.now() / 1000)
  useEffect(() => { const t = setInterval(() => setNow(Date.now() / 1000), 1000); return () => clearInterval(t) }, [])
  const s = since ? Math.max(0, Math.round(now - since)) : 0
  return <p className="note quiet" role="status" data-testid="titleWaiting">{s < 6 ? 'Your AI is reading what the film is about.' : `Your AI may be starting up. The first time can take a minute or two. ${s} s so far.`} You can go on editing.</p>
}

export function ClipTitleTab({ project: p, at, plan, edit, busy, film }: Panels) {
  const { clip, pos } = at, t = clip.title, [text, setText] = useState(t?.text ?? ''), [note, setNote] = useState(t?.note ?? ''), [choosing, setChoosing] = useState<'opening' | 'card' | 'over' | null>(null)
  const themes = useThemes(), { offers, thinking: job, painting } = useOffers(p), thinking = isActive(job)
  useEffect(() => { setText(t?.text ?? ''); setNote(t?.note ?? '') }, [t?.text, t?.note])
  const opened = plan.chapters[0]?.slots[0]?.title?.place === 'opening' ? plan.chapters[0].slots[0].title.theme : undefined  // cards match the film's opening
  const chapter = chapterTitle(plan.chapters[pos.chapter]!.name), first = pos.chapter + pos.index === 0, usual = first ? plan.title : chapter
  const save = async (to: Partial<ClipTitle> = {}) => {
    const next: ClipTitle = { text: text.trim(), note: note.trim(), place: t?.place ?? 'middle', seconds: t?.seconds ?? 4, theme: t?.theme, ...to }
    if (next.text === (t?.text ?? '') && next.note === (t?.note ?? '') && (!t || next.place === t.place && next.seconds === t.seconds && next.theme === t.theme)) return
    await edit({ op: 'title', ...pos, ...next }, pos)
    const start = begins(at) + (next.place === 'opening' ? OPENING_READS : next.place === 'card' ? CARD_READS : next.theme ? 1.5 : 1)  // the words have arrived by then
    if (!film.moving && next.text) film.seek(start)
  }
  const place = (to: ClipTitle['place']) => {
    if (to === 'opening' && !t?.theme) setChoosing('opening')
    else if (to === 'card' && !t?.theme && !opened) setChoosing('card')
    else void save({ place: to, seconds: SECONDS[to], ...(to === 'card' && !t?.theme && { theme: opened }) })
  }
  const choose = (theme?: string) => {
    const to = choosing === 'over' ? null : choosing
    setChoosing(null)
    void save({ theme, text: text.trim() || usual, ...(to && { place: to, seconds: t?.place === to ? t.seconds : SECONDS[to] }) })
  }
  const enter = { onBlur: () => void save(), onKeyDown: (e: { key: string; currentTarget: HTMLElement }) => { if (e.key === 'Enter') e.currentTarget.blur() }, maxLength: 80 }
  const opening = t?.place === 'opening', apart = !!t && alone(t), ideas = offers && offers.chapter === pos.chapter && offers.index === pos.index && !thinking ? offers.titles : []
  return <>
    <TextField label="Title" value={text} onChange={setText} placeholder={usual} data-testid="titleText" {...enter} />
    <TextField label="Smaller line" value={note} onChange={setNote} placeholder="A date, a place…" data-testid="titleNote" {...enter} />
    {job?.state === 'failed' && <Notice kind="error">No titles came back: {errorText(job)}. Is the AI machine on?</Notice>}
    <div className="row"><Button size="sm" icon="suggest" disabled={thinking || busy} title="Your AI reads what the film is about and offers three titles, each with a picture" data-testid="titleSuggest" onClick={() => void act('POST', `projects/${p.id}/titles`, pos)}>{thinking ? 'Thinking…' : ideas.length ? 'Suggest again' : 'Suggest titles'}</Button>
      {!text && <Button size="sm" disabled={busy} data-testid="titleChapter" onClick={() => void save({ text: chapter })}>Use “{chapter}”</Button>}</div>
    {thinking && <Waiting since={job?.started} />}
    {!!ideas.length && <div className="ideas" role="group" aria-label="Suggested titles">{ideas.map((x, i) => <PressRow key={`${i}${x.text}`} disabled={busy} data-testid={`titleIdea-${i}`} title="Use this title"
      onClick={() => { setText(x.text); setNote(x.note); void save({ text: x.text, note: x.note, theme: x.theme, place: 'opening', seconds: opening ? t.seconds : SECONDS.opening }) }}>
      <span className="pic idea-picture"><Picture src={titlePicture(x, p.aspect)} /></span><span className="grow idea-words"><span className="clip-text">{x.text}</span>{(painting && x.paint || x.note) && <span className="note quiet clip-text">{painting && x.paint ? 'Painting its picture…' : x.note}</span>}</span></PressRow>)}</div>}
    {!thinking && <PaintOffer project={p} />}
    {t ? <><div className="field"><span className="label">Where</span><SegmentedControl label="Where the title goes" value={t.place} options={[{ value: 'middle', label: 'Middle' }, { value: 'corner', label: 'Corner' }, { value: 'card', label: 'Card' }, { value: 'opening', label: 'Full' }]} data-testid="titlePlace" onChange={place} /></div>
      <div className="row nowrap"><span className="pic theme-now">{t.theme && <Picture src={themePicture(t.theme)} />}</span><span className="grow clip-text soft" data-testid="titleTheme">{named(themes, t.theme) ?? 'Plain lettering'}</span>
        <Button size="sm" disabled={busy} data-testid="titleChoose" onClick={() => setChoosing(apart ? t.place as 'opening' | 'card' : 'over')}>Change</Button></div>
      <div className="row between"><span className="label">For how long</span><Stepper label="Seconds the title shows" value={t.seconds} min={opening ? 3 : apart ? 2 : 1} max={20} format={(v) => `${v} s`} data-testid="titleSeconds" onChange={(seconds) => void save({ seconds })} /></div>
      {apart ? <p className="note quiet">{opening ? '' : 'The simple version, for a chapter. '}Plays before this clip and adds {t.seconds} s to the film.</p> : t.seconds > at.length && <Notice>The clip is {at.length.toFixed(1)} s long, so the title ends with it.</Notice>}
      <span className="grow" /><Button wide variant="danger" icon="trash" disabled={busy} data-testid="titleRemove" onClick={() => void edit({ op: 'title', ...pos, text: '' }, pos)}>Remove the title</Button></>
      : <div className="row"><Button size="sm" icon="title" disabled={busy} data-testid="titleOpening" onClick={() => setChoosing('opening')}>See all {themes.length || ''} titles…</Button><p className="note quiet">Or type above: the words fade in over this clip.</p></div>}
    <ChapterNames project={p} plan={plan} edit={edit} busy={busy} label="Names of all chapters" />
    {choosing && <ThemeSheet value={t?.theme} plain={choosing === 'over'} onChoose={choose} onClose={() => setChoosing(null)} />}
  </>
}

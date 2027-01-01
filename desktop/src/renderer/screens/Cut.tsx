import { type DragEvent, type PointerEvent, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Button, Checkbox, ClipTile, Composer, EmptyState, Icon, IconButton, LaneClip, LaneHandles, menuAt, menuButton, type MenuEntry, Notice, Panel, Picture, ProgressRing, Scrubber, SegmentedControl, Slider, SplitBar, STORYBOARD_SCALE, SwapTile, Tag, ToggleButton, Transport, TrimStrip } from '../components'
import type { IconName } from '../design/icons'
import { errorText, isActive } from '../../shared/jobs'
import type { Candidate, ChangeRecord, Edit, Marker, Plan, PlanClip, Project, Segment, Story, Take, TimelineClip } from '../../shared/types'
import { act, ask, file, frame, filmNotice, say, useData, useProjectJob, useTracks } from '../app/api'
import { type FilmControl, lookOf, useFilm } from '../app/film'
import { useFiles, useSegments } from '../app/library'
import { signal } from '../app/signal'
import { confirm, cutTimeline, go, openRecordings, place } from '../app/state'
import { allowed, limits, type Span, trimTo } from '../app/trim'
import { capital, chapterTitle, here, markerLabel, markerSubject, plural, timecode, wallClock } from '../app/words'
import { ChapterNames, ClipColorTab, ClipFrameTab, ClipTitleTab } from './ClipTabs'
import { Shape } from './Home'
import { TitleIdeas } from './Titles'
import { BarActions, useFilmMusic, usePlan, useTimeline } from './Project'

export interface Pos { chapter: number; index: number }
const key = (p: Pos) => `${p.chapter}.${p.index}`
/** By now an opening's words have arrived. */
export const OPENING_READS = 2.6
export const CARD_READS = 1.5
const same = (a: Pos, b: Pos) => a.chapter === b.chapter && a.index === b.index
const seconds = (s: number) => `${s.toFixed(1)} s`
const marked = (c: PlanClip) => !!c.marker?.length
const ofProjects = (path: string) => path.startsWith('projects')

/** A clip as the page shows it: where it is, how it exports, what it shows. */
export interface Clip { pos: Pos; clip: PlanClip; line?: TimelineClip; start: number; length: number; name: string; segment?: Segment; proxy?: string }

export function useClips(plan: Plan | null | undefined, project: Project): Clip[] {
  const timeline = useTimeline(project), segments = useSegments(project.events), takes = useData<Take[]>(`projects/${project.id}/takes`)
  return useMemo(() => {
    let t = 0
    return (plan?.chapters ?? []).flatMap((c, chapter) => c.slots.map((clip, index) => {
      const line = timeline?.clips.find((x) => x.chapter === chapter && x.index === index && x.shot === clip.shot), start = line?.start ?? t, length = line?.length ?? (clip.out - clip.in) / (clip.speed ?? 1)
      t = start + length
      const segment = segments.find((s) => s.id === clip.shot)
      return { pos: { chapter, index }, clip, line, start, length, name: segment?.desc?.summary ?? clip.reason ?? clip.shot, segment, proxy: takes?.find((x) => x.id === clip.take)?.proxy }
    }))
  }, [plan, timeline, segments, takes])
}
/** Where a clip's part of the film starts: with its opening title, when it has one. */
export const begins = (c: Clip): number => c.line?.opening?.start ?? c.start
const picture = (c: Clip, w = 320) => frame(c.proxy, (c.clip.take_in + c.clip.take_out) / 2, w, { look: lookOf(c.clip.color) })

/** The clip that plays is the one that's selected; choosing one shows it. */
export function useSelection(film: FilmControl, clips: Clip[]) {
  const [chosen, setChosen] = useState<Pos>({ chapter: 0, index: 0 })
  // After a clip goes, whatever took its place is selected.
  const at = clips.find((c) => same(c.pos, chosen)) ?? clips.findLast((c) => c.pos.chapter === chosen.chapter) ?? clips[0]!
  const choose = (to: Pos) => { setChosen(to); film.show(key(to)) }
  const step = (by: number) => { const c = clips[clips.indexOf(at) + by]; if (c) choose(c.pos) }
  const seek = (t: number) => { film.seek(t); const c = clips.findLast((x) => begins(x) <= t + 1e-3); if (c) setChosen(c.pos) }
  useEffect(() => { if (film.moving && film.clip) { const [c, i] = film.clip.split('.').map(Number); setChosen({ chapter: c!, index: i! }) } }, [film.clip, film.moving])
  useEffect(() => { if (film.loads && !film.moving) film.show(key(at.pos)) }, [film.loads, at.clip.shot])  // a changed cut shows the selected clip again
  return { at, choose, step, seek, setChosen }
}

/** Space plays, J K L shuttle, the arrows move a frame and with Shift a second, wherever the keyboard isn't typing.
 * `more` hears the rest first: the key, whether ⌘ was held, and whether a button has the keyboard. */
export function useFilmKeys(film: FilmControl, seek: (t: number) => void, more: (key: string, command: boolean, elsewhere: boolean) => boolean = () => false) {
  const keys = useRef<(e: KeyboardEvent) => void>(() => {})
  keys.current = (e) => {
    const on = e.target as HTMLElement
    if (e.defaultPrevented || document.querySelector('dialog[open], .menu') || on.matches('input:not([type=range]), textarea, select')) return
    const command = here.mac ? e.metaKey : e.ctrlKey, k = e.key.toLowerCase(), elsewhere = on.matches('button:not(.clip, .lane)')
    const does = () => {
      if (!e.shiftKey && !e.altKey && more(k, command, elsewhere)) return true
      if (e.metaKey || e.ctrlKey || e.altKey) return false
      if (k === ' ' && !elsewhere) { film.toggle(); return true }
      if (k === 'j' || k === 'k' || k === 'l') { film.shuttle(k); return true }
      const by = { arrowleft: -1, arrowright: 1 }[k]
      if (!by || on.matches('[role=slider], input, [role=radio]')) return false
      if (e.shiftKey) seek(film.now + by); else film.step(by)
      return true
    }
    if (does()) e.preventDefault()
  }
  useEffect(() => {
    const press = (e: KeyboardEvent) => keys.current(e)
    // Pressing a button with the mouse leaves the keyboard with the film, so Space goes on playing it.
    const down = (e: MouseEvent) => { if ((e.target as HTMLElement).closest('.cut button:not([draggable=true])')) e.preventDefault() }
    window.addEventListener('keydown', press)
    window.addEventListener('mousedown', down)
    return () => { window.removeEventListener('keydown', press); window.removeEventListener('mousedown', down) }
  }, [])
}

/** Changes that leave every clip where it is: one asked for during another waits its turn, and the selection stays. */
const WAITS = new Set<Edit['op']>(['undo', 'color', 'auto_color', 'copy_color', 'frame', 'speed', 'steady', 'title', 'titles'])

/** The storyboard and the clip on its own: one page, with the same film and the same selection. */
export function CutPage({ project: p, onNote }: { project: Project; onNote: (note: string | null) => void }) {
  const plan = usePlan(p)
  if (plan === undefined) return null
  if (!plan?.chapters.some((c) => c.slots.length)) return <main className="page scroll"><EmptyState icon="film" title="No cut yet" action={<Button variant="primary" size="lg" onClick={() => go({ page: 'story' })}>Go to the story</Button>}>Confirm the story, then make the cut. The storyboard appears here.</EmptyState></main>
  return <Cut project={p} plan={plan} onNote={onNote} />
}

function Cut({ project: p, plan, onNote }: { project: Project; plan: Plan; onNote: (note: string | null) => void }) {
  const alone = place.use().clip, timeline = useTimeline(p), film = useFilm(p, plan, timeline), clips = useClips(plan, p)
  const { at, choose, step, seek, setChosen } = useSelection(film, clips), [busy, setBusy] = useState(false), [edge, setEdge] = useState<string | null>(null)
  const chapter = plan.chapters[at.pos.chapter]!
  const saving = useRef<Promise<void> | null>(null)
  const edit = async (e: Edit, keep: Pos = at.pos): Promise<void> => {
    if (saving.current) { if (!WAITS.has(e.op)) return; await saving.current; return edit(e, keep) }  // ⌘Z pressed twice undoes twice, and a slider let go keeps its value
    setBusy(true)
    saving.current = act('POST', `projects/${p.id}/plan/edit`, e, ofProjects).then((ok) => { if (ok && !WAITS.has(e.op)) setChosen(keep); saving.current = null; setBusy(false) })
    await saving.current
  }
  const remove = async (c: Clip) => {
    if (marked(c.clip) && !await confirm({ title: 'Remove your marked moment?', action: 'Remove from this film', danger: true, id: 'confirmRemoveMarked', note: "You marked this moment, so it's in every film from this event. It will be skipped in this film only; you can bring it back." })) return
    await edit({ op: 'remove', ...c.pos }, c.pos)
  }
  const takes = useData<Take[]>(`projects/${p.id}/takes`)
  const recording = (c: Clip) => { const t = takes?.find((x) => x.id === c.clip.take); if (t?.event) openRecordings({ event: t.event, project: p.id, take: t.event_take ?? t.id, time: c.clip.take_in }) }
  const undo = () => edit({ op: 'undo' })

  useEffect(() => { onNote(`${chapterTitle(chapter.name)}, clip ${at.pos.index + 1} of ${chapter.slots.length}`); return () => onNote(null) }, [chapter, at.pos.index])  // eslint-disable-line

  useFilmKeys(film, seek, (k, command, elsewhere) => {
    if (command) { if (k !== 'z' || !p.undo_steps) return false; void undo(); return true }
    if (k === 'enter' && !elsewhere && !alone) { go({ clip: true }); return true }
    if (k === 'escape' && alone) { go({ clip: false }); return true }
    return false
  })

  const menu = (c: Clip): MenuEntry[] => { const { pos, clip } = c, last = plan.chapters[pos.chapter]!.slots.length - 1, locked = !!clip.locked
    return [{ label: 'Show on the timeline', onSelect: () => { choose(pos); go({ clip: true }) } }, { label: 'Show recording', onSelect: () => recording(c) }, null,
      ...TABS.slice(1).map((t) => ({ label: `${t.label}…`, onSelect: () => { choose(pos); openTab(t.value) } })), null,
      { label: locked ? 'Unlock' : 'Lock', icon: locked ? 'unlock' : 'lock', disabled: marked(clip), onSelect: () => edit({ op: 'lock', ...pos, locked: !locked }, pos) },
      ...(pos.index > 0 ? [{ label: 'Move earlier', onSelect: () => edit({ op: 'move', ...pos, to_index: pos.index - 1 }, { ...pos, index: pos.index - 1 }) }] : []),
      ...(pos.index < last ? [{ label: 'Move later', onSelect: () => edit({ op: 'move', ...pos, to_index: pos.index + 1 }, { ...pos, index: pos.index + 1 }) }] : []), null,
      { label: 'Remove', icon: 'trash', danger: true, disabled: locked && !marked(clip), onSelect: () => remove(c) }] }
  const trim = useTrim({ project: p, film, at, edit, onEdge: setEdge })
  const shared = { project: p, plan, film, clips, at, edit, choose, seek, busy }
  return <main className={alone ? 'cut cut-alone' : 'cut'} aria-busy={busy}>
    <BarActions><IconButton icon="undo" label={`Undo (${here.key('Z')})`} disabled={!p.undo_steps || busy} data-testid="undo" onClick={undo} /><Button variant="primary" title="Save the film" data-testid="goToExport" onClick={() => go({ page: 'deliver', clip: false })}>Export</Button></BarActions>
    <FilmBox {...shared} project={p} small={!alone} edge={edge} onStep={step} />
    {alone
      ? <><div className="cut-left"><View /><ClipPanel key={`${key(at.pos)}${at.clip.shot}`} {...shared} /></div>
        <div className="cut-rest"><Trim {...shared} trim={trim} /><Lanes {...shared} plan={plan} trim={trim} menu={menu} open={recording} />
          <div className="row nowrap cut-foot"><Button icon="film" title="See the whole recording, what the film uses from it, and mark moments" data-testid="showRecording" onClick={() => recording(at)}>Show recording</Button><span className="grow" /><Zoom />
            <Button variant="danger" icon="trash" disabled={busy || (at.clip.locked && !marked(at.clip))} title={at.clip.locked && !marked(at.clip) ? 'Unlock it first' : undefined} data-testid="removeClip" onClick={() => remove(at)}>Remove from film</Button></div></div></>
      : <><div className="cut-board"><View /><div className="scroll stack board" data-testid="storyboard"><Notices {...shared} onBusy={setBusy} />
        {plan.chapters.map((c, i) => <Chapter key={i} {...shared} name={c.name} chapter={i} menu={menu} />)}</div><ChangeBox project={p} /></div>
        <aside className="cut-rest side-scroll"><LastChange project={p} onUndo={undo} /><OpenWith {...shared} /><EditClip {...shared} /><Balance {...shared} /><Whole {...shared} /></aside></>}
  </main>
}

/** The same cut two ways: chapters of clips, or everything on one timeline. The page opens the way it was left. */
function View() {
  const line = place.use().clip
  return <div className="cut-view"><SegmentedControl label="How the cut is shown" value={line ? 'timeline' : 'storyboard'} options={[{ value: 'storyboard', label: 'Storyboard' }, { value: 'timeline', label: 'Timeline' }]} data-testid="cutView"
    onChange={(v) => { cutTimeline.set(v === 'timeline'); go({ clip: v === 'timeline' }) }} /></div>
}

interface Played { project: Project; film: FilmControl; clips: Clip[]; at: Clip; choose: (p: Pos) => void; seek: (t: number) => void }
export interface Shared extends Played { plan: Plan; edit: (e: Edit, keep?: Pos) => Promise<void>; busy: boolean }

// MARK: the film

export function FilmBox({ project: p, film, small, edge, seek, onStep }: Played & { small: boolean; edge: string | null; onStep: (by: number) => void }) {
  const box = useRef<HTMLDivElement>(null), making = isActive(useProjectJob(p, 'previews'))
  const cleared = film.state === 'missing', broken = film.state === 'failed'
  return <div ref={box} className="pic cut-film" title={edge || cleared || broken ? undefined : 'A quick preview. The export is full quality, with cuts on the beat.'} data-testid="film" data-state={film.state}>
    <canvas ref={film.canvas} aria-label="The film" onClick={film.toggle} />
    {(cleared || broken) && <div className="film-words">{broken ? <p>The preview files for this cut can't be read. Try analyzing the events again.</p>
      : <><p>The previews were cleared to save space.</p>{making ? <span className="row"><ProgressRing label="Making previews" value={30} />Making previews…</span> : <Button data-testid="makePreviews" onClick={() => act('POST', `projects/${p.id}/previews`)}>Make previews</Button>}</>}</div>}
    {edge && <span className="float film-edge time" data-testid="edgeFrame">{edge}</span>}
    {!cleared && !broken && !edge && <>
      <div className="film-controls"><Transport small={small} at={timecode(film.now)} total={timecode(film.duration)} playing={film.moving} data-testid="playhead" onPlay={film.toggle} onPrevious={() => onStep(-1)} onNext={() => onStep(1)} /></div>
      <div className="film-expand"><IconButton size="sm" variant="solid" icon="expand" label="Full screen" data-testid="fullScreen" onClick={() => { if (document.fullscreenElement) void document.exitFullscreen(); else void box.current?.requestFullscreen() }} /></div>
      <Scrubber label="Place in the film" value={film.now} max={film.duration} format={timecode} data-testid="timeline" onChange={seek} /></>}
  </div>
}

// MARK: the storyboard

const dragging = signal<Pos | null>(null)

function Chapter({ clips, chapter, name, at, busy, edit, choose, menu }: Shared & { chapter: number; name: string; menu: (c: Clip) => MenuEntry[] }) {
  const mine = clips.filter((c) => c.pos.chapter === chapter), moved = dragging.use(), [before, setBefore] = useState<number | null>(null)
  const place = (e: DragEvent<HTMLElement>) => {  // the gap nearest the mouse, on the line it's over
    const tiles = [...e.currentTarget.querySelectorAll<HTMLElement>('.clip')]
    const i = tiles.findIndex((t) => { const b = t.getBoundingClientRect(); return e.clientY < b.top || (e.clientY <= b.bottom && e.clientX < b.left + b.width / 2) })
    return i < 0 ? tiles.length : i
  }
  const drop = (to: number) => {
    const from = dragging.get()
    dragging.set(null); setBefore(null)
    if (!from) return
    if (from.chapter === chapter) { const index = to > from.index ? to - 1 : to; if (index !== from.index) void edit({ op: 'move', ...from, to_index: index }, { chapter, index }) }
    else void edit({ op: 'move', ...from, to_index: to, to_chapter: chapter }, { chapter, index: to })
  }
  const title = chapterTitle(name), current = at.pos.chapter === chapter
  return <section className="chapter" aria-label={title} data-testid={`storyboard-${chapter}`}>
    <div className="chapter-head"><h2 className="type-panel-title">{title}</h2><p className="quiet">{timecode(mine.reduce((n, c) => n + c.length, 0))}</p>
      <div className="row nowrap chapter-length"><IconButton size="sm" variant="ghost" icon="minus" label={`Shorter: ${title}`} title="About 15 s shorter: the weakest clips go first; locked clips and must-haves stay" disabled={busy} data-testid={current ? 'shorter' : `shorter-${chapter}`} onClick={() => edit({ op: 'length', chapter, seconds: -15 })} />
        <IconButton size="sm" variant="ghost" icon="plus" label={`Longer: ${title}`} title="About 15 s longer, from the best unused footage of this chapter's days" disabled={busy} data-testid={current ? 'longer' : `longer-${chapter}`} onClick={() => edit({ op: 'length', chapter, seconds: 15 })} /></div></div>
    <div className="chapter-clips" onDragOver={(e) => { if (moved) { e.preventDefault(); setBefore(place(e)) } }} onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setBefore(null) }} onDrop={(e) => { e.preventDefault(); drop(place(e)) }}>
      {mine.map((c) => <Tile key={`${c.clip.shot}${c.clip.in}`} clip={c} selected={c === at} drop={moved && before === c.pos.index ? 'before' : moved && before === mine.length && c === mine.at(-1) ? 'after' : null} choose={choose} menu={menu} onDragEnd={() => { dragging.set(null); setBefore(null) }} />)}
    </div></section>
}

function Tile({ clip: c, selected, drop, choose, menu, onDragEnd }: { clip: Clip; selected: boolean; drop: 'before' | 'after' | null; choose: (p: Pos) => void; menu: (c: Clip) => MenuEntry[]; onDragEnd: () => void }) {
  const ref = useRef<HTMLSpanElement>(null)
  useEffect(() => { if (selected) ref.current?.scrollIntoView({ block: 'nearest' }) }, [selected])
  return <span ref={ref} className={drop ? `tile drop-${drop}` : 'tile'}><ClipTile image={picture(c)} name={c.name} time={seconds(c.length)} seconds={c.length} scale={STORYBOARD_SCALE} locked={c.clip.locked && !marked(c.clip)} flagged={marked(c.clip)} selected={selected} data-testid={`clip-${c.clip.shot}`}
    onClick={() => choose(c.pos)} onDoubleClick={() => { choose(c.pos); go({ clip: true }) }} onContextMenu={(e) => { choose(c.pos); menuAt(e, c.name, menu(c)) }}
    draggable onDragStart={(e) => { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', c.name); dragging.set(c.pos) }} onDragEnd={onDragEnd} /></span>
}

/** The validator speaks to the planner; say the same to a person. */
function plainProblem(p: string): string {
  if (p.startsWith('runtime is')) return `The film ${p.replace('runtime is', 'runs').replace('; it must be', '; the story asks for')}`
  if (p.startsWith('places fill')) return `${capital(p.split(' (')[0]!)}.`
  return capital(p)
}
const accepted = signal<string[]>([])

function Notices({ project: p, plan, edit, choose, busy, onBusy }: Shared & { onBusy: (b: boolean) => void }) {
  const markers = useData<Marker[]>(`projects/${p.id}/markers`) ?? [], story = useData<Story | null>(`projects/${p.id}/story`), ok = accepted.use(), told = filmNotice.use(), done = told?.project === p.id ? told.notice : null
  const missing = markers.filter((m) => m.state === 'missing'), skipped = markers.filter((m) => m.state === 'skipped')
  const change = async (m: Marker, does: 'add' | 'skip' | 'back') => {
    onBusy(true)
    const path = `projects/${p.id}/markers/${m.id}`
    const r = await act<{ error?: string | null }>(does === 'back' ? 'DELETE' : 'POST', does === 'add' ? `${path}/add` : `${path}/skip`, undefined, ofProjects)
    if (r) {
      if (r.data?.error) say(r.data.error)
      else filmNotice.set(does === 'skip' ? null : { project: p.id, notice: `${markerSubject(m)} is in the cut` })
      const now = await ask<Marker[]>('GET', `projects/${p.id}/markers`).catch(() => [])
      const clip = now.find((x) => x.id === m.id)?.clip
      if (clip && does !== 'skip') choose(clip)
    }
    onBusy(false)
  }
  const must = plan.meta.problems.flatMap((x) => { const m = /^must-include item (\d+)/.exec(x); return m && x.includes('not covered') ? [Number(m[1])] : [] })
  const others = plan.meta.problems.filter((x) => !/^must-include item/.test(x) && !ok.includes(x))
  return <>
    {done && <Notice kind="success" data-testid="markerNotice" actions={<Button size="sm" onClick={() => filmNotice.set(null)}>OK</Button>}>{done}</Notice>}
    {missing.map((m) => <Notice key={m.id} kind="warning" actions={<><Button size="sm" data-testid={`addMarked-${m.id}`} onClick={() => change(m, 'add')}>Add it</Button><Button size="sm" variant="ghost" data-testid={`skipMarked-${m.id}`} onClick={() => change(m, 'skip')}>Skip in this film</Button></>}>{markerSubject(m)} isn't in the cut</Notice>)}
    {!!skipped.length && <Notice actions={<Button size="sm" data-testid="bringBackMarked" {...menuButton('Bring back', skipped.map((m) => ({ label: m.note || 'Marked moment', onSelect: () => change(m, 'back') })))}>Bring back</Button>}>You skipped {skipped.length === 1 ? markerLabel(skipped[0]!) : `${skipped.length} marked moments`} in this film</Notice>}
    {must.map((n) => <Notice key={n} kind="warning" actions={<><Button size="sm" disabled={busy} data-testid={`addMustHave-${n}`} onClick={() => edit({ op: 'add_must_have', item: n })}>Add it</Button><Button size="sm" variant="ghost" disabled={busy} data-testid={`skipMustHave-${n}`} onClick={() => edit({ op: 'skip_must_have', item: n })}>Leave it out</Button></>}>Must-have “{story?.spec.must_include[n - 1]?.split(' (shots')[0] ?? `#${n}`}” is missing</Notice>)}
    {others.map((x) => <Notice key={x} kind="warning" actions={<Button size="sm" onClick={() => accepted.set((a) => [...a, x])}>Accept</Button>}>{plainProblem(x)}</Notice>)}
  </>
}

function Balance({ project: p, plan, clips, edit, busy }: Shared) {
  const runtime = useTimeline(p)?.runtime_s ?? plan.meta.runtime_s
  const story = useData<Story | null>(`projects/${p.id}/story`), places = Math.round(plan.meta.places_share * 100), q = story?.questions.find((x) => x.id === 'balance')
  const names = story?.spec.must_include.map((m) => m.split(' (shot')[0]!) ?? [], left = (plan.must_skips ?? []).flatMap((m) => { const i = names.indexOf(m); return i < 0 || plan.must_include_coverage?.some((c) => c.item === i + 1) ? [] : [{ label: capital(m), item: i + 1 }] })
  const aim = q && String(story!.answers['balance'] ?? q.default)
  return <Panel><SplitBar people={100 - places} />
    <p className="note quiet" data-testid="planSummary">{plural(clips.length, 'clip')} · {timecode(runtime)} · places {places}%</p>
    {aim && <div className="row between nowrap"><span className="muted">Asked for {aim.replace(/^./, (c) => c.toLowerCase())}</span><Button size="sm" title="Change the answer in the story, then cut again" onClick={() => go({ page: 'story' })}>Change</Button></div>}
    {!!left.length && <div className="row between nowrap" data-testid="leftOut"><span className="muted">{plural(left.length, 'must-have')} left out</span><Button size="sm" disabled={busy} title={left.map((m) => m.label).join(', ')} data-testid="bringBackMust" {...menuButton('Bring back', left.map((m) => ({ label: m.label, onSelect: () => void edit({ op: 'add_must_have', item: m.item }) })))}>Bring back</Button></div>}</Panel>
}

/** Titles the AI thought of for the start of the film. */
function OpenWith({ project, plan, film, edit, busy }: Shared) {
  const title = plan.chapters[0]?.slots[0]?.title, start = { chapter: 0, index: 0 }
  if (!plan.chapters[0]?.slots.length) return null
  return <TitleIdeas project={project} title={title} busy={busy} onUse={async ({ text, note, theme }) => {
    await edit({ op: 'title', ...start, text, note, theme, place: 'opening', seconds: title?.place === 'opening' ? title.seconds : 5 }, start)
    if (!film.moving) film.seek(OPENING_READS)
  }} />
}

/** The way from the storyboard to the selected clip's color, frame and title. */
function EditClip({ at }: Shared) {
  return <Panel title="Edit this clip"><p className="soft clip-text" title={at.name}>{at.name}</p>
    <div className="row nowrap edit-clip">{TABS.slice(1).map((t) => <Button key={t.value} title={t.about} data-testid={`edit-${t.value}`} onClick={() => openTab(t.value)}>{t.label}</Button>)}</div></Panel>
}

/** What applies to every clip at once. */
function Whole(shared: Shared) {
  const { project: p, plan, edit, busy } = shared, framing = useProjectJob(p, 'frame')
  return <Panel><div className="field"><span className="label">Shape</span><Shape value={p.aspect} onChange={(aspect) => act('PATCH', `projects/${p.id}`, { aspect })} /></div>
    {isActive(framing) && <p className="note quiet" role="status" data-testid="framingNote">Framing the clips… You can go on editing.</p>}
    <span title="Gently corrects each clip's light and color, so shots from different cameras sit well together"><Checkbox label="Even out color" checked={!!plan.auto_color} disabled={busy} data-testid="autoColorFilm" onChange={(on) => void edit({ op: 'auto_color', on })} /></span>
    <ChapterNames {...shared} /></Panel>
}

function LastChange({ project: p, onUndo }: { project: Project; onUndo: () => void }) {
  const last = useData<ChangeRecord | null>(`projects/${p.id}/change`), job = useProjectJob(p, 'change')
  if (isActive(job) || job?.state === 'failed' || !last || Date.now() / 1000 - last.at > 3600) return null  // an answer, not a diary
  const skipped = last.skipped.length ? `${plural(last.skipped.length, 'other change')} couldn’t be made.` : ''
  return <Panel proposal icon="suggest" title={last.changed ?? last.applied ? 'Edits applied' : 'Nothing changed'} actions={!!(last.changed ?? last.applied) && <Button disabled={!p.undo_steps} data-testid="undoChange" onClick={onUndo}>Undo</Button>}>
    <p>“{last.instruction}”</p><p className="muted" data-testid="changeMessage">{last.message}</p>{skipped && <p className="note quiet">{skipped}</p>}</Panel>
}

/** "Tell SimpleCut what to change": the machine turns it into edits (engine/change.py). */
function ChangeBox({ project: p }: { project: Project }) {
  const [text, setText] = useState(''), job = useProjectJob(p, 'change'), working = isActive(job)
  const send = async () => { const t = text.trim(); if (t && !working && await act('POST', `projects/${p.id}/change`, { instruction: t })) setText('') }
  return <div className="stack ask">{job?.state === 'failed' && <Notice kind="error">The change didn't work: {errorText(job)}. Is the AI machine on?</Notice>}
    <Composer compact label="Ask for a change" placeholder="Ask for a change, like “more of the beach”" value={text} onChange={setText} onSend={send} disabled={working} data-testid="changeField"
      action={working ? <span className="row nowrap muted working"><ProgressRing label="Changing the cut" value={30} />Changing…</span> : <Button variant="solid" size="lg" icon="suggest" disabled={!text.trim()} data-testid="sendChange" onClick={send}>Change</Button>} /></div>
}

// MARK: one clip

type ClipTab = 'shot' | 'color' | 'frame' | 'title'
const TABS: { value: ClipTab; label: string; about?: string }[] = [{ value: 'shot', label: 'Shot' }, { value: 'color', label: 'Color', about: 'Looks, light and color' },
  { value: 'frame', label: 'Frame', about: 'Zoom, straighten, speed and steadying' }, { value: 'title', label: 'Title', about: 'Words over the clip, or a moving picture before it' }]
const clipTab = signal<ClipTab>('shot')
const openTab = (tab: ClipTab) => { clipTab.set(tab); go({ clip: true }) }
/** The selected clip: what it is, and what can be done to it. */
function ClipPanel(shared: Shared) {
  const tab = clipTab.use(), { film, at } = shared, id = key(at.pos)
  useEffect(() => () => film.try(id, null), [])
  return <Panel className="clip-panel"><SegmentedControl label="What to change about this clip" value={tab} onChange={(t) => { film.try(id, null); clipTab.set(t) }} data-testid="clipTab" options={TABS.map(({ value, label }) => ({ value, label }))} />
    {tab === 'shot' ? <ClipShotTab {...shared} /> : tab === 'color' ? <ClipColorTab {...shared} /> : tab === 'frame' ? <ClipFrameTab {...shared} /> : <ClipTitleTab {...shared} />}</Panel>
}

function ClipShotTab({ project: p, plan, at, edit }: Shared) {
  const { clip, pos } = at, segments = useSegments(p.events), takes = useData<Take[]>(`projects/${p.id}/takes`), files = useFiles(p.events), markers = useData<Marker[]>(`projects/${p.id}/markers`) ?? []
  const [more, setMore] = useState<Candidate[] | null>(null)
  const describe = (shot: string) => segments.find((s) => s.id === shot)?.desc?.summary ?? shot, proxy = (take?: string) => takes?.find((t) => t.id === take)?.proxy
  const mine = marked(clip), names = (clip.marker ?? []).flatMap((id) => markers.find((m) => m.id === id)?.note || [])
  const take = takes?.find((t) => t.id === clip.take), from = take?.event ? files[p.events.indexOf(take.event)]?.recordings.find((r) => r.id === (take.event_take ?? take.id)) : undefined
  const source = from && [`From ${from.files[0]?.name ?? from.id} at ${timecode(clip.take_in)}`, from.camera, from.created && wallClock(from.created)].filter(Boolean).join(' · ')
  const chapter = plan.chapters[pos.chapter]!, alternates = clip.alternates ?? []
  return <>
    <div className="clip-head"><div className="grow"><p className="note quiet" data-testid="clipPosition">{chapterTitle(chapter.name)} · clip {pos.index + 1} of {chapter.slots.length}</p></div>
      <ToggleButton on={!!clip.locked} icon={clip.locked ? 'lock' : 'unlock'} onLabel="Locked" disabled={mine} data-testid="lockClip" onChange={(on) => edit({ op: 'lock', ...pos, locked: on })}
        title={mine ? 'Your marked moments stay locked; delete the marker in the recording to unlock' : 'Locked clips stay when a chapter gets shorter and when you ask for changes'}>Lock</ToggleButton></div>
    <h2 className="type-panel-title">{at.name}</h2>
    {mine ? <Panel nested icon="flag" title={`Your marked moment${names.length ? ` ${names.map((n) => `“${n}”`).join(', ')}` : ''}`}><p className="soft" data-testid="markedClip">It's always in the film. Trim it as long as the moment stays in.</p></Panel>
      : clip.reason && <Panel nested icon="suggest" title="Why it's here"><p className="soft">{capital(clip.reason)}</p></Panel>}
    {!mine && <section className="stack" style={{ gap: 'var(--space-3)' }}>
      {!!alternates.length && <><h3 className="type-control-label">Swap for</h3><div className="swaps">{alternates.map((a, i) => <SwapTile key={i} image={frame(proxy(a.take), (a.take_in + a.take_out) / 2, 240)} name={describe(a.shot)} data-testid={`swap-${i}`} onClick={() => edit({ op: 'swap', ...pos, alternate: i })} />)}</div></>}
      {!!more?.length && <><h3 className="type-control-label">Other shots that could go here</h3><div className="swaps">{more.map((m) => <SwapTile key={m.shot} image={frame(proxy(m.take), (m.take_in ?? 0) + (m.out - m.in) / 2, 240)} name={m.summary} data-testid={`use-${m.shot}`} onClick={() => edit({ op: 'replace', ...pos, shot: m.shot })} />)}</div></>}
      {more && !more.length && <p className="note quiet">Nothing else in this chapter's days fits here.</p>}
      {!more && <Button wide icon="search" title="Find unused shots from this chapter's days that could replace this clip" data-testid="moreLikeThis" onClick={() => ask<Candidate[]>('GET', `projects/${p.id}/plan/candidates?chapter=${pos.chapter}&index=${pos.index}`).then(setMore, (e: Error) => say(e.message))}>More like this</Button>}
    </section>}
    <span className="grow" />{source && <p className="note quiet" data-testid="clipSource">{source}</p>}
  </>
}

/** Trimming the selected clip, wherever it's dragged from: the strip, the timeline or the buttons. The end clicks onto
 * beats; ⌘ places it freely. */
function useTrim({ project: p, at, film, edit, onEdge }: { project: Project; at: Clip; film: FilmControl; edit: (e: Edit, keep?: Pos) => Promise<void>; onEdge: (words: string | null) => void }) {
  const beats = useTimeline(p)?.beats ?? [], { clip, line, pos, proxy } = at
  const [moved, setMoved] = useState<{ span: Span; edge: 'start' | 'end' } | null>(null), last = useRef<Span | null>(null)
  const c: TimelineClip = line ?? { ...clip, ...pos, speed: clip.speed ?? 1, steady: null, start: at.start, length: at.length, snapped: false, trimmed: false, min_in: clip.in, max_out: clip.out }
  const [lo, hi] = limits(c), span: Span = moved?.span ?? [c.in, c.out], length = span[1] - span[0], onTake = (t: number) => c.take_in + t - c.in
  const drag = (to: Span, edge: 'start' | 'end') => {
    last.current = to
    setMoved({ span: to, edge }); onEdge(`${edge === 'start' ? 'Start' : 'End'} · ${seconds(to[1] - to[0])}`)
    film.peek(file(proxy) ?? null, Math.max(0, edge === 'start' ? onTake(to[0]) : onTake(to[1]) - 1 / 30), key(pos))
  }
  const drop = async () => {
    const to = last.current
    last.current = null
    onEdge(null); film.peek(null)
    if (to && (Math.abs(to[0] - c.in) > 0.005 || Math.abs(to[1] - c.out) > 0.005)) { const [from, end] = allowed(c, to); await edit({ op: 'trim', ...pos, in: from, out: end }) }
    setMoved(null)
  }
  const fit = (edge: 'start' | 'end', to: number, free: boolean) => trimTo(c, edge, to, beats, free)
  return { c, lo, hi, span, length, delta: length - (c.out - c.in), edge: moved?.edge ?? null, onTake, fit, drag, drop }
}
type Trimming = ReturnType<typeof useTrim>

const FRAMES = 8
/** The part in use inside the footage it may use. */
function Trim({ at: { pos, proxy, clip }, edit, busy, trim: { c, lo, hi, span: [a, b], length, delta, edge, onTake, fit, drag, drop } }: Shared & { trim: Trimming }) {
  const look = lookOf(clip.color), speed = clip.speed ?? 1
  const nudge = (name: string, value: number, id: string, make: (d: number) => Span) => <span className="row nowrap"><span className="muted">{name}</span><span className="nudge-value">{seconds(value)}</span>
    {[-1, -0.5, 0.5, 1].map((d) => { const words = `${name} ${Math.abs(d) === 1 ? '1 second' : 'half a second'} ${d < 0 ? 'earlier' : 'later'}`
      return <Button key={d} size="sm" disabled={busy} aria-label={`${d < 0 ? '−' : '+'}${Math.abs(d) === 1 ? '1' : '½'}, ${words}`} title={words} data-testid={`${id}${d > 0 ? '+' : ''}${d.toFixed(1)}`} onClick={() => edit({ op: 'trim', ...pos, ...((s) => ({ in: s[0], out: s[1] }))(make(d)) })}>{d < 0 ? '−' : '+'}{Math.abs(d) === 1 ? '1' : '½'}</Button> })}</span>
  return <Panel className="trim-panel"><div className="row nowrap"><span className="type-control-label time" style={{ whiteSpace: 'nowrap' }} data-testid="clipLength" data-seconds={length.toFixed(1)}>Using {seconds(length)} of {seconds(hi - lo)}</span>
      {edge ? <span data-testid="trimLabel"><Tag tone="selected">{delta >= 0 ? '+' : '−'}{Math.abs(delta).toFixed(1)} s · {seconds(length)}</Tag></span>
        : <span className="note quiet clip-text" title={`Hold ${here.mac ? '⌘' : 'Ctrl'} to place the end between beats`}>{speed !== 1 && <span data-testid="lengthInFilm">{seconds(length / speed)} in the film · </span>}{c.trimmed ? 'Set by hand: its edges stay where you put them' : c.snapped ? 'Ends on the beat' : 'Drag either end into the rest of the shot'}</span>}
      <span className="grow" /><div className="row nowrap dense nudges">{nudge('Start', a - lo, 'trimIn', (d) => [c.in + d, c.out])}{nudge('End', b - lo, 'trimOut', (d) => [c.in, c.out + d])}</div></div>
    <TrimStrip length={hi - lo} value={[a - lo, b - lo]} frames={Array.from({ length: FRAMES }, (_, i) => frame(proxy, onTake(lo + (hi - lo) * (i + 0.5) / FRAMES), 240, { look }))}
      fit={(which, to, free) => { const [x, y] = fit(which, to + lo, free); return [x - lo, y - lo] }}
      onChange={([x, y], which) => drag([x + lo, y + lo], which)} onCommit={() => void drop()} /></Panel>
}

// MARK: the lanes

const ZOOM = { min: 3, max: 240 }
const zoom = signal(Number(localStorage.getItem('timelineZoom')) || STORYBOARD_SCALE)
const setZoom = (z: number) => { const v = Math.min(ZOOM.max, Math.max(ZOOM.min, z)); localStorage.setItem('timelineZoom', String(v)); zoom.set(v) }
const fitAll = signal(0)

function Zoom() {
  return <div className="row nowrap zoom"><Icon name="zoom-out" /><Slider label="Zoom" hideLabel min={ZOOM.min} max={ZOOM.max} value={zoom.use()} data-testid="timelineZoom" onChange={setZoom} /><Icon name="zoom-in" />
    <Button size="sm" title="Zoom so the whole film fits the width" data-testid="timelineFit" onClick={() => fitAll.set((n) => n + 1)}>Fit</Button></div>
}

/** Film, real sound and music, one under the other on the film's own clock, with the playhead through them. On the Cut
 * page the chapters sit above, and the selected clip's edges drag. `whole` fits the film in the width and marks the
 * cuts that moved onto a beat. */
export function Lanes({ project: p, clips, at, film, choose, seek, whole, plan, trim, menu, open }: Played & { whole?: boolean; plan?: Plan; trim?: Trimming; menu?: (c: Clip) => MenuEntry[]; open?: (c: Clip) => void }) {
  const chosen = zoom.use(), fit = fitAll.use(), timeline = useTimeline(p), music = useFilmMusic(p), tracks = useTracks(), beats = timeline?.beats ?? []
  const view = useRef<HTMLDivElement>(null), head = useRef<HTMLDivElement>(null), total = clips.at(-1)!.start + clips.at(-1)!.length, [room, setRoom] = useState(0)
  const scale = whole ? Math.max(1, room - 24) / total : chosen, scaled = useRef(scale)
  scaled.current = scale
  const ruler = [1, 2, 5, 10, 15, 30, 60, 120].find((s) => s * scale >= 90) ?? 300, sounds = clips.filter((c) => c.segment?.sound.length), wide = (length: number) => Math.max(4, length * scale - 3)
  useLayoutEffect(() => { const o = new ResizeObserver(() => setRoom(view.current?.clientWidth ?? 0)); o.observe(view.current!); return () => o.disconnect() }, [])
  useEffect(() => film.follow((t) => { if (head.current) head.current.style.translate = `${t * scaled.current}px 0` }), [])  // moves with every frame, without drawing the lanes again
  useEffect(() => { if (head.current) head.current.style.translate = `${film.now * scale}px 0` }, [scale, film.now])
  // A short film starts fitted, so its clips are wide enough to read.
  useEffect(() => { if (!whole && view.current && total * chosen < view.current.clientWidth * 0.6) setZoom((view.current.clientWidth - 24) / total) }, [])
  useEffect(() => { if (fit && !whole && view.current) setZoom((view.current.clientWidth - 24) / total) }, [fit])
  // Keep the selected clip in sight, and leave the view alone when it already is.
  const zoomed = useRef(0)
  useEffect(() => {
    const v = view.current, a = begins(at) * scale, b = (at.start + at.length) * scale
    if (!v || whole || (zoomed.current === scale && a >= v.scrollLeft && b <= v.scrollLeft + v.clientWidth)) return
    zoomed.current = scale
    v.scrollTo({ left: (a + b) / 2 - v.clientWidth / 2 })
  }, [begins(at), at.start, scale])
  // While an edge is dragged it stays under the mouse, and the clips on that side make room.
  const which = clips.indexOf(at), grow = trim?.edge ? trim.delta / trim.c.speed : 0
  const put = (c: Clip, i = clips.indexOf(c)) => ({ start: c.start + (trim?.edge === 'end' ? i > which ? grow : 0 : i <= which ? -grow : 0), length: c.length + (i === which ? grow : 0) })
  const chapters = plan?.chapters.flatMap((c, i) => { const mine = clips.filter((x) => x.pos.chapter === i); if (!mine.length) return []; const a = put(mine[0]!), b = put(mine.at(-1)!); const start = a.start - (mine[0]!.line?.opening?.length ?? 0); return [{ i, name: chapterTitle(c.name), first: mine[0]!, start, length: b.start + b.length - start }] }) ?? []
  const scrub = (e: PointerEvent<HTMLElement>) => seek(Math.min(total, Math.max(0, (e.clientX - e.currentTarget.getBoundingClientRect().left) / scale)))
  const row = (name: string, icon: IconName, height: number) => <span className="lane-name muted note" style={{ height }}><Icon name={icon} size={16} />{name}</span>
  return <Panel className="lanes-panel" data-testid={whole ? 'musicLaneFull' : undefined}><div className="lane-names"><span style={{ height: 24 }} />{!!chapters.length && row('Chapters', 'story', 24)}{row('Film', 'film', 56)}{whole && row('Beats', 'snap', 16)}{!whole && !!sounds.length && row('Real', 'sound', 40)}{row('Music', 'music', 40)}</div>
    <div ref={view} className="lanes-view"><div className="lanes-film" style={{ width: total * scale }}>
      <div className="ruler" role="slider" tabIndex={0} aria-label="Ruler" aria-valuemin={0} aria-valuemax={Math.round(total)} aria-valuenow={Math.round(film.now)} aria-valuetext={timecode(film.now)} title="Click or drag to move the playhead" data-testid="timelineRuler"
        onPointerDown={(e) => { e.currentTarget.setPointerCapture(e.pointerId); scrub(e) }} onPointerMove={(e) => { if (e.buttons) scrub(e) }} onKeyDown={(e) => { const by = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (by) { e.preventDefault(); seek(film.now + by) } }}>
        {Array.from({ length: Math.floor(total / ruler) + 1 }, (_, i) => <span key={i} className="note quiet" style={{ left: i * ruler * scale }}>{timecode(i * ruler)}</span>)}</div>
      {!!chapters.length && <div className="lane-row" style={{ height: 24 }}>{chapters.map((c) => <LaneClip key={c.i} kind="title" left={c.start * scale} width={wide(c.length)} title={`${c.name} · ${timecode(c.length)}`}>{c.name} · {timecode(c.length)}</LaneClip>)}</div>}
      <div className="lane-row" style={{ height: 56 }}>{clips.map((c, i) => { const o = c.line?.opening; if (!o || !c.clip.title) return null; const start = put(c, i).start - o.length
        return <LaneClip key={`opening-${key(c.pos)}`} kind="film" left={start * scale} width={wide(o.length)} image={`media://theme/${c.clip.title.theme}`} title={`Title · ${c.clip.title.text}`} aria-label={`Title, ${c.clip.title.text}, ${seconds(o.length)}`} data-testid={whole ? undefined : `lane-opening-${key(c.pos)}`}
          onClick={() => { choose(c.pos); film.seek(o.start + Math.min(c.clip.title!.place === 'card' ? CARD_READS : OPENING_READS, o.length / 2)); if (trim) openTab('title') }} /> })}
        {clips.map((c, i) => { const { start, length } = put(c, i)
        return <LaneClip key={key(c.pos)} kind="film" left={start * scale} width={wide(length)} image={picture(c, 160)} selected={c === at} mark={whole || length * scale < 40 ? undefined : marked(c.clip) ? 'flag' : c.clip.locked ? 'lock' : undefined}
          aria-label={[c.name, seconds(length), marked(c.clip) ? 'your marked moment' : c.clip.locked && 'locked'].filter(Boolean).join(', ')} title={open ? `${c.name} · ${seconds(length)}. Double-click to see its recording` : `${c.name} · ${seconds(length)}`} data-testid={whole ? undefined : `lane-${c.clip.shot}`}
          onClick={() => choose(c.pos)} onDoubleClick={open && (() => open(c))} onContextMenu={menu && ((e) => { choose(c.pos); menuAt(e, c.name, menu(c)) })} /> })}
        {trim && <LaneHandles left={put(at).start * scale} width={wide(put(at).length)} onDrag={(edge, by, free) => trim.drag(trim.fit(edge, (edge === 'start' ? trim.c.in : trim.c.out) + by / scale * trim.c.speed, free), edge)} onDrop={() => void trim.drop()}
          onNudge={(edge, by) => { trim.drag(trim.fit(edge, (edge === 'start' ? trim.c.in : trim.c.out) + by / 2, true), edge); void trim.drop() }} />}</div>
      {whole && <div className="lane-row" style={{ height: 16 }} title="Cuts moved onto a beat">{clips.filter((c) => c.line?.snapped).map((c) => <span key={key(c.pos)} className="on-beat" style={{ left: (c.start + c.length) * scale }} />)}</div>}
      {!whole && !!sounds.length && <div className="lane-row" style={{ height: 40 }}>{sounds.map((c) => { const heard = c.segment!.sound.map((s) => capital(s.replaceAll('_', ' '))).join(', '); return <LaneClip key={key(c.pos)} kind="sound" left={put(c).start * scale} width={wide(put(c).length)} title={heard}>{heard}</LaneClip> })}</div>}
      <div className="lane-row" style={{ height: 40 }} role="img" aria-label={beats.length ? `Music, ${beats.length} beats` : 'No music yet'} data-testid="musicLane">
        {music?.pieces.map((m) => { const song = tracks.find((t) => t.id === m.track); return <LaneClip key={m.at} kind="music" left={m.at * scale} width={wide(m.length)} beats={scale < 6 ? undefined : beats.filter((b) => b >= m.at && b < m.at + m.length).map((b) => (b - m.at) * scale)}>{[song?.title ?? 'Missing track', song?.bpm && `${Math.round(song.bpm)} bpm`].filter(Boolean).join(', ')}</LaneClip> })}
        {!music?.pieces.length && <span className="note quiet">No music yet: cuts don't snap to a beat</span>}</div>
      <div ref={head} className="playhead" /></div></div></Panel>
}

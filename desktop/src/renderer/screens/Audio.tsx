import { useEffect, useState } from 'react'
import { Button, Checkbox, EmptyState, Icon, Panel, SegmentedControl, Select, Slider, TextField } from '../components'
import type { Plan, Project, ProjectMusic, Track } from '../../shared/types'
import { act, useTracks } from '../app/api'
import { useFilm } from '../app/film'
import { stop } from '../app/listen'
import { go } from '../app/state'
import { chapterTitle, plural, timecode } from '../app/words'
import { FilmBox, Lanes, useClips, useFilmKeys, useSelection } from './Cut'
import { AddMusicButton, FindMusicButton, searched, TrackRow } from './Music'
import { useFilmMusic, usePlan, useTimeline } from './Project'

const ofProjects = (path: string) => path.startsWith('projects')
const set = (p: Project, change: object) => act('PUT', `projects/${p.id}/music`, change, ofProjects)

/** The film's sound: the tracks at the left, what plays under the film in the middle, how loud at the right. */
export function AudioPage({ project: p }: { project: Project }) {
  const plan = usePlan(p), music = useFilmMusic(p), tracks = useTracks(), [search, setSearch] = useState('')
  useEffect(() => stop, [])
  const usedIn = (t: Track): string[] => !music ? [] : music.settings.mode === 'one' ? music.assignments[0]?.track === t.id ? ['Whole film'] : [] : chapters(music.assignments.flatMap((a, i) => a.track === t.id ? [i + 1] : []))
  return <main className="audio cut">
    <aside className="side"><Panel className="grow"><div className="row between"><h1 className="panel-title">Music</h1><span className="note quiet">{plural(tracks.length, 'track')}</span></div>
      {!!tracks.length && <TextField label="Search music" hideLabel icon="search" placeholder="Search music" value={search} data-testid="searchMusic" onChange={setSearch} />}
      <div className="side-scroll grow">{searched(tracks, search).map((t) => <TrackRow key={t.id} track={t} used={usedIn(t)} />)}{!tracks.length && <p className="quiet">Find free music online, or add songs you own.</p>}</div>
      <FindMusicButton project={p} wide /><AddMusicButton wide /></Panel></aside>
    <div className="scroll stack">{plan?.chapters.some((c) => c.slots.length) ? <Film project={p} plan={plan} /> : plan !== undefined && <EmptyState icon="film" title="No cut yet" action={<Button onClick={() => go({ page: 'story' })}>Go to the story</Button>}>The film and its music appear here once it's cut.</EmptyState>}
      {music && <Choice project={p} music={music} tracks={tracks} />}</div>
    <aside className="side"><div className="side-scroll">{music && <Mix project={p} music={music} />}</div></aside>
  </main>
}

function Film({ project: p, plan }: { project: Project; plan: Plan }) {
  const film = useFilm(p, plan, useTimeline(p)), clips = useClips(plan, p), { at, choose, step, seek } = useSelection(film, clips), shared = { project: p, film, clips, at, choose, seek }
  useFilmKeys(film, seek)
  return <><FilmBox {...shared} small={false} edge={null} onStep={step} /><Lanes {...shared} whole /></>
}

/** What plays: one track or one per chapter, SimpleCut's pick until it's changed. */
function Choice({ project: p, music: m, tracks }: { project: Project; music: ProjectMusic; tracks: Track[] }) {
  const ready = tracks.filter((t) => t.state === 'ready' && !t.missing), one = m.settings.mode === 'one'
  const short = m.runtime - m.pieces.reduce((n, x) => n + Math.min(x.length, ready.find((t) => t.id === x.track)?.duration ?? 0), 0) > 5
  const row = (name: string, seconds: number, key: string, current: string | null | undefined) => <div key={key} className="row nowrap track-for"><span className="grow clip-text">{name} <span className="quiet">{timecode(seconds)}</span></span>
    <Select label={`Music for ${name}`} value={current ?? ''} data-testid={`trackFor-${key}`} options={[{ value: '', label: 'No music' }, ...ready.map((t) => ({ value: t.id, label: `${t.title} · ${timecode(t.duration)}` }))]} onChange={(id) => set(p, { tracks: { [key]: id || null } })} /></div>
  return <Panel><div className="row between"><SegmentedControl label="Music" value={m.settings.mode} options={[{ value: 'one', label: 'One track' }, { value: 'chapters', label: 'One per chapter' }]} data-testid="musicMode" onChange={(mode) => set(p, { mode })} />
      {m.settings.chosen === 'you' && !!ready.length && <Button size="sm" icon="suggest" title="Go back to the music SimpleCut picked for this film" data-testid="useSuggestion" onClick={() => act('DELETE', `projects/${p.id}/music`, undefined, ofProjects)}>Use my suggestion</Button>}</div>
    {!ready.length ? <p className="muted">{m.analysing > 0 ? `Reading the tempo of ${plural(m.analysing, 'new track')}…` : 'Add music on the left to choose a track. Without any, the film keeps only its own sound.'}</p>
      : <><p className="row nowrap muted"><Icon name="suggest" /><span className="grow" data-testid="musicWhy">{m.why}</span></p>
        {one ? row('Whole film', m.runtime, '*', m.assignments[0]?.track) : m.chapters.map((c, i) => row(chapterTitle(c.name), c.seconds, c.name, m.assignments[i]?.track))}
        {short && <p className="note quiet">Some music is shorter than its part of the film and repeats.</p>}</>}
  </Panel>
}

/** Chapters 1, 3, 4 and 5 as “Ch. 1, 3–5”. */
function chapters(all: number[]): string[] {
  const runs: [number, number][] = []
  for (const n of all) if (runs.at(-1)?.[1] === n - 1) runs.at(-1)![1] = n; else runs.push([n, n])
  return runs.length ? [`Ch. ${runs.map(([a, b]) => a === b ? a : `${a}–${b}`).join(', ')}`] : []
}

const loudness = (v: number, full = 'High') => v < 0.01 ? 'Off' : v < 0.25 ? 'Very low' : v < 0.45 ? 'Low' : v < 0.7 ? 'Medium' : v < 0.99 ? 'High' : full

function Mix({ project: p, music: { settings: s } }: { project: Project; music: ProjectMusic }) {
  const [level, setLevel] = useState(s.level), [natural, setNatural] = useState(s.natural)
  useEffect(() => { setLevel(s.level); setNatural(s.natural) }, [s.level, s.natural])
  const slider = (label: string, value: number, words: string, key: 'level' | 'natural', change: (v: number) => void, id: string) => <div><div className="row between"><span>{label}</span><span className="muted">{words}</span></div>
    <Slider label={label} hideLabel min={0} max={1} step={0.01} value={value} data-testid={id} onChange={change} onCommit={(v) => { if (v !== s[key]) void set(p, { [key]: v }) }} /></div>
  return <Panel title="Mix">
    {slider('Music', level, loudness(level), 'level', setLevel, 'musicLevel')}
    {slider('Real sound', natural, loudness(natural, 'Full'), 'natural', setNatural, 'naturalLevel')}
    <Checkbox label="Dip music under speech and laughter" checked={s.duck !== 'off'} data-testid="duck" onChange={(on) => set(p, { duck: on ? 'a_lot' : 'off' })} />
    {s.duck !== 'off' && <SegmentedControl label="How far the music dips" value={s.duck} options={[{ value: 'a_little', label: 'A little' }, { value: 'a_lot', label: 'A lot' }]} data-testid="duckAmount" onChange={(duck) => set(p, { duck })} />}
    <h3 className="panel-title fit-title">Fit to music</h3>
    <span title="Each cut moves onto the nearest beat. Clips you trimmed by hand keep their edges."><Checkbox label="Snap cuts to the beat" checked={s.snap} data-testid="snapToBeat" onChange={(snap) => set(p, { snap })} /></span>
    <span title="The last track starts late enough that its own ending closes the film"><Checkbox label="End on the music's ending" checked={s.end_on_music} data-testid="endOnMusic" onChange={(on) => set(p, { end_on_music: on })} /></span>
  </Panel>
}

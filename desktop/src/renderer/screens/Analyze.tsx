import { useState } from 'react'
import { Button, MediaRow, menuButton, Panel, Picture, Select, Tag, ToggleButton, VideoCard } from '../components'
import type { EventRecording, Plan, Project, Segment, Story } from '../../shared/types'
import { frame, useData } from '../app/api'
import { nameFace, needsName } from '../app/faces'
import { useClusters, useFiles, useSegments, useSummaries } from '../app/library'
import { go } from '../app/state'
import { capital, dayLabel, plural, timecode, wallClock } from '../app/words'
import { ClusterRow, NamePeopleSheet } from './People'
import { useFilmEvents } from './Project'
import { RunPanel } from './Run'

const words = (code: string) => capital(code.replaceAll('_', ' '))

/** What SimpleCut sees: the shot it has just described while it works, then everything it found. */
export function AnalyzePage({ project: p }: { project: Project }) {
  const events = useFilmEvents(p), segments = useSegments(p.events)
  const story = useData<Story | null>(`projects/${p.id}/story`), plan = useData<Plan | null>(`projects/${p.id}/plan`)
  const faces = <WhoIsWho project={p} />, must = <MustHavesFound story={story} plan={plan} segments={segments} />
  const next = p.events_ready && <Button variant="primary" size="lg" wide icon="suggest" title="The story comes first: a few questions, then the cut" data-testid="cutReady" onClick={() => go({ page: p.has_plan ? 'cut' : 'story' })}>{p.has_plan ? 'Open the cut' : "Cut with what's ready"}</Button>
  return <main className="beside film-page">
    <div className="grow scroll stack">
      {!p.events_ready && <><Watching segments={segments} /><Days events={p.events} /></>}
      {events.map((e) => <RunPanel key={e.id} event={e} />)}
      <Segments segments={segments} />
    </div>
    <aside className="side"><div className="side-scroll stack grow">{faces}{must}</div>{next}</aside>
  </main>
}

/** The latest described shot, large, in the words the model used. */
function Watching({ segments }: { segments: Segment[] }) {
  const [back, setBack] = useState(0)
  const seen = segments.filter((s) => s.desc?.usable), s = seen.length ? seen[seen.length - 1 - back % seen.length] : undefined
  if (!s?.desc) return null
  const tags = [words(s.desc.moment_type), ...s.people, ...s.sound.slice(0, 2).map(words), `Fits the brief, ${s.desc.brief_fit} of 5`]
  return <section className="pic watching" aria-label="What SimpleCut is seeing"><Picture src={frame(s.proxy, (s.start + s.end) / 2, 1280)} /><span className="scrim" />
    <div className="watching-words"><div className="grow stack" style={{ gap: 'var(--space-3)' }}><p className="type-narration">{s.desc.summary}</p><div className="row on-picture-tags">{tags.map((t) => <Tag key={t}>{t}</Tag>)}</div></div>
      {seen.length > 1 && <Button variant="solid" onClick={() => setBack(back + 1)}>Next shot</Button>}</div></section>
}

/** Each day fills as its clips are described. */
function Days({ events }: { events: string[] }) {
  const recordings = useFiles(events).flatMap((f) => f?.recordings ?? []), aside = useSummaries(events).reduce((n, s) => n + (s.unusable ?? 0), 0)
  const days = new Map<string, EventRecording[]>()
  for (const r of recordings) { const d = r.created?.slice(0, 10) ?? ''; days.set(d, [...days.get(d) ?? [], r]) }
  const sum = (rs: EventRecording[], of: 'described' | 'to_describe') => rs.reduce((n, r) => n + r[of], 0)
  const done = sum(recordings, 'described'), all = sum(recordings, 'to_describe')
  if (!all) return null
  return <Panel><div className="row between"><h2 className="type-screen-title time">Watched {done} of {plural(all, 'shot')}</h2>{aside > 0 && <span className="quiet">{aside} set aside: too dark, blurry or near-identical</span>}</div>
    <div className="days">{[...days].sort(([a], [b]) => a < b ? -1 : 1).map(([d, rs]) => { const part = sum(rs, 'described') / Math.max(1, sum(rs, 'to_describe')), first = rs.find((r) => r.proxy)
      return <div key={d} className="day" role="img" aria-label={`${d ? dayLabel(d) : 'No date'}: ${sum(rs, 'described')} of ${sum(rs, 'to_describe')} watched`}><div className="day-picture"><div style={{ clipPath: `inset(0 ${100 - part * 100}% 0 0)` }}><Picture src={frame(first?.proxy, (first?.duration ?? 0) / 2, 240)} /></div></div><span className="note quiet">{d ? dayLabel(d) : 'No date'}</span></div> })}</div></Panel>
}

function WhoIsWho({ project: p }: { project: Project }) {
  const [typed, setTyped] = useState<Record<string, string>>({}), [naming, setNaming] = useState<string | null>(null)
  const events = useFilmEvents(p), all = useClusters(p.events)
  const open = all.filter(({ cluster: c }) => needsName(c) && !c.minor).sort((a, b) => b.cluster.face_count - a.cluster.face_count)
  const known = new Set(all.flatMap(({ cluster: c }) => c.person ? [c.person.name] : []))
  const event = events.find((e) => e.id === naming)
  if (!all.length) return null
  const more = events.filter((e) => all.some((x) => x.event === e.id))
  return <Panel title="Who is who?" note={open.length ? `${open.length === 1 ? 'One face still needs' : `${open.length} faces still need`} a name. Names stay on your own machines.` : known.size ? [...known].join(', ') : 'Everyone here is named or ignored.'}>
    {open.slice(0, 4).map(({ event: e, cluster: c }) => <ClusterRow key={`${e}${c.id}`} compact event={e} cluster={c} text={typed[`${e}${c.id}`] ?? ''} onText={(v) => setTyped((t) => ({ ...t, [`${e}${c.id}`]: v }))}
      save={() => { const name = typed[`${e}${c.id}`]?.trim(); if (name) { setTyped((t) => ({ ...t, [`${e}${c.id}`]: '' })); void nameFace(e, c.id, { name }) } }} />)}
    {more.length > 1 ? <Button size="sm" data-testid="namePeople" {...menuButton('Events', more.map((e) => ({ label: e.name, onSelect: () => setNaming(e.id) })))}>See everyone…</Button>
      : <Button size="sm" data-testid="namePeople" onClick={() => setNaming(more[0]!.id)}>See everyone…</Button>}
    {event && <NamePeopleSheet event={event} onClose={() => setNaming(null)} />}
  </Panel>
}

/** What the story asks for, and the shot that shows it: in the cut, or proposed for it. */
export function useMustHaves(story?: Story | null, plan?: Plan | null, segments: Segment[] = []): { name: string; image?: string; at?: number; found: boolean }[] {
  return (story?.spec.must_include ?? []).map((m, i) => {
    const name = m.split(' (shots')[0]!
    const shot = plan?.must_include_coverage?.find((c) => c.item === i + 1)?.shot
    const moment = story!.proposal.must_haves.find((x) => x.moment === name)
    const s = segments.find((x) => x.id === (shot ?? moment?.shots[0]))
    return { name, image: s && frame(s.proxy, (s.start + s.end) / 2, 240), found: plan ? !!shot : !!s }
  })
}

function MustHavesFound({ story, plan, segments }: { story?: Story | null; plan?: Plan | null; segments: Segment[] }) {
  const items = useMustHaves(story, plan, segments)
  if (!items.length) return null
  return <Panel title="Must-haves">{items.map((m) => <MediaRow key={m.name} image={m.image} pending={!m.found} done={m.found} state={m.found ? 'Found' : 'Not yet'}><span>{capital(m.name)}</span></MediaRow>)}</Panel>
}

function Segments({ segments }: { segments: Segment[] }) {
  const [strong, setStrong] = useState(false), [day, setDay] = useState('all'), [most, setMost] = useState(120)
  const days = [...new Set(segments.flatMap((s) => s.time ? [s.time.slice(0, 10)] : []))].sort()
  const rows = segments.filter((s) => (!strong || (s.desc?.brief_fit ?? 0) >= 4) && (day === 'all' || s.time?.startsWith(day)))
  if (!segments.length) return null
  return <section className="stack"><div className="row"><h2 className="type-panel-title">Segments</h2><span className="quiet time">{rows.length === segments.length ? segments.length : `${rows.length} of ${segments.length}`}</span><span className="grow" />
    {days.length > 1 && <Select label="Day" value={day} options={[{ value: 'all', label: 'All days' }, ...days.map((d) => ({ value: d, label: dayLabel(d) }))]} onChange={setDay} />}
    <ToggleButton on={strong} icon="star" data-testid="strongOnly" onChange={setStrong}>Strong only</ToggleButton></div>
    <div className="videos" data-testid="segmentGrid">{rows.slice(0, most).map((s) => <VideoCard key={s.id} image={frame(s.proxy, (s.start + s.end) / 2, 420)} name={s.time ? wallClock(s.time) : s.id} note="" time={timecode(s.end - s.start)}>
      <span className="two-lines">{s.desc?.summary ?? 'Not described'}</span>
      <span className="note quiet clip-text">{[s.desc ? `Fit ${s.desc.brief_fit} of 5` : null, s.desc && capital(s.desc.focus), ...s.people, ...s.sound.map(words)].filter(Boolean).join(' · ')}</span></VideoCard>)}</div>
    {rows.length > most && <div><Button onClick={() => setMost(most + 240)}>Show more</Button></div>}</section>
}

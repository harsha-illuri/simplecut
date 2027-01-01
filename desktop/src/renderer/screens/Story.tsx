import { useEffect, useState } from 'react'
import { Button, Checkbox, ChoiceCard, EmptyState, Icon, ListRow, MediaRow, Meter, More, OptionRows, Panel, Picture, ProgressRing, SegmentedControl, Sheet, Status, TextArea, Notice } from '../components'
import { errorText, fraction, isActive, secondsLeft } from '../../shared/jobs'
import type { Answer, Project, Question, Segment, Story } from '../../shared/types'
import { act, frame, know, useData, useJob, useJobs, useProjectJob } from '../app/api'
import { useSegments, useSummaries } from '../app/library'
import { signal } from '../app/signal'
import { go } from '../app/state'
import { capital, chapterTitle, dayRange, plural, timecode, timeLeft } from '../app/words'
import { useMustHaves } from './Analyze'
import { BRIEF_HELP } from './Home'
import { useFilmEvents, usePlan, useTimeline } from './Project'

const LABELS: Record<string, string> = { balance: 'Split', chapters: 'Chapters', must_haves: 'Must-haves', shape: 'Order', tone: 'Tone', minutes: 'Length' }
const HELP: Record<string, string> = {
  chapters: 'Found from the days and places in your footage. Click one to leave it out.', must_haves: 'These will be in the first cut, whatever else changes.', shape: 'Clips keep their real order inside a chapter either way.',
  tone: 'It guides which moments are picked and how fast they change.', minutes: 'As long as it needs: everything that matters is in, and repeats and clips without much to them stay out.',
}
const choiceOf = (s: Story, q: Question): Answer => s.answers[q.id] ?? q.default
const minutesWords = (v: Answer) => Array.isArray(v) ? (!v[1] ? 'As long as it needs' : v[0] === v[1] ? `${v[0]} min` : `${v[0]}–${v[1]} min`) : ''

function inWords(q: Question, v: Answer): string {
  if (q.kind === 'range') return minutesWords(v)
  if (q.kind === 'one') return capital(String(v).split(',')[0] === 'upbeat' ? String(v) : String(v).split(/,| \(/)[0]!)
  const picked = (v as number[]).flatMap((i) => q.options?.[i] ? [chapterTitle(q.options[i]!).split(' (')[0]!] : [])
  return !picked.length ? 'None' : capital(picked.length > 3 ? `${picked.slice(0, 2).join(', ')} and ${picked.length - 2} more` : picked.join(', '))
}

/** A few questions, one at a time, then what the film will be. */
export function StoryPage({ project: p }: { project: Project }) {
  const story = useData<Story | null>(`projects/${p.id}/story`), job = useProjectJob(p, 'story'), busy = isActive(job)
  if (story === undefined) return null
  if (p.auto && !p.has_plan) return <Making project={p} />
  if (!story && !busy) return <Start project={p} />
  if (!story || busy) return <main className="page scroll"><EmptyState icon="story" title="Reading the footage…" action={<ProgressRing label="Reading the footage" value={30} size={28} />}>
    SimpleCut proposes chapters, must-have moments and a balance from what it found, then asks a few short questions.</EmptyState></main>
  return <Questions project={p} story={story} />
}

/** Set by "Ask me questions first": the next story opens at its first question, even when there's a cut already. */
const fromTheStart = signal(false)

/** Other words for a film that has a story: then it's planned again. */
function EditDescription({ project: p, onClose }: { project: Project; onClose: () => void }) {
  const [brief, setBrief] = useState(p.brief), [busy, setBusy] = useState(false), words = brief.trim()
  const jobs = [useProjectJob(p, 'story'), useProjectJob(p, 'plan'), useProjectJob(p, 'change')].some(isActive), ok = !!words && !busy && !jobs
  const save = async (then: 'make-again' | 'story') => {
    if (!ok) return
    setBusy(true)
    const done = (words === p.brief.trim() || await act('PATCH', `projects/${p.id}`, { brief: words })) && await act('POST', `projects/${p.id}/${then}`)
    if (done) { fromTheStart.set(then === 'story'); onClose() } else setBusy(false)
  }
  const why = !words ? 'Say a few words about the film first' : jobs ? 'SimpleCut is still working on this film' : undefined
  return <Sheet open title="What is this film about?" width={680} onClose={onClose}
    actions={<><Button onClick={onClose}>Cancel</Button><span className="grow" /><Button disabled={!ok} title={why} data-testid="askAgain" onClick={() => save('story')}>Ask me questions first</Button><Button variant="primary" icon="suggest" disabled={!ok} title={why} data-testid="makeFilmAgain" onClick={() => save('make-again')}>Make the film again</Button></>}>
    <TextArea label="What is this film about?" hideLabel value={brief} onChange={setBrief} rows={5} data-testid="editBrief" />
    <p className="note quiet">SimpleCut plans a new story from these words. {p.has_plan ? 'The new cut takes the place of this one, with the changes you made to it. Undo brings it back.' : ''} The footage isn’t analyzed again, so this takes minutes.</p>
  </Sheet>
}

/** No story yet: say what the film is about and SimpleCut makes it, or go through the questions first. */
function Start({ project: p }: { project: Project }) {
  const [brief, setBrief] = useState(p.brief), job = useProjectJob(p, 'story'), words = brief.trim()
  const make = async () => { if (words === p.brief.trim() || await act('PATCH', `projects/${p.id}`, { brief: words })) await act('POST', `projects/${p.id}/make`) }
  return <main className="page scroll"><div className="making stack"><h1 className="type-question">What is this film about?</h1>
    <p className="quiet lead">{BRIEF_HELP}</p>
    <TextArea label="What is this film about?" hideLabel value={brief} onChange={setBrief} rows={4} placeholder="Who was there, what happened, how long should it be?" data-testid="storyBrief" />
    {job?.state === 'failed' && <Notice kind="error">The story didn’t work out: {errorText(job) || 'unknown reason'}.</Notice>}
    <div className="row"><Button variant="primary" size="lg" icon="suggest" disabled={!words} title={words ? undefined : 'Say a few words about the film first'} data-testid="makeFilm" onClick={make}>Make the film</Button>
      <Button size="lg" disabled={!p.events_ready} title={p.events_ready ? undefined : 'The questions come from the footage, so it has to be analyzed first'} data-testid="proposeStory" onClick={() => act('POST', `projects/${p.id}/story`)}>Ask me questions first</Button></div></div></main>
}

/** A film that makes itself: which step it's at, and a way to take over. */
function Making({ project: p }: { project: Project }) {
  const events = useFilmEvents(p), jobs = useJobs(), story = useProjectJob(p, 'story'), plan = useProjectJob(p, 'plan'), watching = jobs.find((j) => j.kind === 'analyze' && p.events.includes(j.target))
  const broken = events.find((e) => e.analysis === 'failed'), analysis = useJob(broken?.job), failed = broken ? analysis ?? null : [plan, story].find((j) => j?.state === 'failed')
  const now = !p.events_ready ? 0 : !p.has_story ? 1 : 2, job = [watching, story, plan][now], share = isActive(job) ? Math.floor(fraction(job!) * 100) : 0, left = now === 0 ? secondsLeft(watching) : null
  const waits = now === 0 && events.some((e) => e.analysis === 'scheduled'), paused = job?.state === 'paused'
  const steps = ['Watch the footage', 'Plan the story', 'Make the cut']
  return <main className="page scroll"><div className="making stack" data-testid="making"><h1 className="type-question">SimpleCut is making this film</h1>
    <p className="quiet lead">{now === 0 ? `Watching the footage takes the longest: minutes to hours, depending on your computer.${watching?.state === 'running' && left === null ? ' The time left shows once it has watched a few shots.' : ''} You can close this film and do something else.` : 'This takes a few minutes. The cut opens here when it’s ready, and you can change all of it.'}</p>
    <Panel nested><p className="soft">{p.brief}</p></Panel>
    <ol className="stack steps">{steps.map((s, i) => <li key={s} aria-current={i === now ? 'step' : undefined}><Status dot={i < now ? 'ready' : i === now && !failed ? 'working' : i === now ? 'attention' : 'idle'}>{s}{i === now && !failed ? waits ? ' · starts tonight' : paused ? ' · paused' : share ? ` · ${share}%${left === null ? '' : ` · ${timeLeft(left)}`}` : '' : ''}</Status></li>)}</ol>
    {failed !== undefined && <Notice kind="error" actions={<Button size="sm" data-testid="makeAgain" onClick={() => act('POST', `projects/${p.id}/make`)}>Try again</Button>}>This step didn’t work out: {(failed && errorText(failed)) || 'unknown reason'}.</Notice>}
    <div className="row"><Button data-testid="stopMaking" onClick={() => act('DELETE', `projects/${p.id}/make`)}>Stop, I’ll choose myself</Button>
      {now === 0 && <Button variant="ghost" onClick={() => go({ page: 'analyze' })}>See what it’s watching</Button>}</div></div></main>
}

function Questions({ project: p, story }: { project: Project; story: Story }) {
  const [editing, setEditing] = useState(false), again = fromTheStart.use()
  useEffect(() => { if (again) fromTheStart.set(false) }, [])
  const [step, setStep] = useState(again ? 0 : p.has_plan || story.questions.every((q) => story.answers[q.id] !== undefined) ? story.questions.length : 0)
  const segments = useSegments(p.events), q = story.questions[step]
  const answer = async (answers: Record<string, Answer>) => {
    know(`projects/${p.id}/story`, { ...story, answers: { ...story.answers, ...answers } })  // shown at once; the engine's own answer follows
    await act('PUT', `projects/${p.id}/story/answers`, { answers })
  }
  const n = story.questions.length, open = q && story.answers[q.id] === undefined
  const next = () => { if (q && open) void answer({ [q.id]: choiceOf(story, q) }); setStep(step + 1) }
  return <main className="beside film-page">
    <Panel className="question grow">
      <div className="question-body">{q ? <Ask key={q.id} question={q} value={choiceOf(story, q)} story={story} segments={segments} onAnswer={(v) => answer({ [q.id]: v })} /> : <Summary project={p} story={story} segments={segments} onAnswer={answer} />}</div>
      <div className="row nowrap"><Button disabled={step === 0} onClick={() => setStep(step - 1)}>Back</Button>
        <span className="grow quiet center time">{q ? `Question ${step + 1} of ${n}` : ''}</span>
        {q ? <>{open && <Button variant="ghost" title="Leave it to SimpleCut" onClick={() => setStep(step + 1)}>Skip</Button>}<Button variant="primary" data-testid="nextQuestion" onClick={next}>{step === n - 1 ? 'See the plan' : 'Next question'}</Button></> : <MakeCut project={p} story={story} />}</div>
    </Panel>
    <aside className="side"><Panel title="The film so far" className="side-scroll grow">
      <Panel nested><p className="soft" data-testid="storyBriefNow">{p.brief || p.title}</p><div><Button size="sm" icon="pencil" data-testid="editDescription" onClick={() => setEditing(true)}>Edit description</Button></div></Panel>
      <div role="listbox" aria-label="Your answers">{story.questions.map((x, i) => <ListRow key={x.id} selected={i === step} data-testid={`answer-${x.id}`} onClick={() => setStep(i)}><span className="answer-name quiet">{LABELS[x.id] ?? x.question}</span><span className="grow">{inWords(x, choiceOf(story, x))}</span></ListRow>)}
        <ListRow selected={!q} data-testid="answer-plan" onClick={() => setStep(n)}><span className="answer-name quiet">The plan</span><span className="grow">{plural(story.spec.chapters.length, 'chapter')}, {plural(story.spec.must_include.length, 'must-have')}</span></ListRow></div>
      <span className="grow" /><p className="note quiet">These become rules. If a first cut breaks one, SimpleCut fixes it before you see it.</p>
    </Panel></aside>
    {editing && <EditDescription project={p} onClose={() => setEditing(false)} />}
  </main>
}

/** The strongest shot of some kind, for a picture that stands for an answer. */
const best = (segments: Segment[], fits: (s: Segment) => boolean): string | undefined => {
  const s = segments.filter((x) => x.desc?.usable && fits(x)).sort((a, b) => b.desc!.brief_fit - a.desc!.brief_fit)[0]
  return s && frame(s.proxy, (s.start + s.end) / 2, 900)
}

function Ask({ question: q, value, story, segments, onAnswer }: { question: Question; value: Answer; story: Story; segments: Segment[]; onAnswer: (v: Answer) => void }) {
  const note = q.note ? `Your footage ${q.note.replace(/^the footage /, '')}.` : HELP[q.id], options = q.options ?? []
  const body = () => {
    if (q.id === 'balance') {
      const people = [90, 70, 50][options.indexOf(String(value))] ?? 70
      return <><div className="halves"><div className="pic half" style={{ flexGrow: people }}><Picture src={best(segments, (s) => s.desc!.focus !== 'place')} /><span className="scrim" /><span className="half-name type-narration">People</span></div>
        <div className="pic half" style={{ flexGrow: 100 - people }}><Picture src={best(segments, (s) => s.desc!.focus === 'place')} /><span className="scrim" /><span className="half-name type-narration">Places</span></div></div>
        <SegmentedControl label={q.question} value={String(value)} options={options.map((o) => ({ value: o, label: capital(o) }))} onChange={onAnswer} /></>
    }
    if (q.kind === 'one') return <OptionRows label={q.question} value={String(value)} options={options.map((o) => { const [, name, more] = /^([^(]+?)(?:, (day by day.*)| (\(.*))?$/.exec(o) ?? [, o]; return { value: o, label: capital(name ?? o), note: more ? capital(more) : undefined } })} onChange={onAnswer} />
    if (q.kind === 'range') {
      const now = (value as number[]).join(), usual = ['0,0', '2,3', '4,6', '7,10']
      const all = usual.includes(now) ? usual : [...usual, now].sort((a, b) => parseFloat(a) - parseFloat(b))
      return <SegmentedControl label={q.question} value={now} options={all.map((v) => ({ value: v, label: minutesWords(v.split(',').map(Number)) }))} onChange={(v) => onAnswer(v.split(',').map(Number))} />
    }
    const picked = new Set(value as number[])
    const image = (i: number) => {
      if (q.id === 'chapters') { const days = story.proposal.chapters[i]?.days ?? []; return best(segments, (s) => days.some((d) => s.time?.startsWith(d))) }
      const shots = story.proposal.must_haves[i]?.shots ?? []
      return best(segments, (s) => shots.includes(s.id))
    }
    return <div className="choices">{options.map((o, i) => { const [, name, days] = /^(.+?)(?: \((.+)\))?$/.exec(chapterTitle(o)) ?? [, o]
      return <ChoiceCard key={i} image={image(i)} name={capital(name ?? o)} note={days} selected={picked.has(i)} data-testid={`choice-${i}`} onChange={(on) => onAnswer([...picked].filter((x) => x !== i).concat(on ? i : []).sort((a, b) => a - b))} /> })}
      {!options.length && <p className="quiet">SimpleCut found nothing to suggest here.</p>}</div>
  }
  return <section className="stack grow" style={{ gap: 'var(--space-7)' }} data-testid={`question-${q.id}`}><header><h1 className="type-question">{q.question}</h1>{note && <p className="quiet lead">{note}</p>}</header>{body()}</section>
}

function Summary({ project: p, story, segments, onAnswer }: { project: Project; story: Story; segments: Segment[]; onAnswer: (a: Record<string, Answer>) => void }) {
  const plan = usePlan(p), must = useMustHaves(story, plan, segments), names = [...new Set(useSummaries(p.events).flatMap((s) => s.people ?? []))].sort()
  const planned = new Map((plan?.chapters ?? []).map((c) => [c.name, c.slots.reduce((n, s) => n + (s.out - s.in) / (s.speed ?? 1), 0)]))
  const strong = new Map<string, number>()
  for (const s of segments) if ((s.desc?.brief_fit ?? 0) >= 4 && s.time) strong.set(s.time.slice(0, 10), (strong.get(s.time.slice(0, 10)) ?? 0) + s.end - s.start)
  const spec = story.spec, runtime = useTimeline(p)?.runtime_s ?? plan?.meta.runtime_s ?? 0, peak = plan && [...spec.chapters].sort((a, b) => (planned.get(b.name) ?? 0) - (planned.get(a.name) ?? 0))[0]?.name
  return <div className="stack" style={{ gap: 'var(--space-6)' }}>
    <header><h1 className="type-question">{plan ? 'The plan for this film' : 'Ready for a first cut'}</h1>
      <p className="quiet lead" data-testid="storyTotals"><span className="time">{runtime ? timecode(runtime) : '—'}</span>{spec.auto_length ? ', as long as it needs' : ` of ${minutesWords([spec.min_minutes, spec.max_minutes])}`} · {plan ? `${Math.round(plan.meta.places_share * 100)}% places` : 'places —'} (aim {Math.round(spec.places_share_min * 100)}–{Math.round(spec.places_share_max * 100)}%)</p></header>
    <section><h2 className="type-panel-title" title="In trip order. Each bar shows the planned length inside the good footage available.">Chapters</h2>
      {spec.chapters.map((c) => { const now = planned.get(c.name), have = Math.max((c.days ?? []).reduce((n, d) => n + (strong.get(d) ?? 0), 0), now ?? 0, 1), days = c.days?.length ? dayRange([c.days[0]!, c.days.at(-1)!]) : null
        return <div key={c.name} className="chapter-line" data-testid={`chapter-${c.name}`}><div><p className="type-control-label row nowrap" style={{ gap: 6 }}>{chapterTitle(c.name)}{c.name === peak && spec.chapters.length > 1 && <span title="The film's biggest chapter"><Icon name="star-fill" size={16} label="The film's biggest chapter" /></span>}</p>
          <p className="note quiet clip-text">{[days, c.hint].filter(Boolean).join(' · ')}</p></div>
          <Meter label={`${chapterTitle(c.name)}: planned length of its good footage`} value={(now ?? 0) / have * 100} />
          <div className="end"><p className="type-control-label time">{now ? timecode(now) : '—'}</p><p className="note quiet">of {Math.max(1, Math.round(have / 60))} min strong</p></div></div> })}
    </section>
    <div className="columns"><section className="stack grow" style={{ gap: 'var(--space-3)' }}><h2 className="type-panel-title">Must-haves</h2>{must.map((m) => <MediaRow key={m.name} image={m.image} pending={!m.image}><span>{capital(m.name)}</span></MediaRow>)}{!must.length && <p className="quiet">None chosen.</p>}</section>
      <section className="stack grow" style={{ gap: 'var(--space-1)' }}><h2 className="type-panel-title">Featured people</h2>
        {names.length ? names.map((n) => <Checkbox key={n} label={n} checked={spec.featured.includes(n)} data-testid={`feature-${n}`} onChange={(on) => onAnswer({ featured: names.filter((x) => x === n ? on : spec.featured.includes(x)) })} />)
          : <p className="quiet">Name the people in this film's footage to feature them.</p>}</section></div>
    {!!story.notes.length && <div data-testid="storyNotes"><More label={`SimpleCut adjusted ${plural(story.notes.length, 'thing')} to fit the footage`}><ul className="notes muted">{story.notes.map((t) => <li key={t}>{chapterTitle(t)}</li>)}</ul></More></div>}
  </div>
}

function MakeCut({ project: p, story }: { project: Project; story: Story }) {
  const busy = isActive(useProjectJob(p, 'plan'))
  return <><span className="note quiet row nowrap">{busy ? <><ProgressRing label="Cutting" value={30} />Cutting… about a minute per chapter</> : `About ${Math.max(1, Math.floor(story.spec.chapters.length / 2) + 1)} min`}</span>
    <Button variant="primary" size="lg" icon="suggest" disabled={busy} data-testid="makeCut" onClick={() => act('POST', `projects/${p.id}/plan`)}>{p.has_plan ? 'Cut again' : 'Make the cut'}</Button></>
}

import { Button, IconButton, Meter, Notice, Panel, Popover, PressRow, ProgressRing, StatusRow, type Dot } from '../components'
import { doing, fraction } from '../../shared/jobs'
import type { Job, Machine } from '../../shared/types'
import { cancel, pause, resume, useData, useEvents, useJobs, useMachines, useProjects } from './api'
import { openSettings } from './state'
import { capital, here, list, plural, timeOfDay } from './words'

/** What the computers are doing: the panel at the foot of the sidebar, and two round buttons inside a film. */

const waits = (j: Job) => j.state === 'queued' && j.not_before > Date.now() / 1000 ? `Starts ${timeOfDay(j.not_before)}` : { queued: 'Waiting', paused: 'Paused' }[j.state as string] ?? capital(j.state)

function JobList() {
  const jobs = useJobs(), events = useEvents(), projects = useProjects()
  const outside = (useMachines()?.machines ?? []).filter((m) => m.where === 'outside')
  const late = useData<{ late_started?: number }>('health')?.late_started ?? 0
  const name = (j: Job) => events.find((e) => e.id === j.target)?.name ?? projects.find((p) => p.id === j.target)?.title ?? ''
  return <>
    <h2 className="type-control-label">Background work</h2>
    {!jobs.length && <p className="quiet">Nothing running.</p>}
    {late > 0 && <Notice>Started {plural(late, 'job')} from last night: SimpleCut was closed when {late === 1 ? 'it was' : 'they were'} due.</Notice>}
    {jobs.map((j) => <Panel key={j.id} nested>
      <div className="row" style={{ flexWrap: 'nowrap' }}><span className="grow clip-text">{capital(doing(j, name(j)))}</span><span className="note quiet time">{j.state === 'running' ? `${Math.floor(fraction(j) * 100)}%` : waits(j)}</span></div>
      <Meter label={capital(doing(j, name(j)))} value={fraction(j) * 100} />
      <div className="row">
        {j.state === 'running' && j.kind !== 'copy' && <Button size="sm" onClick={() => pause(j)}>Pause</Button>}
        {j.state === 'paused' && <Button size="sm" onClick={() => resume(j)}>Resume</Button>}
        <Button size="sm" onClick={() => cancel(j)}>Cancel</Button>
      </div>
    </Panel>)}
    {!!outside.length && <Notice kind="warning">Frames go to {list(outside.map((m) => m.name))} (outside your home network).</Notice>}
    <Button size="sm" variant="ghost" icon="computer" onClick={() => openSettings('machines')}>Machine settings…</Button>
  </>
}

/** "63%", "2 waiting", "No jobs". */
function useWork(): { text: string; at: number | null; waiting: boolean } {
  const jobs = useJobs(), running = jobs.find((j) => j.state === 'running')
  if (running) return { text: `${Math.floor(fraction(running) * 100)}%${jobs.length > 1 ? ` +${jobs.length - 1}` : ''}`, at: fraction(running) * 100, waiting: false }
  return { text: jobs.length ? `${jobs.length} waiting` : 'No jobs', at: null, waiting: !!jobs.length }
}

const STATES: Record<string, [string, Dot]> = { connected: ['Ready', 'ready'], standby: ['Standby', 'idle'], unreachable: ['Not answering', 'trouble'], model_missing: ['Needs its model', 'attention'] }
const stateOf = (m: Machine, active: string | null): [string, Dot] => m.id === active ? ['Ready', 'ready'] : STATES[m.state ?? ''] ?? ['Standby', 'idle']

/** Which AI machine gets the work: "Desktop · Ready", "AI not answering". */
export function useMachineState(): { text: string; dot: Dot; help: string } {
  const all = useMachines()
  if (!all) return { text: 'Ready', dot: 'ready', help: `Everything is running on this ${here.computer}.` }
  if (!all.machines.length) return { text: 'No AI yet', dot: 'attention', help: 'Download the built-in AI, or add a computer that runs one, in Settings › Machines.' }
  const m = all.machines.find((x) => x.id === all.active)
  if (!m) return { text: 'AI not answering', dot: 'trouble', help: "None of your AI machines answered. Check that they're on, or open Settings › Machines." }
  const skipped = all.machines.slice(0, all.machines.indexOf(m)).map((x) => x.name)
  return { text: `${m.name} · Ready`, dot: 'ready', help: skipped.length ? `Work goes to ${m.name} because ${list(skipped)} didn't answer.` : `Work goes to ${m.name}.` }
}

/** The foot of the sidebar. It says so when anything leaves home. */
export function HomePanel() {
  const work = useWork(), state = useMachineState(), all = useMachines()
  const outside = (all?.machines ?? []).filter((m) => m.where === 'outside')
  return <Panel nested className="home-panel" title={outside.length ? 'Some work leaves home' : 'Everything stays home'} note={outside.length ? `Frames go to ${list(outside.map((m) => m.name))}.` : undefined}>
    <div className="home-rows">
      <PressRow title={state.help} data-testid="machineIndicator" onClick={() => openSettings('machines')}>
        {all?.machines.length && all.active ? all.machines.map((m) => { const [words, dot] = stateOf(m, all.active); return <StatusRow key={m.id} name={m.name} state={words} dot={dot} /> })
          : <StatusRow name={state.text} state="" dot={state.dot} />}
      </PressRow>
      <Popover label="Background work" trigger={(p) => <PressRow {...p} title="Background work" data-testid="jobsIndicator">
        <span className="status-row">{work.at !== null ? <ProgressRing label="Background work" value={work.at} size={14} /> : <span className={`dot dot-${work.waiting ? 'working' : 'idle'}`} />}<span className="grow">{work.at !== null ? 'Working' : 'Background'}</span>{' '}<span className="quiet time">{work.text}</span></span>
      </PressRow>}><JobList /></Popover>
    </div>
  </Panel>
}

/** The same two inside a film, at the right end of the bar. */
export function WorkButtons() {
  const work = useWork(), state = useMachineState()
  const attention = state.dot !== 'ready'
  return <>
    <Popover label="Background work" trigger={(p) => <span className="badge-place">
      <IconButton {...p} size="sm" icon={work.waiting ? 'moon' : 'clock'} label={`Background work: ${work.text}`} data-testid="jobsIndicator" />{work.at !== null && <span className="badge"><ProgressRing label="Background work" value={work.at} size={16} /></span>}</span>}><JobList /></Popover>
    <span className="badge-place"><IconButton size="sm" icon="computer" label={state.text} title={state.help} data-testid="machineIndicator" onClick={() => openSettings('machines')} />{attention && <span className="badge"><span className={`dot dot-${state.dot}`} /></span>}</span>
  </>
}

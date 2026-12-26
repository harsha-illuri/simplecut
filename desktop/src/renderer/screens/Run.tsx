import { Button, Icon, Meter, Notice, Panel } from '../components'
import { errorText } from '../../shared/jobs'
import type { FootageEvent, Stage } from '../../shared/types'
import { useJob, useSummary } from '../app/api'
import { capital, duration, minutes, plural } from '../app/words'
import { analyze, Controls } from './Events'
import { Analysis } from './Home'

const LABELS: Record<string, string> = { ingest: 'Import', shots: 'Shots', audio: 'Sound', faces: 'Faces', describe: 'Describe', previews: 'Previews' }
const FOUND: Record<string, [string, string]> = { ingest: ['recordings', 'recordings'], shots: ['segments', 'segments'], audio: ['with_sound_tags', 'with sound tags'], describe: ['described', 'described'] }

function StageLine({ stage: s }: { stage: Stage }) {
  const [key, words] = FOUND[s.name] ?? [], n = key ? s.summary?.[key] : undefined
  const label = LABELS[s.name] ?? capital(s.name)
  return <div className="stage-line" data-testid={`stage-${s.name}`} data-state={s.state}>
    <span className="row nowrap"><span className={`stage-icon stage-${s.state}`}>{s.state === 'done' ? <Icon name="check" size={16} /> : s.state === 'failed' ? <Icon name="warning" size={16} /> : <span className={`dot dot-${s.state === 'running' ? 'working' : 'idle'}`} />}</span>
      <span className="type-control-label clip-text">{label}</span></span>
    {s.state === 'running' ? <><Meter label={label} value={s.total ? (s.done ?? 0) / s.total * 100 : 0} /><span className="note quiet time">{s.total ? `${s.done ?? 0} of ${s.total}` : 'starting'}</span></>
      : <span className="note quiet">{[words ? typeof n === 'number' ? `${n} ${words}` : '—' : s.state, s.started && s.finished ? `${Math.max(1, Math.floor((s.finished - s.started) / 60))} min` : null].filter(Boolean).join(' · ')}</span>}
  </div>
}

/** One event's analysis: stages with progress, then what was found. */
export function RunPanel({ event: e }: { event: FootageEvent }) {
  const job = useJob(e.job), s = useSummary(e.id)
  const took = job?.state === 'done' && job.started && job.finished ? `Took ${duration(job.finished - job.started)} · ${new Date(job.finished * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}` : null
  return <Panel>
    <div className="row"><div><h2 className="type-panel-title">{e.name}</h2>{took && <p className="note quiet">{took}</p>}</div>
      <span data-testid="analysisState" data-analysis={e.analysis}><Analysis event={e} /></span><span className="grow" /><Controls event={e} />
      {(e.analysis === 'not_analysed' || e.analysis === 'ready') && <Button size={e.analysis === 'ready' ? 'sm' : 'md'} variant={e.analysis === 'ready' ? 'neutral' : 'primary'} data-testid="startNow" onClick={() => analyze(e, 'now')}>{e.analysis === 'ready' ? 'Run again' : 'Start now'}</Button>}
      {e.analysis === 'not_analysed' && <Button icon="moon" data-testid="startTonight" onClick={() => analyze(e, 'tonight')}>Tonight</Button>}</div>
    {job && job.state !== 'queued' && (job.state !== 'done' || e.analysis !== 'ready') && <div className="stage-lines">{job.stages.map((st) => <StageLine key={st.name} stage={st} />)}</div>}
    {s.described !== undefined && <p className="muted" data-testid="analysisSummary" title={`${s.unusable ?? 0} unusable · ${s.described} described`}>{plural(s.strong ?? 0, 'strong moment')} in {plural(s.segments ?? 0, 'segment')} · {minutes(s.minutes ?? 0)} of footage</p>}
    {job?.state === 'failed' && <Notice kind="error">Analysis stopped. {errorText(job)}</Notice>}
  </Panel>
}

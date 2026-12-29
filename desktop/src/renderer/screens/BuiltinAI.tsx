import { Button, IconButton, menuButton, Notice, Panel, ProgressBar, SettingRow, Status, Tag } from '../components'
import { fraction, isPainter } from '../../shared/jobs'
import type { BuiltinAI, BuiltinModel, Job } from '../../shared/types'
import { act, cancel, pause, refreshSlow, resume, useData, useJobs, useSettings } from '../app/api'
import { confirm } from '../app/state'
import { bytes, capital, here } from '../app/words'

/** The AI that comes with SimpleCut: choose a model for this computer, download it, and it goes to work. */

export const useBuiltin = (): BuiltinAI | undefined => useData<BuiltinAI>('models')
export const useBuiltinJob = (): Job | undefined => useJobs().find((j) => j.kind === 'runtime' || j.kind === 'download' && !isPainter(j))
export const usePainterJob = (): Job | undefined => useJobs().find((j) => j.kind === 'download' && isPainter(j))
/** Get what every film needs, and with it a model that watches footage, or what paints titles (then for `film`). */
export const download = async (what: { vision?: string | null; painter?: boolean; film?: string }) => { if (await act('POST', 'models/download', what)) await refreshSlow('machines') }

export const needs = here.mac ? 'needs a Mac with Apple silicon' : `can't run on this ${here.computer}`
const gigabytes = (memory: number) => `${Math.round(memory / 2 ** 30)} GB`

export function BuiltinPanel() {
  const ai = useBuiltin(), job = useBuiltinJob(), painting = usePainterJob(), allowed = useSettings()?.allow_downloads !== false
  if (!ai) return null
  const missing = ai.helpers.filter((h) => !h.downloaded), all = ai.helpers.reduce((n, h) => n + h.bytes, 0)
  const busy = !!job || !allowed, memory = ai.graphics ? 'graphics memory' : 'memory'
  const removePainter = async () => { if (await confirm({ title: 'Delete the picture AI?', action: 'Delete', danger: true, note: `Frees ${bytes(ai.painter.bytes)}. Titles it painted stay.` })) await act('DELETE', 'models/painter') }
  const remove = async (m: BuiltinModel) => {
    if (!await confirm({ title: `Delete ${m.name}?`, action: 'Delete', danger: true, note: `Frees ${bytes(m.bytes)}.${m.id === ai.using ? ' The built-in AI stops until you download a model again.' : ''} Your footage and films aren't touched.` })) return
    if (await act('DELETE', `models/${m.id}`)) await refreshSlow('machines')
  }
  return <section className="stack" style={{ gap: 'var(--space-2)' }} data-testid="builtin"><h2 className="type-control-label group-title">Built-in AI</h2>
    <Panel className="settings-panel">
      <p className="note muted">Runs on this {here.computer}, so you don't need another computer or an account. With it, your footage never leaves this {here.computer}.</p>
      {!ai.supported && <Notice>The built-in AI {needs}. Add another computer above instead.</Notice>}
      {ai.supported && !ai.suggested && <Notice>This {here.computer} has {gigabytes(ai.memory)} of {memory}, too little for these models. Add another computer above instead.</Notice>}
      {!allowed && <Notice kind="warning">Downloads are turned off in Privacy.</Notice>}
      {ai.vision.map((m) => { const using = m.id === ai.using
        return <SettingRow key={m.id} icon="describe" title={m.name} value={m.fits ? `${m.note} · ${bytes(m.bytes)}` : `Needs ${gigabytes(m.memory)} of ${memory}`} data-testid={`model-${m.id}`}>
          {m.id === ai.suggested && !m.downloaded && <Tag tone="selected">Suggested for this {here.computer}</Tag>}
          {using && m.downloaded ? <Status dot="ready">In use</Status>
            : m.downloaded ? <Button size="sm" disabled={busy} onClick={() => download({ vision: m.id })}>Use</Button>
              : m.fits && <Button size="sm" icon="import" disabled={busy} data-testid={`download-${m.id}`} onClick={() => download({ vision: m.id })}>Download</Button>}
          {m.downloaded && <IconButton size="sm" variant="ghost" icon="more" label={`More for ${m.name}`} {...menuButton(m.name, [{ label: 'Delete…', danger: true, disabled: busy, onSelect: () => remove(m) }])} />}
        </SettingRow> })}
      <SettingRow icon="person" title="Faces, sounds, speech and beats" value={`Needed with any AI · ${bytes(all)}`} data-testid="helpers">
        {missing.length ? <Button size="sm" icon="import" disabled={busy} data-testid="downloadHelpers" onClick={() => download({})}>Download</Button> : <Status dot="ready">Downloaded</Status>}</SettingRow>
      {ai.painter.supported && <SettingRow icon="title" title="Title pictures" value={ai.painter.fits ? `Optional · Paints titles from what’s in your film · ${bytes(ai.painter.bytes)}` : `Needs ${gigabytes(16 * 2 ** 30 / (ai.graphics ? 2 : 1))} of ${memory}`} data-testid="painter">
        {ai.painter.downloaded ? <><Status dot="ready">Downloaded</Status><IconButton size="sm" variant="ghost" icon="more" label="More for title pictures" {...menuButton('Title pictures', [{ label: 'Delete…', danger: true, disabled: busy, onSelect: () => void removePainter() }])} /></>
          : ai.painter.fits && !painting && <Button size="sm" icon="import" disabled={!allowed} data-testid="download-painter" onClick={() => download({ painter: true })}>Download</Button>}</SettingRow>}
      {painting && <Downloading job={painting} />}
      {job ? <Downloading job={job} /> : <Problem ai={ai} />}
      {ai.runtime.release && <p className="note quiet">Runs on llama.cpp {ai.runtime.release}. SimpleCut looks for a newer version once a day, and keeps this one if the new one doesn't pass its test.</p>}
    </Panel></section>
}

/** Why the last download stopped, when it did. */
export function Problem({ ai }: { ai: BuiltinAI }) {
  if (!ai.problem) return null
  return <Notice kind="error" data-testid="modelProblem" actions={ai.failed_job !== null && <Button size="sm" onClick={() => act('POST', `jobs/${ai.failed_job}/resume`)}>Try again</Button>}>{capital(ai.problem)}{/[.!?]$/.test(ai.problem) ? '' : '.'}</Notice>
}

/** How a download is going, with its buttons. */
export function Downloading({ job }: { job: Job }) {
  const at = job.stages[0], here_ = (at?.done ?? 0) * 1e6, all = (at?.total ?? 0) * 1e6
  const words = job.kind === 'runtime' ? job.state === 'running' ? 'Getting the AI ready…' : 'The AI is ready to be set up' : !all ? job.state === 'queued' ? isPainter(job) ? 'The picture AI comes next' : 'Waiting…' : 'Starting…' : `${job.state === 'paused' ? 'Paused at' : job.state === 'queued' ? 'Next:' : isPainter(job) ? 'Downloading the picture AI:' : 'Downloading'} ${bytes(here_)} of ${bytes(all)}`
  return <div className="setting" data-testid="modelProgress"><div className="grow"><ProgressBar label={words} value={job.kind === 'runtime' ? 100 * fraction(job) : all ? 100 * here_ / all : 0} /></div>
    {job.kind === 'download' && job.state === 'running' && <Button size="sm" data-testid="pauseDownload" onClick={() => pause(job)}>Pause</Button>}
    {job.state === 'paused' && <Button size="sm" data-testid="resumeDownload" onClick={() => resume(job)}>Resume</Button>}
    <Button size="sm" onClick={() => cancel(job)}>Cancel</Button></div>
}

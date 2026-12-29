import { useEffect, useState } from 'react'
import { Button, Icon, IconButton, MediaRow, More, Notice, Panel, Picture, ProgressBar, SegmentedControl, Select } from '../components'
import { errorText, fraction, isActive } from '../../shared/jobs'
import type { ExportChoice, ExportInfo, Marker, Project, Story } from '../../shared/types'
import { act, cancel, frame, useData, useProjectJob, useSettings, useTracks } from '../app/api'
import { useSegments } from '../app/library'
import { go, openSettings } from '../app/state'
import { capital, here, list, markerSubject, musicCredits, plural, timecode } from '../app/words'
import { useMustHaves } from './Analyze'
import { useFilmMusic, usePlan, useTimeline } from './Project'

/** The film is done: its poster, one button that saves it, and what to do with it after. */
export function DeliverPage({ project: p }: { project: Project }) {
  const plan = usePlan(p), timeline = useTimeline(p), music = useFilmMusic(p), tracks = useTracks(), job = useProjectJob(p, 'render'), settings = useSettings()
  const story = useData<Story | null>(`projects/${p.id}/story`), missing = (useData<Marker[]>(`projects/${p.id}/markers`) ?? []).filter((m) => m.state === 'missing')
  const must = useMustHaves(story, plan, useSegments(p.events)), ready = !!music && (music.ready || !music.analysing), busy = isActive(job)
  const last = job?.state === 'done' ? job.stages.at(-1)?.summary : undefined, { saved, rendered, home } = useSaved(p, last?.saved as string | undefined)
  const want = settings?.export ?? DEFAULT, info = useData<ExportInfo>(`projects/${p.id}/export`), seconds = timeline?.runtime_s ?? plan?.meta.runtime_s ?? 0
  const mbps = want.bitrate ?? info?.mbps?.[want.format][want.resolution], size = mbps && seconds ? fileSize((mbps + info!.audio_mbps) * 125_000 * seconds) : null
  const short = (path: string) => home && path.startsWith(home) ? `~${path.slice(home.length)}` : path
  const startOf = (shot?: string) => timeline?.clips.find((c) => c.shot === shot)?.start
  const clips = plan?.chapters.reduce((n, c) => n + c.slots.length, 0) ?? 0, file = saved ?? rendered, found = must.filter((m) => m.found).length
  const songs = [...new Set(music?.pieces.map((x) => x.track))].flatMap((id) => tracks.find((t) => t.id === id)?.title ?? []), credits = musicCredits(music, tracks)
  return <main className="beside film-page deliver">
    <div className="grow scroll stack">
      <div className="pic poster"><Picture src={frame(p.poster?.proxy, p.poster?.at, 1600)} /><span className="scrim scrim-top" /><h1 className="type-film-title">{p.title}</h1>
        {p.has_render && file && <div className="poster-play"><IconButton size="lg" variant="solid" icon="play" label="Play the film" onClick={() => window.desktop.play(file)} /></div>}</div>
      {!!must.length && <Panel title={found === must.length ? `${found === 1 ? 'Your must-have' : `All ${found} must-haves`} made it in` : `${found} of ${must.length} must-haves are in`}>
        <div className="must-haves">{must.map((m, i) => { const at = startOf(plan?.must_include_coverage?.find((c) => c.item === i + 1)?.shot)
          return <MediaRow key={m.name} image={m.image} pending={!m.found}><div className="two-lines">{capital(m.name)}</div><div className="note quiet time">{at !== undefined ? `at ${timecode(at)}` : m.found ? 'in the film' : 'not in the film'}</div></MediaRow> })}</div></Panel>}
    </div>
    <aside className="side"><Panel className="grow deliver-panel">
      <div className="side-scroll stack"><h2 className="type-panel-title">{p.has_render ? 'Your film is ready' : 'Save the film'}</h2>
        <p className="muted">{plan ? `${timecode(timeline?.runtime_s ?? plan.meta.runtime_s)} · ${plural(plan.chapters.length, 'chapter')} · ${plural(clips, 'clip')}` : 'No cut yet'}</p>
        {!!songs.length && <p className="row nowrap muted"><Icon name="music" /><span className="grow">{list(songs)}</span></p>}
        {!p.has_plan ? <Notice kind="warning" actions={<Button size="sm" onClick={() => go({ page: 'story' })}>Story</Button>}>Make the cut on the Story page first.</Notice>
          : music && !music.ready && <Notice data-testid="noMusic" actions={<Button size="sm" onClick={() => go({ page: 'audio' })}>Add music</Button>}>{music.analysing ? 'Reading your new music. You can export when that’s done.' : 'This film has no music, only its own sound.'}</Notice>}
        {!!missing.length && <Notice kind="warning" actions={<Button size="sm" onClick={() => go({ page: 'cut', clip: false })}>Cut</Button>}>{missing.length === 1 ? `${markerSubject(missing[0]!)} isn't in the cut. Add it or skip it on the Cut page first.` : `${missing.length} of your marked moments aren't in the cut. Add or skip them on the Cut page first.`}</Notice>}
        {job?.state === 'failed' && <Notice kind="error">The export stopped: {errorText(job) || 'unknown reason'}.</Notice>}
        {p.has_render && file && !busy && <Panel nested icon="check" title={saved ? 'Saved' : 'Finished'} data-testid="exportDone"><p className="soft path" data-testid="savedTo">{saved ? `Saved to ${short(saved)}` : 'Finished · in the library'}</p>
          {!!last?.bytes && <p className="note quiet" data-testid="exportedAs">{sizeName(last.resolution as string)} · {fileSize(last.bytes as number)}{last.from_previews ? ` · ${plural(last.from_previews as number, 'clip')} from previews` : ''}</p>}
          <Button size="sm" wide icon="play" onClick={() => window.desktop.play(file)}>Play</Button><Button size="sm" wide icon="export" data-testid="saveCopy" onClick={() => window.desktop.saveCopy(p.id, p.title)}>Save a copy…</Button>
          <Button size="sm" wide icon="folder" onClick={() => window.desktop.show(file)}>Show in {here.files}</Button></Panel>}
        {plan && !busy && <Quality want={want} info={info} />}
        {!!credits.length && <section title="CC BY licenses ask you to credit the artist where you share the film, for example in its description."><h3 className="type-control-label">Music credits</h3>{credits.map((c) => <p key={c} className="note muted selectable">{c}</p>)}</section>}
      </div>
      <span className="grow" />
      <div className="stack" style={{ gap: 'var(--space-2)' }}><p className="type-control-label">Saves to</p><div className="row nowrap"><Icon name="folder" /><span className="grow clip-text muted" title={settings?.export_folder}>{settings ? short(settings.export_folder) : '…'}</span><Button size="sm" onClick={() => openSettings('library')}>Change</Button></div></div>
      {busy && job ? <div className="row nowrap"><div className="grow"><ProgressBar label={job.state === 'running' ? 'Exporting…' : job.state === 'paused' ? 'Paused' : 'Waiting to export'} value={fraction(job) * 100} /></div><Button size="sm" data-testid="cancelExport" onClick={() => cancel(job)}>Cancel</Button></div>
        : <Button variant="primary" size="lg" wide icon="export" disabled={!ready || !p.has_plan || !!missing.length} title="Runs in the background; keep editing while it exports." data-testid="export" onClick={() => act('POST', `projects/${p.id}/render`, want)}>{p.has_render ? 'Export again' : 'Export the film'}</Button>}
      <p className="note quiet center">{size ? `About ${size}. ` : ''}Made on this {here.computer}. Nothing is uploaded.</p>
    </Panel></aside>
  </main>
}

const DEFAULT: ExportChoice = { resolution: '1080p', format: 'h264', bitrate: null }
const HEIGHTS = { '720p': 720, '1080p': 1080, '1440p': 1440, '4k': 2160 } as const
const RATES = [4, 6, 8, 12, 16, 24, 35, 50, 80, 120]
const sizeName = (r: string) => r === '4k' ? '4K' : r
const fileSize = (bytes: number) => bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(bytes / 1e6))} MB`

/** How sharp the film is, kept for the next one. Format and bit rate are for people who know they want them. */
function Quality({ want, info }: { want: ExportChoice; info?: ExportInfo }) {
  const set = (to: Partial<ExportChoice>) => act('PATCH', 'settings', { export: to }), auto = info?.mbps?.[want.format][want.resolution]
  const best = info?.height, sharpest = best && (Object.keys(HEIGHTS) as ExportChoice['resolution'][]).findLast((r) => HEIGHTS[r] <= best * 1.05)
  const rates = [...new Set([...RATES, ...(want.bitrate ? [want.bitrate] : [])])].sort((a, b) => a - b)
  return <div className="stack" style={{ gap: 'var(--space-2)' }}><p className="type-control-label">Resolution</p>
    <SegmentedControl label="Resolution" value={want.resolution} options={Object.keys(HEIGHTS).map((r) => ({ value: r as ExportChoice['resolution'], label: sizeName(r) }))} onChange={(resolution) => set({ resolution })} data-testid="resolution" />
    {best && HEIGHTS[want.resolution] > best * 1.05 ? <p className="note quiet">Most of this footage is {sharpest ? sizeName(sharpest) : `${best}p`}, so {sizeName(want.resolution)} won't look sharper.</p> : null}
    {!!info?.missing && want.resolution !== '720p' && <Notice kind="warning">{info.missing === 1 ? "1 clip's original video isn't" : `The original videos of ${info.missing} clips aren't`} there, so {info.missing === 1 ? 'it' : 'they'} will look softer. Connect the drive with your footage first, if you can.</Notice>}
    <More label="Advanced"><div className="stack export-advanced">
      <div className="row nowrap"><span className="grow">Format</span><SegmentedControl label="Format" value={want.format} options={[{ value: 'h264', label: 'H.264' }, { value: 'hevc', label: 'HEVC' }]} onChange={(format) => set({ format })} data-testid="exportFormat" /></div>
      <p className="note quiet">{want.format === 'h264' ? 'H.264 plays everywhere.' : 'HEVC makes a smaller file. Older TVs and computers may not play it.'}</p>
      <div className="row nowrap"><span className="grow">Bit rate</span><Select label="Bit rate" value={String(want.bitrate ?? 'auto')} options={[{ value: 'auto', label: auto ? `Automatic (${auto} Mbps)` : 'Automatic' }, ...rates.map((r) => ({ value: String(r), label: `${r} Mbps` }))]} onChange={(v) => set({ bitrate: v === 'auto' ? null : Number(v) })} data-testid="bitrate" /></div>
    </div></More>
  </div>
}

/** Where the last export is, if it's still there, and the library's own copy of it. */
function useSaved(p: Project, saved?: string) {
  const [found, setFound] = useState<{ saved: string | null; rendered: string; home: string }>()
  useEffect(() => {
    let old = false
    void window.desktop.config().then(async (c) => {
      const rendered = [c.library, 'projects', p.id, 'render', 'plan.mp4'].join(c.library.includes('\\') ? '\\' : '/')
      const gone = saved ? await window.desktop.missing([saved]) : []
      if (!old) setFound({ saved: saved && !gone.length ? saved : null, rendered, home: c.home })
    })
    return () => { old = true }
  }, [p.id, p.has_render, saved])
  return { saved: found?.saved ?? null, rendered: found?.rendered ?? null, home: found?.home ?? null }
}

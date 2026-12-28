import { useEffect, useRef, useState } from 'react'
import { Button, type MenuEntry, Notice, Panel, Picture, ProgressRing, Select, Sheet } from '../components'
import type { CameraRow, EventLuts, FootageEvent, Lut, Recording, Take } from '../../shared/types'
import { act, ask, frame, refreshSlow, say, useApi, useData, useEvents } from '../app/api'
import { plural } from '../app/words'
import { analyze } from './Events'

/** Camera LUTs: what turns a flat log picture into normal color, chosen once for each camera of an event. */

export type LutChoice = Record<string, string | null>
export const useLuts = (): Lut[] => useData<Lut[]>('luts') ?? []
const LUT_FILE = /\.(cube|3dl)$/i

/** Put LUT files in the library; what they became there. */
async function addLuts(paths: string[]): Promise<Lut[]> {
  const files = paths.filter((p) => LUT_FILE.test(p))
  return files.length ? (await act<Lut[]>('POST', 'luts', { paths: files }))?.data ?? [] : []
}

const ADD = 'add'
/** Each camera with a frame as it was filmed and the same frame through its LUT. */
export function CameraLuts({ rows, chosen, onChoose }: { rows: CameraRow[]; chosen: LutChoice; onChoose: (camera: string, lut: string | null) => void }) {
  const luts = useLuts()
  const pick = async (camera: string, v: string) => {
    if (v !== ADD) { onChoose(camera, v || null); return }
    const [lut] = await addLuts(await window.desktop.chooseLuts())
    if (lut) onChoose(camera, lut.id)
  }
  return <div className="luts">{rows.map((r) => { const lut = chosen[r.camera] ?? null
    return <div key={r.camera} className="lut-row" data-testid={`lutRow-${r.camera}`}><div className="lut-pair"><span className="pic" title="As it was filmed"><Picture src={frame(r.sample.path, r.sample.at, 256)} /></span><span className={lut ? 'pic' : 'pic lut-none'} title={lut ? 'With the LUT' : undefined}>{lut && <Picture src={frame(r.sample.path, r.sample.at, 256, { lut })} />}</span></div>
      <div className="grow"><div className="clip-text">{r.camera}</div><div className={`note ${r.log && !lut ? 'accent-text' : 'quiet'}`}>{r.log ? `${r.log === r.videos ? plural(r.videos, 'video') : `${r.log} of ${plural(r.videos, 'video')}`} in flat log color` : `${plural(r.videos, 'video')}, normal color`}</div></div>
      <Select label={`LUT for ${r.camera}`} value={lut ?? ''} data-testid={`lut-${r.camera}`} onChange={(v) => void pick(r.camera, v)} options={[{ value: '', label: 'No LUT' }, ...luts.map((l) => ({ value: l.id, label: l.name })), { value: ADD, label: 'Add a LUT file…' }]} /></div> })}</div>
}

/** For videos about to become an event. Looks which cameras they're from; a dropped .cube file goes to the camera that
 * needs one. */
export function useNewLuts(paths: string[]) {
  const [rows, setRows] = useState<CameraRow[] | null>(null), [chosen, setChosen] = useState<LutChoice>({}), key = paths.join('\n'), asked = useRef(0)
  useEffect(() => {
    if (!paths.length) { setRows(null); return }
    const mine = ++asked.current, wait = setTimeout(() => ask<CameraRow[]>('POST', 'luts/cameras', { paths }).then((r) => { if (asked.current === mine) setRows(r) }, () => {}), 400)
    return () => clearTimeout(wait)
  }, [key])  // eslint-disable-line
  const choose = (camera: string, lut: string | null) => setChosen((now) => ({ ...now, [camera]: lut }))
  const drop = async (files: string[]): Promise<string[]> => {
    const luts = files.some((f) => LUT_FILE.test(f)) ? await addLuts(files) : []
    const flat = (rows ?? []).filter((r) => r.log && !chosen[r.camera])
    if (luts.length === 1 && flat.length === 1) choose(flat[0]!.camera, luts[0]!.id)
    else if (luts.length) say(`${plural(luts.length, 'LUT')} added. Choose which camera uses ${luts.length === 1 ? 'it' : 'which'}.`)
    return files.filter((f) => !LUT_FILE.test(f))
  }
  return { rows, chosen, choose, drop }
}

export function NewLuts({ luts: { rows, chosen, choose } }: { luts: ReturnType<typeof useNewLuts> }) {
  const [all, setAll] = useState(false), flat = (rows ?? []).filter((r) => r.log), shown = all ? rows ?? [] : (rows ?? []).filter((r) => r.log || chosen[r.camera])
  if (!rows?.length) return null
  if (!shown.length) return <Button variant="ghost" flush icon="contrast" title="For cameras set to record flat, “log” color" data-testid="showLuts" style={{ alignSelf: 'flex-start' }} onClick={() => setAll(true)}>Filmed in log? Add your camera's LUT</Button>
  return <div ref={(el) => { if (all) el?.scrollIntoView({ block: 'nearest' }) }}><Panel nested icon="contrast" title="Camera LUTs" note={flat.length ? "Some of these look washed out: the camera recorded flat log color. With its LUT, the AI and your films see real color." : 'The LUT is applied before the analysis, so the AI and your films see its color.'} data-testid="newLuts">
    <CameraLuts rows={shown} chosen={chosen} onChoose={choose} /></Panel></div>
}

// MARK: an event that exists

export const useEventLuts = (event: FootageEvent | undefined): EventLuts | undefined => useApi<EventLuts>(event?.sources ? `events/${event.id}/luts` : null, { slow: true, quiet: true }).data
const choose = async (event: FootageEvent, body: { cameras?: LutChoice; files?: LutChoice }) => { if (await act('PUT', `events/${event.id}/luts`, body)) await refreshSlow(`events/${event.id}/luts`) }

export function EventLutsSheet({ event, luts, onClose }: { event: FootageEvent; luts?: EventLuts; onClose: () => void }) {
  return <Sheet open title="Camera LUTs" width={760} onClose={onClose} note="A LUT turns a camera's flat log picture into normal color, before the AI looks at it." actions={<Button variant="primary" data-testid="lutsDone" onClick={onClose}>Done</Button>}>
    <StaleLuts event={event} luts={luts} />
    {!luts ? <ProgressRing label="Looking at the videos" value={30} size={28} /> : <CameraLuts rows={luts.cameras} chosen={Object.fromEntries(luts.cameras.map((r) => [r.camera, r.lut ?? null]))} onChoose={(camera, lut) => void choose(event, { cameras: { [camera]: lut } })} />}</Sheet>
}

/** The analysis still has the color from before a LUT was changed. */
function StaleLuts({ event: e, luts }: { event: FootageEvent; luts?: EventLuts }) {
  if (!luts?.stale || ['analysing', 'queued', 'scheduled', 'paused'].includes(e.analysis)) return null
  return <Notice kind="warning" data-testid="staleLuts" actions={<Button size="sm" data-testid="applyLuts" onClick={() => analyze(e, 'now')}>Analyze again</Button>}>The LUT changed for {plural(luts.stale, 'video')}. Analyze again to use it; the others stay as they are.</Notice>
}

/** Beside a clip's or a recording's color: the LUT its camera has, and the way to change it. */
export function CameraLut({ event: id, camera }: { event: string; camera: string | null }) {
  const event = useEvents().find((e) => e.id === id), luts = useEventLuts(event), all = useLuts(), [choosing, setChoosing] = useState(false)
  if (!event?.sources) return null
  const row = luts?.cameras.find((r) => r.camera === camera), name = all.find((l) => l.id === row?.lut)?.name
  return <div className="stack" style={{ gap: 'var(--space-2)' }}><div className="row nowrap"><span className="grow lut-now"><span className="type-control-label">Camera LUT</span><span className="note quiet clip-text" data-testid="cameraLut">{name ?? (row?.log ? 'None. This camera filmed in flat log color' : 'None')}</span></span>
    <Button size="sm" title={`For everything filmed with ${camera ?? 'this camera'} in ${event.name}`} data-testid="changeLut" onClick={() => setChoosing(true)}>{name ? 'Change…' : 'Add a LUT…'}</Button></div>
    {choosing && <EventLutsSheet event={event} luts={luts} onClose={() => setChoosing(false)} />}</div>
}

/** The same, for a clip of a film: finds its recording's camera first. */
export function TakeLut({ project, take }: { project: string; take: string }) {
  const its = useData<Take[]>(`projects/${project}/takes`)?.find((t) => t.id === take), recordings = useData<Recording[]>(its?.event ? `events/${its.event}/recordings` : null)
  const rec = recordings?.find((r) => r.id === (its?.event_take ?? take))
  return its?.event && rec ? <CameraLut event={its.event} camera={rec.camera} /> : null
}

/** What there is to do about LUTs, if anything. */
export function LutNotices({ event: e, luts, onOpen }: { event: FootageEvent; luts?: EventLuts; onOpen: () => void }) {
  const flat = luts?.cameras.filter((r) => r.log && !r.lut && !r.chosen) ?? [], n = flat.reduce((sum, r) => sum + r.log, 0)
  return <>
    {!!flat.length && <Notice kind="warning" data-testid="logNotice" actions={<><Button size="sm" data-testid="chooseLut" onClick={onOpen}>Choose a LUT…</Button><Button size="sm" variant="ghost" onClick={() => choose(e, { cameras: Object.fromEntries(flat.map((r) => [r.camera, null])) })}>Leave as filmed</Button></>}>{plural(n, 'video')} from {flat.map((r) => r.camera).join(' and ')} {n === 1 ? 'is' : 'are'} in flat log color and will look washed out</Notice>}
    <StaleLuts event={e} luts={luts} /></>
}

/** For one video's menu: another LUT than its camera's. */
export function lutItems(event: FootageEvent, luts: EventLuts | undefined, all: Lut[], paths: string[]): MenuEntry[] {
  if (!all.length || !luts || !paths.length) return []
  const own = paths[0]! in luts.videos ? luts.videos[paths[0]!] ?? null : '', set = (lut: string | null) => () => void choose(event, { files: Object.fromEntries(paths.map((p) => [p, lut])) })
  return [null, { heading: 'LUT for this video' }, { label: "Its camera's", checked: own === '', onSelect: set('') }, { label: 'None', checked: own === null, onSelect: set(null) }, ...all.map((l) => ({ label: l.name, checked: own === l.id, onSelect: set(l.id) }))]
}

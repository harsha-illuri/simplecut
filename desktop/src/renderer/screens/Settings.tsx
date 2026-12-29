import { type ReactNode, useEffect, useState } from 'react'
import { Button, Checkbox, Icon, IconButton, menuButton, More, NavItem, Notice, OptionRows, Panel, SegmentedControl, Select, SettingRow, ShareBar, ShareKey, Sheet, Slider, Status, Stepper, Tag, TextField, type Dot } from '../components'
import type { IconName } from '../design/icons'
import type { Appearance } from '../../main/appearance'
import type { AppSettings, LocalApp, Machine, MachineCheck, MachineList, MachineTest, MusicFolder, OnlineStatus, Privacy, SettingsPane, Storage } from '../../shared/types'
import { act, ask, engine, queries, refresh, refreshSlow, say, useData, useLocalApps, useMachines, usePeople, useSettings } from '../app/api'
import { confirm } from '../app/state'
import { updates } from '../app/Updates'
import { BuiltinPanel, useBuiltin } from './BuiltinAI'
import { baseName, bytes, here, list, plural } from '../app/words'

const PANES: { id: SettingsPane; title: string; icon: IconName; note: string; group?: boolean }[] = [
  { id: 'machines', title: 'Machines', icon: 'computer', note: 'The computers that run the AI. Work goes to the first one that answers.' },
  { id: 'library', title: 'Library', icon: 'drive', note: 'Where SimpleCut keeps its work, where films go, and the space it uses.' },
  { id: 'overnight', title: 'Overnight', icon: 'moon', note: "Long jobs can wait until you're asleep." },
  { id: 'privacy', title: 'Privacy', icon: 'shield', note: `What leaves this ${here.computer}, and where it goes.` },
  { id: 'people', title: 'People', icon: 'person', note: 'Name someone once and SimpleCut finds them in every event.', group: true },
  { id: 'films', title: 'New films', icon: 'film', note: 'Where every new film starts. Each film can still change these on its own pages.' },
  { id: 'music', title: 'Music', icon: 'music', note: `Songs SimpleCut can suggest. They're read on this ${here.computer} and never uploaded.` },
  { id: 'advanced', title: 'General', icon: 'gear', note: 'How SimpleCut looks, and a few things most people never need to change.', group: true },
]

type Deep<T> = { [K in keyof T]?: T[K] extends object | null ? Deep<T[K]> | null : T[K] | null }
/** Changes apply at once; the engine checks each one and says in plain words when it can't. */
const change = (to: Deep<AppSettings>) => act('PATCH', 'settings', to)

type Desk = Awaited<ReturnType<typeof window.desktop.config>>
/** What this computer keeps for itself: the library, the engine's folder and port. */
function useDesk(): Desk | undefined {
  const [desk, set] = useState<Desk>(), state = engine.use()
  useEffect(() => { void window.desktop.config().then(set) }, [state])
  return desk
}
const useShort = () => { const home = useDesk()?.home; return (path: string) => home && path.startsWith(home) ? `~${path.slice(home.length)}` : path }

export function SettingsView({ start }: { start?: SettingsPane }) {
  const [pane, setPane] = useState<SettingsPane>(start ?? (localStorage.getItem('settingsPane') as SettingsPane | null) ?? 'machines')
  const state = engine.use(), settings = useSettings(), outside = (useMachines()?.machines ?? []).some((m) => m.where === 'outside'), at = PANES.find((p) => p.id === pane) ?? PANES[0]!
  useEffect(() => { localStorage.setItem('settingsPane', pane) }, [pane])
  const body = (s: AppSettings): ReactNode => { switch (at.id) {
    case 'machines': return <Machines />
    case 'library': return <Library s={s} />
    case 'overnight': return <Overnight s={s} />
    case 'privacy': return <PrivacyPane s={s} />
    case 'people': return <People s={s} />
    case 'films': return <Films s={s} go={setPane} />
    case 'music': return <Music s={s} />
    case 'advanced': return <Advanced s={s} />
  } }
  return <div className="settings dense">
    <nav className="settings-nav" aria-label="Settings">{PANES.map((p) => <div key={p.id} className={p.group ? 'settings-group' : undefined}><NavItem icon={p.icon} current={p.id === at.id} data-testid={`settings-${p.id}`} onClick={() => setPane(p.id)}>{p.title}{p.id === 'privacy' && outside && <> <span className="dot dot-attention" title="A machine is outside your home network" /></>}</NavItem></div>)}</nav>
    <main className="settings-pane scroll"><h1 className="type-panel-title" title={at.note}>{at.title}</h1>
      {state.phase !== 'connected' ? <><Notice kind="warning">Part of SimpleCut isn't running, so settings can't be shown. Restarting it usually helps.</Notice><Engine /><Group title="If that doesn't help"><AppFiles /></Group></> : settings && body(settings)}</main>
  </div>
}

function Group({ title, children }: { title?: string; children: ReactNode }) {
  return <section className="stack" style={{ gap: 'var(--space-2)' }}>{title && <h2 className="type-control-label group-title">{title}</h2>}<Panel className="settings-panel">{children}</Panel></section>
}
/** On or off at the right of its row. */
function Switch({ title, detail, on, set, disabled, id }: { title: string; detail?: string; on: boolean; set: (on: boolean) => void; disabled?: boolean; id?: string }) {
  return <SettingRow title={title} detail={detail}><Checkbox label={title} hideLabel checked={on} disabled={disabled} data-testid={id} onChange={set} /></SettingRow>
}

// MARK: Machines

const address = (m: Machine) => m.url.replace(/^https?:\/\//, '')
const machineIcon = (m: Machine): IconName => m.where === 'outside' ? 'globe' : m.where === 'this_mac' ? 'laptop' : 'computer'
const STATES: Record<string, [string, Dot]> = { connected: ['Connected', 'ready'], standby: ['Standby', 'idle'], model_missing: ['Model missing', 'attention'], unreachable: ['Unreachable', 'trouble'] }
const machines = async () => { try { queries.setQueryData(['slow', 'machines'], await ask<MachineList>('GET', 'machines?fresh=true')) } catch { /* the row says so */ } await refresh((p) => /^(settings|privacy)/.test(p)) }

function Machines() {
  const builtin = useBuiltin(), all = useMachines()?.machines ?? [], [sheet, setSheet] = useState<Machine | 'new' | null>(null), [tests, setTests] = useState<Record<string, MachineTest | 'testing' | undefined>>({}), [dragged, setDragged] = useState<string | null>(null)
  useEffect(() => { const t = setInterval(() => void refreshSlow('machines'), 20_000); return () => clearInterval(t) }, [])
  const apps = (useLocalApps() ?? []).filter((a) => a.state === 'ready' && !a.added), [adding, setAdding] = useState<string | null>(null)
  const add = async (a: LocalApp) => { setAdding(a.id); if (await act('POST', `apps/${a.id}`)) { await machines(); await refresh((p) => p === 'apps') } setAdding(null) }
  const move = async (id: string, to: number) => {
    const ids = all.map((m) => m.id).filter((x) => x !== id)
    ids.splice(Math.max(0, to), 0, id)
    if (await act('PUT', 'machines/order', { ids })) await machines()
  }
  const test = async (m: Machine) => {
    setTests((t) => ({ ...t, [m.id]: 'testing' }))
    const r = await ask<MachineTest>('POST', `machines/${m.id}/test`).catch((e: Error) => { say(e.message); return undefined })
    setTests((t) => ({ ...t, [m.id]: r }))
    await machines()
  }
  const remove = async (m: Machine) => {
    if (!await confirm({ title: `Remove ${m.name}?`, action: 'Remove', danger: true, note: m.id === 'builtin' ? 'SimpleCut stops using it. Its model stays downloaded until you delete it.' : `SimpleCut stops sending work to it. Its API key, if any, is removed from this ${here.computer}.` })) return
    await window.desktop.setMachineKey(m.id, null)
    if (await act('DELETE', `machines/${m.id}`)) await machines()
  }
  return <><Group>
    {!all.length && <SettingRow icon="computer" title="No AI yet" value={`Download the built-in one below, or add a computer that runs AI.`} />}
    {all.map((m, i) => { const t = tests[m.id], [words, dot] = t === 'testing' ? ['Checking…', 'idle'] as const : STATES[m.state ?? ''] ?? ['Checking…', 'idle']
      return <div key={m.id} data-testid={`machine-${m.name}`} draggable onDragStart={(e) => { setDragged(m.id); e.dataTransfer.setData('text/plain', m.name) }} onDragEnd={() => setDragged(null)}
        onDragOver={(e) => { if (dragged) e.preventDefault() }} onDrop={() => { if (dragged && dragged !== m.id) void move(dragged, i) }}>
        <div className="setting"><span title="Drag to change the order" className="quiet"><Icon name="grip" /></span><span className="time quiet">{i + 1}</span><Icon name={machineIcon(m)} />
          <div className="grow"><div className="row"><span className="type-control-label">{m.name}</span>{m.where === 'outside' && <Tag tone="selected">Outside your home network</Tag>}</div><div className="note quiet selectable clip-text">{m.id === 'builtin' ? `Runs on this ${here.computer}` : address(m)} · {builtin?.vision.find((v) => m.id === 'builtin' && v.id === m.model)?.name ?? m.model}</div></div>
          <Status dot={dot}>{words}</Status><Button size="sm" disabled={t === 'testing'} data-testid={`test-${m.name}`} onClick={() => test(m)}>{t === 'testing' ? 'Testing…' : 'Test'}</Button>
          <IconButton size="sm" variant="ghost" icon="more" label={`More for ${m.name}`} data-testid={`machineMenu-${m.name}`} {...menuButton(m.name, [...(m.id === 'builtin' ? [] : [{ label: 'Edit…', onSelect: () => setSheet(m) }]), { label: 'Move up', disabled: i === 0, onSelect: () => move(m.id, i - 1) }, { label: 'Move down', disabled: i === all.length - 1, onSelect: () => move(m.id, i + 1) }, null, { label: 'Remove…', danger: true, onSelect: () => remove(m) }])} /></div>
        {t && t !== 'testing' && <TestResult machine={m} test={t} />}</div> })}
    <div className="setting"><p className="grow note muted">Drag to change the order. If machine 1 doesn't answer, work moves to the next one and the sidebar says so.</p><Button size="sm" icon="plus" data-testid="addMachine" onClick={() => setSheet('new')}>Add machine…</Button></div>
    {apps.map((a) => <SettingRow key={a.id} icon="laptop" title={`${a.name} is on this ${here.computer}`} value={`${a.model} suits SimpleCut`} data-testid={`found-${a.id}`}><Button size="sm" disabled={!!adding} onClick={() => void add(a)}>{adding === a.id ? 'Adding…' : 'Add'}</Button></SettingRow>)}
  </Group><BuiltinPanel /><Engine />
  {sheet && <MachineSheet machine={sheet === 'new' ? null : sheet} onClose={() => setSheet(null)} onSaved={() => { if (sheet !== 'new') setTests((t) => ({ ...t, [sheet.id]: undefined })) }} />}</>
}

function Engine() {
  const running = engine.use().phase === 'connected'
  return <Group title="Something stuck?"><SettingRow title="Background work" detail="The part of SimpleCut that watches, cuts and exports. It starts and stops with the app; work in progress carries on after a restart."><Status dot={running ? 'ready' : 'trouble'}>{running ? 'Running' : 'Not running'}</Status><Button size="sm" icon="refresh" data-testid="restartEngine" onClick={() => window.desktop.restartEngine()}>Restart</Button></SettingRow></Group>
}

function TestResult({ machine: m, test: t }: { machine: Machine; test: MachineTest }) {
  if (t.seconds_per_shot !== null) {
    const hours = t.seconds_per_shot * 900 / 3600  // a 2-hour trip has about 900 shots to describe
    if (t.short) return <Notice kind="warning">It works, but it reads too little at once to plan a film. In that app's settings, set the context length to 65,536.</Notice>
    return <Notice kind="success">Tested just now: answered, model installed, {t.seconds_per_shot.toFixed(1)} s per shot. A 2-hour trip takes about {hours < 1 ? `${Math.round(hours * 60)} min` : `${hours.toFixed(1)} h`} to describe.</Notice>
  }
  return <Notice kind="warning">{!t.answers ? t.error === 'auth' ? `${address(m)} answered but refused the request. Check its API key.` : `Nothing answered at ${address(m)}. Is the computer on, and is its AI app running?`
    : !t.model_installed ? `It answers, but ${m.model} isn't installed there. Edit the machine to pick one of its models.` : `It answers and has the model, but the test call failed (${t.detail ?? 'no detail'}).`}</Notice>
}

const readExtra = (text: string): object | null | undefined => { if (!text.trim()) return null; try { const v: unknown = JSON.parse(text); return v && typeof v === 'object' && !Array.isArray(v) ? v : undefined } catch { return undefined } }

/** Add or edit a machine. The address is checked as it's typed; the model menu fills from the server's list. */
export function MachineSheet({ machine: m, onClose, onSaved }: { machine: Machine | null; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState(m?.name ?? ''), [url, setUrl] = useState(m?.url ?? ''), [model, setModel] = useState(m?.model ?? ''), [key, setKey] = useState(''), [timeout_s, setTimeout_] = useState(m?.timeout_s ?? 600), [extraText, setExtra] = useState('')
  const [check, setCheck] = useState<MachineCheck | 'checking' | null>(null), [busy, setBusy] = useState(false)
  const typed = url.trim(), known = check !== 'checking' ? check : null, outside = known?.where === 'outside', extra = readExtra(extraText)
  useEffect(() => {
    if (!typed) { setCheck(null); return }
    let old = false
    setCheck('checking')  // saving waits for this: an address outside the home network needs the warning first
    const t = setTimeout(() => { void ask<MachineCheck>('POST', 'machines/check', { url: typed, ...(key ? { key } : {}) }).catch(() => null).then((r) => {
      if (old) return
      setCheck(r)
      if (r?.models.length && !m) setModel((now) => r.models.includes(now) ? now : r.models[0]!)
    }) }, 600)
    return () => { old = true; clearTimeout(t) }
  }, [typed, key])
  let host = typed
  try { host = new URL(known?.url ?? typed).hostname } catch { /* shown as typed */ }
  const ready = !!name.trim() && !!typed && !!model.trim() && !busy && extra !== undefined && !!known
  const save = async () => {
    if (!ready) return
    setBusy(true)
    const body = { name: name.trim(), url: typed, model: model.trim(), remote: outside }
    let ok = false
    if (m) {
      ok = !!await act('PATCH', `machines/${m.id}`, { ...body, timeout_s, ...(extra ? { extra } : {}) })
      if (ok && key) await window.desktop.setMachineKey(m.id, key)
    } else {
      const r = await window.desktop.addMachine(body, key)
      ok = r.status >= 200 && r.status < 300
      if (!ok) say(String((r.data as { detail?: unknown } | null)?.detail ?? `That didn't work (error ${r.status}). Try again.`))
      else if (extra || timeout_s !== 600) await act('PATCH', `machines/${(r.data as Machine).id}`, { timeout_s, ...(extra ? { extra } : {}) })
    }
    await machines()
    setBusy(false)
    if (ok) { onSaved(); onClose() }
  }
  const words = check === 'checking' ? 'Checking…' : !check ? '' : check.answers ? `Answers · ${plural(check.models.length, 'model')}` : check.error === 'bad_address' ? "That doesn't look like an address." : check.error === 'auth' ? 'It answered but wants an API key.' : 'Nothing answers there yet. You can still add it.'
  return <Sheet open onClose={onClose} onSubmit={save} title={m ? `Edit ${m.name}` : 'Add a machine'} note={`A computer that runs an AI app, such as Ollama, LM Studio or llama.cpp. It needs to be on, with the app running, and this ${here.computer} needs to be able to reach it.`}
    before={outside && <Notice kind="warning" data-testid="outsideWarning"><strong>This machine is outside your home network.</strong> Frames and descriptions of your footage will be sent to {host}. Add it only if you trust whoever runs it.{!known.encrypted && " What's sent isn't encrypted on the way. Use an address starting with https:// if it has one."}</Notice>}
    actions={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!ready} data-testid="saveMachine" onClick={save}>{outside ? `${m ? 'Save' : 'Add'} and send footage there` : m ? 'Save' : 'Add machine'}</Button></>}>
    <TextField label="Name" placeholder="Desktop" value={name} data-testid="machineName" onChange={setName} />
    <TextField label="Address" placeholder="http://192.168.1.40:8080" value={url} spellCheck={false} data-testid="machineAddress" onChange={setUrl} />
    <p className="note muted" role="status" data-testid="machineCheck">{known?.answers ? <Status dot="ready">{words}</Status> : words}</p>
    {known?.models.length ? <SettingRow title="Model" value="Found on that computer"><Select label="Model" value={model} data-testid="machineModel" options={[...new Set([...(model ? [model] : []), ...known.models])].map((x) => ({ value: x, label: x }))} onChange={setModel} /></SettingRow>
      : <TextField label="Model" placeholder="qwen4-35b-a3b" value={model} spellCheck={false} data-testid="machineModel" onChange={setModel} />}
    <TextField label="API key" type="password" placeholder={m?.key ? `Saved on this ${here.computer}` : 'Optional'} value={key} data-testid="machineKey" onChange={setKey} />
    <p className="note quiet">Only needed if the AI asks for one. Kept encrypted on this {here.computer}.</p>
    <More label="Advanced"><div className="stack"><SettingRow title="Wait for an answer"><Stepper label="Wait for an answer" value={Math.round(timeout_s / 60)} min={1} max={60} format={(v) => `${v} min`} onChange={(v) => setTimeout_(v * 60)} /></SettingRow>
      <TextField label="Extra options to send with each request" placeholder='{"chat_template_kwargs": {"enable_thinking": false}}' value={extraText} spellCheck={false} onChange={setExtra} />{extra === undefined && <Notice kind="error">These need to look like the example, with the braces and quotes.</Notice>}</div></More>
  </Sheet>
}

// MARK: Library

function Library({ s }: { s: AppSettings }) {
  const u = useData<Storage>('storage'), desk = useDesk(), short = useShort()
  const kinds: { name: string; size: number; detail: string; action?: ReactNode }[] = u ? [
    { name: 'Videos', size: u.kinds.footage ?? 0, detail: 'Videos you chose to copy into the library. Remove them from their event to free the space.' },
    { name: 'Previews', size: u.kinds.previews, detail: 'Smaller copies of your videos for playback. Made again from the originals when needed, a few minutes per hour of footage.', action: <Button size="sm" disabled={!u.kinds.previews} data-testid="clearPreviews" onClick={() => clear()}>Clear…</Button> },
    { name: 'Analysis', size: u.kinds.analysis, detail: "Shots, descriptions and sounds. Hours of AI time to make again, so it's never cleared here." },
    { name: 'Films', size: u.kinds.films, detail: "The library's copy of each export, for previews. Films in your export folder aren't counted." },
    { name: 'AI models', size: u.kinds.models, detail: "The built-in AI, and what recognizes faces, sounds, speech and beats.", action: <Button size="sm" disabled={!u.kinds.models} data-testid="removeModels" onClick={models}>Remove…</Button> },
    { name: 'Faces', size: u.kinds.faces, detail: 'Small face pictures for People. Managed in Privacy.' },
  ] : []
  const clear = async (event?: string) => { if (await confirm({ title: 'Clear previews?', action: 'Clear previews', danger: true, note: 'Playing or exporting a film makes its previews again first, a few minutes per hour of footage. Analysis is kept.' })) await act('POST', 'storage/clear', { what: 'previews', ...(event ? { event } : {}) }) }
  async function models() { if (await confirm({ title: 'Remove downloaded AI models?', action: 'Remove models', danger: true, note: "This includes the built-in AI, which you'd download again in Machines. The others are downloaded again when they're needed, unless downloads are off in Privacy." })) await act('POST', 'storage/clear', { what: 'models' }) }
  const move = async () => {
    const to = await window.desktop.chooseFolder(desk?.library ?? null, 'Use This Library')
    if (to && await confirm({ title: 'Switch to this library?', action: 'Switch library', note: `SimpleCut opens the library in “${baseName(to)}”, or starts a new one there. This library stays where it is.` })) await window.desktop.changeConfig({ library: to })
  }
  const show = (path: string) => <Button size="sm" onClick={() => window.desktop.show(path)}>Show in {here.files}</Button>
  return <><Group title="Folders">
    {desk && <SettingRow icon="folder" title="Library" value={short(desk.library)}>{show(desk.library)}<Button size="sm" onClick={move}>Change…</Button></SettingRow>}
    <SettingRow icon="folder" title="Export films to" value={short(s.export_folder)} detail="Named after the film, e.g. “Tahoe summer.mp4”">{!s.export_folder_is_default && <Button size="sm" variant="ghost" onClick={() => change({ export_folder: null })}>Use Movies</Button>}{show(s.export_folder)}
      <Button size="sm" data-testid="chooseExportFolder" onClick={async () => { const to = await window.desktop.chooseFolder(s.export_folder, 'Export Here'); if (to) await change({ export_folder: to }) }}>Choose…</Button></SettingRow></Group>
  {u && <Group title="Space"><div className="row between"><span className="type-control-label">{bytes(u.total)} used by SimpleCut</span><span className={u.low ? 'accent-text' : 'quiet'}>{bytes(u.free)} free</span></div>
    <ShareBar label={kinds.filter((k) => k.size).map((k) => `${k.name} ${bytes(k.size)}`).join(', ') || 'Nothing yet'} parts={kinds} />
    {u.low && <Notice kind="warning">Only {bytes(u.free)} free on this disk. Analysis and exports may fail; clearing previews helps.</Notice>}
    {kinds.map((k, i) => <div key={k.name} className="setting" title={k.detail}><ShareKey index={i} /><span className="grow">{k.name} <span className="quiet">{bytes(k.size)}</span></span>{k.action}</div>)}</Group>}
  {!!u?.events.length && <Group title="By event">{u.events.map((e) => <SettingRow key={e.id} title={e.name} attention={!!e.missing_sources.length} value={e.missing_sources.length ? `Originals not found: ${e.missing_sources.map(baseName).join(', ')}. Is the drive connected?` : `${bytes(e.bytes)} · previews ${bytes(e.previews)}`}><Button size="sm" variant="ghost" disabled={!e.previews} onClick={() => clear(e.id)}>Clear previews</Button></SettingRow>)}</Group>}</>
}

// MARK: Overnight

function Overnight({ s }: { s: AppSettings }) {
  const n = s.notifications, [time, setTime] = useState(s.tonight)
  const tell = (label: string, key: 'analysed' | 'cut_ready' | 'exported' | 'failed') => <div className="settings-sub"><Checkbox label={label} checked={n[key]} disabled={!n.enabled} onChange={(on) => change({ notifications: { [key]: on } })} /></div>
  return <><Group><SettingRow title="“Tonight” starts at" detail="Every Tonight button uses this time. Leave SimpleCut open overnight: jobs stop when it quits, and pick up where they left off the next time you open it."><div className="time-field"><TextField label="Tonight starts at" hideLabel type="time" value={time} data-testid="tonightTime" onChange={setTime} onBlur={() => { if (time && time !== s.tonight) void change({ tonight: time }); if (!time) setTime(s.tonight) }} /></div></SettingRow>
    <Switch title={`Keep this ${here.computer} awake while jobs run`} detail="The screen can still turn off." on={s.keep_awake} set={(on) => change({ keep_awake: on })} />
    <Switch title="Only run jobs on power" detail="On a laptop, jobs wait while it's on battery and carry on when it's plugged in." on={s.power_only} set={(on) => change({ power_only: on })} /></Group>
  <Group title="Notifications"><Switch title="Tell me when" detail="Only while SimpleCut isn't the app in front." on={n.enabled} set={(on) => change({ notifications: { enabled: on } })} />
    {tell('An event is analyzed', 'analysed')}{tell('A cut is ready to watch', 'cut_ready')}{tell('An export finishes', 'exported')}{tell('Something fails, with the reason', 'failed')}</Group></>
}

// MARK: Privacy

async function forgetFaces(f?: Privacy['faces']) {
  if (await confirm({ title: 'Forget all faces?', action: 'Forget all faces', danger: true, note: `This deletes ${plural(f?.pictures ?? 0, 'face picture')} and the names of ${plural(f?.people ?? 0, 'person', 'people')}. Films already made don't change. Faces are found again the next time an event is analysed, if face recognition is on.` })) await act('POST', 'people/forget')
}

/** What each download is for, in words. */
const DOWNLOADS: Record<string, string> = { faces: 'Recognizing faces', sound: 'Hearing laughter, music and other sounds', speech: 'Understanding speech', beats: "Finding a song's beat", llama: 'Running the built-in AI (llama.cpp)', painter: 'Titles AI: painting title pictures', shots: 'Finding where shots begin and end' }

function PrivacyPane({ s }: { s: AppSettings }) {
  const app = updates.use()
  const all = useMachines()?.machines, p = useData<Privacy>('privacy'), logs = p?.debug_logs, faces = p?.faces
  return <>{all && <Statement outside={all.filter((m) => m.where === 'outside')} />}
    <Group title="What SimpleCut connects to">{all?.map((m) => <SettingRow key={m.id} icon={machineIcon(m)} title={m.name} value={`${m.where === 'this_mac' ? 'Nothing leaves it' : address(m)}${m.where === 'outside' && !m.url.startsWith('https://') ? ' · not encrypted' : ''}`}><Tag tone={m.where === 'outside' ? 'selected' : 'neutral'}>{m.where === 'outside' ? 'Outside your home network' : m.where === 'this_mac' ? `This ${here.computer}` : 'Home network'}</Tag></SettingRow>)}
      {s.music.online && <SettingRow icon="music" title="Find music online" value="api.openverse.org · your search words only" data-testid="privacyMusicOnline"><Tag tone="selected">Outside your home network</Tag></SettingRow>}
      {!all?.length && !s.music.online && <p className="quiet">None yet.</p>}</Group>
    <Group title="Downloads"><p className="note muted">SimpleCut downloads these once, to work on this {here.computer}. No footage is sent.</p>{p?.models.map((m) => <SettingRow key={m.id} icon="import" title={DOWNLOADS[m.id] ?? m.name} value={m.host ? `From ${m.host}` : 'Comes with SimpleCut'}><Status dot={m.downloaded || m.bundled ? 'ready' : 'idle'}>{m.bundled ? 'Included' : m.downloaded ? 'Downloaded' : 'Not yet'}</Status></SettingRow>)}
      <Switch title="Allow downloads" detail="Also checks once a day for a newer version of the built-in AI, when you use it. When off, work that needs something not downloaded yet stops and says so." on={s.allow_downloads} set={(on) => change({ allow_downloads: on })} id="allowDownloads" />
      {app && <Switch title="Check for new versions of SimpleCut" detail={`You have ${app.current}. Asks github.com when SimpleCut opens and once a day. Nothing about you or your films is sent, and nothing is installed by itself.`} on={app.on} set={(on) => void window.desktop.setUpdates(on)} id="checkForUpdates" />}</Group>
    <Group title={`On this ${here.computer}`}><SettingRow title="Detailed log" value={logs?.count ? `${plural(logs.count, 'log')}, ${bytes(logs.bytes)}` : undefined} detail={`For troubleshooting. Writes descriptions and names to log files that stay on this ${here.computer}.`}>
      <Button size="sm" disabled={!logs?.count} onClick={() => logs?.paths[0] && window.desktop.show(logs.paths[0])}>Show</Button><Button size="sm" disabled={!logs?.count} onClick={() => act('DELETE', 'privacy/debug-logs')}>Delete</Button><Checkbox label="Detailed log" hideLabel checked={s.debug_log} onChange={(on) => change({ debug_log: on })} /></SettingRow>
      <SettingRow title="Faces" value={faces && `${plural(faces.pictures, 'face picture')} and the names of ${plural(faces.people, 'person', 'people')}`} detail="Used to recognize them in new events."><Button size="sm" variant="danger" disabled={!faces?.pictures && !faces?.people} data-testid="forgetFaces" onClick={() => forgetFaces(faces)}>Forget all faces…</Button></SettingRow></Group></>
}

/** Built from the machine list, so it can't say something untrue. */
function Statement({ outside }: { outside: Machine[] }) {
  const hosts = outside.map((m) => { try { return new URL(m.url).hostname } catch { return address(m) } })
  return outside.length ? <Notice kind="warning" data-testid="privacyStatement"><strong>Frames and descriptions go to {list(hosts)}, which {outside.length === 1 ? 'is' : 'are'} outside your home network.</strong> Your videos, names and faces stay on this {here.computer} and your home machines. Remove {list(outside.map((m) => m.name))} in Machines to keep everything at home. Your originals are never changed.</Notice>
    : <div title={`Videos, frames, descriptions, names and faces stay on this ${here.computer} and your home machines. SimpleCut has no account and sends nothing else to the internet, apart from the one-time model downloads below. Your originals are never changed.`}><Notice kind="success" data-testid="privacyStatement">Your footage never leaves your home.</Notice></div>
}

// MARK: People

const MATCHING = [{ value: 'strict', label: 'Strict', note: "Names a face only when it's a very close match. Fewer mistakes, more to name by hand." }, { value: 'balanced', label: 'Balanced', note: "Names a face when it's a close match, and asks “Is this Mia?” when it's likely." }, { value: 'loose', label: 'Loose', note: 'Names more faces on its own. Faster, but check the names now and then.' }] as const

function People({ s }: { s: AppSettings }) {
  const f = s.faces, named = usePeople().length
  const recognise = async (on: boolean) => {
    if (!await change({ faces: { enabled: on } }) || on) return
    const p = await ask<Privacy>('GET', 'privacy').catch(() => null)
    if (p?.faces.pictures && await confirm({ title: 'Forget the faces SimpleCut found?', action: 'Forget all faces…', cancel: 'Keep them', danger: true, note: "New events won't be searched for faces. The faces already found can stay, so turning this on again is quick." })) await forgetFaces(p.faces)
  }
  return <><Group><Switch title="Recognize faces" detail={`Finds faces while analyzing, on this ${here.computer}. When off, People is hidden and films are planned without names.`} on={f.enabled} set={recognise} id="recogniseFaces" />
    <Switch title="Ask before naming faces from a year or more apart" detail="Kids change fast. In an event a year or more from the one where you named someone, they show as “Probably Mia?” until you confirm." disabled={!f.enabled} on={f.ask_children} set={(on) => change({ faces: { ask_children: on } })} />
    <SettingRow title={`${plural(named, 'person', 'people')} named`} detail="Names and merges are done in the library, under People." /></Group>
  {f.enabled && <Group title="Matching"><OptionRows label="Matching" value={f.matching} options={[...MATCHING]} onChange={(matching) => change({ faces: { matching } })} /></Group>}</>
}

// MARK: New films

function Films({ s, go }: { s: AppSettings; go: (p: SettingsPane) => void }) {
  const f = s.film, film = (to: Partial<AppSettings['film']>) => change({ film: to }), [level, setLevel] = useState(f.music_level), short = useShort()
  useEffect(() => setLevel(f.music_level), [f.music_level])
  return <><Group title="Story"><Switch title="As long as it needs" detail="Everything that matters is in, and repeats and clips without much to them stay out. You can choose a length for any film." on={f.auto_length} set={(on) => film({ auto_length: on })} id="autoLength" />{!f.auto_length && <><SettingRow title="Shortest"><Stepper label="Shortest film" value={f.min_minutes} min={1} max={f.max_minutes} format={(v) => `${v} min`} onChange={(v) => film({ min_minutes: v })} /></SettingRow>
    <SettingRow title="Longest"><Stepper label="Longest film" value={f.max_minutes} min={f.min_minutes} max={60} format={(v) => `${v} min`} onChange={(v) => film({ max_minutes: v })} /></SettingRow></>}
    <SettingRow title="Balance" detail="The first answer to “How should the film split between people and places?”, when the footage can carry it."><SegmentedControl label="Balance" value={f.balance} options={[{ value: 'auto', label: 'Footage decides' }, { value: 'family', label: 'People' }, { value: 'even', label: 'Even' }, { value: 'places', label: 'Places' }]} onChange={(balance) => film({ balance })} /></SettingRow></Group>
  <Group title="Music"><SettingRow title="Music level"><div className="setting-slider"><Slider label="Music level" hideLabel min={0} max={1} step={0.01} value={level} format={(v) => `${Math.round(v * 100)}%`} onChange={setLevel} onCommit={(v) => { if (v !== f.music_level) void film({ music_level: v }) }} /></div></SettingRow>
    <SettingRow title="Lower the music when people talk"><SegmentedControl label="Lower the music when people talk" value={f.duck} options={[{ value: 'off', label: 'Off' }, { value: 'a_little', label: 'A little' }, { value: 'a_lot', label: 'A lot' }]} onChange={(duck) => film({ duck })} /></SettingRow>
    <SettingRow title="Blend between songs" detail="When a film uses a song per chapter."><Stepper label="Blend between songs" value={f.crossfade_s} min={0.5} max={6} step={0.5} format={(v) => `${v.toFixed(1)} s`} onChange={(v) => film({ crossfade_s: v })} /></SettingRow>
    <Switch title="End on the song's ending" detail="The last song starts late enough that its real ending closes the film." on={f.end_on_music} set={(on) => film({ end_on_music: on })} /></Group>
  <Group title="Titles"><Switch title="Think of titles after every cut" detail="Your AI offers three titles beside the storyboard. The Titles AI paints a picture for each." on={f.titles} set={(on) => film({ titles: on })} id="titlesAfterCut" /></Group>
  <Group title="Picture"><Switch title="Even out color" detail="Gently corrects each clip's light and color, so shots from different cameras sit well together. You can change every clip." on={f.auto_color} set={(on) => film({ auto_color: on })} /></Group>
  <Group title="Export"><SettingRow title="Saved to" value={short(s.export_folder)} detail="Each file is named after its film."><Button size="sm" onClick={() => go('library')}>Change in Library</Button></SettingRow></Group></>
}

// MARK: Music

function Music({ s }: { s: AppSettings }) {
  const folders = useData<MusicFolder[]>('music/folders') ?? [], short = useShort(), online = useData<OnlineStatus>(s.music.online ? 'music/online/status' : null, { quiet: true }), [connecting, setConnecting] = useState(false)
  const add = async () => { const path = await window.desktop.chooseFolder(null, 'Add Music Folder'); if (path) await act('POST', 'music', { paths: [path] }) }
  const remove = async (path: string) => { if (await confirm({ title: 'Stop using this folder?', action: 'Remove', danger: true, note: "Its songs leave SimpleCut's music library, except those a film already uses. The files themselves aren't touched." })) await act('DELETE', 'music/folders', { path }) }
  const disconnect = async () => { if (await confirm({ title: 'Disconnect Openverse?', action: 'Disconnect', danger: true, note: 'SimpleCut goes back to 10 searches a day. Songs you added stay.' })) { await window.desktop.disconnectOpenverse(); await refresh() } }
  return <><Group title="Music folders">{!folders.length && <SettingRow icon="folder" title="No music folders yet" value="Add a folder of songs; SimpleCut picks up new ones when you check it." />}
    {folders.map((f) => <SettingRow key={f.path} icon="folder" title={short(f.path)} attention={!f.connected} value={f.connected ? plural(f.tracks, 'song') : `Not connected · ${plural(f.tracks, 'song')} last time`}><Button size="sm" disabled={!f.connected} onClick={() => act('POST', 'music/folders/rescan', { path: f.path })}>Check for new songs</Button><Button size="sm" variant="ghost" onClick={() => remove(f.path)}>Remove</Button></SettingRow>)}
    <div className="setting"><p className="grow note muted">Removing a folder keeps the songs already used in films.</p><Button size="sm" icon="plus" onClick={add}>Add folder…</Button></div></Group>
  <Group><Switch title="Find music online" detail="Search Openverse for openly licensed songs. Only your search words go to openverse.org; songs download from where they're hosted." on={s.music.online} set={async (on) => { await change({ music: { online: on } }); await refreshSlow('music/online') }} id="musicOnline" />
    {s.music.online && <SettingRow title="Openverse account" value={!online?.connected ? 'Free, with your email. Without it: 10 searches a day.' : online.verified === false ? "Now click the link in Openverse's email." : 'Connected'}>
      {online?.connected ? <Button size="sm" data-testid="disconnectOpenverse" onClick={disconnect}>Disconnect</Button> : <Button size="sm" data-testid="connectOpenverse" onClick={() => setConnecting(true)}>Connect…</Button>}</SettingRow>}
    <Switch title="Only suggest songs with a known license" detail="Songs without license details are still yours to choose; they just aren't suggested." on={s.music.licensed_only} set={(on) => change({ music: { licensed_only: on } })} /></Group>
  {connecting && <ConnectSheet onClose={() => setConnecting(false)} />}</>
}

/** Register SimpleCut with Openverse using the person's email; the key stays on this computer. */
function ConnectSheet({ onClose }: { onClose: () => void }) {
  const [email, setEmail] = useState(''), [state, setState] = useState<'asking' | 'working' | 'done'>('asking'), [problem, setProblem] = useState<string | null>(null)
  const e = email.trim(), ok = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e) && e.length <= 254 && state !== 'working'
  const connect = async () => {
    if (!ok) return
    setState('working'); setProblem(null)
    const r = await window.desktop.connectOpenverse(e)
    if (r.status === 200) { setState('done'); await refresh(); await refreshSlow('music/online') }
    else { setState('asking'); setProblem(String((r.data as { detail?: unknown } | null)?.detail ?? "Openverse didn't answer. Try again in a moment.")) }
  }
  if (state === 'done') return <Sheet open onClose={onClose} onSubmit={onClose} title="Check your email" width={480} actions={<Button variant="primary" onClick={onClose}>Done</Button>}><p className="row nowrap muted"><Icon name="envelope" /><span className="grow">Openverse sent a link to {e}. Click it to raise the daily limit. You can search now in the meantime.</span></p></Sheet>
  return <Sheet open onClose={onClose} onSubmit={connect} title="Connect Openverse" note="Openverse gives SimpleCut its own key, with many more searches a day." width={480}
    actions={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!ok} data-testid="openverseConnect" onClick={connect}>{state === 'working' ? 'Connecting…' : 'Connect'}</Button></>}>
    <TextField label="Your email" type="email" placeholder="Your email" value={email} data-testid="openverseEmail" onChange={setEmail} />
    <p className="row nowrap note quiet"><Icon name="lock" size={16} /><span className="grow">Your email goes to Openverse only, to confirm the key. The key stays on this {here.computer}.</span></p>{problem && <Notice kind="error">{problem}</Notice>}</Sheet>
}

// MARK: Advanced

const TOOLS = [
  { key: 'proxy_encoder', title: 'Making previews', detail: 'Compatible is slower. Use it if previews look wrong or won\'t play. New previews use it.', options: [[here.mac ? 'h264_videotoolbox' : 'h264_nvenc', here.mac ? 'Fast' : 'Fast, with an NVIDIA card'], ['libx264', 'Compatible']] },
  { key: 'shot_detector', title: 'Finding shots', detail: 'Quick can miss where one shot ends and the next begins.', options: [['transnetv2', 'Accurate'], ['ffmpeg', 'Quick']] },
  { key: 'beat_tracker', title: 'Finding the beat', detail: 'Quick needs no download, but cuts may land less exactly on the music.', options: [['beat_this', 'Accurate'], ['onset', 'Quick']] },
] as const

function Advanced({ s }: { s: AppSettings }) {
  const [look, setLook] = useState<Appearance>()
  useEffect(() => { void window.desktop.appearance().then(setLook) }, [])
  return <><Group><SettingRow title="Appearance">{look && <SegmentedControl label="Appearance" value={look} data-testid="appearance" options={[{ value: 'system', label: `Same as this ${here.computer}` }, { value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' }]} onChange={(a) => { setLook(a); void window.desktop.setAppearance(a) }} />}</SettingRow></Group>
    <Group title="Speed and accuracy">{TOOLS.map((t) => { const fixed = s.locked.includes(t.key), now = s.effective[t.key] ?? '', named = (k: string) => t.options.find(([x]) => x === k)?.[1] ?? 'Custom'
      return <SettingRow key={t.key} title={t.title} detail={fixed ? `This was chosen when SimpleCut was set up on this ${here.computer}, so it can't be changed here.` : t.detail}>
        {fixed ? <span className="muted">{named(now)}</span> : <Select label={t.title} value={s.advanced[t.key] ?? ''} options={[{ value: '', label: `Automatic (${named(now).toLowerCase()})` }, ...t.options.map(([value, label]) => ({ value: value as string, label: label as string }))]} onChange={(v) => change({ advanced: { [t.key]: v || null } })} />}</SettingRow> })}</Group>
    <More label="For troubleshooting"><Group><AppFiles /></Group></More></>
}

/** Where the app's own parts are. Only ever needed when something is wrong. */
function AppFiles() {
  const desk = useDesk(), short = useShort(), [port, setPort] = useState<string>()
  const savePort = () => { const p = Number(port); if (port === undefined || !desk || p === desk.port) return; if (Number.isInteger(p) && p >= 1024 && p <= 65535) void window.desktop.changeConfig({ port: p }); setPort(undefined) }
  return <><SettingRow title="SimpleCut's own files" value={desk && (desk.inside ? 'Inside the app' : desk.engineDir ? short(desk.engineDir) : 'Not found yet')}><Button size="sm" onClick={async () => { const to = await window.desktop.chooseFolder(desk?.engineDir ?? null, 'Use This Folder'); if (to) await window.desktop.changeConfig({ engineDir: to }) }}>Choose…</Button></SettingRow>
    <SettingRow title="Port number" detail={`Change this only if another app uses the same number. It's used inside this ${here.computer} only.`}><div className="port-field"><TextField label="Port number" hideLabel inputMode="numeric" value={port ?? String(desk?.port ?? '')} onChange={setPort} onBlur={savePort} onKeyDown={(e) => { if (e.key === 'Enter') savePort() }} /></div></SettingRow></>
}

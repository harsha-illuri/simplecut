import { type DragEvent, useLayoutEffect, useRef, useState } from 'react'
import { Button, Face, Icon, LaneClip, MediaRow, Notice, OptionRows, Panel, Picture, SegmentedControl, Status, Tag } from '../components'
import { Tour, type TourPage } from '../components/Tour'
import type { IconName } from '../design/icons'
import { useMachines, useSettings } from '../app/api'
import { newEvent, openSettings, welcome, welcomed } from '../app/state'
import { bytes, here, timecode } from '../app/words'
import board from '../welcome/board.webp'
import breakfast from '../welcome/breakfast.webp'
import dog from '../welcome/dog.webp'
import dogs from '../welcome/dogs.webp'
import fire from '../welcome/fire.webp'
import jump from '../welcome/jump.webp'
import lighthouse from '../welcome/lighthouse.webp'
import road from '../welcome/road.webp'
import sunset from '../welcome/sunset.webp'
import swim from '../welcome/swim.webp'
import tent from '../welcome/tent.webp'
import wave from '../welcome/wave.webp'
import { download, Downloading, needs, Problem, useBuiltin, useBuiltinJob } from './BuiltinAI'

/** The first thing a new person sees: what SimpleCut does and what its words mean, one thing a page, then the AI and
 * their first videos. The pictures are stock photos (welcome/SOURCES.md) and the films are examples. */

const SHOTS = { road, breakfast, dog, wave, tent, lighthouse, board, dogs, fire, jump, swim, sunset }
type Shot = keyof typeof SHOTS
const NAMES: Record<Shot, string> = { road: 'The road', breakfast: 'Breakfast', dog: 'Beach', wave: 'A long wave', tent: 'The tent', lighthouse: 'Lighthouse', board: 'Walking in', dogs: 'Both dogs', fire: 'Campfire', jump: 'The jump', swim: 'A swim', sunset: 'Sunset' }
type Cut = [Shot, number][]
const WAVE = [...Array(150).keys()].map((i) => .25 + .7 * Math.abs(Math.sin(i * .9) * Math.cos(i * .23)))

/** A short film: its clips, as wide as they are long, over its music. */
function Film({ cut, song }: { cut: Cut; song: string }) {
  return <div className="example-film"><div className="example-clips">{cut.map(([s, seconds]) => <div key={s} className="pic example-clip" data-shot={s} style={{ flexGrow: seconds }}><Picture src={SHOTS[s]} /><span className="scrim" />
    <span className="clip-cap"><span className="clip-name grow clip-text" title={NAMES[s]}>{NAMES[s]}</span><span className="clip-time time">{timecode(seconds)}</span></span></div>)}</div>
    <LaneClip kind="music" wave={WAVE}>{song}</LaneClip></div>
}

/** When the film changes, its clips come from where they were (the footage above, or their old place in the film). */
function useArrivals(cut: Cut) {
  const box = useRef<HTMLDivElement>(null), before = useRef<Map<string, DOMRect> | null>(null)
  useLayoutEffect(() => {
    const clips = [...box.current!.querySelectorAll<HTMLElement>('[data-shot]')], was = before.current
    before.current = new Map(clips.map((c) => [c.dataset.shot!, c.getBoundingClientRect()]))
    if (!was || matchMedia('(prefers-reduced-motion: reduce)').matches) return
    clips.forEach((c, i) => {
      const to = before.current!.get(c.dataset.shot!)!, from = was.get(c.dataset.shot!) ?? box.current!.querySelector(`[data-from=${c.dataset.shot}]`)?.getBoundingClientRect()
      if (from) c.animate([{ transformOrigin: '0 0', transform: `translate(${from.x - to.x}px, ${from.y - to.y}px) scale(${from.width / to.width}, ${from.height / to.height})` }, { transformOrigin: '0 0', transform: 'none' }],
        { duration: 520, delay: i * 40, easing: 'cubic-bezier(.16, 1, .3, 1)', fill: 'backwards' })
    })
  }, [cut])
  return box
}

const EXAMPLES: { value: string; label: string; words: string; song: string; cut: Cut }[] = [
  { value: 'dogs', label: 'The dogs', words: 'Our long weekend on the coast. Mostly the dogs, and end on the sunset.', song: 'Something warm', cut: [['road', 4], ['dog', 7], ['dogs', 6], ['lighthouse', 4], ['swim', 7], ['sunset', 6]] },
  { value: 'surf', label: 'The surfing', words: 'All about the surfing, from the drive out to the last light.', song: 'Something with a beat', cut: [['road', 5], ['board', 6], ['wave', 9], ['jump', 7], ['sunset', 6]] },
  { value: 'quiet', label: 'The quiet parts', words: 'The slow parts: breakfast, the lighthouse, the campfire. Leave out the surfing.', song: 'Something calm', cut: [['breakfast', 6], ['lighthouse', 8], ['dogs', 5], ['tent', 6], ['fire', 8]] },
]

function Describe() {
  const [pick, setPick] = useState('dogs')
  const now = EXAMPLES.find((e) => e.value === pick)!, box = useArrivals(now.cut)
  return <div ref={box}><Panel className="example">
    <div className="row between nowrap"><p className="type-narration example-words" aria-live="polite" data-testid="exampleWords">{now.words}</p>
      <SegmentedControl label="An example of what to ask for" value={pick} options={EXAMPLES} onChange={setPick} data-testid="example" /></div>
    <div className="stack" style={{ gap: 'var(--space-2)' }}><p className="note quiet">The footage</p>
      <div className="example-footage">{(Object.keys(SHOTS) as Shot[]).map((s) => <div key={s} className={`pic example-thumb${now.cut.some(([c]) => c === s) ? '' : ' example-out'}`} data-from={s}><Picture src={SHOTS[s]} /></div>)}</div></div>
    <div className="stack" style={{ gap: 'var(--space-2)' }}><p className="note quiet">The film</p><Film cut={now.cut} song={now.song} /></div>
  </Panel></div>
}

function Footage() {
  const seen: [Shot, string][] = [['dogs', 'Two golden retrievers stand together on the pebbles, looking around.'], ['wave', 'A surfer rides a long wave toward the beach.'], ['fire', 'A campfire burns on the sand after dark.']]
  return <Panel title="Long weekend on the coast" note="An event · 12 videos">
    <Panel nested>{seen.map(([s, words]) => <MediaRow key={s} image={SHOTS[s]}><p>{words}</p></MediaRow>)}</Panel>
    <Panel nested title="Left out for you"><div className="row"><Tag>Too shaky</Tag><Tag>Too dark</Tag><Tag>Filmed in a pocket</Tag><Tag>Same as another shot</Tag></div></Panel>
  </Panel>
}

const FIRST: Cut = [['road', 9], ['dog', 5], ['lighthouse', 7], ['sunset', 5]], CHANGED: Cut = [['road', 3], ['dog', 6], ['dogs', 6], ['swim', 6], ['sunset', 5]]
function Films() {
  const [changed, setChanged] = useState(false), cut = changed ? CHANGED : FIRST, box = useArrivals(cut)
  return <div ref={box}><Panel title="Long weekend on the coast" note="A film from that event">
    <Film cut={cut} song="Something warm" />
    <Panel nested><p className="note quiet">Ask for a change</p>
      <div className="row between nowrap"><p className="type-card-title">“Shorter drive, more of the dogs”</p><Button size="sm" variant={changed ? 'neutral' : 'solid'} icon={changed ? 'undo' : 'suggest'} data-testid="exampleChange" onClick={() => setChanged(!changed)}>{changed ? 'Undo' : 'Try it'}</Button></div></Panel>
  </Panel></div>
}

function PeopleAndMusic() {
  return <div className="stack">
    <Panel title="People" icon="person"><div className="row example-people">{['Mia', 'Sam', 'Nora'].map((n) => <span key={n} className="person"><Face name={n} size={72} /><span>{n}</span></span>)}</div>
      <p className="muted">Name someone once, and SimpleCut knows them in every event. Then you can ask for more of them.</p></Panel>
    <Panel title="Music" icon="music"><LaneClip kind="music" wave={WAVE}>A song you like</LaneClip>
      <p className="muted">Add your own songs, or look for free ones from inside the app. SimpleCut suggests which one fits.</p></Panel>
  </div>
}

function Lines({ rows }: { rows: [IconName, string][] }) {
  return <ul className="example-lines">{rows.map(([icon, words]) => <li key={words}><Icon name={icon} /><span>{words}</span></li>)}</ul>
}
function Private() {
  return <div className="stack">
    <Panel title={`Stays on this ${here.computer}`} icon="lock"><Lines rows={[['film', 'Your videos and the films you make'], ['person', 'Faces and the names you give them'], ['describe', 'Everything the AI sees and hears']]} /></Panel>
    <Panel title="Uses the internet" icon="globe"><Lines rows={[['import', 'Downloading the AI, and checking for updates'], ['search', 'Looking for free music, if you turn it on'], ['computer', 'A computer or service elsewhere, only if you connect one']]} /></Panel>
  </div>
}

function ChooseAI() {
  const ai = useBuiltin(), job = useBuiltinJob(), others = useMachines()?.machines.filter((m) => m.id !== 'builtin') ?? [], allowed = useSettings()?.allow_downloads !== false
  const [picked, pick] = useState<string | null>(null)
  if (!ai) return null
  const fits = ai.vision.filter((m) => m.fits), choice = fits.find((m) => m.id === (picked ?? ai.using ?? ai.suggested))
  const using = ai.vision.find((m) => m.id === ai.using && m.downloaded)
  const left = [...ai.helpers, ...(choice ? [choice] : [])].reduce((n, x) => n + (x.downloaded ? 0 : x.bytes - x.here), 0)
  return <Panel title={using && !job ? 'The AI is ready' : `AI for this ${here.computer}`} data-testid="chooseAI">
    {!!others.length && <Notice kind="success">SimpleCut already uses {others[0]!.name}{others.length > 1 ? ` and ${others.length - 1} more` : ''}. You can add this one too, or skip it.</Notice>}
    {!ai.supported ? <Notice>The built-in AI {needs}. Connect another computer instead.</Notice>
      : !ai.suggested ? <Notice>This {here.computer} doesn't have enough {ai.graphics ? 'graphics ' : ''}memory for the built-in AI. Connect another computer instead.</Notice>
        : job ? <Downloading job={job} />
          : using ? <Status dot="ready">{using.name} runs on this {here.computer}</Status>
            : <>
              <OptionRows label="AI model" value={choice?.id ?? null} onChange={pick} data-testid="pickModel" options={fits.map((m) => ({ value: m.id, label: m.name, note: `${m.note} · ${bytes(m.bytes)}${m.id === ai.suggested ? ` · Suggested for this ${here.computer}` : ''}` }))} />
              <Problem ai={ai} />
              {!allowed && <Notice kind="warning" actions={<Button size="sm" onClick={() => openSettings('privacy')}>Privacy…</Button>}>Downloads are turned off.</Notice>}
              <Button variant="primary" size="lg" icon="import" disabled={!choice || !allowed} data-testid="downloadAI" onClick={() => download(choice!.id)}>Download {bytes(left)}</Button></>}
    {ai.suggested && !using && <p className="note quiet">{job ? 'This carries on while you look around or add videos.' : 'One download, and you can pause it. Change it later in Settings.'}</p>}
    <div><Button variant="ghost" flush icon="computer" data-testid="otherComputer" onClick={() => openSettings('machines')}>Use another computer instead…</Button></div>
  </Panel>
}

export function Welcome() {
  const [over, setOver] = useState(false), ai = useBuiltin(), job = useBuiltinJob()
  const done = () => { welcomed.set(true); welcome.set(false) }
  const add = (paths: string[]) => { done(); newEvent.set({ paths }) }
  const setUp = !!job || !!ai?.vision.some((m) => m.id === ai.using && m.downloaded)
  const drag = {
    onDragOver: (e: DragEvent) => { e.preventDefault(); setOver(true) }, onDragLeave: () => setOver(false),
    onDrop: (e: DragEvent) => { e.preventDefault(); setOver(false); const paths = [...e.dataTransfer.files].map(window.desktop.pathOf).filter(Boolean); if (paths.length) add(paths) },
  }
  const pages: TourPage[] = [
    { id: 'welcome', wide: true, title: <><span className="ghost">Describe the film.</span>SimpleCut edits it.</>, picture: <Describe />,
      body: <p>No editing skills needed. Say what you want in your own words, and get a finished film with music.</p> },
    { id: 'footage', title: 'Footage: SimpleCut watches it all, so you don’t have to', picture: <Footage />,
      body: <><p>Put your videos in an event: a trip, a party, a month. SimpleCut goes through every one, writes down what happens and leaves out the bad parts.</p><p>That takes the computer a while, not you. Let it run while you do something else, or overnight.</p></> },
    { id: 'films', title: 'Films: you get a first cut, then say what to change', picture: <Films />,
      body: <><p>Pick the footage and say what the film is about. SimpleCut suggests a story, picks the moments and cuts them to music.</p><p>Every choice is yours to change. Swap a clip, drag it longer, or ask in plain words. Your original videos are never touched.</p></> },
    { id: 'people', title: 'People and music make it yours', picture: <PeopleAndMusic />,
      body: <><p>SimpleCut finds the faces in your footage and asks you who they are.</p><p>It cuts on the beat and turns the music down when someone speaks.</p></> },
    { id: 'private', title: `Private, because the AI runs on this ${here.computer}`, picture: <Private />,
      body: <><p>Most AI video tools need you to upload your footage. SimpleCut brings the AI to your {here.computer} instead.</p><p>There’s no account and nothing to pay for each film. Once the AI is downloaded, you can make films offline.</p></> },
    { id: 'ai', title: 'Get the AI that watches your footage', picture: <ChooseAI />, quiet: !setUp, next: setUp ? 'Next' : 'Set up later',
      body: <><p>The suggested one suits this {here.computer}’s memory. It takes some disk space, and works for every film you make.</p><p>You can add videos while it downloads.</p></> },
    { id: 'start', wide: true, title: <><span className="ghost">Your turn.</span>Add your first videos.</>, next: 'Look around first',
      picture: <div className={`drop tour-drop${over ? ' drop-over' : ''}`} data-testid="welcomeDrop"><Icon name="folder" size={40} /><p className="type-panel-title">Drop a folder or videos here</p>
        <Button variant="primary" size="lg" data-testid="welcomeAdd" onClick={() => add([])}>Create your first event</Button></div>,
      body: <p>One afternoon is enough to see how it works. {job ? 'The AI is still downloading, and SimpleCut starts with what it can do without it.' : ''}</p> },
  ]
  return <div {...drag}><Tour label="Welcome to SimpleCut" pages={pages} skip="Skip the introduction" onDone={done} /></div>
}

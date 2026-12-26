import { type ReactNode, useEffect, useState } from 'react'
import type { Appearance } from '../../main/appearance'
import {
  AppBar, Button, Checkbox, ChoiceCard, ClipTile, Composer, EmptyState, FilmCard, Icon, IconButton, LaneClip, ListRow, MediaRow, Meter, More,
  NavItem, Notice, OptionRows, Panel, Popover, ProgressBar, ProgressRing, SegmentedControl, Select, Sheet, Slider, SongTile, SplitBar, Status,
  StatusRow, Stepper, StepStrip, Tag, TextArea, TextField, Toast, ToggleButton, Transport, TrimStrip,
  Face, menuButton, MenuHost, PressRow, RecordingLane, Scrubber, SettingRow, ShareBar, ShareKey, SwapTile, UseLine, VideoCard,
} from '../components'
import { type IconName, icons } from '../design/icons'

// Illustrations: invented people and places, never real frames.
const files = import.meta.glob<string>('../../../../docs/design/illustrations/*.svg', { eager: true, query: '?url', import: 'default' })
const image = (name: string) => Object.entries(files).find(([k]) => k.endsWith(`/${name}.svg`))![1]
const wave = [...Array(120).keys()].map((i) => Math.abs(Math.sin(i * 0.7) * Math.cos(i * 0.13)))
const seconds = (v: number) => `0:${v.toFixed(1).padStart(4, '0')}`

function State<T>({ initial, children }: { initial: T; children: (v: T, set: (v: T) => void) => ReactNode }) {
  const [v, set] = useState(initial)
  return children(v, set)
}
const Demo = ({ name, wide, children }: { name: string; wide?: boolean; children: ReactNode }) =>
  <section className={wide ? 'demo demo-wide' : 'demo'} data-testid={`demo-${name}`}><h2>{name}</h2><div className="stack">{children}</div></section>

function Appearances() {
  const [value, set] = useState<Appearance>('system')
  useEffect(() => { void window.desktop.appearance().then(set) }, [])
  return <SegmentedControl label="Appearance" value={value} onChange={(v) => { set(v); void window.desktop.setAppearance(v) }}
    options={[{ value: 'system', label: 'System' }, { value: 'dark', label: 'Dark' }, { value: 'light', label: 'Light' }]} />
}

export function Gallery() {
  const [sheet, setSheet] = useState(false)
  return <main className="gallery">
    <header><h1 className="type-question">Components</h1><Appearances /></header>

    <Demo name="Type" wide>
      <div className="type-display">Your weekend, cut together.</div>
      <div className="type-question">Who should we see most?</div>
      <div className="type-narration">A girl steps into the water for the first time.</div>
      <div className="row" style={{ gap: 'var(--space-7)', alignItems: 'baseline' }}><span className="type-stat">85%</span><span className="type-screen-title">Screen title</span><span className="type-panel-title">Panel title</span><span className="type-card-title">Card title</span><span className="type-control-label">Control label</span><span className="type-body">Body</span><span className="type-note quiet">Note</span></div>
    </Demo>

    <Demo name="Icons" wide><div className="icons">{(Object.keys(icons) as IconName[]).map((n) => <div key={n}><Icon name={n} size={24} /><span className="note quiet">{n}</span></div>)}</div></Demo>

    <Demo name="Buttons">
      <div className="row"><Button variant="primary">Export</Button><Button variant="solid" icon="suggest">Suggest chapters</Button><Button icon="person">Name people</Button><Button variant="ghost">Skip</Button></div>
      <div className="row"><Button variant="danger" icon="trash">Remove from film</Button><Button variant="primary" disabled>Export</Button></div>
      <div className="row"><Button size="sm">Small, 44</Button><Button>Medium, 48</Button><Button size="lg">Large, 56</Button></div>
      <div className="row dense"><Button>Dense, 32</Button><Button variant="primary">Test</Button><IconButton icon="more" label="More" /></div>
    </Demo>
    <Demo name="IconButton, ToggleButton">
      <div className="row"><IconButton icon="undo" label="Undo" /><IconButton icon="redo" label="Redo" disabled /><IconButton icon="more" label="More" variant="ghost" /><IconButton icon="play" label="Play" variant="solid" size="lg" /></div>
      <State initial={true}>{(on, set) => <div className="row"><ToggleButton icon="lock" on={on} onChange={set} onLabel="Locked">Lock</ToggleButton><ToggleButton icon="snap" on={!on} onChange={(v) => set(!v)}>Snap to beat</ToggleButton></div>}</State>
    </Demo>

    <Demo name="SegmentedControl, OptionRows">
      <State initial="medium">{(v, set) => <SegmentedControl label="Length" value={v} onChange={set} options={[{ value: 'short', label: '5 min' }, { value: 'medium', label: '8 min' }, { value: 'long', label: '12 min' }]} />}</State>
      <State initial="people">{(v, set) => <Panel><OptionRows label="Balance" value={v} onChange={set} options={[{ value: 'people', label: 'Mostly people', note: 'Places set the scene' }, { value: 'even', label: 'Even' }, { value: 'places', label: 'Mostly places' }]} /></Panel>}</State>
    </Demo>
    <Demo name="Fields">
      <Panel>
        <State initial="A weekend at the lake">{(v, set) => <TextField label="Film name" value={v} onChange={set} />}</State>
        <State initial="">{(v, set) => <TextField label="Who is this?" placeholder="Name" attention value={v} onChange={set} />}</State>
        <State initial="">{(v, set) => <TextField label="Find a song" hideLabel icon="search" placeholder="Find a song" value={v} onChange={set} />}</State>
        <State initial="">{(v, set) => <TextArea label="Note" placeholder="Anything to remember" rows={3} value={v} onChange={set} />}</State>
      </Panel>
    </Demo>

    <Demo name="Slider, Checkbox, Select, Stepper">
      <Panel>
        <State initial={30}>{(v, set) => <Slider label="Music" value={v} onChange={set} format={(x) => `${x}%`} />}</State>
        <State initial={true}>{(v, set) => <Checkbox label="Dip the music under voices" checked={v} onChange={set} />}</State>
        <Checkbox label="Not available" checked={false} disabled onChange={() => {}} />
        <div className="row"><State initial="sunny">{(v, set) => <Select label="Track" value={v} onChange={set} options={[{ value: 'sunny', label: 'Sunny morning' }, { value: 'slow', label: 'Slow river' }, { value: 'none', label: 'No music' }]} />}</State>
          <State initial={2.5}>{(v, set) => <Stepper label="Clip length" value={v} min={1} max={20} step={0.5} format={(x) => `${x.toFixed(1)} s`} onChange={set} />}</State></div>
      </Panel>
    </Demo>
    <Demo name="Dense">
      <div className="dense"><Panel>
        <div className="row"><span className="grow">Keep the Mac awake while working</span><State initial={true}>{(v, set) => <Checkbox label="Keep awake" hideLabel checked={v} onChange={set} />}</State></div>
        <div className="row"><span className="grow">Model</span><State initial="a">{(v, set) => <Select label="Model" value={v} onChange={set} options={[{ value: 'a', label: 'Desktop upstairs' }, { value: 'b', label: 'This Mac' }]} />}</State><Button>Test</Button></div>
        <State initial="http://192.168.1.20:8080">{(v, set) => <TextField label="Address" hideLabel value={v} onChange={set} />}</State>
        <State initial="mp4">{(v, set) => <SegmentedControl label="Show" value={v} onChange={set} options={[{ value: 'mp4', label: 'Selected' }, { value: 'all', label: 'All' }]} />}</State>
      </Panel></div>
    </Demo>

    <Demo name="Composer" wide>
      <State initial="">{(v, set) => <Composer label="What is the film about?" placeholder="A week by the sea with the grandparents. Lots of Nora, and her first time in the waves." value={v} onChange={set} action={<Button size="lg" variant="primary" disabled={!v}>Start the film</Button>}><Button icon="folder">Summer at the coast</Button><Button icon="clock">About 8 minutes</Button></Composer>}</State>
      <State initial="">{(v, set) => <Composer compact label="Change the film" placeholder="Say what to change" value={v} onChange={set} action={<Button size="lg" variant="solid">Change</Button>} />}</State>
    </Demo>

    <Demo name="Panel, Tag">
      <Panel title="The film so far" note="Click an answer to change it."><Panel nested title="Why this clip" icon="suggest" note="You asked to see her discover things." /><div className="row"><Tag>Laughing</Tag><Tag tone="proposal">Shorter</Tag><Tag tone="selected">Must have</Tag></div></Panel>
      <Panel proposal title="Two edits ready" icon="suggest" actions={<><Button size="sm">Dismiss</Button><Button size="sm" variant="primary">Apply</Button></>} />
    </Demo>
    <Demo name="Notice, Toast">
      <Notice>Three videos are still copying.</Notice>
      <Notice kind="warning" actions={<Button size="sm">Name them</Button>}>Two people have no names yet.</Notice>
      <Panel><Notice kind="error" actions={<Button size="sm">Try again</Button>}>The drive isn’t connected.</Notice><Notice kind="success">Saved to Movies.</Notice></Panel>
      <div><Toast onDismiss={() => {}}>That file couldn’t be read</Toast></div>
    </Demo>

    <Demo name="Sheet, Popover, More">
      <div className="row"><Button onClick={() => setSheet(true)}>Open a sheet</Button>
        <Popover label="Work in progress" trigger={(p) => <Button {...p} icon="computer">Open a popover</Button>}><h2 className="panel-title">Everything stays home</h2><StatusRow name="Desktop upstairs" state="Describing" dot="ready" /><StatusRow name="This Mac" state="Resting" /></Popover></div>
      <More label="Music credits"><p className="note quiet">Sunny morning, by an invented band. CC BY 4.0</p></More>
      <Sheet open={sheet} onClose={() => setSheet(false)} title="Name this film" note="You can change it later." actions={<><Button size="sm" onClick={() => setSheet(false)}>Cancel</Button><Button size="sm" variant="primary" onClick={() => setSheet(false)}>Save</Button></>}>
        <State initial="">{(v, set) => <TextField label="Name" value={v} onChange={set} autoFocus />}</State></Sheet>
    </Demo>
    <Demo name="Status, Progress">
      <div className="row" style={{ gap: 'var(--space-5)' }}><Status dot="ready">Ready</Status><Status dot="working">Analyzing 63%</Status><Status dot="attention">Ready to review</Status><Status dot="idle">Paused</Status><Status dot="trouble">Needs attention</Status><Status dot="ready" onPicture>Exported</Status></div>
      <Panel><ProgressBar label="Looking at day 2" value={63} /><div className="row"><ProgressRing label="Copying" value={40} /><div className="grow"><Meter label="Copying" value={40} /></div></div>
        <StepStrip steps={[{ name: 'Preview', icon: 'film', state: 'done' }, { name: 'Shots', icon: 'shots', state: 'done' }, { name: 'Sound', icon: 'sound', state: 'working' }, { name: 'Faces', icon: 'person', state: 'waiting' }, { name: 'Description', icon: 'describe', state: 'failed' }]} /></Panel>
    </Demo>

    <Demo name="AppBar" wide>
      <State initial="cut">{(v, set) => <AppBar title="Summer at the coast" note="8:06 · 61 clips" stage={v} onStage={set} onBack={() => {}} stages={[{ id: 'media', label: 'Media', mark: 'done' }, { id: 'analyze', label: 'Analyze', mark: 'done' }, { id: 'story', label: 'Story', mark: 'attention' }, { id: 'cut', label: 'Cut', mark: 'working' }, { id: 'audio', label: 'Audio' }, { id: 'deliver', label: 'Deliver', disabled: true }]}>
        <IconButton icon="undo" label="Undo" /><Button variant="primary">Export</Button></AppBar>}</State>
    </Demo>
    <Demo name="NavItem"><State initial="films">{(v, set) => <Panel style={{ gap: 'var(--space-1)', width: 260 }}><NavItem icon="film" current={v === 'films'} onClick={() => set('films')}>Projects</NavItem><NavItem icon="calendar" current={v === 'events'} onClick={() => set('events')}>Events</NavItem><NavItem icon="person" count={3} current={v === 'people'} onClick={() => set('people')}>People</NavItem></Panel>}</State></Demo>
    <Demo name="ListRow, MediaRow"><Panel style={{ gap: 'var(--space-2)' }}>
      <div role="listbox" aria-label="Events"><ListRow selected><span className="grow">Summer at the coast</span><span className="time quiet">212 clips</span></ListRow><ListRow><span className="grow">Birthday in the yard</span><span className="time quiet">48 clips</span></ListRow></div>
      <MediaRow image={image('first-sand')} name="The first swim" note="Day 1" state="Found" done /><MediaRow image={image('turtle')} name="The turtle" state="Looking" pending /><MediaRow round image={image('face-nora')} name="Nora" note="In 41 clips" /></Panel></Demo>

    <Demo name="Cards" wide><div className="cards"><FilmCard image={image('sunset-walk')} name="Summer at the coast" note="Ready to review" time="8:06" /><FilmCard image={image('snow')} name="Snow day" note="Exported" time="5:41" />
      <State initial={true}>{(v, set) => <ChoiceCard image={image('waterfall')} name="The waterfall" note="14 clips" selected={v} onChange={set} />}</State><State initial={false}>{(v, set) => <ChoiceCard image={image('road')} name="The drive" note="6 clips" selected={v} onChange={set} />}</State>
      <State initial={false}>{(v, set) => <SongTile title="Sunny morning" note="3:12 · Cheerful" playing={false} added={v} onPlay={() => {}} onAdd={() => set(!v)} />}</State></div></Demo>

    <Demo name="ClipTile" wide><State initial={1}>{(v, set) => <div className="row"><ClipTile image={image('dawn')} name="Dawn from the porch" time="0:06" seconds={6} locked selected={v === 0} onClick={() => set(0)} /><ClipTile image={image('first-sand')} name="First sand" time="0:14" seconds={14} flagged selected={v === 1} onClick={() => set(1)} /><ClipTile image={image('surf')} name="Surf" time="0:03" seconds={3} selected={v === 2} onClick={() => set(2)} /><ClipTile image={image('reef')} name="The reef" time="0:07" seconds={7} selected={v === 3} onClick={() => set(3)} /><ClipTile image={image('luau')} name="Dinner outside" time="0:18" seconds={18} change="Shorter" selected={v === 4} onClick={() => set(4)} /></div>}</State></Demo>
    <Demo name="SplitBar"><SplitBar people={85} placeName="Coast" /></Demo>
    <Demo name="Transport"><div className="picture" style={{ backgroundImage: `url("${image('into-the-waves')}")` }}><State initial={false}>{(v, set) => <Transport at="2:14" total="8:06" playing={v} onPlay={() => set(!v)} onPrevious={() => {}} onNext={() => {}} />}</State></div></Demo>
    <Demo name="TrimStrip" wide><State initial={[6, 18.5] as [number, number]}>{(v, set) => <><TrimStrip length={30} frames={['dawn', 'surf', 'first-sand', 'into-the-waves', 'turtle', 'reef', 'sunset-walk', 'sea-stacks'].map(image)} value={v} onChange={set} /><span className="time quiet" data-testid="trim-value">{seconds(v[0])} to {seconds(v[1])}</span></>}</State></Demo>
    <Demo name="LaneClip" wide><div className="lanes"><LaneClip kind="title" width={180}>Day 1</LaneClip><div className="row"><LaneClip kind="film" width={300} image={image('dawn')} /><LaneClip kind="film" width={220} image={image('surf')} selected /></div><LaneClip kind="sound" width={260}>Waves, laughing</LaneClip><LaneClip kind="music" width="100%" wave={wave}>Sunny morning</LaneClip></div></Demo>
    <Demo name="VideoCard, SwapTile, Face" wide><div className="cards"><VideoCard image={image('surf')} name="GX010042.MP4" note="GoPro · Mar 3 at 10:00 AM" time="0:42" badge="In Summer at the coast"><StepStrip steps={[{ name: 'Preview', icon: 'play', state: 'done' }, { name: 'Shots', icon: 'shots', state: 'working' }]} /></VideoCard>
      <SwapTile image={image('turtle')} name="The turtle comes closer" /><div className="row"><Face image={image('face-nora')} name="Nora" /><Face name="Ben" /></div></div></Demo>
    <Demo name="Menu, PressRow"><div className="row"><Button {...menuButton('Clip', [{ label: 'Lock', icon: 'lock', onSelect: () => {} }, { label: 'Move earlier', disabled: true, onSelect: () => {} }, null, { label: 'Remove', icon: 'trash', danger: true, onSelect: () => {} }])}>Open a menu</Button></div><Panel><PressRow><StatusRow name="Desktop upstairs" state="Ready" dot="ready" /></PressRow></Panel></Demo>
    <Demo name="Scrubber, small Transport"><State initial={134}>{(v, set) => <div className="picture" style={{ backgroundImage: `url("${image('reef')}")` }}><Transport small at={`${Math.floor(v / 60)}:${String(Math.floor(v % 60)).padStart(2, '0')}`} total="8:06" playing={false} onPlay={() => {}} onPrevious={() => {}} onNext={() => {}} /><Scrubber label="Place in the film" value={v} max={486} format={(x) => `${Math.round(x)} s`} onChange={set} /></div>}</State></Demo>
    <Demo name="RecordingLane, UseLine" wide><State initial={null as string | null}>{(on, select) => <State initial={14}>{(now, seek) => <RecordingLane length={60} now={now} selected={on} onSelect={select} onSeek={seek} onMove={() => {}} flags={[{ id: 'demo', label: 'First steps', start: 30, end: 36 }]}
      parts={[{ id: 'a', start: 0, end: 18, look: 'used', label: 'Day 1', title: 'In the film', best: [4, 9] }, { id: 'b', start: 18, end: 44, look: 'unused', title: 'Looked at, not used', best: [29, 35] }, { id: 'c', start: 44, end: 60, look: 'unusable', title: 'Too dark' }]} />}</State>}</State><UseLine length={60} parts={[{ start: 4, end: 9 }, { start: 30, end: 36 }]} /></Demo>
    <Demo name="SettingRow, ShareBar"><div className="dense"><Panel><SettingRow icon="folder" title="Films are saved to" value="~/Movies"><Button>Choose…</Button></SettingRow><ShareBar label="Space used" parts={[{ name: 'Previews', size: 60 }, { name: 'Analysis', size: 10 }, { name: 'Films', size: 30 }]} />
      <div className="row">{['Previews', 'Analysis', 'Films'].map((n, i) => <span key={n} className="row"><ShareKey index={i} />{n}</span>)}</div></Panel></div></Demo>
    <Demo name="EmptyState" wide><EmptyState icon="film" title="No films yet" action={<Button variant="primary">Start a film</Button>}>Tell SimpleCut about a trip and it makes the first cut.</EmptyState></Demo>
    <MenuHost />
  </main>
}

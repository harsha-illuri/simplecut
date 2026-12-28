import { useEffect, useRef, useState } from 'react'
import { Button, Checkbox, EmptyState, Icon, IconButton, menuAt, type MenuEntry, Notice, ProgressRing, Sheet, SongTile, Tag, TextField } from '../components'
import type { OnlineShelf, OnlineSong, OnlineStatus, Project, SuggestedSongs } from '../../shared/types'
import { errorText, isActive } from '../../shared/jobs'
import { act, cover, refreshSlow, useApi, useData, useProjectJob, useSettings } from '../app/api'
import { listen, playing, stop } from '../app/listen'
import { instrumentalOnly, openSettings } from '../app/state'
import { here, plural, timecode } from '../app/words'

type Mode = { at: 'shelves' } | { at: 'search'; words: string } | { at: 'like'; song: OnlineSong }

/** Browse and search Openverse, listen, add. Off until the person turns it on here or in Settings; only fixed
 * words (the shelves', and those the AI picks for a film from a set list) and their own search words go to openverse.org, and songs stream from where they're hosted. */
export function FindMusicSheet({ project, onClose }: { project?: Project; onClose: () => void }) {
  const settings = useSettings(), on = !!settings?.music.online, instrumental = instrumentalOnly.use()
  const [mode, setMode] = useState<Mode>({ at: 'shelves' }), [typed, setTyped] = useState('')
  const shelvesPath = `music/online/shelves?instrumental=${instrumental}${project && !project.events_ready ? `&project=${project.id}` : ''}`  // its suggestions take the place of its shelves: searches are few without an account
  const status = useData<OnlineStatus>(on ? 'music/online/status' : null, { quiet: true })
  const move = (to: Mode) => { stop(); setMode(to) }
  const search = () => { const words = typed.trim(); if (words) move({ at: 'search', words }) }
  const back = () => { setTyped(''); move({ at: 'shelves' }) }
  const title = mode.at === 'shelves' ? 'Find music' : mode.at === 'search' ? `“${mode.words}”` : `Like “${mode.song.title}”`
  const said = 'Songs are credited at export.'
  const words = status?.connected ? `Connected to Openverse · ${said}` : status?.searches_left != null ? `${plural(status.searches_left, 'search', 'searches')} left today · ${said}` : said
  return <Sheet open onClose={onClose} onSubmit={search} title={title} width={1000} data-testid="findMusicSheet"
    actions={<>{on && <span className="row nowrap grow note quiet" data-testid="musicOnlineStatus"><Icon name={status?.connected ? 'check' : 'info'} size={16} />{words}</span>}
      <Button variant={on ? 'primary' : 'neutral'} data-testid="findMusicDone" onClick={onClose}>{on ? 'Done' : 'Not now'}</Button></>}>
    {!settings ? <div className="find-music" /> : !on ? <Consent /> : <>
      <div className="row nowrap find-bar">{mode.at !== 'shelves' && <IconButton icon="back" label="Back to all music" data-testid="musicOnlineBack" onClick={back} />}
        <div className="grow"><TextField label="Search songs" hideLabel icon="search" placeholder="Search songs" value={typed} data-testid="musicOnlineQuery" onChange={setTyped} /></div>
        <span title="Only songs without singing, which sit better under voices"><Checkbox label="Instrumental" checked={instrumental} data-testid="musicOnlineInstrumental" onChange={instrumentalOnly.set} /></span></div>
      <div className="find-music">{mode.at === 'shelves' ? <>{project && <Suggested project={project} status={status} instrumental={instrumental} like={(song) => move({ at: 'like', song })} search={(words) => { setTyped(words); move({ at: 'search', words }) }} />}
          <Shelves path={shelvesPath} project={project} status={status} like={(song) => move({ at: 'like', song })} /></>
        : <Results key={title} path={mode.at === 'search' ? `music/online?q=${encodeURIComponent(mode.words)}&instrumental=${instrumental}` : `music/online/related/${encodeURIComponent(mode.song.id)}?instrumental=${instrumental}`} instrumental={instrumental} status={status} like={(song) => move({ at: 'like', song })} />}</div></>}
  </Sheet>
}

/** Before it's on: what it is and exactly what is sent. */
function Consent() {
  return <div className="find-music consent"><EmptyState icon="music" title="Free music for your films" action={<Button variant="primary" size="lg" data-testid="turnOnMusicOnline" onClick={() => act('PATCH', 'settings', { music: { online: true } })}>Turn on</Button>}>
    Browse Openverse, a library of openly licensed songs. SimpleCut adds the ones you pick with their license and credits.</EmptyState>
    <div className="stack muted" style={{ gap: 'var(--space-2)' }}><span className="row nowrap"><Icon name="search" />Only search words go to openverse.org</span><span className="row nowrap"><Icon name="lock" />Nothing about your footage or films leaves this {here.computer}</span></div>
    <p className="note quiet">You can turn this off in Settings, under Music.</p></div>
}

const Loading = () => <div className="empty"><ProgressRing label="Looking for songs" value={30} size={32} /></div>

function Trouble({ message, status, again }: { message: string; status?: OnlineStatus; again: () => void }) {
  const used = !!status?.limit_reached_until || message.includes('used up')
  return <EmptyState icon={used ? 'clock' : 'warning'} title={used ? "Today's searches are used up" : "Couldn't reach Openverse"}
    action={used ? !status?.connected && <Button data-testid="connectOpenverseFromSheet" onClick={() => openSettings('music')}>Connect Openverse…</Button> : <Button onClick={again}>Try again</Button>}>{message}</EmptyState>
}

/** Songs for this film. The AI picks the words the first time the sheet opens; one click searches for any of them. */
function Suggested({ project: p, status, instrumental, like, search }: { project: Project; status?: OnlineStatus; instrumental: boolean; like: (song: OnlineSong) => void; search: (words: string) => void }) {
  const q = useApi<SuggestedSongs | null>(`projects/${p.id}/songs?instrumental=${instrumental}`, { slow: true, quiet: true }), job = useProjectJob(p, 'songs'), thinking = isActive(job), asked = useRef(false)
  const ask = () => void act('POST', `projects/${p.id}/songs`)
  useEffect(() => { if (q.data === null && !job && !asked.current) { asked.current = true; ask() } }, [q.data, job])
  if (!p.events_ready) return null
  return <section className="shelf suggested-songs" data-testid="suggestedSongs"><h3 className="row"><span className="type-panel-title">For {p.title}</span><Tag tone="proposal"><Icon name="suggest" size={16} />Suggested</Tag>
      <span className="grow" />{!!q.data && <Button size="sm" variant="ghost" flush="end" disabled={thinking} data-testid="suggestSongs" onClick={ask}>{thinking ? 'Thinking…' : 'Suggest others'}</Button>}</h3>
    {thinking && !q.data?.songs.length ? <p className="note quiet row nowrap" role="status"><ProgressRing label="Thinking of music" value={30} size={20} />Your AI is reading what the film is about. Look around below meanwhile.</p>
      : job?.state === 'failed' ? <Notice kind="error" actions={<Button size="sm" onClick={ask}>Try again</Button>}>No suggestions came back: {errorText(job)}. Is the AI machine on?</Notice>
      : q.error ? <Notice kind="warning" actions={!status?.connected && q.error.message.includes('used up') && <Button size="sm" onClick={() => openSettings('music')}>Connect Openverse…</Button>}>{q.error.message}</Notice> : null}
    {!!q.data && <><div className="row wrap" role="group" aria-label="What SimpleCut searched for">{q.data.searches.map((s) => <Button key={s.join()} size="sm" icon="search" title="Search for just this" data-testid={`searched-${s.join('-')}`} onClick={() => search(s.join(' '))}>{s.join(', ')}</Button>)}</div>
      {q.data.songs.length ? <div className="shelf-songs">{q.data.songs.map((x) => <Song key={x.id} song={x} like={like} />)}</div> : !thinking && <p className="quiet">Nothing fitting turned up. Search with your own words above.</p>}</>}
  </section>
}

interface Browse { path: string; status?: OnlineStatus; like: (song: OnlineSong) => void }

function Shelves({ path, project, status, like }: Browse & { project?: Project }) {
  const q = useApi<OnlineShelf[]>(path, { slow: true, quiet: true })
  if (q.error) return <Trouble message={q.error.message} status={status} again={() => refreshSlow('music/online')} />
  if (!q.data) return <Loading />
  const note = (s: OnlineShelf) => s.kind === 'season' ? 'This season' : s.kind === 'film' ? project ? `For ${project.title}` : 'For your films' : null
  return <>{q.data.map((s) => <section key={s.key} className="shelf" data-testid={`shelf-${s.key}`}><h3 className="row"><span className="type-panel-title">{s.title}</span>{note(s) && <span className="note quiet">{note(s)}</span>}</h3>
    <div className="shelf-songs">{s.songs.map((x) => <Song key={x.id} song={x} like={like} />)}</div></section>)}</>
}

function Results({ path, instrumental, status, like }: Browse & { instrumental: boolean }) {
  const q = useApi<OnlineSong[]>(path, { slow: true, quiet: true })
  if (q.error) return <Trouble message={q.error.message} status={status} again={() => refreshSlow('music/online')} />
  if (!q.data) return <Loading />
  if (!q.data.length) return <EmptyState icon="music" title="No songs found">{instrumental ? 'Try other words, or turn off Instrumental.' : 'Try other words.'}</EmptyState>
  return <div className="songs">{q.data.map((x) => <Song key={x.id} song={x} like={like} />)}</div>
}

function Song({ song: s, like }: { song: OnlineSong; like: (song: OnlineSong) => void }) {
  const [state, setState] = useState<'adding' | 'added' | null>(s.track ? 'added' : null), on = playing.use() === s.id, personal = s.license.includes('NC')
  const play = () => { if (s.preview.startsWith('https://')) listen(s.id, s.preview) }
  const add = async () => { if (state) return; setState('adding'); setState(await act('POST', 'music/online', { id: s.id }) ? 'added' : null) }
  const page = s.page?.startsWith('https://') ? s.page : null
  const menu: MenuEntry[] = [{ label: on ? 'Stop' : 'Listen', onSelect: play }, { label: 'More like this', 'data-testid': `moreLike-${s.title}`, onSelect: () => like(s) }, ...(page ? [{ label: 'Open song page', onSelect: () => { window.open(page) } }] : [])]
  return <div onContextMenu={(e) => menuAt(e, s.title, menu)}><SongTile image={s.thumbnail ? cover(s.id) : undefined} title={s.title} note={[s.artist, timecode(s.duration)].filter(Boolean).join(' · ')} playing={on} added={state === 'added'} loading={state === 'adding'} onPlay={play} onAdd={add} data-testid={`song-${s.title}`}
    license={personal ? 'Personal use' : s.license} licenseNote={personal ? `${s.license}: fine for your own films, not for films you sell or earn from. Credited at export.` : s.license === 'CC0' ? 'CC0: free to use, no credit needed.' : `${s.license}: free to use; credited at export.`}>
    <IconButton size="sm" variant="ghost" icon="more" label={`More for ${s.title}`} data-testid={`songMenu-${s.title}`} onClick={(e) => menuAt(e, s.title, menu)} /></SongTile></div>
}

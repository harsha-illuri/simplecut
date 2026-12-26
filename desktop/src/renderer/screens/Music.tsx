import { useEffect, useState } from 'react'
import { Button, EmptyState, Icon, IconButton, menuAt, type MenuEntry, TextField } from '../components'
import type { Project, Track } from '../../shared/types'
import { act, file, useTracks } from '../app/api'
import { listen, playing, stop } from '../app/listen'
import { here, timecode } from '../app/words'
import { FindMusicSheet } from './FindMusic'

const LICENSES = ['CC0', 'CC BY 4.0', 'CC BY-SA 4.0', 'Public domain', 'My music']

/** The tracks whose title, artist or mood has these words. */
export function searched(tracks: Track[], words: string): Track[] {
  const q = words.trim().toLowerCase()
  return q ? tracks.filter((t) => t.title.toLowerCase().includes(q) || t.artist.toLowerCase().includes(q) || (t.mood ?? '').includes(q)) : tracks
}

const detail = (t: Track) => t.missing ? 'File missing' : [timecode(t.duration), t.state === 'new' ? 'analysing…' : t.state === 'failed' ? "couldn't read the beats" : t.bpm ? `${Math.round(t.bpm)} BPM` : null].filter(Boolean).join(' · ')

/** A track: listen, its title, length, tempo and license, and where it plays in this film. */
export function TrackRow({ track: t, used = [] }: { track: Track; used?: string[] }) {
  const on = playing.use() === t.id
  const menu: MenuEntry[] = [{ heading: 'License' }, ...LICENSES.map((l) => ({ label: l, checked: t.license === l, onSelect: () => act('PATCH', `music/${t.id}`, { license: l }) })), { label: 'Unknown', checked: !t.license, onSelect: () => act('PATCH', `music/${t.id}`, { license: '' }) },
    null, { label: `Show in ${here.files}`, onSelect: () => window.desktop.show(t.path) }, { label: 'Remove from library', danger: true, onSelect: () => act('DELETE', `music/${t.id}`) }]
  return <div className={used.length ? 'track track-used' : 'track'} data-testid={`track-${t.title}`} onContextMenu={(e) => menuAt(e, t.title, menu)}>
    {t.missing ? <span className="track-missing" title="The file has moved or its drive isn't connected"><Icon name="warning" label="File missing" /></span>
      : <IconButton size="sm" icon={on ? 'stop' : 'play'} label={on ? `Stop ${t.title}` : `Listen to ${t.title}`} title={on ? 'Stop' : 'Listen'} data-testid={`listen-${t.title}`} onClick={() => listen(t.id, file(t.path)!, true)} />}
    <div className="grow" title={t.artist ? `${t.title} · ${t.artist}` : t.title}><p className="clip-text">{t.title}</p>
      <p className="note quiet clip-text">{detail(t)} · <span className={t.license ? undefined : 'accent-text'} title="Right-click the track to set its license. CC BY tracks are credited at export.">{t.license ?? 'No license'}</span></p>
      {!!used.length && <p className="note accent-text clip-text">{used.join(', ')}</p>}</div>
    <IconButton size="sm" variant="ghost" icon="more" label={`More for ${t.title}`} onClick={(e) => menuAt(e, t.title, menu)} />
  </div>
}

export function AddMusicButton({ children = 'Add my music…', wide }: { children?: string; wide?: boolean }) {
  const add = async () => { const paths = await window.desktop.chooseMusic(); if (paths.length) await act('POST', 'music', { paths }) }
  return <Button icon="folder" wide={wide} title="A folder, or songs you own" data-testid="addMusic" onClick={add}>{children}</Button>
}

export function FindMusicButton({ project, wide, primary }: { project?: Project; wide?: boolean; primary?: boolean }) {
  const [open, setOpen] = useState(false)
  return <><Button icon="search" wide={wide} variant={primary ? 'primary' : 'neutral'} data-testid="findMusic" onClick={() => { stop(); setOpen(true) }}>Find music online…</Button>
    {open && <FindMusicSheet project={project} onClose={() => { stop(); setOpen(false) }} />}</>
}

/** The library's own tracks. */
export function Music() {
  const tracks = useTracks(), [search, setSearch] = useState('')
  useEffect(() => stop, [])
  return <main className="page scroll"><header className="row between"><h1 className="type-screen-title" title="Your own tracks. Each film gets a track that suits its tone, or one per chapter.">Music</h1>
    {!!tracks.length && <div className="row">{<TextField label="Search music" hideLabel icon="search" placeholder="Search" value={search} onChange={setSearch} data-testid="searchMusic" />}<FindMusicButton /><AddMusicButton /></div>}</header>
    {tracks.length ? <div className="tracks">{searched(tracks, search).map((t) => <TrackRow key={t.id} track={t} />)}</div>
      : <EmptyState icon="music" title="No music yet" action={<div className="row"><FindMusicButton primary /><AddMusicButton>Add a folder of my own music…</AddMusicButton></div>}>Find free music online, or add songs you own. SimpleCut picks music for every film.</EmptyState>}
  </main>
}

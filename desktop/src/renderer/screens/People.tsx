import { useEffect, useRef, useState } from 'react'
import { Button, Checkbox, EmptyState, Face, Icon, IconButton, menuAt, menuButton, type MenuEntry, Panel, PressRow, Sheet, TextField } from '../components'
import type { FaceCluster, FootageEvent, Person } from '../../shared/types'
import { act, file, useData, useEvents, usePeople } from '../app/api'
import { facePicture, ignoreFace, nameFace, needsName, unnameFace } from '../app/faces'
import { useNewPeople } from '../app/library'
import { confirm } from '../app/state'
import { plural } from '../app/words'

const samePerson = (p: Person, people: Person[], after?: () => void): MenuEntry[] =>
  people.filter((o) => o.id !== p.id).map((o) => ({ label: o.name, onSelect: async () => { if (await act('POST', `people/${p.id}/merge`, { into: o.id })) after?.() } }))

async function forget(p: Person): Promise<boolean> {
  return await confirm({ title: `Forget ${p.name}?`, note: 'Their faces go back to being unnamed in every event. Videos are not affected.', action: 'Forget', danger: true }) && !!await act('DELETE', `people/${p.id}`)
}

/** Named once, recognized in every event. */
export function People() {
  const people = usePeople(), events = useEvents(), toName = useNewPeople()
  const [naming, setNaming] = useState<string | null>(null), [showing, setShowing] = useState<string | null>(null)
  const name = (id: string) => events.find((e) => e.id === id)?.name ?? ''
  const event = events.find((e) => e.id === naming)
  return <div className="page">
    <header className="row between"><h1 className="type-screen-title" title="Named once, recognized in every event. Starred people are featured in new films. Click someone to see their faces.">People</h1>
      {toName.length === 1 && <Button variant="primary" title={`New faces in ${name(toName[0]!.event)}`} data-testid={`nameThem-${name(toName[0]!.event)}`} onClick={() => setNaming(toName[0]!.event)}>Name {plural(toName[0]!.count, 'person', 'people')}…</Button>}
      {toName.length > 1 && <Button variant="primary" {...menuButton('Name people', toName.map((e) => ({ label: `${name(e.event)} (${e.count})`, onSelect: () => setNaming(e.event), 'data-testid': `nameThem-${name(e.event)}` })))}>Name people…</Button>}</header>
    {!people.length && <EmptyState icon="person" title="Nobody named yet">{toName.length ? 'Name the faces SimpleCut found, and it will recognize them in every event.' : 'Faces are found when an event is analyzed.'}</EmptyState>}
    <div className="people">{people.map((p) => <div key={p.id} className="person" data-testid={`person-${p.name}`}
      onContextMenu={(e) => menuAt(e, p.name, [{ label: 'Open…', onSelect: () => setShowing(p.id) }, ...(people.length > 1 ? [{ heading: 'Same person as' }, ...samePerson(p, people)] : []), null, { label: `Forget ${p.name}…`, danger: true, onSelect: () => forget(p) }])}>
      <PressRow aria-label={`Open ${p.name}`} onClick={() => setShowing(p.id)}><Face image={file(p.face)} name={p.name} size={112} /></PressRow>
      <div className="row nowrap" style={{ gap: 0 }}><span className="type-control-label clip-text">{p.name}</span>
        <IconButton size="sm" variant="ghost" icon={p.starred ? 'star-fill' : 'star'} label={p.starred ? `${p.name} is featured in new films` : `Feature ${p.name} in new films`} aria-pressed={p.starred} className={p.starred ? 'accent-text' : 'quiet'}
          data-testid={`star-${p.name}`} onClick={() => act('PATCH', `people/${p.id}`, { starred: !p.starred })} /></div>
      <span className="note quiet">{plural(p.events?.length ?? 0, 'event')}</span>
    </div>)}</div>
    {event && <NamePeopleSheet event={event} onClose={() => setNaming(null)} />}
    {showing && <PersonSheet id={showing} onClose={() => setShowing(null)} />}
  </div>
}

/** One person: rename, star, their face groups in every event (with "Not them"), merge, forget. */
function PersonSheet({ id, onClose }: { id: string; onClose: () => void }) {
  const people = usePeople(), events = useEvents(), p = people.find((x) => x.id === id)
  const [name, setName] = useState(p?.name ?? '')
  const rename = () => { const t = name.trim(); if (p && t && t !== p.name) void act('PATCH', `people/${id}`, { name: t }) }
  if (!p) return <Sheet open title="Person" onClose={onClose} actions={<Button variant="primary" onClick={onClose}>Done</Button>}><p className="quiet">This person was forgotten or merged.</p></Sheet>
  return <Sheet open title={p.name} width={760} onClose={onClose} onSubmit={rename} actions={<>
    <Button disabled={people.length < 2} {...menuButton('Same person as', samePerson(p, people, onClose))}>Same person as…</Button>
    <Button variant="danger" onClick={async () => { if (await forget(p)) onClose() }}>Forget…</Button><span className="grow" /><Button variant="primary" onClick={() => { rename(); onClose() }}>Done</Button></>}>
    <div className="row nowrap" style={{ gap: 'var(--space-4)' }}><Face image={file(p.face)} name={p.name} size={72} />
      <div className="grow"><TextField label="Name" hideLabel value={name} onChange={setName} data-testid="personName" /></div><Button disabled={!name.trim() || name === p.name} onClick={rename}>Rename</Button></div>
    <Checkbox label="Feature in new films" checked={p.starred} onChange={(starred) => act('PATCH', `people/${id}`, { starred })} />
    {events.filter((e) => p.events?.includes(e.id)).map((e) => <PersonIn key={e.id} person={p} event={e} />)}
  </Sheet>
}

function PersonIn({ person: p, event: e }: { person: Person; event: FootageEvent }) {
  const groups = (useData<FaceCluster[]>(`events/${e.id}/people`) ?? []).filter((c) => c.person?.id === p.id && !c.ignored)
  return <Panel nested title={e.name}>{groups.map((c) => <div key={c.id} className="row nowrap"><Faces event={e.id} faces={c.faces.slice(0, 6)} size={44} />
    <span className="grow note muted">{plural(c.segments.length, 'shot')}{c.how === 'recognised' ? ' · recognized' : ''}</span>
    {c.how === 'recognised' && <Button size="sm" onClick={() => nameFace(e.id, c.id, { person: p.id })}>Yes, {p.name}</Button>}
    <Button size="sm" title={`These faces aren't ${p.name}: they go back to be named`} onClick={() => unnameFace(e.id, c.id)}>Not {p.name}</Button></div>)}</Panel>
}

function Faces({ event, faces, size = 48 }: { event: string; faces: string[]; size?: number }) {
  return <span className="faces">{faces.map((f) => <Face key={f} image={facePicture(event, f)} size={size} />)}</span>
}

/** Name the face groups found in one event. A typed name is saved however you leave: Return, Done, Escape, or moving to
 * another row. Named groups stay in the list, ticked, so you see it worked. */
export function NamePeopleSheet({ event, onClose }: { event: FootageEvent; onClose: () => void }) {
  const clusters = useData<FaceCluster[]>(`events/${event.id}/people`)
  const [typed, setTyped] = useState<Record<string, string>>({})
  const order = useRef<string[] | null>(null)  // fixed when the sheet opens, so rows don't jump as they're named
  if (!order.current && clusters) {
    const rank = (c: FaceCluster) => [Number(c.minor), Number(!!c.person), -c.face_count]
    order.current = clusters.filter((c) => !c.ignored).sort((a, b) => { const [x, y] = [rank(a), rank(b)]; return x[0]! - y[0]! || x[1]! - y[1]! || x[2]! - y[2]! }).map((c) => c.id)
  }
  const shown = (order.current ?? []).flatMap((id) => clusters?.find((c) => c.id === id) ?? [])
  const left = shown.filter((c) => needsName(c) && !c.minor).length, done = shown.filter((c) => !needsName(c)).length
  const waiting = Object.entries(typed).filter(([, v]) => v.trim())
  const finish = async () => { setTyped({}); onClose(); for (const [id, name] of waiting) await nameFace(event.id, id, { name: name.trim() }) }
  const save = (id: string) => { const name = typed[id]?.trim(); if (name) { setTyped((t) => ({ ...t, [id]: '' })); void nameFace(event.id, id, { name }) } }
  return <Sheet open title={`Name the people in ${event.name}`} width={820} onClose={finish} actions={<Button variant="primary" data-testid="namingDone" onClick={finish}>{waiting.length ? `Save ${waiting.length} and close` : 'Done'}</Button>}>
    <p className="quiet" data-testid="namingProgress">{left === 0 ? 'Everyone here is named or ignored.' : `${done} of ${shown.length} done · ${left} to go`}</p>
    {shown.map((c) => <ClusterRow key={c.id} event={event.id} cluster={c} text={typed[c.id] ?? ''} onText={(v) => setTyped((t) => ({ ...t, [c.id]: v }))} save={() => save(c.id)} />)}
    {clusters && !shown.length && <p className="quiet">No faces were found in this event.</p>}
  </Sheet>
}

export function ClusterRow({ event, cluster: c, text, onText, save, compact }: { event: string; cluster: FaceCluster; text: string; onText: (v: string) => void; save: () => void; compact?: boolean }) {
  const people = usePeople(), [other, setOther] = useState(false)
  const latest = useRef(save), timer = useRef<ReturnType<typeof setTimeout>>(undefined)
  useEffect(() => { latest.current = save })
  useEffect(() => () => clearTimeout(timer.current), [])
  const yes = (person: string) => { clearTimeout(timer.current); onText(''); void nameFace(event, c.id, { person }) }
  const t = text.trim().toLowerCase()
  const matches = t ? people.filter((p) => p.name.toLowerCase().includes(t)).slice(0, 6) : compact ? [] : people.slice(0, 8)
  const body = c.ignored ? <div className="row"><span className="muted">Ignored</span><Button size="sm" onClick={() => ignoreFace(event, c.id, false)}>Undo</Button></div>
    : c.person && c.how === 'named' && !other ? <div className="row"><span className="type-control-label row nowrap named" data-testid={`named-${c.id}`}><Icon name="check" />{c.person.name}</span><Button size="sm" onClick={() => { void unnameFace(event, c.id); setOther(true) }}>Change</Button></div>
      : c.person && c.how === 'recognised' && !other ? <><p className="type-control-label">Looks like {c.person.name}</p><p className="note muted">Recognized from earlier events.</p>
        <div className="row"><Button size="sm" onClick={() => yes(c.person!.id)}>Yes, {c.person.name}</Button><Button size="sm" onClick={() => setOther(true)}>Someone else</Button></div></>
        : c.suggestion && !other ? <><p className="type-control-label">Probably {c.suggestion.name}</p><p className="note muted">Looks like {c.suggestion.name}’s faces from other events. Children change fast, so check.</p>
          <div className="row"><Button size="sm" data-testid={`yes-${c.id}`} onClick={() => yes(c.suggestion!.id)}>Yes, {c.suggestion.name}</Button><Button size="sm" onClick={() => setOther(true)}>Someone else</Button></div></>
          : c.minor && !other ? <><p className="note muted">Seen briefly in the background. Probably a stranger.</p>
            <div className="row"><Button size="sm" onClick={() => ignoreFace(event, c.id)}>Ignore</Button><Button size="sm" onClick={() => setOther(true)}>Name anyway</Button></div></>
            : <><div className="row nowrap"><div className="grow" style={{ maxWidth: 320 }}><TextField label={`Name for ${plural(c.face_count, 'face')}`} hideLabel placeholder="Who is this?" attention value={text} onChange={onText} data-testid={`who-${c.id}`}
              onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); save() } }}
              // a moment later, so clicking someone's name wins over the "Mi" typed so far
              onBlur={() => { timer.current = setTimeout(() => latest.current(), 400) }} /></div>
              <Button size="sm" title="Not someone to name: a stranger, or not a face" data-testid={`ignore-${c.id}`} onClick={() => ignoreFace(event, c.id)}>Ignore</Button></div>
              {!!matches.length && <div className="row"><span className="note quiet">{t ? 'Existing:' : 'Is it'}</span>{matches.map((p) => <Button key={p.id} size="sm" title={`These faces are ${p.name}`} data-testid={`pick-${c.id}-${p.name}`} onClick={() => yes(p.id)}><Face image={file(p.face)} name={p.name} size={24} />{p.name}</Button>)}
                {!t && !compact && people.length > 8 && <Button size="sm" variant="ghost" {...menuButton('More people', people.slice(8).map((p) => ({ label: p.name, onSelect: () => yes(p.id) })))}>More…</Button>}</div>}
              {t && !people.some((p) => p.name.toLowerCase() === t) && <p className="note quiet" title={`Adds ${text.trim()} as a new person, saved when you press Return or leave the field`}>New person</p>}</>
  return <div className={compact ? 'cluster cluster-compact' : 'cluster'} data-testid={`cluster-${c.id}`}><Faces event={event} faces={c.faces.slice(0, compact ? 1 : 5)} />
    <div className="stack grow" style={{ gap: 'var(--space-2)' }}>{!compact && <p className="note quiet">{plural(c.face_count, 'face')} in {plural(c.segments.length, 'shot')}</p>}{body}</div></div>
}

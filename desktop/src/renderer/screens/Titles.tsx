import { useEffect } from 'react'
import { Button, Icon, Notice, Panel, Picture, PictureButton } from '../components'
import type { Aspect } from '../../player/film'
import { errorText, isActive } from '../../shared/jobs'
import type { ChapterOffers, ClipTitle, Job, Plan, Project, TitleOffer, TitleOffers } from '../../shared/types'
import { act, refresh, useData, useProjectJob, useSettings } from '../app/api'
import { signal } from '../app/signal'
import { bytes, capital } from '../app/words'
import { Downloading, download, useBuiltin, usePainterJob } from './BuiltinAI'

/** Titles the AI thinks of, with a picture each: after every cut without being asked, and for one clip when asked. */

/** Whether the painter waits for memory that another program holds: the AI that thought of the words keeps it for a few minutes. */
const waitsForCard = (paint?: Job) => isActive(paint) && !!paint?.stages.some((s) => s.state === 'running' && s.step === 'waits')
const WAITS = 'Waiting for the graphics card to be free. This can take a few minutes.'

/** What the AI last offered for a film. While pictures are being painted they come in one by one. */
export function useOffers(p: Project): { offers?: TitleOffers | null; thinking?: Job; painting: boolean; waits: boolean } {
  const thinking = useProjectJob(p, 'title'), paint = useProjectJob(p, 'paint'), painting = isActive(paint)
  const offers = useData<TitleOffers | null>(`projects/${p.id}/titles`, { every: painting || isActive(thinking) ? 1500 : undefined })
  const painted = offers?.titles.map((t) => t.theme).join()
  useEffect(() => { void refresh((path) => path === 'titles/themes') }, [painted])  // a new picture has a name there
  return { offers, thinking, painting, waits: waitsForCard(paint) }
}

/** A title as it will look, in its picture. */
export const titlePicture = (t: { text: string; note?: string; theme?: string }, aspect: Aspect) => t.theme && `media://still/?${new URLSearchParams({ theme: t.theme, text: t.text, note: t.note ?? '', ...(aspect !== 'wide' && { aspect }) })}`

export function TitleTile({ title: t, aspect, painting, selected, disabled, onClick, ...rest }: { title: TitleOffer; aspect: Aspect; painting: boolean; selected: boolean; disabled: boolean; onClick: () => void; 'data-testid'?: string }) {
  const coming = painting && !!t.paint
  return <PictureButton className={coming ? 'title-coming' : undefined} chosen={selected} disabled={disabled} title={coming ? 'Its picture is being painted. You can already use it with a ready-made one.' : 'Use this title'} aria-label={[t.text, t.note].filter(Boolean).join(', ')} {...rest} onClick={onClick}>
    <Picture src={titlePicture(t, aspect)} />{coming && <span className="title-wait"><Icon name="suggest" size={16} />Painting…</span>}{selected && <span className="title-chosen"><Icon name="check" size={16} /></span>}</PictureButton>
}

/** A card for every chapter, with words and a picture of its own. They go into the film at once with ready-made pictures, and
 *  get their painted ones together when the last is done. */
export function ChapterCards({ project: p, plan, busy }: { project: Project; plan: Plan; busy: boolean }) {
  const ai = useBuiltin(), thinking = isActive(useProjectJob(p, 'chapters')), job = useProjectJob(p, 'chapters'), paint = useProjectJob(p, 'paint'), painting = isActive(paint)
  const made = useData<ChapterOffers | null>(`projects/${p.id}/chapters`, { every: painting || thinking ? 1500 : undefined })?.cards ?? [], left = painting ? made.filter((c) => c.paint).length : 0
  if (plan.chapters.length < 2) return null
  return <>{left > 0 ? <p className="note quiet" role="status" data-testid="cardsNote">{waitsForCard(paint) ? WAITS : `Painting ${made.length - left + 1} of ${made.length} chapter cards. They change together when the last is done.`}</p>
    : thinking ? <p className="note quiet" role="status" data-testid="cardsNote">Thinking of a card for each chapter…</p>
      : <p className="note muted">Your AI can give every chapter a card with its own words and picture{ai?.painter.downloaded ? ', painted from what’s in it' : ''}.</p>}
    {job?.state === 'failed' && <Notice kind="error">No cards came back: {errorText(job)}.</Notice>}
    <div className="row"><Button size="sm" icon="suggest" disabled={busy || thinking || left > 0} data-testid="chapterCards" onClick={() => act('POST', `projects/${p.id}/chapters`)}>{made.length ? 'Make the cards again' : 'Make a card for each chapter'}</Button></div></>
}

/** What the Titles AI adds, for someone who doesn't have it: there's room for it here, and it can be had with one press. */
export function PaintOffer({ project: p }: { project: Project }) {
  const ai = useBuiltin(), job = usePainterJob(), allowed = useSettings()?.allow_downloads !== false
  if (!ai?.painter.fits || ai.painter.downloaded) return null
  if (job) return <div className="paint-offer" data-testid="paintOffer"><p className="note muted">SimpleCut will paint titles for this film when the Titles AI is here.</p><Downloading job={job} /></div>
  return <div className="paint-offer" data-testid="paintOffer"><p className="type-control-label">Pictures painted for this film</p>
    <p className="note muted">Get the Titles AI, and SimpleCut paints titles from what’s in your film. It runs on this computer, like the rest.</p>
    {ai.painter.problem && <p className="note muted">{capital(ai.painter.problem)}</p>}
    <div className="row"><Button size="sm" icon="import" disabled={!allowed} title={allowed ? undefined : 'Downloads are turned off in Settings › Privacy'} data-testid="getPainter" onClick={() => download({ painter: true, film: p.id })}>Download {bytes(ai.painter.bytes - ai.painter.here)}</Button></div></div>
}

const KEY = 'titlesPutAway'
const away = signal<Record<string, number>>(JSON.parse(localStorage.getItem(KEY) ?? '{}') as Record<string, number>)
const putAway = (film: string, at: number) => { const all = Object.fromEntries([...Object.entries(away.get()).filter(([k]) => k !== film).slice(-50), [film, at]]); localStorage.setItem(KEY, JSON.stringify(all)); away.set(all) }

/** Beside the storyboard: titles to open the film with. Choosing another one changes it; "Not now" puts them away until the next cut. */
export function TitleIdeas({ project: p, title, busy, onUse }: { project: Project; title?: ClipTitle; busy: boolean; onUse: (t: TitleOffer) => Promise<void> }) {
  const { offers, thinking, painting, waits } = useOffers(p), hidden = away.use()[p.id], asking = isActive(thinking)
  const mine = offers && offers.chapter === 0 && offers.index === 0 ? offers : null, ideas = mine?.titles ?? [], opening = title?.place === 'opening'
  const chosen = (t: TitleOffer) => opening && title.text === t.text && title.theme === t.theme
  if (asking && !ideas.length) return <Panel title="Titles for this film" icon="title" data-testid="titleIdeas"><p className="note quiet" role="status">Thinking of titles from what’s in your film…</p></Panel>
  if (!mine ? opening : hidden === mine.at) return null
  if (!ideas.length) return <Panel title="A title to open with" icon="title" data-testid="titleIdeas"><p className="note muted">SimpleCut can think of titles from what’s in your film.</p>
    {thinking?.state === 'failed' && <Notice kind="error">No titles came back. Is the AI on?</Notice>}
    <div className="row"><Button size="sm" icon="suggest" data-testid="ideasSuggest" onClick={() => act('POST', `projects/${p.id}/titles`, { chapter: 0, index: 0 })}>Suggest titles</Button></div><PaintOffer project={p} /></Panel>
  const left = painting ? ideas.filter((t) => t.paint).length : 0
  return <Panel title="Titles for this film" icon="title" data-testid="titleIdeas">
    <p className="note quiet" role="status" data-testid="titleIdeasNote">{left && waits ? WAITS : left ? `Painting ${ideas.length - left + 1} of ${ideas.length}. You can go on editing.` : opening ? 'Choose another one any time.' : 'Choose one to open the film with.'}</p>
    <div className="title-tiles">{ideas.map((t, i) => <TitleTile key={i} title={t} aspect={p.aspect} painting={painting} selected={chosen(t)} disabled={busy} data-testid={`openWith-${i}`} onClick={() => { if (!chosen(t)) void onUse(t) }} />)}</div>
    <PaintOffer project={p} />
    <div className="row"><Button size="sm" icon="suggest" disabled={asking || painting} data-testid="ideasAgain" onClick={() => act('POST', `projects/${p.id}/titles`, { chapter: 0, index: 0 })}>{asking ? 'Thinking…' : 'Think again'}</Button>
      <Button size="sm" variant="ghost" data-testid="ideasAway" onClick={() => putAway(p.id, mine!.at)}>{opening ? 'Done' : 'Not now'}</Button></div>
  </Panel>
}

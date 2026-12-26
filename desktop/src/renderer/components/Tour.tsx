import { type ReactNode, useEffect, useRef, useState } from 'react'
import { Button } from '.'

/** One page of a tour. `next` renames the button that goes on, and `quiet` keeps it plain when the page has a main
 * button of its own. */
export interface TourPage { id: string; title: ReactNode; body: ReactNode; picture: ReactNode; /** The words above the picture instead of beside it. */ wide?: boolean; next?: string; quiet?: boolean }

/** Pages to step through, one thing on each: the introduction, and later what's new in a version. */
export function Tour({ label, pages, skip, onDone }: { label: string; pages: TourPage[]; skip: string; onDone: () => void }) {
  const [at, setAt] = useState(0), title = useRef<HTMLHeadingElement>(null), moved = useRef(false)
  const page = pages[Math.min(at, pages.length - 1)]!, last = at >= pages.length - 1
  const to = (n: number) => { if (n >= 0 && n < pages.length) { moved.current = true; setAt(n) } }
  useEffect(() => { if (moved.current) title.current?.focus() }, [at])  // so that VoiceOver reads the new page
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || (e.target as HTMLElement).closest('[role=radiogroup], input, textarea, select, dialog, [role=menu], [popover]')) return
      if (e.key === 'ArrowRight') to(at + 1)
      if (e.key === 'ArrowLeft') to(at - 1)
    }
    addEventListener('keydown', key)
    return () => removeEventListener('keydown', key)
  })
  return <main className="tour" aria-label={label} data-testid="tour" data-page={page.id}><div className="drag-strip" />
    <div className="tour-scroll"><div key={page.id} className={`tour-page${page.wide ? ' tour-wide' : ''}`}>
      <header><h1 ref={title} tabIndex={-1} className={page.wide ? 'type-display' : 'type-question'}>{page.title}</h1><div className="tour-body lead muted">{page.body}</div></header>
      <div className="tour-picture">{page.picture}</div>
    </div></div>
    <footer className="tour-foot">
      <div className="row">{at > 0 && <Button data-testid="tourBack" onClick={() => to(at - 1)}>Back</Button>}{!last && <Button variant="ghost" data-testid="tourSkip" onClick={onDone}>{skip}</Button>}</div>
      <div className="tour-dots" role="img" aria-label={`Page ${at + 1} of ${pages.length}`}>{pages.map((p, i) => <span key={p.id} className={i === at ? 'tour-here' : undefined} />)}</div>
      <div className="row tour-end"><Button variant={page.quiet || last ? 'neutral' : 'primary'} data-testid="tourNext" onClick={() => last ? onDone() : to(at + 1)}>{page.next ?? (last ? 'Done' : 'Next')}</Button></div>
    </footer>
  </main>
}

import { useEffect, useRef } from 'react'
import { Button, MenuHost, Sheet, Toast } from '../components'
import { toast } from './api'
import { question } from './state'

/** What any view can bring up: a menu, a question, and the last thing that went wrong. One set per window. */
export function Hosts() {
  const q = question.use()
  const message = toast.use()
  const place = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!message) return
    place.current?.showPopover()
    const t = setTimeout(() => toast.set((now) => now === message ? null : now), 6000)
    return () => clearTimeout(t)
  }, [message])
  // Words cut short to fit say the rest on hover, wherever they are.
  useEffect(() => {
    const tell = (e: PointerEvent) => {
      const el = (e.target as Element).closest<HTMLElement>('.clip-text, .two-lines, .lane > span, .part span')
      if (!el || (el.title && !el.dataset.short)) return
      const short = el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 2
      if (short && !el.parentElement?.closest('[title]')) { el.title = el.textContent ?? ''; el.dataset.short = 'true' } else if (el.dataset.short) { el.removeAttribute('title'); delete el.dataset.short }
    }
    document.addEventListener('pointerover', tell)
    return () => document.removeEventListener('pointerover', tell)
  }, [])
  const reply = (yes: boolean) => { const was = question.get(); question.set(null); was?.answer(yes) }
  return <>
    <Sheet open={!!q} onClose={() => { if (question.get()) reply(false) }} title={q?.title ?? ''} note={q?.note} width={480}
      actions={<><Button onClick={() => reply(false)}>{q?.cancel ?? 'Cancel'}</Button><Button variant={q?.danger ? 'danger' : 'primary'} data-testid={q?.id ?? 'confirmAction'} onClick={() => reply(true)}>{q?.action}</Button></>} />
    <MenuHost />
    {message && <div ref={place} className="toast-place" popover="manual"><Toast data-testid={location.hash.startsWith('#settings') ? 'settingsError' : 'errorToast'} onDismiss={() => toast.set(null)}>{message}</Toast></div>}
  </>
}

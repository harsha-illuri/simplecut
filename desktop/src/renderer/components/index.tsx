import { type ButtonHTMLAttributes, type CSSProperties, type InputHTMLAttributes, type KeyboardEvent, type MouseEvent, type ReactNode, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { type IconName, icons } from '../design/icons'

/**
 * The closed set (DESIGN.md, docs/design/components.md). Every screen is built from these and
 * nothing else; what's missing is added here first, for both themes, then used. Underneath are the browser's own
 * controls, so keyboard and VoiceOver come from the platform.
 */

const cx = (...c: (string | false | undefined | null)[]) => c.filter(Boolean).join(' ')
type Press = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children' | 'onChange'>
interface Children { children?: ReactNode }
/** What tests find a control by; the same names as the first app's accessibility identifiers. */
interface Id { 'data-testid'?: string }

// MARK: Actions

/** A line icon in the color of the text around it. Give `label` only when it stands alone, outside a button. */
export function Icon({ name, size = 20, label }: { name: IconName; size?: number; label?: string }) {
  return <svg className="icon" width={size} height={size} viewBox="0 0 20 20" role={label ? 'img' : undefined} aria-label={label}
    aria-hidden={label ? undefined : true} dangerouslySetInnerHTML={{ __html: icons[name] }} />
}

/** The working mark. */
export function Mark({ size = 28 }: { size?: number }) {
  return <svg className="logo-mark" width={size} height={size} viewBox="0 0 28 28" aria-hidden><path d="M8 4h8.9L11 24H8a7 7 0 0 1-7-7v-6a7 7 0 0 1 7-7zM20 4a7 7 0 0 1 7 7v6a7 7 0 0 1-7 7h-5.900L20 4z" fill="currentColor" /></svg>
}

export type Variant = 'primary' | 'solid' | 'neutral' | 'ghost' | 'danger'
type Size = 'sm' | 'md' | 'lg'

/** A labelled action: say exactly what happens. One `primary` per area. `flush` lines a ghost button's words up with
 * the margin on that side, since nothing shows where its own edge is. */
export function Button({ variant = 'neutral', size = 'md', icon, wide, flush, children, className, ...rest }: Press & { variant?: Variant; size?: Size; icon?: IconName; wide?: boolean; flush?: boolean | 'end'; children: ReactNode }) {
  return <button type="button" {...rest} className={cx('btn', `btn-${size}`, `v-${variant}`, wide && 'btn-wide', flush && (flush === 'end' ? 'btn-flush-end' : 'btn-flush'), className)}>{icon && <Icon name={icon} />}<span className="clip-text">{children}</span></button>
}

/** A round button for actions people know by picture. The label is its tooltip and what VoiceOver reads. */
export function IconButton({ icon, label, variant = 'neutral', size = 'md', className, ...rest }: Press & { icon: IconName; label: string; variant?: Variant; size?: Size }) {
  return <button type="button" title={label} {...rest} aria-label={label} className={cx('iconbtn', `iconbtn-${size}`, `v-${variant}`, className)}><Icon name={icon} /></button>
}

/** One setting that is on or off, yellow when on: Lock, Snap to beat. */
export function ToggleButton({ on, onChange, icon, onLabel, children, ...rest }: Press & { on: boolean; onChange: (on: boolean) => void; icon?: IconName; onLabel?: string; children: ReactNode }) {
  return <Button {...rest} size="sm" variant={on ? 'primary' : 'neutral'} icon={icon} aria-pressed={on} onClick={() => onChange(!on)}>{on && onLabel ? onLabel : children}</Button>
}

// MARK: Inputs

/** Arrow keys move along a group of options and choose, as the Mac's own radio buttons do. */
function arrows(e: KeyboardEvent<HTMLElement>) {
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key]
  if (!step) return
  const all = [...e.currentTarget.querySelectorAll<HTMLButtonElement>('[role=radio]:not(:disabled)')]
  const next = all[(all.indexOf(document.activeElement as HTMLButtonElement) + step + all.length) % all.length]
  e.preventDefault()
  next?.focus()
  next?.click()
}

export interface Option<T> { value: T; label: string; note?: string }

/** Two to four short options, one always chosen. */
export function SegmentedControl<T extends string | number>({ label, options, value, onChange, ...rest }: Id & { label: string; options: Option<T>[]; value: T; onChange: (v: T) => void }) {
  return <div className="seg" role="radiogroup" aria-label={label} onKeyDown={arrows} {...rest}>
    {options.map((o) => <button key={o.value} type="button" role="radio" aria-checked={o.value === value} tabIndex={o.value === value ? 0 : -1} data-testid={rest['data-testid'] && `${rest['data-testid']}-${o.value}`}
      className="seg-item" onClick={() => onChange(o.value)}>{o.label}</button>)}
  </div>
}

/** One of a few options that each need more room or a line of explanation. */
export function OptionRows<T extends string | number>({ label, options, value, onChange, ...rest }: Id & { label: string; options: Option<T>[]; value: T | null; onChange: (v: T) => void }) {
  return <div className="stack" style={{ gap: 'var(--space-2)' }} role="radiogroup" aria-label={label} onKeyDown={arrows} {...rest}>
    {options.map((o, i) => <button key={o.value} type="button" role="radio" aria-checked={o.value === value} tabIndex={o.value === value || (value === null && i === 0) ? 0 : -1}
      className="option" onClick={() => onChange(o.value)}>
      <span className="grow"><span className="option-name">{o.label}</span>{o.note && <span className="note muted">{o.note}</span>}</span>
      {o.value === value && <Icon name="check" />}
    </button>)}
  </div>
}

type Typing = Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'value' | 'size'>
interface FieldProps { label: string; hideLabel?: boolean; value: string; onChange: (v: string) => void; attention?: boolean }

/** One line of text. `attention` turns it yellow while the film waits for an answer. */
export function TextField({ label, hideLabel, value, onChange, attention, icon, ...rest }: Typing & FieldProps & { icon?: IconName }) {
  const id = useId()
  return <div className="field">
    <label htmlFor={id} className={hideLabel ? 'visually-hidden' : 'label'}>{label}</label>
    <div className={cx(icon && 'with-icon')}>
      {icon && <Icon name={icon} />}
      <input id={id} type="text" placeholder=" " {...rest} value={value} onChange={(e) => onChange(e.target.value)} className={cx('input', attention && 'input-attention')} />
    </div>
  </div>
}

/** Several lines of text: the brief, a note. */
export function TextArea({ label, hideLabel, value, onChange, attention, placeholder = ' ', rows = 4, onBlur, ...rest }: Id & FieldProps & { onBlur?: () => void } & { placeholder?: string; rows?: number }) {
  const id = useId()
  return <div className="field">
    <label htmlFor={id} className={hideLabel ? 'visually-hidden' : 'label'}>{label}</label>
    <textarea id={id} {...rest} onBlur={onBlur} rows={rows} placeholder={placeholder} value={value} onChange={(e) => onChange(e.target.value)} className={cx('input', 'area', attention && 'input-attention')} />
  </div>
}

/** A value people judge by feel. `onCommit` runs when it's let go; a double-click goes back to `origin`. */
export function Slider({ label, hideLabel, min = 0, max = 100, step = 1, value, format, origin, onChange, onCommit, disabled, ...rest }: Id & { origin?: number; disabled?: boolean; label: string; hideLabel?: boolean; min?: number; max?: number; step?: number; value: number; format?: (v: number) => string; onChange: (v: number) => void; onCommit?: (v: number) => void }) {
  const id = useId()
  const commit = () => onCommit?.(value)
  const back = origin === undefined ? undefined : () => { onChange(origin); onCommit?.(origin) }
  return <div className="slider" onDoubleClick={back} title={back && 'Double-click to put it back'}>
    <label htmlFor={id} className={hideLabel ? 'visually-hidden' : 'muted'}>{label}</label>
    <input id={id} {...rest} disabled={disabled} type="range" min={min} max={max} step={step} value={value} aria-valuetext={format?.(value)} onChange={(e) => onChange(Number(e.target.value))} onPointerUp={commit} onKeyUp={commit} />
    {format && <span className="slider-value time">{format(value)}</span>}
  </div>
}

/** On or off, with its words beside it; also the switch in Settings. */
export function Checkbox({ label, hideLabel, checked, onChange, disabled, ...rest }: { label: string; hideLabel?: boolean; checked: boolean; onChange: (on: boolean) => void; disabled?: boolean; 'data-testid'?: string }) {
  return <label className="check">
    <input type="checkbox" {...rest} checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
    <Icon name="check" size={16} />
    <span className={cx(hideLabel && 'visually-hidden')}>{label}</span>
  </label>
}

/** A choice from a longer list. */
export function Select<T extends string>({ label, options, value, onChange, disabled, ...rest }: Id & { label: string; options: Option<T>[]; value: T; onChange: (v: T) => void; disabled?: boolean }) {
  return <select {...rest} className="select" aria-label={label} title={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value as T)}>
    <button type="button"><span className="clip-text block">{options.find((o) => o.value === value)?.label}</span></button>
    {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
  </select>
}

/** A number changed one step at a time. */
export function Stepper({ label, value, min, max, step = 1, format = String, onChange, ...rest }: Id & { label: string; value: number; min: number; max: number; step?: number; format?: (v: number) => string; onChange: (v: number) => void }) {
  const to = (v: number) => onChange(Math.min(max, Math.max(min, Math.round(v / step) * step)))
  return <div className="stepper" role="group" aria-label={label} {...rest}>
    <IconButton size="sm" icon="minus" label={`Less: ${label}`} disabled={value <= min} onClick={() => to(value - step)} />
    <output>{format(value)}</output>
    <IconButton size="sm" icon="plus" label={`More: ${label}`} disabled={value >= max} onClick={() => to(value + step)} />
  </div>
}

/** Where people say what they want in their own words. `compact` sits under the storyboard, and Return sends it. */
export function Composer({ label, compact, value, onChange, placeholder, action, onSend, children, disabled, ...rest }: Id & Children & { disabled?: boolean; label: string; compact?: boolean; value: string; onChange: (v: string) => void; placeholder?: string; action?: ReactNode; onSend?: () => void }) {
  const id = useId()
  return <div className={cx('composer', compact && 'composer-compact')}>
    <label htmlFor={id} className="visually-hidden">{label}</label>
    {compact
      ? <input id={id} {...rest} disabled={disabled} type="text" value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) onSend?.() }} />
      : <textarea id={id} {...rest} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />}
    <div className="composer-row">{children}{!compact && <span className="grow" />}{action}</div>
  </div>
}

// MARK: Containers

/** The only container. `nested` for a card inside one, never deeper. `proposal` outlines what SimpleCut suggests. */
export function Panel({ title, icon, note, nested, proposal, actions, children, style, className, ...rest }: Id & Children & { className?: string } & { title?: string; icon?: IconName; note?: string; nested?: boolean; proposal?: boolean; actions?: ReactNode; style?: CSSProperties }) {
  return <section className={cx('panel', nested && 'panel-nested', proposal && 'panel-proposal', className)} style={style} {...rest}>
    {title && <h2 className="panel-title">{icon && <Icon name={icon} />}{title}</h2>}
    {note && <p className="panel-note">{note}</p>}
    {children}
    {actions && <div className="panel-actions">{actions}</div>}
  </section>
}

/** A question or a form over the window; Escape closes it. Actions sit at the bottom right, the primary one last, and
 * Return in a field of one line does what that one does (`onSubmit`). */
export function Sheet({ open, onClose, onSubmit, title, note, before, actions, width, children, ...rest }: Id & Children & { /** What must be read before pressing the buttons: it stays beside them while the rest scrolls. */ before?: ReactNode; onSubmit?: () => void; open: boolean; onClose: () => void; title: string; note?: string; actions: ReactNode; width?: number }) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const d = ref.current!
    if (open && !d.open) {
      d.showModal()
      // A part that scrolls takes the focus before the fields in it do.
      if (document.activeElement?.matches('.sheet-body')) d.querySelector<HTMLElement>('.sheet-body :is(input, textarea, select, button):not(:disabled)')?.focus()
    }
    if (!open && d.open) d.close()
  }, [open])
  return <dialog ref={ref} className="sheet" aria-labelledby={id} onClose={onClose} style={{ width }} {...rest}
    onKeyDown={(e) => { if (e.key === 'Enter' && !e.defaultPrevented && !e.nativeEvent.isComposing && (e.target as HTMLElement).matches('input:not([type=checkbox])')) { e.preventDefault(); onSubmit?.() } }}>
    {open && <section className="panel">
      <h2 id={id} className="panel-title clip-text">{title}</h2>
      {note && <p className="panel-note">{note}</p>}
      <div className="sheet-body">{children}</div>
      {before}
      <div className="sheet-actions">{actions}</div>
    </section>}
  </dialog>
}

/** Something that takes over the app until it's closed, with the X or Escape. Show it to open it. */
export function Overlay({ title, className, onClose, children, ...rest }: Id & Children & { title: string; className?: string; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null), id = useId()
  useEffect(() => { const d = ref.current!; if (!d.open) { d.showModal(); d.focus() } }, [])
  // Leaving a field saves it, so leave it before it's gone.
  const leave = () => { if (ref.current?.contains(document.activeElement)) (document.activeElement as HTMLElement).blur() }
  return <dialog ref={ref} tabIndex={-1} className={cx('overlay dense', className)} aria-labelledby={id} onCancel={(e) => { if (e.target === e.currentTarget) leave() }} onClose={(e) => { if (e.target === e.currentTarget) onClose() }} {...rest}>
    <header className="overlay-head"><h2 id={id} className="type-control-label grow clip-text">{title}</h2><IconButton size="sm" icon="close" label="Close (Esc)" data-testid="closeOverlay" onClick={() => { leave(); ref.current?.close() }} /></header>
    <div className="overlay-body">{children}</div>
  </dialog>
}

/** A panel that opens from its button and closes when you click elsewhere. The one place with a shadow. */
export function Popover({ label, trigger, children, ...rest }: Id & Children & { label: string; trigger: (props: { popoverTarget: string; style: CSSProperties }) => ReactNode }) {
  const id = useId()
  const anchor = `--p${id.replace(/\W/g, '')}`
  return <>
    {trigger({ popoverTarget: id, style: { anchorName: anchor } as CSSProperties })}
    <div {...rest} id={id} popover="auto" role="dialog" aria-label={label} className="popover panel" style={{ positionAnchor: anchor } as CSSProperties}>{children}</div>
  </>
}

export type MenuEntry = { label: string; onSelect: () => void; icon?: IconName; danger?: boolean; disabled?: boolean; checked?: boolean; 'data-testid'?: string } | { heading: string } | null
interface OpenMenu { x: number; y: number; right?: number; label: string; items: MenuEntry[]; within: Element; from: HTMLElement | null }
let showMenu: (m: OpenMenu | null) => void = () => {}

/** Open a menu where the mouse is: `onContextMenu={(e) => menuAt(e, 'Clip', [...])}`. `null` draws a gap. */
export function menuAt(e: { clientX: number; clientY: number; currentTarget: Element; preventDefault: () => void; stopPropagation: () => void }, label: string, items: MenuEntry[]): void {
  e.preventDefault()
  e.stopPropagation()
  const box = e.currentTarget.getBoundingClientRect()  // the keyboard's menu key has no place of its own
  const [x, y] = e.clientX || e.clientY ? [e.clientX, e.clientY] : [box.left + 12, box.bottom - 12]
  showMenu({ x, y, label, items, within: e.currentTarget.closest('dialog') ?? document.body, from: document.activeElement as HTMLElement })
}

/** A button's props that make it open a menu under itself. */
export function menuButton(label: string, items: MenuEntry[]): Press {
  return { 'aria-haspopup': 'menu', onClick: (e) => {
    const b = e.currentTarget.getBoundingClientRect()
    showMenu({ x: b.left, y: b.bottom + 8, right: b.right, label, items, within: e.currentTarget.closest('dialog') ?? document.body, from: e.currentTarget })
  } }
}

/** Draws whichever menu is open. One per window. */
export function MenuHost() {
  const [menu, set] = useState<OpenMenu | null>(null)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => { showMenu = set; return () => { showMenu = () => {} } }, [])
  useLayoutEffect(() => {
    const el = ref.current
    if (!menu || !el) return
    el.showPopover()
    const { width, height } = el.getBoundingClientRect()
    const left = menu.right !== undefined && menu.x + width > innerWidth - 8 ? menu.right - width : menu.x
    el.style.left = `${Math.max(8, Math.min(left, innerWidth - width - 8))}px`
    el.style.top = `${Math.max(8, menu.y + height > innerHeight - 8 ? menu.y - height - (menu.right === undefined ? 0 : 60) : menu.y)}px`
    el.querySelector<HTMLElement>('[role^=menuitem]:not(:disabled)')?.focus()
  }, [menu])
  // It was placed for the window as it was.
  useEffect(() => { const shut = () => set(null); addEventListener('resize', shut); return () => removeEventListener('resize', shut) }, [])
  if (!menu) return null
  const close = () => { set(null); menu.from?.focus() }
  return createPortal(<div ref={ref} className="menu" role="menu" aria-label={menu.label} popover="auto" onToggle={(e) => { if (e.newState === 'closed') set((now) => now === menu ? null : now) }}
    onKeyDown={(e) => {
      e.stopPropagation()
      if (e.key === 'Escape' || e.key === 'Tab') { e.preventDefault(); close(); return }
      const step = { ArrowDown: 1, ArrowUp: -1 }[e.key]
      if (!step) return
      e.preventDefault()
      const all = [...e.currentTarget.querySelectorAll<HTMLElement>('[role^=menuitem]:not(:disabled)')]
      all[(all.indexOf(document.activeElement as HTMLElement) + step + all.length) % all.length]?.focus()
    }}>
    {menu.items.map((it, i) => it === null ? <div key={i} className="menu-gap" role="separator" /> : 'heading' in it ? <div key={i} className="menu-heading note quiet" role="presentation">{it.heading}</div>
      : <button key={i} type="button" role={it.checked === undefined ? 'menuitem' : 'menuitemradio'} aria-checked={it.checked} disabled={it.disabled} data-testid={it['data-testid']} className={cx('menu-item', it.danger && 'menu-danger')}
        onClick={(e) => { e.stopPropagation(); close(); it.onSelect() }}>{it.icon && <Icon name={it.icon} />}<span className="grow">{it.label}</span>{it.checked && <Icon name="check" size={16} />}</button>)}
  </div>, menu.within)
}

/** A short fact that can't be clicked. */
export function Tag({ tone = 'neutral', children }: Children & { tone?: 'neutral' | 'proposal' | 'selected' }) {
  return <span className={cx('tag', tone !== 'neutral' && `tag-${tone}`)}>{children}</span>
}

const NOTICE = { info: 'info', warning: 'warning', error: 'warning', success: 'check' } as const
/** An error or a blocker in one line, with what to do about it. Yellow when it waits for the person. */
export function Notice({ kind = 'info', actions, children, ...rest }: Id & Children & { kind?: keyof typeof NOTICE; actions?: ReactNode }) {
  return <div className={cx('notice', `notice-${kind}`)} role={kind === 'error' ? 'alert' : 'status'} {...rest}><Icon name={NOTICE[kind]} /><p className="grow">{children}</p>{actions}</div>
}

/** A calm empty page: an icon, a title, one line, one button. */
export function EmptyState({ icon, title, action, children, ...rest }: Id & Children & { icon: IconName; title: string; action?: ReactNode }) {
  return <div className="empty" {...rest}><Icon name={icon} size={40} /><h2 className="type-panel-title">{title}</h2>{children && <p>{children}</p>}{action}</div>
}

/** The last thing that went wrong, until it goes away by itself. */
export function Toast({ onDismiss, children, ...rest }: Id & Children & { onDismiss: () => void }) {
  return <div className="toast" role="alert"><Icon name="warning" /><span {...rest}>{children}</span><IconButton variant="ghost" size="sm" icon="close" label="Dismiss" onClick={onDismiss} /></div>
}

/** A line that opens to show more. */
export function More({ label, children }: Children & { label: string }) {
  return <details className="more"><summary><Icon name="chevron-right" size={16} />{label}</summary>{children}</details>
}

// MARK: Status

export type Dot = 'ready' | 'working' | 'attention' | 'idle' | 'trouble'

/** A dot and a word, so color never says it alone. On a picture it sits on a dark capsule in both themes. */
export function Status({ dot, onPicture, children, ...rest }: Id & Children & { dot: Dot; onPicture?: boolean }) {
  return <span className={cx('status', onPicture ? 'status-on-picture' : `status-${dot}`)} {...rest}><span className={`dot dot-${dot}`} />{children}</span>
}

/** Which computer is doing the work, and how it's getting on. */
export function StatusRow({ name, state, dot = 'idle' }: { name: string; state: string; dot?: Dot }) {
  return <span className="status-row"><span className={`dot dot-${dot}`} /><span className="grow clip-text">{name}</span>{' '}<span className="quiet">{state}</span></span>
}

/** A picture that is chosen with a press. */
export function PictureButton({ children, className, chosen, ...rest }: Press & { children: ReactNode; chosen: boolean }) {
  return <button type="button" {...rest} aria-pressed={chosen} className={cx('title-tile', className)}><span className="pic">{children}</span></button>
}

/** Something in a panel that opens more about it, such as its status rows. */
export function PressRow({ children, className, ...rest }: Press & { children: ReactNode }) {
  return <button type="button" {...rest} className={cx('press-row', className)}>{children}</button>
}

/** Progress without its words, for rows. `label` is for VoiceOver. */
export function Meter({ label, value, ...rest }: Id & { label: string; value: number }) {
  return <div {...rest} className="meter" role="progressbar" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}><div style={{ width: `${value}%` }} /></div>
}

/** Work with a known end. The label says what is happening now. */
export function ProgressBar({ label, value }: { label: string; value: number }) {
  return <div className="progress"><div className="progress-words"><span>{label}</span><span className="time">{Math.round(value)}%</span></div><Meter label={label} value={value} /></div>
}

export function ProgressRing({ label, value, size = 20 }: { label: string; value: number; size?: number }) {
  return <div className="ring" role="progressbar" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100} style={{ width: size, height: size, '--at': `${value}%` } as CSSProperties} />
}

export type StepState = 'done' | 'working' | 'waiting' | 'failed'
const STEP_WORDS = { done: 'done', working: 'working on it', waiting: 'not yet', failed: 'failed' }
/** One video's analysis as small icons, each with its words on hover. */
export interface Step { name: string; icon: IconName; state: StepState; words?: string }
const stepWords = (s: Step): string => `${s.name} ${s.words ?? STEP_WORDS[s.state]}`
export function StepStrip({ steps }: { steps: Step[] }) {
  const words = steps.map(stepWords)
  return <span className="steps" role="img" aria-label={words.join(', ')}>
    {steps.map((s, i) => <span key={s.name} className={`step step-${s.state}`} title={words[i]}><Icon name={s.state === 'failed' ? 'warning' : s.icon} size={16} />{s.state === 'working' && <span className="dot dot-working" />}</span>)}
  </span>
}

// MARK: Navigation

export interface Stage { id: string; label: string; mark?: 'done' | 'attention' | 'working'; title?: string; disabled?: boolean }
const MARK_WORDS = { done: 'done', attention: 'needs you', working: 'working' }

/** The top of every screen inside a film: where you are, its stages, and what you can do here. */
export function AppBar({ title, note, stages, stage, onStage, onBack, backId, backLabel = 'Back', children }: Children & { backId?: string; backLabel?: string; title: string; note?: string; stages: Stage[]; stage: string; onStage: (id: string) => void; onBack: () => void }) {
  return <header className="appbar">
    <div className="appbar-side"><IconButton icon="back" label={backLabel} data-testid={backId} onClick={onBack} />
      <div className="appbar-words"><div className="appbar-title clip-text" data-testid="crumbCurrent">{title}</div>{note && <div className="note quiet clip-text">{note}</div>}</div></div>
    <nav className="seg" aria-label="Stages">
      {stages.map((s) => <button key={s.id} type="button" data-testid={`page-${s.id}`} title={s.title} className="seg-item stage" aria-label={s.mark ? `${s.label}, ${MARK_WORDS[s.mark]}` : undefined} disabled={s.disabled} aria-current={s.id === stage ? 'page' : undefined} onClick={() => onStage(s.id)}>
        {s.label}
        {s.mark === 'done' && <Icon name="check" size={16} />}
        {s.mark && s.mark !== 'done' && <span className={`dot dot-${s.mark}`} />}
      </button>)}
    </nav>
    <div className="appbar-side appbar-end">{children}</div>
  </header>
}

/** A place in the sidebar. */
export function NavItem({ icon, current, count, children, ...rest }: Press & { icon: IconName; current?: boolean; count?: string | number; children: ReactNode }) {
  return <button type="button" {...rest} className="nav" aria-current={current ? 'page' : undefined}><Icon name={icon} /><span className="grow clip-text">{children}</span>{count !== undefined && <span className="time">{count}</span>}</button>
}

// MARK: Pictures and rows

/** A picture, or nothing when there is none or it can't be read: the ground behind it shows. */
export function Picture({ src, className }: { src?: string; className?: string }) {
  const [broken, setBroken] = useState<string>()
  return src && src !== broken ? <img src={src} alt="" draggable={false} loading="lazy" className={className} onError={() => setBroken(src)} /> : null
}

/** A film in the library: its own best frame, its name, and what to do next or what has happened. */
export function FilmCard({ image, name, note, time, ...rest }: Press & { image?: string; name: string; note: ReactNode; time?: string }) {
  return <button type="button" {...rest} className="pic film"><Picture src={image} /><span className="scrim" />
    <span className="cap"><span className="cap-name">{name}</span><span className="note"><span>{note}</span><span className="time">{time}</span></span></span></button>
}

/** An answer you pick by picture. What's left out fades but stays. */
export function ChoiceCard({ image, name, note, selected, onChange, ...rest }: Press & { image?: string; name: string; note?: string; selected: boolean; onChange: (on: boolean) => void }) {
  return <button type="button" {...rest} className="pic choice" aria-pressed={selected} onClick={() => onChange(!selected)}><Picture src={image} /><span className="scrim" />
    <span className="cap"><span className="cap-name">{name}</span>{note && <span className="note">{note}</span>}</span>{selected && <span className="mark"><Icon name="check" /></span>}</button>
}

/** A small picture with words beside it. `round` for people; `pending` for something not found yet. */
export function MediaRow({ image, name, note, state, done, pending, round, children, ...rest }: Id & Children & { image?: string; name?: string; note?: string; state?: string; done?: boolean; pending?: boolean; round?: boolean }) {
  return <div className={cx('media', round && 'media-round', pending && 'media-pending')} {...rest}><span className="media-image"><Picture src={image} /></span>
    <div className="grow">{children ?? <><div className="clip-text">{name}</div>{note && <div className="note quiet clip-text">{note}</div>}</>}</div>
    {state && <span className={cx('note', done ? 'accent-text' : 'quiet')}>{state}</span>}</div>
}

/** A line in a list. Numbers go at the right. */
export function ListRow({ selected, children, ...rest }: Press & { selected?: boolean; children: ReactNode }) {
  return <button type="button" role="option" aria-selected={!!selected} {...rest} className="list-row">{children}</button>
}

/** A song: its cover, Play, and Add, which stays yellow once added. */
export function SongTile({ image, title, note, playing, added, loading, license, licenseNote, onPlay, onAdd, children, ...rest }: Id & Children & { license?: string; licenseNote?: string; loading?: boolean; image?: string; title: string; note: string; playing: boolean; added: boolean; onPlay: () => void; onAdd: () => void }) {
  return <div className="song" {...rest}><div className="song-cover">{image ? <Picture src={image} /> : <Icon name="music" size={40} />}
    <div className="song-buttons"><IconButton icon={playing ? 'pause' : 'play'} label={`${playing ? 'Pause' : 'Play'} ${title}`} data-testid={`listenOnline-${title}`} onClick={onPlay} />
      <IconButton variant={added ? 'primary' : 'neutral'} icon={added ? 'check' : 'plus'} label={added ? `${title} is in your music` : `Add ${title}`} data-testid={`addOnline-${title}`} disabled={loading} onClick={onAdd} /></div></div>
    <div><div className="clip-text">{title}</div><div className="row" style={{ flexWrap: 'nowrap' }}><div className="note quiet grow"><div className="clip-text">{note}</div>{license && <div className="clip-text" title={licenseNote}>{license}</div>}</div>{children}</div></div></div>
}

/** Someone's face, round; their initial until there is one. */
export function Face({ image, name = '?', size = 48 }: { image?: string; name?: string; size?: number }) {
  return <span className="face" style={{ width: size, height: size, fontSize: size * 0.4 }}><span aria-hidden>{name.slice(0, 1)}</span><Picture src={image} /></span>
}

/** One video as a picture with its words under it. Double-click or Return opens it. */
export function VideoCard({ image, name, note, time, badge, children, onOpen, ...rest }: Id & Children & { image?: string; name: string; note: string; time?: string; badge?: string; onOpen?: () => void; title?: string; onContextMenu?: (e: MouseEvent<HTMLElement>) => void }) {
  return <div role="button" tabIndex={0} {...rest} className="video" onDoubleClick={onOpen} onKeyDown={(e) => { if (e.key === 'Enter') onOpen?.() }}>
    <span className="pic video-picture"><Picture src={image} />{badge && <span className="mark mark-sm mark-quiet" title={badge}><Icon name="film" size={16} label={badge} /></span>}{time && <span className="video-time">{time}</span>}</span>
    <span className="video-words"><span className="clip-text">{name}</span>{note && <span className="note quiet clip-text">{note}</span>}{children}</span></div>
}

// MARK: Editing

/** Points per second on the storyboard: one scale for the whole board. */
export const STORYBOARD_SCALE = 14

/** A clip on the storyboard, as wide as it is long. */
export function ClipTile({ image, name, time, seconds, locked, flagged, selected, change, scale = STORYBOARD_SCALE, ...rest }: Press & { image?: string; name: string; time: string; seconds: number; locked?: boolean; flagged?: boolean; selected?: boolean; change?: string; scale?: number }) {
  const more = [change && `${change}, proposed`, locked && 'locked', flagged && 'your marked moment'].filter(Boolean).join(', ')
  return <button type="button" {...rest} title={`${name} · ${time}`} aria-label={[name, time, more].filter(Boolean).join(', ')} aria-pressed={!!selected} className={cx('pic', 'clip', selected && 'clip-selected', change && 'clip-proposed')} style={{ width: Math.max(64, seconds * scale), flex: 'none' }}>
    <Picture src={image} /><span className="scrim" /><span className="clip-cap"><span className="clip-name grow clip-text">{name}</span>{' '}<span className="clip-time time">{time}</span></span>
    {(locked || flagged) && <span className="mark mark-sm"><Icon name={locked ? 'lock' : 'flag'} size={16} /></span>}
    {' '}{change && <span className="clip-change"><Tag tone="proposal">{change}</Tag></span>}</button>
}

/** A way a clip could look, shown on the clip itself. Press it to use it. */
export function LookTile({ image, name, selected, ...rest }: Press & { image?: string; name: string; selected: boolean }) {
  return <button type="button" role="radio" aria-checked={selected} {...rest} className="look"><span className="pic look-picture"><Picture src={image} />{selected && <span className="mark mark-sm"><Icon name="check" size={16} /></span>}</span><span className="note clip-text">{name}</span></button>
}

/** How the film divides between people and places. */
export function SplitBar({ people, placeName = 'Places', ...rest }: Id & { people: number; placeName?: string }) {
  return <div className="split" {...rest}><div className="progress-words"><span>People {people}%</span><span>{placeName} {100 - people}%</span></div>
    <div className="split-bar" aria-hidden><span style={{ flex: `${people} 1 0` }} /><span style={{ flex: `${100 - people} 1 0` }} /></div></div>
}

/** Playback controls that float over the picture. */
export function Transport({ at, total, playing, small, onPlay, onPrevious, onNext, ...rest }: Id & { /** On a small picture: Play at one end and the time at the other. */ small?: boolean; at: string; total: string; playing: boolean; onPlay: () => void; onPrevious: () => void; onNext: () => void }) {
  if (small) return <div className="transport-small"><IconButton variant="solid" size="lg" icon={playing ? 'pause' : 'play'} label={playing ? 'Pause' : 'Play'} onClick={onPlay} /><span className="float time" {...rest}>{at} of {total}</span></div>
  return <div className="transport"><IconButton variant="ghost" icon="previous" label="Previous clip" onClick={onPrevious} />
    <IconButton variant="solid" size="lg" icon={playing ? 'pause' : 'play'} label={playing ? 'Pause' : 'Play'} onClick={onPlay} />
    <IconButton variant="ghost" icon="next" label="Next clip" onClick={onNext} /><span className="time" {...rest}>{at}<span className="quiet"> of {total}</span></span></div>
}

/** A thin line along the bottom of the picture that shows and sets the place. */
export function Scrubber({ label, value, max, format, onChange, ...rest }: Id & { label: string; value: number; max: number; format: (v: number) => string; onChange: (v: number) => void }) {
  return <input type="range" {...rest} className="scrubber" aria-label={label} aria-valuetext={format(value)} min={0} max={max || 1} step={0.01} value={Math.min(value, max)} style={{ '--at': `${max ? value / max * 100 : 0}%` } as CSSProperties} onChange={(e) => onChange(Number(e.target.value))} />
}

/** A take with the part in use between two yellow handles. Drag one, or use the arrow keys; ⌘ places it freely. */
export function TrimStrip({ length, frames, value: [start, end], snap = 0.5, minimum = 1, fit, onChange, onCommit }: { length: number; frames: (string | undefined)[]; value: [number, number]; snap?: number; minimum?: number
  /** Decides where an edge may go, instead of `snap` and `minimum`. */
  fit?: (edge: 'start' | 'end', to: number, free: boolean) => [number, number]; onChange: (v: [number, number], edge: 'start' | 'end') => void; onCommit?: (v: [number, number]) => void }) {
  const strip = useRef<HTMLDivElement>(null)
  const dragging = useRef<'start' | 'end' | null>(null), last = useRef<[number, number]>([start, end])
  const set = (which: 'start' | 'end', t: number, free: boolean) => {
    const at = free ? t : Math.round(t / snap) * snap
    last.current = fit ? fit(which, t, free) : which === 'start' ? [Math.max(0, Math.min(at, end - minimum)), end] : [start, Math.min(length, Math.max(at, start + minimum))]
    onChange(last.current, which)
  }
  const pc = (t: number) => `${(t / length) * 100}%`
  const release = () => { if (dragging.current) { dragging.current = null; onCommit?.(last.current) } }
  const handle = (which: 'start' | 'end') => {
    const at = which === 'start' ? start : end
    return <button type="button" role="slider" aria-label={`Clip ${which}`} aria-valuemin={0} aria-valuemax={length} aria-valuenow={at} aria-valuetext={`${at.toFixed(1)} seconds`}
      data-testid={which === 'start' ? 'trimStartHandle' : 'trimEndHandle'} className={`handle handle-${which}`} style={{ left: pc(at) }}
      onPointerDown={(e) => { e.preventDefault(); e.currentTarget.focus(); dragging.current = which; last.current = [start, end]; strip.current!.setPointerCapture(e.pointerId) }}
      onKeyDown={(e) => {
        const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key]
        if (step) { e.preventDefault(); e.stopPropagation(); set(which, at + step * snap, fit ? true : e.metaKey || e.ctrlKey); onCommit?.(last.current) }
      }}><span /></button>
  }
  return <div ref={strip} className="trim" onPointerUp={release} onPointerCancel={release}
    onPointerMove={(e) => { if (dragging.current) { const box = strip.current!.getBoundingClientRect(); set(dragging.current, ((e.clientX - box.left) / box.width) * length, e.metaKey || e.ctrlKey) } }}>
    <div className="trim-frames">{frames.map((f, i) => <span key={i}><Picture src={f} /></span>)}</div>
    <div className="trim-off trim-before" style={{ left: 0, width: pc(start) }} /><div className="trim-off trim-after" style={{ left: pc(end), right: 0 }} />
    <div className="trim-on" style={{ left: pc(start), width: pc(end - start) }} />{handle('start')}{handle('end')}</div>
}

/** A clip on a timeline lane; the kind sets its color and height. `wave` is the song's loudness, 0 to 1; `beats` are
 * where its beats fall, in points from its left edge. Press a film clip to select it. */
export function LaneClip({ kind, width, left, image, mark, wave, beats, selected, children, onClick, ...rest }: Press & Children & { kind: 'title' | 'film' | 'sound' | 'music'; width?: string | number; left?: number; image?: string; mark?: IconName; wave?: number[]; beats?: number[]; selected?: boolean }) {
  const look = { className: cx('lane', `lane-${kind}`, selected && 'lane-selected'), style: { width, ...(left === undefined ? {} : { position: 'absolute', left } as const), backgroundImage: kind === 'film' && image ? `url("${image}")` : undefined } }
  const inside = <>
    {wave && <svg viewBox={`0 0 ${wave.length * 6} 40`} preserveAspectRatio="none" aria-hidden><path d={wave.map((v, i) => `M${i * 6 + 3} ${20 - 2 - v * 14}V${20 + 2 + v * 14}`).join('')} /></svg>}
    {beats && <svg aria-hidden><path className="lane-beats" d={beats.map((x) => `M${x.toFixed(1)} 10v20`).join('')} /></svg>}
    {kind !== 'film' && <span>{children}</span>}{mark && <span className="lane-mark"><Icon name={mark} size={16} /></span>}</>
  return onClick ? <button type="button" {...rest} {...look} aria-pressed={!!selected} onClick={onClick}>{inside}</button> : <div {...look} title={rest.title}>{inside}</div>
}

/** The two edges of the selected clip on a timeline: drag one to use more or less of its footage. `onDrag` hears how far
 * the edge went, in points; `onNudge` the arrow keys. */
export function LaneHandles({ left, width, onDrag, onDrop, onNudge }: { left: number; width: number; onDrag: (edge: 'start' | 'end', by: number, free: boolean) => void; onDrop: () => void; onNudge: (edge: 'start' | 'end', by: -1 | 1) => void }) {
  const from = useRef<number | null>(null), drop = () => { if (from.current !== null) { from.current = null; onDrop() } }
  const out = width < 36 ? 12 : 0  // on a short clip they stand outside it, so it can still be pressed
  return <>{(['start', 'end'] as const).map((edge) => <button key={edge} type="button" className={`handle handle-${edge} lane-handle`} style={{ left: edge === 'start' ? left - out : left + width - 12 + out }}
    aria-label={`${edge === 'start' ? 'Start' : 'End'} of the clip`} title={edge === 'start' ? 'Drag to start earlier or later' : 'Drag to end earlier or later'} data-testid={`lane-${edge}`}
    onPointerDown={(e) => { e.preventDefault(); e.currentTarget.focus(); e.currentTarget.setPointerCapture(e.pointerId); from.current = e.clientX }}
    onPointerMove={(e) => { if (from.current !== null) onDrag(edge, e.clientX - from.current, e.metaKey || e.ctrlKey) }} onPointerUp={drop} onPointerCancel={drop}
    onKeyDown={(e) => { const by = ({ ArrowLeft: -1, ArrowRight: 1 } as const)[e.key as 'ArrowLeft']; if (by) { e.preventDefault(); onNudge(edge, by) } }}><span /></button>)}</>
}

/** Another shot that could stand here: press it to use it. */
export function SwapTile({ image, name, ...rest }: Press & { image?: string; name: string }) {
  return <button type="button" {...rest} title={name} className="swap"><span className="pic swap-picture"><Picture src={image} /></span><span className="two-lines note">{name}</span></button>
}

export interface TrackPart { id: string; start: number; end: number; look: 'used' | 'unused' | 'unusable'; label?: string; title: string; best?: [number, number] | null }
export interface TrackFlag { id: string; label: string; start: number; end: number }
/** A whole recording: what the film uses of it, what it can't, the best moments, and the person's marks with their
 * edges to drag. Click it to go there. */
export function RecordingLane({ length, now, parts, flags, selected, onSeek, onSelect, onMove, ...rest }: Id & { length: number; now: number; parts: TrackPart[]; flags: TrackFlag[]; selected: string | null; onSeek: (t: number) => void; onSelect: (id: string | null) => void; onMove: (id: string, edge: 'start' | 'end', t: number) => void }) {
  const lane = useRef<HTMLDivElement>(null), drag = useRef<{ flag: TrackFlag; edge: 'start' | 'end' } | null>(null), [moved, setMoved] = useState<{ id: string; edge: 'start' | 'end'; t: number } | null>(null)
  const pc = (t: number) => `${t / length * 100}%`
  const at = (e: { clientX: number }) => { const b = lane.current!.getBoundingClientRect(); return Math.min(length, Math.max(0, (e.clientX - b.left) / b.width * length)) }
  const fit = (f: TrackFlag, edge: 'start' | 'end', t: number) => Math.round((edge === 'start' ? Math.min(Math.max(0, t), f.end) : Math.min(Math.max(f.start, t), length, f.start + 20)) * 100) / 100
  const drop = () => { if (drag.current && moved) onMove(moved.id, moved.edge, moved.t); drag.current = null; setMoved(null) }
  return <div ref={lane} className="recording-lane" role="group" aria-label="Recording" {...rest} onPointerMove={(e) => { const d = drag.current; if (d) setMoved({ id: d.flag.id, edge: d.edge, t: fit(d.flag, d.edge, at(e)) }) }} onPointerUp={drop} onPointerCancel={drop}
    onClick={(e) => { if (!(e.target as Element).closest('button')) { onSelect(null); onSeek(at(e)) } }}>
    {parts.map((s) => <div key={s.id} className={`part part-${s.look}`} title={s.title} style={{ left: pc(s.start), width: `calc(${pc(s.end - s.start)} - 2px)` }}><span className="clip-text">{s.label}</span></div>)}
    {parts.map((s) => s.best && s.look !== 'unusable' && <div key={`${s.id}best`} className="part-best" title="The AI's best moment here" style={{ left: pc(s.best[0]), width: pc(s.best[1] - s.best[0]) }} />)}
    {flags.map((f) => { const start = moved?.id === f.id && moved.edge === 'start' ? moved.t : f.start, end = moved?.id === f.id && moved.edge === 'end' ? moved.t : f.end, on = selected === f.id
      const handle = (edge: 'start' | 'end') => <button type="button" role="slider" className={`flag-handle flag-${edge}`} style={{ left: pc(edge === 'start' ? start : end) }} aria-label={`Mark ${edge}`} aria-valuemin={0} aria-valuemax={Math.round(length)} aria-valuenow={edge === 'start' ? start : end} aria-valuetext={`${(edge === 'start' ? start : end).toFixed(1)} seconds`}
        data-testid={edge === 'start' ? 'markerStartHandle' : 'markerEndHandle'} onPointerDown={(e) => { e.preventDefault(); drag.current = { flag: f, edge }; lane.current!.setPointerCapture(e.pointerId) }}
        onKeyDown={(e) => { const by = { ArrowLeft: -0.5, ArrowRight: 0.5 }[e.key]; if (by) { e.preventDefault(); e.stopPropagation(); onMove(f.id, edge, fit(f, edge, (edge === 'start' ? start : end) + by)) } }} />
      return <div key={f.id}>{end - start >= 0.05 && <div className={cx('flag-range', on && 'flag-range-on')} style={{ left: pc(start), width: pc(end - start) }} />}
        <button type="button" className="flag" style={{ left: pc(start) }} title={f.label} aria-label={f.label} aria-pressed={on} data-testid={`marker-${f.id}`} onClick={() => { onSelect(f.id); onSeek(start) }}><Icon name="flag" size={16} /></button>
        {on && <>{handle('start')}{handle('end')}</>}</div> })}
    <div className="lane-now" style={{ left: pc(now) }} /></div>
}

/** How much of a recording the film uses, as a thin line. */
export function UseLine({ length, parts }: { length: number; parts: { start: number; end: number }[] }) {
  return <span className="use-line" aria-hidden>{parts.map((s, i) => <span key={i} style={{ left: `${s.start / length * 100}%`, width: `${Math.max(1, (s.end - s.start) / length * 100)}%` }} />)}</span>
}

/** One setting: its name at the left, its control at the right. A `value` (a path, a count) shows under the name; an
 * explanation (`detail`) shows on hover, so the panes stay short. */
export function SettingRow({ title, value, detail, icon, attention, children, ...rest }: Id & Children & { title: string; value?: string; detail?: string; icon?: IconName; attention?: boolean }) {
  return <div className="setting" {...rest}>{icon && <Icon name={icon} />}<div className="grow" title={detail ?? value}><div>{title}</div>{value && <div className={cx('note', attention ? 'accent-text' : 'quiet', 'clip-text')}>{value}</div>}</div>{children}</div>
}

/** What takes up space, as lengths of one bar; the same colors sit by each name in the rows under it. */
export function ShareBar({ label, parts }: { label: string; parts: { name: string; size: number }[] }) {
  return <div className="share" role="img" aria-label={label}>{parts.map((p, i) => p.size > 0 && <span key={p.name} title={p.name} className={`share-${i}`} style={{ flexGrow: p.size }} />)}</div>
}
export function ShareKey({ index }: { index: number }) { return <span className={`share-key share-${index}`} aria-hidden /> }

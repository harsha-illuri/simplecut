import type { ReactNode } from 'react'
import { Button, NavItem, Sheet } from '../components'
import type { Updates } from '../../shared/types'
import { say } from './api'
import { signal } from './signal'
import { here } from './words'

/** "SimpleCut 0.2.0 is available": a line in the sidebar that opens what's new and where to get it. */

export const updates = signal<Updates | null>(null)
const open = signal(false)

export function followUpdates(): void {
  window.desktop.on('updates', updates.set)
  void window.desktop.updates().then(updates.set)
}

/** SimpleCut › Check for Updates… */
export async function checkForUpdates(): Promise<void> {
  if (!await window.desktop.lookForUpdate()) { say("couldn't check for updates. Try again when you're online"); return }
  const now = await window.desktop.updates()
  updates.set(now)
  if (now.found) open.set(true)
  else say(`SimpleCut ${now.current} is the newest version`)
}

const plain = (s: string) => s.replace(/\*\*|__|`/g, '').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').trim()
/** A release's notes: headings, lists and paragraphs, as words only. */
function Notes({ text }: { text: string }) {
  const out: ReactNode[] = []
  let items: string[] = []
  const close = () => { if (items.length) out.push(<ul key={out.length} className="notes">{items.map((x, i) => <li key={i}>{x}</li>)}</ul>); items = [] }
  for (const line of text.replace(/<!--[\s\S]*?-->/g, '').split(/\r?\n/)) {
    const item = /^\s*[-*]\s+(.+)/.exec(line), head = /^#+\s+(.+)/.exec(line)
    if (item) { items.push(plain(item[1]!)); continue }
    if (/^\s+\S/.test(line) && items.length) { items[items.length - 1] += ` ${plain(line)}`; continue }
    close()
    if (head) out.push(<h3 key={out.length} className="type-control-label">{plain(head[1]!)}</h3>)
    else if (line.trim()) out.push(<p key={out.length}>{plain(line)}</p>)
  }
  close()
  return <div className="stack selectable" style={{ gap: 'var(--space-3)' }} data-testid="updateNotes">{out}</div>
}

export function UpdateLine() {
  const v = updates.use()?.found
  return v ? <NavItem icon="import" data-testid="updateAvailable" title={`SimpleCut ${v.version} is available`} onClick={() => open.set(true)}>Update to {v.version}</NavItem> : null
}

export function UpdateSheet() {
  const now = updates.use(), shown = open.use(), v = now?.found
  if (!v) return null
  const close = () => open.set(false)
  return <Sheet open={shown} title={`SimpleCut ${v.version} is available`} note={`You have ${now.current}. Your films and footage stay as they are.`} onClose={close}
    before={<p className="note muted">{here.mac ? 'The download opens in your browser. When it’s done, quit SimpleCut, open the file and drag SimpleCut to Applications. Your Mac may ask you to allow it again in System Settings › Privacy & Security.'
      : here.linux ? <>Quit SimpleCut and run this in a terminal. It’s the command that installed it: <code className="selectable">curl -fsSL https://raw.githubusercontent.com/harsha-illuri/simplecut/main/install.sh | bash</code></>
      : 'The download opens in your browser. When it’s done, quit SimpleCut and open the file.'}</p>}
    actions={<><Button onClick={close}>Not now</Button><Button variant="primary" icon="import" data-testid="downloadUpdate" onClick={() => { void window.desktop.downloadUpdate(); close() }}>{here.linux ? 'Open its page' : 'Download'}</Button></>}>
    <Notes text={v.notes} /></Sheet>
}

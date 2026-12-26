import { QueryClientProvider } from '@tanstack/react-query'
import { type ReactNode, StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import type { RecordingsTarget, SettingsPane } from '../shared/types'
import { follow, queries } from './app/api'
import { followUpdates } from './app/Updates'
import { learnLibrary } from './app/faces'
import { Hosts } from './app/hosts'
import { Main } from './app/Shell'
import { RecordingsWindow } from './screens/Recordings'
import { SettingsWindow } from './screens/Settings'

// One page for all three windows; what follows the # says which.
const [kind, rest = ''] = location.hash.slice(1).split(/\/(.*)/s)
function view(): ReactNode {
  if (kind === 'settings') return <SettingsWindow start={(rest || undefined) as SettingsPane | undefined} />
  if (kind === 'recordings') return <RecordingsWindow target={JSON.parse(decodeURIComponent(rest)) as RecordingsTarget} />
  return <Main />
}

follow()
followUpdates()
learnLibrary()
createRoot(document.getElementById('root')!).render(<StrictMode><QueryClientProvider client={queries}>{view()}<Hosts /></QueryClientProvider></StrictMode>)

import { QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import { follow, queries } from './app/api'
import { followUpdates } from './app/Updates'
import { learnLibrary } from './app/faces'
import { Hosts } from './app/hosts'
import { Main } from './app/Shell'

follow()
followUpdates()
learnLibrary()
createRoot(document.getElementById('root')!).render(<StrictMode><QueryClientProvider client={queries}><Main /><Hosts /></QueryClientProvider></StrictMode>)

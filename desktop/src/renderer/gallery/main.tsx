import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import { MenuHost } from '../components'
import { Gallery } from './Gallery'

createRoot(document.getElementById('root')!).render(<StrictMode><Gallery /><MenuHost /></StrictMode>)

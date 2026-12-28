import { delimiter, join } from 'node:path'
import { defineConfig } from '@playwright/test'

// ffmpeg, where it is on a Mac and where scripts/engine.py puts it on Windows
const tools = process.platform === 'win32' ? [join(import.meta.dirname, 'vendor/ffmpeg')] : ['/opt/homebrew/bin', '/usr/local/bin']
process.env.PATH = [...tools, process.env.PATH].join(delimiter)

export default defineConfig({ testDir: 'tests', globalSetup: './tests/setup.ts', workers: 1, timeout: 15 * 60_000, reporter: 'list' })

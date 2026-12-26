import { defineConfig } from '@playwright/test'

export default defineConfig({ testDir: 'tests', globalSetup: './tests/setup.ts', workers: 1, timeout: 15 * 60_000, reporter: 'list' })

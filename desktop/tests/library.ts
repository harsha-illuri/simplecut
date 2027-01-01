import { execFileSync } from 'node:child_process'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { _electron, type ElectronApplication, expect, type Page } from '@playwright/test'

const desktop = join(import.meta.dirname, '..'), repo = join(desktop, '..')
export const python = join(repo, process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python')

/** What tests start Electron with. On Linux, the screen that xvfb-run makes, even where the
 * desktop has one of its own, and a processor that draws what that screen's graphics card would. */
export const electronArgs = process.platform === 'linux' ? ['--ozone-platform=x11', '--enable-unsafe-swiftshader'] : []

/** The real app and engine over a throwaway library and the synthetic fixtures: never real footage, machines or the internet. */
export class Library {
  app!: ElectronApplication
  page!: Page
  errors: string[] = []
  /** Where to look for a newer version; nowhere unless a test says so. */
  updates = ''
  /** Where Ollama and LM Studio would answer; nowhere unless a test says so, whatever this computer has. */
  apps: Record<string, string> = {}
  readonly root = mkdtempSync(join(tmpdir(), 'simplecut-app-'))
  readonly library = join(this.root, 'library')

  /** An analysed event and a film with a cut (tests/ui_library.py). */
  seed(...options: string[]): this {
    execFileSync(python, [join(repo, 'tests/ui_library.py'), this.library, ...options], { stdio: 'pipe' })
    return this
  }

  /** `welcome`: stay on the introduction an empty library opens with. */
  async launch({ welcome = false } = {}): Promise<Page> {
    const packed = process.env.SIMPLECUT_APP  // the program inside an installable app, which finds the engine by itself
    this.app = await _electron.launch({ ...(packed ? { executablePath: packed, args: electronArgs } : { args: [...electronArgs, '.'] }), cwd: desktop, colorScheme: null, env: { ...process.env, SIMPLECUT_TEST: '1',
      SIMPLECUT_USER_DATA: join(this.root, 'user'), ...(packed ? {} : { SIMPLECUT_ENGINE_DIR: repo }), SIMPLECUT_LIBRARY: this.library, SIMPLECUT_PORT: String(20000 + Math.floor(Math.random() * 29000)),
      SIMPLECUT_CONFIG: join(this.root, 'no-local.toml'), SIMPLECUT_ENDPOINT: 'a-machine-that-is-gone', SIMPLECUT_OPENVERSE_FAKE: '1', SIMPLECUT_UPDATES: this.updates, SIMPLECUT_MODELS_FAKE: '1', SIMPLECUT_LOCAL_APPS: JSON.stringify(this.apps), SIMPLECUT_MEMORY_FAKE: '32', SIMPLECUT_MODELS: join(this.root, 'models'), SIMPLECUT_UITEST_FOOTAGE: join(repo, 'tests/fixtures/media/trip') } as Record<string, string> })
    this.page = await this.app.firstWindow()
    this.watch(this.page)
    if (!welcome) {
      const skip = this.id('tourSkip')
      await skip.or(this.id('sidebarSettings')).first().waitFor({ timeout: 60_000 })
      if (await skip.isVisible()) await skip.click()
    }
    return this.page
  }

  private watch(page: Page): void {
    page.on('console', (m) => { if (m.type() === 'error') this.errors.push(`${m.text()} ${m.location().url}`) })
    page.on('pageerror', (e) => this.errors.push(e.stack || `${e.name}: ${e.message}`))
  }

  /** To a point or two: Windows rounds the smallest window up on a screen at 150%. */
  async size(width: number, height: number, page = this.page): Promise<void> {
    await (await this.app.browserWindow(page)).evaluate((w, [x, y]) => w.setContentSize(x!, y!), [width, height])
    await page.waitForFunction(([x, y]) => Math.abs(innerWidth - x!) <= 2 && Math.abs(innerHeight - y!) <= 2, [width, height])
  }

  async openCut(): Promise<void> {
    await this.id('project-Fixture film').click({ timeout: 60_000 })
    await this.id('page-cut').click()
    await expect(this.id('clip-T001.01')).toBeVisible({ timeout: 15_000 })
  }

  id(name: string, page = this.page) { return page.getByTestId(name).first() }

  async close(): Promise<void> {
    await this.app?.close()
    rmSync(this.root, { recursive: true, force: true })
  }
}

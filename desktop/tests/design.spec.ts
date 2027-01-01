import { mkdirSync, mkdtempSync, readdirSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { _electron, type ElectronApplication, expect, type Page, test } from '@playwright/test'
import { electronArgs } from './library'
import axe from 'axe-core'
// @ts-expect-error plain JavaScript, also run from the command line
import { files, tokens } from '../scripts/design.mjs'

const here = import.meta.dirname
const src = join(here, '../src/renderer')
const pictures = process.env.TOUR ?? join(here, '../test-results/tour')
const userData = mkdtempSync(join(tmpdir(), 'simplecut-'))
const themes = ['dark', 'light'] as const
type Theme = (typeof themes)[number]
type RGBA = [number, number, number, number]

let app: ElectronApplication
let page: Page
const errors: string[] = []
const asked: string[] = []

async function launch() {
  app = await _electron.launch({ args: [...electronArgs, '.'], colorScheme: null, env: { ...process.env, SIMPLECUT_TEST: '1', SIMPLECUT_PAGE: 'gallery', SIMPLECUT_USER_DATA: userData } as Record<string, string> })
  page = await app.firstWindow()
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
  page.on('pageerror', (e) => errors.push(String(e)))
  page.on('request', (r) => asked.push(r.url()))
  await page.reload()
  await page.getByRole('heading', { name: 'Components' }).waitFor()
}
const choose = async (theme: string) => { await page.getByRole('radio', { name: theme, exact: true }).click() }
const themed = async (theme: Theme) => {
  await choose(theme === 'dark' ? 'Dark' : 'Light')
  await page.waitForFunction((t) => matchMedia(`(prefers-color-scheme: ${t})`).matches, theme)
  await page.waitForFunction(() => document.getAnimations().length === 0)
}

test.describe.configure({ mode: 'default' })
test.beforeAll(launch)
test.afterAll(async () => { await app.close() })
test.afterEach(() => { expect(errors.splice(0)).toEqual([]) })

test('styles load from one ordered file, so development looks like the built app', () => {
  const dir = join(import.meta.dirname, '../src/renderer')
  const loads = readdirSync(dir, { recursive: true, encoding: 'utf8' }).filter((f) => /\.tsx?$/.test(f)).flatMap((f) => [...readFileSync(join(dir, f), 'utf8').matchAll(/import '([^']+\.css)'/g)].map((m) => `${f.replaceAll('\\', '/')}: ${m[1]}`))
  expect(loads.sort()).toEqual(['gallery/main.tsx: ./styles.css', 'main.tsx: ./styles.css'])
})

test('tokens and icons are what the design says', () => {
  for (const [name, make] of Object.entries(files as Record<string, () => string>)) expect(readFileSync(join(src, 'design', name), 'utf8'), `${name}: run pnpm design`).toBe(make())
})

const colorOf = (hex: string): RGBA => {
  const rgba = /rgba?\(([^)]+)\)/.exec(hex)
  if (rgba) { const [r, g, b, a = 1] = rgba[1]!.split(/[ ,/]+/).map(Number); return [r!, g!, b!, a] }
  return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).concat(1) as RGBA
}
const luminance = ([r, g, b]: RGBA) => {
  const [x, y, z] = [r, g, b].map((v) => { const s = v / 255; return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4 })
  return 0.2126 * x! + 0.7152 * y! + 0.0722 * z!
}
const contrast = (a: RGBA, b: RGBA) => { const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p); return (x! + 0.05) / (y! + 0.05) }
const token = (name: string, theme: Theme) => colorOf(tokens.color.tokens.find((t: { name: string }) => t.name === name).value[theme])

test('every token reaches the page, in both themes', async () => {
  for (const theme of themes) {
    await themed(theme)
    const names: string[] = tokens.color.tokens.map((t: { name: string }) => t.name)
    const got = await page.evaluate((names) => {
      const el = document.body.appendChild(document.createElement('i'))
      const out = names.map((n) => { el.style.backgroundColor = `var(--${n})`; return getComputedStyle(el).backgroundColor })
      el.remove()
      return out
    }, names)
    names.forEach((n, i) => expect(colorOf(got[i]!), `${n} in ${theme}`).toEqual(token(n, theme)))
  }
})

test('text is readable on every ground it is meant for', () => {
  const pairs: [string, string[]][] = [
    ['text', ['bg', 'well', 'surface', 'surface-raised', 'control', 'accent-wash']], ['text-soft', ['surface', 'surface-raised']],
    ['text-muted', ['bg', 'surface', 'surface-raised', 'control', 'accent-wash']], ['text-quiet', ['bg', 'surface', 'surface-raised', 'control']], ['text-ghost', ['bg']],
    ['on-solid', ['solid']], ['on-accent', ['accent']], ['accent-text', ['bg', 'surface', 'surface-raised', 'accent-wash']], ['danger', ['bg', 'surface', 'surface-raised', 'control']],
    ['on-family', ['family']], ['on-lane-title', ['lane-title']], ['on-lane-music', ['lane-music-label']], ['on-picture', ['float']], ['on-picture-soft', ['float']],
  ]
  for (const theme of themes) for (const [text, grounds] of pairs) for (const g of grounds) expect(contrast(token(text, theme), token(g, theme)), `${text} on ${g} in ${theme}`).toBeGreaterThanOrEqual(4.5)
})

test('Onest comes with the app, in every weight, and nothing is fetched', async () => {
  const got = await page.evaluate(async () => {
    await document.fonts.ready
    const c = document.createElement('canvas').getContext('2d')!
    const width = (font: string, s: string) => { c.font = font; return c.measureText(s).width }
    const words = 'Summer at the coast, cut together'
    const digits = document.body.appendChild(document.createElement('span'))
    digits.className = 'time'
    const even = ['1111', '0000'].map((s) => { digits.textContent = s; return digits.getBoundingClientRect().width })
    digits.remove()
    // a character the font lacks would come out the same with or without it
    const missing = [...'…–—·½−“”’⌘→←↑↓✓'].filter((ch) => ['serif', 'monospace'].every((f) => width(`40px Onest, ${f}`, ch) === width(`40px ${f}`, ch)))
    return { weights: [300, 400, 500, 600].map((w) => width(`${w} 40px Onest`, words)), fallback: width('400 40px sans-serif', words), even, missing, faces: [...document.fonts].map((f) => f.status) }
  })
  expect(got.faces).toEqual(['loaded'])
  expect(new Set(got.weights).size).toBe(4)
  expect(got.weights).not.toContain(got.fallback)
  expect(got.even[0]).toBe(got.even[1])
  console.log('characters Onest lacks:', got.missing.join(' ') || 'none')
  expect(asked.filter((u) => !/^(file|data|blob|devtools):/.test(u))).toEqual([])
})

test('views hold no colors, corners or bare controls of their own', () => {
  const wrong: string[] = []
  for (const file of readdirSync(src, { recursive: true, encoding: 'utf8' }).map((f) => f.replaceAll('\\', '/'))) {
    if (!/\.(tsx|css)$/.test(file) || file.startsWith('design/')) continue
    const own = file.startsWith('components/')
    readFileSync(join(src, file), 'utf8').split('\n').forEach((line, i) => {
      const rules: [string, RegExp][] = [
        ['a literal color', /#[0-9a-f]{3,8}\b(?!\))|\b(?:rgba?|hsla?|oklch)\((?!0 0 0 \/ 25%)/i],
        ...(own ? [] : [['a corner size', /border-?radius: *['"]?\d/i], ['a bare control', /<(?:button|input|select|textarea|dialog|details|progress)\b/]] as [string, RegExp][]),
      ]
      for (const [what, rule] of rules) if (rule.test(line.replace('mask: radial-gradient(closest-side, transparent calc(100% - 4px), #000', ''))) wrong.push(`${file}:${i + 1} has ${what}`)
    })
  }
  expect(wrong).toEqual([])
})

// The place-in-the-film line and a recording's flags are 24 and 32: the ruler, the keys and the lane itself do the same.
test('nothing pressable is smaller than 44 points, or 32 where it is dense', async () => {
  const small = await page.evaluate(() => [...document.querySelectorAll<HTMLElement>('button, select, summary, .check, .input, input[type=range]')].flatMap((el) => {
    const { height } = el.getBoundingClientRect()
    const least = el.closest('.dense') ? (el.closest('.seg') ? 28 : 32) : el.matches('.scrubber') ? 24 : el.closest('.toast, .recording-lane') ? 32 : 44
    return height && height < least - 0.5 ? [`${el.className || el.tagName} ${el.textContent?.slice(0, 20)}: ${height}`] : []
  }))
  expect(small).toEqual([])
})

for (const theme of themes) test(`accessibility audit, ${theme}`, async () => {
  await themed(theme)
  await page.evaluate(axe.source)
  const found = await page.evaluate(async () => {
    const r = await (window as unknown as { axe: typeof axe }).axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] })
    return r.violations.flatMap((v) => v.nodes.map((n) => `${v.id}: ${n.html.slice(0, 120)} ${n.any[0]?.message ?? ''}`))
  })
  expect(found).toEqual([])
})

test('the keyboard reaches and works every control', async () => {
  const demo = (name: string) => page.getByTestId(`demo-${name}`)
  // focus ring: 2 pt, 3 pt out, in accent-edge
  await page.getByRole('radio', { name: 'Light', exact: true }).focus()
  await page.keyboard.press('Tab')
  const ring = await page.evaluate(() => { const s = getComputedStyle(document.activeElement!); return [s.outlineWidth, `${Math.round(parseFloat(s.outlineOffset))}px`, s.outlineStyle] })  // a screen at 150% has thirds
  expect(ring).toEqual(['2px', '3px', 'solid'])

  const length = page.getByRole('radiogroup', { name: 'Length' })
  await length.getByRole('radio', { name: '8 min' }).focus()
  await page.keyboard.press('ArrowRight')
  await expect(length.getByRole('radio', { name: '12 min' })).toBeChecked()

  const music = page.getByRole('slider', { name: 'Music' })
  await music.focus()
  await page.keyboard.press('ArrowRight')
  await expect(music).toHaveValue('31')

  const dip = page.getByRole('checkbox', { name: 'Dip the music under voices' })
  await dip.focus()
  await page.keyboard.press('Space')
  await expect(dip).not.toBeChecked()

  await page.getByRole('slider', { name: 'Clip start' }).focus()
  await page.keyboard.press('ArrowRight')
  await expect(page.getByTestId('trim-value')).toHaveText('0:06.5 to 0:18.5')

  await page.getByRole('button', { name: 'Open a sheet' }).click()
  await expect(page.getByRole('dialog', { name: 'Name this film' })).toBeVisible()
  await expect(page.getByRole('textbox', { name: 'Name', exact: true })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog', { name: 'Name this film' })).toBeHidden()

  await page.getByRole('button', { name: 'Open a popover' }).click()
  await expect(page.getByText('Everything stays home')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(page.getByText('Everything stays home')).toBeHidden()

  await demo('AppBar').getByTestId('page-audio').click()
  await expect(demo('AppBar').getByTestId('page-audio')).toHaveAttribute('aria-current', 'page')
})

test('dragging a trim handle snaps, and stops at the other one', async () => {
  const handle = page.getByRole('slider', { name: 'Clip end' })
  await handle.scrollIntoViewIfNeeded()
  const strip = (await page.locator('.trim').boundingBox())!
  const grab = (await handle.boundingBox())!
  await page.mouse.move(grab.x + 11, grab.y + 40)
  await page.mouse.down()
  await page.mouse.move(strip.x + strip.width * 0.701, grab.y + 40)
  await expect(page.getByTestId('trim-value')).toHaveText('0:06.5 to 0:21.0')
  await page.mouse.move(strip.x, grab.y + 40)
  await page.mouse.up()
  await expect(page.getByTestId('trim-value')).toHaveText('0:06.5 to 0:07.5')
  await page.mouse.move(strip.x + strip.width / 2, grab.y + 40)
  await expect(page.getByTestId('trim-value')).toHaveText('0:06.5 to 0:07.5')
})

test('the chosen appearance is remembered', async () => {
  await themed('light')
  await app.close()
  await launch()
  await expect(page.getByRole('radio', { name: 'Light', exact: true })).toBeChecked()
  expect(await page.evaluate(() => matchMedia('(prefers-color-scheme: light)').matches)).toBe(true)
  await choose('System')
  expect(await app.evaluate(({ nativeTheme }) => nativeTheme.themeSource)).toBe('system')
})

test('pictures of every component, both themes, both window sizes', async () => {
  mkdirSync(pictures, { recursive: true })
  for (const [width, height] of [[1440, 900], [1280, 800]] as const) {
    await app.evaluate(({ BrowserWindow }, [w, h]) => BrowserWindow.getAllWindows()[0]!.setContentSize(w, h), [width, height] as const)
    for (const theme of themes) {
      await themed(theme)
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `fits at ${width}`).toBe(true)
      await page.screenshot({ path: join(pictures, `components-${theme}-${width}.png`), fullPage: true })
      if (width !== 1440) continue
      await page.getByRole('button', { name: 'Open a sheet' }).click()
      await page.screenshot({ path: join(pictures, `sheet-${theme}.png`) })
      await page.keyboard.press('Escape')
      await page.getByRole('button', { name: 'Open a popover' }).click()
      await page.screenshot({ path: join(pictures, `popover-${theme}.png`) })
      await page.keyboard.press('Escape')
      await page.getByRole('combobox', { name: 'Track' }).click()
      await page.screenshot({ path: join(pictures, `menu-${theme}.png`) })
      await page.keyboard.press('Escape')
    }
  }
})

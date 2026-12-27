import { execFileSync } from 'node:child_process'
import { readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, type Page, test } from '@playwright/test'
import { Library } from './library'

let lib: Library
const id = (name: string, page?: Page) => lib.id(name, page)
test.beforeEach(() => { lib = new Library() })
test.afterEach(async () => { const errors = lib.errors; await lib.close(); expect(errors).toEqual([]) })

/** A few points of the film as it's drawn. */
const POINTS = [[160, 90], [400, 500], [640, 360], [900, 200], [1150, 640], [700, 600]] as const
const film = () => lib.page.evaluate((points) => {
  const c = document.querySelector<HTMLCanvasElement>('.cut-film canvas')!, small = new OffscreenCanvas(1280, 720), d = small.getContext('2d')!
  d.drawImage(c, 0, 0)
  return points.map(([x, y]) => { const a = d.getImageData(x - 4, y - 4, 9, 9).data; return [0, 1, 2].map((k) => { let n = 0; for (let i = k; i < a.length; i += 4) n += a[i]!; return n / 81 }) })
}, POINTS)
const apart = (a: number[][], b: number[][]) => a.flatMap((p, i) => p.map((v, k) => Math.abs(v - b[i]![k]!))).reduce((x, y) => x + y, 0) / a.length / 3
/** Move a slider with the keyboard. */
const press = async (name: string, key: string, times = 1) => { await id(name).focus(); for (let i = 0; i < times; i++) await lib.page.keyboard.press(key) }
const tab = async (name: string) => id(`clipTab-${name}`).click()
const picker = (path: string) => lib.app.evaluate(({ dialog }, p) => { dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [p], bookmarks: [] }) }, path)

test('color: looks, sliders, before and after, and undo', async () => {
  await lib.seed().launch()
  await lib.openCut()
  await id('clip-T001.01').dblclick()
  await tab('color')
  await expect(id('film')).toHaveAttribute('data-state', 'ready')
  const plain = await film()
  await id('look-bw').click()
  await expect.poll(async () => (await film()).every((p) => Math.max(...p) - Math.min(...p) < 4)).toBe(true)
  await expect(id('look-bw')).toHaveAttribute('aria-checked', 'true')
  await id('look-none').click()
  await expect.poll(async () => apart(await film(), plain)).toBeLessThan(1)

  // a slider shows at once, stays when let go, and Before shows the clip as filmed for a moment
  await press('color-exposure', 'End')
  await expect.poll(async () => apart(await film(), plain)).toBeGreaterThan(10)
  const bright = await film()
  await expect(id('colorBefore')).toBeEnabled()
  await id('colorBefore').click()
  await expect.poll(async () => apart(await film(), plain)).toBeLessThan(1)
  await id('colorBefore').click()
  await expect.poll(async () => apart(await film(), bright)).toBeLessThan(1)

  // for the whole film, and back
  await id('copyColor').click()
  await lib.page.getByRole('menuitem', { name: 'The whole film' }).click()
  await id('lane-T003.01').click()
  await expect(id('color-exposure')).toHaveValue('100')
  await id('undo').click()
  await expect(id('color-exposure')).toHaveValue('0')
  await id('lane-T001.01').click()
  await expect(id('color-exposure')).toHaveValue('100')
  await id('colorReset').click()
  await expect(id('color-exposure')).toHaveValue('0')
  await expect(id('colorReset')).toBeDisabled()

  // Auto works something out for every clip, and the storyboard's pictures have it too
  await lib.page.getByRole('radio', { name: 'Storyboard' }).click()
  await id('look-none').waitFor({ state: 'hidden' })
  await id('autoColorFilm').click()
  await expect(id('undo')).toBeEnabled()
  await id('clip-T001.01').dblclick()
  await expect(id('autoColor')).toHaveAttribute('aria-pressed', 'true')
})

test('color, frame and title are in sight on the storyboard', async () => {
  await lib.seed().launch()
  await lib.openCut()
  await id('clip-T003.01').click()
  await expect(id('edit-color')).toBeInViewport({ ratio: 1 })
  if (process.env.SHOT) await lib.page.screenshot({ path: process.env.SHOT })
  await id('edit-color').click()
  await expect(id('look-none')).toBeVisible()
  await expect(id('lane-T003.01')).toHaveAttribute('aria-pressed', 'true')
  await lib.page.getByRole('radio', { name: 'Storyboard' }).click()
  await id('clip-T001.01').click({ button: 'right' })
  await lib.page.getByRole('menuitem', { name: 'Title…' }).click()
  await expect(id('clipTab-title')).toHaveAttribute('aria-checked', 'true')
  await expect(id('lane-T001.01')).toHaveAttribute('aria-pressed', 'true')
})

test('framing, speed and a title, and the export shows what the player showed', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  await page.keyboard.press('Home')
  await id('clip-T001.01').dblclick()
  await tab('frame')
  await expect(id('frame-x')).toBeDisabled()
  const plain = await film()
  await press('frame-zoom', 'PageUp', 3)
  await expect(id('frame-x')).toBeEnabled()
  await press('frame-x', 'End')
  await press('frame-turn', 'ArrowRight', 10)
  await expect.poll(async () => apart(await film(), plain)).toBeGreaterThan(5)
  await expect(id('frameReset')).toBeEnabled()

  const total = async () => (await id('playhead').innerText()).split('of').at(-1)!.trim(), was = await total()
  await page.getByRole('radio', { name: '½×' }).click()
  await expect(id('speedNote')).toBeVisible()
  await expect.poll(total).not.toBe(was)
  await expect(id('lengthInFilm')).toBeVisible()

  await tab('color')
  await id('look-vivid').click()
  await expect(id('look-vivid')).toHaveAttribute('aria-checked', 'true')
  await press('color-temperature', 'PageUp', 3)
  await expect(id('color-temperature')).not.toHaveValue('0')

  await tab('title')
  await id('titleText').fill('A day at the sea')
  await page.keyboard.press('Enter')
  await expect(id('titlePlace')).toBeVisible()
  await expect(id('playhead')).toContainText('0:01')
  await page.getByRole('radio', { name: 'Corner' }).click()
  await expect(page.getByRole('radio', { name: 'Corner' })).toBeChecked()
  await page.waitForTimeout(500)
  const shown = await film(), at = 1

  await id('goToExport').click()
  await page.getByRole('radio', { name: '720p' }).click()
  await id('export').click()
  await expect(id('exportDone')).toBeVisible({ timeout: 120_000 })
  const out = join(lib.library, 'exports'), file = join(out, readdirSync(out).find((f) => f.endsWith('.mp4'))!)
  const raw = execFileSync('ffmpeg', ['-v', 'error', '-ss', String(at + 0.01), '-i', file, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], { maxBuffer: 1 << 24 })
  const exported = POINTS.map(([x, y]) => [0, 1, 2].map((k) => { let n = 0; for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) n += raw[((y + dy) * 1280 + x + dx) * 3 + k]!; return n / 81 }))
  console.log({ fromExport: apart(shown, exported), changed: apart(shown, plain) })
  expect(apart(shown, exported)).toBeLessThan(12)
  expect(apart(shown, plain)).toBeGreaterThan(20)
})

test('steadying a clip, where ffmpeg can', async () => {
  await lib.seed().launch()
  await lib.openCut()
  await id('clip-T002.01').dblclick()
  await tab('frame')
  await lib.page.waitForTimeout(500)
  test.skip(await id('steady').isDisabled(), 'no ffmpeg with vid.stab here')
  await id('steady').click()
  await expect(id('steady')).toBeEnabled({ timeout: 60_000 })
  await expect(id('steady')).toBeChecked()
  await expect(id('film')).toHaveAttribute('data-state', 'ready')
  await id('undo').click()
  await expect(id('steady')).not.toBeChecked()
})

test('chapter names over their first clips', async () => {
  await lib.seed().launch()
  await lib.openCut()
  await id('chapterNames').click()
  await expect(id('undo')).toBeEnabled()
  await id('clip-T003.01').dblclick()
  await tab('title')
  await expect(id('titleText')).toHaveValue('March 3')
  await id('titleRemove').click()
  await expect(id('titleText')).toHaveValue('')
})

test('a LUT for a new event, and one for a single video later', async () => {
  const n = 2, rows = [0, 1].flatMap((b) => [0, 1].flatMap((g) => [0, 1].map((r) => `${b} ${g} ${r}`))), cube = join(lib.root, 'Rec709.cube')
  writeFileSync(cube, `LUT_3D_SIZE ${n}\n${rows.join('\n')}\n`)
  await lib.launch()
  await picker(cube)
  await id('createFirstEvent').click({ timeout: 60_000 })
  await id('eventName').fill('Flat trip')
  const luts = id('newLuts')
  await luts.or(id('showLuts')).first().waitFor({ timeout: 30_000 })
  if (await id('showLuts').isVisible()) await id('showLuts').click()
  const choice = luts.locator('select').first()
  await choice.selectOption({ label: 'Add a LUT file…' })
  await expect(choice).toContainText('Rec709')
  await expect(luts.locator('.lut-pair').first().locator('img')).toHaveCount(2)
  await expect.poll(() => luts.locator('.lut-pair').first().locator('img').evaluateAll((all) => all.every((i) => (i as HTMLImageElement).naturalWidth > 0))).toBe(true)
  await expect(id('createEvent')).toBeInViewport({ ratio: 1 })
  await id('eventWhen-later').click()
  await id('createEvent').click()

  await id('event-Flat trip').dblclick()
  await id('eventMore').click()
  await id('eventLuts').click()
  await expect(lib.page.locator('.luts select').filter({ hasText: 'Rec709' }).first()).toBeVisible()
  await id('lutsDone').click()
  await lib.page.locator('[data-testid^=newVideo-]').first().click({ button: 'right' })
  await lib.page.getByRole('menuitemradio', { name: 'None' }).click()
  await expect(async () => {  // the menu shows what was so when it opened
    await lib.page.locator('[data-testid^=newVideo-]').first().click({ button: 'right' })
    const on = await lib.page.getByRole('menuitemradio', { name: 'None' }).getAttribute('aria-checked')
    await lib.page.keyboard.press('Escape')
    expect(on).toBe('true')
  }).toPass({ timeout: 20_000 })
})

import { execFileSync } from 'node:child_process'
import { readdirSync, rmSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import { join } from 'node:path'
import { expect, type Page, test } from '@playwright/test'
import { type View } from '../src/player/film'
import { windowOf } from '../src/player/picture'
import { Library, python } from './library'

let lib: Library
const id = (name: string, page?: Page) => lib.id(name, page)
test.beforeEach(() => { lib = new Library() })
test.afterEach(async () => { const errors = [...lib.errors]; await lib.close(); expect(errors).toEqual([]) })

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
  await expect.poll(async () => apart(await film(), plain)).toBeGreaterThan(5)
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
  await shot('buttons')
  await id('edit-color').click()
  await expect(id('look-none')).toBeVisible()
  await expect(id('lane-T003.01')).toHaveAttribute('aria-pressed', 'true')
  await lib.page.getByRole('radio', { name: 'Storyboard' }).click()
  await id('clip-T001.01').click({ button: 'right' })
  await lib.page.getByRole('menuitem', { name: 'Title…' }).click()
  await expect(id('clipTab-title')).toHaveAttribute('aria-checked', 'true')
  await expect(id('lane-T001.01')).toHaveAttribute('aria-pressed', 'true')
})

test('a whole recording: color and framing, copied to others, and undone', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  await id('clip-T001.01').dblclick()
  await expect(id('film')).toHaveAttribute('data-state', 'ready')
  const plain = await film()
  await id('showRecording').click()
  await id('recordingTab-color').click()
  await expect(id('recordingScope')).toContainText('Changes the clip')
  await expect(id('copyEdits')).toBeDisabled()
  const painted = () => page.evaluate(() => { const c = document.querySelector<HTMLCanvasElement>('[data-testid=paintedVideo]')!; if (c.hidden || !c.width) return null; const d = c.getContext('2d')!.getImageData(0, 0, c.width, c.height).data; let most = 0; for (let i = 0; i < d.length; i += 404) most = Math.max(most, Math.max(d[i]!, d[i + 1]!, d[i + 2]!) - Math.min(d[i]!, d[i + 1]!, d[i + 2]!)); return most })
  expect(await painted()).toBeNull()
  await id('look-bw').click()
  await expect.poll(painted).toBeLessThan(5)  // the recording itself turns grey
  await expect(id('edited-T001')).toBeVisible()
  await id('colorBefore').click()
  await expect.poll(painted).toBeNull()
  await id('colorBefore').click()
  await id('recordingTab-frame').click()
  await press('frame-zoom', 'End')
  await expect(id('frame-zoom')).toHaveValue('400')
  await page.waitForTimeout(1000)  // saved: only then can it be copied

  // copied with the keyboard, pasted on another; then the menu gives them to every recording
  await expect(id('copyEdits')).toBeEnabled()
  await id('recording-T001').click()
  await page.keyboard.press('ControlOrMeta+c')
  await expect(id('recordingsNotice')).toContainText('Copied')
  await id('recording-T002').click()
  await page.keyboard.press('ControlOrMeta+v')
  await expect(id('edited-T002')).toBeVisible()
  await expect(id('frame-zoom')).toHaveValue('400')
  await id('undoMarker').click()
  await expect(id('edited-T002')).toBeHidden()
  await id('recording-T001').click()
  await id('useEditsFor').click()
  await page.getByRole('menuitem', { name: 'All recordings in this event' }).click()
  await expect(id('edited-T003')).toBeVisible()

  // the film has it, and its own undo takes it back
  await page.keyboard.press('Escape')
  await expect(id('recordings')).toBeHidden()
  await expect.poll(async () => (await film()).every((p) => Math.max(...p) - Math.min(...p) < 4)).toBe(true)
  await id('lane-T003.01').click()
  await tab('color')
  await expect(id('look-bw')).toHaveAttribute('aria-checked', 'true')
  await id('undo').click()
  await expect(id('look-none')).toHaveAttribute('aria-checked', 'true')
  expect(plain.some((p) => Math.max(...p) - Math.min(...p) > 20)).toBe(true)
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
  await page.getByRole('radio', { name: '720p' }).click(); await expect(page.getByRole('radio', { name: '720p' })).toBeChecked()
  await id('export').click()
  await expect(id('exportDone')).toBeVisible({ timeout: 120_000 })
  const out = join(lib.library, 'exports'), file = join(out, readdirSync(out).find((f) => f.endsWith('.mp4'))!)
  const raw = execFileSync('ffmpeg', ['-v', 'error', '-ss', String(at + 0.01), '-i', file, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], { maxBuffer: 1 << 24 })
  const exported = POINTS.map(([x, y]) => [0, 1, 2].map((k) => { let n = 0; for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) n += raw[((y + dy) * 1280 + x + dx) * 3 + k]!; return n / 81 }))
  console.log({ fromExport: apart(shown, exported), changed: apart(shown, plain) })
  expect(apart(shown, exported)).toBeLessThan(12)
  expect(apart(shown, plain)).toBeGreaterThan(20)
})

test('a full-screen title: its picture, its place on the timeline, and the export shows it', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  await id('clip-T001.01').dblclick()
  await tab('title')
  const total = async () => { const [m, s] = (await id('playhead').innerText()).split('of').at(-1)!.trim().split(':').map(Number); return m! * 60 + s! }
  await expect.poll(total).toBeGreaterThan(0)
  const was = await total(), plain = await film()
  await id('titleOpening').click()
  await expect(page.locator('.themes .look')).not.toHaveCount(0)
  await page.getByRole('radio', { name: 'Trips' }).or(page.getByRole('radio', { name: 'Holidays' })).first().click()
  await page.locator('.themes .look').first().click()
  await expect(id('titleText')).toHaveValue('Fixture film')  // the film's own name, until another is typed
  await expect(id('lane-opening-0.0')).toBeVisible({ timeout: 30_000 })  // once its picture is made
  await expect.poll(total).toBeGreaterThan(was + 3)
  await expect.poll(async () => apart(await film(), plain)).toBeGreaterThan(20)
  const whole = () => page.evaluate(() => { const d = new OffscreenCanvas(64, 36).getContext('2d')!; d.drawImage(document.querySelector<HTMLCanvasElement>('.cut-film canvas')!, 0, 0, 64, 36); return d.getImageData(0, 0, 64, 36).data.join() })
  await page.waitForTimeout(1000)
  const named = await whole()
  await id('titleText').fill('A day at the sea')
  await page.keyboard.press('Enter')
  await expect(id('lane-opening-0.0')).toHaveAttribute('aria-label', /A day at the sea/)
  await expect.poll(whole, { timeout: 20_000 }).not.toBe(named)  // drawn again with the new words

  // it's the same clip's: its color leaves the title alone, and the clip itself has no words over it
  await page.waitForTimeout(500)
  const title = await film()
  await tab('color')
  await id('look-bw').click()
  await expect(id('look-bw')).toHaveAttribute('aria-checked', 'true')
  await page.waitForTimeout(400)
  expect(apart(await film(), title)).toBeLessThan(1)
  await id('undo').click()

  await id('goToExport').click()
  await page.getByRole('radio', { name: '720p' }).click(); await expect(page.getByRole('radio', { name: '720p' })).toBeChecked()
  await id('export').click()
  await expect(id('exportDone')).toBeVisible({ timeout: 120_000 })
  const out = join(lib.library, 'exports'), file = join(out, readdirSync(out).find((f) => f.endsWith('.mp4'))!)
  const raw = execFileSync('ffmpeg', ['-v', 'error', '-ss', '2.61', '-i', file, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], { maxBuffer: 1 << 24 })
  const exported = POINTS.map(([x, y]) => [0, 1, 2].map((k) => { let n = 0; for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) n += raw[((y + dy) * 1280 + x + dx) * 3 + k]!; return n / 81 }))
  expect(apart(title, exported)).toBeLessThan(6)

  // over the clip instead, it keeps the lettering and gives the seconds back
  await id('page-cut').click()
  await id('clip-T001.01').or(id('lane-T001.01')).first().dblclick()
  await tab('title')
  await page.getByRole('radio', { name: 'Middle' }).click()
  await expect(id('lane-opening-0.0')).toHaveCount(0)
  await expect.poll(total).toBe(was)
  await expect(id('titleTheme')).not.toHaveText('Plain lettering')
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
  await id('chapterNames-corner').click()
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
  await lib.page.locator('[data-testid^=newVideo-]').first().waitFor()  // they're added after the window has closed
  await expect(id('addingVideos')).toBeHidden()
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

test('an upright recording: the whole of it shows, then it fills the frame, and nothing sticks out behind', async () => {
  lib.seed()
  const events = join(lib.library, 'events'), proxy = join(events, readdirSync(events)[0]!, 'proxies/T001.mp4')
  rmSync(proxy)  // a link to a fixture
  execFileSync('ffmpeg', ['-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=720x1280:r=30:d=24,drawbox=y=0:h=100:c=lime:t=fill,drawbox=y=1180:h=100:c=blue:t=fill', '-pix_fmt', 'yuv420p', proxy])
  const page = await lib.launch()
  await lib.openCut()
  await id('clip-T001.01').dblclick()
  await id('showRecording').click()
  await id('recordingTab-frame').click()
  /** The painted picture's colors down its middle, and at its left edge: r, g, b or - for black. Beside it is a blurred copy of it. */
  const seen = () => page.evaluate(() => {
    const c = document.querySelector<HTMLCanvasElement>('[data-testid=paintedVideo]')!, v = c.parentElement!.querySelector('video')!
    if (c.hidden || !c.width) return null
    const at = (x: number, y: number) => { const [r, g, b] = c.getContext('2d')!.getImageData(x * c.width, y * c.height, 1, 1).data; return Math.max(r!, g!, b!) < 40 ? '-' : r! > g! && r! > b! ? 'r' : g! > b! ? 'g' : 'b' }
    return [at(0.5, 0.03), at(0.5, 0.5), at(0.5, 0.97), at(0.3, 0.5), getComputedStyle(v).opacity].join(' ')
  })
  await expect.poll(seen).toBe('g r b r 0')
  await id('fillFrame').click()
  await expect.poll(seen).toBe('r r r r 0')
  await expect(id('frame-zoom')).toHaveValue('317')
  await expect(id('fillFrame')).toBeHidden()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-frame.png` })
  await id('frameReset').click()
  await expect.poll(seen).toBe('g r b r 0')
  await id('recordingTab-moment').click()
  await expect.poll(() => page.evaluate(() => getComputedStyle(document.querySelector('.video-box video')!).opacity)).toBe('1')
})

test("a camera's LUT is within reach of the color, in Cut and in Recordings", async () => {
  const cube = join(lib.root, 'Rec709.cube'), rows = [0, 1].flatMap((b) => [0, 1].flatMap((g) => [0, 1].map((r) => `${b} ${g} ${r}`)))
  writeFileSync(cube, `LUT_3D_SIZE 2\n${rows.join('\n')}\n`)
  const page = await lib.seed().launch()
  await lib.openCut()
  await picker(cube)
  await id('clip-T001.01').dblclick()
  await tab('color')
  await expect(id('cameraLut')).toContainText('None')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-lut.png` })
  await id('changeLut').click()
  await id('lut-Fixture').selectOption({ label: 'Add a LUT file…' })
  await expect(id('staleLuts')).toBeVisible({ timeout: 20_000 })
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-sheet.png` })
  await id('lutsDone').click()
  await expect(id('cameraLut')).toHaveText('Rec709')
  await id('showRecording').click()
  await id('recordingTab-color').click()
  const recordings = page.getByTestId('recordings')
  await expect(recordings.getByTestId('cameraLut')).toHaveText('Rec709')
  await recordings.getByTestId('changeLut').click()
  await expect(id('lutsDone')).toBeVisible()
})

/** An AI of the test's own on this computer, which the app takes for its machine. `reply` may keep it waiting. */
async function withAI(reply: (request: { messages: { content: unknown }[] }) => unknown, run: () => Promise<void>): Promise<void> {
  const ai = createServer((req, res) => {
    const say = (x: object) => { res.setHeader('Content-Type', 'application/json'); res.end(JSON.stringify(x)) }
    let body = ''
    req.on('data', (d) => { body += d })
    req.on('end', async () => {
      if (req.method === 'GET') say({ object: 'list', data: [{ id: 'slow-model', object: 'model' }] })
      else say({ choices: [{ message: { role: 'assistant', content: JSON.stringify(await reply(JSON.parse(body))) } }], usage: { prompt_tokens: 9, completion_tokens: 9 } })
    })
  })
  await new Promise<void>((r) => ai.listen(0, '127.0.0.1', r))
  try {
    lib.seed()
    writeFileSync(join(lib.root, 'no-local.toml'), `default_endpoint = "a-machine-that-is-gone"\n[endpoints.a-machine-that-is-gone]\nurl = "http://127.0.0.1:${(ai.address() as AddressInfo).port}"\nmodel = "slow-model"\n`)
    await lib.launch()
    await run()
  } finally { ai.closeAllConnections(); ai.close() }
}

test('suggested titles from an AI that has to start up first: it says so, and the film can still be edited', async () => {
  const offer = { titles: ['Salt and sand', 'Down by the water', 'One long day'].map((title) => ({ title, note: '', picture: 'beach' })) }
  let answer = () => {}
  const asked = new Promise<void>((r) => { answer = r })
  await withAI(async () => { await asked; return offer }, async () => {
    const page = lib.page
    await lib.openCut()
    await id('clip-T001.01').dblclick()
    await tab('title')
    await id('titleSuggest').click()
    await expect(id('titleWaiting')).toContainText('reading what the film is about')
    await expect(id('titleWaiting')).toContainText('may be starting up', { timeout: 15_000 })
    await id('titleText').fill('My own words')
    await page.keyboard.press('Enter')
    await expect(id('titleRemove')).toBeVisible()
    answer()
    await expect(id('titleIdea-2')).toContainText('One long day', { timeout: 20_000 })
    await expect(id('titleWaiting')).toHaveCount(0)
  })
})

test('titles to open the film with: thought of beside the storyboard, painted once the Titles AI is here, and one press to use', async () => {
  const names = ['Salt and sand', 'Down by the water', 'One long day']
  const paint = (i: number) => ({ things: `A red bucket at the bottom left, ${i} shells at the bottom right.`, background: 'deep blue', style: 'paper', letters: 'bold', air: 'none' })
  await withAI((asked) => ({ titles: names.map((title, i) => ({ title, note: '', picture: 'beach', ...(JSON.stringify(asked).includes('"letters"') ? { paint: paint(i) } : {}) })) }), async () => {
    await lib.openCut()
    await expect(id('titleIdeas')).toContainText('A title to open with')
    await id('ideasSuggest').click()
    await expect(id('openWith-2')).toBeVisible({ timeout: 20_000 })
    await expect(id('paintOffer')).toContainText('painted for this film')
    await lib.page.waitForTimeout(1500)
    await shot('ideas')
    await id('openWith-1').click()
    await expect(id('openWith-1')).toHaveAttribute('aria-pressed', 'true')
    await expect(id('titleIdeasNote')).toContainText('Choose another')

    await id('getPainter').click()
    await expect(id('titleIdeasNote')).toContainText('Painting', { timeout: 40_000 })
    await expect(id('paintOffer')).toHaveCount(0)
    await shot('painting')
    await expect(id('titleIdeasNote')).toContainText('Choose another', { timeout: 60_000 })
    await lib.page.waitForTimeout(1500)
    await shot('painted')
    await expect(id('openWith-1')).toHaveAttribute('aria-pressed', 'false')  // the film keeps the picture that was chosen
    await id('openWith-0').click()
    await expect(id('openWith-0')).toHaveAttribute('aria-pressed', 'true')
    await id('ideasAway').click()
    await expect(id('titleIdeas')).toHaveCount(0)
    await id('clip-T001.01').dblclick()
    await tab('title')
    await expect(id('titleTheme')).toContainText('Salt and sand')
    await lib.page.waitForTimeout(1500)
    await shot('own-title')
  })
})

test('a film with a description makes itself: the story, then the cut, which opens when it is ready', async () => {
  const asked: string[] = [], days = ['2026-03-01', '2026-03-02', '2026-03-03']
  await withAI(async (request) => {
    const name = (request as unknown as { response_format?: { json_schema: { name: string } } }).response_format?.json_schema.name ?? '', all = JSON.stringify(request.messages)
    asked.push(name)
    if (name === 'wishes') return { leave_out: [], about: [], open_on: [], end_on: [] }
    if (name === 'story') { await new Promise((r) => setTimeout(r, 1000)); expect(all).toContain('The run on the beach'); return { title: 'The beach', chapters: [{ name: 'The beach', days, hint: '' }], must_haves: [], tone: 'calm', shape: 'chronological', minutes: { min: 7, max: 10 } } }
    if (name === 'change') return { message: 'Added ten whales.', ops: [{ op: 'remove', chapter: 0, index: 1 }] }
    if (name === 'outline') return { title: 'The beach', chapters: [{ name: 'The beach', days, seconds: 20, place_seconds: 0, idea: '' }] }
    if (name === 'chapter') return { slots: [...new Set(all.match(/T00\d\.\d\d[a-z]/g))].slice(0, 3).map((moment) => ({ role: 'interaction', moment, reason: 'the run', alternates: [] })), must_include_coverage: [] }
    return {}
  }, async () => {
    await expect(id('briefHelp')).toContainText('matter most')
    await expect(id('startLength')).toHaveText('As long as it needs')
    await id('startBrief').fill('The run on the beach')
    await expect(id('briefHelp')).toContainText('SimpleCut does the rest')
    await id('startFilm').click()
    await expect(id('making')).toContainText('Plan the story')
    await shot('making')
    await expect(id('timeline')).toBeVisible({ timeout: 60_000 })  // nobody pressed anything
    expect(asked.slice(0, 4)).toEqual(['wishes', 'story', 'outline', 'chapter'])
    await id('page-story').click()
    await expect(id('storyTotals')).toContainText('as long as it needs')  // not the length the model made up

    // other words, and the film is made again
    asked.length = 0
    await id('editDescription').click()
    await expect(id('editBrief')).toHaveValue('The run on the beach')
    await id('editBrief').fill('The run on the beach, and the reef')
    await shot('edit-description')
    await id('makeFilmAgain').click()
    await expect(id('editBrief')).toBeHidden()
    await expect.poll(() => asked.slice(0, 4), { timeout: 60_000 }).toEqual(['wishes', 'story', 'outline', 'chapter'])
    await expect(id('makeCut')).toBeEnabled({ timeout: 60_000 })
    await expect(id('storyBriefNow')).toHaveText('The run on the beach, and the reef')
    // or the questions first, from the start
    await id('editDescription').click()
    await id('askAgain').click()
    await expect(id('question-balance').or(id('question-chapters')).first()).toBeVisible({ timeout: 60_000 })

    // the person is told what changed, whatever the AI says about it
    await id('page-cut').click()
    await id('changeField').fill('a shorter film')
    await id('sendChange').click()
    await expect(id('changeMessage')).toContainText('1 clip was taken out', { timeout: 30_000 })
    await expect(id('changeMessage')).not.toContainText('whales')
    await shot('change-told')
  })
})

test('a card of its own for each chapter: there at once, painted together later, and all off again', async () => {
  const names = ['First light', 'The long way home']
  await withAI((asked) => { const paint = JSON.stringify(asked).includes('"letters"')
    return { ...(paint ? { style: 'paper', letters: 'playful' } : {}), cards: names.map((title, chapter) => ({ chapter, title, note: '', picture: 'beach', ...(paint ? { paint: { things: 'A red bucket at the bottom left, a shell at the right.', background: 'deep blue' } } : {}) })) } }, async () => {
    await lib.openCut()
    await expect(id('chapterCards')).toHaveText('Make a card for each chapter')
    await id('chapterCards').click()
    await expect(id('chapterNames-card')).toHaveAttribute('aria-checked', 'true', { timeout: 20_000 })
    await expect(id('cardTheme')).toContainText('Beach')
    await id('ideasSuggest').scrollIntoViewIfNeeded()
    await id('getPainter').click()
    await expect(id('paintOffer')).toHaveCount(0, { timeout: 40_000 })
    await id('chapterCards').click()
    await expect(id('cardsNote')).toContainText('Painting', { timeout: 30_000 })
    await id('chapterCards').scrollIntoViewIfNeeded()
    await shot('cards-painting')
    await expect(id('cardTheme')).toContainText('One each', { timeout: 60_000 })
    await expect(id('cardsNote')).toHaveCount(0)
    await id('cardTheme').scrollIntoViewIfNeeded()
    await shot('cards-painted')
    await id('clip-T001.01').dblclick()
    await id('lane-opening-1.0').click()
    await expect(id('titleText')).toHaveValue('The long way home')
    await lib.page.waitForTimeout(1500)
    await shot('cards-timeline')
    await tab('title')
    await id('chapterNames-off').click()
    await expect(id('lane-opening-1.0')).toHaveCount(0)
  })
})

const shot = async (name: string) => { if (process.env.SHOT) await lib.page.screenshot({ path: `${process.env.SHOT}-${name}.png` }) }

test('music for the film: the AI picks the words, the songs say they are suggested, and any words can be searched', async () => {
  await withAI(() => ({ searches: [['carefree', 'ukulele'], ['happy', 'folk'], ['peaceful', 'piano']] }), async () => {
    await lib.openCut()
    await id('page-audio').click()
    await id('findMusic').click()
    await id('turnOnMusicOnline').click()
    await expect(id('suggestedSongs')).toContainText('Suggested')
    await expect(id('searched-carefree-ukulele')).toBeVisible({ timeout: 20_000 })
    await expect(id('suggestedSongs').locator('[data-testid^="song-"]').first()).toBeVisible()
    await lib.page.waitForTimeout(500)
    await shot('songs')
    await id('searched-happy-folk').click()
    await expect(id('musicOnlineQuery')).toHaveValue('happy folk')
    await expect(id('suggestedSongs')).toHaveCount(0)
    await id('musicOnlineBack').click()
    await expect(id('suggestedSongs')).toBeVisible()
    await id('musicOnlineQuery').fill('harbour')
    await lib.page.keyboard.press('Enter')
    await expect(lib.page.getByRole('heading', { name: '“harbour”' })).toBeVisible()
  })
})

test('chapter title cards: they follow the opening, add their seconds, and the music lasts to the end', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  await id('chapterNames-card').click()  // no opening to follow yet, so it asks which picture
  await id('theme-beach').click()
  await expect(id('cardTheme')).toContainText('Beach')
  await expect(id('chapterNames-card')).toHaveAttribute('aria-checked', 'true')
  await shot('cards')
  await id('clip-T001.01').dblclick()
  await expect(id('lane-opening-0.0')).toBeVisible()
  await expect(id('lane-opening-1.0')).toHaveAttribute('aria-label', /March 3/)
  await id('lane-opening-1.0').click()
  await expect(id('titlePlace-card')).toHaveAttribute('aria-checked', 'true')
  await page.waitForTimeout(1500)
  await shot('card')
  const ends = (lane: string) => page.evaluate((s) => Math.max(...[...document.querySelectorAll(s)].map((e) => e.getBoundingClientRect().right)), lane)
  expect(Math.abs(await ends('.lane-music') - await ends('.lane-film'))).toBeLessThan(3)
  // the film's own opening instead of the first card; the other cards take its picture
  await id('clip-T001.01').or(id('lane-T001.01')).first().click()
  await id('titlePlace-opening').click()
  await expect(id('titlePlace-opening')).toHaveAttribute('aria-checked', 'true')
  await id('titleChoose').click()
  const slip = await id('themeGroup').evaluate((e) => { const body = e.closest('.sheet-body')!, bar = e.parentElement!; body.scrollTop = 300; return bar.getBoundingClientRect().top - body.getBoundingClientRect().top })
  expect(slip).toBeLessThan(0.5)  // no pictures show above the row of kinds
  await shot('picker')
  await id('theme-mountains').click()
  await id('lane-opening-1.0').click()
  await expect(id('titleTheme')).toContainText('Mountains')
})

test('chapter names from a clip\'s Title tab, in the timeline', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  await id('clip-T001.01').dblclick()
  await tab('title')
  await expect(id('chapterNames-off')).toHaveAttribute('aria-checked', 'true')
  await shot('names-off')
  await id('chapterNames-card').click()
  await id('theme-beach').click()
  await expect(id('lane-opening-0.0')).toBeVisible()
  await expect(id('lane-opening-1.0')).toBeVisible()
  await expect(id('titlePlace-card')).toHaveAttribute('aria-checked', 'true')  // still the same clip, with its card
  await page.waitForTimeout(800)
  await shot('names-card')
  await id('chapterNames-off').click()
  await expect(id('lane-opening-1.0')).toHaveCount(0)
})

test('a film as long as it needs to be', async () => {
  await lib.seed().launch()
  await expect(id('startLength')).toHaveText('As long as it needs', { timeout: 60_000 })  // unless a length is chosen
  await id('startLength').click()
  await id('lengthAuto').click()
  await expect(id('startLength')).toHaveText('7–10 min')
  await id('lengthAuto').click()
  await expect(id('startLength')).toHaveText('As long as it needs')
  await shot('length')
  await lib.page.keyboard.press('Escape')
  await id('project-Fixture film').click()
  await id('page-story').click()
  await id('answer-minutes').click()
  await lib.page.getByRole('radio', { name: 'As long as it needs' }).click()
  await expect(id('answer-minutes')).toContainText('As long as it needs')
  await shot('story')
  await id('answer-plan').click()
  await expect(id('storyTotals')).toContainText('as long as it needs')
})

test('the player frames a clip by the same sum as the export', () => {
  const views: View[] = [{}, { zoom: 150, x: 100, y: -40 }, { zoom: 316, x: -30 }, { turn: 8 }, { zoom: 220, turn: -12, x: 50 }, { fill: true }, { zoom: 316, path: [[1, -50, 0], [3, 20, 0], [4, 80, 0]] }]
  const cases = views.flatMap((v) => [[405, 720, 1280, 720], [720, 405, 720, 1280], [960, 540, 960, 720]].map((s) => [v, ...s] as [View, number, number, number, number])), t = 2.5
  const engine = JSON.parse(execFileSync(python, ['-c', `import json, sys
from dataclasses import astuple
import numpy as np
from engine.framing import window
out = []
for v, *s in json.load(sys.stdin):
    if v.get("path"):
        ts, xs, ys = zip(*v["path"])
        v = {**v, "x": float(np.interp(${t}, ts, xs)), "y": float(np.interp(${t}, ts, ys))}
    out.append(astuple(window(v, *s)))
print(json.dumps(out))`], { cwd: join(import.meta.dirname, '../..'), input: JSON.stringify(cases) }).toString()) as number[][]
  cases.forEach(([v, pw, ph, W, H], i) => { const w = windowOf(v, pw!, ph!, W!, H!, t); ([w.width, w.height, w.w, w.h, w.x, w.y, w.turn]).forEach((n, k) => expect(n, `${JSON.stringify(v)} ${pw} ${W}: ${k}`).toBeCloseTo(engine[i]![k] as number, 6)) })
})

test('a tall film: its clips frame themselves, one is set by hand, and the export shows what the player showed', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  const shape = () => page.evaluate(() => { const c = document.querySelector<HTMLCanvasElement>('.cut-film canvas')!; return `${c.width}x${c.height}` })
  expect(await shape()).toBe('1280x720')
  await page.getByRole('radio', { name: 'Tall' }).click()
  await expect.poll(shape).toBe('720x1280')
  await expect(id('framingNote')).toBeHidden({ timeout: 30_000 })
  await id('clip-T001.01').dblclick()
  await tab('frame')
  await expect(id('autoFrame')).toHaveAttribute('aria-pressed', 'true')
  await expect(id('frame-zoom')).toHaveValue(/^31[67]/)
  /** Six places of the tall film, small and out of the way of its edges. */
  const PLACES = [[100, 200], [360, 300], [620, 420], [150, 800], [400, 1000], [600, 1180]] as const
  const now = () => page.evaluate((at) => { const d = document.querySelector<HTMLCanvasElement>('.cut-film canvas')!.getContext('2d')!; return at.map(([x, y]) => { const a = d.getImageData(x - 4, y - 4, 9, 9).data; return [0, 1, 2].map((k) => { let n = 0; for (let i = k; i < a.length; i += 4) n += a[i]!; return n / 81 }) }) }, PLACES)
  const itself = await now()
  await press('frame-zoom', 'PageDown', 3)
  await expect(id('autoFrame')).toHaveAttribute('aria-pressed', 'false')
  await expect.poll(async () => apart(await now(), itself)).toBeGreaterThan(5)
  await id('autoFrame').click()
  await expect.poll(async () => apart(await now(), itself)).toBeLessThan(2)
  await press('frame-zoom', 'PageDown', 3)
  await press('frame-x', 'End')
  await expect(id('autoFrame')).toHaveAttribute('aria-pressed', 'false')
  await page.waitForTimeout(600)
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-tall.png` })
  await page.keyboard.press('Home')
  await expect(id('playhead')).toContainText('0:00')
  await page.waitForTimeout(400)
  const shown = await now()
  await id('goToExport').click()
  await page.getByRole('radio', { name: '720p' }).click(); await expect(page.getByRole('radio', { name: '720p' })).toBeChecked()
  await id('export').click()
  await expect(id('exportDone')).toBeVisible({ timeout: 120_000 })
  const out = join(lib.library, 'exports'), file = join(out, readdirSync(out).find((f) => f.endsWith('.mp4'))!)
  const raw = execFileSync('ffmpeg', ['-v', 'error', '-i', file, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], { maxBuffer: 1 << 24 })
  expect(raw.length).toBe(720 * 1280 * 3)
  const exported = PLACES.map(([x, y]) => [0, 1, 2].map((k) => { let n = 0; for (let dy = -4; dy <= 4; dy++) for (let dx = -4; dx <= 4; dx++) n += raw[((y + dy) * 720 + x + dx) * 3 + k]!; return n / 81 }))
  expect(apart(shown, exported)).toBeLessThan(12)
})

import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import { expect, type Page, test } from '@playwright/test'
import { Library } from './library'

let lib: Library
test.beforeEach(() => { lib = new Library() })
test.afterEach(async () => { await lib.close(); expect(lib.errors).toEqual([]) })
test.setTimeout(180_000)
const id = (name: string, page?: Page) => lib.id(name, page)
const seconds = async () => Number(await id('clipLength').getAttribute('data-seconds'))

/** Pictures of made-up data, when SIMPLECUT_SHOTS names a folder for them. */
const shot = async (page: Page, name: string) => { if (process.env.SIMPLECUT_SHOTS) await page.screenshot({ path: `${process.env.SIMPLECUT_SHOTS}/${name}.png` }) }

test('an event, then a film from it', async () => {
  await lib.launch()
  await id('createFirstEvent').click({ timeout: 60_000 })
  await id('eventName').fill('Fixture trip')
  const count = id('footageCount')
  await expect(count).toHaveText(/^(\d+) of \1 selected$/)
  const all = Number((await count.innerText()).split(' ')[0])
  await expect(id('createEvent')).toBeInViewport({ ratio: 1 })
  await id('footageDropZone').locator('[data-testid^=include-]').first().click()
  await expect(count).toHaveText(`${all - 1} of ${all} selected`)
  await expect(id('eventWhen-now')).toBeChecked()
  await id('eventWhen-tonight').click()
  await id('createEvent').click()

  const row = id('event-Fixture trip')
  await expect(row).toContainText(/tonight|starts/i)
  await id('cancel').click()
  await expect(row).toContainText(/not analyzed/i)
  await expect(id('analyzeMenu')).toBeVisible()

  await id('section-projects').click()
  await id('newProject').click()
  await id('projectTitle').fill('Fixture film')
  await expect(id('pick-Fixture trip')).toBeChecked()  // the only footage there is, analyzed or not
  await id('createProject').click()
  await id('page-media').click()
  await expect(lib.page.getByText('Fixture trip').first()).toBeVisible()
  await id('page-story').click()
  await expect(id('proposeStory')).toBeDisabled()  // the questions wait for analysis
  await expect(id('makeFilm')).toBeDisabled()  // and nothing starts before SimpleCut knows what the film is about
  await id('storyBrief').fill('The day at the beach')
  await expect(id('makeFilm')).toBeEnabled()
  await id('backToLibrary').click()
  await expect(id('project-Fixture film')).toBeVisible()
})

test('a slow drive: the window closes at once, and the event says its videos are being added', async () => {
  const page = await lib.launch()
  // the engine hears of the videos only when the test says so
  await lib.app.evaluate(({ ipcMain }) => {
    type Handler = (e: unknown, ...args: unknown[]) => Promise<unknown>
    const all = (ipcMain as unknown as { _invokeHandlers: Map<string, Handler> })._invokeHandlers, was = all.get('request')!, g = globalThis as unknown as { drive: () => void }
    const answers = new Promise<void>((r) => { g.drive = r })
    all.set('request', async (e, ...args) => { if (args[0] === 'POST' && String(args[1]).endsWith('/sources')) await answers; return was(e, ...args) })
  })
  await id('createFirstEvent').click({ timeout: 60_000 })
  await id('eventName').fill('Slow trip')
  await expect(id('footageCount')).toHaveText(/selected$/)
  const count = Number((await id('footageCount').innerText()).split(' ')[0])
  await id('eventWhen-tonight').click()
  await id('createEvent').click()
  await expect(id('createEvent')).toBeHidden({ timeout: 5000 })
  const row = id('event-Slow trip')
  await expect(row).toContainText(`Adding ${count} videos…`)
  await row.dblclick()
  await expect(id('addingVideos')).toContainText(`Adding ${count} videos…`)
  await expect(page.getByText('Adding your videos')).toBeVisible()
  await shot(page, 'event-adding')
  await lib.app.evaluate(() => (globalThis as unknown as { drive: () => void }).drive())
  await expect(id('addingVideos')).toBeHidden()
  await expect(page.locator('[data-testid^=newVideo-]')).toHaveCount(count)
  await id('backToEvents').click()
  await expect(row).toContainText(/tonight|starts/i)
})

test('the introduction', async () => {
  const page = await lib.launch({ welcome: true }), next = id('tourNext'), at = (name: string) => expect(id('tour')).toHaveAttribute('data-page', name)
  await expect(id('exampleWords')).toContainText('dogs', { timeout: 60_000 })
  await expect(id('fits')).toContainText(/needs \d+ GB of/)  // whether this computer can, before anything else
  await id('example-surf').click()
  await expect(id('exampleWords')).toContainText('surfing')
  await expect(page.locator('[data-shot=jump]')).toBeVisible()
  await next.click(); await at('footage')
  await page.keyboard.press('ArrowRight'); await at('films')
  await id('exampleChange').click()
  await expect(page.locator('[data-shot=swim]')).toBeVisible()
  await id('tourBack').click(); await at('footage')
  await next.click(); await next.click(); await next.click(); await next.click(); await at('ai')
  await expect(next).toHaveText('Set up later')
  await expect(id('pickModel').getByRole('radio', { checked: true })).toContainText('Suggested for this')
  await expect(id('appsNote')).toContainText('Couldn’t find Ollama or LM Studio')
  await expect(id('chooseAI')).toContainText('Required')
  const size = await id('downloadAI').textContent()
  await id('pickPainter').click()  // the optional part: less to download without it
  await expect(id('downloadAI')).not.toHaveText(size!)
  await id('pickPainter').click()
  await expect(id('downloadAI')).toHaveText(size!)
  await id('downloadAI').click()
  await expect(next).toHaveText('Next')
  await expect(id('chooseAI')).toContainText('The AI is ready', { timeout: 60_000 })
  await next.click(); await at('start')
  await id('welcomeAdd').click()
  await expect(id('eventName')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(id('createFirstEvent')).toBeVisible()  // seen once, it doesn't come back by itself
  await page.reload()
  await expect(id('createFirstEvent')).toBeVisible()
  await lib.app.evaluate(({ Menu }) => { Menu.getApplicationMenu()!.items.flatMap((i) => i.submenu?.items ?? []).find((i) => i.label === 'Welcome to SimpleCut')!.click() })
  await at('welcome')
})

test('the introduction finds Ollama: nothing big to download, and another address is under Advanced', async () => {
  const made: string[] = []
  const ollama = createServer((req, res) => {
    // the model is small enough to be offered on GitHub's Macs, which have 7 GB of memory
    let body = ''
    req.on('data', (d) => { body += d })
    req.on('end', () => {
      const say = (x: object) => { res.setHeader('Content-Type', 'application/json'); res.end(JSON.stringify(x)) }, model = { name: 'qwen3.5:9b', size: 5_100_000_000, capabilities: ['completion', 'vision'] }
      if (req.url === '/api/tags') say({ models: [model] })
      else if (req.url === '/v1/models') say({ data: [model, ...made.map((name) => ({ name }))].map((m) => ({ id: m.name })) })
      else if (req.url === '/api/ps') say({ models: [{ name: made[0] ?? model.name, context_length: made.length ? 65536 : 4096 }] })
      else if (req.url === '/api/create') { made.push((JSON.parse(body) as { model: string }).model); say({ status: 'success' }) }
      else if (req.url === '/v1/chat/completions') say({ choices: [{ message: { role: 'assistant', content: '{"what": "colour bars"}' } }], usage: { prompt_tokens: 9, completion_tokens: 9 } })
      else say({})
    })
  })
  await new Promise<void>((r) => ollama.listen(0, '127.0.0.1', r))
  try {
    lib.apps = { ollama: `http://127.0.0.1:${(ollama.address() as AddressInfo).port}` }
    const page = await lib.launch({ welcome: true }), next = id('tourNext')
    await expect(next).toBeVisible({ timeout: 60_000 })
    for (let i = 0; i < 5; i++) await next.click()
    await expect(id('appsNote')).toContainText('Found Ollama')
    await expect(id('pickModel').getByRole('radio', { checked: true })).toContainText('qwen3.5:9b')
    await expect(id('downloadAI')).toContainText('Use Ollama and download')
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-ollama.png` })
    await page.getByText('Advanced', { exact: true }).click()
    await id('otherComputer').click()
    await expect(id('machineAddress')).toBeVisible()
    await page.keyboard.press('Escape')
    await id('downloadAI').click()
    await expect(id('trial')).toContainText('Ollama works', { timeout: 30_000 })
    expect(made).toEqual(['simplecut-qwen3.5:9b'])
    await expect(id('chooseAI')).toContainText('The AI is ready', { timeout: 60_000 })
    await expect(next).toHaveText('Next')
    if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}-ollama-works.png` })
  } finally { ollama.closeAllConnections(); ollama.close() }
})

test('the cut plays', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  await expect(id('timeline')).toBeVisible({ timeout: 15_000 })
  const playhead = id('playhead')
  await id('clip-T003.01').click()
  await expect(playhead).toContainText('0:05')
  await page.keyboard.press('Space')
  await expect(playhead).toContainText('0:06')
  await page.keyboard.press('Space')

  // the clip on its own: where it is, the ruler, then back to the storyboard
  await id('clip-T003.01').dblclick()
  await expect(page.getByText('March 3 · clip 1 of 1')).toBeVisible()
  const ruler = id('timelineRuler')
  await ruler.click({ position: { x: 4, y: 8 } })
  await expect(playhead).toContainText('0:00')
  await page.keyboard.press('Escape')
  await expect(id('clip-T001.01')).toBeVisible()
  await expect(ruler).toBeHidden()
})

test('keys work on the storyboard and the clip', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  await id('clip-T001.01').click()
  await page.keyboard.press('ArrowRight')
  await expect(id('playhead')).toContainText('0:00')
  await page.keyboard.press('Shift+ArrowRight')
  await expect(id('playhead')).toContainText('0:01')
  await page.keyboard.press('l')
  await expect(id('playhead')).toContainText('0:02')
  await page.keyboard.press('k')
  await page.keyboard.press('Enter')
  await expect(id('clipLength')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(id('clipLength')).toBeHidden()
})

test('editing the cut', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  const first = id('clip-T001.01'), second = id('clip-T001.02')
  await first.dblclick()
  await expect(page.getByText('Kids run along the beach').first()).toBeVisible()

  // swap to another part of the same recording: the must-have it showed is still there
  await id('swap-0').click()
  await page.keyboard.press('Escape')
  await expect(second).toBeVisible()
  await expect(id('leftOut')).toBeHidden()

  // take it out: nobody is told it's missing, and it can come back
  await second.click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Remove' }).click()
  await expect(second).toBeHidden()
  await expect(id('leftOut')).toContainText('1 must-have left out')
  await expect(id('addMustHave-1')).toBeHidden()
  await shot(page, 'must-have-left-out')
  await id('bringBackMust').click()
  await page.getByRole('menuitem').first().click()
  await expect(first).toBeVisible()
  await expect(id('leftOut')).toBeHidden()

  // undo three times: back to the seeded cut
  await page.keyboard.press('ControlOrMeta+z')
  await expect(first).toBeHidden()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(first).toBeHidden()
  await page.keyboard.press('ControlOrMeta+z')
  await expect(first).toBeVisible()
  await expect(second).toBeHidden()

  // trim with the buttons, then by dragging the end
  await first.dblclick()
  await id('trimOut-0.5').click()
  await expect(id('clipLength')).toContainText('2.5 s')
  const box = (await id('trimEndHandle').boundingBox())!, x = box.x + box.width / 2, y = box.y + box.height / 2
  await page.mouse.move(x, y); await page.mouse.down()
  await page.mouse.move(x + 60, y, { steps: 5 }); await page.mouse.move(x + 160, y, { steps: 8 })
  await expect.poll(seconds).toBeGreaterThan(3)  // it says so while dragging
  await page.mouse.up()
  await expect.poll(seconds).toBeGreaterThan(3)
  await expect(id('trimStartHandle')).toBeVisible()
  await expect(page.locator('main')).toHaveAttribute('aria-busy', 'false')  // saved
  await page.keyboard.press('Escape')

  // the last chapter's only clip can't go: the engine says why
  await id('clip-T003.01').dblclick()
  await id('removeClip').click()
  await expect(id('errorToast')).toContainText('A chapter needs at least one clip')
  await page.keyboard.press('Escape')

  // another shot from the same day takes the first clip's place
  await first.dblclick()
  await id('moreLikeThis').click()
  await id('use-T001.02').click()
  await page.keyboard.press('Escape')
  await expect(second).toBeVisible()
})

test('the timeline: the whole film, and dragging the edges of a clip', async () => {
  const page = await lib.seed().launch(), box = async (name: string) => (await id(name).boundingBox())!
  await lib.openCut()
  await page.getByRole('radio', { name: 'Timeline' }).click()
  for (const clip of ['lane-T001.01', 'lane-T002.01', 'lane-T003.01']) await expect(id(clip)).toBeVisible()
  await id('lane-T001.01').click()
  const drag = async (edge: 'lane-start' | 'lane-end', by: number) => {
    const b = await box(edge), x = b.x + b.width / 2, y = b.y + b.height / 2
    await page.mouse.move(x, y); await page.mouse.down(); await page.mouse.move(x + by / 2, y, { steps: 4 }); await page.mouse.move(x + by, y, { steps: 4 })
  }

  // longer: the clips after it make room while the mouse is still down, and it stays when let go
  const was = await seconds(), next = await box('lane-T002.01')
  await drag('lane-end', 120)
  await expect(id('trimLabel')).toBeVisible()
  await expect.poll(async () => (await box('lane-T002.01')).x).toBeGreaterThan(next.x + 30)
  await page.mouse.up()
  await expect(id('trimLabel')).toBeHidden()
  expect(await seconds()).toBeGreaterThan(was)

  // a later start makes it shorter, and undo puts it back
  const longer = await seconds()
  await drag('lane-start', 80); await page.mouse.up()
  await expect(id('trimLabel')).toBeHidden()
  expect(await seconds()).toBeLessThan(longer)
  await page.keyboard.press('ControlOrMeta+z')
  await expect.poll(seconds).toBe(longer)

  // what a right-click and a double-click did before
  await id('lane-T002.01').click({ button: 'right' })
  await page.getByRole('menuitem', { name: 'Lock' }).click()
  await expect(id('lane-T002.01')).toHaveAccessibleName(/locked/)
  await id('lane-T002.01').dblclick()
  await expect(id('recordingTrack')).toBeVisible({ timeout: 15_000 })
  await id('closeOverlay').click()
  await expect(id('recordings')).toBeHidden()

  // the page opens the way it was left
  await id('page-audio').click(); await id('page-cut').click()
  await expect(id('lane-T001.01')).toBeVisible()
  await page.getByRole('radio', { name: 'Storyboard' }).click()
  await expect(id('clip-T001.01')).toBeVisible()
})

test('the storyboard: lock, reorder, and a change in words', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  const order = () => page.locator('[data-testid^=clip-T]').evaluateAll((els) => els.map((e) => (e as HTMLElement).dataset.testid))
  expect(await order()).toEqual(['clip-T001.01', 'clip-T002.01', 'clip-T003.01'])
  await id('clip-T001.01').dragTo(id('clip-T002.01'), { targetPosition: { x: 58, y: 40 } })
  await expect.poll(order).toEqual(['clip-T002.01', 'clip-T001.01', 'clip-T003.01'])
  await id('undo').click()
  await expect.poll(order).toEqual(['clip-T001.01', 'clip-T002.01', 'clip-T003.01'])
  await id('clip-T002.01').click({ button: 'right' })
  await page.getByRole('menuitem', { name: /^Lock/ }).click()
  await expect(id('clip-T002.01')).toHaveAccessibleName(/locked/i)
})

test('marking a moment', async () => {
  await lib.seed().launch()
  await lib.openCut()
  await id('clip-T001.01').dblclick()
  await id('showRecording').click()
  await expect(id('markMoment')).toBeVisible({ timeout: 15_000 })
  const track = id('recordingTrack'), box = (await track.boundingBox())!
  // footage the film doesn't use, then M
  await track.click({ position: { x: box.width * 0.6, y: box.height / 2 } })
  await lib.page.keyboard.press('m')
  await expect(id('recordingsNotice')).toBeVisible()
  await lib.page.keyboard.press('Escape')  // closes the recordings
  await expect(id('recordings')).toBeHidden()
  await lib.page.keyboard.press('Escape')  // back to the storyboard
  const added = id('clip-T001.02')
  await expect(added).toHaveAccessibleName(/your marked moment/)
  await expect(id('markerNotice')).toBeVisible()
  await id('undo').click()
  await expect(added).toBeHidden()
})

test('finding music online asks first', async () => {
  await lib.seed('--copy-previews').launch()
  await id('section-music').click({ timeout: 60_000 })
  await id('findMusic').click()
  await expect(id('turnOnMusicOnline')).toBeVisible()
  await expect(id('musicOnlineQuery')).toBeHidden()
  await id('turnOnMusicOnline').click()
  await expect(id('musicOnlineQuery')).toBeVisible()
  await id('findMusicDone').click()
  const settings = lib.page
  await id('sidebarSettings').click()
  await id('settings-music', settings).click()
  await expect(settings.getByTestId('musicOnline')).toBeChecked()
  await id('settings-privacy', settings).click()
  await expect(id('privacyMusicOnline', settings)).toBeVisible()
})

test('choosing music', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  await id('page-audio').click()
  await expect(id('musicWhy')).toContainText('plays throughout')
  await expect(id('track-Sunny fixture')).toBeVisible()
  await page.getByRole('radio', { name: 'One per chapter' }).click()
  const second = id('trackFor-March 3'), picked = () => second.evaluate((s: HTMLSelectElement) => s.selectedOptions[0]?.text)
  await second.selectOption({ label: 'Sunny fixture · 0:20' })
  await expect.poll(picked).toMatch(/^Sunny/)
  await id('useSuggestion').click()
  await expect(id('trackFor-*')).toBeVisible()
  await expect(id('musicLaneFull')).toBeVisible()
  await expect(id('naturalLevel')).toBeVisible()
  await expect(id('snapToBeat')).toBeChecked()
  await id('snapToBeat').click()
  await expect(id('snapToBeat')).not.toBeChecked()
  await id('page-deliver').click()
  await expect(id('export')).toBeEnabled()
  await expect(page.getByText('Calm fixture by Fixture band (CC BY 4.0)')).toBeVisible()
})

test('a film without music can be exported', async () => {
  await lib.seed().launch()
  await lib.openCut()
  await id('page-audio').click()
  await id('trackFor-*').selectOption({ label: 'No music' })
  await expect(id('useSuggestion')).toBeVisible()
  await id('page-deliver').click()
  await expect(id('noMusic')).toContainText('only its own sound')
  await id('export').click()
  await expect(id('exportDone')).toBeVisible({ timeout: 120_000 })
})

test('saving the film', async () => {
  const page = await lib.seed().launch()
  await lib.openCut()
  await id('page-deliver').click()
  await expect(page.getByRole('radio', { name: '1080p' })).toBeChecked()
  await page.getByRole('radio', { name: '4K' }).click()
  await expect(page.getByText("won't look sharper")).toBeVisible()  // the fixtures are 1080p at most
  await page.getByRole('radio', { name: '1440p' }).click()
  await expect(id('bitrate')).toBeHidden()
  await page.getByText('Advanced').click()
  await page.getByRole('radio', { name: 'HEVC' }).click()
  await expect(id('bitrate')).toContainText('Automatic (17 Mbps)')
  await id('bitrate').selectOption('12')
  await expect(id('bitrate')).toContainText('12 Mbps')
  await id('export').click()
  await expect(id('exportDone')).toBeVisible({ timeout: 120_000 })
  await expect(id('exportedAs')).toContainText(/^1440p · \d+ MB$/)
  await id('page-audio').click(); await id('page-deliver').click()
  await expect(page.getByRole('radio', { name: '1440p' })).toBeChecked()  // kept for the next one
  await id('export').click(); await id('cancelExport').dispatchEvent('click')  // at once: a fast computer is done in a second
  await expect(id('export')).toBeEnabled({ timeout: 30_000 })
})

test('settings', async () => {
  await lib.seed('--copy-previews').launch()
  await expect(id('project-Fixture film')).toBeVisible({ timeout: 60_000 })
  const s = lib.page
  await id('sidebarSettings').click()
  await id('settings-machines', s).click()
  const machine = async (name: string, address: string, model: string) => {
    await id('addMachine', s).click()
    await id('machineName', s).fill(name); await id('machineAddress', s).fill(address); await id('machineModel', s).fill(model)
  }
  // a machine at home that isn't running
  await machine('Spare', 'http://127.0.0.1:9', 'test-model')
  await expect(id('outsideWarning', s)).toBeHidden()
  await id('saveMachine', s).click()
  await expect(id('saveMachine', s)).toBeHidden()
  await expect(id('machine-Spare', s)).toContainText('Unreachable')

  // one outside says what goes there, and the button says so too
  await machine('Sam PC', 'https://sam-pc.invalid:8443', 'm')
  await lib.size(1280, 800)  // the smallest window still shows it beside the button
  await expect(id('outsideWarning', s)).toBeInViewport({ ratio: 1 })
  await expect(id('outsideWarning', s)).toContainText('sam-pc.invalid')
  expect(await id('outsideWarning', s).evaluate((e) => { const b = e.getBoundingClientRect(); return e.contains(document.elementFromPoint(b.left + b.width / 2, b.bottom - 6)) })).toBe(true)
  await expect(id('saveMachine', s)).toHaveText(/add and send footage there/i)
  await id('saveMachine', s).click()
  await expect(id('machine-Sam PC', s)).toBeVisible()
  await id('settings-privacy', s).click()
  await expect(id('privacyStatement', s)).toContainText('sam-pc.invalid')
  await expect(id('privacyStatement', s)).toContainText('outside your home network')

  // clearing previews asks first
  await id('settings-library', s).click()
  await id('clearPreviews', s).click()
  await s.getByRole('dialog').last().getByRole('button', { name: /clear previews/i }).click()
  await expect(id('clearPreviews', s)).toBeDisabled()

  // no recognition, no People
  await id('settings-people', s).click()
  await id('recogniseFaces', s).click()
  await s.getByRole('button', { name: /keep them/i }).click()
  await expect(id('section-people')).toBeHidden()
})

test('a newer version', async () => {
  const page = 'https://github.com/harsha-illuri/simplecut/releases/'
  const kind = process.platform === 'win32' ? 'exe' : 'dmg', linux = process.platform === 'linux'
  let tag = 'v9.1.0', asked = 0
  const github = createServer((_, res) => { asked++; res.setHeader('content-type', 'application/json'); res.end(JSON.stringify({ tag_name: tag, html_url: `${page}tag/${tag}`, body: '## New\r\n- **Faster** exports, [see](https://x.invalid)\r\n- Songs fade out\r\n\r\nThanks for trying it.',
    assets: [{ name: `evil.${kind}`, browser_download_url: `https://evil.invalid/a.${kind}` }, ...['dmg', 'exe'].map((k) => ({ name: `SimpleCut-9.1.0.${k}`, browser_download_url: `${page}download/${tag}/SimpleCut-9.1.0.${k}` }))] })) }).listen(0, '127.0.0.1')
  await new Promise((r) => github.once('listening', r))
  try {
    lib.updates = `http://127.0.0.1:${(github.address() as AddressInfo).port}/latest`
    const w = await lib.seed().launch()
    await lib.app.evaluate(({ shell }) => { shell.openExternal = async (u) => { (globalThis as { opened?: string }).opened = u } })
    await id('updateAvailable').click({ timeout: 60_000 })
    await expect(id('updateNotes').getByRole('listitem').first()).toHaveText('Faster exports, see')
    await shot(w, 'update')
    await id('downloadUpdate').click()
    await expect.poll(() => lib.app.evaluate(() => (globalThis as { opened?: string }).opened)).toBe(linux ? `${page}tag/v9.1.0` : `${page}download/v9.1.0/SimpleCut-9.1.0.${kind}`)
    await expect(id('downloadUpdate')).toBeHidden()

    // off: the line goes and nothing asks again
    const s = lib.page
  await id('sidebarSettings').click()
    await id('settings-privacy', s).click()
    await id('checkForUpdates', s).click()
    await expect(id('updateAvailable')).toBeHidden()
    const before = asked
    await lib.app.close(); await lib.launch()
    await expect(id('sidebarSettings')).toBeVisible({ timeout: 60_000 })
    await lib.page.waitForTimeout(500)
    expect(asked).toBe(before)

    // asked for by hand it still looks; the same or an older version is no news
    tag = 'v0.0.9'
    await lib.app.evaluate(({ Menu }) => { Menu.getApplicationMenu()!.items.flatMap((i) => i.submenu?.items ?? []).find((i) => i.label === 'Check for Updates…')!.click() })
    await expect(id('errorToast')).toContainText('is the newest version')
    await expect(id('updateAvailable')).toBeHidden()
  } finally { github.close() }
})

test('downloading the built-in AI', async () => {  // stand-in files (engine/models_fake.py)
  await lib.seed().launch()
  await expect(id('project-Fixture film')).toBeVisible({ timeout: 60_000 })
  const s = lib.page
  await id('sidebarSettings').click()
  await id('settings-machines', s).click()
  await expect(id('model-qwen3.5-9b', s)).toContainText(/Suggested for this (Mac|PC)/)
  await expect(id('model-qwen3.6-35b-a3b', s)).toContainText(process.platform === 'darwin' ? 'Needs 48 GB of memory' : 'Needs 24 GB of graphics memory')
  await shot(s, 'builtin-before')
  await id('download-qwen3.5-9b', s).click()
  await expect(id('modelProgress', s)).toContainText(/Downloading .* of 8 MB/)
  await id('pauseDownload', s).click()
  await expect(id('modelProgress', s)).toContainText('Paused at')
  await shot(s, 'builtin-paused')
  await id('resumeDownload', s).click()
  await expect(id('model-qwen3.5-9b', s)).toContainText('In use', { timeout: 30_000 })
  await expect(id('helpers', s)).toContainText('Downloaded')
  await expect(id('modelProgress', s)).toBeHidden()
  await expect(id('machine-Built-in AI', s)).toContainText('Connected')
  await expect(id('machineIndicator')).toContainText('Built-in AI')
  await shot(s, 'builtin-after')
  // deleting it takes it off the list of machines
  await s.getByRole('button', { name: 'More for Qwen3.5 9B' }).click()
  await s.getByRole('menuitem', { name: /delete/i }).click()
  await s.getByRole('dialog').last().getByRole('button', { name: /^delete$/i }).click()
  await expect(id('machine-Built-in AI', s)).toBeHidden()
  await expect(id('download-qwen3.5-9b', s)).toBeEnabled()
})

test('naming people', async () => {
  const page = await lib.seed().launch()
  await id('section-people').click({ timeout: 60_000 })
  await id('nameThem-Fixture trip').click()
  await id('ignore-c2').click()
  await expect(id('ignore-c2')).toBeHidden()
  // a typed name is saved by Done, without Return
  await id('who-c1').fill('Mia')
  await expect(id('namingDone')).toContainText('Save 1')
  await id('namingDone').click()
  const card = id('person-Mia')
  await expect(card).toContainText('1 event')
  await expect(id('nameThem-Fixture trip')).toBeHidden()
  await id('star-Mia').click()
  await card.click()
  await expect(page.getByRole('button', { name: 'Not Mia' })).toBeVisible()
  await page.keyboard.press('Escape')
})

test('an event\'s videos', async () => {
  const page = await lib.seed().launch()
  await id('section-events').click({ timeout: 60_000 })
  await id('openEvent').click()
  const tile = id('recordingTile-T001'), other = id('recordingTile-T003')
  await expect(tile).toHaveAccessibleName(/Shots done/)
  await expect(tile).not.toHaveAccessibleName(/Unusable/)
  await expect(other).toBeVisible()
  await expect(id('analyzeNew')).toBeVisible()
  const fresh = page.locator('[data-testid^=newVideo-]').first(), name = (await fresh.getAttribute('data-testid'))!
  await fresh.click({ button: 'right' })
  await page.getByRole('menuitem', { name: /remove from event/i }).click()
  await page.getByRole('dialog').getByRole('button', { name: /remove video/i }).click()
  await expect(id(name)).toBeHidden()
  await id('findRecording').fill('GX0100')
  await expect(tile).toBeHidden()
  await expect(other).toBeVisible()
  await id('eventTitle').fill('Island trip')
  await page.keyboard.press('Enter')
  await id('backToEvents').click()
  await expect(id('event-Island trip')).toBeVisible()
})

test('videos while an event is analysing', async () => {
  await lib.seed('--half').launch()
  await id('section-events').click({ timeout: 60_000 })
  await id('openEvent').click()
  await expect(id('recordingTile-T001')).toHaveAccessibleName(/Description done/)
  await expect(id('recordingTile-T002')).toHaveAccessibleName(/Description not yet/)
  await expect(id('recordingTile-T002')).not.toHaveAccessibleName(/Unusable/)
  await expect(id('recordingTile-T003')).toHaveAccessibleName(/Unusable: too dark/)
})

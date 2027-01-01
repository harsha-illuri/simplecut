import { mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, type Locator, type Page, test } from '@playwright/test'
import axe from 'axe-core'
import { Library } from './library'

/** Every screen of a synthetic library at both sizes and in both themes: nothing cut off, nothing too small to press,
 * nothing a screen reader can't read. Pictures go to TOUR (default test-results/tour). */
const here = import.meta.dirname, pictures = process.env.TOUR ?? join(here, '../test-results/tour')
const SIZES = [[1440, 900], [1280, 800]] as const
let lib: Library
const problems: string[] = []
const id = (name: string, page?: Page) => lib.id(name, page)

test.beforeEach(() => { lib = new Library(); problems.length = 0; mkdirSync(pictures, { recursive: true }) })
test.afterEach(async () => { await lib.close(); expect.soft(lib.errors).toEqual([]); expect(problems).toEqual([]) })
test.setTimeout(10 * 60_000)

/** What's wrong with the page as it stands. A clip on the timeline is as wide as it is long, so its size isn't judged. */
const check = () => {
  const out: string[] = [], shown = (e: Element) => e.checkVisibility({ visibilityProperty: true, opacityProperty: true }), says = (e: Element) => `<${e.tagName.toLowerCase()} ${e.getAttribute('data-testid') ?? ''} "${(e.getAttribute('aria-label') ?? e.textContent ?? '').slice(0, 40)}">`
  const top = [...document.querySelectorAll(':popover-open:not(.toast-place)')].at(-1) ?? [...document.querySelectorAll('dialog[open]')].at(-1) ?? document.body
  if (document.documentElement.scrollWidth > innerWidth) out.push(`the page is ${document.documentElement.scrollWidth} wide`)
  for (const e of top.querySelectorAll<HTMLElement>('button, select, input, textarea, [role=button], [role=slider]')) {
    if (!shown(e) || e.closest('[inert]') || e.closest('.visually-hidden') || e.closest('.trim, [data-testid=recordingTrack], .lanes-view .lane-row')) continue
    const b = e.getBoundingClientRect(), dense = !!e.closest('.dense, .settings, .recordings, .list-row')
    const least = e.closest('.dense .seg, .settings .seg') ? 28 : dense ? 32 : 44, hit = e.closest('label')?.getBoundingClientRect() ?? b
    if (e.matches('button, select, [role=button]') && !e.matches('select > button') && (hit.height < least - .5 || hit.width < least - .5)) out.push(`${says(e)} is ${Math.round(hit.width)}×${Math.round(hit.height)}`)
    const sideways = e.closest('.shelf-songs, .lanes-view')
    if (!sideways && (b.right > innerWidth + 1 || b.left < -1)) out.push(`${says(e)} runs off the side`)
    if (e.matches('.btn.v-primary') && e.closest('.film-page, .cut, .project, dialog') && b.bottom > innerHeight + 1) out.push(`${says(e)} is below the window`)
    for (const box of e.closest('.panel') ? [e.closest('.panel')!.getBoundingClientRect()] : []) if (!sideways && !e.closest('.side-scroll') && b.right > box.right + 1) out.push(`${says(e)} runs out of its panel`)
    if (e.matches('select') && e.firstElementChild!.getBoundingClientRect().right > b.right - 16) out.push(`${says(e)} spills out`)
    if (e.matches('.btn') && e.scrollWidth > e.clientWidth + 1) out.push(`${says(e)} has more words than room`)
  }
  for (const e of top.querySelectorAll<HTMLElement>('.panel, .side, .side-scroll, .cut-board, .sheet, dialog')) if (shown(e) && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX !== 'visible') out.push(`<${e.className}> is cut off by ${e.scrollWidth - e.clientWidth}`)
  // What a stretched or squashed control looks like, whatever stretched it.
  for (const e of top.querySelectorAll<HTMLElement>('.iconbtn, .check input, .face, .dot, .mark')) if (shown(e) && Math.abs(e.offsetWidth - e.offsetHeight) > 1) out.push(`${says(e)} .${e.className || 'check'} isn't square: ${e.offsetWidth}×${e.offsetHeight}`)
  for (const e of top.querySelectorAll<HTMLElement>('.check')) if (shown(e)) {
    const box = e.querySelector('input')!.getBoundingClientRect(), tick = e.querySelector('.icon')!.getBoundingClientRect()
    if (Math.abs(box.x + box.width / 2 - tick.x - tick.width / 2) > 1.5 || Math.abs(box.y + box.height / 2 - tick.y - tick.height / 2) > 1.5) out.push(`${says(e)}'s tick isn't in its box`)
  }
  // Words over other words, words sliced through, and words cut short with no way to read the rest.
  const lines: { r: DOMRect; e: HTMLElement; words: string }[] = [], walk = document.createTreeWalker(top, NodeFilter.SHOW_TEXT)
  while (walk.nextNode()) {
    const e = walk.currentNode.parentElement!, words = walk.currentNode.textContent!.trim()
    if (!words || !shown(e) || e.closest('.visually-hidden, option, select, svg, script, style, .playhead, .toast-place') || e.closest('[popover]:not(:popover-open)')) continue
    const range = document.createRange()
    range.selectNodeContents(walk.currentNode)
    for (const line of range.getClientRects()) {
      let [l, t, right, b] = [line.left, line.top, line.right, line.bottom], sliced = false
      for (let up: HTMLElement | null = e; up && up !== top.parentElement; up = up.parentElement) {
        const s = getComputedStyle(up)
        if (s.overflowX === 'visible' && s.overflowY === 'visible') continue
        const c = up.getBoundingClientRect(), scrolls = /auto|scroll/.test(s.overflowY)
        if (!scrolls && !up.matches('.two-lines') && (c.bottom < b - 4 || c.top > t + 4) && c.bottom > t + 4 && c.top < b - 4) sliced = true
        l = Math.max(l, c.left); t = Math.max(t, c.top); right = Math.min(right, c.right); b = Math.min(b, c.bottom)
      }
      if (right - l < 2 || b - t < 2 || b < 0 || t > innerHeight) continue
      if (sliced) out.push(`words sliced through: "${words.slice(0, 50)}"`)
      lines.push({ r: new DOMRect(l, t, right - l, b - t), e, words })
    }
    e.dispatchEvent(new PointerEvent('pointerover', { bubbles: true }))
    const short = e.closest<HTMLElement>('.clip-text, .two-lines, .lane > span, .part span')
    if (short && (short.scrollWidth > short.clientWidth + 1 || short.scrollHeight > short.clientHeight + 2) && (!e.closest('[title]') || (e.closest('.btn') && !e.closest<HTMLElement>('.btn')!.title))) out.push(`cut short with no way to read it: "${words.slice(0, 60)}"`)
  }
  for (const [i, a] of lines.entries()) for (const b of lines.slice(i + 1)) {
    if (a.e === b.e) continue
    const w = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left), h = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top)
    // A line's box is taller than its letters, and what sticks to an edge may cover what scrolls under it.
    if (w > 3 && h > Math.min(a.r.height, b.r.height) * .4 && getComputedStyle(a.e.closest<HTMLElement>('.side, .sidebar, .composer') ?? a.e).position !== 'sticky' && !b.e.closest('.edit-foot')) out.push(`words over words: "${a.words.slice(0, 40)}" and "${b.words.slice(0, 40)}"`)
  }
  return [...new Set(out)]
}

async function look(name: string, page = lib.page, sizes: readonly (readonly [number, number])[] = SIZES) {
  for (const [w, h] of sizes) {
    await lib.size(w, h, page)
    for (const theme of ['dark', 'light'] as const) {
      await page.evaluate((t) => window.desktop.setAppearance(t), theme)
      await page.waitForFunction((t) => matchMedia(`(prefers-color-scheme: ${t})`).matches, theme)
      await page.waitForTimeout(250)
      await page.waitForFunction(() => document.getAnimations().every((a) => a.effect?.getTiming().iterations === Infinity || a.playState !== 'running'))
      await page.waitForFunction(() => [...document.images].every((i) => i.complete || i.getBoundingClientRect().top > innerHeight || !i.checkVisibility() || !!i.closest('.day')), undefined, { timeout: 15_000 }).catch(() => problems.push(`${name}: a picture never loaded`))
      const at = `${name} ${w} ${theme}`
      await page.screenshot({ path: join(pictures, `${name}-${w}-${theme}.png`) })
      problems.push(...(await page.evaluate(check)).map((x) => `${at}: ${x}`))
      await page.evaluate(axe.source)
      problems.push(...(await page.evaluate(async () => {
        const r = await (window as unknown as { axe: typeof axe }).axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] })
        return r.violations.flatMap((v) => v.nodes.filter((n) => v.id !== 'target-size' || !/class="(lane |handle )/.test(n.html)).map((n) => `${v.id}: ${n.html.slice(0, 140)} ${n.any[0]?.message ?? ''}`))
      })).map((x) => `${at}: ${x}`))
    }
  }
}
const escape = async (page = lib.page) => { await page.keyboard.press('Escape'); await page.waitForTimeout(150) }

/** Open something with a press, look, close it; afresh at each size, since a menu closes when the window changes. */
async function open(name: string, what: Locator, page = lib.page, sizes: readonly (readonly [number, number])[] = SIZES, button: 'left' | 'right' = 'left') {
  for (const s of sizes) { await lib.size(s[0], s[1], page); await what.click({ button }); await look(name, page, [s]); await escape(page) }
}

test('the introduction', async () => {
  const page = await lib.launch({ welcome: true })
  await expect(id('tourNext')).toBeVisible({ timeout: 60_000 })
  for (const name of ['welcome', 'footage', 'films', 'people', 'private', 'ai', 'start']) {
    await expect(id('tour')).toHaveAttribute('data-page', name)
    if (name === 'ai') await expect(id('downloadAI')).toBeVisible()
    await look(`0-${name}`)
    if (name !== 'start') await id('tourNext').click()
  }
  await expect(page.locator('[data-testid=tourSkip]')).toHaveCount(0)
})

test('the library', async () => {
  await lib.launch()
  await expect(id('createFirstEvent')).toBeVisible({ timeout: 60_000 })
  await look('01-empty')
  await lib.app.close()
  lib.seed()
  const page = await lib.launch()
  await expect(id('project-Fixture film')).toBeVisible({ timeout: 60_000 })
  await look('02-films')
  await id('newProject').click(); await look('02b-new-film'); await escape()
  await id('section-events').click()
  await look('03-footage')
  await id('newEvent').click(); await expect(id('footageCount')).toBeVisible(); await page.waitForTimeout(1500); await look('03b-new-event'); await escape()
  await id('openEvent').click(); await look('04-event')
  await open('04b-event-menu', id('eventMore'))
  await id('eventAddFootage').click(); await page.waitForTimeout(1000); await look('04c-add-videos'); await escape()
  await id('section-people').click(); await look('05-people')
  await id('nameThem-Fixture trip').click(); await look('05b-name-people')
  await id('who-c1').fill('Mia'); await page.keyboard.press('Enter'); await id('who-c2').fill('M'); await look('05c-one-named'); await escape()
  await id('person-Mia').click(); await look('05d-person'); await escape()
})

test('music', async () => {
  const page = await lib.seed().launch()
  await id('section-music').click({ timeout: 60_000 })
  await expect(id('track-Calm fixture')).toBeVisible()
  await look('06-music')
  await id('findMusic').click(); await look('06b-asks-first')
  await id('turnOnMusicOnline').click()
  await expect(id('shelf-season')).toBeVisible({ timeout: 20_000 })
  await look('06c-find-music')
  const listen = page.locator('[data-testid^=listenOnline-]').first()
  await listen.click(); await look('06d-playing', page, [SIZES[0]]); await listen.click()
  await page.locator('[data-testid^=songMenu-]').first().click()
  await page.getByRole('menuitem', { name: /more like this/i }).click()
  await expect(id('musicOnlineBack')).toBeVisible(); await look('06e-like-this')
  lib.errors = lib.errors.filter((e) => !e.includes('ERR_NAME_NOT_RESOLVED'))  // the made-up song has no sound
  for (const [words, name] of [['zznothing', '06f-no-results'], ['zzdown', '06g-error'], ['zzlimit', '06h-limit']] as const) {
    await id('musicOnlineQuery').fill(words); await page.keyboard.press('Enter'); await page.waitForTimeout(1200); await look(name, page, [SIZES[1]])
  }
})

test('a film', async () => {
  const page = await lib.seed().launch()
  await id('project-Fixture film').click({ timeout: 60_000 })
  for (const name of ['media', 'analyze', 'story', 'cut', 'audio', 'deliver']) { await id(`page-${name}`).click(); await page.waitForTimeout(700); await look(`1-${name}`) }
  await id('jobsIndicator').click(); await look('1-work', page, [SIZES[0]]); await escape()
  await id('page-story').click()
  for (const a of await page.locator('[data-testid^=answer-]:not([data-testid=answer-plan])').all()) { const n = (await a.getAttribute('data-testid'))!; await a.click(); await look(`2-story-${n.slice(7)}`) }
  await id('page-audio').click(); await page.getByRole('radio', { name: 'One per chapter' }).click(); await page.waitForTimeout(500); await look('1-audio-chapters')
  await id('page-cut').click(); await open('3-clip-menu', id('clip-T002.01'), page, [SIZES[0]], 'right')
  await id('clip-T001.01').dblclick(); await page.waitForTimeout(500); await look('3-clip')
  await id('moreLikeThis').click(); await expect(id('use-T001.02')).toBeVisible(); await look('3-clip-more')
  await id('swap-0').click(); await expect(id('removeClip')).toBeEnabled(); await id('removeClip').click(); await expect(id('undo')).toBeEnabled(); await escape(); await expect(id('leftOut')).toBeVisible(); await look('3-cut-notice')
  await id('page-deliver').click(); await page.getByRole('radio', { name: '4K' }).click(); await page.getByText('Advanced').click(); await look('1-deliver-advanced'); await id('export').click(); await expect(id('exportDone')).toBeVisible({ timeout: 120_000 }); await look('1-deliver-done')
  await id('backToLibrary').click(); await look('02c-films-saved')
})

test('one clip: color, framing, words', async () => {
  const page = await lib.seed().launch()
  await id('project-Fixture film').click({ timeout: 60_000 }); await id('page-cut').click()
  await id('clip-T001.01').dblclick(); await id('clipTab-color').click(); await id('look-film').click(); await expect(id('look-film')).toBeEnabled(); await page.waitForTimeout(600); await look('4-color')
  await page.getByText('More sliders').click(); await look('4-color-more')
  await open('4-color-copy', id('copyColor'), page, [SIZES[0]])
  await id('clipTab-frame').click(); await page.getByRole('radio', { name: '½×' }).click(); await expect(id('speedNote')).toBeVisible(); await look('4-frame')
  await id('clipTab-title').click(); await look('4-title-empty')
  await id('titleText').fill('A day at the sea'); await id('titleNote').fill('March 2026'); await page.keyboard.press('Enter'); await expect(id('titlePlace')).toBeVisible(); await page.waitForTimeout(800); await look('4-title')
})

test('camera LUTs', async () => {
  const cube = join(lib.root, 'S-Log3 to Rec709.cube')
  writeFileSync(cube, `LUT_3D_SIZE 2\n${[0, 1].flatMap((b) => [0, 1].flatMap((g) => [0, 1].map((r) => `${r} ${g} ${b * .7}`))).join('\n')}\n`)
  const page = await lib.seed().launch()
  await lib.app.evaluate(({ dialog }, p) => { dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [p], bookmarks: [] }) }, cube)
  await id('section-events').click(); await id('newEvent').click(); await expect(id('showLuts')).toBeVisible({ timeout: 20_000 }); await look('5-lut-offer')
  await id('showLuts').click(); await id('newLuts').locator('select').first().selectOption({ label: 'Add a LUT file…' }); await page.waitForTimeout(800); await look('5-lut-new'); await escape()
  await id('openEvent').click(); await id('eventMore').click(); await id('eventLuts').click(); await expect(page.locator('.lut-row').first()).toBeVisible({ timeout: 20_000 })
  await page.locator('.lut-row select').first().selectOption({ index: 1 }); await page.waitForTimeout(1500); await look('5-lut-event')
  await id('lutsDone').click(); await page.waitForTimeout(500); await look('5-lut-stale')
})

test('recordings', async () => {
  await lib.seed().launch()
  await id('section-events').click({ timeout: 60_000 })
  await id('openEvent').click()
  const w = lib.page; await id('eventRecordings').click()
  await expect(id('recordingTrack', w)).toBeVisible({ timeout: 15_000 })
  await look('7-recordings')
  const box = (await id('recordingTrack', w).boundingBox())!
  await id('recordingTrack', w).click({ position: { x: box.width * .6, y: box.height / 2 } })
  await w.keyboard.press('m'); await expect(id('recordingsNotice', w)).toBeVisible()
  await look('7-recordings-marked')
  await id('recordingTab-color').click(); await expect(id('noFilm')).toBeVisible(); await look('7-recordings-no-film')
  await id('noFilm').getByRole('button').click(); await expect(id('look-film')).toBeVisible({ timeout: 15_000 }); await id('look-film').click()
  await expect(id('edited-T001')).toBeVisible(); await id('copyEdits').click(); await w.waitForTimeout(600); await look('7-recordings-color')
  await w.getByText('More sliders').click(); await look('7-recordings-color-more')
  await open('7-recordings-use', id('useEditsFor')); await open('7-recordings-menu', id('recording-T002'), w, SIZES, 'right')
  await id('recordingTab-frame').click(); await look('7-recordings-frame')
})

test('settings', async () => {
  await lib.seed('--copy-previews').launch()
  await expect(id('project-Fixture film')).toBeVisible({ timeout: 60_000 })
  const s = lib.page, sizes = [[1280, 800]] as const; await id('sidebarSettings').click()
  for (const pane of ['machines', 'library', 'overnight', 'privacy', 'people', 'films', 'music', 'advanced']) { await id(`settings-${pane}`, s).click(); await s.waitForTimeout(400); await look(`8-${pane}`, s, sizes) }
  await id('settings-machines', s).click(); await id('addMachine', s).click()
  await id('machineName', s).fill('Sam PC'); await id('machineAddress', s).fill('https://sam-pc.invalid:8443'); await id('machineModel', s).fill('m')
  await expect(id('outsideWarning', s)).toBeVisible(); await look('8-machine-outside', s, sizes); await escape(s)
  await id('settings-music', s).click(); await s.getByTestId('musicOnline').click(); await id('connectOpenverse', s).click(); await look('8-openverse', s, sizes); await escape(s)
})

test('work in progress', async () => {
  const page = await lib.seed('--half').launch()
  await id('section-events').click({ timeout: 60_000 })
  await look('9-footage-half'); await id('openEvent').click(); await look('9-event-half')
  await id('section-projects').click(); await look('9-films-half')
  await id('project-Fixture film').click(); await id('page-analyze').click(); await page.waitForTimeout(700); await look('9-analyze-half')
})

test('a full library, with everything opened', async () => {
  const page = await lib.seed('--busy').launch(), film = page.getByTestId('project-Two weeks at the coast with everyone, the long version')
  await expect(film).toBeVisible({ timeout: 60_000 })
  await look('b-films')
  await open('b-films-footage', id('startEvents')); await open('b-films-length', id('startLength')); await open('b-films-menu', film, page, SIZES, 'right')
  await open('b-films-new', id('newProject')); await open('b-films-jobs', id('jobsIndicator'))
  await id('section-events').click(); await look('b-footage')
  for (const name of ['Two weeks at the coast with everyone', "Sofia's 40th birthday party", 'Odds and ends']) { await id(`event-${name}`).click(); await look(`b-footage-${name.slice(0, 6).trim()}`) }
  await open('b-footage-menu', id('event-Odds and ends'), page, SIZES, 'right')
  await id('event-November').click(); await open('b-footage-analyze', id('analyzeMenu'))
  await id('event-Odds and ends').dblclick(); await look('b-event-failed'); await id('backToEvents').click()
  await id('event-Two weeks at the coast with everyone').dblclick(); await look('b-event')
  await open('b-event-kind', id('eventKindPicker')); await open('b-event-films', page.getByRole('button', { name: /^In \d film/ })); await open('b-event-video-menu', page.locator('[data-testid^=recordingTile-]').first(), page, SIZES, 'right')
  await id('findRecording').fill('zz'); await look('b-event-none-found'); await id('findRecording').fill('')
  const w = page, sizes = SIZES; await id('eventRecordings').click()
  await expect(id('recordingTrack', w)).toBeVisible({ timeout: 15_000 }); await look('b-recordings', w, sizes); await open('b-recordings-filter', id('recordingsFilter', w), w, sizes); await id('closeOverlay').click()
  await id('section-people').click(); await look('b-people'); await open('b-people-menu', id('person-Mia'), page, SIZES, 'right')
  await id('person-Mia').click(); await look('b-person'); await open('b-person-same', page.getByRole('button', { name: 'Same person as…' })); await escape()
  await id('section-music').click(); await look('b-music'); await open('b-music-menu', id('track-Calm fixture'), page, SIZES, 'right')

  await id('section-projects').click(); await film.click()
  for (const name of ['media', 'analyze', 'story', 'cut', 'audio', 'deliver']) { await id(`page-${name}`).click(); await page.waitForTimeout(700); await look(`b-${name}`) }
  await id('page-analyze').click(); await open('b-analyze-day', page.getByRole('combobox', { name: 'Day' }))
  await id('page-audio').click(); await page.getByRole('radio', { name: 'One per chapter' }).click(); await page.waitForTimeout(500); await look('b-audio-chapters'); await open('b-audio-track', page.locator('[data-testid^=trackFor-]').first())
  await id('page-cut').click(); await page.getByRole('radio', { name: 'Timeline' }).click(); await page.waitForTimeout(500); await look('b-timeline')
  await open('b-timeline-menu', page.locator('[data-testid^=lane-T]').nth(3), page, SIZES, 'right')
  await id('timelineFit').click(); await look('b-timeline-fit'); await page.getByRole('radio', { name: 'Storyboard' }).click()
  await page.locator('[data-testid^=clip-T]').nth(2).dblclick(); await page.waitForTimeout(500); await look('b-clip')
  await id('moreLikeThis').click(); await page.waitForTimeout(500); await look('b-clip-more')
})

test('a full settings window', async () => {
  await lib.seed('--busy').launch()
  await expect(id('newProject')).toBeVisible({ timeout: 60_000 })
  const s = lib.page, sizes = [[1280, 800]] as const; await id('sidebarSettings').click()
  for (const pane of ['machines', 'library', 'overnight', 'privacy', 'people', 'films', 'music', 'advanced']) {
    await id(`settings-${pane}`, s).click(); await s.waitForTimeout(400); await look(`b8-${pane}`, s, sizes)
    if (pane === 'advanced') await s.getByText('For troubleshooting').click()
    expect(await s.locator('.settings').innerText(), pane).not.toMatch(/toml|endpoint|\bengine\b|\bproxy|proxies|libx264|videotoolbox|transnet/i)
    await s.locator('.settings').evaluate((e) => { for (const x of [e, ...e.querySelectorAll('*')]) x.scrollTop = 1e5 }); await look(`b8-${pane}-end`, s, sizes)
  }
  await id('settings-machines', s).click(); const more = s.locator('[data-testid^=machineMenu-]').first(); await open('b8-machine-menu', more, s, sizes); await more.click(); await s.getByRole('menuitem', { name: 'Edit…' }).click(); await expect(s.getByRole('textbox', { name: 'Name' })).toBeFocused(); await look('b8-machine-edit', s, sizes)
})

// Opens the player on a two-minute film of synthetic clips, to try by hand. Close the window to finish.
import { _electron } from '@playwright/test'
import { dir, make, songs, takes } from './make-media.mjs'

make()
const app = await _electron.launch({ args: ['.'], env: { ...process.env, SIMPLECUT_PAGE: 'player', SIMPLECUT_MEDIA: dir } })
const page = await app.firstWindow()
await page.waitForFunction(() => 'player' in window)
const clips = [...Array(24).keys()].map((i) => {
  const takeIn = (i * 7.3) % 50
  return { id: `${i}`, url: `media://local${takes[[0, 5, 1, 3, 2, 5, 4][i % 7]].file}`, takeIn, takeOut: takeIn + 3 + (i % 4) }
})
const music = [{ url: `media://local${songs[0].file}`, at: 0, length: 40, offset: 0, duration: 45 }, { url: `media://local${songs[1].file}`, at: 40, length: 200, offset: 0, duration: 200 }]
await page.evaluate((film) => window.open_(film), { clips, music, musicLevel: 0.05, naturalLevel: 0.3, duck: 8 })
if (process.env.SIMPLECUT_TEST) { console.log('film', await page.evaluate(() => window.player.duration)); await app.close() }
else await app.waitForEvent('close', { timeout: 0 })

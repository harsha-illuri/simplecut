import { delimiter, join } from 'node:path'
import { app, dialog } from 'electron'
import { doing } from '../shared/jobs'
import { setUpAppearance } from './appearance'
import { config } from './config'
import { Engine } from './engine'
import { listen, makeHandlers, pushKeys } from './ipc'
import { allowFile, allowFolder, registerScheme, serveMedia } from './media'
import { setUpMenu } from './menu'
import { finished, nameOf } from './notify'
import { followUpdates } from './updates'
import { closed, followTheme, openMain, tell } from './windows'

registerScheme()
if (process.platform === 'win32') app.commandLine.appendSwitch('disable-features', 'CalculateNativeWinOcclusion')  // the film keeps playing when another window covers it

if (process.platform === 'linux') { app.setName('SimpleCut'); app.setDesktopName('simplecut.desktop') }  // which entry in the menu the window belongs to (install.sh)

const testing = process.env.SIMPLECUT_TEST === '1'
const onlyPage = !!process.env.SIMPLECUT_PAGE  // the gallery and the player's page need no engine
// Always this folder, installed or not: one named after the app would be the library's own.
app.setPath('userData', process.env.SIMPLECUT_USER_DATA ?? join(app.getPath('appData'), 'simplecut-desktop'))

const engine = new Engine()
if (!app.requestSingleInstanceLock() && !testing) app.quit()
app.on('second-instance', () => { openMain().focus() })

void app.whenReady().then(() => {
  setUpAppearance()
  followTheme()
  setUpMenu()
  serveMedia({ get: (path) => engine.picture(path), file: async (path) => (await engine.get<{ path: string }>(path))?.path ?? null, library: () => config().library })
  for (const dir of (process.env.SIMPLECUT_MEDIA ?? '').split(delimiter).filter(Boolean)) allowFolder(dir)
  if (testing) app.dock?.hide()
  listen(makeHandlers(engine))
  if (!onlyPage) {
    allowFolder(config().library)
    engine.onFile = allowFile
    engine.onState = (s) => { if (s.phase === 'connected') void pushKeys(engine); tell('engine-state', s) }
    engine.onJobs = (jobs) => tell('jobs', jobs)
    engine.onFinished = (job) => { tell('job-finished', job); void finished(engine, job) }
    void engine.start()
    followUpdates()
  }
  openMain()
  app.on('activate', () => openMain())
})

app.on('window-all-closed', () => app.quit())

let quitting = false
/** Quitting stops the engine and its jobs, so say so first when work is going or waiting. */
async function mayQuit(): Promise<boolean> {
  if (testing || !engine.active.length) return true
  const running = engine.active.find((j) => j.state === 'running')
  const n = engine.active.length
  const tonight = engine.active.filter((j) => j.not_before > Date.now() / 1000).length
  const { response } = await dialog.showMessageBox({
    type: 'question', buttons: [running ? 'Keep Working' : 'Keep Open', 'Quit'], defaultId: 0, cancelId: 0,
    message: running ? `SimpleCut is ${doing(running, await nameOf(engine, running))}` : tonight ? `${tonight} job${tonight === 1 ? ' is' : 's are'} waiting for tonight` : `${n} job${n === 1 ? ' is' : 's are'} waiting to run`,
    detail: running ? 'Quitting stops it. It picks up where it left off the next time you open SimpleCut.' : 'They only run while SimpleCut is open. Leave it open, or they start the next time you open it.',
  })
  return response === 1
}

app.on('before-quit', (e) => {
  if (quitting) return
  e.preventDefault()
  void mayQuit().then(async (yes) => {
    if (!yes) { if (closed()) openMain(); return }
    quitting = true
    await engine.stop()
    app.quit()
  })
})


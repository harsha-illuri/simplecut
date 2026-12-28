// Builds the app and packs it into dist/SimpleCut-<version>-<commit>.dmg, or on Windows into an installer, .exe.
// The engine, its Python and ffmpeg go inside (scripts/engine.sh, engine.py on Windows), so it needs nothing else on the computer.
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, renameSync, rmSync } from 'node:fs'
import { join, resolve } from 'node:path'

const here = resolve(import.meta.dirname, '..'), repo = resolve(here, '..')
const windows = process.platform === 'win32'
const run = (program, args) => execFileSync(program, args, { cwd: here, stdio: 'inherit', shell: windows })  // pnpm is a script there
const git = (...args) => execFileSync('git', args, { cwd: repo, encoding: 'utf8' }).trim()

const { version } = JSON.parse(readFileSync(join(here, 'package.json'), 'utf8'))
const commit = git('rev-parse', '--short', 'HEAD') + (git('status', '--porcelain') ? '-changed' : '')
rmSync(join(here, 'release'), { recursive: true, force: true })
rmSync(join(here, 'out'), { recursive: true, force: true })
if (windows) run('uv', ['run', '--no-project', '--python', '3.12', 'scripts/engine.py'])
else run('sh', ['scripts/engine.sh'])
run('pnpm', ['build'])
if (windows) {
  run('pnpm', ['exec', 'electron-builder', '--win', '-c.artifactName=SimpleCut.${ext}'])
  const exe = join(repo, 'dist', `SimpleCut-${version}-${commit}.exe`)
  mkdirSync(join(repo, 'dist'), { recursive: true })
  rmSync(exe, { force: true })
  renameSync(join(here, 'release/SimpleCut.exe'), exe)
  console.log(exe)
  process.exit()
}
run('pnpm', ['exec', 'electron-builder', '--mac', '-c.artifactName=SimpleCut.${ext}'])

const app = join(here, 'release/mac-arm64/SimpleCut.app')
run('codesign', ['--verify', '--deep', '--strict', app])
const dmg = join(repo, 'dist', `SimpleCut-${version}-${commit}.dmg`)
mkdirSync(join(repo, 'dist'), { recursive: true })
rmSync(dmg, { force: true })
run('hdiutil', ['convert', '-quiet', 'release/SimpleCut.dmg', '-format', 'ULMO', '-o', dmg])  // packed tighter than electron-builder can
run('hdiutil', ['verify', '-quiet', dmg])
console.log(dmg)

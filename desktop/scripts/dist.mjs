// Builds the app and packs it into dist/SimpleCut-<version>-<commit>.dmg.
// The engine, its Python and ffmpeg go inside (scripts/engine.sh), so it needs nothing else on the computer.
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, rmSync } from 'node:fs'
import { join, resolve } from 'node:path'

const here = resolve(import.meta.dirname, '..'), repo = resolve(here, '..')
const run = (program, args) => execFileSync(program, args, { cwd: here, stdio: 'inherit' })
const git = (...args) => execFileSync('git', args, { cwd: repo, encoding: 'utf8' }).trim()

const { version } = JSON.parse(readFileSync(join(here, 'package.json'), 'utf8'))
const commit = git('rev-parse', '--short', 'HEAD') + (git('status', '--porcelain') ? '-changed' : '')
rmSync(join(here, 'release'), { recursive: true, force: true })
rmSync(join(here, 'out'), { recursive: true, force: true })
run('sh', ['scripts/engine.sh'])
run('pnpm', ['build'])
run('pnpm', ['exec', 'electron-builder', '--mac', '-c.artifactName=SimpleCut.${ext}'])

const app = join(here, 'release/mac-arm64/SimpleCut.app')
run('codesign', ['--verify', '--deep', '--strict', app])
const dmg = join(repo, 'dist', `SimpleCut-${version}-${commit}.dmg`)
mkdirSync(join(repo, 'dist'), { recursive: true })
rmSync(dmg, { force: true })
run('hdiutil', ['convert', '-quiet', 'release/SimpleCut.dmg', '-format', 'ULMO', '-o', dmg])  // packed tighter than electron-builder can
run('hdiutil', ['verify', '-quiet', dmg])
console.log(dmg)

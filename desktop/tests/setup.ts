import { execFileSync } from 'node:child_process'
import { join } from 'node:path'

/** Makes the synthetic videos the tests use, unless they're already there. */
export default function setup(): void {
  const tests = join(import.meta.dirname, '../../tests/fixtures')
  execFileSync(join(import.meta.dirname, '../../.venv/bin/python'), ['-c', 'import make_fixtures; make_fixtures.build()'],
    { cwd: tests, stdio: 'inherit', env: { ...process.env, PATH: `/opt/homebrew/bin:/usr/local/bin:${process.env.PATH}` } })
}

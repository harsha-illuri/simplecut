import { execFileSync } from 'node:child_process'
import { join } from 'node:path'
import { python } from './library'

/** Makes the synthetic videos the tests use, unless they're already there. */
export default function setup(): void {
  const tests = join(import.meta.dirname, '../../tests/fixtures')
  execFileSync(python, ['-c', 'import make_fixtures; make_fixtures.build()'],
    { cwd: tests, stdio: 'inherit' })
}

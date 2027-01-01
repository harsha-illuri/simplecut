import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { app, safeStorage } from 'electron'

/** API keys, encrypted with a key only this user's account holds (the Mac's Keychain, Windows' DPAPI, Linux's keyring). Tests keep them
 * in memory and never touch either. Windows never get to read one. */

const memory = process.env.SIMPLECUT_TEST === '1' ? {} as Record<string, string> : null
const file = () => join(app.getPath('userData'), 'keys.json')

function all(): Record<string, string> {
  if (memory) return memory
  try { return JSON.parse(readFileSync(file(), 'utf8')) as Record<string, string> } catch { return {} }
}

export function key(name: string): string | null {
  const v = all()[name]
  if (!v || memory) return v ?? null
  try { return safeStorage.decryptString(Buffer.from(v, 'base64')) } catch { return null }
}

export function setKey(name: string, value: string | null): void {
  const next = all()
  if (value && !memory && !safeStorage.isEncryptionAvailable()) throw new Error('This computer has nowhere safe to keep a key.')
  if (value) next[name] = memory ? value : safeStorage.encryptString(value).toString('base64')
  else delete next[name]
  if (memory) return
  mkdirSync(app.getPath('userData'), { recursive: true })
  writeFileSync(file(), JSON.stringify(next), { mode: 0o600 })
}

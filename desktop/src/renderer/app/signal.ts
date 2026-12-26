import { useSyncExternalStore } from 'react'

/** A value many views share, outside the engine's data: what's open, what just went wrong. */
export interface Signal<T> { get: () => T; set: (v: T | ((now: T) => T)) => void; use: () => T }

export function signal<T>(first: T): Signal<T> {
  let value = first
  const hearing = new Set<() => void>()
  const get = () => value
  const listen = (f: () => void) => { hearing.add(f); return () => { hearing.delete(f) } }
  return {
    get, use: () => useSyncExternalStore(listen, get),
    set: (v) => {
      const next = typeof v === 'function' ? (v as (now: T) => T)(value) : v
      if (Object.is(next, value)) return
      value = next
      hearing.forEach((f) => f())
    },
  }
}

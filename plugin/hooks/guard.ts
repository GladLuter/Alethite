// Pure helpers: no engine calls, so the test runs them alone.
import type { Snap } from '../types'
import { T } from './text'

export const CACHE_MS = 3_600_000

type Row = [model: string, write1h: number, read: number]

const SONNET5: Row = ['sonnet-5', 4, 0.2] // also the price of an unknown model

// USD per MTok, most specific first; the same models and numbers as cc_token_audit.py (scripts/test_prices.py checks), change both
const PRICES: Row[] = [
  ['opus-5-5', 8, 0.2], ['opus-5', 10, 0.5], ['opus-4-8', 10, 0.5], ['opus-4-7', 10, 0.5], ['opus-4-6', 10, 0.5], ['opus-4-5', 10, 0.5],
  ['sonnet-5-5', 4, 0.1], SONNET5, ['sonnet-4-6', 6, 0.3], ['sonnet-4-5', 6, 0.3],
  ['haiku-5-5', 0.2, 0.01], ['haiku-4-5', 2, 0.1],
  ['fable-5-2', 16, 0.2], ['mythos-5-2', 16, 0.2], ['fable-5-1', 20, 0.25], ['mythos-5-1', 20, 0.25], ['fable-5', 20, 1],
]
const HAIKU55_LONG: Row = ['haiku-5-5', 1, 0.05] // haiku-5-5 with a context over 100k

export const price = (model: string, tokens: number, isExpired: boolean) => {
  const id = model.toLowerCase().replace(/[^a-z0-9]+/g, '-')
  const [, write, read] = id.includes('haiku-5-5') && tokens > 100_000 ? HAIKU55_LONG : PRICES.find(([key]) => id.includes(key)) ?? SONNET5
  return (tokens / 1e6) * (isExpired ? write : read)
}

export const cacheState = (at: number | null, now: number) =>
  at === null ? 'unknown' : now - at >= CACHE_MS ? 'expired' : 'warm'

export const size = (tokens: number | null) => (tokens === null ? '?' : `${Math.round(tokens / 1000)}k`)
// whole minutes the cache still lasts; the status line and the band both say it
export const minutesLeft = (at: number | null, now: number) => Math.ceil((CACHE_MS - (now - (at ?? now))) / 60_000)

export const statusText = (tokens: number | null, at: number | null, now: number) => {
  const state = cacheState(at, now)
  const cache = state === 'warm' ? T.cacheLeft(minutesLeft(at, now)) : state === 'expired' ? T.cacheExpired : T.cacheUnknown
  return T.ctx(size(tokens), cache)
}

export const isStale = (s: Snap, minTokens: number, idleMinutes: number) =>
  s.at !== null && (s.tokens ?? 0) > minTokens && s.now - s.at > idleMinutes * 60_000

// A lean agent runs its commands in the foreground: one it left in the background would wake it again on a cold cache.
export const shouldDenyBackground = (type: string | undefined, background: unknown) => type?.startsWith('alethite:') === true && ['true', '1'].includes(String(background).toLowerCase())

// A resume of a cold agent is stopped once: only an agent that is found, not running, not stopped for this end already, and older than its cache lasts.
export const shouldStop = (a: { found: boolean; age: number | null; limit: number }, running: boolean, stoppedBefore: boolean) =>
  a.found && !running && !stoppedBefore && a.age !== null && a.age > a.limit

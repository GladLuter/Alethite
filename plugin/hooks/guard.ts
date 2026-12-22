// Pure helpers: no engine calls, so the test runs them alone.
import type { Snap } from '../types'
import { T } from './text'

export const CACHE_MS = 3_600_000 // the cache lifetime while no request has told it

// The lifetime the last request wrote the cache for (an API key, a cloud provider or usage credits give 5 minutes); undefined: it wrote nothing.
export const lifetimeOf = (u: { cache_creation_input_tokens?: number; ephemeral_5m_input_tokens?: number; ephemeral_1h_input_tokens?: number }) => {
  const long = u.ephemeral_1h_input_tokens ?? 0
  const short = Math.max(u.ephemeral_5m_input_tokens ?? 0, (u.cache_creation_input_tokens ?? 0) - long) // /cost too prices a write of no named lifetime as 5 minutes
  return short + long === 0 ? undefined : short > long ? 300_000 : CACHE_MS
}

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

export const price = (model: string, tokens: number, isExpired: boolean, ttl = CACHE_MS) => {
  const id = model.toLowerCase().replace(/[^a-z0-9]+/g, '-')
  const [, write, read] = id.includes('haiku-5-5') && tokens > 100_000 ? HAIKU55_LONG : PRICES.find(([key]) => id.includes(key)) ?? SONNET5
  return (tokens / 1e6) * (isExpired ? write * (ttl < CACHE_MS ? 0.625 : 1) : read) // the table has the 1-hour write (2x input); 5 minutes is 1.25x
}

export const cacheState = (at: number | null, now: number, ttl = CACHE_MS) =>
  at === null ? 'unknown' : now - at >= ttl ? 'expired' : 'warm'

export const size = (tokens: number | null) => (tokens === null ? '?' : `${Math.round(tokens / 1000)}k`)
// whole minutes the cache still lasts; the status line and the band both say it
export const minutesLeft = (at: number | null, now: number, ttl = CACHE_MS) => Math.ceil((ttl - (now - (at ?? now))) / 60_000)

export const statusText = (tokens: number | null, at: number | null, now: number, ttl = CACHE_MS) => {
  const state = cacheState(at, now, ttl)
  const cache = state === 'warm' ? T.cacheLeft(minutesLeft(at, now, ttl)) : state === 'expired' ? T.cacheExpired : T.cacheUnknown
  return T.ctx(size(tokens), cache)
}

export const isStale = (s: Snap, minTokens: number, idleMinutes: number) =>
  s.at !== null && (s.tokens ?? 0) > minTokens && s.now - s.at > (s.ttl && s.ttl < CACHE_MS ? Math.min(idleMinutes * 60_000, s.ttl - 60_000) : idleMinutes * 60_000)

// A lean agent runs its commands in the foreground: one it left in the background would wake it again on a cold cache.
export const shouldDenyBackground = (type: string | undefined, background: unknown) => type?.startsWith('alethite:') === true && ['true', '1'].includes(String(background).toLowerCase())

// A resume of a cold agent is stopped once: only an agent that is found, not running, not stopped for this end already, and older than its cache lasts.
export const shouldStop = (a: { found: boolean; age: number | null; limit: number }, running: boolean, stoppedBefore: boolean) =>
  a.found && !running && !stoppedBefore && a.age !== null && a.age > a.limit

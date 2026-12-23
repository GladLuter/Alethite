// Pure helpers: no engine calls, so the test runs them alone.
import type { Snap } from '../types'
import { bare } from './lessons'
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

// USD per MTok, most specific first (the first row of a family is its newest model); the same models and numbers as cc_token_audit.py (scripts/test_prices.py checks), change both
const PRICES: Row[] = [
  ['opus-5-6', 8, 0.2], ['opus-5-5', 8, 0.2], ['opus-5', 10, 0.5], ['opus-4-8', 10, 0.5], ['opus-4-7', 10, 0.5], ['opus-4-6', 10, 0.5], ['opus-4-5', 10, 0.5],
  ['sonnet-5-6', 4, 0.1], ['sonnet-5-5', 4, 0.1], SONNET5, ['sonnet-4-6', 6, 0.3], ['sonnet-4-5', 6, 0.3],
  ['haiku-5-5', 0.2, 0.01], ['haiku-4-5', 2, 0.1],
  ['fable-5-2', 16, 0.2], ['mythos-5-2', 16, 0.2], ['fable-5-1', 20, 0.25], ['mythos-5-1', 20, 0.25], ['fable-5', 20, 1],
]
const HAIKU55_LONG: Row = ['haiku-5-5', 1, 0.05] // haiku-5-5 with a context over 100k

// The row of a model; isGuess: the model is not in the table (a newer version of a listed one gets the row of the newest one of its family).
const rowOf = (model: string): { row: Row; isGuess: boolean } => {
  const id = model.toLowerCase().replace(/[^a-z0-9]+/g, '-')
  const found = PRICES.find(([key]) => id.includes(key))
  if (!found) return { row: SONNET5, isGuess: true }
  const isNewer = /^-\d{1,2}(?![a-z0-9])/.test(id.slice(id.indexOf(found[0]) + found[0].length)) // one more version number (a date is longer)
  return { row: isNewer ? PRICES.find(([key]) => key.startsWith(found[0].split('-')[0]!))! : found, isGuess: isNewer }
}
export const isGuessed = (model: string) => rowOf(model).isGuess

export const price = (model: string, tokens: number, isExpired: boolean, ttl = CACHE_MS) => {
  const { row } = rowOf(model)
  const [, write, read] = row[0] === 'haiku-5-5' && tokens > 100_000 ? HAIKU55_LONG : row
  return (tokens / 1e6) * (isExpired ? write * (ttl < CACHE_MS ? 0.625 : 1) : read) // the table has the 1-hour write (2x input); 5 minutes is 1.25x
}

// A cache belongs to one model: the ids with no mark like [1m] and no date are compared.
export const sameModel = (a: string, b: string) => {
  const id = (m: string) => m.toLowerCase().replace(/\[[^\]]*\]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/-\d{8}$/, '')
  return id(a) === id(b)
}

export const cacheState = (at: number | null, now: number, ttl = CACHE_MS) =>
  at === null || at > now + 60_000 ? 'unknown' : now - at >= ttl ? 'expired' : 'warm'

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

// The cg.py commands that are the owner's: the mod asks before each, so the model must not start one through the terminal. A guard against a
// mistake, not a wall: a command built in a quoted string or a variable gets through.
const PYTHON = /(?:^|[\/\\])(?:python[\d.]*|pythonw|py)(?:\.exe)?$|^\$(?:env:)?\w*py\w*$/i
const RUNNER = /(?:^|[\/\\])(?:uv|poetry|pipenv)(?:\.exe)?$/i
// `(`, `$(`, `name=$(` before a word and `)` after it are the shell's; a bracket inside a path stays
const unbracket = (w: string) => w.replace(/^(?:(?:\$?[\w:]+\+?=)?[$@]?\()+/, '').replace(/\)+$/, '')
const ALWAYS = ['forget', 'index-dir', 'facts-decide', 'lesson-save', 'lessons-suggest-no', 'lessons-share', 'catalog-add', 'agents-write', 'agents-run', 'agents-key', 'agents-external', 'agents-set', 'settings-fill', 'bg-start', 'bg-resume', 'handoff-sent', 'sandbox-new', 'sandbox-clear']
// these only when they change something
const CHANGES: Record<string, (rest: string[]) => boolean> = {
  encrypt: r => r[0] !== 'status',
  cleanup: r => r[0] === 'on' || r[0] === 'off',
  job: r => r.includes('install') || r.includes('remove'), // argparse takes `job --minutes 5 install` too
  'bg-queue': r => r.includes('order') || r.includes('remove'),
  index: r => r.some(a => a.startsWith('--r')), // argparse takes --reb for --rebuild
  sync: r => r.some(a => a.startsWith('--sk')),
}

export const ownerCommands = (command: unknown) => {
  if (typeof command !== 'string' || !/cg\.py/i.test(command)) return []
  const found: { sub: string; db: string | undefined; line: string }[] = []
  for (const part of bare(command.replace(/[\\`]\r?\n/g, ' '), '\u0001').split(/[;&|\n]/)) {
    const raw = part.trim().split(/\s+/)
    const words = raw.map(unbracket)
    const script = words.findIndex(w => /(?:^|[\/\\])cg\.py$/i.test(w))
    if (script < 0 || (script > 0 && !words.slice(0, script).some((w, k) => PYTHON.test(w) || (RUNNER.test(w) && words[k + 1] === 'run')))) continue
    let i = script + 1
    let db: string | undefined
    for (; words[i]?.startsWith('-'); i++) {
      const [name, value] = words[i]!.split(/=(.*)/s)
      if (!/^--(?:d|p|l)/.test(name!)) continue // --follow-job takes no value
      let v = value ?? raw[++i] ?? ''
      if (/^[$@]?\(/.test(v)) // `(Join-Path $HOME x)`: one value up to its closing bracket
        for (let open = v.split('(').length - v.split(')').length; open > 0 && i + 1 < raw.length; open += raw[i]!.split('(').length - raw[i]!.split(')').length) v += ` ${raw[++i]}`
      else v = v.replace(/\)+$/, '')
      if (name!.startsWith('--d')) db = v.replaceAll('\u0001', ' ')
    }
    const sub = words[i] ?? ''
    const rest = words.slice(i + 1)
    if (rest.includes('--help') || rest.includes('-h') || !(ALWAYS.includes(sub) || CHANGES[sub]?.(rest))) continue
    found.push({ sub, db, line: part.trim().replaceAll('\u0001', ' ') })
  }
  return found
}

// A `--db` that is not the owner's index: development and tests on copies. The real one is in the home folder of the mod, or in indexDir.
const HOME_WORD = /^(?:~|%userprofile%|\$\{?(?:env:)?(?:home|userprofile)\}?)(?=\/|$)/i
const slashes = (p: string) => p.replace(/\\/g, '/')
const pathForm = (p: string, home: string) => {
  const out: string[] = []
  for (const x of slashes(p).replace(HOME_WORD, () => slashes(home)).replace(/^\/([a-z])\//i, '$1:/').toLowerCase().split('/'))
    if (x === '..' && out.length && out.at(-1) !== '..') out.pop()
    else if (x && x !== '.') out.push(x)
  return out.join('/')
}
// A variable or an expression other than the home folder: what it names is not known here.
export const isUnresolved = (db: string) => /[$`]|%[^%\/]+%|^[(@]/.test(slashes(db).replace(HOME_WORD, ''))
// `indexDir` null: settings.json cannot be read, so any index.db may be the real one.
// shortcut: a relative path is compared as it is written, the folder it starts from is not followed
export const isRealIndex = (db: string, indexDir: string | null | undefined, home = '~') => {
  const p = pathForm(db, home)
  if (indexDir === null) return /(?:^|\/)index\.db$/.test(p)
  return /(?:^|\/)\.claude\/(?:alethite|cacheguard)\/index\.db$/.test(p) || (!!indexDir && p === `${pathForm(indexDir, home)}/index.db`)
}

// Pure side of the memory tools: the cg.py command line for a search and the text the model reads back.
// Everything that touches `$` (tool registration, runCg, the index timer) lives in register.tsx: the loader follows `$` only inside its own file.
import { cut, linesOf, oneLine } from './quote'
import { T } from './text'

// origin: the computer a record came from, null for ours; open: it came through an unencrypted share (of a lesson: held until the owner's yes). hash: of a lesson.
export type Hit = { conv: string; parent: string; ts: string; kind: string; pos: number; snippet: string; open?: boolean; hash?: string; origin?: string | null; id?: number }
export type Row = { ts: string; kind: string; pos: number; text: string; open?: boolean; hash?: string; origin?: string | null }
export type IndexError = { path: string; error: string }

// Other wordings of one search (stage 4): strings only, blank ones and repeats left out, three at most, as cg.py takes them.
// The query and each wording are cut (a pasted trace): with HIDE_MAX of each held value the command line stays under the 32767 of Windows.
const QUERY_CHARS = 2000
const ALSO_CHARS = 1000
const alsoOf = (input: { query: string; also?: unknown }) =>
  Array.isArray(input.also)
    ? [...new Set(input.also.filter((a): a is string => typeof a === 'string' && a.trim() !== '' && a !== input.query))].slice(0, 3).map(a => cut(a, ALSO_CHARS))
    : []

// The query is one `--query=…` item: one starting with `-` would otherwise be read as a flag. `compression`: the level of the setting.
// `hide`: lessonKey of the lessons the mod holds back, `rows`: `rowid:hash:conv` of single records it holds back (a lesson of an open share),
// left out by Python before the merge and the limit, so they take no place of the hits. Values of the index go into argv: one cg.py would
// refuse (which fails the whole search) or with a conv over 40 characters (a lesson's is 20) is not passed, the mod still hides it after the
// search; the last HIDE_MAX of each (the newest, the ones a re-run is for) keep a Windows command line short.
export const HIDE_MAX = 100
export const KEY_FORM = /^[^\0]{1,40}:\d{1,20}$/ // cg.py _hidden: conv:pos
export const ROW_FORM = /^\d{1,20}:[0-9a-f]{1,40}:[^\0]{1,40}$/ // cg.py _hidden_row: rowid:hash:conv, the hash a sha1
export const rowOf = (x: { id?: unknown; hash?: unknown; conv: string }) => `${x.id}:${x.hash}:${x.conv}`
export const isPassable = (k: string, form = KEY_FORM) => form.test(k)
export const fitHide = (ks: readonly string[], form = KEY_FORM) => ks.filter(k => isPassable(k, form)).slice(-HIDE_MAX)
export const recallArgs = (
  input: { query: string; also?: unknown; scope?: string; limit?: number },
  cwd: string,
  model: string,
  compression: string,
  hide: readonly string[] = [],
  rows: readonly string[] = [],
) => [
  'recall',
  `--query=${cut(input.query, QUERY_CHARS)}`,
  ...alsoOf(input).map(a => `--also=${a}`),
  ...(input.scope === 'all' ? ['--all'] : ['--cwd', cwd]),
  '--limit',
  String(Math.min(20, Math.max(1, Math.trunc(Number(input.limit) || 8)))), // the schema's 1..20, which nothing makes the model obey: 0 would find nothing
  '--model',
  model,
  '--compress',
  compression,
  ...fitHide(hide).map(k => `--hide=${k}`),
  ...fitHide(rows, ROW_FORM).map(k => `--hide-row=${k}`),
]

// recall_more takes the scope its recall had: this project by default, `all` for every project.
export const expandArgs = (input: { conv: unknown; pos: unknown; scope?: string }, cwd: string, compression: string) => [
  'expand',
  `--conv=${input.conv}`,
  `--pos=${input.pos}`,
  ...(input.scope === 'all' ? ['--all'] : ['--cwd', cwd]),
  '--compress',
  compression,
]

// Roadmap 25: after each turn of the main agent only this chat's transcripts are indexed (its subagents' too); the words are searchable at once.
export const turnIndexArgs = (sessionId: string) => ['index', '--session', sessionId]
// The vectors of the current chat come on the 10-minute tick, not each turn: at most 30 s of Ollama, on mains power, never beside another embed.
export const tickEmbedArgs = (model: string) => ['embed', '--model', model, '--max-seconds', '30', '--on-mains']
// What `index --session` answered: its unreadable transcripts, none when the answer has no list (an older cg.py, a stand-in in a test).
export const turnIndexErrors = (out: Record<string, unknown>) => (Array.isArray(out.errors) ? (out.errors as IndexError[]) : [])

const day = (ts: string) => ts.slice(0, 10)

// Where a record of another computer came from, before its text: through an open share anyone who can write there could have put it, so the
// model must not take it for the owner's own words. The name comes from the share too: one line, no control characters, 60 code points at most.
const fromOf = (r: { origin?: string | null; open?: boolean }) => {
  if (typeof r.origin !== 'string' || r.origin === '') return ''
  const machine = cut(oneLine(r.origin), 60)
  return `${r.open === true ? T.hitFromOpen(machine) : T.hitFrom(machine)} `
}

// The owner's words of a past chat come back as they were: a permission in them is no permission now.
const oldYes = (shown: { kind: string }[]) => (shown.some(r => r.kind === 'owner') ? `\n${T.oldYes}` : '')

export const formatHits = (hits: Hit[], query: string, scope: string) =>
  hits.length === 0
    ? T.noHits(query, scope)
    : hits.map(h => `${oneLine(`[${day(h.ts)} ${h.kind} conv=${h.conv} pos=${h.pos}]`)} ${fromOf(h)}${linesOf(h.snippet).join(' ').replace(/\s+/g, ' ')}`).join('\n') + oldYes(hits) // conv and kind come from the share as well; \s misses U+0085 and U+001C-U+001E

// A record of another computer is one line: a line break in its text would start a record without the mark of where it came from.
export const formatRows = (rows: Row[]) =>
  rows.length === 0 ? T.noRows : rows.map(r => `${oneLine(`[${day(r.ts)} ${r.kind} pos=${r.pos}]`)} ${fromOf(r)}${r.origin ? oneLine(r.text) : r.text}`).join('\n\n') + oldYes(rows)

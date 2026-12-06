// Pure side of the memory tools: the cg.py command line for a search and the text the model reads back.
// Everything that touches `$` (tool registration, runCg, the index timer) lives in register.tsx: the loader follows `$` only inside its own file.
import { T } from './text'

export type Hit = { conv: string; parent: string; ts: string; kind: string; pos: number; snippet: string; open?: boolean; hash?: string } // open, hash: of a lesson, from cg.py
export type Row = { ts: string; kind: string; pos: number; text: string; open?: boolean; hash?: string }
export type IndexError = { path: string; error: string }

// Other wordings of one search (stage 4): strings only, blank ones and repeats left out, three at most, as cg.py takes them.
const alsoOf = (input: { query: string; also?: unknown }) =>
  Array.isArray(input.also)
    ? [...new Set(input.also.filter((a): a is string => typeof a === 'string' && a.trim() !== '' && a !== input.query))].slice(0, 3)
    : []

// The query is one `--query=…` item: one starting with `-` would otherwise be read as a flag. `compression`: the level of the setting.
export const recallArgs = (input: { query: string; also?: unknown; scope?: string; limit?: number }, cwd: string, model: string, compression: string) => [
  'recall',
  `--query=${input.query}`,
  ...alsoOf(input).map(a => `--also=${a}`),
  ...(input.scope === 'all' ? ['--all'] : ['--cwd', cwd]),
  '--limit',
  String(Math.min(20, Math.max(1, Math.trunc(Number(input.limit) || 8)))), // the schema's 1..20, which nothing makes the model obey: 0 would find nothing
  '--model',
  model,
  '--compress',
  compression,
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

const day = (ts: string) => ts.slice(0, 10)

export const formatHits = (hits: Hit[], query: string, scope: string) =>
  hits.length === 0 ? T.noHits(query, scope) : hits.map(h => `[${day(h.ts)} ${h.kind} conv=${h.conv} pos=${h.pos}] ${h.snippet.replace(/\s+/g, ' ')}`).join('\n')

export const formatRows = (rows: Row[]) => (rows.length === 0 ? T.noRows : rows.map(r => `[${day(r.ts)} ${r.kind} pos=${r.pos}] ${r.text}`).join('\n\n'))

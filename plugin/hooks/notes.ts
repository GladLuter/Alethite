// Pure side of /al-stats: where the notes live in the vault, the summary table, the outbox flush.
// The Obsidian calls (`$.mcp.call`) live in register.tsx: the loader follows `$` only inside its own file.
import { message } from './py'
import { T } from './text'

export type Note = { path: string; content: string }

// functions, not constants: T holds the chosen language only after register() ran
export const summaryPath = () => `${T.statsFolder}/${T.statsSummary}.md`
export const notePath = (host: string, today: string) => `${T.statsFolder}/${today} ${host}.md`

// Sends in order and stops at the first failure; what was not sent is `left`, for the next run.
export const flush = async (queue: Note[], send: (n: Note) => Promise<void>): Promise<{ sent: number; left: Note[]; error?: string }> => {
  let sent = 0
  try {
    for (; sent < queue.length; sent++) await send(queue[sent]!)
  } catch (err) {
    return { sent, left: queue.slice(sent), error: message(err) }
  }
  return { sent, left: [] }
}

const num = (x: unknown, show: (n: number) => string) => (typeof x === 'number' ? show(x) : '—')
const usd = (n: number) => `$${n.toFixed(2)}`
const pct = (n: number) => `${(n * 100).toFixed(1)}%`
const grouped = (n: number) => String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ' ')

// `fronts` are the frontmatters of the folder's files; one that is no measurement (no host) is left out.
export const summaryNote = (fronts: Record<string, unknown>[]) => {
  const rows = fronts
    .filter(f => typeof f.host === 'string' && f.date !== undefined)
    .map(f => ({ date: String(f.date).slice(0, 10), host: f.host as string, f }))
    .sort((a, b) => b.date.localeCompare(a.date) || a.host.localeCompare(b.host))
    .map(({ date, host, f }) => [
      date,
      host,
      f.since === undefined ? '—' : String(f.since).slice(0, 10), // the first day: a week and nine weeks do not compare
      num(f.usd_per_owner_msg, usd),
      num(f.rewrite_share, pct),
      num(f.idle60_share, pct),
      num(f.median_main_context, grouped),
      num(f.owner_msgs, grouped),
      num(f.recall_share, pct), // stage 3: what recall's results cost; a note from before has none
    ])
  const line = (cells: string[]) => `| ${cells.join(' | ')} |`
  return [T.summaryTitle, '', T.summaryHint, '', line(T.summaryColumns), line(T.summaryColumns.map(() => '---')), ...rows.map(line)].join('\n') + '\n'
}

// `/al-stats share [days] [YYYY-MM-DD]` (either may come alone) → the window length and the owner's install day; null for wrong words; undefined
// when it is not share.
export const shareArg = (args: string) => {
  const [verb, ...rest] = args.trim().split(/\s+/)
  if (verb !== 'share') return undefined
  const day = rest.find(w => /^\d{4}-\d{2}-\d{2}$/.test(w)) ?? null
  const nums = rest.filter(w => w !== day)
  const days = nums.length === 0 ? 7 : nums.length === 1 && /^\d+$/.test(nums[0]!) ? Number(nums[0]) : 0
  return days >= 1 && rest.length <= 2 ? { days, installed: day } : null
}

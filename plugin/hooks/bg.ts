// Pure decisions for background runs: what to do when one ends, and what the band row and the finish message say.
import type { BgChain, BgJob, BgQueue, BgRecord, BgRunV1, Snap } from '../types'
import { delayTimes, when } from './band'
import { CACHE_MS } from './guard'
import { orderArg } from './lessons'
import { T } from './text'

// A cache with under 2 minutes left is treated as cold: the wake-up would arrive after it expired.
export const finishAction = (i: { ifCold: BgRunV1['ifCold']; at: number | null; now: number; limits: Snap['limits']; isWorking: boolean }) => {
  if (i.isWorking) return 'wait'
  const isSpent = i.limits.some(l => l.percentUsed >= 100)
  if (i.at !== null && i.now - i.at <= CACHE_MS - 120_000 && !isSpent) return 'wake'
  if (i.ifCold === 'show') return 'show'
  if (!isSpent) return 'newWorker'
  const [afterReset] = delayTimes(i.limits, i.now)
  return afterReset === undefined ? 'show' : { afterReset }
}

// The last full line; a final line without its newline may be half written, so it counts only when it is the only one.
export const lastLine = (text: string) => {
  const lines = text.split('\n')
  const isOpen = !text.endsWith('\n')
  const full = (isOpen ? lines.slice(0, -1) : lines).map(l => l.trim()).filter(Boolean)
  const line = full.at(-1) ?? (isOpen ? lines.at(-1)?.trim() : '')
  return line ? line.slice(0, 80) : '—'
}

const minutes = (from: number, to: number) => Math.max(0, Math.floor((to - from) / 60_000)) || 0 // NaN (bad date) is 0

// The 0.11 row of one run, kept for the records of that version.
export const bgRowV1 = (run: BgRunV1, last: string, now: number): { text: string; tone?: 'error' | 'warning' } => {
  const e = run.ended
  if (!e) return { text: `⏳ ${run.name} · ${T.bgElapsed(minutes(run.started, now))} · ${last} · ${T.bgCold[run.ifCold]}` }
  const end = T.bgEndedAt(when(new Date(e.at).toISOString(), now))
  // code null without `lost` is shown as lost too: exit.json with an error means the command did not start; the watcher sets `lost` when the wrapper vanished
  if (e.lost || e.code === null) return { text: `? ${run.name} · ${end} · ${last} · ${T.bgLost}`, tone: 'warning' }
  return e.code === 0 ? { text: `✓ ${run.name} · ${end} · ${last} · ${T.bgExit(0)}` } : { text: `✗ ${run.name} · ${end} · ${last} · ${T.bgExit(e.code)}`, tone: 'error' }
}

// What the model is told of a run that ended.
export const endNote = (run: BgRunV1, now: number) => {
  const { code, at } = run.ended!
  return T.bgNote(run.name, when(new Date(at).toISOString(), now), code === null ? T.bgUnknown : String(code), run.log)
}

export const finishText = (run: BgRunV1, tail: string[], now: number) => {
  const at = run.ended?.at ?? now
  const code = run.ended?.code
  return T.bgFinish(run.name, code === null || code === undefined ? T.bgUnknown : String(code), when(new Date(at).toISOString(), now), T.bgElapsed(minutes(run.started, at)), tail.slice(-5).join('\n'), run.log)
}

// A 0.11 record as a chain of one job, so everything below treats both alike.
export const asQueue = (rec: BgRunV1, exit: { code: number | null; ended: string; lost?: true } | null, now: number): BgQueue => ({
  rev: 0,
  closed: !!exit,
  auto_restarted: false,
  jobs: [{ id: 1, name: rec.name, command: '', cwd: '', status_file: rec.statusFile ?? null, if_cold: rec.ifCold, report: 'now', expected_minutes: null, state: exit ? (exit.lost ? 'lost' : 'done') : 'running', dir: rec.dir, log: rec.log, started: new Date(rec.started).toISOString(), ended: exit?.ended ?? null, code: exit?.code ?? null, error: null }],
})

// How far a job is: `N/M`, then `N%`, then the time against `expected_minutes` (approximate, never full while it runs).
export const progressOf = (job: BgJob, lastLine: string, now: number): { share: number; isApprox: boolean } | null => {
  const r = /(?<![\d/.-])(\d+)\s*\/\s*(\d+)(?![\d/.-])/.exec(lastLine)
  if (r && Number(r[2]) > 0) return { share: Math.min(1, Number(r[1]) / Number(r[2])), isApprox: false }
  const p = /(\d+(?:[.,]\d+)?)\s*%/.exec(lastLine)
  if (p) return { share: Math.min(1, Number(p[1]!.replace(',', '.')) / 100), isApprox: false }
  const t = job.started ? Date.parse(job.started) : NaN
  if (job.expected_minutes && !Number.isNaN(t)) return { share: Math.max(0, Math.min(0.95, (now - t) / (job.expected_minutes * 60_000))), isApprox: true }
  return null
}

export const progressBar = (share: number) => {
  const n = Math.max(0, Math.min(10, Math.floor(share * 10)))
  return '▰'.repeat(n) + '▱'.repeat(10 - n)
}

// Ended and not yet passed on: "now" ones at once, "end" ones only when the queue is over.
export const readyBatches = (q: BgQueue, delivered: readonly number[], isAlive: boolean): { now: BgJob[]; end: BgJob[] } => {
  const ended = q.jobs.filter(j => (j.state === 'done' || j.state === 'lost') && !delivered.includes(j.id))
  const isOver = q.closed || (!isAlive && !q.jobs.some(j => j.state === 'waiting' || j.state === 'running'))
  return { now: ended.filter(j => j.report === 'now'), end: isOver ? ended.filter(j => j.report === 'end') : [] }
}

export const batchIfCold = (jobs: BgJob[]): 'show' | 'new_worker' => (jobs.some(j => j.if_cold === 'new_worker') ? 'new_worker' : 'show')

// One message for several jobs: each as finishText says it.
export const batchText = (jobs: BgJob[], tails: string[][], now: number) =>
  jobs
    .map((j, i) => {
      const at = j.ended ? Date.parse(j.ended) : now
      const code = j.state === 'lost' || j.code === null ? T.bgUnknown : String(j.code)
      return T.bgFinish(j.name, code, when(new Date(at).toISOString(), now), T.bgElapsed(minutes(j.started ? Date.parse(j.started) : at, at)), (tails[i] ?? []).slice(-5).join('\n'), j.log)
    })
    .join('\n\n')

// The band row of a chain: the running job with its bar, a stopped queue, or the last job that ended.
export const bgRow = (q: BgQueue, last: string, now: number, isAlive: boolean): { text: string; tone?: 'error' | 'warning'; bar?: string; isStopped?: true } => {
  const waiting = q.jobs.filter(j => j.state === 'waiting')
  if (!isAlive && !q.closed && q.auto_restarted && waiting.length) return { text: T.bgStopped(waiting.length), isStopped: true }
  const more = waiting.length ? [T.bgMore(waiting.length)] : []
  const run = q.jobs.find(j => j.state === 'running')
  if (run) {
    const p = progressOf(run, last, now)
    const pct = p ? [`${p.isApprox ? '≈' : ''}${Math.round(p.share * 100)}%`] : []
    const text = [`⏳ ${run.name}`, ...pct, T.bgElapsed(minutes(run.started ? Date.parse(run.started) : now, now)), ...more].join(' · ')
    return p ? { text, bar: progressBar(p.share) } : { text }
  }
  const ended = q.jobs.filter(j => j.ended).sort((a, b) => Date.parse(a.ended!) - Date.parse(b.ended!)).at(-1)
  if (!ended) return { text: waiting[0] ? [`⏳ ${waiting[0].name}`, ...more].join(' · ') : '' }
  const end = T.bgEndedAt(when(ended.ended!, now))
  const tail = more.map(m => ` · ${m}`).join('')
  if (ended.state === 'lost' || ended.code === null) return { text: `? ${ended.name} · ${end} · ${last} · ${T.bgLost}${tail}`, tone: 'warning' }
  return ended.code === 0 ? { text: `✓ ${ended.name} · ${end} · ${last} · ${T.bgExit(0)}${tail}` } : { text: `✗ ${ended.name} · ${end} · ${last} · ${T.bgExit(ended.code)}${tail}`, tone: 'error' }
}

export const isChain = (rec: BgRecord | undefined | null): rec is BgChain => typeof (rec as BgChain | undefined)?.chain === 'string'

// The chain is over and every job that ended was told: its record can go.
export const chainDone = (q: BgQueue, delivered: readonly number[], isAlive: boolean) =>
  (q.closed || (!isAlive && !q.jobs.some(j => j.state === 'waiting' || j.state === 'running'))) && q.jobs.every(j => (j.state !== 'done' && j.state !== 'lost') || delivered.includes(j.id))

// The end of one job as a note in the owner's message (cold cache, "show").
export const jobNote = (j: BgJob, now: number) => T.bgNote(j.name, when(j.ended ?? new Date(now).toISOString(), now), j.state === 'lost' || j.code === null ? T.bgUnknown : String(j.code), j.log)

// What a new worker's handoff says of a chain: the results ready and not carried by the finish text, the job that runs, how many wait.
export const chainNote = (q: BgQueue, ready: BgJob[], now: number) => {
  const running = q.jobs.filter(j => j.state === 'running').map(j => T.bgHandoffNote(j.name, when(j.started ?? new Date(now).toISOString(), now), j.status_file ?? '', j.log))
  const waiting = q.jobs.filter(j => j.state === 'waiting').length
  return [...ready.map(j => jobNote(j, now)), ...running, ...(waiting ? [T.bgHandoffWaiting(waiting)] : [])].join(' ')
}

// `/al-bg` words: nothing is the list; null is a mistake.
export const bgArg = (args: string) => {
  const nums = orderArg(args)
  if (nums) return { action: 'order' as const, nums }
  const w = args.trim().split(/\s+/).filter(Boolean)
  if (w.length === 0) return { action: 'list' as const }
  if (w.length === 1 && w[0] === 'resume') return { action: 'resume' as const }
  if (w.length === 2 && w[0] === 'remove' && /^\d+$/.test(w[1]!)) return { action: 'remove' as const, n: Number(w[1]) }
  return null
}

export const queueText = (waiting: { id: number; name: string; report: 'now' | 'end'; expected_minutes: number | null }[]) =>
  waiting.length ? waiting.map((j, i) => `${i + 1}. ${T.bgQueueLine(j.name, j.report, j.expected_minutes)}`).join('\n') : T.bgQueueEmpty

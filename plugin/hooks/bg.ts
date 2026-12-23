// Pure decisions for background runs: what to do when one ends, and what the band row and the finish message say.
import type { BgChain, BgJob, BgQueue, BgWaiting, Snap } from '../types'
import { delayTimes, when } from './band'
import { CACHE_MS } from './guard'
import { orderArg } from './lessons'
import { askBlock, askLine, cut, lengthOf, linesOf, noTags, oneLine, overLong } from './quote'
import { T } from './text'

// A cache with under 2 minutes left is treated as cold: the wake-up would arrive after it expired.
export const finishAction = (i: { ifCold: BgJob['if_cold']; at: number | null; now: number; limits: Snap['limits']; isWorking: boolean; ttl?: number }) => {
  if (i.isWorking) return 'wait'
  const isSpent = i.limits.some(l => l.percentUsed >= 100)
  const at = i.at !== null && i.at > i.now + 60_000 ? null : i.at // a time ahead of the clock (it was set back) is no time, as for the band
  if (at !== null && i.now - at <= (i.ttl ?? CACHE_MS) - 120_000 && !isSpent) return 'wake'
  if (i.ifCold === 'show' || at === null) return 'show' // no time known: a chat is not cleared on a guess
  if (!isSpent) return 'newWorker'
  const [afterReset] = delayTimes(i.limits, i.now)
  return afterReset === undefined ? 'show' : { afterReset }
}

// The last full line; a final line without its newline may be half written, so it counts only when it is the only one.
export const lastLine = (text: string) => {
  const lines = text.split(/\r\n|\r|\n/) // tqdm, curl, pip redraw their line with a bare \r
  const isOpen = !/[\r\n]$/.test(text)
  const full = (isOpen ? lines.slice(0, -1) : lines).map(l => l.trim()).filter(Boolean)
  const line = full.at(-1) ?? (isOpen ? lines.at(-1)?.trim() : '')
  return line ? cut(line, 80) : '—'
}

export const minutes = (from: number, to: number) => Math.max(0, Math.floor((to - from) / 60_000)) || 0 // NaN (bad date) is 0

// How far a job is: `N/M`, then `N%`, then the time against `expected_minutes` (approximate, never full while it runs).
export const progressOf = (job: BgJob, lastLine: string, now: number): { share: number; isApprox: boolean } | null => {
  const r = /(?<![\d/.-])(\d+)\s*\/\s*(\d+)(?![\d/.-])/.exec(lastLine)
  if (r && Number(r[2]) > 0) return { share: Math.min(1, Number(r[1]) / Number(r[2])), isApprox: false }
  const p = /(\d+(?:[.,]\d+)?)\s*%/.exec(lastLine)
  if (p) return { share: Math.min(1, Number(p[1]!.replace(',', '.')) / 100), isApprox: false }
  const t = Date.parse(job.started ?? '')
  if (job.expected_minutes && !Number.isNaN(t)) return { share: Math.max(0, Math.min(0.95, (now - t) / (job.expected_minutes * 60_000))), isApprox: true }
  return null
}

export const progressBar = (share: number) => {
  const n = Math.max(0, Math.min(10, Math.floor(share * 10)))
  return '▰'.repeat(n) + '▱'.repeat(10 - n)
}

// The queue is over: closed, or its wrapper is gone and nothing is left to run.
const isOver = (q: BgQueue, isAlive: boolean) => q.closed || (!isAlive && !q.jobs.some(j => j.state === 'waiting' || j.state === 'running'))

// Ended and not yet passed on: "now" ones at once, "end" ones only when the queue is over.
export const readyBatches = (q: BgQueue, delivered: readonly number[], isAlive: boolean): { now: BgJob[]; end: BgJob[] } => {
  const ended = q.jobs.filter(j => j.ended && !delivered.includes(j.id))
  return { now: ended.filter(j => j.report === 'now'), end: isOver(q, isAlive) ? ended.filter(j => j.report === 'end') : [] }
}

// Every ready result, "now" and "end" together (the queue is over, or the caller takes both).
export const readyAll = (q: BgQueue, delivered: readonly number[], isAlive: boolean) => {
  const b = readyBatches(q, delivered, isAlive)
  return [...b.now, ...b.end]
}

// The job that ended last, by time.
export const lastEnded = (q: BgQueue) => q.jobs.filter(j => j.ended).sort((a, b) => Date.parse(a.ended!) - Date.parse(b.ended!)).at(-1)

// The job the band row is about: the running one, else the one that ended last.
export const rowJob = (q: BgQueue) => q.jobs.find(j => j.state === 'running') ?? lastEnded(q)

// The mark of an ended job and the tone of it: ? lost or no code, ✓ code 0, ✗ another code.
export const endMark = (j: BgJob): { mark: '?' | '✓' | '✗'; tone?: 'error' | 'warning' } => (j.state === 'lost' || j.code === null ? { mark: '?', tone: 'warning' } : j.code === 0 ? { mark: '✓' } : { mark: '✗', tone: 'error' })

// a lost run had its wrapper die, not for sure its command; a run that could not start has Python's reason
const codeOf = (j: BgJob) => (j.state === 'lost' ? `${T.bgUnknown} (${T.bgMayRun})` : j.error ? cut(oneLine(j.error), 200) : j.code === null ? T.bgUnknown : String(j.code))

// The model named the run, and the name goes into a message sent as the owner's: one line, at most 100 code points, as the question showed it
// but for the characters that show nothing (the question showed them as codes; none goes out).
const nameOf = (j: BgJob) => cut(oneLine(j.name), 100)

// The lines of a status file: split on every line break, without control characters, characters that show nothing or empty lines.
export const tailLines = (text: string) => linesOf(text).map(l => l.trim()).filter(Boolean)

// One message for several jobs: each as finishText says it. It goes out as the owner's message, and the status file holds whatever the command
// printed (a build, a scrape: anything its data held), so each tail line is a quote (`  > `), one line of at most 200 characters, under a line
// that says it is data.
const TAIL_CHARS = 200
// The mark at its start tells cg.py (memdb.SENT_BY_MOD) that the owner did not write this.
export const batchText = (jobs: BgJob[], tails: string[][], now: number) =>
  '[al-bg] ' +
  jobs
    .map((j, i) => {
      const at = j.ended ? Date.parse(j.ended) : now
      const tail = (tails[i] ?? []).flatMap(tailLines).slice(-5).map(l => `  > ${noTags(cut(l, TAIL_CHARS))}`)
      return T.bgFinish(nameOf(j), codeOf(j), when(new Date(at).toISOString(), now), T.bgElapsed(minutes(Date.parse(j.started ?? ''), at)), tail.join('\n'), j.log)
    })
    .join('\n\n')

// The band row of a chain: the running job with its bar, a stopped queue, or the last job that ended. A job the owner removed with the x (in `delivered`) draws no row.
export const bgRow = (q: BgQueue, last: string, now: number, isAlive: boolean, delivered: readonly number[] = []): { text: string; tone?: 'error' | 'warning'; bar?: string; isStopped?: true } => {
  const waiting = q.jobs.filter(j => j.state === 'waiting')
  if (!isAlive && !q.closed && q.auto_restarted && waiting.length) return { text: T.bgStopped(waiting.length), isStopped: true }
  const more = waiting.length ? [T.bgMore(waiting.length)] : []
  const j = rowJob(q)
  if (j?.state === 'running') {
    if (delivered.includes(j.id)) return { text: '' }
    const p = progressOf(j, last, now)
    const pct = p ? [`${p.isApprox ? '≈' : ''}${Math.round(p.share * 100)}%`] : []
    const text = [`⏳ ${j.name}`, ...pct, T.bgElapsed(minutes(Date.parse(j.started ?? ''), now)), ...more].join(' · ')
    return p ? { text, bar: progressBar(p.share) } : { text }
  }
  // nothing has started yet: the first waiting job is the one that comes, the others are "more"
  if (!j || delivered.includes(j.id)) return { text: waiting[0] ? [`⏳ ${waiting[0].name}`, ...(waiting.length > 1 ? [T.bgMore(waiting.length - 1)] : [])].join(' · ') : '' }
  const { mark, tone } = endMark(j)
  return { text: [`${mark} ${j.name}`, T.bgEndedAt(when(j.ended!, now)), last, mark === '?' ? T.bgLost : T.bgExit(j.code!), ...more].join(' · '), ...(tone ? { tone } : {}) }
}

export const isChain = (rec: unknown): rec is BgChain => typeof (rec as BgChain | undefined)?.chain === 'string'

// The chain is over and every job that ended was told: its record can go.
export const chainDone = (q: BgQueue, delivered: readonly number[], isAlive: boolean) => isOver(q, isAlive) && q.jobs.every(j => !j.ended || delivered.includes(j.id))

// The end of one job as a note in the owner's message (cold cache, "show").
export const jobNote = (j: BgJob, now: number) => T.bgNote(nameOf(j), when(j.ended ?? new Date(now).toISOString(), now), codeOf(j), j.log)

// What a new worker's handoff says of a chain: the results ready and not carried by the finish text, the job that runs, how many wait.
// The status file is the model's path and goes out as the owner's words: on one line, a character that shows nothing as its code, as in a question
// (the path still names the file, and nothing in it spells a text that nobody sees).
export const chainNote = (q: BgQueue, ready: BgJob[], now: number) => {
  const running = q.jobs.filter(j => j.state === 'running').map(j => T.bgHandoffNote(nameOf(j), when(j.started ?? new Date(now).toISOString(), now), askLine(j.status_file ?? ''), j.log))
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

export const queueText = (waiting: BgWaiting[]) =>
  waiting.length ? waiting.map((j, i) => `${i + 1}. ${T.bgQueueLine(j.name, j.report, j.expected_minutes)}`).join('\n') : T.bgQueueEmpty

// cmd.exe runs the command, and the engine judges a command as Bash reads it: to Bash `echo 'a & del x'` is one command, to cmd.exe two. This is
// the line as cmd.exe reads it, written for Bash: `'`, `$`, a backtick and a backslash are letters, `^` hides the next sign outside "...".
// A line both read alike comes back as it is.
export const asCmd = (command: string) => {
  if (!/['`$^]|\\["&|<>()]/.test(command)) return command
  let out = ''
  let isQuoted = false
  for (let i = 0; i < command.length; i++) {
    let c = command[i]!
    if (c === '"') isQuoted = !isQuoted
    else if (c === '^' && !isQuoted) c = `\\${command[++i] ?? ''}`
    else if (/['`$\\]/.test(c)) c = `\\${c}`
    out += c
  }
  return out
}

// A path inside a folder, as text: either slash, any case (Windows), and no empty, `.` or `..` part below the folder, since nothing is resolved.
const pathOf = (p: string) => p.replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
export const isInside = (file: string, dir: string) => {
  const [f, d] = [pathOf(file), pathOf(dir)]
  return d !== '' && f.startsWith(`${d}/`) && !f.slice(d.length + 1).split('/').some(x => x === '' || x === '.' || x === '..')
}

// The owner's question before a background run: the whole command, its name and folder, the status file the mod will read and what a cold
// cache will do; a text too long to show whole is refused, not cut. The mod reads the status file itself (no permission check of the engine)
// and its lines go into the chat, so it must be inside the command's folder (cwd): the run writes it there, and no other file of the disk is read.
export const bgQuestion = (name: string, command: string, cwd: string, statusFile: string | undefined, ifCold: 'show' | 'new_worker', isAllowed = false): { ask: string } | { deny: string } => {
  const long = isAllowed ? undefined : overLong([['name', name, 100], ['command', command, 2000], ['cwd', cwd, 500], ['status_file', statusFile ?? '', 500]])
  if (long) return { deny: T.askTooLong(long[0], lengthOf(long[1]), long[2]) }
  if (statusFile !== undefined && !isInside(statusFile, cwd)) return { deny: T.bgStatusOutside(askLine(cwd)) }
  const more = `${statusFile === undefined ? '' : T.bgAskStatus(askLine(statusFile))}${ifCold === 'new_worker' ? T.bgAskNewWorker : T.bgAskShow}`
  return { ask: T.bgAsk(askLine(name), askBlock(command), askLine(cwd), more) }
}

import { expect, test } from 'claude-code/testing'
import { delayTimes, when } from '../hooks/band'
import { asQueue, batchIfCold, batchText, bgArg, bgRow, bgRowV1, chainDone, chainNote, finishAction, isChain, jobNote, lastLine, progressBar, progressOf, queueText, readyBatches } from '../hooks/bg'
import type { BgJob, BgQueue, BgRunV1 } from '../types'
import { setLanguage, T } from '../hooks/text'

setLanguage('ru')

const now = 10_000_000_000
const reset = new Date(now + 3_600_000).toISOString()
const fine = [{ kind: 'five_hour', percentUsed: 37, resetsAt: reset }]
const full = [{ kind: 'five_hour', percentUsed: 100, resetsAt: reset }]
const ask = (over = {}) => finishAction({ ifCold: 'show', at: now - 30 * 60_000, now, limits: fine, isWorking: false, ...over })
const run = (over = {}): BgRunV1 => ({ dir: 'd', name: 'job', pid: 1, started: now - 102 * 60_000, log: 'C:/l.log', ifCold: 'show', ...over })

test('finishAction: busy waits, warm wakes, cold follows ifCold', () => {
  expect(ask({ isWorking: true })).toBe('wait')
  expect(ask()).toBe('wake')
  expect(ask({ at: now - 59 * 60_000 })).toBe('show')
  expect(ask({ at: now - 59 * 60_000, ifCold: 'new_worker' })).toBe('newWorker')
  expect(ask({ at: null, ifCold: 'new_worker' })).toBe('newWorker')
  expect(ask({ at: now - 58 * 60_000 })).toBe('wake')
  expect(ask({ at: now - 58 * 60_000 - 1 })).toBe('show')
  expect(ask({ ifCold: 'new_worker' })).toBe('wake')
})
test('finishAction: an exhausted limit blocks wake', () => {
  expect(ask({ limits: full })).toBe('show')
  expect(ask({ limits: full, ifCold: 'new_worker' })).toEqual({ afterReset: delayTimes(full, now)[0] })
  expect(ask({ limits: [{ kind: 'five_hour', percentUsed: 100 }], ifCold: 'new_worker' })).toBe('show')
})
test('lastLine', () => {
  expect(lastLine('a\nb\n')).toBe('b')
  expect(lastLine('a\nb')).toBe('a')
  expect(lastLine('b')).toBe('b')
  expect(lastLine('')).toBe('—')
  expect(lastLine('\n\n')).toBe('—')
  expect(lastLine('x'.repeat(200) + '\n').length).toBe(80)
})
test('bgRow: running, failed, lost', () => {
  const r = bgRowV1(run(), 'rerun exit 0', now)
  expect(r.text).toContain('1 ч 42 мин')
  expect(r.text).toContain('rerun exit 0')
  expect(r.tone).toBeUndefined()
  const done = bgRowV1(run({ ended: { code: 0, at: now - 60_000 } }), 'x', now).text
  expect(done).toContain('код 0')
  expect(done).toContain(T.bgEndedAt(when(new Date(now - 60_000).toISOString(), now)))
  expect(done).not.toContain('1 ч 41 мин') // the ended row says when it ended, not how long it ran
  const bad = bgRowV1(run({ ended: { code: 1, at: now } }), 'x', now)
  expect([bad.tone, bad.text.startsWith('✗')]).toEqual(['error', true])
  expect(bgRowV1(run({ ended: { code: null, at: now, lost: true } }), 'x', now).tone).toBe('warning')
})
const finishText = (r: BgRunV1, tail: string[], at: number) => batchText(asQueue(r).jobs, [tail], at) // a 0.11 run's finish text is the queue's, of one job
const endNote = (r: BgRunV1, at: number) => jobNote(asQueue(r).jobs[0]!, at)
test('finishText: name, code, log, at most 5 tail lines', () => {
  const t = finishText(run({ ended: { code: 3, at: now } }), ['1', '2', '3', '4', '5', '6', '7'], now)
  expect(t).toContain('job')
  expect(t).toContain('код 3')
  expect(t).toContain('C:/l.log')
  expect(t).not.toContain('\n2\n')
  expect(t).toContain('\n7\n')
  const unknown = finishText(run({ ended: { code: null, at: now } }), [], now)
  expect(unknown).toContain('код неизвестно')
  expect(unknown).not.toContain('Последние строки')
  expect(unknown).not.toContain('\n\n')
})
test('endNote: name, code, unknown code, time, log', () => {
  const t = endNote(run({ ended: { code: 3, at: now } }), now)
  expect([t.includes('job'), t.includes('3'), t.includes('C:/l.log'), t.includes(when(new Date(now).toISOString(), now))]).toEqual([true, true, true, true])
  expect(endNote(run({ ended: { code: null, at: now } }), now)).toContain('неизвестно')
})

const iso = (ms: number) => new Date(ms).toISOString()
const job = (over: Partial<BgJob> = {}): BgJob => ({ id: 1, name: 'j', command: 'c', cwd: 'd', status_file: null, if_cold: 'show', report: 'end', expected_minutes: null, state: 'running', dir: 'd/1', log: 'C:/l.log', started: iso(now - 12 * 60_000), ended: null, code: null, error: null, ...over })
const queue = (jobs: BgJob[], over: Partial<BgQueue> = {}): BgQueue => ({ rev: 0, closed: false, auto_restarted: false, jobs, ...over })
const fin = (id: number, over: Partial<BgJob> = {}) => job({ id, state: 'done', code: 0, ended: iso(now - 60_000), ...over })

test('progressOf: N/M, N%, time with a 0.95 cap, none', () => {
  expect(progressOf(job(), 'step 12/40', now)).toEqual({ share: 0.3, isApprox: false })
  expect(progressOf(job(), '50/40', now)).toEqual({ share: 1, isApprox: false })
  expect(progressOf(job(), 'epoch 3 45%', now)).toEqual({ share: 0.45, isApprox: false })
  expect(progressOf(job({ expected_minutes: 24 }), 'x', now)).toEqual({ share: 0.5, isApprox: true })
  expect(progressOf(job({ expected_minutes: 5 }), 'x', now)).toEqual({ share: 0.95, isApprox: true })
  expect(progressOf(job({ expected_minutes: 24 }), '3/0', now)?.isApprox).toBe(true) // M = 0 is no ratio
  expect(progressOf(job(), 'x', now)).toBeNull()
})
test('progressBar: 10 cells', () => {
  expect(progressBar(0.45)).toBe('▰▰▰▰▱▱▱▱▱▱')
  expect(progressBar(0)).toBe('▱'.repeat(10))
  expect(progressBar(1)).toBe('▰'.repeat(10))
})
test('readyBatches: now one by one, end only when the queue is over, never twice', () => {
  const q = queue([fin(1, { report: 'now' }), fin(2), fin(3, { state: 'lost', code: null }), job({ id: 4 })])
  expect(readyBatches(q, [], true).now.map(j => j.id)).toEqual([1])
  expect(readyBatches(q, [], true).end).toEqual([])
  const over = queue([fin(1, { report: 'now' }), fin(2), fin(3, { state: 'lost', code: null })], { closed: true })
  expect(readyBatches(over, [], true).end.map(j => j.id)).toEqual([2, 3])
  expect(readyBatches(over, [1, 2], true)).toEqual({ now: [], end: [fin(3, { state: 'lost', code: null })] })
  expect(readyBatches(queue([fin(2)]), [], false).end.map(j => j.id)).toEqual([2]) // dead, nothing waiting
  expect(readyBatches(queue([fin(2), job({ id: 5, state: 'waiting' })]), [], false).end).toEqual([]) // dead with waiting
})
test('batchIfCold: new_worker when any asked', () => {
  expect(batchIfCold([job(), job({ if_cold: 'new_worker' })])).toBe('new_worker')
  expect(batchIfCold([job(), job()])).toBe('show')
})
test('batchText: every job as finishText says it', () => {
  const a = fin(1, { name: 'a', code: 3 })
  const b = fin(2, { name: 'b', state: 'lost', code: null })
  const t = batchText([a, b], [['1', '2', '3', '4', '5', '6'], []], now)
  expect(t).toContain(finishText(run({ name: 'a', ended: { code: 3, at: now - 60_000 }, started: now - 12 * 60_000 }), ['2', '3', '4', '5', '6'], now))
  expect(t).toContain('«b»')
  expect(t).toContain('код неизвестно')
  expect(t).not.toContain('\n1\n')
})
test('asQueue: a 0.11 record is a chain of one job', () => {
  const r = asQueue(run({ statusFile: 'C:/s.txt' }))
  expect(r).toMatchObject({ closed: false, jobs: [{ id: 1, name: 'job', state: 'running', report: 'now', status_file: 'C:/s.txt', log: 'C:/l.log', code: null, ended: null }] })
  expect(r.jobs[0]!.started).toBe(iso(now - 102 * 60_000))
  const e = asQueue(run({ ended: { code: 2, at: now } }))
  expect([e.closed, e.jobs[0]!.state, e.jobs[0]!.code, e.jobs[0]!.ended]).toEqual([true, 'done', 2, iso(now)])
  expect(asQueue(run({ ended: { code: null, at: now, lost: true } })).jobs[0]!.state).toBe('lost')
})
test('bgRow: running with a bar and the rest of the queue', () => {
  const q = queue([job({ expected_minutes: 24 }), job({ id: 2, state: 'waiting' }), job({ id: 3, state: 'waiting' })])
  const r = bgRow(q, 'x', now, true)
  expect(r.bar).toBe('▰▰▰▰▰▱▱▱▱▱')
  expect(r.text).toBe(`⏳ j · ≈50% · 12 мин · ${T.bgMore(2)}`)
  const exact = bgRow(queue([job()]), '45%', now, true)
  expect(exact.text).toBe('⏳ j · 45% · 12 мин')
  expect(bgRow(queue([job()]), 'x', now, true)).toEqual({ text: '⏳ j · 12 мин' })
})
test('bgRow: a stopped queue, and the last ended job', () => {
  const stopped = queue([fin(1, { state: 'lost', code: null }), job({ id: 2, state: 'waiting' })], { auto_restarted: true })
  expect(bgRow(stopped, 'x', now, false)).toMatchObject({ text: T.bgStopped(1), isStopped: true })
  expect(bgRow({ ...stopped, auto_restarted: false }, 'x', now, false).isStopped).toBeUndefined()
  const end = T.bgEndedAt(when(iso(now - 60_000), now))
  expect(bgRow(queue([fin(1)], { closed: true }), 'last', now, true)).toEqual({ text: `✓ j · ${end} · last · ${T.bgExit(0)}` })
  expect(bgRow(queue([fin(1, { code: 4 })], { closed: true }), 'x', now, true)).toMatchObject({ tone: 'error' })
  expect(bgRow(queue([fin(1, { state: 'lost', code: null })], { closed: true }), 'x', now, true)).toMatchObject({ tone: 'warning' })
})
test('readyBatches: a dead queue with a running job is not over', () => {
  expect(readyBatches(queue([fin(2), job({ id: 5, state: 'running' })]), [], false).end).toEqual([])
})
test('progressOf: decimal comma, no false N/M from dates or paths', () => {
  expect(progressOf(job(), 'got 45,5%', now)).toEqual({ share: 0.455, isApprox: false })
  expect(progressOf(job(), 'on 2026-12/01', now)).toBeNull()
  expect(progressOf(job(), 'on 3/4/2026', now)).toBeNull()
  expect(progressOf(job(), 'a/12/40', now)).toBeNull()
  expect(progressOf(job(), 'step 12/40', now)).toEqual({ share: 0.3, isApprox: false })
})
test('progressOf: bad or future started', () => {
  expect(progressOf(job({ expected_minutes: 24, started: 'nope' }), 'x', now)).toBeNull()
  expect(progressOf(job({ expected_minutes: 24, started: iso(now + 60_000) }), 'x', now)).toEqual({ share: 0, isApprox: true })
  expect(bgRow(queue([job({ started: 'nope' })]), 'x', now, true).text).not.toContain('NaN')
})
test('bgRow: between two jobs the ended line keeps the queue count', () => {
  const r = bgRow(queue([fin(1), job({ id: 2, state: 'waiting' })]), 'x', now, true)
  expect(r.text.endsWith(` · ${T.bgMore(1)}`)).toBe(true)
})
test('bgRow: before anything has started, the first waiting job is the one that comes, only the others are "more"', () => {
  const w = (id: number) => job({ id, name: `w${id}`, state: 'waiting', started: null })
  expect(bgRow(queue([w(1), w(2)]), 'x', now, true).text).toBe(`⏳ w1 · ${T.bgMore(1)}`)
  expect(bgRow(queue([w(1)]), 'x', now, true).text).toBe('⏳ w1')
})
test('bgRow: a running job the owner removed with the x (told) draws no row, nor does an ended one that was told', () => {
  expect(bgRow(queue([job({ id: 3 })]), 'x', now, true, [3])).toEqual({ text: '' })
  expect(bgRow(queue([job({ id: 3 })]), 'x', now, true, [1]).text).toContain('⏳')
  expect(bgRow(queue([fin(1), job({ id: 2, state: 'waiting' })]), 'x', now, true, [1]).text).toBe(`⏳ j`)
})

// ---- task 3: what the wiring decides ----
const qjob = (over: Partial<BgJob> = {}): BgJob => ({ id: 1, name: 'a', command: '', cwd: '', status_file: null, if_cold: 'show', report: 'end', expected_minutes: null, state: 'done', dir: 'd', log: 'C:/l.log', started: new Date(now - 600_000).toISOString(), ended: new Date(now - 60_000).toISOString(), code: 0, error: null, ...over })
const qof = (jobs: BgJob[], over: Partial<BgQueue> = {}): BgQueue => ({ rev: 1, closed: false, auto_restarted: false, jobs, ...over })

test('isChain: only a record with a chain path', () => {
  expect(isChain({ chain: 'C:/c', delivered: [] })).toBe(true)
  expect(isChain({ chain: 5 } as never)).toBe(false)
  expect(isChain(run())).toBe(false)
  expect(isChain(undefined)).toBe(false)
})

test('chainDone: over and every ended job told; a waiting or running job keeps it', () => {
  const a = qjob({ id: 1 })
  expect(chainDone(qof([a], { closed: true }), [1], true)).toBe(true)
  expect(chainDone(qof([a], { closed: true }), [], true)).toBe(false)
  expect(chainDone(qof([a, qjob({ id: 2, state: 'waiting', ended: null })]), [1], true)).toBe(false)
  expect(chainDone(qof([a]), [1], false)).toBe(true) // the wrapper is gone and nothing is left to run
  expect(chainDone(qof([a]), [1], true)).toBe(false) // alive, not closed yet
})

test('jobNote: the end of one job as the owner-message note says it', () => {
  expect(jobNote(qjob({ code: 2 }), now)).toBe(T.bgNote('a', when(new Date(now - 60_000).toISOString(), now), '2', 'C:/l.log'))
  expect(jobNote(qjob({ state: 'lost', code: null }), now)).toContain(T.bgUnknown)
})

test('chainNote: ready results, what runs and how many wait', () => {
  const r = qjob({ id: 1 })
  const q = qof([r, qjob({ id: 2, name: 'b', state: 'running', ended: null, code: null, status_file: 'C:/s.txt' }), qjob({ id: 3, state: 'waiting', ended: null }), qjob({ id: 4, state: 'waiting', ended: null })])
  const t = chainNote(q, [r], now)
  expect(t).toContain(jobNote(r, now))
  expect(t).toContain(T.bgHandoffNote('b', when(new Date(now - 600_000).toISOString(), now), 'C:/s.txt', 'C:/l.log'))
  expect(t).toContain(T.bgHandoffWaiting(2))
  expect(chainNote(qof([r], { closed: true }), [], now)).toBe('')
})

test('bgArg: the /al-bg words', () => {
  expect(bgArg('')).toEqual({ action: 'list' })
  expect(bgArg('order 3 1 2')).toEqual({ action: 'order', nums: [3, 1, 2] })
  expect(bgArg('order x')).toEqual({ action: 'order', nums: [] })
  expect(bgArg('remove 2')).toEqual({ action: 'remove', n: 2 })
  expect(bgArg('resume')).toEqual({ action: 'resume' })
  expect(bgArg('remove')).toBeNull()
  expect(bgArg('what')).toBeNull()
})

test('queueText: numbered waiting jobs, none says so', () => {
  expect(queueText([])).toBe(T.bgQueueEmpty)
  expect(queueText([{ id: 7, name: 'x', report: 'now', expected_minutes: 30 }, { id: 9, name: 'y', report: 'end', expected_minutes: null }])).toBe(`1. ${T.bgQueueLine('x', 'now', 30)}\n2. ${T.bgQueueLine('y', 'end', null)}`)
})

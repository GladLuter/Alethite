import { expect, test } from 'claude-code/testing'
import { baseTrouble, COLD, columns, delayTimes, fitTokens, lineTokens, money, newerLimits, tokensWidth } from '../hooks/band'
import { setLanguage, T } from '../hooks/text'

setLanguage('ru')

const now = 10_000_000_000
const snap = (over = {}) => ({ id: 'id', model: 'claude-opus-5-5', now, tokens: 120_000, at: now - 37 * 60_000, cost: null as number | null,
  limits: [{ kind: 'five_hour', percentUsed: 37, resetsAt: new Date(now + 3_600_000).toISOString() }, { kind: 'seven_day', percentUsed: 12 }], ...over })
const status = (over = {}) => ({ convs: 1539, size_mb: 99.05, vectors: { with_vectors: 19557, total: 19557, failed: 0 },
  encryption: { on: true, db: 'efs', key: 'ok' }, sync: { last: { at: '2026-11-09T08:17:06Z', errors: 0, error: null } }, job: { at: '2026-11-09T08:15:26Z', errors: [] }, ...over })
const savings = (over = {}) => ({ last: { usd: 1.24, old_tokens: 303_000, new_tokens: 61_000 }, worker: { usd: 18.7, links: 7, calls: 412, lean: { usd: 0, agents: 0 } }, project: { usd: 40.1, links: 17, lean: { usd: 0, agents: 0 } }, ...over })
const info = (over = {}) => ({ status: status(), savings: savings(), isSyncOn: true, ...over })

test('line: cache, price here, size, savings; the size and savings dim, the price normal', () => {
  const t = lineTokens(snap(), info(), false)
  expect(t.map(x => x.key)).toEqual(['cache', 'send', 'size', 'saved'])
  expect(t.map(x => x.text)).toEqual(['23 мин', 'сюда ≈ $0.02', '120k', 'экономия ≤ $18.70'])
  expect(t.map(x => x.dim)).toEqual([true, undefined, true, true])
})
test('cache: bar of 6 by 10 minutes, tone by what is left, cold, unknown', () => {
  const at = (min: number | null) => lineTokens(snap({ at: min === null ? null : now - (60 - min) * 60_000 }), null, false)[0]!
  const bars = [60, 34, 15, 6, 1].map(m => at(m).bar)
  expect(bars).toEqual(['▰▰▰▰▰▰', '▰▰▰▱▱▱', '▰▰▱▱▱▱', '▰▱▱▱▱▱', '▰▱▱▱▱▱'])
  expect([at(11).barTone, at(11).tone, at(11).dim]).toEqual(['success', undefined, true])
  expect([at(10).barTone, at(10).tone, at(10).dim]).toEqual(['warning', 'warning', undefined])
  expect(at(34).text).toBe('34 мин')
  const cold = lineTokens(snap({ at: now - 3_600_000 }), null, false)[0]!
  expect([cold.bar, cold.text, cold.barTone, cold.tone]).toEqual(['▱▱▱▱▱▱', 'остыл', COLD, COLD])
  const unknown = at(null)
  expect([unknown.bar, unknown.text, unknown.dim]).toEqual([undefined, 'кэш ?', true])
})
test('line: stale lit warns the size and the price at the cold rate; no links, no savings; trouble adds base', () => {
  const t = lineTokens(snap(), info({ savings: savings({ worker: { usd: 0, links: 0, calls: 0, lean: { usd: 0, agents: 0 } } }), status: status({ encryption: { on: true, db: 'efs', key: 'missing' } }) }), true)
  expect(t.map(x => x.key)).toEqual(['cache', 'send', 'size', 'base'])
  expect([t[1]?.tone, t[1]?.text, t[2]?.tone, t[2]?.dim, t[3]?.tone]).toEqual(['warning', 'сюда ≈ $0.96', 'warning', undefined, 'warning'])
})
test('fitTokens: width has no separators, gap 2; saved goes first, then size, send, cache; base stays', () => {
  const t = [...lineTokens(snap(), info({ status: status({ index_problem: 'x' }) }), false)]
  expect(tokensWidth(t)).toBe(6 + 1 + 6 + 12 + 4 + 17 + t[4]!.text.length + 2 * 4)
  expect(fitTokens(t, 200).length).toBe(5)
  const keys = (n: number) => fitTokens(t, n).map(x => x.key)
  expect(keys(tokensWidth(t) - 1)).toEqual(['cache', 'send', 'size', 'base'])
  expect(keys(tokensWidth(t) - 17 - 2 - 1)).toEqual(['cache', 'send', 'base'])
  expect(keys(13 + 2 + t[4]!.text.length)).toEqual(['cache', 'base'])
  expect(keys(t[4]!.text.length + 2)).toEqual(['base'])
  expect(keys(0)).toEqual(['base'])
})
test('money: saved is plain, dearer is an error', () => {
  expect(money(1.24)).toEqual({ text: '$1.24' })
  expect(money(-0.4).tone).toBe('error')
  expect(money(-0.4).text).toContain('0.40')
})
test('baseTrouble: only what the owner must act on', () => {
  const is = (over: object, on = true) => baseTrouble(status(over), on)
  expect(baseTrouble(null, true)).toBe(false)
  expect(is({})).toBe(false)
  expect(is({ encryption: { on: true, db: 'efs', key: 'missing' } })).toBe(true)
  expect(is({ index_problem: 'locked' })).toBe(true)
  expect(baseTrouble({ index_problem: 'status down' }, false)).toBe(true) // a status that failed carries only the reason
  expect(is({ sync: { last: { errors: 1 } } })).toBe(true)
  expect(is({ job: { errors: [{ where: 'sync', error: 'x' }] } })).toBe(true)
  // normal operation stays quiet: vectors pending after a recall, a failed-record sentinel, the job's in-progress marker
  expect(is({ vectors: { with_vectors: 5, total: 9, failed: 0 } })).toBe(false)
  expect(is({ vectors: { with_vectors: 9, total: 9, failed: 2 } })).toBe(false)
  expect(is({ job: { errors: [{ where: 'job', error: 'unfinished' }] } })).toBe(false)
  // an old sync error with the sync off
  expect(is({ sync: { last: { errors: 1 } } }, false)).toBe(false)
  expect(is({ job: { errors: [{ where: 'sync', error: 'x' }] } }, false)).toBe(false)
  expect(is({ job: { errors: [{ where: 'embed', error: 'x' }] } }, false)).toBe(true)
})
test('columns: a status that failed is a ? with the alarm lit', () => {
  const c = columns(snap(), info({ status: { index_problem: 'broken' } }), false)
  const base = c.find(x => x.key === 'base')!
  expect([base.value, base.sub, base.tone]).toEqual(['?', [], 'warning'])
  expect(lineTokens(snap(), info({ status: { index_problem: 'broken' } }), false).map(x => x.key)).toContain('base')
})
test('columns: limits only when shown and present; unknown is ?, no handoffs is a dash', () => {
  const keys = (c: ReturnType<typeof columns>) => c.map(x => x.key)
  expect(keys(columns(snap(), info(), true))).toEqual(['chat', 'last', 'worker', 'limits', 'base'])
  expect(keys(columns(snap(), info(), false))).toEqual(['chat', 'last', 'worker', 'base'])
  expect(keys(columns(snap({ limits: [] }), info(), true))).toEqual(['chat', 'last', 'worker', 'base'])
  const none = columns(snap(), null, true)
  expect(none.find(c => c.key === 'base')?.value).toBe('?')
  const bare = columns(snap(), info({ savings: savings({ last: null }) }), true)
  expect(bare.find(c => c.key === 'last')?.value).toBe('—')
  const dear = columns(snap(), info({ savings: savings({ last: { usd: -0.4, old_tokens: 61_000, new_tokens: 62_000 } }) }), true)
  expect(dear.find(c => c.key === 'last')?.tone).toBe('error')
  expect(columns(snap(), info(), true).find(c => c.key === 'worker')?.value).toBe('до $18.70')
})
test('columns: sub-lines, project null, reset times, base facts', () => {
  const col = (c: ReturnType<typeof columns>, key: string) => c.find(x => x.key === key)!
  const c = columns(snap(), info(), true)
  expect(col(c, 'chat').value).toBe('120k · кэш 23 мин')
  expect(col(c, 'chat').sub).toEqual(['сюда ≈ $0.02 / холодно $0.96'])
  expect(col(c, 'last').value).toBe('$1.24')
  expect(col(c, 'last').sub).toEqual(['303k → 61k'])
  expect(col(c, 'worker').sub).toEqual(['передач: 7 · вызовов: 412', 'проект: до $40.10 (17)'])
  expect(col(c, 'limits').sub).toHaveLength(2)
  expect(col(c, 'limits').sub[0]).toMatch(/^сброс \d\d:\d\d$/)
  expect(col(c, 'base').value).toBe('разговоров: 1539')
  expect(col(c, 'base').sub[0]).toBe('векторы 19557/19557')
  expect(col(c, 'base').sub[1]).toContain('99')
  expect(col(c, 'base').sub[1]).toContain('EFS')
  expect(col(c, 'base').sub[2]).toMatch(/\d\d:\d\d.*\d\d:\d\d/)
  expect(col(columns(snap(), info({ savings: savings({ project: null }) }), true), 'worker').sub).toEqual(['передач: 7 · вызовов: 412'])
  expect(col(columns(snap({ tokens: null }), info(), true), 'chat').sub).toEqual([])
  expect(col(columns(snap({ cost: 3.2 }), info(), true), 'chat').sub).toEqual(['сюда ≈ $0.02 / холодно $0.96', 'потрачено $3.20'])
  expect(col(columns(snap({ tokens: null, cost: 0 }), info(), true), 'chat').sub).toEqual(['потрачено $0.00'])
})
test('columns: a negative project sum is the dearer form, not "up to $-0.40"', () => {
  const w = columns(snap(), info({ savings: savings({ project: { usd: -0.4, links: 4, lean: { usd: 0, agents: 0 } } }) }), true).find(x => x.key === 'worker')!
  expect(w.sub[1]).toBe('проект: дороже на $0.40 (4)')
  expect(w.subTone).toEqual({ 1: 'error' })
})
test('columns: a reset on another day carries the weekday; a bad stamp is ?', () => {
  const far = columns(snap({ limits: [{ kind: 'seven_day', percentUsed: 50, resetsAt: new Date(now + 3 * 86_400_000).toISOString() }] }), info(), true)
  expect(far.find(x => x.key === 'limits')!.sub[0]).toMatch(/^сброс \S+ \d\d:\d\d$/)
  const bad = columns(snap({ limits: [{ kind: 'seven_day', percentUsed: 50, resetsAt: 'soon' }] }), info(), true)
  expect(bad.find(x => x.key === 'limits')!.sub[0]).toBe('сброс ?')
})
test('line: dearer worker is an error and has no "saved" prefix', () => {
  const t = lineTokens(snap(), info({ savings: savings({ worker: { usd: -0.4, links: 2, calls: 3, lean: { usd: 0, agents: 0 } } }) }), false)
  const saved = t.find(x => x.key === 'saved')!
  expect(saved.tone).toBe('error')
  expect(saved.text).toContain('0.40')
  expect(saved.text).not.toContain('сэкономлено')
})
test('delayTimes: reset times to offer, each plus 5 minutes', () => {
  const at = (ms: number) => new Date(ms).toISOString()
  const h = 3_600_000
  const day = 86_400_000
  const w = (kind: string, percentUsed: number, off: number) => ({ kind, percentUsed, resetsAt: at(now + off) })
  const f = 300_000
  expect(delayTimes([w('five_hour', 85, 3 * h), w('seven_day', 91, 5 * day)], now)).toEqual([now + 3 * h + f, now + 5 * day + f])
  expect(delayTimes([w('five_hour', 100, h), w('seven_day', 95, 3 * day)], now)).toEqual([now + h + f, now + 3 * day + f])
  expect(delayTimes([w('five_hour', 100, h), w('seven_day', 100, 3 * day)], now)).toEqual([now + 3 * day + f])
  expect(delayTimes([w('five_hour', 50, h), w('seven_day', 100, 3 * day)], now)).toEqual([now + 3 * day + f])
  expect(delayTimes([w('five_hour', 92, h), w('seven_day', 40, 3 * day)], now)).toEqual([now + h + f])
  expect(delayTimes([w('spend_limit', 120, 2 * day), w('five_hour', 50, h)], now)).toEqual([now + 2 * day + f])
  expect(delayTimes([w('five_hour', 95, h), w('seven_day', 95, h)], now)).toEqual([now + h + f])
  expect(delayTimes([w('five_hour', 89, h)], now)).toEqual([now + h + f])
  expect(delayTimes([w('five_hour', 6, h), w('seven_day', 15, 3 * day)], now)).toEqual([now + h + f])
  expect(delayTimes([{ kind: 'five_hour', percentUsed: 100 }], now)).toEqual([])
  expect(delayTimes([{ kind: 'five_hour', percentUsed: 100, resetsAt: 'soon' }], now)).toEqual([])
  expect(delayTimes([w('five_hour', 100, -h)], now)).toEqual([])
  expect(delayTimes([], now)).toEqual([])
  expect(delayTimes([w('seven_day', 15, 3 * day)], now)).toEqual([])
})
test('newerLimits: the newer window wins per kind', () => {
  const at = (ms: number) => new Date(ms).toISOString()
  const w = (kind: string, percentUsed: number, off: number | undefined) => ({ kind, percentUsed, resetsAt: off === undefined ? undefined : at(now + off) })
  expect(newerLimits([w('five_hour', 90, 1000)], [w('five_hour', 5, 5_000_000)])).toEqual([w('five_hour', 5, 5_000_000)]) // later reset wins
  expect(newerLimits([w('five_hour', 50, 5_000_000)], [w('five_hour', 90, 1000)])).toEqual([w('five_hour', 50, 5_000_000)]) // an old idle reading does not replace a newer one
  expect(newerLimits([w('five_hour', 50, 0)], [w('five_hour', 60, 30_000)])).toEqual([w('five_hour', 60, 30_000)]) // same window, higher share
  expect(newerLimits([w('five_hour', 70, 30_000)], [w('five_hour', 60, 0)])).toEqual([w('five_hour', 70, 30_000)])
  expect(newerLimits([w('five_hour', 60, 0)], [w('five_hour', 60, 30_000)])).toEqual([w('five_hour', 60, 0)]) // tie keeps the stored one
  expect(newerLimits([w('seven_day', 10, 1000), w('x', 1, undefined)], [w('five_hour', 5, undefined)])).toEqual([w('seven_day', 10, 1000), w('five_hour', 5, undefined)])
})

test('line: lean agents alone show the saving; none, none', () => {
  const lean = (agents: number) => lineTokens(snap(), info({ savings: savings({ worker: { usd: 0.5, links: 0, calls: 0, lean: { usd: 0.5, agents } } }) }), false)
  expect(lean(1).find(x => x.key === 'saved')?.text).toBe('экономия ≤ $0.50')
  expect(lean(0).find(x => x.key === 'saved')).toBeUndefined()
})
test('columns: the worker column names the lean agents, the project line stays last', () => {
  const sv = savings({ worker: { usd: 18.7, links: 7, calls: 412, lean: { usd: 2.5, agents: 3 } }, project: { usd: -0.4, links: 4, lean: { usd: 0, agents: 0 } } })
  const w = columns(snap(), info({ savings: sv }), true).find(x => x.key === 'worker')!
  expect(w.sub).toEqual(['передач: 7 · вызовов: 412', T.leanSub(money(2.5).text, 3), 'проект: дороже на $0.40 (4)'])
  expect(w.subTone).toEqual({ 2: 'error' })
})
test('columns: a negative lean sum is an error line, the project line stays last and keeps its tone', () => {
  const sv = savings({ worker: { usd: 1, links: 7, calls: 412, lean: { usd: -0.3, agents: 2 } }, project: { usd: -0.4, links: 4, lean: { usd: 0, agents: 0 } } })
  const w = columns(snap(), info({ savings: sv }), true).find(x => x.key === 'worker')!
  expect(w.sub[1]).toBe(T.leanSub(T.dearer('$0.30'), 2))
  expect(w.sub[2]).toBe('проект: дороже на $0.40 (4)')
  expect(w.subTone).toEqual({ 1: 'error', 2: 'error' })
})
test('columns and line: a Savings value without `lean` (kept across /reload-plugins) does not throw', () => {
  const old = { last: null, worker: { usd: 1, links: 2, calls: 3 }, project: { usd: 2, links: 3 } } as any
  expect(() => columns(snap(), info({ savings: old }), true)).not.toThrow()
  expect(() => lineTokens(snap(), info({ savings: old }), false)).not.toThrow()
})

test('line: no review token on the band, whatever the data', () => {
  expect(lineTokens(snap(), info({ status: status({ index_problem: 'x' }) }), true).map(x => x.key as string)).not.toContain('review')
})

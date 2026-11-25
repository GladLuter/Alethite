import { expect, test } from 'claude-code/testing'
import { baseTrouble, CARD_COLORS, cardAlt, cardSvg, COLD, columns, delayTimes, desktopWidth, fitRow, lineTokens, money, newerLimits, tokensWidth } from '../hooks/band'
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
  expect(t.map(x => x.text)).toEqual(['23\u00a0мин', 'сюда\u00a0≈\u00a0$0.02', '120k', 'экономия\u00a0≤\u00a0$18.70'])
  expect(t.map(x => x.dim)).toEqual([true, undefined, true, true])
})
test('cache: bar of 6 by 10 minutes, tone by what is left, cold, unknown', () => {
  const at = (min: number | null) => lineTokens(snap({ at: min === null ? null : now - (60 - min) * 60_000 }), null, false)[0]!
  const bars = [60, 34, 15, 6, 1].map(m => at(m).bar)
  expect(bars).toEqual(['▰▰▰▰▰▰', '▰▰▰▱▱▱', '▰▰▱▱▱▱', '▰▱▱▱▱▱', '▰▱▱▱▱▱'])
  expect([at(11).barTone, at(11).tone, at(11).dim]).toEqual(['success', undefined, true])
  expect([at(10).barTone, at(10).tone, at(10).dim]).toEqual(['warning', 'warning', undefined])
  expect(at(34).text).toBe('34\u00a0мин')
  const cold = lineTokens(snap({ at: now - 3_600_000 }), null, false)[0]!
  expect([cold.bar, cold.text, cold.barTone, cold.tone]).toEqual(['▱▱▱▱▱▱', 'остыл', COLD, COLD])
  const unknown = at(null)
  expect([unknown.bar, unknown.text, unknown.dim]).toEqual([undefined, 'кэш ?', true])
})
test('line: stale lit warns the size and the price at the cold rate; no links, no savings; trouble adds base', () => {
  const t = lineTokens(snap(), info({ savings: savings({ worker: { usd: 0, links: 0, calls: 0, lean: { usd: 0, agents: 0 } } }), status: status({ encryption: { on: true, db: 'efs', key: 'missing' } }) }), true)
  expect(t.map(x => x.key)).toEqual(['cache', 'send', 'size', 'base'])
  expect([t[1]?.tone, t[1]?.text, t[2]?.tone, t[2]?.dim, t[3]?.tone]).toEqual(['warning', 'сюда\u00a0≈\u00a0$0.96', 'warning', undefined, 'warning'])
})
test('fitRow: the owner order, each step only while the row does not fit; base stays', () => {
  const t = lineTokens(snap(), info({ status: status({ index_problem: 'x' }) }), false)
  const total = (r: { title: string; tokens: { text: string; bar?: string }[] }) => r.title.length + tokensWidth(r.tokens as never)
  const txt = (r: { tokens: { key: string; text: string }[] }) => r.tokens.map(x => x.key + ':' + x.text)
  let r = fitRow(T.bandTitle, t, 999)
  expect(r.title).toBe('🛡\u00a0Alethite')
  const cache = 'cache:23\u00a0мин', send = 'send:сюда\u00a0≈\u00a0$0.02', size = 'size:120k', base = 'base:' + T.baseTrouble
  const expected = [
    ['🛡', cache, send, size, 'saved:экономия\u00a0≤\u00a0$18.70', base], // 1 title
    ['🛡', cache, send, size, 'saved:эк.\u00a0≤\u00a0$18.70', base], // 2 short saving
    ['🛡', cache, send, size, base], // 3 no saving
    ['🛡', cache, send, base], // 4 no size
    ['🛡', cache, 'send:≈\u00a0$0.02', base], // 5 short price
    ['🛡', cache, base], // 6 no price
    ['🛡', base], // 7 no cache
  ]
  for (const [i, want] of expected.entries()) {
    const next = fitRow(T.bandTitle, t, total(r) - 1)
    expect([next.title, ...txt(next)], 'step ' + (i + 1)).toEqual(want)
    expect(fitRow(T.bandTitle, t, total(next))).toEqual(next) // the budget that lands exactly on the step keeps it
    r = next
  }
  expect(r.tokens.map(x => x.key)).toEqual(['base'])
  expect(fitRow(T.bandTitle, t, 0).tokens.map(x => x.key)).toEqual(['base'])
})
test('fitRow: a loss is -$X in the error tone, a saving "эк. ≤ $X"', () => {
  const loss = lineTokens(snap(), info({ savings: savings({ worker: { usd: -2, links: 3, calls: 9, lean: { usd: 0, agents: 0 } } }) }), false).find(x => x.key === 'saved')!
  expect(loss.text).toBe(T.dearer('$2.00'))
  const row = fitRow('🛡', [loss], 8)
  expect([row.tokens[0]!.text, row.tokens[0]!.tone]).toEqual(['−$2.00', 'error'])
})
test('texts of the collapsed row break nowhere inside a token', () => {
  const t = lineTokens(snap(), info(), false)
  for (const x of [T.bandTitle, ...t.map(x => x.text), ...t.map(x => x.short ?? '')]) expect(x, x).not.toContain(' ')
  expect(T.dearer('$2.00')).not.toContain(' ')
})
test('desktopWidth: 1.1 per char, 2 per bar mark and emoji', () => {
  expect(Math.round(desktopWidth('ab') * 10)).toBe(22)
  expect(desktopWidth('▰▱')).toBe(4)
  expect(desktopWidth('🛡')).toBe(2)
  expect(Math.round(desktopWidth('a\u00a0▰🛡') * 10)).toBe(62)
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
const col = (c: ReturnType<typeof columns>, key: string) => c.find(x => x.key === key)!
const texts = (c: ReturnType<typeof columns>[number]) => c.lines.map(l => l.text)
test('columns: a status that failed is a ? with the alarm lit', () => {
  const base = col(columns(snap(), info({ status: { index_problem: 'broken' } }), false, false), 'base')
  expect([base.value, base.lines, base.tone]).toEqual(['?', [], 'warning'])
  expect(lineTokens(snap(), info({ status: { index_problem: 'broken' } }), false).map(x => x.key)).toContain('base')
})
test('columns: chat, worker, limits, base; limits only when shown and present; unknown is ?, nothing saved yet is a dash', () => {
  const keys = (c: ReturnType<typeof columns>) => c.map(x => x.key)
  expect(keys(columns(snap(), info(), true, false))).toEqual(['chat', 'worker', 'limits', 'base'])
  expect(columns(snap(), info(), true, false).map(x => x.label)).toEqual(['Отправка сюда', 'Работник сэкономил', 'Лимиты', 'Память'])
  expect(keys(columns(snap(), info(), false, false))).toEqual(['chat', 'worker', 'base'])
  expect(keys(columns(snap({ limits: [] }), info(), true, false))).toEqual(['chat', 'worker', 'base'])
  const none = columns(snap(), null, true, false)
  expect([col(none, 'worker').value, col(none, 'worker').lines, col(none, 'base').value]).toEqual(['?', [], '?'])
  const bare = columns(snap(), info({ savings: savings({ last: null, worker: { usd: 0, links: 0, calls: 0, lean: { usd: 0, agents: 0 } } }) }), true, false)
  expect([col(bare, 'worker').value, col(bare, 'worker').tone]).toEqual(['—', undefined])
  expect(texts(col(bare, 'worker'))).toEqual(['проект: до $40.10 (17)'])
})
test('columns: the values and lines, with the same send price the row shows', () => {
  const c = columns(snap(), info(), true, false)
  expect([col(c, 'chat').value, col(c, 'chat').tone]).toEqual(['$0.02', undefined])
  expect(lineTokens(snap(), info(), false).find(t => t.key === 'send')!.text).toBe(`сюда\u00a0≈\u00a0${col(c, 'chat').value}`)
  expect(texts(col(c, 'chat'))).toEqual(['холодно $0.96', 'кэш ещё 23 мин', '120k'])
  expect(col(c, 'chat').lines[1]).toEqual({ text: 'кэш ещё 23 мин', tone: undefined, meter: 23 / 60, meterTone: 'success' })
  expect([col(c, 'worker').value, col(c, 'worker').tone]).toEqual(['до $18.70', 'success'])
  expect(texts(col(c, 'worker'))).toEqual(['передач 7', 'последняя $1.24', 'проект: до $40.10 (17)'])
  expect(col(c, 'limits').value).toBe('37%')
  expect(texts(col(c, 'limits'))[0]).toBe('5 ч: 37%')
  expect(texts(col(c, 'limits'))[1]).toMatch(/^сброс \d\d:\d\d$/)
  expect(texts(col(c, 'limits'))[2]).toBe('неделя: 12%')
  expect(col(c, 'limits').lines.map(l => [l.meter, l.meterTone])).toEqual([[0.37, 'suggestion'], [undefined, undefined], [0.12, 'suggestion']])
  expect([col(c, 'base').value, col(c, 'base').tone]).toEqual(['1539', undefined])
  expect(texts(col(c, 'base')).slice(0, 3)).toEqual(['разговоров', 'векторы 19557/19557', '99 МБ · EFS'])
  expect(texts(col(c, 'base'))[3]).toMatch(/^синхр\. .*\d\d:\d\d$/)
  expect(texts(col(c, 'base'))[4]).toMatch(/^фон .*\d\d:\d\d$/)
  expect(texts(col(columns(snap(), info({ savings: savings({ project: null }) }), true, false), 'worker'))).toEqual(['передач 7', 'последняя $1.24'])
  expect(texts(col(columns(snap({ tokens: null }), info(), true, false), 'chat'))).toEqual(['кэш ещё 23 мин'])
  expect(col(columns(snap({ tokens: null }), info(), true, false), 'chat').value).toBe('?')
  expect(texts(col(columns(snap({ cost: 3.2 }), info(), true, false), 'chat')).slice(2)).toEqual(['120k', 'потрачено $3.20'])
  expect(texts(col(columns(snap({ tokens: null, cost: 0 }), info(), true, false), 'chat'))).toEqual(['кэш ещё 23 мин', 'потрачено $0.00'])
})
test('columns: a stale chat warns the price at the cold rate, as the row does', () => {
  const chat = col(columns(snap(), info(), true, true), 'chat')
  expect([chat.value, chat.tone]).toEqual(['$0.96', 'warning'])
  expect(lineTokens(snap(), info(), true).find(t => t.key === 'send')!.text).toBe(`сюда\u00a0≈\u00a0${chat.value}`)
})
test('columns: the cache line has the tone and the bar of the row: soon, cold, unknown', () => {
  const cache = (over: object) => col(columns(snap(over), null, false, false), 'chat').lines.find(l => l.text.startsWith('кэш'))!
  expect(cache({ at: now - 50 * 60_000 })).toEqual({ text: 'кэш ещё 10 мин', tone: 'warning', meter: 10 / 60, meterTone: 'warning' })
  expect(cache({ at: now - 3_600_000 })).toEqual({ text: 'кэш остыл', tone: COLD, meter: 0, meterTone: COLD })
  expect(cache({ at: null })).toEqual({ text: 'кэш ?', tone: undefined, meter: undefined, meterTone: undefined })
})
test('columns: what cost more is the dearer form in red: the worker, the last handoff, the project', () => {
  const w = col(columns(snap(), info({ savings: savings({ last: { usd: -0.4, old_tokens: 61_000, new_tokens: 62_000 }, worker: { usd: -2, links: 3, calls: 9, lean: { usd: 0, agents: 0 } }, project: { usd: -0.4, links: 4, lean: { usd: 0, agents: 0 } } }) }), true, false), 'worker')
  expect([w.value, w.tone]).toEqual(['−$2.00', 'error'])
  expect(w.lines).toEqual([{ text: 'передач 3' }, { text: 'последняя −$0.40', tone: 'error' }, { text: 'проект: −$0.40 (4)', tone: 'error' }])
})
test('columns: a reset on another day carries the weekday; a bad stamp is ?; two windows at most', () => {
  const lim = (limits: object[]) => texts(col(columns(snap({ limits }), info(), true, false), 'limits'))
  expect(lim([{ kind: 'seven_day', percentUsed: 50, resetsAt: new Date(now + 3 * 86_400_000).toISOString() }])[1]).toMatch(/^сброс \S+ \d\d:\d\d$/)
  expect(lim([{ kind: 'seven_day', percentUsed: 50, resetsAt: 'soon' }])).toEqual(['неделя: 50%', 'сброс ?'])
  expect(lim([{ kind: 'five_hour', percentUsed: 1 }, { kind: 'seven_day', percentUsed: 2 }, { kind: 'spend_limit', percentUsed: 3 }])).toEqual(['5 ч: 1%', 'неделя: 2%'])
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
  expect(lean(1).find(x => x.key === 'saved')?.text).toBe('экономия\u00a0≤\u00a0$0.50')
  expect(lean(0).find(x => x.key === 'saved')).toBeUndefined()
})
test('columns: the worker column names the lean agents, the project line stays last', () => {
  const sv = savings({ worker: { usd: 18.7, links: 7, calls: 412, lean: { usd: 2.5, agents: 3 } }, project: { usd: -0.4, links: 4, lean: { usd: 0, agents: 0 } } })
  const w = col(columns(snap(), info({ savings: sv }), true, false), 'worker')
  expect(texts(w)).toEqual(['передач 7', 'последняя $1.24', 'лёгкие агенты $2.50 (3)', 'проект: −$0.40 (4)'])
  expect(w.lines.map(l => l.tone)).toEqual([undefined, undefined, undefined, 'error'])
})
test('columns: a negative lean sum is an error line, the project line stays last and keeps its tone', () => {
  const sv = savings({ worker: { usd: 1, links: 7, calls: 412, lean: { usd: -0.3, agents: 2 } }, project: { usd: -0.4, links: 4, lean: { usd: 0, agents: 0 } } })
  const w = col(columns(snap(), info({ savings: sv }), true, false), 'worker')
  expect(texts(w).slice(2)).toEqual([T.leanSub('−$0.30', 2), 'проект: −$0.40 (4)'])
  expect(w.lines.map(l => l.tone)).toEqual([undefined, undefined, 'error', 'error'])
})
test('columns and line: a Savings value without `lean` (kept across /reload-plugins) does not throw', () => {
  const old = { last: null, worker: { usd: 1, links: 2, calls: 3 }, project: { usd: 2, links: 3 } } as any
  expect(() => columns(snap(), info({ savings: old }), true, false)).not.toThrow()
  expect(() => lineTokens(snap(), info({ savings: old }), false)).not.toThrow()
})

test('line: no review token on the band, whatever the data', () => {
  expect(lineTokens(snap(), info({ status: status({ index_problem: 'x' }) }), true).map(x => x.key as string)).not.toContain('review')
})

const tile = (over: object = {}) => ({ key: 'chat', label: 'a', value: 'b', lines: [], ...over }) as any
test('cardSvg escapes <, & and quotes in every text', () => {
  const svg = cardSvg([tile({ label: `<b>&"'`, value: '<i>', lines: [{ text: 'x & "y"' }] })])
  expect(svg).not.toContain('<b>')
  expect(svg).not.toContain('<i>')
  expect(svg).toContain('&#60;b&#62;&#38;&#34;&#39;')
  expect(svg).toContain('x &#38; &#34;y&#34;')
})
test('cardSvg: without limits three tiles share the width, with them four and a meter per window; the alt carries every number', () => {
  const three = columns(snap({ cost: 6.8 }), info(), false, false)
  expect(cardSvg(three).match(/class="tile"/g)).toHaveLength(3)
  const four = columns(snap({ cost: 6.8 }), info(), true, false)
  const svg = cardSvg(four)
  expect(svg.match(/class="tile"/g)).toHaveLength(4)
  expect(svg.match(/<rect class="suggestion"/g)).toHaveLength(2)
  expect(svg).toContain('<rect class="success"') // the warm cache
  const alt = cardAlt(four)
  for (const n of ['$0.02', '$0.96', '23', '120k', '$6.80', '$18.70', '7', '$1.24', '$40.10', '17', '37%', '12%', '1539', '19557/19557', '99']) expect(alt).toContain(n)
  for (const t of four) for (const s of [t.label, t.value, ...t.lines.map(l => l.text)]) expect(alt).toContain(s)
})
test('cardSvg: long texts are cut with …, the source stays under the cap of 131072', () => {
  const long = 'x'.repeat(50_000)
  const svg = cardSvg(['chat', 'worker', 'limits', 'base'].map(key => tile({ key, label: long, value: long, lines: Array(4).fill({ text: long, meter: 2, meterTone: 'suggestion' }) })))
  expect(svg.length).toBeLessThan(131_072)
  expect(svg).toContain('x…</text>')
  expect(svg.startsWith('<svg ')).toBe(true)
})

// WCAG 2 contrast of two #rrggbb colours
const lum = (hex: string) => {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(c => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!
}
const contrast = (a: string, b: string) => (Math.max(lum(a), lum(b)) + 0.05) / (Math.min(lum(a), lum(b)) + 0.05)
test('card palettes: text 4.5:1 and meters 3:1 against the tile, in the light and the dark scheme', () => {
  expect(Math.round(contrast('#ffffff', '#000000'))).toBe(21)
  for (const p of [CARD_COLORS.light, CARD_COLORS.dark]) {
    for (const k of ['v', 's', 'success', 'warning', 'error', COLD] as const) expect(contrast(p[k], p.tile)).toBeGreaterThanOrEqual(4.5)
    for (const k of ['success', 'warning', 'suggestion', COLD] as const) expect(contrast(p[k], p.tile)).toBeGreaterThanOrEqual(3)
  }
  const svg = cardSvg([tile()])
  expect(svg).toContain(`.v{fill:${CARD_COLORS.light.v}}`)
  expect(svg).toContain(`@media (prefers-color-scheme:dark){.tile{fill:${CARD_COLORS.dark.tile}}`)
})

// realistic maxima in every language: nothing the card draws is cut with …
const resets = new Date(now + 3 * 86_400_000).toISOString()
const big = () => columns(snap({ cost: 123.45, tokens: 99_999, limits: [{ kind: 'five_hour', percentUsed: 100, resetsAt: resets }, { kind: 'seven_day', percentUsed: 100, resetsAt: resets }] }),
  info({ status: status({ convs: 99_999, size_mb: 1234.5 }), savings: savings({ last: { usd: -123.45, old_tokens: 303_000, new_tokens: 61_000 }, worker: { usd: 123.45, links: 12, calls: 412, lean: { usd: -123.45, agents: 12 } }, project: { usd: 1234.56, links: 99 } }) }), true, true)
test('cardSvg: no number, money or time is cut in any language, even for the dearer case and the largest values', () => {
  for (const lang of ['en', 'ru', 'uk'] as const) {
    setLanguage(lang)
    expect(cardSvg(big()), lang).not.toContain('…')
    const dear = columns(snap(), info({ savings: savings({ worker: { usd: -123.45, links: 3, calls: 9, lean: { usd: 0, agents: 0 } } }) }), true, false)
    expect(cardSvg(dear), lang).not.toContain('…')
  }
  setLanguage('ru')
})
test('terminal columns: the A labels, the worker value keeps "up to", the last handoff has its sizes; the card keeps the C labels', () => {
  const term = columns(snap(), info(), true, false, true)
  expect(term.map(x => x.label)).toEqual(['Этот чат', 'Весь работник', 'Лимиты', 'База'])
  expect(col(term, 'worker').value).toBe('до $18.70')
  expect(texts(col(term, 'worker'))).toEqual(['передач 7', 'последняя $1.24', '303k → 61k', 'проект: до $40.10 (17)'])
  expect(texts(col(columns(snap(), info(), true, false), 'worker'))).not.toContain('303k → 61k')
  for (const lang of ['en', 'uk'] as const) {
    setLanguage(lang)
    expect(columns(snap(), info(), true, false, true).map(x => x.label)).toEqual(lang === 'en' ? ['This chat', 'Whole worker', 'Limits', 'Base'] : ['Цей чат', 'Весь працівник', 'Ліміти', 'База'])
  }
  setLanguage('ru')
})

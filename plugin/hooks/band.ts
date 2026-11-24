// Pure side of the band: the one line, the Details columns, the time for the delayed worker. No `$`, so the tests call it directly.
import type { Info, Snap } from '../types'
import { cacheState, minutesLeft, price, size } from './guard'
import { T } from './text'

export type Tone = 'error' | 'warning'
export const COLD = 'diffRemovedWord' // the colour of an expired cache: a muted red from the owner's theme; one line to make it darker or lighter
type Hue = Tone | 'success' | typeof COLD
// bar: the cache's marks, drawn in barTone before the text; dim: the text is muted (a tone, when set, wins)
export type Token = { key: 'size' | 'cache' | 'send' | 'saved' | 'base'; text: string; tone?: Hue; bar?: string; barTone?: Hue; dim?: boolean }
export type Col = { key: string; label: string; value: string; sub: string[]; subTone?: Record<number, Tone>; tone?: Tone }

export const SHIELD = '🛡' // the title shortened to this when the row is tight
const usd = (n: number) => `$${n.toFixed(2)}`
const asRec = (v: unknown) => (v && typeof v === 'object' ? (v as Record<string, any>) : undefined)
// the clock time of an ISO stamp, local; with the weekday when it is not the day of `now`
export const when = (iso: string, now: number) => {
  const d = new Date(iso)
  if (Number.isNaN(+d)) return '?'
  const time = d.toLocaleTimeString(T.locale, { hour: '2-digit', minute: '2-digit' })
  return d.toDateString() === new Date(now).toDateString() ? time : `${d.toLocaleDateString(T.locale, { weekday: 'short' })} ${time}`
}

const cacheText = (s: Snap) => {
  const state = cacheState(s.at, s.now)
  return state === 'warm' ? T.bandWarm(minutesLeft(s.at, s.now)) : T.bandCache[state]
}

export const money = (n: number): { text: string; tone?: Tone } => (n >= 0 ? { text: usd(n) } : { text: T.dearer(usd(-n)), tone: 'error' })

// Something the owner must act on in the base: an unusable or broken index, a key that is not ok, a real error of the last sync or of the background job.
// Pending vectors, failed-record sentinels and the job's in-progress marker are normal and stay out (the Base column shows N/M); a stored sync error counts only while the sync is on.
export const baseTrouble = (status: Record<string, unknown> | null, isSyncOn: boolean) => {
  const s = asRec(status)
  if (!s) return false
  const jobErrors = Array.isArray(s.job?.errors) ? s.job.errors.filter((e: any) => e?.where !== 'job' && (isSyncOn || e?.where !== 'sync')) : []
  return (
    (typeof s.index_problem === 'string' && s.index_problem !== '') ||
    (s.encryption?.on === true && s.encryption.key !== 'ok') ||
    (isSyncOn && s.sync?.last?.errors > 0) ||
    jobErrors.length > 0
  )
}

// The cache token: a bar of 6 marks, 10 minutes each, and the time; the colour says how safe the cache is.
const cacheToken = (s: Snap): Token => {
  const state = cacheState(s.at, s.now)
  if (state === 'unknown') return { key: 'cache', text: T.bandCache.unknown, dim: true }
  if (state === 'expired') return { key: 'cache', bar: '▱'.repeat(6), barTone: COLD, text: T.bandCold, tone: COLD }
  const min = minutesLeft(s.at, s.now)
  const on = Math.min(6, Math.max(1, Math.round(min / 10)))
  const bar = '▰'.repeat(on) + '▱'.repeat(6 - on)
  return min > 10 ? { key: 'cache', bar, barTone: 'success', text: T.bandMin(min), dim: true } : { key: 'cache', bar, barTone: 'warning', text: T.bandMin(min), tone: 'warning' }
}

export const lineTokens = (s: Snap, info: Info | null, isStaleLit: boolean): Token[] => {
  const state = cacheState(s.at, s.now)
  const warn = isStaleLit ? ('warning' as const) : undefined
  const worker = info?.savings?.worker
  const saved = worker && (worker.links > 0 || (worker.lean?.agents ?? 0) > 0) ? money(worker.usd) : undefined
  return [
    cacheToken(s),
    ...(s.tokens === null ? [] : [{ key: 'send' as const, text: T.sendHere(usd(price(s.model, s.tokens, state === 'expired' || isStaleLit))), tone: warn }]),
    { key: 'size', text: size(s.tokens), tone: warn, dim: warn ? undefined : true },
    ...(saved ? [{ key: 'saved' as const, text: saved.tone ? saved.text : T.saved(saved.text), tone: saved.tone, dim: saved.tone ? undefined : true }] : []),
    ...(baseTrouble(info?.status ?? null, info?.isSyncOn ?? false) ? [{ key: 'base' as const, text: T.baseTrouble, tone: 'warning' as const }] : []),
  ]
}

// The cells the tokens take: the bar and its text with one space, the tokens with a gap of 2.
export const tokensWidth = (tokens: Token[]) => tokens.reduce((n, x) => n + (x.bar ? x.bar.length + 1 : 0) + x.text.length, 0) + 2 * Math.max(0, tokens.length - 1)

// Drops the savings, the size, the price and the cache, in that order, until the line fits; the base alarm stays.
export const fitTokens = (tokens: Token[], budget: number) => {
  let out = tokens
  for (const key of ['saved', 'size', 'send', 'cache']) if (tokensWidth(out) > budget) out = out.filter(t => t.key !== key)
  return out
}

// "up to $X" for a saving, the dearer form (an error) as it is
const upTo = (m: { text: string; tone?: Tone }) => (m.tone ? m.text : T.upTo(m.text))

export const columns = (s: Snap, info: Info | null, showLimits: boolean): Col[] => {
  const state = cacheState(s.at, s.now)
  const chat: Col = {
    key: 'chat', label: T.col.chat, value: `${size(s.tokens)} · ${cacheText(s)}`,
    sub: [
      ...(s.tokens === null ? [] : [`${T.sendHere(usd(price(s.model, s.tokens, false)))} / ${T.coldPrice(usd(price(s.model, s.tokens, true)))}`]),
      ...(s.cost === null ? [] : [T.spent(usd(s.cost))]),
    ],
  }

  const sv = info?.savings
  const last = sv?.last ? money(sv.last.usd) : undefined
  const lastCol: Col = {
    key: 'last', label: T.col.last, value: sv ? (last?.text ?? '—') : '?', tone: last?.tone,
    sub: sv?.last ? [`${size(sv.last.old_tokens)} → ${size(sv.last.new_tokens)}`] : [],
  }

  const w = sv?.worker
  const lean = w?.lean // a Savings kept across /reload-plugins may predate `lean`
  const wm = w && (w.links > 0 || (lean?.agents ?? 0) > 0) ? money(w.usd) : undefined
  const workerCol: Col = {
    key: 'worker', label: T.col.worker, value: sv ? (wm ? upTo(wm) : '—') : '?', tone: wm?.tone,
    sub: sv ? [...(w && w.links > 0 ? [T.workerSub(w.links, w.calls)] : []), ...(lean && lean.agents > 0 ? [T.leanSub(money(lean.usd).text, lean.agents)] : []), ...(sv.project ? [T.projectSub(upTo(money(sv.project.usd)), sv.project.links)] : [])] : [],
  }
  const dearer: Record<number, 'error'> = {}
  if (lean && lean.agents > 0 && money(lean.usd).tone) dearer[(w?.links ?? 0) > 0 ? 1 : 0] = 'error'
  if (sv?.project && money(sv.project.usd).tone) dearer[workerCol.sub.length - 1] = 'error' // the project line is the last one
  if (Object.keys(dearer).length) workerCol.subTone = dearer

  const [first, ...rest] = s.limits
  const limitsCol: Col[] = showLimits && first
    ? [{
        key: 'limits', label: T.col.limits, value: T.limit(T.limitNames[first.kind] ?? first.kind, first.percentUsed),
        sub: [
          ...(first.resetsAt ? [T.resets(when(first.resetsAt, s.now))] : []),
          ...rest.map(l => `${T.limit(T.limitNames[l.kind] ?? l.kind, l.percentUsed)}${l.resetsAt ? `, ${when(l.resetsAt, s.now)}` : ''}`),
        ],
      }]
    : []

  const st = asRec(info?.status)
  const v = asRec(st?.vectors)
  const enc = asRec(st?.encryption)
  const at = (iso: unknown) => (typeof iso === 'string' ? when(iso, s.now) : '—')
  const isRead = st !== undefined && typeof st.convs === 'number' // a failed status carries only the reason
  const baseCol: Col = {
    key: 'base', label: T.col.base, value: isRead ? T.baseConvs(st.convs) : '?', tone: baseTrouble(info?.status ?? null, info?.isSyncOn ?? false) ? 'warning' : undefined,
    sub: isRead
      ? [
          ...(v ? [T.baseVectors(v.with_vectors, v.total)] : []),
          T.baseSize(Math.round(st.size_mb), enc?.on ? (enc.db === 'sqlcipher' ? 'SQLCipher' : enc.db === 'efs' ? 'EFS' : '—') : '—'),
          T.baseTimes(at(st.sync?.last?.at), at(st.job?.at)),
        ]
      : [],
  }
  return [chat, lastCol, workerCol, ...limitsCol, baseCol]
}

// Per window kind the newer reading of the stored and the live one: a later reset is a newer window; the same reset (within a minute) keeps the higher share, since it never drops within a window; a tie keeps the stored one. Stored windows without a reset time are dropped.
export const newerLimits = (kept: Snap['limits'], live: Snap['limits']) => {
  const ms = (l?: Snap['limits'][number]) => Date.parse(l?.resetsAt ?? '')
  const keptWins = (k: Snap['limits'][number], l: Snap['limits'][number]) => ms(k) > ms(l) + 60_000 || (Math.abs(ms(k) - ms(l)) <= 60_000 && k.percentUsed >= l.percentUsed)
  return [...new Set([...kept, ...live].map(l => l.kind))].flatMap(kind => {
    const k = kept.find(x => x.kind === kind)
    const l = live.find(x => x.kind === kind)
    if (!l) return ms(k) >= 0 ? [k!] : []
    return [k && keptWins(k, l) ? k : l]
  })
}

// Start times to offer: an exhausted window cannot be launched into before its reset, so the floor is the latest exhausted reset; then the 90%+ resets from the floor, plus the earliest reset (the 5-hour one while the week has room). Offered when a limit is at 90%+ or resets within 5 hours. Each + 5 minutes so the worker does not hit the next limit.
export const delayTimes = (limits: Snap['limits'], now: number) => {
  const live = limits.flatMap(l => (l.resetsAt && Date.parse(l.resetsAt) > now ? [{ at: Date.parse(l.resetsAt), p: l.percentUsed }] : []))
  if (!live.some(l => l.p >= 90 || l.at <= now + 18_000_000)) return []
  const floor = Math.max(now, ...live.filter(l => l.p >= 100).map(l => l.at))
  const ok = live.filter(l => l.at >= floor)
  const times = [...ok.filter(l => l.p >= 90).map(l => l.at), Math.min(...ok.map(l => l.at))]
  return [...new Set(times)].sort((a, b) => a - b).map(t => t + 300_000)
}

// A thin line the desktop draws above our band so it does not merge with the band drawn above it. It cannot read the app's theme, so it follows the system's.
export const RULE_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="12" viewBox="0 0 1200 12"><style>.d{stroke:#1f1e1d;stroke-opacity:.12}@media (prefers-color-scheme:dark){.d{stroke:#fff;stroke-opacity:.14}}</style><line class="d" x1="0" y1="6" x2="1200" y2="6" stroke-width="2"/></svg>'

// Pure side of the band: the one line, the Details columns and the desktop's card, the time for the delayed worker. No `$`, so the tests call it directly.
import type { BgView, Info, Snap } from '../types'
import { endMark, lastEnded, minutes, progressOf } from './bg'
import { CACHE_MS, cacheState, isGuessed, minutesLeft, price, size } from './guard'
import { clip } from './lessons'
import type { LessonsView } from './lessons'
import { T } from './text'

export type Tone = 'error' | 'warning'
export const COLD = 'diffRemovedWord' // the colour of an expired cache: a muted red from the owner's theme; one line to make it darker or lighter
type Hue = Tone | 'success' | 'suggestion' | typeof COLD
// bar: the cache's marks, drawn in barTone before the text; dim: the text is muted (a tone, when set, wins)
// short: the text when the row is tight
export type Token = { key: 'size' | 'cache' | 'send' | 'saved' | 'base'; text: string; short?: string; tone?: Hue; bar?: string; barTone?: Hue; dim?: boolean }
// A Details column, the same for the terminal's columns and the desktop's card; a line without a tone is muted. meter: the share a bar above the line shows, on the card only.
export type Line = { text: string; tone?: Hue; meter?: number; meterTone?: Hue }
export type Col = { key: 'chat' | 'worker' | 'lessons' | 'bg' | 'base'; label: string; value: string; tone?: Hue; lines: Line[] }

export const SHIELD = '🛡' // the band's title in the terminal
const usd = (n: number) => `$${n.toFixed(2)}`
const asRec = (v: unknown) => (v && typeof v === 'object' ? (v as Record<string, any>) : undefined)
// the clock time of an ISO stamp, local; with the weekday when it is not the day of `now`
export const when = (iso: string, now: number) => {
  const d = new Date(iso)
  if (Number.isNaN(+d)) return '?'
  const time = d.toLocaleTimeString(T.locale, { hour: '2-digit', minute: '2-digit' })
  if (d.toDateString() === new Date(now).toDateString()) return time
  // 6 days or more away the weekday alone can be today's own: the date too
  const far = Math.abs(+d - now) >= 6 * 86_400_000
  return `${d.toLocaleDateString(T.locale, { weekday: 'short', ...(far && { day: 'numeric', month: 'short' }) })} ${time}`
}

const cacheText = (s: Snap) => {
  const state = cacheState(s.at, s.now, s.ttl)
  return state === 'warm' ? T.bandWarm(minutesLeft(s.at, s.now, s.ttl)) : T.bandCache[state]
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

// The cache token: a bar of 6 marks, a sixth of the lifetime each, and the time; the colour says how safe the cache is.
const cacheToken = (s: Snap): Token => {
  const state = cacheState(s.at, s.now, s.ttl)
  if (state === 'unknown') return { key: 'cache', text: T.bandCache.unknown, dim: true }
  if (state === 'expired') return { key: 'cache', bar: '▱'.repeat(6), barTone: COLD, text: T.bandCold, tone: COLD }
  const min = minutesLeft(s.at, s.now, s.ttl)
  const mark = (s.ttl ?? CACHE_MS) / 360_000
  const on = Math.min(6, Math.max(1, Math.round(min / mark)))
  const bar = '▰'.repeat(on) + '▱'.repeat(6 - on)
  const ttl = s.ttl ?? CACHE_MS
  return ttl - (s.now - s.at!) > (ttl < CACHE_MS ? 60_000 : ttl / 6) ? { key: 'cache', bar, barTone: 'success', text: T.bandMin(min), dim: true } : { key: 'cache', bar, barTone: 'warning', text: T.bandMin(min), tone: 'warning' }
}

// what the next message here costs: at the cold rate once the cache expired
// "?": the model is not in the price table, so the price is a guess
const guessed = (s: Snap) => (isGuessed(s.model) ? '?' : '')
const sendCost = (s: Snap, tokens: number) => usd(price(s.model, tokens, cacheState(s.at, s.now, s.ttl) === 'expired', s.ttl)) + guessed(s)

const savedToken = (n: number): Token => {
  const m = money(n)
  return { key: 'saved', text: upTo(m, T.saved), short: upTo(short(n), T.savedShort), tone: m.tone, dim: m.tone ? undefined : true }
}

export const lineTokens = (s: Snap, info: Info | null, isStaleLit: boolean): Token[] => {
  const warn = isStaleLit ? ('warning' as const) : undefined
  const worker = info?.savings?.worker
  const cost = s.tokens === null ? '' : sendCost(s, s.tokens)
  return [
    cacheToken(s),
    ...(s.tokens === null ? [] : [{ key: 'send' as const, text: T.sendHere(cost), short: `≈\u00a0${cost}`, tone: warn }]),
    { key: 'size', text: size(s.tokens), tone: warn, dim: warn ? undefined : true },
    ...(worker && (worker.links > 0 || (worker.lean?.agents ?? 0) > 0) ? [savedToken(worker.usd)] : []),
    ...(baseTrouble(info?.status ?? null, info?.isSyncOn ?? false) ? [{ key: 'base' as const, text: T.baseTrouble, tone: 'warning' as const }] : []),
  ]
}

export const DESKTOP_CHAR = 1.1 // code-font cells one char of the proportional UI font takes (7.6 px over a 7 px cell); tune live
export const DESKTOP_WIDE = 2 // cells a ▰, a ▱ or an emoji takes (13.7 px over 7 px)
export const termWidth = (s: string) => s.length // the terminal: a cell per char, an nbsp too
export const desktopWidth = (s: string) => [...s].reduce((n, c) => n + (/[▰▱]/.test(c) || c.codePointAt(0)! > 0xffff ? DESKTOP_WIDE : DESKTOP_CHAR), 0)

// The width the tokens take: the bar and its text with one space, the tokens with a gap of 2.
export const tokensWidth = (tokens: Token[], width = termWidth) => tokens.reduce((n, x) => n + (x.bar ? width(x.bar) + 1 : 0) + width(x.text), 0) + 2 * Math.max(0, tokens.length - 1)

// The owner's order, each step only while the row does not fit: the short saving, no saving, no size, the short price, no price, no cache; the base alarm stays.
// budget: the room for the tokens (the caller takes the title off); width: the measure of a text.
export const fitRow = (tokens: Token[], budget: number, width = termWidth) => {
  const shorten = (key: Token['key']) => (r: Token[]) => r.map(t => (t.key === key && t.short ? { ...t, text: t.short } : t))
  const drop = (key: Token['key']) => (r: Token[]) => r.filter(t => t.key !== key)
  let row = tokens
  for (const step of [shorten('saved'), drop('saved'), drop('size'), shorten('send'), drop('send'), drop('cache')])
    if (tokensWidth(row, width) > budget) row = step(row)
  return row
}

// "up to $X" for a saving, the dearer form (an error) as it is
const upTo = (m: { text: string; tone?: Tone }, f = T.upTo) => (m.tone ? m.text : f(m.text))
// the short form for the columns: a saving as it is, a loss as "−$X" in the error tone, so no number is cut for width
const short = (n: number): { text: string; tone?: Tone } => (n >= 0 ? { text: usd(n) } : { text: `−${usd(-n)}`, tone: 'error' })
// one line per known part
const lines = (parts: string[], tone?: Hue): Line[] => parts.filter(Boolean).map(text => ({ text, tone }))

// The Details columns, one source for the terminal's columns and the desktop's card (isTerm: the terminal's labels and the last handoff's sizes); a value that is not known leaves its line out. Every line is short, none joined, so no number is cut for width.
export const columns = (s: Snap, info: Info | null, isStaleLit: boolean, isTerm: boolean, lessons: LessonsView, bg: BgView | null, agentsToday: number | null = null): Col[] => {
  const label = isTerm ? T.colTerm : T.col
  const cache = cacheToken(s)
  const chat: Col = {
    key: 'chat', label: label.chat, value: s.tokens === null ? '?' : sendCost(s, s.tokens), tone: isStaleLit ? 'warning' : undefined,
    lines: [
      ...(s.tokens === null ? [] : [{ text: T.coldPrice(usd(price(s.model, s.tokens, true, s.ttl)) + guessed(s)) }]),
      { text: cacheText(s), tone: cache.tone, meter: cache.bar ? Math.max(0, minutesLeft(s.at, s.now, s.ttl)) / ((s.ttl ?? CACHE_MS) / 60_000) : undefined, meterTone: cache.barTone },
      ...lines([s.tokens === null ? '' : size(s.tokens), s.cost === null ? '' : T.spent(usd(s.cost))]),
    ],
  }

  const sv = info?.savings
  const w = sv?.worker
  const lean = w?.lean // a Savings kept across /reload-plugins may predate `lean`
  const wm = w && (w.links > 0 || (lean?.agents ?? 0) > 0) ? short(w.usd) : undefined
  const last = sv?.last ? short(sv.last.usd) : undefined
  const worker: Col = {
    key: 'worker', label: label.worker, value: sv ? (wm ? upTo(wm) : '—') : '?', tone: wm && (wm.tone ?? 'success'),
    lines: [
      ...lines([w && w.links > 0 ? T.handoffs(w.links) : '']),
      ...(last ? lines([T.lastHandoff(last.text)], last.tone) : []),
      ...(isTerm && sv?.last ? lines([`${size(sv.last.old_tokens)} → ${size(sv.last.new_tokens)}`]) : []),
      ...(lean && lean.agents > 0 ? [{ text: T.leanSub(short(lean.usd).text, lean.agents), tone: short(lean.usd).tone }] : []),
      ...(agentsToday === null ? [] : [{ text: T.agentsToday(agentsToday) }]),
      ...(sv?.project ? [{ text: T.projectSub(upTo(short(sv.project.usd)), sv.project.links), tone: short(sv.project.usd).tone }] : []),
    ],
  }

  const les: Col = {
    key: 'lessons', label: label.lessons, value: lessons.isOn ? T.lessonsValue(lessons.rulesTokens + lessons.shownTokens) : '—',
    lines: lessons.isOn
      ? [{ text: T.lessonsAll(lessons.rules, lessons.rulesTokens) }, { text: T.lessonsProject(lessons.project) }, { text: T.lessonsShown(lessons.shown, lessons.shownTokens) }, ...(lessons.stopped > 0 ? [{ text: T.lessonsStopped(lessons.stopped) }] : [])]
      : lines([T.lessonsOff]),
  }

  // a name is cut to the width of a terminal column (5 of them at 80), the numbers beside it are not (clip)
  const jobs = bg?.q.jobs ?? []
  const run = jobs.find(j => j.state === 'running')
  const waiting = jobs.filter(j => j.state === 'waiting')
  const ended = bg && lastEnded(bg.q)
  const { mark, tone: endTone } = ended ? endMark(ended) : { mark: undefined, tone: undefined }
  const p = run && bg ? progressOf(run, bg.last, s.now) : null
  const bgTile: Col[] = bg && (run || waiting.length || jobs.some(j => j.ended && !bg.delivered?.includes(j.id))) // else nothing is left to tell
    ? [{
        key: 'bg', label: label.bg, value: run || waiting.length ? `${run ? 1 : 0} + ${waiting.length}` : '—',
        lines: [
          ...(run ? [{ text: clip(run.name, 14) }, { text: T.bgTime(minutes(Date.parse(run.started ?? ''), s.now), run.expected_minutes), ...(p ? { meter: p.share, meterTone: 'suggestion' as const } : {}) }] : []),
          ...(waiting.length ? [{ text: T.bgNext }, ...waiting.slice(0, 3).map(j => ({ text: clip(j.name, 14) })), ...(waiting.length > 3 ? [{ text: `+${waiting.length - 3}` }] : [])] : []),
          ...(ended ? [{ text: `${mark} ${clip(ended.name, 12)}`, tone: endTone }, { text: T.bgAt(when(ended.ended!, s.now)) }] : []),
        ],
      }]
    : []

  const st = asRec(info?.status)
  const v = asRec(st?.vectors)
  const enc = asRec(st?.encryption)
  const at = (iso: unknown) => (typeof iso === 'string' ? when(iso, s.now) : '—')
  const isRead = st !== undefined && typeof st.convs === 'number' // a failed status carries only the reason
  const base: Col = {
    key: 'base', label: label.base, value: isRead ? String(st.convs) : '?', tone: baseTrouble(info?.status ?? null, info?.isSyncOn ?? false) ? 'warning' : undefined,
    lines: isRead
      ? [
          { text: T.baseConvs },
          ...(v ? [{ text: T.baseVectors(v.with_vectors, v.total) }] : []),
          { text: T.baseSize(Math.round(st.size_mb), enc?.on ? (enc.db === 'sqlcipher' ? 'SQLCipher' : enc.db === 'efs' ? 'EFS' : '—') : '—') },
          { text: T.baseSync(at(st.sync?.last?.at)) },
          { text: T.baseJob(at(st.job?.at)) },
        ]
      : [],
  }
  return [chat, worker, les, ...bgTile, base]
}

// The card's colours per scheme: the tile, the meters' track, the value, the muted text, then the tones (text and meters). Dark is the owner's palette with its muted grey and cold red a little lighter, so text keeps 4.5:1 on the tile.
export const CARD_COLORS = {
  light: { tile: '#f0eee6', track: '#dcd9d0', v: '#1f1e1d', s: '#6b6964', success: '#2a7130', warning: '#8a5a00', error: '#c62828', suggestion: '#4f5bd5', [COLD]: '#9e3a4e' },
  dark: { tile: '#2d2c2a', track: '#3a3936', v: '#e8e6e3', s: '#979490', success: '#4eba65', warning: '#ffc107', error: '#ff6b80', suggestion: '#b1b9f9', [COLD]: '#c5808e' },
}
const FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif"
const fills = (p: Record<string, string>) => Object.entries(p).map(([k, c]) => `.${k}{fill:${c}}`).join('')
// The image cannot read the app's theme, so it follows the system's.
const CARD_STYLE = `text{font:12px ${FONT}}.v{font:600 22px ${FONT}}${fills(CARD_COLORS.light)}@media (prefers-color-scheme:dark){${fills(CARD_COLORS.dark)}}`
const CARD_W = 800
const CARD_W5 = 1000 // a fifth tile (a run) would leave 129px a line: the worker's "up to $123.45" would be cut, so the card grows instead

const esc = (s: string) => s.replace(/[<>&"']/g, c => `&#${c.charCodeAt(0)};`)
// shortcut: a text's width is guessed from its characters (narrow ones 0.3 em, the rest 0.58, bold 0.62); measure it in the app if the card cuts too early or spills
const fit = (s: string, px: number, font: number) => {
  let w = 0
  for (let i = 0; i < s.length; i++) {
    w += font * (' .,:;·|()/\'-'.includes(s[i]!) ? 0.3 : font > 12 ? 0.62 : 0.58) // the 22px value is the bold one
    if (w > px) return `${s.slice(0, Math.max(1, i - 1))}…`
  }
  return s
}

// The desktop's Details: a tile per column, sharing the width; label 12px muted, value 22px bold, lines 12px, a 6px meter above a line that has one.
export const cardSvg = (cols: Col[]) => {
  const gap = 8
  const pad = 12
  const cardW = cols.length > 4 ? CARD_W5 : CARD_W
  const tw = Math.floor((cardW - gap * (cols.length - 1)) / cols.length)
  const inner = tw - 2 * pad
  let bottom = 0
  const body = cols.map((c, i) => {
    const x = i * (tw + gap) + pad
    const text = (y: number, cls: string, s: string, font = 12) => `<text class="${cls}" x="${x}" y="${y}">${esc(fit(s, inner, font))}</text>`
    let y = 54
    let out = text(24, 's', c.label) + text(y, c.tone ? `v ${c.tone}` : 'v', c.value, 22)
    for (const l of c.lines) {
      if (l.meter !== undefined) {
        const filled = Math.round(inner * Math.min(1, Math.max(0, l.meter)))
        out += `<rect class="track" x="${x}" y="${y + 9}" width="${inner}" height="6" rx="3"/>${filled ? `<rect class="${l.meterTone}" x="${x}" y="${y + 9}" width="${filled}" height="6" rx="3"/>` : ''}`
        y += 12
      }
      y += 18
      out += text(y, l.tone ? `s ${l.tone}` : 's', l.text)
    }
    bottom = Math.max(bottom, y)
    return out
  })
  const h = bottom + pad + 4
  const tiles = cols.map((_, i) => `<rect class="tile" x="${i * (tw + gap)}" y="0" width="${tw}" height="${h}" rx="8"/>`).join('')
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${cardW}" height="${h}" viewBox="0 0 ${cardW} ${h}"><style>${CARD_STYLE}</style>${tiles}${body.join('')}</svg>`
}
// What the card says, as text: every label, value and line.
export const cardAlt = (cols: Col[]) => cols.map(c => [`${c.label}: ${c.value}`, ...c.lines.map(l => l.text)].join(', ')).join('. ')

// Per window kind the newer reading of the stored and the live one. Readings that both have the time they were taken (`at`) go by it. Else a later reset is a newer window; the same reset (within a minute) keeps the higher share, since it never drops within a window; a tie keeps the stored one. Stored windows without a reset time are dropped.
export const newerLimits = (kept: Snap['limits'], live: Snap['limits']) => {
  const ms = (l?: Snap['limits'][number]) => Date.parse(l?.resetsAt ?? '')
  const keptWins = (k: Snap['limits'][number], l: Snap['limits'][number]) => ms(k) > ms(l) + 60_000 || (Math.abs(ms(k) - ms(l)) <= 60_000 && k.percentUsed >= l.percentUsed)
  return [...new Set([...kept, ...live].map(l => l.kind))].flatMap(kind => {
    const k = kept.find(x => x.kind === kind)
    const l = live.find(x => x.kind === kind)
    if (!l) return ms(k) >= 0 ? [k!] : []
    const isKept = k && (k.at && l.at && k.at !== l.at ? k.at > l.at : keptWins(k, l))
    return [isKept ? k : l]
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

// The crystal on the desktop band instead of the title; its colours read on a light and a dark theme.
export const CRYSTAL_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 32 32"><defs><linearGradient id="ga" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#46e3d2"/><stop offset="1" stop-color="#1c5cb5"/></linearGradient><clipPath id="fa" clipPathUnits="userSpaceOnUse"><rect x="0" y="17" width="32" height="16"/></clipPath></defs><g transform="rotate(-24 16 17)"><ellipse cx="16" cy="17" rx="14.6" ry="5.4" fill="none" stroke="#3cc9c9" stroke-width="2" opacity=".5"/></g><g transform="rotate(-16 16 16)"><path d="M16 2.5 L24.5 15 L16 29.5 L7.5 15 Z" fill="url(#ga)" stroke="#16508f" stroke-width=".9" stroke-linejoin="round"/><path d="M16 2.5 L7.5 15 L16 15 Z" fill="#fff" opacity=".22"/><path d="M16 2.5 V29.5 M7.5 15 H24.5" stroke="#eafffb" stroke-width=".7" opacity=".6"/></g><g transform="rotate(-24 16 17)"><ellipse cx="16" cy="17" rx="14.6" ry="5.4" fill="none" stroke="#5eead4" stroke-width="2.3" clip-path="url(#fa)"/></g></svg>'
export const CRYSTAL_CELLS = 3 // 16 px over a 7 px code-font cell, in the row budget

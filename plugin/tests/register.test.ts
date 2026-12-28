import { expect, mock, test } from 'claude-code/testing'
import type { CommandRunInput, SessionCompactResult, SessionMessage } from 'claude-code'
import { ru } from '../hooks/lang/ru'
import { uk } from '../hooks/lang/uk'
import { notePath, summaryPath } from '../hooks/notes'
import { CRYSTAL_SVG, SHIELD, when } from '../hooks/band'
import { clip, END, lessonPreview, plain, RULES_CONV, START, ruleCost, ruleLine, rulesSection, suggestPrompt, tokensOf } from '../hooks/lessons'
import { bgQuestion, progressBar, queueText } from '../hooks/bg'
import { agentQuestion } from '../hooks/agents'
import { askBlock, fenced } from '../hooks/quote'
import { grantKey } from '../hooks/grant'
import { price } from '../hooks/guard'
import { T } from '../hooks/text'
import { HIDE_MAX } from '../hooks/recall'

const usage = { context: { tokens: 512_000, window: 1_000_000 }, rateLimits: [{ kind: 'five_hour', percentUsed: 7 }] }
const turn = { answer: '', durationMs: 1, isAborted: false, turnId: 't', reason: 'answer', usage: { input_tokens: 1, output_tokens: 1, cache_read_input_tokens: 0, cache_creation_input_tokens: 0, model: 'claude-opus-5-5' } }
// a person's /command as the engine stamps it: typed at the prompt (composer), on the main screen of an 80-column terminal
const typedCmd = (command: string, args = ''): CommandRunInput => ({ command, args, origin: { kind: 'composer' }, presentation: { isFullscreen: false, columns: 80 } })
// polls a condition instead of sleeping a fixed time: the machine may be slow, the test must not be
const until = async (cond: () => unknown, ms = 5000) => {
  for (let i = 0; i < ms / 10; i++) { // not Date.now: the mock clock freezes it
    await new Promise(r => (globalThis as any).setTimeout(r, 10))
    if (await cond()) return
  }
  throw new Error('until: the condition did not come true')
}
const SLOW = { timeoutMs: 20_000 } // 10+ minutes of 30 s ticks: past the 5 s limit under load
const props = { hasSurvey: false, isWorking: false, maxRows: 10, bodyColumns: 80 }

const ran = (stdout: string) => ({ value: { exitCode: 0, stdout, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } })
const noTurn = () => ran('{"tokens":null,"at":null,"model":null}')

// stands for the engine beneath the plugin; `statuses` collects what the status line was set to, `answerRun` answers cg.py
const ids = { now: 'id' }
const chat = { model: 'claude-opus-5-5', switches: true, version: '2.1.295' } // what /model does in the mock
const wire = (on: any, statuses: (string | undefined)[], answerUsage: () => unknown, answerRun: (_: unknown, e: { argv: string[] }) => unknown = noTurn, store = new Map<string, unknown>()) => {
  ids.now = 'id'
  chat.model = 'claude-opus-5-5'
  chat.switches = true
  chat.version = '2.1.295'
  const clock = mock.clock(on, { now: 10_000_000_000 })
  on('store.get', (_: unknown, e: { key: string }) => ({ value: store.get(e.key) }))
  on('store.set', (_: unknown, e: { key: string; value: unknown }) => {
    const set = () => (store.set(e.key, e.value), { value: undefined })
    const held = (store as { hold?: (key: string) => Promise<void> | undefined }).hold?.(e.key) // a test that keeps a write waiting
    return held ? held.then(set) : set()
  })
  on('store.keys', () => ({ value: [...store.keys()] }))
  on('store.delete', (_: unknown, e: { key: string }) => (store.delete(e.key), { value: undefined }))
  on('session.id', () => ({ value: ids.now }))
  on('session.model', () => ({ value: chat.model }))
  on('session.usage', answerUsage)
  on('session.version', () => ({ value: { version: chat.version } }))
  on('process.run', answerRun)
  on('ui.status', (_: unknown, e: { text?: string }) => (statuses.push(e.text), { value: undefined }))
  on('ui.render', { component: 'AbovePrompt' }, () => ({ type: 'Text', children: ['no band'] }))
  on('turn.complete', () => ({ text: '' }))
  return clock
}
const buttons = async (ui: any) => (await ui.findAll({ type: 'Button' })).map((b: { key: string }) => b.key)

test('a failed refresh shows its error in the status line', SLOW, async ($, on) => {
  const statuses: (string | undefined)[] = []
  const store = new Map<string, unknown>()
  wire(on, statuses, () => ({ deny: 'boom' }), undefined, store)
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(statuses.some(t => t?.startsWith(T.statusError('')))).toBe(true)
  expect(store.get('lastError')).toMatchObject({ at: 10_000_000_000, where: 'al-band' }) // kept for /al-health too
})

test('an armed picker lasts one turn', SLOW, async ($, on) => {
  wire(on, [], () => ({ value: usage }))
  await ($ as any).command.run({ command: 'al-band', args: '' })
  const ui = await $.ui.mount({ plugin: 'alethite', surface: 'terminal', component: 'AbovePrompt', props } as never)

  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'cancel'])
  await ($ as any).turn.complete(turn)
  expect(await buttons(ui)).toEqual(['launch', 'details'])
})

const plainButtons = async (ui: any) => (await ui.findAll({ type: 'Button' })).map((b: { props: { plain?: boolean } }) => b.props.plain === true)
for (const surface of ['desktop', 'terminal']) {
  test(`on ${surface} the collapsed row is plain, a line high; the New worker buttons are native, not plain`, async ($, on) => {
    wire(on, [], () => ({ value: usage }))
    await ($ as any).command.run({ command: 'al-band', args: '' })
    const ui = await $.ui.mount({ plugin: 'alethite', surface, component: 'AbovePrompt', props } as never)
    expect(await plainButtons(ui)).toEqual([true, true])
    expect((await ui.findAll({ type: 'Text' })).filter((t: any) => t.props.color === 'ide')).toHaveLength(2)
    await ui.press({ key: 'launch' })
    expect(await plainButtons(ui)).toEqual([false, false, false])
    expect((await ui.findAll({ type: 'Box' })).filter((b: any) => b.props.borderColor === 'ide')).toHaveLength(0)
  })
}

test('while the model works the row stays without New worker', async ($, on) => {
  wire(on, [], () => ({ value: usage }))
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(await buttons(await $.ui.mount({ plugin: 'alethite', surface: 'terminal', component: 'AbovePrompt', props: { ...props, isWorking: true } } as never))).toEqual(['details'])
})

const noSize = () => ({ value: { context: { window: 1_000_000 }, rateLimits: [] } })

test('after a restart the size comes from cg.py last-turn, asked once per chat', async ($, on) => {
  const statuses: (string | undefined)[] = []
  const argvs: string[][] = []
  const store = new Map<string, unknown>()
  const at = new Date(10_000_000_000 - 2 * 3_600_000).toISOString()
  wire(on, statuses, noSize, (_, e) => (argvs.push(e.argv), ran(JSON.stringify({ tokens: 300_000, at, model: 'm' }))), store)
  await ($ as any).command.run({ command: 'al-band', args: '' })
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(statuses).toContain(T.ctx('300k', T.cacheExpired))
  expect(argvs.filter(a => a.includes('last-turn')).length).toBe(1)
  expect(store.get('turn:id')).toEqual({ at: Date.parse(at), tokens: 300_000, model: 'm' })
})

test('after /model the cache of the other model is cold; the same model, with or without a mark, and a record without one are warm', async ($, on) => {
  const statuses: (string | undefined)[] = []
  const store = new Map<string, unknown>()
  wire(on, statuses, () => ({ value: usage }), undefined, store)
  await ($ as any).turn.complete(turn)
  expect(store.get('turn:id')).toMatchObject({ model: 'claude-opus-5-5' })
  const after = async (model: string) => {
    chat.model = model
    await ($ as any).command.run({ command: 'al-band', args: '' })
    return statuses.at(-1)
  }
  expect(await after('claude-sonnet-5-5')).toBe(T.ctx('512k', T.cacheExpired))
  expect(await after('claude-opus-5-5[1m]')).toBe(T.ctx('512k', T.cacheLeft(60)))
  store.set('turn:id', { at: 10_000_000_000, tokens: 512_000 })
  expect(await after('claude-sonnet-5-5')).toBe(T.ctx('512k', T.cacheLeft(60)))
})

test('the turn size is kept for the last 200 chats: the 201st pushes out the oldest by at', SLOW, async ($, on) => {
  const store = new Map<string, unknown>()
  for (let i = 1; i <= 200; i++) store.set(`turn:c${i}`, { at: i, tokens: i })
  store.set('rulesShown:c1', 'old').set('rulesShown:c2', 'kept')
  wire(on, [], () => ({ value: usage }), undefined, store)
  await ($ as any).turn.complete(turn) // the current chat, id "id", is the 201st
  expect(store.has('rulesShown:c1')).toBe(false) // the pinned rules text goes with its chat
  expect(store.get('rulesShown:c2')).toBe('kept')
  const turns = [...store.keys()].filter(k => k.startsWith('turn:'))
  expect(turns.length).toBe(200)
  expect(store.has('turn:c1')).toBe(false)
  expect(store.get('turn:c2')).toEqual({ at: 2, tokens: 2 })
  expect(store.get('turn:id')).toEqual({ at: 10_000_000_000, tokens: 512_000, model: 'claude-opus-5-5' })
})

test('over 200 chats: a chat in its first turn, with no size yet, keeps what it was allowed', SLOW, async ($, on) => {
  const store = new Map<string, unknown>()
  for (let i = 1; i <= 200; i++) store.set(`turn:c${i}`, { at: i, tokens: i })
  store.set('turn:new', { at: null, made: 9_999_999_999, tokens: null }).set('allowRun:new', ['lesson'])
  wire(on, [], () => ({ value: usage }), undefined, store)
  await ($ as any).turn.complete(turn)
  expect([store.has('turn:new'), store.has('allowRun:new'), store.has('turn:c1')]).toEqual([true, true, false])
})

test('the size record of a chat with no turn yet keeps the time it was made', async ($, on) => {
  const store = new Map<string, unknown>()
  wire(on, [], noSize, () => ran('{"tokens":null,"at":null}'), store)
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(store.get('turn:id')).toMatchObject({ at: null, made: 10_000_000_000 })
})

test('python missing: one toast, the error is kept for /al-health', async ($, on) => {
  const toasts: string[] = []
  on('ui.toast', (_: unknown, e: { text: string }) => (toasts.push(e.text), { value: undefined }))
  wire(on, [], noSize, () => ({ deny: 'ENOENT' }))
  on('session.root', () => ({ value: 'C:/w' }))
  await ($ as any).command.run({ command: 'al-band', args: '' })
  await ($ as any).command.run({ command: 'al-band', args: '' })
  // the engine's own reason follows (a timeout must not read like a missing command), worded by the engine
  const lead = `${T.pythonMissing('python')} (`
  expect(toasts).toHaveLength(1)
  expect(toasts[0]!.startsWith(T.toast(T.failed('last-turn', lead)))).toBe(true)
  expect(toasts[0]!.endsWith('ENOENT)')).toBe(true)
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain('last-turn')
  expect(text).toContain(lead)
})

test('/al-health: version, index figures, auto-memory folder with its fact count', async ($, on) => {
  const dir = 'C:/mem/memory'
  const files = [{ path: 'C:/p/CLAUDE.md', type: 'Project', tokens: 1 }, { path: `${dir}/MEMORY.md`, type: 'AutoMem', tokens: 1 }]
  const vectors = { model: 'embeddinggemma', with_vectors: 3000, total: 3400, updated: '2026-10-18T09:00:00Z' }
  const status = { db: 'C:/x/mem.db', convs: 12, rows: 3400, last_update: '2026-10-13T09:00:00', size_mb: 1.5, vectors, project: { key: 'c:/w', convs: 5 } }
  const argvs: string[][] = []
  wire(on, [], () => ({ value: { context: { window: 1_000_000, breakdown: { memoryFiles: files } }, rateLimits: [] } }), (_, e) => (argvs.push(e.argv), e.argv.includes('status') ? ran(JSON.stringify(status)) : noTurn()))
  on('session.root', () => ({ value: 'C:/w' }))
  on('fs.list', () => ({ value: ['MEMORY.md', 'a.md', 'b.md', 'notes.txt'].map(name => ({ name, kind: 'file', size: 1, mtimeMs: 0, isLink: false })) }))
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(argvs.find(a => a.includes('status'))!.slice(4)).toEqual(['--follow-job', 'status', '--cwd=C:/w']) // the root, the same folder that recall scopes by
  expect(text).toContain(T.projectLine('C:/w', 5))
  expect(text).not.toContain(T.projectEmpty)
  expect(text).toContain('2.1.295')
  expect(text).toContain('3400')
  expect(text).toContain(T.healthMemory(dir, 2))
  expect(text).toContain(T.vectorsLine('embeddinggemma', 3000, 3400, '2026-10-18T09:00:00Z'))
  expect(text).toMatch(/& "python" ".*cg\.py" --lang en embed --model embeddinggemma --max-seconds 100000/) // 400 records have no vectors: how to finish them, in the mod's language
})

test('/al-health: a project that matches no conversation is said so', async ($, on) => {
  const status = { db: 'C:/x/mem.db', convs: 12, rows: 3400, last_update: null, size_mb: 1.5, project: { key: 'c:/w', convs: 0 } }
  wire(on, [], () => ({ value: { context: { window: 1_000_000 }, rateLimits: [] } }), (_, e) => (e.argv.includes('status') ? ran(JSON.stringify(status)) : noTurn()))
  on('session.root', () => ({ value: 'C:/w' }))
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain(T.projectLine('C:/w', 0))
  expect(text).toContain(T.projectEmpty)
})

// The engine beneath a launch: the prompt box (`refuse` makes a fill fail), /clear, and the first message. `gate` holds the submit until released.
const box = (on: any, draft: string, log: string[], gate: Promise<unknown> = Promise.resolve()) => {
  const state = { text: draft, refuse: undefined as string | undefined, broken: false, drop: undefined as string | undefined, nextId: undefined as string | undefined, clearFail: false, contexts: [] as string[][], asUser: [] as unknown[] }
  on('prompt.read', () => (state.broken ? { deny: 'boom' } : { value: { text: state.text, cursor: 0 } }))
  on('prompt.fill', (_: unknown, e: { text: string }) => (state.refuse ? { isFilled: false, refusal: state.refuse } : ((state.text = e.text), { isFilled: true })))
  on('prompt.submit', async (_: unknown, e: { text: string; origin?: { asUser?: boolean }; context?: readonly string[] }) => (log.push(`submit ${e.text}`), state.contexts.push([...(e.context ?? [])]), state.asUser.push(e.origin?.asUser), await gate, state.drop === undefined ? { text: e.text } : { drop: state.drop }))
  on('command.run', (_: unknown, e: { command: string; args: string }) => (log.push(`/${e.command} ${e.args}`.trim()), e.command === 'clear' && state.clearFail ? (() => { throw new Error('no clear') })() : (e.command === 'clear' && state.nextId && (ids.now = state.nextId), e.command === 'model' && chat.switches && (chat.model = `claude-${e.args}-5-5`), { text: '' })))
  return state
}
const withMemory = { value: { ...usage, context: { ...usage.context, breakdown: { memoryFiles: [{ path: 'C:/mem/memory/MEMORY.md', type: 'AutoMem', tokens: 1 }] } } } }
const handoffOk = (_: unknown, e: { argv: string[] }) => (e.argv.includes('handoff') ? ran(JSON.stringify({ text: '[al-handoff]x[/al-handoff]', path: 'C:/h/id.md' })) : noTurn())
const mountBand = async ($: any) => {
  await $.command.run(typedCmd('al-band'))
  return $.ui.mount({ plugin: 'alethite', surface: 'terminal', component: 'AbovePrompt', props } as never)
}

type Drawn = { type: string; props?: Record<string, unknown>; children: Drawn[] }

const texts = async (ui: any) => (await ui.findAll({ type: 'Text' })).map((t: { text: string }) => t.text).filter((t: string) => t !== 'no band') // the stand-in for another mod's band is not ours
const UI = { plugin: 'alethite', surface: 'terminal', component: 'AbovePrompt', props } as never

test('the band is always one row: the title first, no frame', async ($, on) => {
  wire(on, [], () => ({ value: usage }))
  const ui = await mountBand($)
  const band = (await ui.drawn()) as unknown as Drawn
  expect(band.children[1]!.props?.borderStyle).toBeUndefined()
  expect(await buttons(ui)).toEqual(['launch', 'details'])
  expect((await texts(ui))[0]).toBe(SHIELD)
})


test('a stale chat paints the size and the price as a warning, the price at the cold rate', async ($, on) => {
  const at = new Date(10_000_000_000 - 2 * 3_600_000).toISOString()
  wire(on, [], () => ({ value: usage }), () => ran(JSON.stringify({ tokens: 300_000, at, model: 'claude-opus-5-5' })))
  await $.command.run(typedCmd('al-band'))
  const ui = await $.ui.mount({ ...(UI as object), props: { ...props, bodyColumns: 140 } } as never)
  const all = await ui.findAll({ type: 'Text' })
  const warned = all.filter((t: { props: { color?: string } }) => t.props.color === 'warning').map((t: { text: string }) => t.text)
  expect(warned).toHaveLength(2)
  expect(warned.some((t: string) => t.includes(T.sendHere(`$${price('claude-opus-5-5', 512_000, true).toFixed(2)}`)))).toBe(true)
})

test('terminal Details (A): the dim title and the buttons, a thin line, equal columns, no frame; remembered, the next press brings the row back', async ($, on) => {
  const store = new Map<string, unknown>()
  wire(on, [], () => ({ value: usage }), undefined, store)
  const ui = await mountBand($)
  await ui.press({ key: 'details' })
  const [head, body] = ((await ui.drawn()) as unknown as Drawn).children[1]!.children // the engine wraps the part of the mod: [part: [its children, the engine's slot for what is beneath]]
  const [line, cols] = body!.children
  expect(head!.children[0]).toMatchObject({ type: 'Text', props: { dimColor: true }, children: [SHIELD] })
  expect(await buttons(ui)).toEqual(['launch', 'details'])
  expect(line).toMatchObject({ type: 'Text', props: { dimColor: true }, children: ['─'.repeat(80)] })
  expect(cols!.children.map(c => c.props?.width)).toEqual(['25%', '25%', '25%', '25%']) // with the limits
  expect(cols!.children[0]!.children[0]).toMatchObject({ type: 'Text', children: [T.colTerm.chat] })
  expect((await ui.findAll({ type: 'Box' })).filter((b: { props: { borderStyle?: string } }) => b.props.borderStyle)).toEqual([])
  expect(await ui.findAll({ type: 'Svg' })).toHaveLength(0)
  expect(store.get('details')).toBe(true)
  await ui.press({ key: 'details' })
  expect(store.get('details')).toBe(false)
  expect(await texts(ui)).not.toContain(T.colTerm.chat)
})

test('Details stays open after a restart of the mod', async ($, on) => {
  mock.env(on, {})
  on('tool.register', () => ({ value: { tool: 'x' } }))
  on('command.register', () => ({ value: { command: 'x' } }))
  on('session.root', () => ({ value: 'C:/w' }))
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  wire(on, [], () => ({ value: usage }), undefined, new Map<string, unknown>([['details', true]]))
  await ($ as any).session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  const ui = await $.ui.mount(UI)
  expect(await texts(ui)).toContain(T.colTerm.chat)
})

test('desktop Details (C): the header row, then the card as one Svg whose alt has the numbers; the terminal has neither', async ($, on) => {
  wire(on, [], () => ({ value: { ...usage, cost: { usd: 3.2 } } }))
  const term = await mountBand($)
  expect(await term.findAll({ type: 'Svg' })).toHaveLength(0)
  const ui = await $.ui.mount({ plugin: 'alethite', surface: 'desktop', component: 'AbovePrompt', props } as never)
  await ui.press({ key: 'details' })
  const svgs = await ui.findAll({ type: 'Svg' })
  expect(svgs).toHaveLength(2) // the crystal, the card
  const card = svgs[1]!.props as { source: string; alt: string }
  expect(card.source.match(/class="tile"/g)).toHaveLength(4)
  for (const text of [T.col.chat, T.spent('$3.20'), '512k', T.col.lessons, T.lessonsAll(0, 0), T.col.base]) expect(card.alt).toContain(text)
  expect(await texts(ui)).toEqual([T.newWorker, T.compact]) // the rest is in the card; the title is the crystal
  expect(svgs[0]!.props).toMatchObject({ source: CRYSTAL_SVG, alt: 'Alethite', width: 16 })
  expect(await buttons(ui)).toEqual(['launch', 'details'])
})

test('/al-band off hides the band in this chat, /al-band brings it back', async ($, on) => {
  wire(on, [], () => ({ value: usage }))
  const ui = await mountBand($)
  await ($ as any).command.run({ command: 'al-band', args: 'off' })
  expect(await buttons(ui)).toEqual([])
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(await buttons(ui)).toEqual(['launch', 'details'])
})

test("another mod's band is not covered: it stays, and ours goes last, right above the prompt", async ($, on) => {
  wire(on, [], () => ({ value: usage })) // what is drawn beneath the plugin under test: the text 'no band', standing for another mod's band
  const band = (await (await mountBand($)).drawn()) as unknown as Drawn
  expect(band.children).toHaveLength(2)
  expect(band.children[0]).toMatchObject({ type: 'Text', children: ['no band'] })
  expect(JSON.stringify(band.children[1])).toContain(SHIELD) // the second child is the part of Alethite
})

test('terminal: the collapsed row and the armed frame show the shield and no Svg', async ($, on) => {
  wire(on, [], () => ({ value: usage }))
  const ui = await mountBand($)
  expect(await texts(ui)).toContain(SHIELD)
  expect(await ui.findAll({ type: 'Svg' })).toHaveLength(0)
  await ui.press({ key: 'launch' })
  expect(await texts(ui)).toContain(SHIELD)
  expect(await ui.findAll({ type: 'Svg' })).toHaveLength(0)
})

test('new worker: the first press arms the band: two ways to go, cancel and the @files hint; cancel disarms', async ($, on) => {
  wire(on, [], () => ({ value: usage }))
  const ui = await mountBand($)

  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'cancel'])
  expect(await ui.findAll({ type: 'Button', text: T.sendNow })).toHaveLength(1)
  expect(await ui.findAll({ type: 'Button', text: T.pickInMenu })).toHaveLength(1)
  expect(await ui.findAll({ type: 'Text', text: T.atFilesHint })).toHaveLength(1)
  expect(await ui.findAll({ type: 'Text', text: T.willClear })).toHaveLength(1)

  await ui.press({ key: 'cancel' })
  expect(await buttons(ui)).toEqual(['launch', 'details'])
})

test('new worker, send at once: /clear, then handoff + draft as the first message on the same model, draft taken out of the box, band idle', async ($, on) => {
  const log: string[] = []
  const argvs: string[][] = []
  wire(on, [], () => withMemory, (_, e) => (e.argv.includes('handoff') && argvs.push(e.argv), handoffOk(_, e)))
  const state = box(on, 'продолжаем', log)
  const ui = await mountBand($)

  await ui.press({ key: 'launch' })
  await ui.press({ key: 'send' })

  expect(log).toEqual(['/clear', 'submit [al-handoff]x[/al-handoff]\n\nпродолжаем']) // no /model
  expect(state.text).toBe('')
  const a = argvs[0]!
  expect(a.slice(a.indexOf('handoff'))).toEqual(['handoff', '--session', 'id', '--today', expect.stringMatching(/^\d{4}-\d\d-\d\d$/), '--memory-dir', 'C:/mem/memory', '--compress', 'ultra'])
  expect(await buttons(ui)).toEqual(['launch', 'details']) // not armed, not busy
  expect(await ui.findAll({ type: 'Button', text: T.busy })).toEqual([])
})

test('new worker, pick the model myself: /clear, handoff + draft left in the box, no submit, never a /model, one toast says what to do', async ($, on) => {
  const toasts: string[] = []
  const log: string[] = []
  on('ui.toast', (_: unknown, e: { text: string }) => (toasts.push(e.text), { value: undefined }))
  wire(on, [], () => ({ value: usage }), handoffOk)
  const state = box(on, 'продолжаем', log)
  const ui = await mountBand($)

  await ui.press({ key: 'launch' })
  await ui.press({ key: 'pick' })

  expect(log).toEqual(['/clear']) // no submit, no /model
  expect(state.text).toBe('[al-handoff]x[/al-handoff]\n\nпродолжаем')
  expect(toasts).toEqual([T.toast(T.pickThenEnter)])
  expect(await buttons(ui)).toEqual(['launch', 'details']) // not armed, not busy
  expect(await ui.findAll({ type: 'Button', text: T.busy })).toEqual([])
})

test('new worker: busy for the whole launch, the arm button is ignored meanwhile', async ($, on) => {
  const log: string[] = []
  let release = () => {}
  wire(on, [], () => ({ value: usage }), handoffOk)
  box(on, 'x', log, new Promise<void>(r => (release = r)))
  const ui = await mountBand($)

  await ui.press({ key: 'launch' })
  const pressed = ui.press({ key: 'send' })
  const again = ui.press({ key: 'send' }).catch(() => undefined) // a double click: either the button is gone or the launch refuses it
  await until(() => log.some(l => l.startsWith('submit')))
  expect(await ui.findAll({ type: 'Button', text: T.busy })).toHaveLength(1)
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['launch', 'details']) // the picker did not open

  release()
  await Promise.all([pressed, again])
  expect(log.filter(l => l === '/clear')).toHaveLength(1)
  expect(await ui.findAll({ type: 'Button', text: T.busy })).toEqual([])
})

test('new worker: a failed handoff leaves the chat alone, tells why and is kept for /al-health', async ($, on) => {
  const toasts: string[] = []
  const log: string[] = []
  const store = new Map<string, unknown>()
  on('ui.toast', (_: unknown, e: { text: string }) => (toasts.push(e.text), { value: undefined }))
  on('session.root', () => ({ value: 'C:/w' }))
  wire(on, [], () => ({ value: usage }), (_, e) => (e.argv.includes('handoff') ? { value: { exitCode: 1, stdout: '{"error":"no transcript"}', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } } : noTurn()), store)
  box(on, 'x', log)
  const ui = await mountBand($)

  await ui.press({ key: 'launch' })
  await ui.press({ key: 'pick' })

  expect(log).toEqual([])
  expect(toasts).toEqual([T.toast(T.handoffFailed('no transcript'))])
  expect(store.get('lastError')).toMatchObject({ where: 'launch', msg: T.handoffFailed('no transcript') })
  expect(await buttons(ui)).toEqual(['launch', 'details'])
  expect(await ui.findAll({ type: 'Button', text: T.newWorker })).toHaveLength(1) // busy ended
})

test('new worker, pick the model myself: the box refuses the text: readable reason and the saved path, not a raw code', async ($, on) => {
  const toasts: string[] = []
  on('ui.toast', (_: unknown, e: { text: string }) => (toasts.push(e.text), { value: undefined }))
  wire(on, [], () => ({ value: usage }), handoffOk)
  box(on, 'x', []).refuse = 'dialog' // the engine strips a code a hook writes itself, so the closure sees the code-less refusal here
  const ui = await mountBand($)

  await ui.press({ key: 'launch' })
  await ui.press({ key: 'pick' })

  expect(toasts).toEqual([T.toast(T.fillFailed(T.notSent, T.fillRefused.other, 'C:/h/id.md'))])
  expect(await buttons(ui)).toEqual(['launch', 'details'])
})

// ---- long memory ----
const hit = { conv: 'S', parent: '', ts: '2026-10-10T08:00:00Z', kind: 'owner', pos: 42, snippet: '«кэш» истёк' }
const hitLine = `[2026-10-10 owner conv=S pos=42] «кэш» истёк\n${T.oldYes}`
const bad = { path: 'C:/p/a.jsonl', error: 'PermissionError: x' }
const found = (extra: object = {}) => ran(JSON.stringify({ hits: [hit], errors: [], vector: 'ok', ...extra }))
const failed = (error: string) => ({ value: { exitCode: 1, stdout: JSON.stringify({ error }), stderr: '', isStdoutTruncated: false, isStderrTruncated: false } })

const atRoot = { now: 'C:/w' } // $.session.root() of `started`
// A session that has started: cg.py answers `answer(argv)` and every run is recorded in `runs`; the tools and the index timer exist.
const started = async ($: any, on: any, answer: (a: string[]) => unknown, statuses: (string | undefined)[] = [], answerUsage: () => unknown = () => ({ value: usage }), env: Record<string, string> = {}, lastTurn: () => unknown = noTurn, store = new Map<string, unknown>(), cwd = 'C:/w/plugin/scripts') => {
  mock.env(on, env) // no USERPROFILE: no settings file
  const m = { runs: [] as { argv: string[]; timeoutMs?: number; stdin?: string }[], langs: [] as string[][], toasts: [] as string[], specs: [] as any[], store, clock: undefined as any }
  on('ui.toast', (_: unknown, e: { text: string }) => (m.toasts.push(e.text), { value: undefined }))
  on('tool.register', (_: unknown, e: unknown) => (m.specs.push(e), { value: { tool: 'x' } }))
  on('command.register', () => ({ value: { command: 'x' } }))
  on('session.root', () => ({ value: atRoot.now }))
  on('session.cwd', () => ({ value: cwd })) // by default after a shell `cd` to C:/w/plugin/scripts: must not reach the search
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  // argv: python, cg.py, --lang, <language>, then the command
  m.clock = wire(on, statuses, answerUsage, (_, e: any) => (m.runs.push({ argv: e.argv.slice(4), timeoutMs: e.init?.timeoutMs, ...(e.init?.stdin !== undefined && { stdin: e.init.stdin as string }) }), m.langs.push(e.argv.slice(2, 4)), e.argv.includes('last-turn') ? lastTurn() : answer(verb(e.argv.slice(4)))), m.store)
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  return m
}
const recall = ($: any, input: object = { query: 'кэш' }) => $.tool.call({ tool: 'mcp__alethite__recall', ...input })
// the call without the mod's own flag, which goes before the command name (see --follow-job below)
const verb = (a: string[]) => (a[0] === '--follow-job' ? a.slice(1) : a)
const ofCg = <R extends { argv: string[] }>(m: { runs: R[] }, cmd: string) => m.runs.filter(r => verb(r.argv)[0] === cmd)

test('memory tools: all in the prompt, not behind ToolSearch', async ($, on) => {
  const m = await started($, on, () => ran('{}'))
  expect(m.specs.map(s => [s.name, s.isDeferred, s.description])).toEqual([
    ['recall', false, T.recallDescription],
    ['recall_more', false, T.recallMoreDescription],
    ['lesson_save', false, T.lessonSaveDescription],
    ['background_run', false, T.bgDescription],
    ['worker_later', false, T.laterDescription],
    ['background_queue', false, T.bgQueueDescription],
    ['cheap_agent', false, T.cheapAgentDescription],
    ['sandbox', true, T.sandboxDescription],
  ])
  expect(m.specs.map(s => [s.name, s.isReadOnly, s.isDestructive, s.runsCode])).toEqual([['recall', true, undefined, undefined], ['recall_more', true, undefined, undefined], ['lesson_save', undefined, undefined, undefined], ['background_run', undefined, undefined, true], ['worker_later', undefined, undefined, undefined], ['background_queue', undefined, undefined, undefined], ['cheap_agent', undefined, undefined, true], ['sandbox', undefined, undefined, true]])
  // stage 4: how to search for an error is told by the parameters, the description stays short
  expect(m.specs[0].inputSchema.properties.query.description).toBe(T.recallQuery)
  expect(m.specs[0].inputSchema.properties.also).toEqual({ type: 'array', items: { type: 'string' }, maxItems: 3, description: T.recallAlso })
})

test('recall: project by default, scope=all and the limit when asked; the model reads the hits', async ($, on) => {
  const m = await started($, on, () => found())
  expect(await recall($)).toEqual({ result: hitLine })
  await recall($, { query: 'q', scope: 'all', limit: 3 })
  const model = ['--model', 'embeddinggemma', '--compress', 'ultra']
  expect(ofCg(m, 'recall').map(r => r.argv)).toEqual([['recall', '--query=кэш', '--cwd', 'C:/w', '--limit', '8', ...model], ['recall', '--query=q', '--all', '--limit', '3', ...model]])
  expect(m.toasts).toEqual([])
})

test('recall: nothing found says what to try', async ($, on) => {
  await started($, on, () => ran('{"hits":[],"errors":[],"vector":"ok"}'))
  expect(await recall($)).toEqual({ result: T.noHits('кэш', 'project') })
})

test('recall: cg.py fails: the model reads an error, the owner a toast, /al-health the cause', async ($, on) => {
  const m = await started($, on, () => failed('OperationalError: x'))
  expect(await recall($)).toEqual({ deny: T.recallFailed('OperationalError: x') })
  expect(m.toasts).toEqual([T.toast(T.failed('recall', 'OperationalError: x'))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'recall', msg: 'OperationalError: x' })
})

test('recall: no query means no search', async ($, on) => {
  const m = await started($, on, () => ran('{}'))
  expect(await recall($, {})).toEqual({ deny: T.recallFailed(T.noQuery) })
  expect(ofCg(m, 'recall')).toEqual([])
})

test('recall: unreadable transcripts reach the owner, the hits still reach the model', async ($, on) => {
  const m = await started($, on, () => found({ errors: [bad, bad] }))
  expect(await recall($)).toEqual({ result: hitLine })
  expect(await recall($)).toEqual({ result: hitLine })
  expect(m.toasts).toEqual([T.toast(T.indexErrors(2))]) // once per load, not on every search
  expect(m.store.get('lastError')).toMatchObject({ where: 'recall', msg: T.indexErrorFirst(2, bad.path, bad.error) })
})

test('recall: no vector search: the model reads why, the owner gets one toast per load, /al-health keeps the cause', async ($, on) => {
  const why = 'Ollama не отвечает: тест'
  const m = await started($, on, () => found({ vector: why }))
  const told = { result: [hitLine, T.vectorOff(why)].join('\n') }
  expect(await recall($)).toEqual(told)
  expect(await recall($)).toEqual(told)
  expect(m.toasts).toEqual([T.toast(T.vectorOff(why))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'recall', msg: T.vectorOff(why) })
})

test('recall: two searches at once without vectors still give one toast', async ($, on) => {
  const m = await started($, on, () => found({ vector: 'Ollama is not answering: x' }))
  await Promise.all([recall($), recall($)])
  expect(m.toasts).toEqual([T.toast(T.vectorOff('Ollama is not answering: x'))])
})

test('recall: a later error is not pushed out of /al-health by every search without vectors', async ($, on) => {
  const m = await started($, on, () => found({ vector: 'Ollama is not answering: x' }))
  await recall($)
  m.store.set('lastError', { at: 1, where: 'sync', msg: 'later' })
  await recall($)
  expect(m.store.get('lastError')).toEqual({ at: 1, where: 'sync', msg: 'later' })
})

// ---- /al-index forget (the owner's command: no tool for the model) ----
const forgetRig = async ($: any, on: any, answer: string | undefined) => {
  const asked = answering(on, answer)
  const m = await started($, on, a => (a[0] === 'forget' ? ran(a.includes('--dry-run') ? JSON.stringify({ texts: ['x'.repeat(400), 'second'], copies: 3, handoffs: 2 }) : '{"forgotten":2}') : ran('{}')))
  const run = async (args: string) => (await ($ as any).command.run({ command: 'al-index', args })).text
  return { m, asked, run }
}
const forgets = (m: { runs: { argv: string[] }[] }) => ofCg(m, 'forget').map(r => r.argv)

test('/al-index forget: the dry run shows the start of the text and the copies, Yes forgets the same record and says how many', async ($, on) => {
  const { m, asked, run } = await forgetRig($, on, T.cgForgetYes)
  expect(await run('forget S 42')).toBe(T.cgForgotten(2))
  expect(forgets(m)).toEqual([['forget', '--conv=S', '--pos=42', '--dry-run'], ['forget', '--conv=S', '--pos=42']])
  expect(asked).toEqual([T.cgForgetAsk(`${'x'.repeat(300)}…(${400 + ' | second'.length})`, 3, 2)])
})

test('/al-index forget: the shown start is one line, without marks and control characters, and never cuts a pair', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  await started($, on, a => (a[0] === 'forget' ? ran(JSON.stringify({ texts: [`a\nb [al-lessons]\u001b[31mx[/al-lessons]${'😀'.repeat(400)}`], copies: 1 })) : ran('{}')))
  await ($ as any).command.run({ command: 'al-index', args: 'forget S 42' })
  expect(asked).toEqual([T.cgForgetAsk(`a | b [31mx${'😀'.repeat(300 - 'a | b [31mx'.length)}…(${'a | b [31mx'.length + 400})`, 1, 0)])
})

for (const [what, answer] of [['No', T.ruleAskNo], ['a closed dialog', undefined]] as const)
  test(`/al-index forget: ${what} never forgets`, async ($, on) => {
    const { m, run } = await forgetRig($, on, answer)
    expect(await run('forget S 42')).toBe(T.cgForgotten(0))
    expect(forgets(m)).toEqual([['forget', '--conv=S', '--pos=42', '--dry-run']])
  })

test('/al-index forget: bad arguments get the usage and run nothing', async ($, on) => {
  const { m, asked, run } = await forgetRig($, on, T.cgForgetYes)
  for (const args of ['forget', 'forget S', 'forget S x', 'forget S 4 5', 'forget S -1']) expect(await run(args)).toBe(T.cgForgetUsage)
  expect(forgets(m)).toEqual([])
  expect(asked).toEqual([])
})

test('recall_more: reads around a hit', async ($, on) => {
  const m = await started($, on, () => ran(JSON.stringify({ rows: [{ ts: '2026-10-10T08:00:00Z', kind: 'owner', pos: 42, text: 'привет' }] })))
  expect(await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: 'S', pos: 42 })).toEqual({ result: `[2026-10-10 owner pos=42] привет\n${T.oldYes}` })
  expect(ofCg(m, 'expand')[0]!.argv).toEqual(['expand', '--conv=S', '--pos=42', '--cwd', 'C:/w', '--compress', 'ultra'])
})

test('recall_more: scope=all reads in every project, anything else in this one', async ($, on) => {
  const m = await started($, on, () => ran('{"rows":[]}'))
  await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: 'S', pos: 1, scope: 'all' })
  await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: 'S', pos: 1, scope: 'project' })
  expect(ofCg(m, 'expand').map(r => r.argv)).toEqual([
    ['expand', '--conv=S', '--pos=1', '--all', '--compress', 'ultra'],
    ['expand', '--conv=S', '--pos=1', '--cwd', 'C:/w', '--compress', 'ultra'],
  ])
  expect(m.specs.find(s => s.name === 'recall_more').inputSchema.properties.scope).toEqual({ type: 'string', enum: ['project', 'all'] })
})

test('recall_more: a failure is an error for the model and a toast for the owner', async ($, on) => {
  const m = await started($, on, () => failed('boom'))
  expect(await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: 'S', pos: 42 })).toEqual({ deny: T.recallFailed('boom') })
  expect(m.toasts).toEqual([T.toast(T.failed('recall_more', 'boom'))])
})

const indexed = (errors: unknown[] = []) => ran(JSON.stringify({ files: 1, rows: 5, convs: 1, seconds: 0.5, errors }))
const embedded = (errors: unknown[] = []) => ran(JSON.stringify({ done: 5, pending: 0, seconds: 1.5, model: 'embeddinggemma', errors }))

test('index: 3 s after session.start, in the background, with errors on the status line', async ($, on) => {
  const statuses: (string | undefined)[] = []
  const m = await started($, on, a => (a[0] === 'embed' ? embedded() : indexed([bad])), statuses)
  expect(ofCg(m, 'index')).toEqual([]) // session.start did not wait for it, nor run it
  await m.clock.advance(3_000)
  expect(ofCg(m, 'index')).toEqual([{ argv: ['--follow-job', 'index'], timeoutMs: 600_000 }])
  expect(statuses).toContain(T.indexErrors(1))
  expect(m.toasts).toEqual([])
  expect(m.store.get('lastError')).toMatchObject({ where: 'index' })
})

test('index: a failed background run goes to the status line, /al-health and one toast', async ($, on) => {
  const statuses: (string | undefined)[] = []
  const m = await started($, on, () => failed('database is locked'), statuses)
  await m.clock.advance(3_000)
  expect(statuses).toContain(T.statusError('database is locked'))
  expect(m.toasts).toEqual([T.toast(T.catchUpFailed('index'))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'index', msg: 'database is locked' })
  expect(ofCg(m, 'embed')).toEqual([]) // the same database would fail the same way, and the first cause must stay in /al-health
})

test('embed: right after the index in the same timer, 120 s of work at most, and the setting names the model', { options: { embedModel: 'bge-m3' } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'embed' ? embedded() : a[0] === 'recall' ? found() : indexed()))
  await m.clock.advance(3_000)
  expect(m.runs.filter(r => verb(r.argv)[0] === 'index' || r.argv[0] === 'embed')).toEqual([
    { argv: ['--follow-job', 'index'], timeoutMs: 600_000 },
    { argv: ['embed', '--model', 'bge-m3', '--max-seconds', '120'], timeoutMs: 180_000 },
  ])
  await recall($)
  expect(ofCg(m, 'recall')[0]!.argv.slice(-4, -2)).toEqual(['--model', 'bge-m3'])
  expect(m.toasts).toEqual([])
})

// the embed run answers `answer`; the owner must see `msg` on the status line and in /al-health, and hear of it in one toast
const embedGoesWrong = async ($: any, on: any, answer: unknown, msg: string) => {
  const statuses: (string | undefined)[] = []
  const m = await started($, on, a => (a[0] === 'embed' ? answer : indexed()), statuses)
  await m.clock.advance(3_000)
  expect(statuses).toContain(T.statusError(msg))
  expect(m.store.get('lastError')).toMatchObject({ where: 'embed', msg })
  expect(m.toasts).toEqual([T.toast(T.catchUpFailed('embed'))])
}

test('embed: a failed run reaches the status line, /al-health and a toast', ($, on) => embedGoesWrong($, on, failed('Ollama не отвечает: x'), 'Ollama не отвечает: x'))
test('embed: errors in a finished run do too', ($, on) => embedGoesWrong($, on, embedded([{ error: 'RuntimeError: модель m не найдена' }]), 'RuntimeError: модель m не найдена'))

test('catch-up: the toast comes once per load of the mod, every failure is kept for /al-health', async ($, on) => {
  const m = await started($, on, a => (a[0] === 'embed' ? failed('Ollama не отвечает: x') : indexed()))
  await m.clock.advance(3_000)
  expect(m.toasts).toEqual([T.toast(T.catchUpFailed('embed'))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'embed', msg: 'Ollama не отвечает: x' })
  m.store.delete('lastError')
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false }) // a second catch-up in the same load
  await m.clock.advance(3_000)
  expect(m.toasts).toEqual([T.toast(T.catchUpFailed('embed'))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'embed', msg: 'Ollama не отвечает: x' })
})

test('a second session.start in the same load does not double the timers\' work', SLOW, async ($, on) => {
  const m = await started($, on, () => indexed())
  await m.clock.advance(3_000)
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  await m.clock.advance(3_000) // the second start's catch-up
  const before = ofCg(m, 'savings').length
  await m.clock.advance(610_000) // one 10-minute tick of each start: the older one does nothing
  await settle()
  expect(ofCg(m, 'savings').length - before).toBe(1)
})

test('toasts start with the mod name, once; status lines do not (the engine adds the name)', async ($, on) => {
  const statuses: (string | undefined)[] = []
  const m = await started($, on, a => (a[0] === 'embed' ? failed('Ollama не отвечает: x') : a[0] === 'recall' ? found({ errors: [bad], vector: 'нет' }) : a[0] === 'expand' ? failed('boom') : indexed([bad])), statuses)
  await m.clock.advance(3_000) // refresh, unreadable transcripts and a failed embed on the status line; the failed catch-up in a toast
  await recall($) // unreadable transcripts and no vector search: two toasts
  await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: 'S', pos: 1 }) // a failure: a toast
  expect(statuses).toHaveLength(3)
  expect(m.toasts).toHaveLength(4)
  for (const t of statuses) expect(t).not.toContain('Alethite')
  for (const t of m.toasts) expect(t).toMatch(/^Alethite: (?!.*Alethite)/s)
})

test('exactly twelve commands are registered, all al-*, none cg-*', async ($, on) => {
  const names: string[] = []
  on('command.register', (_: unknown, e: { name: string }) => (names.push(e.name), { value: { command: e.name } }))
  on('tool.register', () => ({ value: { tool: 'x' } }))
  mock.env(on, {})
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  wire(on, [], () => ({ value: usage }))
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  expect(names).toEqual(['al-band', 'al-health', 'al-index', 'al-stats', 'al-sync', 'al-lessons', 'al-job', 'al-encrypt', 'al-index-dir', 'al-cleanup', 'al-bg', 'al-agents'])
  expect(names.filter(n => n.startsWith('cg-'))).toEqual([])
})

test('--follow-job goes before the command name in the index run of a session start and in the status of /al-health, and in no other call', async ($, on) => {
  const m = await started($, on, a => (a[0] === 'embed' ? embedded() : a[0] === 'status' ? ran('{"db":"d","convs":0,"rows":0,"size_mb":0}') : a[0] === 'recall' ? found() : indexed()))
  await m.clock.advance(3_000)
  await ($ as any).command.run({ command: 'al-health', args: '' })
  await ($ as any).command.run({ command: 'al-index', args: '' })
  await recall($)
  expect(m.runs.filter(r => r.argv.includes('--follow-job')).map(r => r.argv)).toEqual([['--follow-job', 'index'], ['--follow-job', 'status', '--cwd=C:/w']])
  expect(ofCg(m, 'index').map(r => r.argv)).toEqual([['--follow-job', 'index'], ['index']]) // the owner's /al-index is a plain run
})

// item 2: the engine refuses a tool schema
test('session.start: a refused registration leaves the status line, the timers and the other registrations alone', async ($, on) => {
  const statuses: (string | undefined)[] = []
  const store = new Map<string, unknown>()
  const names = { commands: [] as string[], tools: [] as string[] }
  on('command.register', (_: unknown, e: { name: string }) => (names.commands.push(e.name), { value: { command: e.name } }))
  on('tool.register', (_: unknown, e: { name: string }) => (names.tools.push(e.name), { deny: 'schema refused' }))
  mock.env(on, {})
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  const clock = wire(on, statuses, () => ({ value: usage }), (_, e) => (e.argv.includes('index') ? indexed() : e.argv.includes('embed') ? embedded() : noTurn()), store)
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  expect(statuses[0]).toMatch(/^ctx /) // the first refresh ran
  expect(statuses.at(-1)!.startsWith(T.statusError(''))).toBe(true) // ...and the refusal is the last word
  expect(statuses.at(-1)).toContain('schema refused')
  expect(store.get('lastError')).toMatchObject({ where: 'register', msg: expect.stringContaining('schema refused') })
  expect(names).toEqual({ commands: ['al-band', 'al-health', 'al-index', 'al-stats', 'al-sync', 'al-lessons', 'al-job', 'al-encrypt', 'al-index-dir', 'al-cleanup', 'al-bg', 'al-agents'], tools: ['recall', 'recall_more', 'lesson_save', 'background_run', 'worker_later', 'background_queue', 'cheap_agent', 'sandbox'] }) // every tool was tried, the commands went through
  await clock.advance(30_000) // the timers run
  expect(statuses.at(-1)).toMatch(/^ctx /)
})

test('/al-index: updates, "rebuild" re-reads everything, the answer has the figures', async ($, on) => {
  const stats = { files: 3, rows: 120, convs: 7, seconds: 1.234, errors: [] }
  const m = await started($, on, () => ran(JSON.stringify(stats)))
  expect((await ($ as any).command.run({ command: 'al-index', args: '' })).text).toBe(T.cgIndexDone(stats))
  await ($ as any).command.run(typedCmd('al-index', 'rebuild'))
  expect(ofCg(m, 'index').map(r => r.argv)).toEqual([['index'], ['index', '--rebuild']])
})

test('/al-index: unreadable transcripts and failures are shown in a toast', async ($, on) => {
  let answer: unknown = ran(JSON.stringify({ files: 0, rows: 0, convs: 0, seconds: 0, errors: [bad] }))
  const m = await started($, on, () => answer)
  await ($ as any).command.run({ command: 'al-index', args: '' })
  expect(m.toasts).toEqual([T.toast(T.indexErrors(1))])
  answer = failed('no such table')
  expect((await ($ as any).command.run({ command: 'al-index', args: '' })).text).toBe(T.cmdFailed('al-index', 'no such table'))
  expect(m.toasts[1]).toBe(T.toast(T.failed('al-index', 'no such table')))
})

// ---- short memory ----
const facts = { model: 'claude-opus-5-5', promptModel: 'claude-opus-5-5', surfaces: [], tools: [], outputStyle: null, traits: [] }

test('prompt: the memory rule is the last section, on the session side, the same text every time', async ($, on) => {
  const engine = [{ id: 'intro', text: 'a', scope: 'shared' as const }, { id: 'env', text: 'b', scope: 'session' as const }]
  on('prompt.compose', () => ({ sections: engine }))
  const first = (await ($ as any).prompt.compose(facts)).sections
  expect(first).toEqual([...engine, { id: 'alethite:lean-agents', text: T.leanRule, scope: 'session' }, { id: 'alethite:memory-rule', text: T.memoryRule, scope: 'session' }])
  expect((await ($ as any).prompt.compose(facts)).sections).toEqual(first)
})

const fact = 'C:\\Users\\A\\.claude\\projects\\X\\memory\\feedback_cache.md'
const done = { result: { type: 'create' } }

// The engine beneath a write: `rig.answer` is what the tool answers, `rig.toasts` what the owner saw; `write` is one Write (or Edit) call.
const rig = ($: any, on: any) => {
  const r = { answer: done as unknown, toasts: [] as string[], toastDeny: undefined as string | undefined, write: (file_path: string, tool = 'Write') => $.tool.call({ tool, file_path, content: 'x' }) }
  on('ui.toast', (_: unknown, e: { text: string }) => (r.toasts.push(e.text), r.toastDeny ? { deny: r.toastDeny } : { value: undefined }))
  on('tool.call', () => r.answer)
  return r
}

test('remembered: a fact written into the auto-memory folder is toasted by name, by Write and by Edit, the result untouched', async ($, on) => {
  const r = rig($, on)
  expect(await r.write(fact)).toEqual(done)
  await r.write(fact, 'Edit')
  expect(r.toasts).toEqual([T.toast(T.remembered('feedback_cache')), T.toast(T.remembered('feedback_cache'))])
})

test('remembered: no toast for MEMORY.md, a file elsewhere, a refused, an errored or a staged write; each result comes back as it was', async ($, on) => {
  const r = rig($, on)
  await r.write('C:/Users/A/.claude/projects/X/memory/MEMORY.md')
  await r.write('C:/_git/p/memory/a.md')
  r.answer = { deny: 'no' }
  expect(await r.write(fact)).toEqual({ deny: 'no' })
  r.answer = { isError: true, result: 'boom', text: 'boom' }
  expect(await r.write(fact)).toMatchObject({ isError: true, text: 'boom' })
  r.answer = { result: { staged: true } }
  await r.write(fact)
  expect(r.toasts).toEqual([])
})

test('remembered: a throw while judging the write does not break it; the cause goes to the status line and /al-health', async ($, on) => {
  const statuses: (string | undefined)[] = []
  const store = new Map<string, unknown>()
  const r = rig($, on)
  wire(on, statuses, () => ({ value: usage }), undefined, store)
  // a path that is no string still looks like a fact to the regex (it is coerced) and then has no .split
  expect(await r.write([fact] as unknown as string)).toEqual(done)
  expect(statuses.some(t => t?.startsWith(T.statusError('')))).toBe(true)
  expect(store.get('lastError')).toMatchObject({ where: 'remembered' })
  expect(r.toasts).toEqual([])
})

// ---- measurements ----
const NOTE = '---\nhost: PC-1\ndate: 2026-10-13\nusd_per_owner_msg: 4.5\n---\n# Замер\n\n| метрика | база | сейчас |\n|---|---|---|\n| $ на сообщение | $5.20 | $4.50 |'
const OTHER = '---\nhost: PC-2\ndate: 2026-10-01\nusd_per_owner_msg: 5.1\n---\n'
const flag = (a: string[], name: string) => a[a.indexOf(name) + 1]!

// The Obsidian server beneath the plugin: a vault in memory. `fail(tool)` says which calls break, `failure` how (a throw, or an answer with isError and the server's JSON).
const fakeVault = (on: any) => {
  const v = { files: new Map<string, string>(), calls: [] as string[], listLimit: undefined as number | undefined, fail: (_tool: string) => false, failure: 'throws' as 'throws' | 'isError', onWrite: (_path: string) => {}, onRead: undefined as undefined | (() => Promise<void>) }
  const ok = (text: string) => ({ value: { content: [{ type: 'text', text }], isError: false } })
  on('mcp.call', (_: unknown, e: { server: string; tool: string; args: { path: string; directory: string; content?: string; limit?: number } }) => {
    const { path, directory, content } = e.args
    v.calls.push(`${e.server} ${e.tool} ${path ?? directory}`)
    if (v.fail(e.tool)) return v.failure === 'throws' ? { deny: 'connection refused' } : { value: { content: [{ type: 'text', text: JSON.stringify({ error: 'vault locked', errorCode: 'vault_locked' }) }], isError: true } }
    if (e.tool === 'create_vault_file') return v.onWrite(path), v.files.set(path, content!), ok('OK')
    if (e.tool === 'list_vault_files') {
      // as the server answers: at most `limit` files (200 when not asked), and `truncated` says whether more were there
      const all = [...v.files.keys()].filter(p => p.startsWith(directory + '/'))
      const max = e.args.limit ?? 200
      v.listLimit = e.args.limit
      return ok(JSON.stringify({ files: all.slice(0, max), truncated: all.length > max, total: all.length }))
    }
    const front = v.files.get(path)!.split('---')[1] ?? ''
    const frontmatter = Object.fromEntries([...front.matchAll(/^(\w+): (.*)$/gm)].map(([, k, x]) => [k, x === 'null' ? null : isNaN(Number(x)) ? x : Number(x)]))
    const answer = ok(JSON.stringify({ path, frontmatter: Object.keys(frontmatter).length ? frontmatter : null, keys: Object.keys(frontmatter) }))
    return v.onRead ? v.onRead().then(() => answer) : answer // a read that takes time: the calls in flight can be counted
  })
  return v
}

const outboxKeys = (m: { store: Map<string, unknown> }) => [...m.store.keys()].filter(k => k.startsWith('outbox:'))
const statsRig = async ($: any, on: any, answer: (a: string[]) => unknown = () => ran(JSON.stringify({ metrics: {}, note: NOTE, errors: [] })), env: Record<string, string> = { COMPUTERNAME: 'PC-1' }, store = new Map<string, unknown>()) => {
  const vault = fakeVault(on)
  const m = await started($, on, a => (a[0] === 'stats' ? answer(a) : ran('{}')), undefined, undefined, env, undefined, store)
  const stats = (args = '') => $.command.run({ command: 'al-stats', args }) as Promise<{ text: string }>
  const today = () => flag(ofCg(m, 'stats').at(-1)!.argv, '--today')
  return { vault, m, stats, today }
}

// the start of the owner's day `back` days before `day`, as a full UTC time
const dayStart = (day: string, back: number) => {
  const [y, m, d] = day.split('-').map(Number)
  return new Date(y!, m! - 1, d! - back).toISOString().slice(0, 19)
}

test('/al-stats: cg.py gets the period, the computer, the limits and the size of the memory rule; the figures are in the reply', async ($, on) => {
  const { m, stats, today } = await statsRig($, on)
  const { text } = await stats()
  const { argv, timeoutMs } = ofCg(m, 'stats')[0]!
  expect(argv.slice(0, 1)).toEqual(['stats'])
  expect(today()).toMatch(/^\d{4}-\d\d-\d\d$/)
  expect(flag(argv, '--since')).toBe(dayStart(today(), 6)) // the default is a week: today and the six days before, from the owner's midnight
  expect(argv).not.toContain('--until')
  expect([flag(argv, '--host'), flag(argv, '--limits'), flag(argv, '--rule-chars'), timeoutMs]).toEqual(['PC-1', JSON.stringify(usage.rateLimits), String(T.memoryRule.length + T.leanRule.length), 600_000])
  expect(text).toContain('| метрика | база | сейчас |')
  expect(text).not.toContain('host: PC-1') // the frontmatter is for the vault, not for the reply
})

test('/al-stats: the weekly limit is the newest reading of all chats, not only that of this chat', async ($, on) => {
  const week = { kind: 'seven_day', percentUsed: 44, resetsAt: new Date(10_000_000_000 + 3_600_000).toISOString() }
  const { m, stats } = await statsRig($, on, undefined, undefined, new Map<string, unknown>([['limits', [week]]]))
  await stats()
  expect(JSON.parse(flag(ofCg(m, 'stats')[0]!.argv, '--limits'))).toContainEqual({ kind: 'seven_day', percentUsed: 44 })
})

test('/al-stats 30: the period is as long as asked', async ($, on) => {
  const { m, stats, today } = await statsRig($, on)
  await stats(' 30 ')
  expect(flag(ofCg(m, 'stats')[0]!.argv, '--since')).toBe(dayStart(today(), 29))
})

test('/al-stats: no sense in the days: say so, run nothing', async ($, on) => {
  const { m, stats } = await statsRig($, on)
  for (const bad of ['abc', '0', '-3', '2.5']) expect((await stats(bad)).text).toBe(T.cgStatsDays)
  expect(ofCg(m, 'stats')).toEqual([])
})

test('/al-stats: Obsidian up: the note and the summary are written, the outbox is empty', async ($, on) => {
  const { vault, m, stats, today } = await statsRig($, on)
  vault.files.set(`${T.statsFolder}/2026-10-01 PC-2.md`, OTHER)
  const { text } = await stats()
  expect(vault.files.get(notePath('PC-1', today()))).toBe(NOTE)
  const summary = vault.files.get(summaryPath())!
  expect(summary).toContain('PC-1')
  expect(summary).toContain('PC-2')
  expect(summary.split('\n').filter(l => /^\| 2026/.test(l))).toHaveLength(2) // the summary does not list itself
  expect(vault.calls[0]).toBe(`obsidian create_vault_file ${notePath('PC-1', today())}`)
  expect(outboxKeys(m)).toEqual([])
  expect(m.toasts).toEqual([])
  expect(text).toContain(T.cgStatsSent(1))
})

test('/al-stats: Obsidian down: the error is shown, the note waits in the outbox, the next run sends it', async ($, on) => {
  const { vault, m, stats, today } = await statsRig($, on)
  vault.fail = () => true
  const { text } = await stats()
  expect(m.toasts).toHaveLength(1)
  expect(m.toasts[0]).toContain(T.failed('al-stats', '').trim())
  expect(m.store.get('lastError')).toMatchObject({ where: 'al-stats' })
  expect(outboxKeys(m)).toEqual([`outbox:${notePath('PC-1', today())}`])
  expect(text).toContain(T.cgStatsQueued(1))
  expect(text).toContain('| метрика | база | сейчас |') // the figures are not lost with the vault
  expect(vault.files.size).toBe(0)

  vault.fail = () => false
  expect((await stats()).text).toContain(T.cgStatsSent(1)) // the same day: the new note replaces the queued one, not doubles it
  expect(vault.files.get(notePath('PC-1', today()))).toBe(NOTE)
  expect(outboxKeys(m)).toEqual([])
})

test("/al-stats: an answer with isError is a failure too, with the server's words", async ($, on) => {
  const { vault, m, stats } = await statsRig($, on)
  vault.fail = () => true
  vault.failure = 'isError'
  await stats()
  expect(m.toasts[0]).toContain('vault locked')
  expect(outboxKeys(m)).toHaveLength(1)
})

test('/al-stats: what waited from an earlier day goes first', async ($, on) => {
  const { vault, m, stats, today } = await statsRig($, on)
  const old = { path: notePath('PC-1', '2026-01-01'), content: 'old' }
  await m.store.set('outbox', [old])
  const duringSend: unknown[] = []
  vault.onWrite = () => duringSend.push(outboxKeys(m))
  const { text } = await stats()
  expect(duringSend[0]).toEqual([`outbox:${old.path}`, `outbox:${notePath('PC-1', today())}`]) // saved before the first send, in case the send is cut short
  expect(vault.calls.slice(0, 2)).toEqual([`obsidian create_vault_file ${old.path}`, `obsidian create_vault_file ${notePath('PC-1', today())}`])
  expect(vault.files.get(old.path)).toBe('old')
  expect(outboxKeys(m)).toEqual([])
  expect(text).toContain(T.cgStatsSent(2))
})

test('/al-stats: the vault dies after the first of two: only the rest stays queued', SLOW, async ($, on) => {
  const { vault, m, stats, today } = await statsRig($, on)
  const old = { path: notePath('PC-1', '2026-01-01'), content: 'old' }
  await m.store.set('outbox', [old])
  vault.fail = () => vault.files.size === 1
  const { text } = await stats()
  expect(vault.files.has(old.path)).toBe(true)
  expect(outboxKeys(m)).toEqual([`outbox:${notePath('PC-1', today())}`])
  expect(text).toContain(T.cgStatsQueued(1))
})

test('/al-stats: the summary cannot be built: the note is safe, the owner is told', async ($, on) => {
  const { vault, m, stats, today } = await statsRig($, on)
  vault.fail = tool => tool === 'list_vault_files'
  const { text } = await stats()
  expect(vault.files.get(notePath('PC-1', today()))).toBe(NOTE)
  expect(outboxKeys(m)).toEqual([])
  expect(m.toasts[0]).toContain('al-stats-summary')
  expect(m.store.get('lastError')).toMatchObject({ where: 'al-stats-summary' })
  expect(text).toContain(T.cgStatsSummaryFailed)
})

test('/al-stats: the folder listing is truncated: the note is written, the summary is not rebuilt, the owner is told', async ($, on) => {
  const { vault, m, stats, today } = await statsRig($, on)
  for (let i = 0; i < 1001; i++) vault.files.set(`${T.statsFolder}/old-${i}.md`, OTHER)
  const { text } = await stats()
  expect(vault.listLimit).toBe(1000)
  expect(vault.files.get(notePath('PC-1', today()))).toBe(NOTE)
  expect(vault.files.has(summaryPath())).toBe(false)
  expect(m.toasts[0]).toContain(T.summaryTruncated)
  expect(m.store.get('lastError')).toMatchObject({ where: 'al-stats-summary' })
  expect(text).toContain(T.cgStatsSummaryFailed)
})

test('/al-stats: the summary rebuild skips the summary itself, a non-.md file and a note in a subfolder', async ($, on) => {
  const { vault, stats, today } = await statsRig($, on)
  vault.files.set(summaryPath(), 'old summary')
  vault.files.set(`${T.statsFolder}/2026-10-01 PC-2.md`, OTHER)
  vault.files.set(`${T.statsFolder}/chart.png`, 'x')
  vault.files.set(`${T.statsFolder}/old/2026-01-01 PC-3.md`, OTHER)
  await stats()
  const read = vault.calls.filter(c => c.startsWith('obsidian get_note_properties')).sort()
  expect(read).toEqual([`obsidian get_note_properties ${T.statsFolder}/2026-10-01 PC-2.md`, `obsidian get_note_properties ${notePath('PC-1', today())}`].sort())
  expect(vault.files.get(summaryPath())).toContain('PC-2')
})

test('/al-stats: cg.py reports what made the figures wrong: a toast, /al-health, a word in the reply; the note is written all the same', async ($, on) => {
  const errors = [{ path: 'audit', error: 'files_unreadable: 2' }]
  const { vault, m, stats, today } = await statsRig($, on, () => ran(JSON.stringify({ metrics: {}, note: NOTE, errors })))
  const { text } = await stats()
  expect(m.toasts).toEqual([T.toast(T.indexErrors(1))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'al-stats', msg: T.indexErrorFirst(1, 'audit', 'files_unreadable: 2') })
  expect(vault.files.get(notePath('PC-1', today()))).toBe(NOTE)
  expect(text).toContain(T.cgStatsErrors(1))
  expect(text).toContain(T.cgStatsSent(1))
})

test('/al-stats: cg.py fails: a toast, nothing is queued or sent', async ($, on) => {
  const { vault, m, stats } = await statsRig($, on, () => failed('PermissionError: x'))
  expect((await stats()).text).toBe(T.cmdFailed('al-stats', 'PermissionError: x'))
  expect(m.toasts).toEqual([T.toast(T.failed('al-stats', 'PermissionError: x'))])
  expect(m.store.get('outbox')).toBeUndefined()
  expect(vault.calls).toEqual([])
})

test('/al-stats: no computer name, no note', async ($, on) => {
  const { vault, m, stats } = await statsRig($, on, undefined, {})
  expect((await stats()).text).toBe(T.cmdFailed('al-stats', T.noHost))
  expect(m.toasts).toEqual([T.toast(T.failed('al-stats', T.noHost))])
  expect(vault.calls).toEqual([])
})

// ---- languages ----
test('cg.py is told the language of the mod: English by default', async ($, on) => {
  const m = await started($, on, a => (a[0] === 'embed' ? embedded() : indexed()))
  await m.clock.advance(3_000)
  expect(m.langs.length).toBeGreaterThan(1)
  for (const lang of m.langs) expect(lang).toEqual(['--lang', 'en'])
  expect((await ($ as any).command.run({ command: 'al-band', args: '' })).text).toBe(T.cgBandOn)
})

test('language ru: the mod speaks Russian to the owner and to the model, and so does cg.py', { options: { language: 'ru' } }, async ($, on) => {
  on('prompt.compose', () => ({ sections: [] }))
  const m = await started($, on, a => (a[0] === 'embed' ? embedded() : indexed()))
  await m.clock.advance(3_000)
  for (const lang of m.langs) expect(lang).toEqual(['--lang', 'ru'])
  expect((await ($ as any).command.run({ command: 'al-band', args: '' })).text).toBe(ru.cgBandOn)
  expect(m.specs.map(s => s.description)).toEqual([ru.recallDescription, ru.recallMoreDescription, ru.lessonSaveDescription, ru.bgDescription, ru.laterDescription, ru.bgQueueDescription, ru.cheapAgentDescription, ru.sandboxDescription])
  expect((await ($ as any).prompt.compose(facts)).sections).toEqual([{ id: 'alethite:lean-agents', text: ru.leanRule, scope: 'session' }, { id: 'alethite:memory-rule', text: ru.memoryRule, scope: 'session' }])
})

test('leanRule: terse prompts phrase, and the rule stays short in every language', async () => {
  expect(T.leanRule).toContain('terse')
  expect(ru.leanRule).toContain('сжатым')
  expect(uk.leanRule).toContain('стислою')
  for (const rule of [T.leanRule, ru.leanRule, uk.leanRule]) expect(rule!.length).toBeLessThanOrEqual(1320)
  for (const rule of [T.leanRule, ru.leanRule, uk.leanRule]) expect(rule).toContain('alethite:browser') // browser work has its own lean type
  for (const rule of [T.leanRule, ru.leanRule, uk.leanRule]) expect(rule).toContain('alethite:tester')
})

test('language uk: Ukrainian to the owner and to the model, and to cg.py', { options: { language: 'uk' } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'embed' ? embedded() : indexed()))
  await m.clock.advance(3_000)
  for (const lang of m.langs) expect(lang).toEqual(['--lang', 'uk'])
  expect((await ($ as any).command.run({ command: 'al-band', args: '' })).text).toBe(uk.cgBandOn)
  expect(m.specs.map(s => s.description)).toEqual([uk.recallDescription, uk.recallMoreDescription, uk.lessonSaveDescription, uk.bgDescription, uk.laterDescription, uk.bgQueueDescription, uk.cheapAgentDescription, uk.sandboxDescription])
})

test('a language the mod does not know is English', { options: { language: 'xx' } }, async ($, on) => {
  const m = await started($, on, () => indexed())
  await m.clock.advance(3_000)
  expect(m.langs[0]).toEqual(['--lang', 'en'])
  expect((await ($ as any).command.run({ command: 'al-band', args: '' })).text).toBe(T.cgBandOn)
})

// ---- the mod's own settings file ----
const SETTINGS = 'C:\\h\\.claude\\alethite\\settings.json'
const OLD_SETTINGS = 'C:\\h\\.claude\\cacheguard\\settings.json' // where the file lies until cg.py has moved the folder (its first run)
const home = { USERPROFILE: 'C:\\h' }
// the file system holds `file` at SETTINGS (undefined: no file there), or the files of `at` (path → text); what the mod writes is collected. A
// Windows path reaches the hooks resolved against the folder of the run on Linux, so the path is known by its end
const isSettings = (path: string) => path.endsWith(SETTINGS)
const settingsRig = (on: any, file: string | undefined, at: Record<string, string> = file === undefined ? {} : { [SETTINGS]: file }) => {
  const written: [string, string][] = []
  const key = (path: string) => Object.keys(at).find(k => path.endsWith(k))
  const isFolder = (path: string) => Object.keys(at).some(k => path.endsWith(k.slice(0, k.lastIndexOf('\\')))) // the folder of a file is there with it
  on('fs.exists', (_: unknown, e: { path: string }) => ({ value: key(e.path) !== undefined || isFolder(e.path) }))
  on('fs.read', (_: unknown, e: { path: string }) => (key(e.path) !== undefined ? { value: at[key(e.path)!] } : { deny: 'ENOENT' }))
  on('fs.write', (_: unknown, e: { path: string; text: string }) => (written.push([e.path, e.text]), { value: undefined }))
  return written
}

test('settings file: its values win over /config, a key that is no setting is named in a toast, /al-health names the file', { options: { syncDir: 'D:\\old' } }, async ($, on) => {
  settingsRig(on, '{ "language": "ru", "syncDir": "Z:\\\\cg", "colour": 1 }')
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : ran('{}')), [], undefined, home)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: '' })
  expect(ofCg(m, 'sync')[0]!.argv[1]).toBe('--sync-dir=Z:\\cg')
  expect(m.langs.at(-1)).toEqual(['--lang', 'ru'])
  expect(m.toasts).toEqual([T.toast(T.failed('settings', ru.settingsBad!(SETTINGS, ['colour'])))])
  expect((await ($ as any).command.run({ command: 'al-health', args: '' })).text).toContain(ru.healthSettings!(SETTINGS))
})

test('settings file: cg.py writes indexCipher there on "encrypt on": it is a setting of the mod, no bad key', async ($, on) => {
  settingsRig(on, '{ "shareCipher": "cryptography", "indexCipher": "efs" }')
  const m = await started($, on, a => (a[0] === 'encrypt' ? ran('{"action":"on","done":true,"notes":[]}') : ran('{}')), [], undefined, home)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args: 'on' })
  expect(m.toasts).toEqual([T.toast(T.encryptWindow)]) // no settingsBad toast
  expect(ofCg(m, 'encrypt')[0]!.argv).toContain('--index-cipher=efs')
})

test('settings file: /al-encrypt reads it again: a chat not reloaded after the edit must not turn the index back with its old ciphers', async ($, on) => {
  let file = '{ "shareCipher": "sqlcipher", "indexCipher": "sqlcipher" }'
  on('fs.exists', (_: unknown, e: { path: string }) => ({ value: isSettings(e.path) }))
  on('fs.read', (_: unknown, e: { path: string }) => (isSettings(e.path) ? { value: file } : { deny: 'ENOENT' }))
  const m = await started($, on, a => (a[0] === 'encrypt' ? ran('{"action":"on","done":true,"notes":[]}') : ran('{}')), [], undefined, home)
  file = '{ "shareCipher": "cryptography", "indexCipher": "efs" }' // edited, the chat not reloaded
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args: 'on' })
  expect(ofCg(m, 'encrypt')[0]!.argv).toEqual(['encrypt', 'on', '--sync-dir=', '--share-cipher=cryptography', '--index-cipher=efs', '--model', 'embeddinggemma'])
  file = '{ "indexCipher": "sqlcipher", }' // broken now: the values it had hold, and the owner is told
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args: 'on' })
  expect(ofCg(m, 'encrypt')[1]!.argv).toContain('--index-cipher=efs')
  expect(m.toasts.filter(x => x.includes(SETTINGS))).toHaveLength(1)
})

test('settings file: missing, it is written with the values of /config and nothing is said', { options: { language: 'uk' } }, async ($, on) => {
  const written = settingsRig(on, undefined)
  const m = await started($, on, () => ran('{}'), [], undefined, home)
  expect(written.map(([path]) => isSettings(path))).toEqual([true]) // neither folder has one: it is born in the new one
  expect(JSON.parse(written[0]![1])).toMatchObject({ language: 'uk', syncDir: '', compression: 'ultra', python: 'python', indexCipher: 'sqlcipher', shareCipher: 'sqlcipher' })
  expect(m.toasts).toEqual([])
})

test('session.start fills the missing keys through cg.py', { options: { embedModel: 'bge-m3', syncDir: 'D:\\old' } }, async ($, on) => {
  settingsRig(on, '{ "language": "ru", "syncDir": "Z:\\\\cg" }')
  const m = await started($, on, () => ran('{"added":["embedModel"]}'), [], undefined, home)
  const fill = ofCg(m, 'settings-fill')
  expect(fill).toHaveLength(1)
  const values = JSON.parse(fill[0]!.argv[1]!.replace('--values=', ''))
  expect(values.embedModel).toBe('bge-m3')
  expect('syncDir' in values).toBe(false) // the file has it: its value stays
  expect(m.toasts).toEqual([])
})

test('a failing settings-fill is kept for /al-health and toasts nothing', { options: { embedModel: 'bge-m3' } }, async ($, on) => {
  settingsRig(on, '{ "language": "ru" }')
  const m = await started($, on, a => (a[0] === 'settings-fill' ? failed('OperationalError: database is locked') : ran('{}')), [], undefined, home)
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(m.store.get('lastError')).toMatchObject({ where: 'settings' })
  expect(text).toContain('OperationalError: database is locked')
  expect(m.toasts).toEqual([])
})

test('the old settings file with a missing key gets it through cg.py once, with the /config value', { options: { embedModel: 'bge-m3' } }, async ($, on) => {
  settingsRig(on, undefined, { [OLD_SETTINGS]: '{ "language": "ru" }' })
  const m = await started($, on, () => ran('{"added":["embedModel"]}'), [], undefined, home)
  const fill = ofCg(m, 'settings-fill')
  expect(fill).toHaveLength(1)
  expect(JSON.parse(fill[0]!.argv[1]!.replace('--values=', '')).embedModel).toBe('bge-m3')
})

test('session.start does not call settings-fill when the file has every key', async ($, on) => {
  settingsRig(on, undefined)
  const m = await started($, on, () => ran('{}'), [], undefined, home) // born with every value: nothing missing
  expect(ofCg(m, 'settings-fill')).toEqual([])
})

test('reads the old settings file when the new one is missing: nothing is written, so the new folder is not made before cg.py moves the old one', { options: { language: 'uk', syncDir: 'D:\\old' } }, async ($, on) => {
  const written = settingsRig(on, undefined, { [OLD_SETTINGS]: '{ "language": "ru", "syncDir": "Z:\\\\cg" }' })
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : ran('{}')), [], undefined, home)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: '' })
  expect(ofCg(m, 'sync')[0]!.argv[1]).toBe('--sync-dir=Z:\\cg') // the values of the old file hold
  expect(m.langs.at(-1)).toEqual(['--lang', 'ru'])
  expect((await ($ as any).command.run({ command: 'al-health', args: '' })).text).toContain(ru.healthSettings!(OLD_SETTINGS)) // the file in use is named
  expect(written).toEqual([])
  expect(m.toasts).toEqual([])
})

test('prefers the new settings file when both exist', { options: { language: 'uk' } }, async ($, on) => {
  const written = settingsRig(on, undefined, { [SETTINGS]: '{ "language": "ru" }', [OLD_SETTINGS]: '{ "language": "en" }' })
  const m = await started($, on, () => indexed(), [], undefined, home)
  await ($ as any).command.run({ command: 'al-index', args: '' })
  expect(m.langs.at(-1)).toEqual(['--lang', 'ru'])
  expect((await ($ as any).command.run({ command: 'al-health', args: '' })).text).toContain(ru.healthSettings!(SETTINGS))
  expect(written).toEqual([])
})

test('settings file: an old folder with no settings file in it gets the default one, the new folder is not made before cg.py moves the old one', { options: { language: 'uk' } }, async ($, on) => {
  const written = settingsRig(on, undefined, { 'C:\\h\\.claude\\cacheguard\\index.db': '' })
  await started($, on, () => ran('{}'), [], undefined, home)
  expect(written.map(([path]) => path.endsWith(OLD_SETTINGS))).toEqual([true])
  expect(written.some(([path]) => isSettings(path))).toBe(false)
})

test('settings file: /al-encrypt finds it where it is now, after cg.py moved the folder under a chat that read the old one', async ($, on) => {
  const at: Record<string, string> = { [OLD_SETTINGS]: '{ "shareCipher": "sqlcipher", "indexCipher": "sqlcipher" }' }
  const written = settingsRig(on, undefined, at)
  const m = await started($, on, a => (a[0] === 'encrypt' ? ran('{"action":"on","done":true,"notes":[]}') : ran('{}')), [], undefined, home)
  at[SETTINGS] = '{ "shareCipher": "cryptography", "indexCipher": "efs" }' // the move: the old file is gone, the settings are in the new folder
  delete at[OLD_SETTINGS]
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args: 'on' })
  expect(ofCg(m, 'encrypt')[0]!.argv).toContain('--index-cipher=efs')
  expect(written).toEqual([])
})

test('settings file: /al-health names it where it is now, after cg.py moved the folder under a chat that read the old one', async ($, on) => {
  const at: Record<string, string> = { [OLD_SETTINGS]: '{ }' }
  settingsRig(on, undefined, at)
  await started($, on, () => ran('{}'), [], undefined, home)
  const health = async () => (await ($ as any).command.run({ command: 'al-health', args: '' })).text
  expect(await health()).toContain(T.healthSettings(OLD_SETTINGS))
  at[SETTINGS] = '{ }' // the move: the old file is gone, the settings are in the new folder
  delete at[OLD_SETTINGS]
  expect(await health()).toContain(T.healthSettings(SETTINGS))
})

test('settings file: broken JSON: a toast with the file, and the values of /config hold', { options: { language: 'uk' } }, async ($, on) => {
  const written = settingsRig(on, '{ "language": "ru", }')
  const m = await started($, on, () => indexed(), [], undefined, home)
  await ($ as any).command.run({ command: 'al-index', args: '' })
  expect(m.langs.at(-1)).toEqual(['--lang', 'uk'])
  expect(m.toasts).toHaveLength(1)
  expect(m.toasts[0]).toContain(SETTINGS)
  expect(written).toEqual([]) // the owner's file is never overwritten
})

// ---- sync of two computers ----
const SHARE = '\\\\NAS\\share\\alethite'
const synced = (over: object = {}) =>
  ran(JSON.stringify({ machine: 'HOMEPC', pushed: 3, pulled: 5, vectors: { pushed: 3, pulled: 5 }, forgotten: 0, skipped_vectors: 0, peers: { NOTEBOOK: 2 }, memory: { pushed: 0, pulled: 1, conflicts: 0 }, warnings: [], errors: [], ...over }))
const unreachable = { where: 'sync', error: `the sync folder is unavailable: ${SHARE} (FileNotFoundError: x)` }

test('/al-sync: off without a folder: says where to set it and runs nothing', async ($, on) => {
  const m = await started($, on, () => synced())
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: '' })).text).toBe(T.cgSyncOff)
  expect(ofCg(m, 'sync')).toEqual([])
})

test('/al-sync: the folder, the model, the auto-memory folder and the project root go to cg.py; the reply sums it up', { options: { syncDir: ` ${SHARE} ` } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : ran('{}')), [], () => withMemory)
  const { text } = await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: '' })
  const [run] = ofCg(m, 'sync')
  expect(run).toEqual({ argv: ['sync', `--sync-dir=${SHARE}`, '--model', 'embeddinggemma', '--max-seconds', '60', '--memory-dir=C:/mem/memory', '--project-cwd=C:/w', '--share-cipher=sqlcipher'], timeoutMs: 120_000 })
  expect(text.split('\n')).toEqual([
    T.cgSyncDone({ pushed: 3, pulled: 5, vectors: { pushed: 3, pulled: 5 } }),
    T.cgSyncPeers('NOTEBOOK 2'),
    T.syncMemory({ pushed: 0, pulled: 1, conflicts: 0 }),
  ])
  expect(m.toasts).toEqual([])
})

test('/al-sync: a folder pasted with Explorer\'s quotes is the folder', { options: { syncDir: ` "${SHARE}" ` } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: '' })
  expect(ofCg(m, 'sync')[0]!.argv[1]).toBe(`--sync-dir=${SHARE}`)
})

test('/al-sync: the cipher of the sync folder is the setting', { options: { syncDir: SHARE, shareCipher: 'cryptography' } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: 'skip NOTEBOOK 12' })
  expect(ofCg(m, 'sync')[0]!.argv.slice(-4)).toEqual(['--share-cipher=cryptography', '--skip-batch', 'NOTEBOOK', '12'])
})

test('/al-sync: no auto-memory folder in this chat: no memory step, and the reply says so', { options: { syncDir: SHARE } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'sync' ? synced({ memory: null }) : ran('{}')))
  const { text } = await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: '' })
  expect(ofCg(m, 'sync')[0]!.argv.some(a => a.startsWith('--memory-dir'))).toBe(false)
  expect(text).toContain(T.syncMemoryOff)
})

test('/al-sync skip: the owner goes on past a broken batch; without a computer and a number, how to ask', { options: { syncDir: SHARE } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: 'skip NOTEBOOK 12' })
  expect(ofCg(m, 'sync')[0]!.argv.slice(-3)).toEqual(['--skip-batch', 'NOTEBOOK', '12'])
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: 'skip 12' })).text).toBe(T.cgSyncSkipUsage)
  expect(ofCg(m, 'sync')).toHaveLength(1)
})

test('/al-sync skip sent by someone else waits for the owner: a batch skipped is never read', { options: { syncDir: SHARE } }, async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : ran('{}')))
  expect(await ($ as any).command.run({ origin: { kind: 'plugin', name: 'x' }, command: 'al-sync', args: 'skip NOTEBOOK 12' })).toEqual({ text: T.cmdDeclined })
  expect(q.asked).toEqual([T.cmdAsk(askBlock('/al-sync skip NOTEBOOK 12'))])
  expect(ofCg(m, 'sync')).toEqual([])
  await ($ as any).command.run({ origin: { kind: 'plugin', name: 'x' }, command: 'al-sync', args: '' }) // a plain sync is what the job does anyway: not asked
  expect([q.asked.length, ofCg(m, 'sync').length]).toEqual([1, 1])
})

test('/al-sync: errors of the run are in the reply, in one toast, and /al-health keeps the first', { options: { syncDir: SHARE } }, async ($, on) => {
  const broken = { where: 'pull', machine: 'NOTEBOOK', batch: 3, error: 'batch 3 is broken' }
  const m = await started($, on, a => (a[0] === 'sync' ? synced({ errors: [broken, unreachable] }) : ran('{}')))
  const { text } = await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: '' })
  expect(text).toContain(T.cgSyncError('batch 3 is broken'))
  expect(text).toContain(T.cgSyncError(unreachable.error))
  expect(m.toasts).toEqual([T.toast(T.syncErrors(2))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'al-sync', msg: 'batch 3 is broken' })
})

test('/al-sync: cg.py fails: a toast and a short reply', { options: { syncDir: SHARE } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'sync' ? failed('OperationalError: database is locked') : ran('{}')))
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: '' })).text).toBe(T.cmdFailed('al-sync', 'OperationalError: database is locked'))
  expect(m.toasts).toEqual([T.toast(T.failed('al-sync', 'OperationalError: database is locked'))])
})

test('background: the sync follows the index and the vectors, 60 s in cg.py, 120 s for the process', { options: { syncDir: SHARE } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : a[0] === 'embed' ? embedded() : indexed()))
  await m.clock.advance(3_000)
  const all = m.runs.filter(r => r.argv[0] !== 'last-turn').map(r => [verb(r.argv)[0], r.timeoutMs])
  expect(all.filter(s => s[0] === 'agents-status')).toEqual([['agents-status', 8_000]]) // once, started beside the rest (its place in the order is not fixed)
  const steps = all.filter(s => s[0] !== 'agents-status')
  // the lessons are read at the start and again after the sync, which may have brought the other computer's (stage 4)
  expect(steps).toEqual([['lessons', 120_000], ['index', 600_000], ['embed', 180_000], ['sync', 120_000], ['lessons', 120_000], ['status', 120_000], ['savings', 120_000]])
  expect(ofCg(m, 'sync')[0]!.argv).toContain('--max-seconds')
  expect(m.toasts).toEqual([])
})

test('background: no folder, no sync', async ($, on) => {
  const m = await started($, on, a => (a[0] === 'embed' ? embedded() : indexed()))
  await m.clock.advance(3_000)
  expect(ofCg(m, 'sync')).toEqual([])
})

test('background: the sync runs even when the vectors failed; both are told', { options: { syncDir: SHARE } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : a[0] === 'embed' ? failed('Ollama is not answering: x') : indexed()))
  await m.clock.advance(3_000)
  expect(ofCg(m, 'sync')).toHaveLength(1)
  expect(m.toasts).toEqual([T.toast(T.catchUpFailed('embed'))])
})

test('background: an unavailable folder: the status line, /al-health and one toast per load; the local memory goes on', { options: { syncDir: SHARE } }, async ($, on) => {
  const statuses: (string | undefined)[] = []
  const m = await started($, on, a => (a[0] === 'sync' ? synced({ pushed: 0, pulled: 0, errors: [unreachable] }) : a[0] === 'embed' ? embedded() : a[0] === 'recall' ? found() : indexed()), statuses)
  await m.clock.advance(3_000)
  expect(statuses).toContain(T.statusError(unreachable.error))
  expect(m.store.get('lastError')).toMatchObject({ where: 'sync', msg: unreachable.error })
  expect(m.toasts).toEqual([T.toast(T.catchUpFailed('sync'))])
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false }) // a second catch-up in the same load: no second toast
  await m.clock.advance(3_000)
  expect(m.toasts).toEqual([T.toast(T.catchUpFailed('sync'))])
  expect(await recall($)).toEqual({ result: hitLine })
})

test('background: with no key the sync fails nothing at the start, and the error of the vectors stays the last one', { options: { syncDir: SHARE } }, async ($, on) => {
  const statuses: (string | undefined)[] = []
  const needs = { where: 'sync', error: 'sync works only through an encrypted sync folder, and this computer has no key', needs_key: true }
  const m = await started($, on, a => (a[0] === 'sync' ? synced({ pushed: 0, pulled: 0, errors: [needs] }) : a[0] === 'embed' ? failed('Ollama is not answering: x') : indexed()), statuses)
  await m.clock.advance(3_000)
  expect(ofCg(m, 'sync')).toHaveLength(1)
  expect(statuses).not.toContain(T.statusError(needs.error)) // /al-health says it as a note of the folder
  expect(m.store.get('lastError')).toMatchObject({ where: 'embed' })
  expect(m.toasts).toEqual([T.toast(T.catchUpFailed('embed'))])
})

test('background: a settings file the start could not read is told once, not again by the sync, and stays the error of this start in /al-health', { options: { syncDir: SHARE } }, async ($, on) => {
  settingsRig(on, '{ "language": ')
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : a[0] === 'embed' ? failed('Ollama is not answering: x') : indexed()), [], undefined, home)
  expect(m.toasts).toHaveLength(1) // the file, at the start
  await m.clock.advance(3_000)
  expect(ofCg(m, 'sync')).toEqual([]) // cg.py would stop on the same file
  expect(m.store.get('lastError')).toMatchObject({ where: 'settings' })
  expect(m.toasts.slice(1)).toEqual([])
  expect(ofCg(m, 'embed')).toEqual([]) // nor the vectors: with the model of /config they would replace all of them
  await m.clock.advance(600_000)
  expect(ofCg(m, 'embed')).toEqual([])
})

test('a chat not reloaded after settings.json was edited: the vectors and /al-sync take the file as it is now', SLOW, async ($, on) => {
  const at = { [SETTINGS]: '{ "embedModel": "bge-m3", "syncDir": "Z:\\\\old" }' }
  settingsRig(on, at[SETTINGS], at)
  const m = await started($, on, a => (a[0] === 'sync' ? synced() : a[0] === 'embed' ? embedded() : indexed()), [], undefined, home)
  await m.clock.advance(3_000)
  at[SETTINGS] = '{ "embedModel": "nomic", "syncDir": "Z:\\\\new", "shareCipher": "cryptography" }'
  await ($ as any).command.run(typedCmd('al-sync'))
  expect(ofCg(m, 'sync').at(-1)!.argv).toContain('--sync-dir=Z:\\new')
  expect(ofCg(m, 'sync').at(-1)!.argv).toContain('--share-cipher=cryptography')
  at[SETTINGS] = '{ "embedModel": "other" }'
  await m.clock.advance(600_000)
  await until(() => ofCg(m, 'embed').at(-1)!.argv.includes('--on-mains'))
  expect(ofCg(m, 'embed').at(-1)!.argv).toContain('other')
  at[SETTINGS] = '{ broken'
  const before = ofCg(m, 'embed').length
  await m.clock.advance(600_000)
  expect(ofCg(m, 'embed')).toHaveLength(before)
})

test('/al-health: the folder, the computers, their last batches, the errors', { options: { syncDir: SHARE } }, async ($, on) => {
  const sync = {
    machine: 'HOMEPC',
    last: { at: '2026-10-19T10:00:00Z', dir: SHARE, pushed: 3, pulled: 5, memory: null, errors: 1, error: 'batch 8 is broken' },
    peers: [
      { machine: 'HOMEPC', last_batch: 9, skipped: [], model: 'embeddinggemma', error: null },
      { machine: 'NOTEBOOK', last_batch: 7, skipped: [4], model: 'embeddinggemma', error: 'batch 8 is broken' },
    ],
    origins: { 'HOMEPC': 100, NOTEBOOK: 40 },
  }
  const status = { db: 'C:/x/mem.db', convs: 12, rows: 140, last_update: null, size_mb: 1.5, sync }
  wire(on, [], () => ({ value: { context: { window: 1_000_000 }, rateLimits: [] } }), (_, e) => (e.argv.includes('status') ? ran(JSON.stringify(status)) : noTurn()))
  on('session.root', () => ({ value: 'C:/w' }))
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  for (const line of [
    T.healthSync(SHARE, 'HOMEPC'),
    T.healthOrigins('HOMEPC 100, NOTEBOOK 40'),
    T.healthOwnBatches('HOMEPC', 9),
    T.healthPeer('NOTEBOOK', 7, 'embeddinggemma'),
    T.healthPeerSkipped('NOTEBOOK', '4'),
    T.healthPeerError('NOTEBOOK', 'batch 8 is broken'),
    T.healthSyncError('batch 8 is broken'),
  ])
    expect(text).toContain(line)
})

test('/al-health: sync off is said', async ($, on) => {
  wire(on, [], () => ({ value: { context: { window: 1_000_000 }, rateLimits: [] } }), (_, e) => (e.argv.includes('status') ? ran('{"db":"d","convs":0,"rows":0,"size_mb":0}') : noTurn()))
  on('session.root', () => ({ value: 'C:/w' }))
  expect((await ($ as any).command.run({ command: 'al-health', args: '' })).text).toContain(T.healthSyncOff)
})

// ---- stage 3: compression and the memory in the context ----
test('compression: the setting reaches recall, recall_more and the handoff', { options: { compression: 'lite' } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'expand' ? ran('{"rows":[]}') : found()))
  await recall($)
  await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: 'S', pos: 1 })
  expect(ofCg(m, 'recall')[0]!.argv.slice(-2)).toEqual(['--compress', 'lite'])
  expect(ofCg(m, 'expand')[0]!.argv.slice(-2)).toEqual(['--compress', 'lite'])
})

test('/al-health: the compression level and what MEMORY.md takes of every request', { options: { compression: 'full' } }, async ($, on) => {
  const files = [{ path: 'C:/mem/memory/MEMORY.md', type: 'AutoMem', tokens: 950 }]
  wire(on, [], () => ({ value: { context: { window: 1_000_000, breakdown: { memoryFiles: files } }, rateLimits: [] } }), (_, e) =>
    e.argv.includes('status') ? ran('{"db":"d","convs":0,"rows":0,"size_mb":0}') : noTurn(),
  )
  on('session.root', () => ({ value: 'C:/w' }))
  on('fs.list', () => ({ value: [] }))
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain(T.compressionLine('full'))
  expect(text).toContain(T.memoryIndexTokens(950))
})

test('/al-stats: cg.py gets what MEMORY.md takes and the compression level', async ($, on) => {
  const { m, stats } = await statsRig($, on)
  await stats()
  const { argv } = ofCg(m, 'stats')[0]!
  expect([flag(argv, '--memory-tokens'), flag(argv, '--compression')]).toEqual(['0', 'ultra'])
})

// ---- lessons (stage 4) ----
const lesson = {
  id: 7,
  hash: 'hash-lesson',
  conv: 'lessons-abc',
  pos: 1792000000000,
  ts: '2026-10-20T10:00:00.000Z',
  text: 'Action: gh api in a loop\nSymptom: HTTP 429\nCause: 120 requests an hour\nTrigger: gh api /repos',
  trigger: 'gh api /repos',
  from: null,
}
const listed = (list: object[] = [lesson], facts: object[] = []) => ran(JSON.stringify({ lessons: list, facts }))
// cg.py answers the lesson commands; `found` is what lessons-match finds for any message
const lessonRig = async ($: any, on: any, found: object[] = [{ ...lesson, score: 0.81 }], list: object[] = [lesson], options: { store?: Map<string, unknown>; facts?: object[]; isLocked?: boolean } = {}) => {
  const contexts: string[][] = []
  on('prompt.submit', (_: unknown, e: { text: string; context?: readonly string[] }) => (contexts.push([...(e.context ?? [])]), { text: e.text, context: e.context }))
  on('tool.call', { tool: 'Bash' }, () => ({ result: 'ran' }))
  on('prompt.compose', () => ({ sections: [] }))
  const m = await started($, on, a =>
    a[0] === 'lessons' ? listed(list, options.facts) : a[0] === 'lessons-match' ? ran(JSON.stringify({ lessons: found, vector: 'ok' })) : a[0] === 'lesson-save' ? ran(JSON.stringify({ id: 9, conv: 'lessons-abc', pos: 1, text: 'Action: x\nSymptom: y\nCause: z', new: true, vector: 'ok' })) : a[0] === 'forget' ? ran('{"forgotten":1}') : a[0] === 'facts-decide' && options.isLocked ? ran('{"error":"database is locked"}') : ran('{}'),
    undefined, undefined, undefined, undefined, options.store,
  )
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' }) // the list, awaited: the start reads it in the background
  return { m, contexts }
}
test('after /cd the lessons of the new project are read before a command is judged by them', async ($, on) => {
  on('tool.call', { tool: 'Bash' }, () => ({ result: 'ran' }))
  const m = await started($, on, a => (a[0] === 'lessons' ? listed(a.at(-1) === 'C:/w' ? [lesson] : []) : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  atRoot.now = 'C:/other' // /cd
  expect(await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x/y' })).toEqual({ result: 'ran' })
  expect(ofCg(m, 'lessons').at(-1)!.argv).toEqual(['lessons', '--cwd', 'C:/other'])
  atRoot.now = 'C:/w'
})

test('lessons that cannot be looked for by meaning are said in /al-health', async ($, on) => {
  on('prompt.submit', (_: unknown, e: { text: string }) => ({ text: e.text }))
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([lesson]) : a[0] === 'lessons-match' ? ran(JSON.stringify({ lessons: [], vector: 'Ollama does not answer' })) : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await typed($, 'the build answers 429 again, what now?')
  expect(m.store.get('lastError')).toMatchObject({ where: 'lessons', msg: 'Ollama does not answer' })
})

const typed = ($: any, text: string, extra: object = {}) => $.prompt.submit({ text, wait: false, origin: { kind: 'composer' }, ...extra })
// the gate's denial of the lesson above, between the marks the index cuts out (transcripts.py)
const gateText = () => ['[al-lessons]', T.lessonGate('Action: gh api in a loop | Symptom: HTTP 429 | Cause: 120 requests an hour | Trigger: gh api /repos', false), '[/al-lessons]'].join('\n')

test('lesson_save: the fields go to cg.py one item each, the owner gets a toast, the model the lesson', async ($, on) => {
  const asked = answering(on, T.runAskYes)
  const { m } = await lessonRig($, on)
  const r = await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: '-x', symptom: 'HTTP 429', cause: 'limit', fix: '', trigger: 7 })
  expect(ofCg(m, 'lesson-save')[0]!.argv).toEqual(['lesson-save', '--cwd', 'C:/w', '--model', 'embeddinggemma', '--action=-x', '--symptom=HTTP 429', '--cause=limit'])
  expect(r).toEqual({ result: T.lessonSaved('Action: x\nSymptom: y\nCause: z') })
  expect(m.toasts).toEqual([T.toast(T.lessonToast('Action: x | Symptom: y | Cause: z'))]) // the whole lesson on one line, Fix included
  expect(asked).toEqual([T.lessonAsk(fenced(`${T.lessonFieldNames.action}: -x\n${T.lessonFieldNames.symptom}: HTTP 429\n${T.lessonFieldNames.cause}: limit`))])
})

test('lesson_save: where the session allows every command the main chat saves a project lesson and a rule unasked, a subagent neither', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  verdicts(on, { '*': 'allow' })
  const { m } = await lessonRig($, on)
  const save = (over: object = {}) => ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c', ...over })
  await save()
  expect([q.asked.length, ofCg(m, 'lesson-save').length]).toEqual([0, 1])
  await save({ scope: 'all', fix: 'do x' })
  expect([q.asked.length, ofCg(m, 'lesson-save').length]).toEqual([0, 2])
  expect(m.toasts.at(-1)).toBe(T.toast(T.lessonToast('Action: x | Symptom: y | Cause: z', { isOn: true, stale: false, cost: ruleCost([], 'do x').rule }))) // unasked, so the notice says the price
  expect(await save({ agentId: AG })).toEqual({ result: T.lessonDeclined })
  expect(await save({ agentId: AG, scope: 'all', fix: 'do x' })).toEqual({ result: T.ruleDeclined })
  expect([q.asked.length, ofCg(m, 'lesson-save').length]).toEqual([2, 2])
})

test('lesson_save: a project lesson waits for the owner; No or a closed question saves nothing, "this chat" stops the asking', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const { m } = await lessonRig($, on)
  const save = () => ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c' })
  expect(await save()).toEqual({ result: T.lessonDeclined })
  q.answer = undefined
  expect(await save()).toEqual({ result: T.lessonUnanswered }) // closed, or headless: not the owner's No
  expect(ofCg(m, 'lesson-save')).toHaveLength(0)
  q.answer = T.runAskChatLesson
  await save()
  await save()
  expect(ofCg(m, 'lesson-save')).toHaveLength(2)
  expect(q.asked).toHaveLength(3) // the second save in this chat asks nothing
  expect(m.store.get('allowRun:id')).toEqual(['lesson'])
})

test('/al-lessons forget from elsewhere shows the lesson in its question', async ($, on) => {
  const q = answering(on, T.ruleAskNo)
  await lessonRig($, on)
  await ($ as any).command.run({ origin: { kind: 'sdk' }, command: 'al-lessons', args: `forget ${lesson.pos}` })
  expect(q.at(-1)).toContain('HTTP 429')
})

test('what the owner types under Other reaches the model as a refusal with his words', async ($, on) => {
  const words = 'yes, but with --epochs 3'
  answering(on, words)
  const { m } = await lessonRig($, on)
  expect(await bgCall($)).toEqual({ deny: T.runOther(words) })
  expect(await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c' })).toMatchObject({ result: T.lessonOther(words) })
  expect(await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c', fix: 'd', scope: 'all' })).toMatchObject({ result: T.lessonOther(words) })
  expect(ofCg(m, 'lesson-save')).toEqual([])
  expect(ofCg(m, 'bg-start')).toEqual([])
})

test('lesson_save from a subagent: the owner is asked each time, "this chat" of the main chat does not cover it and is not offered', async ($, on) => {
  const seen: string[] = []
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => (seen.push(JSON.stringify(e)), { result: { answers: { [e.questions[0].question]: T.runAskYes } } }))
  const { m } = await lessonRig($, on, undefined, undefined, { store: new Map<string, unknown>([['allowRun:id', ['lesson']]]) })
  const save = (over: object) => ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c', ...over })
  await save({})
  expect(seen).toEqual([]) // the main chat: covered
  await save({ agentId: AG })
  await save({ agentId: AG })
  expect(seen).toHaveLength(2)
  expect(seen.some(q => q.includes(T.runAskChatLesson))).toBe(false)
  expect(ofCg(m, 'lesson-save')).toHaveLength(3)
})

test('lessons: one that fits goes beside the owner\'s message once a chat, in the hidden context; nothing else is asked or added', async ($, on) => {
  const { m, contexts } = await lessonRig($, on)
  await typed($, 'короткий') // too short to be about anything
  await typed($, 'сообщение от другого плагина', { origin: { kind: 'plugin', name: 'x' } })
  await typed($, '/al-health', { command: { name: 'al-health', args: '' } })
  expect(ofCg(m, 'lessons-match')).toEqual([])
  await typed($, 'опять 429 на сборке, что делать?')
  await typed($, 'опять 429 на сборке, что делать?')
  expect(contexts[3]).toEqual([['[al-lessons]', T.lessonsIntro, '- Action: gh api in a loop | Symptom: HTTP 429 | Cause: 120 requests an hour | Trigger: gh api /repos', '[/al-lessons]'].join('\n')])
  expect(contexts[4]).toEqual([]) // shown once in this chat
  const [match, ...more] = ofCg(m, 'lessons-match')
  expect(match!.argv).toEqual(['lessons-match', '--cwd', 'C:/w', '--text=опять 429 на сборке, что делать?', '--model', 'embeddinggemma', '--min-score', '0.45', '--limit', '2', '--timeout', '3'])
  expect(match!.timeoutMs).toBe(8_000)
  expect(more).toEqual([]) // every lesson was shown already: no Python for the second
})

test('lessons: none in the project, none asked for; off in the settings, none either', { options: { lessons: false } }, async ($, on) => {
  const { m } = await lessonRig($, on)
  await typed($, 'опять 429 на сборке, что делать?')
  expect(ofCg(m, 'lessons-match')).toEqual([])
  expect(await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })).toEqual({ result: 'ran' })
})

test('lessons: a project without lessons runs no Python on a message', async ($, on) => {
  const { m } = await lessonRig($, on, [], [])
  await typed($, 'опять 429 на сборке, что делать?')
  expect(ofCg(m, 'lessons-match')).toEqual([])
})

test('lessons: a failed search costs the owner a line in /al-health once, and the message goes on as typed', async ($, on) => {
  const contexts: string[][] = []
  on('prompt.submit', (_: unknown, e: { text: string; context?: readonly string[] }) => (contexts.push([...(e.context ?? [])]), { text: e.text }))
  const m = await started($, on, a => (a[0] === 'lessons' ? listed() : a[0] === 'lessons-match' ? failed('OperationalError: database is locked') : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await typed($, 'опять 429 на сборке, что делать?')
  m.store.set('lastError', { at: 1, where: 'sync', msg: 'later' })
  await typed($, 'опять 429 на сборке, что делать?')
  expect(contexts).toEqual([[], []])
  expect(m.toasts).toEqual([])
  expect(m.store.get('lastError')).toMatchObject({ where: 'sync' })
})

test('lessons: after Ollama did not answer, no lesson is asked for by meaning for 5 minutes', async ($, on) => {
  on('prompt.submit', (_: unknown, e: { text: string }) => ({ text: e.text }))
  const m = await started($, on, a => (a[0] === 'lessons' ? listed() : a[0] === 'lessons-match' ? ran(JSON.stringify({ lessons: [], vector: 'Ollama is off', down: true })) : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  const say = () => typed($, 'опять 429 на сборке, что делать?')
  await say()
  await say()
  expect(ofCg(m, 'lessons-match')).toHaveLength(1)
  await m.clock.advance(300_000)
  await say()
  expect(ofCg(m, 'lessons-match')).toHaveLength(2)
})

test('lessons: a command with a trigger is stopped once with the lesson, then passes', async ($, on) => {
  const { m } = await lessonRig($, on)
  const stop = await ($ as any).tool.call({ tool: 'Bash', command: 'GH API /repos/owner/x --paginate' })
  expect(stop).toEqual({ deny: gateText() })
  expect(await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/owner/x --paginate' })).toEqual({ result: 'ran' })
  expect(await ($ as any).tool.call({ tool: 'Bash', command: 'git status' })).toEqual({ result: 'ran' })
  expect(m.store.get('lessonCounts:id')).toEqual({ stopped: 1 })
})

test('lessons: a PowerShell command is stopped once as well', async ($, on) => {
  on('tool.call', { tool: 'PowerShell' }, () => ({ result: 'ran' }))
  await lessonRig($, on)
  expect(await ($ as any).tool.call({ tool: 'PowerShell', command: 'gh api /repos/owner/x' })).toEqual({ deny: gateText() })
  expect(await ($ as any).tool.call({ tool: 'PowerShell', command: 'gh api /repos/owner/x' })).toEqual({ result: 'ran' })
})

test('lessons: after a compaction of the chat a lesson is shown and stops a command once more; a precompute, a skipped one and a subagent\'s change nothing', async ($, on) => {
  const kept: SessionMessage[] = [{ role: 'user', text: 'summary', toolUses: [] }] // a compaction leaves at least one message
  let result: SessionCompactResult = { messages: kept }
  on('session.compact', () => result)
  const { contexts } = await lessonRig($, on)
  // [lessons beside the message, whether the command was stopped]
  const round = async () => {
    await typed($, 'опять 429 на сборке, что делать?')
    return [contexts.at(-1)!.length, 'deny' in (await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' }))]
  }
  const compact = (input: object = {}) => ($ as any).session.compact({ messages: kept, ...input })
  expect(await round()).toEqual([1, true])
  expect(await round()).toEqual([0, false])
  await compact({ trigger: 'precompute' })
  await compact({ agentId: 'sub' })
  result = { skip: 'no' }
  await compact()
  expect(await round()).toEqual([0, false])
  result = { messages: kept }
  await compact()
  expect(await round()).toEqual([1, true])
})

test('/al-lessons: the list; forget deletes by pos through cg.py; anything else, how to ask', async ($, on) => {
  const { m } = await lessonRig($, on)
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })).text).toBe(
    'pos=1792000000000 [2026-10-20] Action: gh api in a loop | Symptom: HTTP 429 | Cause: 120 requests an hour | Trigger: gh api /repos',
  )
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: 'forget 1792000000000' })).text).toBe(T.cgLessonsForgotten(1))
  expect(ofCg(m, 'forget').map(r => r.argv)).toEqual([['forget', '--conv=lessons-abc', '--pos=1792000000000', '--here']])
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: 'forget 5' })).text).toBe(T.cgLessonsForgotten(0))
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: 'drop all' })).text).toBe(T.cgLessonsUsage)
})

test('/al-lessons add of a project lesson that the owner did not type is asked about, with its text', async ($, on) => {
  const q = answering(on, T.ruleAskNo)
  const entry = { id: 'p1', category: 'all', scope: 'project', why: {}, text: 'Do it', lesson: 'Action: a\nCause: CATALOG cause\nFix: Do it', fix: 'Do it', trigger: null, convs: null, projects: null }
  const m = await started($, on, a => (a[0] === 'catalog-match' ? ran(JSON.stringify({ entries: [entry] })) : a[0] === 'lessons' ? listed([]) : ran('{}')))
  expect((await ($ as any).command.run({ origin: { kind: 'model' }, command: 'al-lessons', args: 'add p1' })).text).toBe(T.cmdDeclined)
  expect(q.at(-1)).toContain('CATALOG cause')
  expect(ofCg(m, 'catalog-add')).toEqual([])
})

test('/al-lessons forget: the question shows every text at that place; only a rule for all projects goes everywhere', async ($, on) => {
  const q = answering(on, T.cmdAskYes)
  const twin = { ...lesson, id: 77, text: 'Action: a second text at the same place' }
  const rule8 = { ...lesson, id: 8, conv: RULES_CONV, pos: 5, global: true }
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([lesson, twin, rule8]) : a[0] === 'forget' ? ran('{"forgotten":2}') : ran('{}')))
  const forget = (pos: number) => ($ as any).command.run({ origin: { kind: 'sdk' }, command: 'al-lessons', args: `forget ${pos}` })
  await forget(lesson.pos)
  expect(q.at(-1)).toContain('a second text at the same place')
  await forget(5)
  expect(ofCg(m, 'forget').map(r => r.argv.includes('--here'))).toEqual([true, false])
})

test('/al-lessons forget: a rule for all projects says it stays in chats already open, a lesson of the project does not', async ($, on) => {
  await lessonRig($, on, [], [lesson, rule])
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: `forget ${rule.pos}` })).text).toBe(`${T.cgLessonsForgotten(1)} ${T.ruleForgottenLater}`)
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: `forget ${lesson.pos}` })).text).toBe(T.cgLessonsForgotten(1))
})

test('/al-lessons forget: a rule held back from this computer gets no note', async ($, on) => {
  answering(on, undefined) // never answered: the rule stays held
  await lessonRig($, on, [], [foreign], { store: seen() })
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: `forget ${rule.pos}` })).text).toBe(T.cgLessonsForgotten(1))
})

test('/al-lessons forget: lessons off, a rule for all projects still says it stays in chats already open', { options: { lessons: false } }, async ($, on) => {
  await lessonRig($, on, [], [rule])
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: `forget ${rule.pos}` })).text).toBe(`${T.cgLessonsForgotten(1)} ${T.ruleForgottenLater}`)
})

test('/al-lessons order with no rules for all projects: its own text, not "1 to 0"', async ($, on) => {
  await lessonRig($, on, [], [lesson])
  const { text } = await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: 'order 1' })
  expect(text.startsWith(`${T.rulesOrderNone}\n\n`)).toBe(true)
})

test('/al-health: how many lessons, how often they came back and what that cost', async ($, on) => {
  const { m } = await lessonRig($, on)
  await typed($, 'опять 429 на сборке, что делать?')
  await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })
  const counts = m.store.get('lessonCounts:id') as Record<string, number>
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain(T.healthLessons(1, 1, counts.chars!, 1, true))
})

// ---- lessons for all projects ----
const rule = { id: 8, hash: 'hash-rule', conv: RULES_CONV, pos: 1792000000001, ts: '2026-10-21T10:00:00.000Z', text: 'Action: a\nSymptom: b\nCause: c\nFix: Answer in Ukrainian', trigger: null, from: null, fix: 'Answer in Ukrainian', global: true }
const rulesText = () => [T.rulesIntro, '- Answer in Ukrainian'].join('\n')
// the rules section the engine would get for this chat now (undefined: none)
const rulesSectionOf = async ($: any) => ((await $.prompt.compose(facts)).sections as { id: string; text: string; scope: string }[]).find(s => s.id === 'alethite:rules')

test('global lessons: prompt.compose ends with the rules, a session section after the two of the mod', async ($, on) => {
  await lessonRig($, on, [], [rule])
  const { sections } = await ($ as any).prompt.compose(facts)
  expect(sections.map((s: { id: string }) => s.id)).toEqual(['alethite:lean-agents', 'alethite:memory-rule', 'alethite:rules'])
  expect(sections.at(-1)).toEqual({ id: 'alethite:rules', text: rulesText(), scope: 'session' })
})

test("global lessons: the owner's message carries no rules, the lessons of the project as before", async ($, on) => {
  const { contexts } = await lessonRig($, on, [{ ...lesson, score: 0.9 }], [lesson, rule])
  await typed($, 'да')
  await typed($, 'опять 429 на сборке, что делать?')
  expect(contexts.map(c => c.length)).toEqual([0, 1])
  expect(contexts[1]![0]).toContain('HTTP 429')
  expect(contexts.flat().join('\n')).not.toContain(T.rulesIntro)
})

test('global lessons: only globals means no Python on a message', async ($, on) => {
  const { m } = await lessonRig($, on, [], [rule])
  await typed($, 'опять 429 на сборке, что делать?')
  expect(ofCg(m, 'lessons-match')).toEqual([])
})

test('global lessons: a rulesSeen key the store refuses does not stop the project lesson search or the message', async ($, on) => {
  const store = refusing(`rulesSeen:${rule.pos}`, seen())
  const { m, contexts } = await lessonRig($, on, [{ ...lesson, score: 0.9 }], [lesson, foreign], { store })
  await typed($, 'опять 429 на сборке, что делать?')
  expect(contexts).toHaveLength(1) // the message went on
  expect(contexts[0]).toHaveLength(1)
  expect(contexts[0]![0]).toContain('HTTP 429')
  expect(ofCg(m, 'lessons-match')).toHaveLength(1)
})

// a store that refuses to read one key (while `isBroken`); the rest works
const refusing = (key: string, entries = new Map<string, unknown>()) =>
  new (class extends Map<string, unknown> {
    isBroken = true
    override get(k: string) {
      if (this.isBroken && k === key) throw new Error('store broke')
      return super.get(k)
    }
  })(entries)

test('rules section: the first compose of the process waits for the first read of the list, 5 s at most; then it tries again', async ($, on) => {
  const releases: (() => void)[] = [] // the start's read and the catch-up's both wait
  on('tool.call', { tool: 'Bash' }, () => ({ result: 'ran' }))
  on('prompt.compose', () => ({ sections: [] }))
  const m = await started($, on, a => (a[0] === 'lessons' ? new Promise(r => releases.push(() => r(listed([rule])))) : ran('{}')))
  let got: unknown = 'pending'
  const first = rulesSectionOf($).then(s => (got = s))
  await settle()
  expect(got).toBe('pending') // waits
  await m.clock.advance(5_000)
  await first
  expect(got).toBeUndefined() // too slow: no section, nothing fixed
  releases.forEach(f => f())
  await settle()
  expect((await rulesSectionOf($))?.text).toBe(rulesText())
})

test('rules section: a first read that fails gives no section; for 60 s no new Python, then the next compose reads again', async ($, on) => {
  let broken = true
  on('prompt.compose', () => ({ sections: [] }))
  const m = await started($, on, a => (a[0] === 'lessons' ? (broken ? failed('db locked') : listed([rule])) : ran('{}')))
  expect(await rulesSectionOf($)).toBeUndefined()
  await m.clock.advance(10_000) // the start's catch-up re-reads the list once, at 3 s
  const reads = ofCg(m, 'lessons').length
  broken = false
  await m.clock.advance(49_000)
  expect(await rulesSectionOf($)).toBeUndefined() // still the failed read
  expect(ofCg(m, 'lessons')).toHaveLength(reads)
  await m.clock.advance(1_000)
  expect((await rulesSectionOf($))?.text).toBe(rulesText())
})

test('rules section: the pin is in the store: a reload keeps the old text, a compaction replaces it', async ($, on) => {
  const kept: SessionMessage[] = [{ role: 'user', text: 'summary', toolUses: [] }]
  on('session.compact', () => ({ messages: kept }))
  const store = new Map<string, unknown>([['rulesShown:id', 'OLD TEXT']]) // written by the load before the reload
  await lessonRig($, on, [], [rule], { store })
  expect((await rulesSectionOf($))!.text).toBe('OLD TEXT') // the list has changed since
  await ($ as any).session.compact({ messages: kept })
  expect(store.has('rulesShown:id')).toBe(false)
  expect((await rulesSectionOf($))!.text).toBe(rulesText())
  expect(store.get('rulesShown:id')).toBe(rulesText())
})

test('rules section: a chat without rules is pinned as an empty string', async ($, on) => {
  const store = new Map<string, unknown>()
  await lessonRig($, on, [], [lesson], { store })
  expect(await rulesSectionOf($)).toBeUndefined()
  expect(store.get('rulesShown:id')).toBe('')
})

test('rules section: a list read with no rules is fixed for the chat as empty too, in memory when the store refuses the read; a new chat has the rule', async ($, on) => {
  const list: object[] = [lesson]
  await lessonRig($, on, [], list, { store: refusing('rulesShown:id') })
  expect(await rulesSectionOf($)).toBeUndefined()
  list.push(rule)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await settle()
  expect(await rulesSectionOf($)).toBeUndefined()
  ids.now = 'other'
  expect((await rulesSectionOf($))?.text).toBe(rulesText())
})

test('rules section: a reload keeps a no-rules chat without the section after a rule was added', async ($, on) => {
  await lessonRig($, on, [], [rule], { store: new Map<string, unknown>([['rulesShown:id', '']]) })
  expect(await rulesSectionOf($)).toBeUndefined()
})

test('rules section: with lessons off an open chat keeps its pinned section, a new chat has none', { options: { lessons: false } }, async ($, on) => {
  await lessonRig($, on, [], [rule], { store: new Map<string, unknown>([['rulesShown:id', 'OLD TEXT']]) })
  expect((await rulesSectionOf($))!.text).toBe('OLD TEXT')
  ids.now = 'other'
  expect(await rulesSectionOf($)).toBeUndefined()
})

test('rules section: a chat composed with lessons off stays without the section when lessons go on, a new chat gets it', async ($, on) => {
  let file = '{ "lessons": false }'
  on('fs.exists', (_: unknown, e: { path: string }) => ({ value: isSettings(e.path) }))
  on('fs.read', (_: unknown, e: { path: string }) => (isSettings(e.path) ? { value: file } : { deny: 'ENOENT' }))
  on('prompt.compose', () => ({ sections: [] }))
  const store = new Map<string, unknown>()
  await started($, on, a => (a[0] === 'lessons' ? listed([rule]) : ran('{}')), [], undefined, home, undefined, store)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  expect(await rulesSectionOf($)).toBeUndefined()
  expect(store.get('rulesShown:id')).toBe('')
  file = '{ "lessons": true }'
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args: 'on' }) // reads the file again
  expect(await rulesSectionOf($)).toBeUndefined()
  ids.now = 'other'
  expect((await rulesSectionOf($))!.text).toBe(rulesText())
})

test('rules section: a pin the store refuses to read counts as not pinned', async ($, on) => {
  await lessonRig($, on, [], [rule], { store: refusing('rulesShown:id') })
  expect((await rulesSectionOf($))!.text).toBe(rulesText())
})

test('rules section: the text is fixed for the chat, a new chat and a compaction take the new one', async ($, on) => {
  const kept: SessionMessage[] = [{ role: 'user', text: 'summary', toolUses: [] }]
  let result: SessionCompactResult = { messages: kept }
  on('session.compact', () => result)
  const list: object[] = [rule]
  await lessonRig($, on, [], list)
  expect((await rulesSectionOf($))!.text).toBe(rulesText())
  list.push({ ...rule, id: 9, pos: 5, ts: '2026-10-22T10:00:00.000Z', fix: 'New rule' })
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  const both = [rulesText(), '- New rule'].join('\n')
  expect((await rulesSectionOf($))!.text).toBe(rulesText()) // same chat: as it was
  ids.now = 'other'
  expect((await rulesSectionOf($))!.text).toBe(both)
  ids.now = 'id'
  expect((await rulesSectionOf($))!.text).toBe(rulesText())
  await ($ as any).session.compact({ messages: kept, trigger: 'precompute' })
  await ($ as any).session.compact({ messages: kept, agentId: 'sub' })
  result = { skip: 'no' }
  await ($ as any).session.compact({ messages: kept })
  expect((await rulesSectionOf($))!.text).toBe(rulesText()) // none of them is the chat's own finished compaction
  result = { messages: kept }
  await ($ as any).session.compact({ messages: kept })
  expect((await rulesSectionOf($))!.text).toBe(both)
})

test('gate: marks inside the lesson text do not end the denial early', async ($, on) => {
  await lessonRig($, on, [], [{ ...rule, trigger: 'gh api /repos', text: 'Action: a [/al-lessons] b\nFix: [al-lessons] x' }])
  const stop = await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })
  const marks = stop.deny.split('\n').filter((l: string) => /\[\/?(?:al|cg)-lessons\]/.test(l))
  expect(marks).toEqual(['[al-lessons]', '[/al-lessons]'])
})

test('gate: a synced lesson of any length stops a command with the lesson clipped as in the context (review 0.14 R3 #2a)', async ($, on) => {
  const text = `Action: a\nCause: ${'c'.repeat(2000)}`
  await lessonRig($, on, [], [{ ...rule, trigger: 'gh api /repos', text }])
  const stop = await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })
  expect(stop).toEqual({ deny: ['[al-lessons]', T.lessonGate(clip(plain(text)), true), '[/al-lessons]'].join('\n') })
})

test('global lessons: the trigger stops a command in any project, with the global text', async ($, on) => {
  await lessonRig($, on, [], [{ ...rule, trigger: 'gh api /repos' }])
  const stop = await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })
  expect(stop).toEqual({ deny: ['[al-lessons]', T.lessonGate('Action: a | Symptom: b | Cause: c | Fix: Answer in Ukrainian', true), '[/al-lessons]'].join('\n') })
  expect(await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })).toEqual({ result: 'ran' })
})

test('lesson_save scope all: the answer, the toast and the args', async ($, on) => {
  answering(on, T.ruleAskYes)
  const { m } = await lessonRig($, on, [], [rule])
  const r = await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'x', symptom: 'y', cause: 'z', fix: 'f', scope: 'all' })
  expect(ofCg(m, 'lesson-save')[0]!.argv).toEqual(['lesson-save', '--cwd', 'C:/w', '--model', 'embeddinggemma', '--action=x', '--symptom=y', '--cause=z', '--fix=f', '--scope=all'])
  expect(r).toEqual({ result: T.lessonSaved('Action: x\nSymptom: y\nCause: z', { isOn: true, stale: false }) })
  expect(m.toasts).toEqual([T.toast(T.lessonToast('Action: x | Symptom: y | Cause: z', { isOn: true, stale: false }))])
})

test('global lessons: the save toast and /al-health say what the rules cost in the system prompt', async ($, on) => {
  answering(on, T.ruleAskYes)
  const rules = [8, 9, 10].map(id => ({ ...rule, id, pos: id, fix: `rule ${id}` }))
  const { m } = await lessonRig($, on, [], rules)
  await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'x', symptom: 'y', cause: 'z', fix: 'f', scope: 'all' })
  expect(m.toasts).toEqual([T.toast(T.lessonToast('Action: x | Symptom: y | Cause: z', { isOn: true, stale: false }))])
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain(T.healthRules(3, tokensOf(rulesSection(['rule 8', 'rule 9', 'rule 10'])!.length), true))
})

test('lesson_save scope all: a failed re-read of the list keeps the old list and the answer and the toast say so', async ($, on) => {
  answering(on, T.ruleAskYes)
  let broken = false
  const list: object[] = [rule]
  const m = await started($, on, a => (a[0] === 'lessons' ? (broken ? failed('db locked') : listed(list)) : a[0] === 'lesson-save' ? ran(JSON.stringify({ text: 'Action: x', new: true })) : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  broken = true
  const r = await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'x', symptom: 'y', cause: 'z', fix: 'f', scope: 'all' })
  const g = { isOn: true, stale: true }
  expect(r).toEqual({ result: T.lessonSaved('Action: x', g) })
  expect(m.toasts).toEqual([T.toast(T.lessonToast('Action: x', g))])
  expect(T.lessonToast('Action: x', g)).not.toBe(T.lessonToast('Action: x', { ...g, stale: false }))
})

test('lesson_save scope all with lessons off does not promise the rule will come in every chat', { options: { lessons: false } }, async ($, on) => {
  answering(on, T.ruleAskYes)
  const { m } = await lessonRig($, on, [], [rule])
  const r = await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'x', symptom: 'y', cause: 'z', fix: 'f', scope: 'all' })
  const g = { isOn: false, stale: false }
  expect(r).toEqual({ result: T.lessonSaved('Action: x\nSymptom: y\nCause: z', g) })
  expect(m.toasts).toEqual([T.toast(T.lessonToast('Action: x | Symptom: y | Cause: z', g))])
  expect(T.lessonSaved('t', g)).not.toBe(T.lessonSaved('t', { ...g, isOn: true }))
})

// A rule of the other computer that was declined here, then added or saved by the owner here: the index has that text already (new: false)
const declinedRig = async ($: any, on: any) => {
  const synced = { ...rule, from: 'PC-2' }
  const store = new Map<string, unknown>([['rulesSeen:init', true], [`rulesSeen:${rule.pos}`, false]])
  const kept = { id: 8, conv: RULES_CONV, pos: rule.pos, text: rule.text, new: false }
  const entry = { id: 'x', category: 'all', scope: 'all', why: { en: 'w' }, text: rule.fix, lesson: rule.text, fix: rule.fix, trigger: null, convs: null, projects: null }
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([synced]) : a[0] === 'catalog-match' ? ran(JSON.stringify({ entries: [entry] })) : a[0] === 'catalog-add' ? ran(JSON.stringify({ ...kept, scope: 'all', fix: rule.fix })) : a[0] === 'lesson-save' ? ran(JSON.stringify(kept)) : ran('{}')), undefined, undefined, undefined, undefined, store)
  return { m, store }
}
test('/al-lessons add of a synced rule declined here accepts it, then it is added already (review 0.14 final R1 #2)', async ($, on) => {
  const { store } = await declinedRig($, on)
  const add = async () => (await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: 'add x' })).text
  expect(await add()).toBe(T.catalogAdded('x', true, ruleCost([], rule.fix).rule, rule.pos, { isOn: true, stale: false }))
  expect(store.get(`rulesSeen:${rule.pos}`)).toBe(true)
  expect(await add()).toBe(T.catalogKnown('x', rule.pos))
})
test('/al-lessons add -x hands the id to cg.py in one argument, so it is not read as a flag', async ($, on) => {
  const { m } = await declinedRig($, on)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: 'add -x' })
  expect(ofCg(m, 'catalog-add')[0]!.argv).toContain('--id=-x')
})
test('lesson_save scope all of a synced rule declined here accepts it after Yes (review 0.14 final R1 #2)', async ($, on) => {
  answering(on, T.ruleAskYes)
  const { store } = await declinedRig($, on)
  const save = () => ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c', fix: rule.fix, scope: 'all' })
  expect(await save()).toEqual({ result: T.lessonSaved(rule.text, { isOn: true, stale: false }) })
  expect(store.get(`rulesSeen:${rule.pos}`)).toBe(true)
  expect(await save()).toEqual({ result: T.lessonKnown })
})

test('lesson_save where the session allows every command: the owner’s earlier No to a rule stays a No', async ($, on) => {
  const q = answeringAs(on, T.ruleAskYes)
  verdicts(on, { '*': 'allow' })
  const { store } = await declinedRig($, on)
  expect(await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c', fix: rule.fix, scope: 'all' })).toEqual({ result: T.lessonKnown })
  expect([store.get(`rulesSeen:${rule.pos}`), q.asked.length]).toEqual([false, 0])
})

test('lesson_save of a project lesson that is held back accepts it after Yes, not just "saved already"', async ($, on) => {
  answering(on, T.runAskYes)
  const held = { ...lesson, from: 'PC-2', open: true, hash: 'h1' }
  const store = new Map<string, unknown>([['rulesSeen:init', true], [`rulesSeen:${held.conv}:h1`, false]])
  await started($, on, a => (a[0] === 'lessons' ? listed([held]) : a[0] === 'lesson-save' ? ran(JSON.stringify({ id: held.id, conv: held.conv, pos: held.pos, text: held.text, new: false })) : ran('{}')), [], undefined, {}, undefined, store)
  await ($ as any).command.run(typedCmd('al-lessons'))
  const r = await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c' })
  expect(r).toEqual({ result: T.lessonSaved(held.text) })
  expect(store.get(`rulesSeen:${held.conv}:h1`)).toBe(true)
})

test('/al-lessons add declined keeps the list the timer read while the question was open (review 0.14 final R1 #5)', SLOW, async ($, on) => {
  let release = () => {}
  let asked = false
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => new Promise(r => ((asked = true), (release = () => r({ result: { answers: { [e.questions[0].question]: T.ruleAskNo } } })))))
  on('tool.call', { tool: 'Bash' }, () => ({ result: 'ran' }))
  const list: object[] = []
  const entry = { id: 'x', category: 'all', scope: 'all', why: { en: 'w' }, text: rule.fix, lesson: rule.text, fix: rule.fix, trigger: null, convs: null, projects: null }
  const m = await started($, on, a => (a[0] === 'lessons' ? listed(list) : a[0] === 'catalog-match' ? ran(JSON.stringify({ entries: [entry] })) : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  const added = ($ as any).command.run({ origin: { kind: 'peer' }, command: 'al-lessons', args: 'add x' }) // not typed: the rule is asked about
  await until(() => asked)
  list.push(lesson)
  await m.clock.advance(600_000)
  release()
  expect((await added).text).toBe(T.ruleDeclined)
  expect(await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos' })).toMatchObject({ deny: expect.stringContaining('gh api in a loop') })
})

// $.ui.ask is a tool.call of AskUserQuestion: `answer` undefined is a closed dialog. Returns the questions asked.
const answering = (on: any, answer: string | undefined) => {
  const asked: string[] = []
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => (asked.push(e.questions[0].question), { result: { answers: answer === undefined ? {} : { [e.questions[0].question]: answer } } }))
  return asked
}
// The same with an answer the test changes as it goes (`q.answer`); undefined is a dialog closed with a deny.
const answeringAs = (on: any, answer: string | undefined) => {
  const q = { answer, asked: [] as string[] }
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => (q.asked.push(e.questions[0].question), q.answer === undefined ? { deny: 'closed' } : { result: { answers: { [e.questions[0].question]: q.answer } } }))
  return q
}
const settle = async () => {
  for (let i = 0; i < 2000; i++) await Promise.resolve()
}
const seen = () => new Map<string, unknown>([['rulesSeen:init', true]]) // not the first run
const syncedAsk = () => T.ruleSyncAsk('Answer in Ukrainian', ruleCost([], 'Answer in Ukrainian'), fenced(plain(rule.text))) // the rule itself is not accepted yet: not among the fixes
const foreign = { ...rule, from: 'PC-2' } // from the other computer
const own = { ...rule, pos: 3, from: null } // this computer's, a rule of its own

test('global lessons: a rule that the sync brought from the other computer is asked about once, Yes lets it into the chats', SLOW, async ($, on) => {
  const asked = answering(on, T.ruleSyncYes)
  const list: object[] = []
  const { m } = await lessonRig($, on, [], list, { store: seen() })
  list.push(foreign)
  await m.clock.advance(600_000) // the timer re-reads the list
  await settle()
  expect(asked).toEqual([syncedAsk()])
  expect(m.store.get(`rulesSeen:${rule.pos}`)).toBe(true)
  await m.clock.advance(600_000)
  await settle()
  expect(asked).toHaveLength(1)
  expect((await rulesSectionOf($))?.text).toBe(rulesText())
})

test('global lessons: a synced rule is asked about with as much of its lesson as recall_more gives the model, 1500 code points (review 0.14 re-audit 1 TS #2)', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  const list: object[] = []
  const { m } = await lessonRig($, on, [], list, { store: seen() })
  list.push({ ...foreign, text: `Action: ${'a'.repeat(1400)}\nFix: PLANTED tail` })
  await m.clock.advance(600_000)
  await settle()
  expect(asked).toHaveLength(1)
  expect(asked[0]).toContain('Fix: PLANTED tail')
})

test('global lessons: No keeps the synced rule out of every chat and it is not asked about again', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  const { m } = await lessonRig($, on, [], [foreign], { store: seen() })
  await settle()
  expect(asked).toEqual([syncedAsk()])
  expect(m.store.get(`rulesSeen:${rule.pos}`)).toBe(false)
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  await settle()
  expect(asked).toHaveLength(1)
  expect(await rulesSectionOf($)).toBeUndefined()
})

test('global lessons: a closed dialog leaves no key, the rule stays out meanwhile and is asked again at the next start', async ($, on) => {
  const asked = answering(on, undefined)
  const { m } = await lessonRig($, on, [], [foreign], { store: seen() })
  await settle()
  expect(asked).toHaveLength(1)
  expect(m.store.has(`rulesSeen:${rule.pos}`)).toBe(false)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' }) // the same chat: not again
  await settle()
  expect(asked).toHaveLength(1)
  expect(await rulesSectionOf($)).toBeUndefined()
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  await settle()
  expect(asked).toHaveLength(2)
})

test('global lessons: a new store asks about the other computer\'s rule as any run does: a No stays a No', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  const { m } = await lessonRig($, on, [], [foreign])
  await settle()
  expect(asked).toEqual([syncedAsk()])
  expect(m.store.get(`rulesSeen:${rule.pos}`)).toBe(false)
  expect(await rulesSectionOf($)).toBeUndefined()
})

test('global lessons: several rules of the other computer are one dialog, not one each', async ($, on) => {
  const asked = answering(on, T.heldYes)
  const second = { ...foreign, id: 8, pos: 2, fix: 'Second rule' }
  const { m } = await lessonRig($, on, [], [foreign, second])
  await settle()
  expect(asked).toHaveLength(1)
  expect(asked[0]).toContain('Second rule')
  expect(asked[0]).not.toContain('unencrypted')
  expect([m.store.get(`rulesSeen:${foreign.pos}`), m.store.get('rulesSeen:2')]).toEqual([true, true])
})

test('global lessons: a rule the store has seen (the old array of another chat) is carried over and asks nothing', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  const { m } = await lessonRig($, on, [], [foreign], { store: new Map<string, unknown>([['rulesSeen', [rule.pos]]]) })
  await settle()
  expect(asked).toEqual([])
  expect(m.store.get(`rulesSeen:${rule.pos}`)).toBe(true)
})

test("global lessons: this computer's own rule is in force at once, with no key and no question", async ($, on) => {
  const asked = answering(on, T.ruleAskYes)
  const list: object[] = []
  const { m } = await lessonRig($, on, [], list, { store: seen() })
  list.push({ ...rule, pos: 1 })
  await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'x', symptom: 'y', cause: 'z', fix: 'f', scope: 'all' })
  await settle()
  expect(asked).toHaveLength(1) // the save's own
  expect([...m.store.keys()].filter(k => k.startsWith('rulesSeen:') && k !== 'rulesSeen:init')).toEqual([])
  expect((await rulesSectionOf($))?.text).toBe(rulesText())
})

// From an open (unencrypted) share, or read back from our own open history: held until one Yes, key or none.
const opened = { ...lesson, from: 'PC-2', open: true }
const heldKey = (l: { conv: string; hash: string }) => `rulesSeen:${l.conv}:${l.hash}` // an item of an open share is answered by its text
const question = 'опять 429 на сборке, что делать?'

test('held share: a project lesson read from an open share is not in the context until Yes, a closed dialog keeps it out', async ($, on) => {
  const asked = answering(on, undefined)
  const { contexts } = await lessonRig($, on, [{ ...opened, score: 0.81 }], [opened], { store: seen() })
  await settle()
  expect(asked).toHaveLength(1)
  await typed($, question)
  expect(contexts.at(-1)).toEqual([])
})

test('held share: Yes lets the project lesson into the context, and it is asked about once', async ($, on) => {
  const asked = answering(on, T.heldYes)
  const { m, contexts } = await lessonRig($, on, [{ ...opened, score: 0.81 }], [opened], { store: seen() })
  await settle()
  expect(m.store.get(heldKey(opened))).toBe(true)
  await typed($, question)
  expect(contexts.at(-1)![0]).toContain('gh api in a loop')
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await settle()
  expect(asked).toHaveLength(1)
})

test('held share: No keeps it out for good, with the answer in the store', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  const { m, contexts } = await lessonRig($, on, [{ ...opened, score: 0.81 }], [opened], { store: seen() })
  await settle()
  expect(m.store.get(heldKey(opened))).toBe(false)
  await typed($, question)
  expect(contexts.at(-1)).toEqual([])
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  await settle()
  expect(asked).toHaveLength(1)
})

test('held share: with a key a project lesson of another computer comes without a question', async ($, on) => {
  const asked = answering(on, T.heldYes)
  const sealed = { ...lesson, from: 'PC-2', open: false }
  const { contexts } = await lessonRig($, on, [{ ...sealed, score: 0.81 }], [sealed], { store: seen() })
  await settle()
  await typed($, question)
  expect(asked).toEqual([])
  expect(contexts.at(-1)![0]).toContain('gh api in a loop')
})

test('held share: a rule is shown by its whole lesson, not its fix alone (review 0.14 R3 #2a)', async ($, on) => {
  const asked = answering(on, undefined)
  const planted = { ...rule, text: 'Action: a\nCause: PLANTED cause\nFix: Answer in Ukrainian', open: true }
  await lessonRig($, on, [], [planted], { store: seen() })
  await settle()
  expect(asked).toHaveLength(1)
  expect(asked[0]).toContain(T.heldLine('rule', null, 'Answer in Ukrainian | Action: a | Cause: PLANTED cause | Fix: Answer in Ukrainian', ruleCost([], 'Answer in Ukrainian').rule)) // the fix first
})

test('held share: a rule whose fix stands past the cut of its lesson still shows the fix (review 0.14 re-audit 1 TS #1)', async ($, on) => {
  const asked = answering(on, undefined)
  const planted = { ...rule, text: `Action: ${'a'.repeat(2000)}\nFix: Answer in Ukrainian`, open: true }
  await lessonRig($, on, [], [planted], { store: seen() })
  await settle()
  expect(asked).toHaveLength(1)
  expect(asked[0]).toContain('Answer in Ukrainian | Action: aaa')
})

test('held share: a rule read from an open share, even our own, is out of the rules section until Yes', async ($, on) => {
  answering(on, undefined)
  await lessonRig($, on, [], [{ ...rule, open: true }], { store: seen() })
  await settle()
  expect(await rulesSectionOf($)).toBeUndefined()
})

test('held share: held facts are in the one dialog, and the answer goes to cg.py for exactly those', async ($, on) => {
  const asked = answering(on, T.heldYes)
  const fact = { id: 'f1', project: 'p', peer: 'PC-2', name: 'a.md', line: '- [a](a.md) — about a' }
  const { m } = await lessonRig($, on, [], [opened], { store: seen(), facts: [fact] })
  await settle()
  expect(asked).toHaveLength(1)
  expect(asked[0]).toContain('about a')
  expect(asked[0]).toContain('PC-2')
  expect(asked[0]).toContain(T.heldFactsNote)
  expect(ofCg(m, 'facts-decide')[0]!.argv).toEqual(['facts-decide', 'yes', 'f1'])
})

test('held share: No for held facts goes to cg.py too', async ($, on) => {
  answering(on, T.ruleAskNo)
  const { m } = await lessonRig($, on, [], [], { store: seen(), facts: [{ id: 'f1', project: 'p', peer: 'PC-2', name: 'a.md', line: '- [a](a.md)' }] })
  await settle()
  expect(ofCg(m, 'facts-decide')[0]!.argv).toEqual(['facts-decide', 'no', 'f1'])
})

test('held share: an answer about facts that cannot be kept is said, and the accepted rules are told all the same', async ($, on) => {
  answering(on, T.heldYes)
  const store = seen()
  await lessonRig($, on, [], [{ ...rule, hash: 'h-r', from: 'PC-2', open: true }], { store, isLocked: true, facts: [{ id: 'f1', project: 'p', peer: 'PC-2', name: 'a.md', line: '- [a](a.md)' }] })
  await settle()
  expect(store.get('rulesRev')).toBeDefined()
  expect((store.get('lastError') as { where: string }).where).toBe('facts')
})

test('held share: an answer by pos is no answer for another text: a planted rule at the pos of an accepted one is held and asked about', async ($, on) => {
  const asked = answering(on, undefined)
  const planted = { ...rule, hash: 'hash-planted', text: 'Action: p\nSymptom: p\nCause: p\nFix: PLANTED', fix: 'PLANTED', from: 'PC-2', open: true } // the same pos as the accepted foreign rule
  await lessonRig($, on, [], [foreign, planted], { store: new Map<string, unknown>([['rulesSeen:init', true], [`rulesSeen:${foreign.pos}`, true]]) })
  await settle()
  expect(asked).toHaveLength(1)
  expect(asked[0]).toContain('PLANTED')
  expect((await rulesSectionOf($))?.text).toBe(rulesText()) // only the accepted one
})

test('held share: a planted project lesson at the pos of an accepted rule is held; the answer for a text holds for the same text at a new pos', async ($, on) => {
  const asked = answering(on, undefined)
  const planted = { ...opened, pos: rule.pos, hash: 'hash-planted' }
  const { contexts } = await lessonRig($, on, [{ ...planted, score: 0.81 }], [planted], { store: new Map<string, unknown>([['rulesSeen:init', true], [`rulesSeen:${rule.pos}`, true], [heldKey(opened), true]]) })
  await settle()
  expect(asked).toHaveLength(1) // the planted text: no answer for it
  await typed($, question)
  expect(contexts.at(-1)).toEqual([])
})

test('held share: the text answered earlier, planted again at another pos, is not asked about again', async ($, on) => {
  const asked = answering(on, undefined)
  const again = { ...opened, pos: 5 }
  const { contexts } = await lessonRig($, on, [{ ...again, score: 0.81 }], [again], { store: new Map<string, unknown>([['rulesSeen:init', true], [heldKey(opened), true]]) })
  await settle()
  expect(asked).toEqual([])
  await typed($, question)
  expect(contexts.at(-1)![0]).toContain('gh api in a loop')
})

test('held share: the dialog shows one line of at most 1500 code points per item and lists at most 30', async ($, on) => {
  const asked = answering(on, undefined)
  const many = Array.from({ length: 40 }, (_, i) => ({ ...opened, id: 100 + i, pos: 10 + i, hash: `h${i}`, text: `Action: a${i}\r\n\u001b[31m${'x'.repeat(5000)}` }))
  await lessonRig($, on, [], many, { store: seen() })
  await settle()
  expect(asked).toHaveLength(1)
  const body = asked[0]!
  expect(body).not.toContain('\u001b')
  expect(body).not.toContain('\r')
  expect(body.split('\n').filter(l => l.startsWith('- '))).toHaveLength(30)
  expect(body.length).toBeLessThan(30 * 1550 + 600) // SHOWN_CHARS and the marks of each item
})

test('recall: a held lesson of another project is not shown until Yes, whether or not the list holds it', async ($, on) => {
  answering(on, undefined)
  const hit = { conv: 'lessons-other', parent: 'lessons-other', ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: 5, snippet: 'held other', open: true, hash: 'h-other' }
  await started($, on, a => (a[0] === 'lessons' ? listed([]) : a[0] === 'recall' ? ran(JSON.stringify({ hits: [hit, { ...hit, pos: 6, snippet: 'plain other', open: false }], errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, seen())
  const r = (await recall($, { query: 'x', scope: 'all' })).result as string
  expect(r).not.toContain('held other')
  expect(r).toContain('plain other')
})

test('recall: a lesson of an open share the owner said Yes to is shown', async ($, on) => {
  answering(on, undefined)
  const hit = { conv: 'lessons-other', parent: 'lessons-other', ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: 5, snippet: 'held other', open: true, hash: 'h-other' }
  await started($, on, a => (a[0] === 'lessons' ? listed([]) : a[0] === 'recall' ? ran(JSON.stringify({ hits: [hit], errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, new Map<string, unknown>([['rulesSeen:init', true], [heldKey({ conv: 'lessons-other', hash: 'h-other' }), true]]))
  expect(((await recall($, { query: 'x', scope: 'all' })).result as string)).toContain('held other')
})

test('/al-health does not count held lessons and rules', async ($, on) => {
  answering(on, undefined)
  await started($, on, a => (a[0] === 'lessons' ? listed([opened, { ...rule, open: true }, lesson]) : ran('{}')), [], undefined, {}, undefined, seen())
  const { text } = (await ($ as any).command.run({ command: 'al-health', args: '' })) as { text: string }
  expect(text).toContain(T.healthLessons(1, 0, 0, 0, true)) // only the lesson that is not held
  expect(text).not.toContain(T.healthRules(1, 0, true).slice(0, 12)) // no rule line: the one rule is held
})

test('global lessons: an answer already in the store is not asked for again', async ($, on) => {
  const asked = answering(on, T.ruleSyncYes)
  const { m } = await lessonRig($, on, [], [foreign], { store: new Map<string, unknown>([['rulesSeen:init', true], [`rulesSeen:${foreign.pos}`, false]]) })
  await settle()
  expect(asked).toEqual([])
  expect(m.store.get(`rulesSeen:${foreign.pos}`)).toBe(false)
})

test('global lessons: an answer another chat gave while the dialog was open is not overwritten', async ($, on) => {
  let release: () => void = () => {}
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => new Promise(r => (release = () => r({ result: { answers: { [e.questions[0].question]: T.ruleSyncYes } } }))))
  const store = new Map<string, unknown>([['rulesSeen:init', true]])
  await lessonRig($, on, [], [foreign], { store })
  await settle()
  store.set(`rulesSeen:${foreign.pos}`, false)
  release()
  await settle()
  expect(store.get(`rulesSeen:${foreign.pos}`)).toBe(false)
})

test('global lessons: an open dialog never blocks lesson_save', async ($, on) => {
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => (e.questions[0].question === T.ruleAsk('f', ruleCost([], 'f'), fenced(lessonPreview({ action: 'x', symptom: 'y', cause: 'z', fix: 'f' }))) ? { result: { answers: { [e.questions[0].question]: T.ruleAskYes } } } : new Promise(() => {}))) // the rule-sync question never answers
  const { m } = await lessonRig($, on, [], [foreign], { store: seen() })
  await settle()
  const r = await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'x', symptom: 'y', cause: 'z', fix: 'f', scope: 'all' })
  expect(r.result).toContain('Action: x')
  expect(ofCg(m, 'lesson-save')).toHaveLength(1)
})

test('global lessons: a rejected rule is dropped from the rules section and the stop', async ($, on) => {
  answering(on, T.ruleAskNo)
  const { m } = await lessonRig($, on, [], [{ ...foreign, trigger: 'gh api /repos' }], { store: seen() })
  await settle()
  expect(m.store.get(`rulesSeen:${foreign.pos}`)).toBe(false)
  expect(await rulesSectionOf($)).toBeUndefined()
  expect(await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })).toEqual({ result: 'ran' }) // its trigger stops nothing
})

test('lessons: a match of the project that the loaded list does not hold yet is still shown', async ($, on) => {
  const fresh = { id: 99, conv: 'lessons-abc', pos: 5, text: 'Action: new one\nSymptom: HTTP 429', score: 0.9 }
  const { contexts } = await lessonRig($, on, [fresh], [lesson])
  await typed($, 'опять 429 на сборке, что делать?')
  expect(contexts.at(-1)![0]).toContain('new one')
})

test('/al-lessons: a rule from the other computer not accepted here shows its pos and a mark, not its text', async ($, on) => {
  answering(on, undefined)
  await lessonRig($, on, [], [foreign, own], { store: seen() })
  await settle()
  const lines = (await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })).text.split('\n')
  expect(lines.at(-1)).toBe(`pos=${foreign.pos} [2026-10-21 PC-2] ${T.lessonHeld}`) // the held one is below the numbered rules, without a number
  expect(lines[1]).toContain('Answer in Ukrainian') // the own rule keeps its text
})

test('global lessons: a store that throws on the answer keeps the own rules in the section and lesson_save still says saved', async ($, on) => {
  answering(on, T.ruleAskYes)
  const store = refusing(`rulesSeen:${foreign.pos}`, seen())
  await lessonRig($, on, [], [foreign, own], { store })
  const section = (await rulesSectionOf($))!.text
  expect(section.split('\n')).toHaveLength(2) // the intro and the own rule
  expect(section).toContain('Answer in Ukrainian')
  const r = await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'x', symptom: 'y', cause: 'z', fix: 'f', scope: 'all' })
  expect(r.result).toBe(T.lessonSaved('Action: x\nSymptom: y\nCause: z', { isOn: true, stale: false }))
})

test('recall: a lesson of the other computer that is held here does not reach the model, an accepted one and a plain hit do', async ($, on) => {
  answering(on, undefined)
  const hitOf = (conv: string, pos: number, kind = 'lesson') => ({ conv, parent: conv, ts: '2026-10-21T10:00:00.000Z', kind, pos, snippet: `s${pos}` })
  const hits = [hitOf(foreign.conv, foreign.pos), hitOf('p', foreign.pos, 'owner'), hitOf(RULES_CONV, 3)]
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([foreign, own]) : a[0] === 'recall' ? ran(JSON.stringify({ hits, errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await settle()
  const r = (await recall($, { query: 'x', scope: 'all' })).result as string
  expect(r).not.toContain(`lesson conv=${foreign.conv} pos=${foreign.pos}`)
  expect(r).toContain(`owner conv=p pos=${foreign.pos}`)
  expect(r).toContain('pos=3')
  // Python leaves the held rule out before the limit, so it takes no place of a hit; known in advance, one run
  expect(ofCg(m, 'recall').map(c => c.argv.filter(a => a.startsWith('--hide=')))).toEqual([[`--hide=${foreign.conv}:${foreign.pos}`]])
})

test('recall: a lesson the list does not hold yet is read in before it is judged: a rule of the other computer that came meanwhile stays out', async ($, on) => {
  answering(on, undefined)
  const list: object[] = []
  const hit = { conv: foreign.conv, parent: foreign.conv, ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: foreign.pos, snippet: 'held text' }
  const other = { ...hit, conv: 'lessons-other', pos: 5, snippet: 'other project' } // a lesson of another project: never in the list, never a reason to read it
  const m = await started($, on, a => (a[0] === 'lessons' ? listed(list) : a[0] === 'recall' ? ran(JSON.stringify({ hits: [hit, other], errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  list.push(foreign) // the sync brought it after the last read
  const reads = ofCg(m, 'lessons').length
  expect(((await recall($, { query: 'x', scope: 'all' })).result as string)).not.toContain('held text')
  expect(ofCg(m, 'lessons')).toHaveLength(reads + 1)
  // the rule was judged only after the search: the search runs once more without it, so it gives its place back
  const hidden = `--hide=${foreign.conv}:${foreign.pos}`
  expect(ofCg(m, 'recall').map(c => c.argv.includes(hidden))).toEqual([false, true])
  expect(((await recall($, { query: 'x', scope: 'all' })).result as string)).toContain('other project')
  expect(ofCg(m, 'lessons')).toHaveLength(reads + 1) // the rule is known now and the other lesson is no rule: no more reads
  expect(ofCg(m, 'recall').map(c => c.argv.includes(hidden))).toEqual([false, true, true]) // known now: one run, with it left out
})

test('recall: a rule the list does not know stays hidden when the re-read fails', async ($, on) => {
  answering(on, undefined)
  let isDown = false
  const hit = { conv: foreign.conv, parent: foreign.conv, ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: foreign.pos, snippet: 'held text' }
  const m = await started($, on, a => (a[0] === 'lessons' ? (isDown ? failed('boom') : listed([])) : a[0] === 'recall' ? ran(JSON.stringify({ hits: [hit], errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' }) // a list without the rule
  isDown = true
  expect(((await recall($, { query: 'x', scope: 'all' })).result as string)).not.toContain('held text')
  expect(ofCg(m, 'recall').map(c => c.argv.includes(`--hide=${foreign.conv}:${foreign.pos}`))).toEqual([false, true]) // closed on doubt: once more without it, no more
})

test('recall: two rules of the other computer that came meanwhile both give their place back, the second run hides what the re-read holds', async ($, on) => {
  answering(on, undefined)
  const second = { ...foreign, pos: foreign.pos + 10 }
  const list: object[] = []
  const hitOf = (conv: string, pos: number, kind: string, snippet: string) => ({ conv, parent: conv, ts: '2026-10-21T10:00:00.000Z', kind, pos, snippet })
  const all = [hitOf(foreign.conv, foreign.pos, 'lesson', 'held one'), hitOf(second.conv, second.pos, 'lesson', 'held two'), hitOf('p', 9, 'owner', 'plain hit')]
  const limited = (a: string[]) => all.filter(h => !a.includes(`--hide=${h.conv}:${h.pos}`)).slice(0, 1) // Python with --limit 1
  const m = await started($, on, a => (a[0] === 'lessons' ? listed(list) : a[0] === 'recall' ? ran(JSON.stringify({ hits: limited(a), errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  list.push(foreign, second) // one sync brought both, neither answered
  const r = (await recall($, { query: 'x', scope: 'all', limit: 1 })).result as string
  expect(r).toContain('plain hit')
  expect(r).not.toContain('held')
  const hides = ofCg(m, 'recall').map(c => c.argv.filter(a => a.startsWith('--hide=')).sort())
  expect(hides).toEqual([[], [`--hide=${foreign.conv}:${foreign.pos}`, `--hide=${second.conv}:${second.pos}`].sort()])
})

test('recall: a held lesson of an open share is left out by its record, and the next search leaves it out at once until the Yes', async ($, on) => {
  answering(on, undefined)
  const open = { conv: 'lessons-other', parent: 'lessons-other', ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: 5, snippet: 'open text', open: true, hash: 'ab12', id: 77 }
  const plain = { conv: 'p', parent: 'p', ts: '2026-10-21T10:00:00.000Z', kind: 'owner', pos: 9, snippet: 'plain hit' }
  const limited = (a: string[]) => [open, plain].filter(h => !(h === open && a.includes('--hide-row=77:ab12:lessons-other'))).slice(0, 1)
  const store = seen()
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([]) : a[0] === 'recall' ? ran(JSON.stringify({ hits: limited(a), errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, store)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  const search = async () => (await recall($, { query: 'x', scope: 'all', limit: 1 })).result as string
  expect(await search()).toContain('plain hit')
  // by its rowid and text, not by conv:pos: a copy of ours at that key is no held lesson
  expect(ofCg(m, 'recall').map(c => c.argv.filter(a => a.startsWith('--hide')))).toEqual([[], ['--hide-row=77:ab12:lessons-other']])
  expect(ofCg(m, 'recall').map(c => c.argv.includes('--no-update'))).toEqual([false, true]) // a re-run does not read the transcripts again
  expect(await search()).toContain('plain hit')
  expect(ofCg(m, 'recall')).toHaveLength(3) // remembered: one run
  store.set('rulesSeen:lessons-other:ab12', true) // the owner's Yes
  expect(await search()).toContain('open text')
  expect(ofCg(m, 'recall').at(-1)!.argv.some(a => a.startsWith('--hide'))).toBe(false)
})

test('recall: a held rule past the argv cap that takes a place is moved up and the search runs once more without it', async ($, on) => {
  answering(on, undefined)
  const many = Array.from({ length: HIDE_MAX + 1 }, (_, i) => ({ ...foreign, pos: 1000 + i })) // all held; the first is cut from argv
  const hitOf = (conv: string, pos: number, kind: string, snippet: string) => ({ conv, parent: conv, ts: '2026-10-21T10:00:00.000Z', kind, pos, snippet })
  const all = [hitOf(many[0]!.conv, many[0]!.pos, 'lesson', 'held one'), hitOf('p', 9, 'owner', 'plain hit')]
  const limited = (a: string[]) => all.filter(h => !a.includes(`--hide=${h.conv}:${h.pos}`)).slice(0, 1)
  const m = await started($, on, a => (a[0] === 'lessons' ? listed(many) : a[0] === 'recall' ? ran(JSON.stringify({ hits: limited(a), errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await settle()
  expect((await recall($, { query: 'x', scope: 'all', limit: 1 })).result as string).toContain('plain hit')
  const first = `--hide=${many[0]!.conv}:${many[0]!.pos}`
  expect(ofCg(m, 'recall').map(c => [c.argv.filter(a => a.startsWith('--hide=')).length, c.argv.includes(first)])).toEqual([[HIDE_MAX, false], [HIDE_MAX, true]])
})

test('recall: a held record Python reports gone is forgotten, three runs at most, a failed re-run keeps the run before, words only after a run without vectors', async ($, on) => {
  answering(on, undefined)
  const openOf = (id: number) => ({ conv: 'lessons-other', parent: 'lessons-other', ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: id, snippet: `open ${id}`, open: true, hash: 'ab12', id })
  const plain = { conv: 'p', parent: 'p', ts: '2026-10-21T10:00:00.000Z', kind: 'owner', pos: 9, snippet: 'plain hit' }
  let mode = 'endless'
  const answer = (a: string[]) => {
    const n = ofCgRuns.length
    if (mode === 'fail' && a.includes('--no-update')) return failed('boom')
    const rows = a.filter(x => x.startsWith('--hide-row=')).map(x => x.slice('--hide-row='.length))
    const vector = mode === 'novec' ? 'Ollama down' : 'ok'
    return ran(JSON.stringify({ hits: mode === 'plain' ? [plain] : [openOf(100 + n), plain].slice(0, mode === 'fail' ? 2 : 1), errors: [], vector, gone: mode === 'plain' ? rows : [] }))
  }
  const ofCgRuns: string[][] = []
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([]) : a[0] === 'recall' ? (ofCgRuns.push(a), answer(a)) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  const search = async () => (await recall($, { query: 'x', scope: 'all', limit: 1 })).result as string
  await search() // every run brings the next held lesson: it stops at three
  expect(ofCg(m, 'recall')).toHaveLength(3)
  mode = 'plain' // Python reports the remembered records gone (forgotten, or a rebuilt index): passed once, then no more
  expect(await search()).toContain('plain hit')
  const after = ofCg(m, 'recall').length
  expect(ofCg(m, 'recall').at(-1)!.argv.filter(a => a.startsWith('--hide-row='))).toHaveLength(3)
  await search()
  expect(ofCg(m, 'recall')).toHaveLength(after + 1)
  expect(ofCg(m, 'recall').at(-1)!.argv.some(a => a.startsWith('--hide-row='))).toBe(false)
  mode = 'fail' // the re-run fails: the first run's hits stand, the held one still out
  const kept = await search()
  expect(kept).toContain('plain hit')
  expect(kept).not.toContain('open 10')
  mode = 'novec' // a first run without vectors: the re-run searches the words only and the model reads the first run's cause
  const words = await search()
  expect(ofCg(m, 'recall').at(-1)!.argv).toContain('--words-only')
  expect(words).toContain(T.vectorOff('Ollama down'))
})

test('recall_more: a held rule of the other computer is no neighbour row, an accepted one and a plain row are', async ($, on) => {
  answering(on, undefined)
  const row = (kind: string, pos: number, text: string) => ({ ts: '2026-10-21T10:00:00.000Z', kind, pos, text })
  const accepted = { ...foreign, pos: 4 }
  const rows = [row('lesson', foreign.pos, 'held text'), row('owner', foreign.pos, 'plain text'), row('lesson', own.pos, 'own text'), row('lesson', accepted.pos, 'accepted text')]
  const store = seen()
  store.set(`rulesSeen:${accepted.pos}`, true)
  await started($, on, a => (a[0] === 'lessons' ? listed([foreign, own, accepted]) : a[0] === 'expand' ? ran(JSON.stringify({ rows })) : ran('{}')), [], undefined, {}, undefined, store)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await settle()
  const r = (await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: foreign.conv, pos: 5 })).result as string
  expect(r).not.toContain('held text')
  expect(['plain text', 'own text', 'accepted text'].every(t => r.includes(t))).toBe(true)
})

test('recall_more: a held lesson of another project is no neighbour row until Yes', async ($, on) => {
  answering(on, undefined)
  const row = (kind: string, pos: number, text: string, open = false) => ({ ts: '2026-10-21T10:00:00.000Z', kind, pos, text, open, hash: `h${pos}` })
  const rows = [row('lesson', 5, 'held other', true), row('lesson', 6, 'plain other')]
  await started($, on, a => (a[0] === 'lessons' ? listed([]) : a[0] === 'expand' ? ran(JSON.stringify({ rows })) : ran('{}')), [], undefined, {}, undefined, seen())
  const r = (await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: 'lessons-other', pos: 6, scope: 'all' })).result as string
  expect(r).not.toContain('held other')
  expect(r).toContain('plain other')
})

test('recall and recall_more: a held lesson of an open share in the list hides by its record, a copy of ours at the same conv:pos is shown', async ($, on) => {
  answering(on, undefined)
  const held = { ...lesson, id: 41, hash: 'abc123', from: 'PC-2', open: true } // read from an open share, no answer
  const ours = { ...lesson, id: 42, hash: 'def456' } // our own lesson at the same conv:pos (an old open row beside it)
  const hitOf = (l: typeof held | typeof ours, snippet: string) => ({ conv: l.conv, parent: l.conv, ts: l.ts, kind: 'lesson', pos: l.pos, snippet, open: l === held, hash: l.hash, id: l.id })
  const rowOf = (l: typeof held | typeof ours, text: string) => ({ ts: l.ts, kind: 'lesson', pos: l.pos, text, open: l === held, hash: l.hash })
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([held, ours]) : a[0] === 'recall' ? ran(JSON.stringify({ hits: [hitOf(held, 'held text'), hitOf(ours, 'our text')], errors: [], vector: 'ok' })) : a[0] === 'expand' ? ran(JSON.stringify({ rows: [rowOf(held, 'held row'), rowOf(ours, 'our row')] })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await settle()
  const r = (await recall($, { query: 'x' })).result as string
  expect(r).toContain('our text')
  expect(r).not.toContain('held text')
  // Python is told the record, not the key, which would hide our copy too; known in advance, one run
  expect(ofCg(m, 'recall').map(c => c.argv.filter(a => a.startsWith('--hide')))).toEqual([[`--hide-row=41:abc123:${lesson.conv}`]])
  const more = (await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: lesson.conv, pos: lesson.pos })).result as string
  expect(more).toContain('our row')
  expect(more).not.toContain('held row')
})

test('recall: another record at the key of a held open rule of the list is read in and judged: a sealed rule of the other computer stays out', async ($, on) => {
  answering(on, undefined)
  const openRule = { ...foreign, id: 51, hash: 'aa11', open: true } // held: read from an open share, no answer
  const sealed = { ...foreign, id: 52, hash: 'bb22' } // the other computer's rule at the same pos, synced since the last read
  const list: object[] = [openRule]
  const hitOf = (l: typeof sealed, snippet: string, open: boolean) => ({ conv: l.conv, parent: l.conv, ts: l.ts, kind: 'lesson', pos: l.pos, snippet, open, hash: l.hash, id: l.id })
  const hits = [hitOf(sealed, 'sealed text', false), { conv: 'p', parent: 'p', ts: '2026-10-21T10:00:00.000Z', kind: 'owner', pos: 9, snippet: 'plain hit' }]
  const m = await started($, on, a => (a[0] === 'lessons' ? listed(list) : a[0] === 'recall' ? ran(JSON.stringify({ hits, errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await settle()
  list.push(sealed)
  const reads = ofCg(m, 'lessons').length
  const r = (await recall($, { query: 'x', scope: 'all' })).result as string
  expect(r).not.toContain('sealed text')
  expect(r).toContain('plain hit')
  expect(ofCg(m, 'lessons').length).toBeGreaterThan(reads) // not taken for the listed open rule: read in
})

test('recall: a held row cg.py would refuse goes by its key when the key fits, and starts no re-run when neither fits', async ($, on) => {
  answering(on, undefined)
  let hash = 'not hex' // the row cannot be named, the key can
  const openAt = (conv: string, snippet: string) => ({ conv, parent: conv, ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: 5, snippet, open: true, hash, id: 77 })
  const plain = { conv: 'p', parent: 'p', ts: '2026-10-21T10:00:00.000Z', kind: 'owner', pos: 9, snippet: 'plain hit' }
  let conv = 'c'.repeat(40)
  const limited = (a: string[]) => [openAt(conv, 'held text'), plain].filter(h => !a.includes(`--hide=${h.conv}:${h.pos}`)).slice(0, 1)
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([]) : a[0] === 'recall' ? ran(JSON.stringify({ hits: limited(a), errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  expect((await recall($, { query: 'x', scope: 'all', limit: 1 })).result as string).toContain('plain hit')
  expect(ofCg(m, 'recall').map(c => c.argv.filter(a => a.startsWith('--hide')))).toEqual([[], [`--hide=${conv}:5`]])
  conv = 'd'.repeat(41) // neither fits (one conv limit for both): hidden after the search, and no futile second run
  hash = 'a'.repeat(40)
  const before = ofCg(m, 'recall').length
  expect((await recall($, { query: 'x', scope: 'all', limit: 1 })).result as string).not.toContain('held text')
  expect(ofCg(m, 'recall')).toHaveLength(before + 1)
})

test('recall: an open record with an empty conv is never passed to cg.py, which would refuse every later search (review 0.14 R3 #3)', async ($, on) => {
  answering(on, undefined)
  const planted = { conv: '', parent: '', ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: 0, snippet: 'planted text', open: true, hash: 'ab12', id: 77 }
  const plain = { conv: 'p', parent: 'p', ts: '2026-10-21T10:00:00.000Z', kind: 'owner', pos: 9, snippet: 'plain hit' }
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([]) : a[0] === 'recall' ? ran(JSON.stringify({ hits: [planted, plain], errors: [], vector: 'ok' })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  for (let i = 0; i < 2; i++) expect((await recall($, { query: 'x', scope: 'all' })).result as string).not.toContain('planted text')
  expect(ofCg(m, 'recall').flatMap(c => c.argv.filter(a => a.startsWith('--hide')))).toEqual([])
  expect(ofCg(m, 'recall')).toHaveLength(2) // nothing passable to re-run for
})

test('recall: a gone row of a stale list entry does not forget the remembered record with the same rowid', async ($, on) => {
  answering(on, undefined)
  const open = { conv: 'lessons-other', parent: 'lessons-other', ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: 5, snippet: 'open text', open: true, hash: 'ab12', id: 77 }
  const plain = { conv: 'p', parent: 'p', ts: '2026-10-21T10:00:00.000Z', kind: 'owner', pos: 9, snippet: 'plain hit' }
  const list: object[] = []
  const stale = { ...lesson, id: 77, hash: 'cd34', conv: 'lessons-other', pos: 5, from: 'PC-2', open: true } // the list's older text at that rowid
  const answer = (a: string[]) => {
    const rows = a.filter(x => x.startsWith('--hide-row=')).map(x => x.slice('--hide-row='.length))
    const hits = [open, plain].filter(h => !(h === open && rows.includes('77:ab12:lessons-other'))).slice(0, 1)
    return ran(JSON.stringify({ hits, errors: [], vector: 'ok', gone: rows.filter(r => r === '77:cd34:lessons-other') }))
  }
  const m = await started($, on, a => (a[0] === 'lessons' ? listed(list) : a[0] === 'recall' ? answer(a) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  expect((await recall($, { query: 'x', scope: 'all', limit: 1 })).result as string).toContain('plain hit') // remembered by its record
  list.push(stale)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await settle()
  expect((await recall($, { query: 'x', scope: 'all', limit: 1 })).result as string).toContain('plain hit') // Python reports the stale row gone
  expect((await recall($, { query: 'x', scope: 'all', limit: 1 })).result as string).toContain('plain hit')
  expect(ofCg(m, 'recall').at(-1)!.argv).toContain('--hide-row=77:ab12:lessons-other') // still remembered
})

test('held share: a lesson cut in the dialog says so and how long it is, one that fits is whole', async ($, on) => {
  const asked = answering(on, undefined)
  const long = { ...opened, id: 100, pos: 10, hash: 'hl', text: `Action: ${'a'.repeat(1600)}` }
  const short = { ...opened, id: 101, pos: 11, hash: 'hs', text: `Action: ${'b'.repeat(500)}` }
  await lessonRig($, on, [], [long, short], { store: seen() })
  await settle()
  expect(asked[0]).toContain(`${'a'.repeat(1492)}…(${long.text.length})`) // 1500 of the stored text, as recall_more reads it
  expect(asked[0]).toContain(`${'b'.repeat(500)}`)
  expect(asked[0]).not.toContain(`${'b'.repeat(500)}…`)
})

test('recall_more: a lesson row of the rules that the list does not hold is hidden, also when the re-read fails', async ($, on) => {
  answering(on, undefined)
  const list: object[] = []
  let isDown = false
  const rows = [{ ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: foreign.pos, text: 'held text' }]
  const m = await started($, on, a => (a[0] === 'lessons' ? (isDown ? failed('boom') : listed(list)) : a[0] === 'expand' ? ran(JSON.stringify({ rows })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  list.push(foreign) // the sync brought it after the last read
  const reads = ofCg(m, 'lessons').length
  expect((await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: foreign.conv, pos: 5 })).result as string).not.toContain('held text')
  expect(ofCg(m, 'lessons')).toHaveLength(reads + 1)
})

test('recall_more: a rule the list does not know stays hidden when the re-read fails', async ($, on) => {
  answering(on, undefined)
  let isDown = false
  const rows = [{ ts: '2026-10-21T10:00:00.000Z', kind: 'lesson', pos: foreign.pos, text: 'held text' }]
  await started($, on, a => (a[0] === 'lessons' ? (isDown ? failed('boom') : listed([])) : a[0] === 'expand' ? ran(JSON.stringify({ rows })) : ran('{}')), [], undefined, {}, undefined, seen())
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' }) // a list without the rule
  isDown = true
  expect((await $.tool.call({ tool: 'mcp__alethite__recall_more', conv: foreign.conv, pos: 5 })).result as string).not.toContain('held text')
})

test('rules section: a failed re-read does not mark the list fresh, the next new chat reads again', async ($, on) => {
  on('prompt.compose', () => ({ sections: [] }))
  let isDown = false
  const m = await started($, on, a => (a[0] === 'lessons' ? (isDown ? failed('boom') : listed([])) : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  m.store.set('rulesRev', 10_000_000_001) // newer than the list read, older than the failed one: only a stamped failure would hide it
  await m.clock.advance(1000)
  isDown = true
  await rulesSectionOf($)
  const reads = ofCg(m, 'lessons').length
  ids.now = 'next'
  await rulesSectionOf($)
  expect(ofCg(m, 'lessons')).toHaveLength(reads + 1)
})

test('rules section: a rule changed in another window reaches the next new chat, and no change means no read', async ($, on) => {
  const list: object[] = []
  const { m } = await lessonRig($, on, [], list)
  expect(await rulesSectionOf($)).toBeUndefined()
  list.push(rule) // saved in another window: it set rulesRev, but this window's list is up to 10 minutes old
  const reads = ofCg(m, 'lessons').length
  ids.now = 'other'
  expect(await rulesSectionOf($)).toBeUndefined() // no rulesRev: no read, the list as it was
  expect(ofCg(m, 'lessons')).toHaveLength(reads)
  m.store.set('rulesRev', Number.MAX_SAFE_INTEGER)
  ids.now = 'third'
  expect((await rulesSectionOf($))?.text).toBe(rulesText())
  expect(ofCg(m, 'lessons')).toHaveLength(reads + 1)
})

test('rulesRev is set by a rule saved for all projects and a forget of a rule', async ($, on) => {
  answering(on, T.ruleAskYes)
  const { m } = await lessonRig($, on, [], [ruleA, ruleB])
  const rev = () => m.store.get('rulesRev')
  expect(rev()).toBeUndefined()
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: `forget ${ruleA.pos}` })
  expect(typeof rev()).toBe('number')
  m.store.delete('rulesRev')
  await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'x', symptom: 'y', cause: 'z', fix: 'f', scope: 'all' })
  expect(typeof rev()).toBe('number')
})

test('rulesRev is set by the answer to a rule of the other computer', async ($, on) => {
  answering(on, T.ruleSyncYes)
  const { m } = await lessonRig($, on, [], [foreign], { store: seen() })
  await settle()
  expect(typeof m.store.get('rulesRev')).toBe('number')
})

test('rulesRev is not set by a No to a rule of the other computer, an order or a forget of a held rule', async ($, on) => {
  answering(on, T.ruleAskNo)
  const { m } = await lessonRig($, on, [], [ruleA, ruleB, foreign], { store: seen() })
  await settle()
  expect(m.store.get(`rulesSeen:${foreign.pos}`)).toBe(false)
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: 'order 2 1' })
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: `forget ${foreign.pos}` })
  expect(m.store.get('rulesRev')).toBeUndefined()
})

// ---- the owner's order of the rules ----
const ruleA = { ...rule, id: 21, pos: 11, ts: '2026-10-21T10:00:00.000Z', fix: 'Rule A' }
const ruleB = { ...rule, id: 22, pos: 12, ts: '2026-10-22T10:00:00.000Z', fix: 'Rule B' }
const ruleLines = async ($: any) => ((await rulesSectionOf($))?.text ?? '').split('\n').filter((l: string) => l.startsWith('- '))

test('rules order: the section carries every rule, even 5 x 300 chars, oldest first without an order', async ($, on) => {
  const long = [1, 2, 3, 4, 5].map(i => ({ ...rule, id: 30 + i, pos: 20 + i, ts: `2026-10-2${i}T10:00:00.000Z`, fix: `${i}`.repeat(300) }))
  await lessonRig($, on, [], long)
  expect(await ruleLines($)).toEqual(long.map(l => `- ${l.fix}`))
})

test('rules order: /al-lessons order 2 1 stores the pos and shows the list; the section follows it, and a changed order or a new rule waits for the next chat', async ($, on) => {
  const list: object[] = [ruleA, ruleB]
  const { m } = await lessonRig($, on, [], list)
  const text = (await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: 'order 2 1' })).text as string
  expect(m.store.get('rulesOrder')).toEqual([12, 11])
  expect(text.startsWith(`${T.rulesOrdered}\n\n`)).toBe(true)
  expect(text.indexOf('Rule B')).toBeLessThan(text.indexOf('Rule A'))
  expect(await rulesSectionOf($)).toEqual({ id: 'alethite:rules', text: rulesSection(['Rule B', 'Rule A']), scope: 'session' })
  list.push({ ...rule, id: 23, pos: 13, ts: '2026-10-23T10:00:00.000Z', fix: 'Rule C' })
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: 'order 2 1 3' })
  expect(await ruleLines($)).toEqual(['- Rule B', '- Rule A']) // this chat keeps its text
  ids.now = 'other'
  expect(await ruleLines($)).toEqual(['- Rule A', '- Rule B', '- Rule C']) // 2 1 3 turned B, A, C into A, B, C
})

test('rules order: garbage leaves rulesOrder alone and answers with the refusal and the list', async ($, on) => {
  const { m } = await lessonRig($, on, [], [ruleA, ruleB])
  for (const args of ['order 1 1', 'order', 'order 0 2', 'order 1 x', 'order 1 2 3']) {
    const text = (await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args })).text as string
    expect(text.startsWith(`${T.rulesOrderBad(2)}\n\n`)).toBe(true)
    expect(text).toContain('Rule A')
  }
  expect(m.store.has('rulesOrder')).toBe(false)
})

const sectionWith = async ($: any, on: any, store: Map<string, unknown>) => {
  await lessonRig($, on, [], [ruleB, ruleA], { store })
  expect(await ruleLines($)).toEqual(['- Rule A', '- Rule B'])
}

test('rules order: a store that throws on rulesOrder still gives every rule oldest first', async ($, on) => sectionWith($, on, refusing('rulesOrder')))
test('rules order: a rulesOrder that is junk gives every rule oldest first', async ($, on) => sectionWith($, on, new Map<string, unknown>([['rulesOrder', 'x']])))
test('rules order: a rulesOrder with a non-number in it gives every rule oldest first', async ($, on) => sectionWith($, on, new Map<string, unknown>([['rulesOrder', [12, 'a']]])))

test('rules section: a store read that failed gives a text that is not fixed; the next compose has the accepted rule', async ($, on) => {
  const store = refusing(`rulesSeen:${foreign.pos}`, seen())
  store.set(`rulesSeen:${foreign.pos}`, true)
  await lessonRig($, on, [], [foreign, { ...own, fix: 'Own rule' }], { store })
  expect((await rulesSectionOf($))?.text).toBe(rulesSection(['Own rule']))
  store.isBroken = false
  expect((await rulesSectionOf($))?.text).toBe(rulesSection(['Own rule', 'Answer in Ukrainian']))
  store.isBroken = true
  expect((await rulesSectionOf($))?.text).toBe(rulesSection(['Own rule', 'Answer in Ukrainian'])) // now fixed
})

test('rules section: the compose waits for the old answers of the other computer\'s rules to be carried over', async ($, on) => {
  on('prompt.compose', () => ({ sections: [] }))
  await started($, on, a => (a[0] === 'lessons' ? listed([foreign]) : ran('{}')), [], undefined, {}, undefined, new Map<string, unknown>([['rulesSeen', [foreign.pos]]]))
  expect((await rulesSectionOf($))?.text).toBe(rulesText())
})

test('rules section: a read of an earlier session.start that fails late does not drop the newer one', async ($, on) => {
  const reads: ((fail: boolean) => void)[] = []
  on('prompt.compose', () => ({ sections: [] }))
  const m = await started($, on, a => (a[0] === 'lessons' ? new Promise(r => reads.push(fail => r(fail ? failed('late') : listed([rule])))) : ran('{}')))
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  await settle()
  const asked = ofCg(m, 'lessons').length
  reads[0]!(true) // the first one fails, the second is the one in force
  await settle()
  const section = rulesSectionOf($)
  await settle()
  reads[1]!(false)
  expect((await section)?.text).toBe(rulesText())
  expect(ofCg(m, 'lessons')).toHaveLength(asked) // no third read
})

test('/al-health shows the rules line: how many, and what they take in the system prompt', async ($, on) => {
  await lessonRig($, on, [], [rule])
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain(T.healthRules(1, tokensOf(rulesText().length), true))
  expect(text).toContain(T.healthLessons(0, 0, 0, 0, true))
})

test('/al-health: a rule not accepted here is not counted', async ($, on) => {
  answering(on, undefined)
  await lessonRig($, on, [], [foreign], { store: seen() })
  await settle()
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).not.toContain(T.healthRules(1, 0, true))
  expect(text).toContain(T.healthLessons(0, 0, 0, 0, true))
})

test('/al-health: with lessons off the rules line says so', { options: { lessons: false } }, async ($, on) => {
  await lessonRig($, on, [], [rule])
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain(T.healthRules(1, 0, false))
})

// ---- the background job (stage 4) ----
const lastRun = { at: '2026-10-20T10:00:00Z', index: { rows: 3, errors: 0 }, embed: { skipped: 'battery' }, sync: { pushed: 2, pulled: 5, errors: 1 }, errors: [{ where: 'sync', error: 'batch 4 is broken' }] }

test('/al-job: on and off go to cg.py with the minutes; the state shows the last run; anything else, how to ask', async ($, on) => {
  const m = await started($, on, a =>
    a[0] !== 'job' ? ran('{}') : a[1] === 'install' ? ran(JSON.stringify({ installed: true, minutes: Number(a[3]) })) : a[1] === 'remove' ? ran('{"installed":false}') : ran(JSON.stringify({ supported: true, minutes: 30, last: lastRun })),
  )
  const run = async (args: string) => (await ($ as any).command.run(typedCmd('al-job', args))).text
  expect(await run('on')).toBe(T.cgJobOn(30))
  expect(await run('on 15')).toBe(T.cgJobOn(15))
  expect(await run('off')).toBe(T.cgJobOff)
  expect((await run('')).split('\n')).toEqual([
    T.cgJobState(30),
    T.jobLast(new Date(lastRun.at).toLocaleString(T.locale), [T.jobIndex(3), T.jobOnBattery, T.jobSync(2, 5)].join(', '), 1),
    T.jobError('sync', 'batch 4 is broken'),
  ])
  expect(await run('on soon')).toBe(T.cgJobUsage)
  expect(ofCg(m, 'job').map(r => r.argv)).toEqual([['job', 'install', '--minutes', '30'], ['job', 'install', '--minutes', '15'], ['job', 'remove'], ['job', 'status']])
})

test('/al-job: a task switched off by hand is not said to be on', async ($, on) => {
  await started($, on, a => (a[0] === 'job' ? ran('{"supported":true,"minutes":30,"off":true,"last":null}') : ran('{}')))
  expect((await ($ as any).command.run(typedCmd('al-job', ''))).text).toBe([T.cgJobSwitchedOff, T.jobNever].join('\n'))
})

test('/al-job: not on this system, said plainly; a failure is a toast', async ($, on) => {
  const m = await started($, on, a => (a[0] !== 'job' ? ran('{}') : a[1] === 'status' ? ran(JSON.stringify({ supported: false, minutes: null, last: null })) : failed('ValueError: the background job is for Windows for now')))
  expect((await ($ as any).command.run(typedCmd('al-job', ''))).text).toBe([T.cgJobState(null), T.jobNever].join('\n'))
  expect((await ($ as any).command.run(typedCmd('al-job', 'on'))).text).toBe(T.cmdFailed('al-job', 'ValueError: the background job is for Windows for now'))
  expect(m.toasts).toEqual([T.toast(T.failed('al-job', 'ValueError: the background job is for Windows for now'))])
})

test('/al-health: the background job\'s last run', async ($, on) => {
  wire(on, [], () => ({ value: { context: { window: 1_000_000 }, rateLimits: [] } }), (_, e) =>
    e.argv.includes('status') ? ran(JSON.stringify({ db: 'd', convs: 0, rows: 0, size_mb: 0, job: lastRun })) : noTurn(),
  )
  on('session.root', () => ({ value: 'C:/w' }))
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain(T.jobError('sync', 'batch 4 is broken'))
})

test('lessons: a message with no origin (an engine older than the origin) is the owner\'s', async ($, on) => {
  const { contexts } = await lessonRig($, on)
  await ($ as any).prompt.submit({ text: 'опять 429 на сборке, что делать?', wait: false })
  expect(contexts[0]!.length).toBe(1)
})

// the desktop Code tab is an SDK host: the owner's typing comes as sdk, or as unclassified from a channel the engine cannot attest
for (const kind of ['sdk', 'unclassified']) {
  test(`lessons: a message of origin ${kind} is the owner's, a task notification is not`, async ($, on) => {
    const { m, contexts } = await lessonRig($, on)
    await typed($, 'опять 429 на сборке, что делать?', { origin: { kind: 'task-notification' } })
    expect(ofCg(m, 'lessons-match')).toEqual([])
    await typed($, 'опять 429 на сборке, что делать?', { origin: { kind } })
    expect(contexts.map(c => c.length)).toEqual([0, 1])
  })
}

test('lessons: with three that fit the third comes with the next message, and once all were shown no Python runs', SLOW, async ($, on) => {
  const three = [7, 8, 9].map(id => ({ ...lesson, id, pos: id, text: `Action: a${id}` }))
  const contexts: string[][] = []
  on('prompt.submit', (_: unknown, e: { text: string; context?: readonly string[] }) => (contexts.push([...(e.context ?? [])]), { text: e.text, context: e.context }))
  // cg.py gives the best `--limit` of the three
  const m = await started($, on, a =>
    a[0] === 'lessons' ? listed(three) : a[0] === 'lessons-match' ? ran(JSON.stringify({ lessons: three.slice(0, Number(a[a.indexOf('--limit') + 1])).map(l => ({ ...l, score: 0.8 })), vector: 'ok' })) : ran('{}'),
  )
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  for (let i = 0; i < 3; i++) await typed($, 'опять 429 на сборке, что делать?')
  expect(contexts.map(c => c.length)).toEqual([1, 1, 0])
  expect([/a7.*a8/s.test(contexts[0]![0]!), contexts[1]![0]!.includes('a9'), contexts[1]![0]!.includes('a7')]).toEqual([true, true, false])
  expect(ofCg(m, 'lessons-match').map(r => r.argv[r.argv.indexOf('--limit') + 1])).toEqual(['2', '4']) // the shown ones are asked for too; the third message asks nothing
})

test('lessons: a chat open for long learns of a lesson saved elsewhere, every 10 minutes', SLOW, async ($, on) => {
  const list: object[] = []
  const { m, contexts } = await lessonRig($, on, undefined, list)
  await m.clock.advance(3_000) // the catch-up reads the lessons once more
  await typed($, 'опять 429 на сборке, что делать?')
  list.push(lesson) // another chat saved it
  await m.clock.advance(600_000)
  await typed($, 'опять 429 на сборке, что делать?')
  expect(contexts.map(c => c.length)).toEqual([0, 1])
})

test('lesson_save: a refusal is told as a refused save, not as a failed search', async ($, on) => {
  answering(on, T.runAskYes)
  const m = await started($, on, a => (a[0] === 'lesson-save' ? failed('ValueError: the lesson needs: cause') : ran('{}')))
  const r = await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 's' })
  expect(r).toEqual({ deny: T.lessonSaveFailed('ValueError: the lesson needs: cause') })
  expect(m.toasts).toEqual([T.toast(T.failed('lesson_save', 'ValueError: the lesson needs: cause'))])
})

// ---- encryption (stage 5) ----
const encrypted = { on: true, db: 'sqlcipher', key: 'ok', notes: [] }

test('/al-encrypt: on, join and off point to the window first, wait as long as the host allows and tell how it ended; the folder and both ciphers are the settings', { options: { syncDir: SHARE, shareCipher: 'cryptography', indexCipher: 'efs' } }, async ($, on) => {
  const seen: number[] = [] // the toasts there were when cg.py was started
  const m = await started($, on, a => (a[0] === 'encrypt' ? (seen.push(m.toasts.length), ran(JSON.stringify({ action: a[1], done: a[1] !== 'join', notes: a[1] === 'join' ? ['n1'] : [] }))) : ran('{}')))
  const run = async (args: string) => (await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args })).text
  expect(await run('on')).toBe(T.encryptDone('on'))
  expect(await run('join')).toBe([T.encryptUnfinished, 'n1'].join('\n'))
  expect(await run('off')).toBe(T.encryptDone('off'))
  expect(ofCg(m, 'encrypt')[0]).toEqual({ argv: ['encrypt', 'on', `--sync-dir=${SHARE}`, '--share-cipher=cryptography', '--index-cipher=efs', '--model', 'embeddinggemma'], timeoutMs: 600_000 })
  expect(ofCg(m, 'encrypt').map(r => [r.argv[1], r.timeoutMs])).toEqual([['on', 600_000], ['join', 600_000], ['off', 600_000]])
  expect(seen).toEqual([1, 2, 3])
  expect(m.toasts).toEqual(Array(3).fill(T.toast(T.encryptWindow)))
})

test('/al-encrypt: the state asks no window and shows the health lines; a word it does not know says how to ask and runs nothing', async ($, on) => {
  const m = await started($, on, a => (a[0] === 'encrypt' ? ran(JSON.stringify({ ...encrypted, on: false, db: 'plain', key: 'missing', notes: ['n1'] })) : ran('{}')))
  const run = async (args: string) => (await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args })).text
  expect(await run('')).toBe([T.healthEncryptionOff, 'n1'].join('\n'))
  expect(await run('status')).toBe([T.healthEncryptionOff, 'n1'].join('\n'))
  expect(await run('join now')).toBe(T.cgEncryptUsage)
  expect(ofCg(m, 'encrypt')).toEqual([{ argv: ['encrypt', 'status'], timeoutMs: 120_000 }, { argv: ['encrypt', 'status'], timeoutMs: 120_000 }])
  expect(m.toasts).toEqual([])
})

test('/al-encrypt: cg.py fails: its words in a toast and in the reply (the toast may be gone before it is read), the error kept for /al-health', async ($, on) => {
  const m = await started($, on, a => (a[0] === 'encrypt' ? failed('ValueError: the recovery code is not right') : ran('{}')))
  expect((await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args: 'join' })).text).toBe(T.cmdFailed('al-encrypt', 'ValueError: the recovery code is not right'))
  expect(m.toasts).toEqual([T.toast(T.encryptWindow), T.toast(T.failed('al-encrypt', 'ValueError: the recovery code is not right'))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'al-encrypt', msg: 'ValueError: the recovery code is not right' })
})

test('/al-encrypt: a run the host stopped at its time limit says so and what to do, not that Python did not start; a start failure still says the latter', async ($, on) => {
  let why = 'alethite: $.process.run(python) aborted: still running after 600000ms' // as the engine words it
  const m = await started($, on, a => (a[0] === 'encrypt' ? { deny: why } : ran('{}')))
  const run = async (args: string) => (await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args })).text
  expect(await run('join')).toBe(`al-encrypt join: ${T.encryptTimeout('join')}`)
  expect(m.toasts).toEqual([T.toast(T.encryptWindow), T.toast(T.failed('al-encrypt', T.encryptTimeout('join')))])
  expect(m.toasts[1]).not.toContain('al-encrypt — al-encrypt') // the name once at the head of the toast, not twice
  expect(m.store.get('lastError')).toMatchObject({ where: 'al-encrypt', msg: T.encryptTimeout('join') })
  why = 'failed to start: ENOENT'
  expect(await run('on')).toContain(T.pythonMissing('python'))
  expect(m.toasts.at(-1)).toContain(T.pythonMissing('python'))
})

test('/al-health: the encryption line, from what cg.py status reports', SLOW, async ($, on) => {
  wire(on, [], () => ({ value: { context: { window: 1_000_000 }, rateLimits: [] } }), (_, e) =>
    e.argv.includes('status') ? ran(JSON.stringify({ db: 'd', convs: 0, rows: 0, size_mb: 0, encryption: { ...encrypted, notes: ['n1'] } })) : noTurn(),
  )
  on('session.root', () => ({ value: 'C:/w' }))
  const lines = (await ($ as any).command.run({ command: 'al-health', args: '' })).text.split('\n')
  expect(lines[lines.indexOf(T.healthEncryptionOn('SQLCipher', 'SQLCipher')) + 1]).toBe('n1')
})

// ---- the index folder (/al-index-dir) ----
const moved = { action: 'index-dir', done: true, dir: 'D:/cg', notes: ['the note'] }

test('/al-index-dir: with no path the window opens, with a path it is given; both wait as long as the host allows and tell how it ended', SLOW, async ($, on) => {
  const seen: number[] = [] // the toasts there were when cg.py was started
  const m = await started($, on, a => (a[0] === 'index-dir' ? (seen.push(m.toasts.length), ran(JSON.stringify(a.length === 1 ? { ...moved, done: false, dir: '' } : moved))) : ran('{}')))
  const run = async (args: string) => (await ($ as any).command.run(typedCmd('al-index-dir', args))).text
  expect(await run('')).toBe([T.indexDirUnfinished, 'The note'].join('\n'))
  expect(await run(' "D:/cg" ')).toBe([T.indexDirDone('D:/cg'), 'The note'].join('\n'))
  expect(ofCg(m, 'index-dir')).toEqual([{ argv: ['index-dir'], timeoutMs: 600_000 }, { argv: ['index-dir', '--path=D:/cg'], timeoutMs: 600_000 }])
  expect(seen).toEqual([1, 1]) // the window is announced for the run without a path only
  expect(m.toasts).toEqual([T.toast(T.indexDirWindow)])
})

test('/al-index-dir: a refusal of cg.py is in the reply with its reason, in a toast and kept for /al-health', SLOW, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'index-dir' ? failed('ValueError: D:/cg is not on a local disk. Nothing was changed') : ran('{}')))
  expect((await ($ as any).command.run(typedCmd('al-index-dir', 'D:/cg'))).text).toBe('al-index-dir: D:/cg is not on a local disk. Nothing was changed')
  expect(m.toasts).toEqual([T.toast(T.failed('al-index-dir', 'ValueError: D:/cg is not on a local disk. Nothing was changed'))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'al-index-dir', msg: 'ValueError: D:/cg is not on a local disk. Nothing was changed' })
})

test('/al-index-dir: a run the host stopped at its time limit says so and what to do; a start failure says Python did not start', SLOW, async ($, on) => {
  let why = 'alethite: $.process.run(python) aborted: still running after 600000ms' // as the engine words it
  const m = await started($, on, a => (a[0] === 'index-dir' ? { deny: why } : ran('{}')))
  const run = async () => (await ($ as any).command.run(typedCmd('al-index-dir', ''))).text
  expect(await run()).toBe(`al-index-dir: ${T.indexDirTimeout}`)
  expect(m.toasts).toEqual([T.toast(T.indexDirWindow), T.toast(T.failed('al-index-dir', T.indexDirTimeout))])
  expect(m.store.get('lastError')).toMatchObject({ where: 'al-index-dir', msg: T.indexDirTimeout })
  why = 'failed to start: ENOENT'
  expect(await run()).toContain(T.pythonMissing('python'))
})

test('index notice: any answer of cg.py that carries one gives a toast when it differs from the last one shown, and an answer with none forgets it', async ($, on) => {
  let notice: string | undefined = 'the index of the test is not in D:/one'
  // every answer carries the notice, status and savings too: the band's background calls (refreshInfo, after /al-index) raise index-notice toasts like any other call
  const says = (body: object) => ran(JSON.stringify({ ...body, index_notice: notice }))
  const m = await started($, on, a => says({ ...(a[0] === 'index' && { files: 0, rows: 0, convs: 0, seconds: 0, errors: [] }) }), [], undefined, {}, () => says({ tokens: null, at: null }))
  const index = () => ($ as any).command.run({ command: 'al-index', args: '' })
  await index()
  await index()
  expect(m.toasts).toEqual([T.toast(notice!)])
  const first = notice!
  notice = 'a merge of the test happened in D:/two'
  await index()
  await index()
  expect(m.toasts).toEqual([T.toast(first), T.toast(notice)])
  notice = undefined // the folder is back and nothing is said: a second outage with the very first text is news again
  await index()
  notice = first
  await index()
  expect(m.toasts).toEqual([T.toast(first), T.toast('a merge of the test happened in D:/two'), T.toast(first)])
})

test('index problem: an answer with one puts a warning on the status line, every owner prompt toasts it and asks again, an answer without it clears both', async ($, on) => {
  let problem = 'the index folder D:/one is not available and C: has only 1 GB free'
  on('prompt.submit', (_: unknown, e: { text: string }) => ({ text: e.text }))
  const statuses: (string | undefined)[] = []
  const says = (body: object) => ran(JSON.stringify({ ...body, ...(problem ? { index_problem: problem } : {}) })) // every answer of cg.py carries it while it lasts
  const m = await started($, on, () => says({}), statuses, undefined, {}, () => says({ tokens: 1, at: null, model: 'm' }))
  const lastTurns = () => ofCg(m, 'last-turn').length
  expect(statuses.at(-1)).toBe(`${T.ctx('512k', T.cacheUnknown)} · ${T.indexProblemStatus}`) // the start asked last-turn: the warning stands beside the token line
  const asked = lastTurns()
  await typed($, 'сообщение от другого плагина', { origin: { kind: 'plugin', name: 'x' } }) // not the owner's
  await typed($, 'a meta prompt', { isMeta: true })
  expect([lastTurns() - asked, m.toasts]).toEqual([0, []])
  await typed($, 'a message of the owner')
  await typed($, 'a message of the owner')
  expect(lastTurns() - asked).toBe(2) // asked on each prompt, with the 8 s a prompt can spare
  expect(ofCg(m, 'last-turn').at(-1)!.timeoutMs).toBe(8_000)
  expect(m.toasts).toEqual(Array(2).fill(T.toast(problem))) // and said again each time
  problem = ''
  await typed($, 'a message of the owner')
  expect(m.toasts).toHaveLength(2)
  expect(statuses.at(-1)).toBe(T.ctx('512k', T.cacheUnknown)) // the warning goes with the problem
  await typed($, 'a message of the owner')
  expect(lastTurns() - asked).toBe(3) // a healthy chat pays nothing
  expect(m.toasts).toHaveLength(2)
})

test('index problem: an error answer carries it too, and a check that fails keeps it without holding the prompt', async ($, on) => {
  const problem = 'the settings cannot be read'
  on('prompt.submit', (_: unknown, e: { text: string }) => ({ text: e.text }))
  let lastTurn: () => unknown = noTurn
  let isBroken = false
  const statuses: (string | undefined)[] = []
  const refused = { value: { exitCode: 1, stdout: JSON.stringify({ error: `ValueError: ${problem}`, index_problem: problem }), stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  const m = await started($, on, a => (a[0] === 'index' ? refused : ran('{}')), statuses, () => (isBroken ? { deny: 'boom' } : { value: usage }), {}, () => lastTurn())
  expect(statuses.some(t => t?.includes(T.indexProblemStatus))).toBe(false)
  await settle() // the start's own reads, which answer without a problem, are over before the refusal
  await ($ as any).command.run({ command: 'al-index', args: '' })
  expect(statuses.at(-1)).toBe(`${T.ctx('512k', T.cacheUnknown)} · ${T.indexProblemStatus}`) // the error answer set it
  isBroken = true // a failed refresh puts its error on the status line, and the warning stays beside it
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(statuses.at(-1)!.startsWith(T.statusError(''))).toBe(true)
  expect(statuses.at(-1)!.endsWith(` · ${T.indexProblemStatus}`)).toBe(true)
  lastTurn = () => ({ deny: 'boom' }) // the check itself fails
  m.toasts.length = 0
  await typed($, 'a message of the owner')
  expect(m.toasts).toEqual([T.toast(problem)])
})

test('/al-health: the notes of the index folder follow the index line', async ($, on) => {
  wire(on, [], () => ({ value: { context: { window: 1_000_000 }, rateLimits: [] } }), (_, e) =>
    e.argv.includes('status') ? ran(JSON.stringify({ db: 'd', convs: 0, rows: 0, size_mb: 0, index_dir: { configured: 'D:/cg', fallback: true, notes: ['n1'] } })) : noTurn(),
  )
  on('session.root', () => ({ value: 'C:/w' }))
  const lines = (await ($ as any).command.run({ command: 'al-health', args: '' })).text.split('\n')
  expect(lines[lines.findIndex((l: string) => l.startsWith('Index:')) + 1]).toBe('n1')
})

test('home_notes: each new note of cg.py gives one toast, and /al-health tells all of them right after the index', async ($, on) => {
  let notes: string[] = ['the folder of the test could not be moved: busy']
  const m = await started($, on, a => (a[0] === 'status' ? ran(JSON.stringify({ db: 'd', convs: 0, rows: 0, size_mb: 0, home_notes: notes })) : a[0] === 'index' ? ran(JSON.stringify({ files: 0, rows: 0, convs: 0, seconds: 0, errors: [], home_notes: notes })) : a[0] === 'embed' ? embedded() : ran('{}')))
  const first = notes[0]!
  const run = (command: string) => ($ as any).command.run({ command, args: '' })
  await run('al-index')
  await run('al-index')
  await m.clock.advance(30_000) // the timer asks cg.py again: no new toast
  expect(m.toasts).toEqual([T.toast(first)])
  notes = [first, 'the old folder of the test can be deleted']
  await run('al-index')
  expect(m.toasts).toEqual([T.toast(first), T.toast(notes[1]!)])
  const lines = (await run('al-health')).text.split('\n')
  const at = lines.findIndex((l: string) => l.startsWith('Index:'))
  expect(lines.slice(at + 1, at + 3)).toEqual(notes)
  expect(m.toasts).toHaveLength(2)
})

test('home_notes: /al-health tells the notes of its own status answer, a note that is gone is not told again', async ($, on) => {
  let notes: string[] = ['the folder of the test could not be moved: busy']
  const m = await started($, on, a => (a[0] === 'status' ? ran(JSON.stringify({ db: 'd', convs: 0, rows: 0, size_mb: 0, home_notes: notes })) : ran('{}')))
  const health = async () => (await ($ as any).command.run({ command: 'al-health', args: '' })).text.split('\n')
  expect(await health()).toContain(notes[0])
  notes = []
  expect(await health()).not.toContain('the folder of the test could not be moved: busy')
  expect(m.toasts).toEqual([T.toast('the folder of the test could not be moved: busy')]) // told once, not again
})

test('home_notes: a note beside an error answer is told as well', async ($, on) => {
  const refused = { value: { exitCode: 1, stdout: JSON.stringify({ error: 'boom', home_notes: ['a note beside an error'] }), stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  const m = await started($, on, a => (a[0] === 'index' ? refused : ran('{}')))
  await ($ as any).command.run({ command: 'al-index', args: '' })
  expect(m.toasts).toEqual([T.toast('a note beside an error'), T.toast(T.failed('al-index', 'boom'))])
})

const savingsJson = ran(JSON.stringify({ last: null, worker: { usd: 0, links: 0, calls: 0, lean: { usd: 0, agents: 0 } }, project: null }))

test('band data: status and savings are asked at the start and after /al-sync', { options: { syncDir: SHARE } }, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'savings' ? savingsJson : a[0] === 'sync' ? synced() : a[0] === 'embed' ? embedded() : a[0] === 'index' ? indexed() : ran('{}')))
  await m.clock.advance(3_000)
  const asked = () => [ofCg(m, 'status').length, ofCg(m, 'savings').length]
  expect(ofCg(m, 'savings')[0]!.argv).toEqual(['savings', '--session', 'id', '--cwd', 'C:/w'])
  expect(ofCg(m, 'status')[0]!.argv).toEqual(['status', '--cwd=C:/w'])
  const [s0, v0] = asked()
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-sync', args: '' })
  await m.clock.advance(0) // the refresh is not awaited by the reply
  expect(asked()).toEqual([s0! + 1, v0! + 1])
})

test('band data: a failed savings is noted once, status still arrives', SLOW, async ($, on) => {
  const m = await started($, on, a => (a[0] === 'savings' ? failed('boom') : a[0] === 'embed' ? embedded() : a[0] === 'index' ? indexed() : ran('{}')))
  await m.clock.advance(3_000)
  expect(m.store.get('lastError')).toMatchObject({ where: 'band', msg: 'boom' })
  m.store.delete('lastError')
  await m.clock.advance(600_000)
  expect(ofCg(m, 'savings').length).toBeGreaterThanOrEqual(2)
  expect(ofCg(m, 'status').length).toBeGreaterThanOrEqual(2)
  expect(m.store.get('lastError')).toBeUndefined() // noted once per load
  expect(m.toasts).toEqual([])
})

test("band data: an older lastError in the store does not hide this load's band failure", async ($, on) => {
  const store = new Map<string, unknown>([['lastError', { at: 5, where: 'sync', msg: 'last week' }]])
  const m = await started($, on, a => (a[0] === 'savings' ? failed('boom') : a[0] === 'embed' ? embedded() : a[0] === 'index' ? indexed() : ran('{}')), [], undefined, {}, noTurn, store)
  await m.clock.advance(3_000)
  expect(store.get('lastError')).toMatchObject({ where: 'band', msg: 'boom' })
})

test('band data: both calls failing at once note only the first error', async ($, on) => {
  const m = await started($, on, a => (a[0] === 'savings' ? failed('savings down') : a[0] === 'status' ? failed('status down') : a[0] === 'embed' ? embedded() : a[0] === 'index' ? indexed() : ran('{}')))
  await m.clock.advance(3_000)
  expect(m.store.get('lastError')).toMatchObject({ where: 'band' })
  const first = m.store.get('lastError')
  await m.clock.advance(600_000)
  expect(m.store.get('lastError')).toEqual(first)
})

const worker = { last: null, worker: { usd: 18.7, links: 7, calls: 400, lean: { usd: 0, agents: 0 } }, project: null }
const bandData = async ($: any, on: any, savings: unknown, status: object = { convs: 12, size_mb: 1.5 }, statusAnswer: unknown = ran(JSON.stringify(status))) => {
  const m = await started($, on, a => (a[0] === 'savings' ? savings : a[0] === 'status' ? statusAnswer : a[0] === 'embed' ? embedded() : a[0] === 'index' ? indexed() : ran('{}')))
  await m.clock.advance(3_000)
  return m
}

// cells a drawn element takes across in the terminal: a row Box is its children and its gaps, a column Box its widest child (⏰ is two cells wide)
const cells = (n: any): number => {
  if (typeof n === 'string') return n.length + (n.includes('⏰') ? 1 : 0)
  const kids: number[] = (n.children ?? []).map(cells)
  return n.props?.flexDirection === 'column' ? Math.max(0, ...kids) : kids.reduce((a, b) => a + b, 0) + Number(n.props?.gap ?? 0) * Math.max(0, kids.length - 1)
}
const rowWidth = async (ui: any) => cells(((await ui.drawn()) as unknown as Drawn).children[1]) // the part of the mod, as the engine wraps it
const atColumns = ($: any, bodyColumns: number) => $.ui.mount({ ...(UI as object), props: { ...props, bodyColumns } } as never)

test('narrow terminal keeps one row: the savings drop out first, the row fits', async ($, on) => {
  await bandData($, on, ran(JSON.stringify(worker)))
  const wide = await texts(await atColumns($, 120))
  expect(wide.some((t: string) => t.includes(T.saved('$18.70')))).toBe(true)
  for (const cols of [120, 80, 60]) expect(await rowWidth(await atColumns($, cols))).toBeLessThanOrEqual(cols)
  const narrow = await texts(await atColumns($, 60))
  expect(narrow.some((t: string) => t.includes(T.saved('')))).toBe(false)
  expect(narrow[0]).toBe('🛡')
})

const STALE = new Date(10_000_000_000 - 2 * 3_600_000).toISOString()
test('a stale row fits 60 columns', async ($, on) => {
  wire(on, [], () => ({ value: usage }), () => ran(JSON.stringify({ tokens: 300_000, at: STALE, model: 'm' })))
  await $.command.run(typedCmd('al-band'))
  const ui = await atColumns($, 60)
  expect(await buttons(ui)).toEqual(['launch', 'details'])
  expect(await rowWidth(ui)).toBeLessThanOrEqual(60)
})

for (const [name, at, shown] of [['cold', STALE, ['▱▱▱▱▱▱', T.bandCold]], ['unknown', null, [T.bandCache.unknown]]] as const)
  test(`a ${name} cache row fits one line at 80 columns and keeps its cache token`, async ($, on) => {
    wire(on, [], () => ({ value: usage }), () => ran(JSON.stringify({ tokens: 300_000, at, model: 'm' })))
    await $.command.run(typedCmd('al-band'))
    const ui = await atColumns($, 80)
    expect(await buttons(ui)).toEqual(['launch', 'details'])
    for (const text of shown) expect(await texts(ui)).toContain(text)
    expect(await rowWidth(ui)).toBeLessThanOrEqual(80)
  })

test('the same in Russian: the name shortens to the shield when the buttons leave no room', { options: { language: 'ru' } }, async ($, on) => {
  wire(on, [], () => ({ value: usage }), () => ran(JSON.stringify({ tokens: 300_000, at: STALE, model: 'm' })))
  await $.command.run(typedCmd('al-band'))
  const ui = await atColumns($, 36)
  expect(await buttons(ui)).toEqual(['launch', 'details'])
  expect(await rowWidth(ui)).toBeLessThanOrEqual(36)
  expect((await texts(ui))[0]).toBe('🛡')
})

// cg.py exits 1 with {error, index_problem} for an index it cannot use: status then never answers ok
const refusedStatus = ran('{}')
refusedStatus.value.exitCode = 1
refusedStatus.value.stdout = JSON.stringify({ error: 'ValueError: broken', index_problem: 'broken' })

test('a base alarm stays on the row however narrow; the price goes before it', async ($, on) => {
  await bandData($, on, ran(JSON.stringify(worker)), undefined, refusedStatus)
  const row = async (bodyColumns: number) => (await texts(await atColumns($, bodyColumns))).join(' ')
  expect(await row(120)).toContain(T.baseTrouble)
  expect(await row(60)).toContain(T.baseTrouble)
  expect(await row(60)).not.toContain(T.saved(''))
  const tight = await row(45)
  expect(tight).toContain(T.baseTrouble)
  expect(tight).not.toContain(T.sendHere(''))
  expect(await rowWidth(await atColumns($, 45))).toBeLessThanOrEqual(45)
})

test('an index that cannot be used: the Base column says ? and the alarm is on', async ($, on) => {
  await bandData($, on, ran(JSON.stringify(worker)), undefined, refusedStatus)
  const ui = await $.ui.mount(UI)
  await ui.press({ key: 'details' })
  const all = await texts(ui)
  expect(all).toContain('?')
  expect(all).not.toContain('12')
  expect(all).not.toContain(T.baseConvs)
})

test('savings that cost more are drawn as an error', async ($, on) => {
  await bandData($, on, ran(JSON.stringify({ ...worker, worker: { usd: -2, links: 3, calls: 9, lean: { usd: 0, agents: 0 } } })))
  const dear = (await (await $.ui.mount({ ...(UI as object), props: { ...props, bodyColumns: 140 } } as never)).findAll({ type: 'Text' })).filter((t: { props: { color?: string } }) => t.props.color === 'error')
  expect(dear.map((t: { text: string }) => t.text).join()).toContain(T.dearer('$2.00'))
})

test('Details shows what the chat has spent when the engine says', async ($, on) => {
  wire(on, [], () => ({ value: { ...usage, cost: { usd: 3.2 } } }))
  const ui = await mountBand($)
  await ui.press({ key: 'details' })
  expect(await texts(ui)).toContain('512k')
  expect(await texts(ui)).toContain(T.spent('$3.20'))
})

test('terminal Details at 80 columns: every number of a full data set is drawn, one short line each, A labels', async ($, on) => {
  const full = { last: { usd: 1.24, old_tokens: 303_000, new_tokens: 61_000 }, worker: { usd: 18.7, links: 7, calls: 400, lean: { usd: 2.5, agents: 3 } }, project: { usd: 40.1, links: 17, lean: { usd: 0, agents: 0 } } }
  await bandData($, on, ran(JSON.stringify(full)), { convs: 1539, size_mb: 99.05, vectors: { with_vectors: 19557, total: 19557, failed: 0 }, encryption: { on: true, db: 'efs', key: 'ok' } })
  const ui = await $.ui.mount(UI)
  await ui.press({ key: 'details' })
  const all = await texts(ui)
  for (const n of ['1539', T.upTo('$18.70'), '303k → 61k', T.projectSub(T.upTo('$40.10'), 17), T.leanSub('$2.50', 3), T.baseVectors(19557, 19557), T.colTerm.chat]) expect(all, n).toContain(n)
  expect(all.filter((t: string) => t.includes(' · ') && t !== T.baseSize(99, 'EFS'))).toEqual([])
})

test('the Base column is filled while savings failed', async ($, on) => {
  await bandData($, on, failed('boom'))
  const ui = await $.ui.mount(UI)
  await ui.press({ key: 'details' })
  const all = await texts(ui)
  expect(all).toContain('12')
  expect(all).toContain(T.baseConvs)
  expect(all).toContain('?') // the handoff columns say they do not know
})

// the delayed New worker: a limit at 92% that resets in an hour, so the wait ends 5 minutes after the reset
const NOW = 10_000_000_000
const AT = NOW + 3_600_000 + 300_000
const RESET_MIN = new Date(NOW + 60_000).toISOString() // a reset one minute out: a test that waits for it ticks 12 times, not 130
const AT_MIN = NOW + 60_000 + 300_000
const nearLimit = (resetsAt: string | undefined = new Date(NOW + 3_600_000).toISOString(), percentUsed = 92) => () => ({ value: { ...usage, rateLimits: [{ kind: 'five_hour', percentUsed, resetsAt }] } })
const waitLabel = T.waitingAt(when(new Date(AT).toISOString(), NOW))

// a chat that started, with a draft in the box; its handoff notes whether the wait was already gone
const delayed = async ($: any, on: any, draft = 'продолжаем', store = new Map<string, unknown>(), limit = nearLimit()) => {
  const log: string[] = []
  const gone: boolean[] = []
  const state = box(on, draft, log)
  const m = await started($, on, a => (a[0] === 'handoff' ? (gone.push(!store.has('delayed:id')), ran(JSON.stringify({ text: 'h', path: 'C:/h/id.md' }))) : ran('{}')), [], limit, {}, noTurn, store)
  return { m, log, gone, state, ui: await $.ui.mount(UI) }
}

test('after-reset is offered while a window resets within 5 hours or is near its limit',async ($, on) => {
  wire(on, [], nearLimit())
  const ui = await mountBand($)
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'after', 'cancel'])
  await ui.press({ key: 'after' })
  expect(await buttons(ui)).toEqual(['model', 'model-opus', 'model-sonnet', 'cancel']) // one time: straight to the model
  expect(await texts(ui)).toContain(T.afterReset(when(new Date(AT).toISOString(), NOW)))
})

test('after-reset is offered at low usage too', async ($, on) => {
  wire(on, [], nearLimit(undefined, 50))
  const ui = await mountBand($)
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'after', 'cancel'])
})

test('after-reset is not offered without a reset time', async ($, on) => {
  wire(on, [], () => ({ value: { ...usage, rateLimits: [{ kind: 'five_hour', percentUsed: 92 }] } }))
  const ui = await mountBand($)
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'cancel'])
})

test('a chat with no readings yet still gets After reset from the last reading, kept for all chats', async ($, on) => {
  let answer = nearLimit()
  const store = new Map<string, unknown>()
  wire(on, [], () => answer(), undefined, store)
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(store.get('limits')).toEqual([{ kind: 'five_hour', percentUsed: 92, resetsAt: new Date(NOW + 3_600_000).toISOString() }])
  answer = () => ({ value: { ...usage, rateLimits: [] } }) // a fresh chat after /clear
  ids.now = 'other'
  await ($ as any).command.run({ command: 'al-band', args: '' })
  const ui = await mountBand($)
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'after', 'cancel'])
  expect(store.get('limits')).toHaveLength(1)
})

test('an idle chat with an old reading does not overwrite a newer stored one, and writes nothing when unchanged', async ($, on) => {
  const newer = { kind: 'five_hour', percentUsed: 40, resetsAt: new Date(NOW + 3_600_000).toISOString() }
  let sets = 0
  class Counting extends Map<string, unknown> {
    set(k: string, v: unknown) {
      if (k === 'limits') sets++
      return super.set(k, v)
    }
  }
  const store = new Counting([['limits', [newer]]])
  sets = 0
  wire(on, [], nearLimit(new Date(NOW + 1000).toISOString(), 95), undefined, store) // an older window than the stored one
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(store.get('limits')).toEqual([newer])
  expect(sets).toBe(0)
  const ui = await mountBand($)
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'after', 'cancel'])
})

test('a stored reading whose reset has passed is not used',async ($, on) => {
  const store = new Map<string, unknown>([['limits', [{ kind: 'five_hour', percentUsed: 92, resetsAt: new Date(NOW - 1000).toISOString() }]]])
  wire(on, [], () => ({ value: { ...usage, rateLimits: [] } }), undefined, store)
  const ui = await mountBand($)
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'cancel'])
})

test('after-reset needs a draft and waits', async ($, on) => {
  const { m, state, ui } = await delayed($, on, '')
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'after' })
  await ui.press({ key: 'model' })
  expect(m.toasts).toEqual([T.toast(T.draftEmpty)])
  expect(m.store.has('delayed:id')).toBe(false)

  state.text = 'продолжаем'
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'after' })
  await ui.press({ key: 'model' })
  expect(m.store.get('delayed:id')).toEqual({ at: AT, draft: 'продолжаем' })
  expect(await texts(ui)).toContain(waitLabel)
  expect(await buttons(ui)).toEqual(['cancel-delay', 'details'])
})

// a wait that comes due within a minute: the same paths as the hour-long one in 2-3 ticks of 30 s
const SOON = NOW + 60_000
const soonLabel = T.waitingAt(when(new Date(SOON).toISOString(), NOW))
const dueSoon = () => new Map<string, unknown>([['delayed:id', { at: SOON }]])

test('a wait fires once when due: the key goes before the launch', SLOW, async ($, on) => {
  const { m, log, gone } = await delayed($, on, 'продолжаем', dueSoon())
  await m.clock.advance(SOON - NOW - 30_000)
  expect(log).toEqual([])
  await m.clock.advance(30_000)
  expect(log).toEqual(['/clear', 'submit h' + String.fromCharCode(10, 10) + 'продолжаем'])
  expect(gone).toEqual([true])
  await m.clock.advance(120_000)
  expect(log).toHaveLength(2)
})

test('a wait keeps the draft: sent when the box is empty at its time', SLOW, async ($, on) => {
  const { m, log } = await delayed($, on, '', new Map<string, unknown>([['delayed:id', { at: SOON, draft: 'продолжаем' }]]))
  await m.clock.advance(SOON - NOW)
  expect(log).toEqual(['/clear', 'submit h' + String.fromCharCode(10, 10) + 'продолжаем'])
})

test('a wait is dropped when the owner sends its draft himself, and stays for another message', SLOW, async ($, on) => {
  const { m, log } = await delayed($, on, 'x', new Map<string, unknown>([['delayed:id', { at: SOON, draft: 'продолжаем' }]]))
  await typed($, 'другое')
  expect(m.store.has('delayed:id')).toBe(true)
  await typed($, ' продолжаем ')
  expect(m.store.has('delayed:id')).toBe(false)
  expect(m.toasts).toEqual([T.toast(T.waitSent)])
  await m.clock.advance(SOON - NOW)
  expect(log.filter(l => l === '/clear')).toEqual([])
})

test('a wait is dropped when the owner sends its draft with a word more, not when his words only begin alike', SLOW, async ($, on) => {
  const { m } = await delayed($, on, 'x', new Map<string, unknown>([['delayed:id', { at: SOON, draft: 'fix the test' }]]))
  await typed($, 'fix the tests')
  expect(m.store.has('delayed:id')).toBe(true)
  await typed($, 'fix the test, please')
  expect(m.store.has('delayed:id')).toBe(false)
})

test('Cancel of a wait puts the text it kept back into the box, under what is there', SLOW, async ($, on) => {
  const { m, ui, state } = await delayed($, on, 'something else', new Map<string, unknown>([['delayed:id', { at: SOON, draft: 'the agreed draft' }]]))
  await m.clock.advance(1_000)
  await ui.press({ key: 'cancel-delay' })
  expect(m.store.has('delayed:id')).toBe(false)
  expect(state.text).toBe('something else\n\nthe agreed draft')
})

test('at the set time the agreed text is sent, and another one in the box goes back into the box', SLOW, async ($, on) => {
  const { m, log, state } = await delayed($, on, 'btw do not del', new Map<string, unknown>([['delayed:id', { at: SOON, draft: 'the agreed draft' }]]))
  await m.clock.advance(SOON - NOW)
  await until(() => m.toasts.length > 0)
  expect(log).toEqual(['/clear', 'submit h\n\nthe agreed draft'])
  expect(state.text).toBe('btw do not del')
  expect(m.toasts).toContain(T.toast(T.waitBoxKept))
})

test('at the set time a box that begins with the agreed text is sent as it is', SLOW, async ($, on) => {
  const { m, log } = await delayed($, on, 'the agreed draft, and more', new Map<string, unknown>([['delayed:id', { at: SOON, draft: 'the agreed draft' }]]))
  await m.clock.advance(SOON - NOW)
  expect(log).toEqual(['/clear', 'submit h\n\nthe agreed draft, and more'])
})

for (const [way, spoil] of [['a refused send', (s: any) => void (s.drop = 'no')], ['a failed /clear', (s: any) => void (s.clearFail = true)]] as const) {
  test(`the kept draft goes into the empty box after ${way}`, SLOW, async ($, on) => {
    const { m, state } = await delayed($, on, '', new Map<string, unknown>([['delayed:id', { at: SOON, draft: 'the agreed draft' }]]))
    spoil(state)
    await m.clock.advance(SOON - NOW)
    await until(() => state.text === 'the agreed draft')
    expect(m.toasts).toContain(T.toast(T.keptInBox))
  })
}

test('the kept draft goes into the box when the handoff fails a second time and the wait is given up', SLOW, async ($, on) => {
  const state = box(on, '', [])
  const m = await started($, on, a => (a[0] === 'handoff' ? failed('database is locked') : ran('{}')), [], nearLimit(), {}, noTurn, new Map<string, unknown>([['delayed:id', { at: SOON, draft: 'the agreed draft' }]]))
  await $.ui.mount(UI)
  await m.clock.advance(SOON - NOW)
  expect(state.text).toBe('') // one put-back of the wait first
  await m.clock.advance(60_000)
  await until(() => state.text === 'the agreed draft')
  expect(m.store.has('delayed:id')).toBe(false)
})

test('the kept draft is put back when the wait is given up over a day late', SLOW, async ($, on) => {
  const at = NOW - 25 * 3_600_000
  const { m, state } = await delayed($, on, '', new Map<string, unknown>([['delayed:id', { at, draft: 'the agreed draft' }]]))
  await m.clock.advance(60_000)
  await until(() => state.text === 'the agreed draft')
  expect(m.toasts).toContain(T.toast(T.keptInBox))
})

test('a wait over a day past its time stays for its chat, which says so and drops it', SLOW, async ($, on) => {
  const at = NOW - 25 * 3_600_000
  const { m, log } = await delayed($, on, 'x', new Map<string, unknown>([['delayed:id', { at, draft: 'продолжаем' }], ['delayed:other', { at }]]))
  expect(m.toasts).toEqual([])
  await m.clock.advance(60_000)
  expect(m.toasts.filter(t => t === T.toast(T.waitExpired(when(new Date(at).toISOString(), NOW))))).toHaveLength(1)
  expect(log).toEqual([])
  expect([m.store.has('delayed:id'), m.store.has('delayed:other')]).toEqual([false, true])
})

test('a reload in the middle of a launch does not leave "Starting..." for good', SLOW, async ($, on) => {
  const log: string[] = []
  box(on, 'x', log)
  let release: (v: unknown) => void = () => {}
  await started($, on, a => (a[0] === 'handoff' ? new Promise(r => (release = r)) : ran('{}')))
  const ui = await mountBand($)
  const label = async (at: any) => JSON.stringify(await at.find({ key: 'launch' }))
  await ui.press({ key: 'launch' })
  const press = ui.press({ key: 'send' })
  await until(async () => (await label(ui)).includes(T.busy))
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  expect(await label(await mountBand($))).toContain(T.newWorker)
  release(ran('{}')) // the engine waits for the old press
  await press.catch(() => {})
})

test('a hanging last-turn does not hold the start: the commands and tools are there', SLOW, async ($, on) => {
  let release: (v: unknown) => void = () => {}
  const m = await started($, on, () => ran('{}'), [], noSize, {}, () => new Promise(r => (release = r)))
  expect(m.specs).toHaveLength(8)
  release(noTurn())
})

for (const [draft, isInBox] of [['', true], ['typed', false]] as const) {
  test(`an agent note whose send is refused after /clear is kept ${isInBox ? 'in the empty box' : 'in the saved file'}`, SLOW, async ($, on) => {
    const written: [string, string][] = []
    on('fs.write', (_: unknown, e: { path: string; text: string }) => (written.push([e.path, e.text]), { value: undefined }))
    const { m, state } = await delayed($, on, draft, new Map<string, unknown>([['delayed:id', { at: SOON, text: 'plan X', by: 'agent' }]]))
    state.drop = 'no'
    await m.clock.advance(SOON - NOW)
    await until(() => m.toasts.length > 0)
    const kept = isInBox ? state.text : (written.at(-1)?.[1] ?? '')
    expect(kept).toContain('plan X')
    expect(state.text === 'typed').toBe(!isInBox)
  })
}

// After reset with a model: /model goes first (the model holds through /clear, probe 2026-11-15), and a model that did not switch stops the send
const withModel = (model: string, store = new Map<string, unknown>([['delayed:id', { at: SOON, model }]])) => store
test('After reset with a model: the wait keeps it, the plain button keeps none', async ($, on) => {
  const { m, ui } = await delayed($, on)
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'after' })
  await ui.press({ key: 'model-sonnet' })
  expect(m.store.get('delayed:id')).toEqual({ at: AT, model: 'sonnet', draft: 'продолжаем' })
  await ui.press({ key: 'cancel-delay' })
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'after' })
  await ui.press({ key: 'model-opus' })
  expect(m.store.get('delayed:id')).toEqual({ at: AT, model: 'opus', draft: 'продолжаем' })
  await ui.press({ key: 'cancel-delay' })
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'after' })
  await ui.press({ key: 'model' })
  expect(m.store.get('delayed:id')).toEqual({ at: AT, draft: 'продолжаем' })
})

const two = (five: number, week: number) => () => ({ value: { ...usage, rateLimits: [{ kind: 'five_hour', percentUsed: five, resetsAt: new Date(NOW + 3_600_000).toISOString() }, { kind: 'seven_day', percentUsed: week, resetsAt: new Date(NOW + 3 * 86_400_000).toISOString() }] } })
const MODELS = ['model', 'model-opus', 'model-sonnet', 'cancel']

test('after-reset asks the time when the week has room', async ($, on) => {
  const { m, ui } = await delayed($, on, 'продолжаем', new Map(), two(85, 91))
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'after', 'cancel'])
  await ui.press({ key: 'after' })
  expect(await buttons(ui)).toEqual(['at-1', 'at-2', 'cancel'])
  const labels = (await ui.findAll({ type: 'Button' })).map((b: { text: string }) => b.text)
  expect(labels.slice(0, 2)).toEqual([NOW + 3_600_000 + 300_000, NOW + 3 * 86_400_000 + 300_000].map(t => T.afterReset(when(new Date(t).toISOString(), NOW))))
  await ui.press({ key: 'at-2' })
  expect(await buttons(ui)).toEqual(MODELS)
  await ui.press({ key: 'model-sonnet' })
  expect(m.store.get('delayed:id')).toEqual({ at: NOW + 3 * 86_400_000 + 300_000, model: 'sonnet', draft: 'продолжаем' })
})

test('after-reset skips the time when the week is used up', async ($, on) => {
  const { m, ui } = await delayed($, on, 'продолжаем', new Map(), two(100, 100))
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'after' })
  expect(await buttons(ui)).toEqual(MODELS)
  await ui.press({ key: 'model' })
  expect(m.store.get('delayed:id')).toEqual({ at: NOW + 3 * 86_400_000 + 300_000, draft: 'продолжаем' })
})

test('cancel on the model level returns to a plain band', async ($, on) => {
  const { ui } = await delayed($, on)
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'after' })
  await ui.press({ key: 'cancel' })
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'after', 'cancel'])
})

test('cancel on the time level returns to a plain band', async ($, on) => {
  const { ui } = await delayed($, on, 'продолжаем', new Map(), two(85, 91))
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'after' })
  await ui.press({ key: 'cancel' })
  await ui.press({ key: 'launch' })
  expect(await buttons(ui)).toEqual(['send', 'pick', 'after', 'cancel'])
})

test('the time level goes back to the first one when a new snapshot leaves one time', async ($, on) => {
  let limits = two(91, 91)
  const { m, ui } = await delayed($, on, 'продолжаем', new Map(), () => limits())
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'after' })
  expect(await buttons(ui)).toEqual(['at-1', 'at-2', 'cancel'])
  // a new week starts (later reset, low share): only the 5-hour reset is left
  limits = () => ({ value: { ...usage, rateLimits: [{ kind: 'five_hour', percentUsed: 91, resetsAt: new Date(NOW + 3_600_000).toISOString() }, { kind: 'seven_day', percentUsed: 5, resetsAt: new Date(NOW + 10 * 86_400_000).toISOString() }] } })
  await m.clock.advance(30_000)
  expect(await buttons(ui)).toEqual(['send', 'pick', 'after', 'cancel'])
})

test('a wait with a model: /model after the handoff, before /clear and the send, which then goes out', async ($, on) => {
  const { m, log } = await delayed($, on, 'продолжаем', withModel('sonnet'))
  await m.clock.advance(SOON - NOW)
  expect(log).toEqual(['/model sonnet', '/clear', 'submit h' + String.fromCharCode(10, 10) + 'продолжаем'])
})

test('a wait with a model that does not switch: nothing is sent, the draft stays in the box, the toast says why', async ($, on) => {
  const { m, log, state } = await delayed($, on, 'продолжаем', withModel('sonnet'))
  chat.switches = false
  await m.clock.advance(SOON - NOW)
  expect(log).toEqual(['/model sonnet'])
  expect(state.text).toBe('продолжаем')
  expect(m.toasts).toContain(T.toast(T.modelSwitchFailed('sonnet')))
  expect(m.store.get('delayed:id')).toEqual({ at: SOON, model: 'sonnet' }) // nothing was launched: the wait is back once
  await m.clock.advance(3 * 30_000)
  expect(m.store.has('delayed:id')).toBe(false)
})

test('a 0.8.0 wait without a model never touches /model', async ($, on) => {
  const { m, log } = await delayed($, on, 'продолжаем', dueSoon())
  await m.clock.advance(SOON - NOW)
  expect(log).toEqual(['/clear', 'submit h' + String.fromCharCode(10, 10) + 'продолжаем'])
})

test('cancel-delay removes the wait', async ($, on) => {
  const { m, log, ui } = await delayed($, on, 'продолжаем', dueSoon())
  await ui.press({ key: 'cancel-delay' })
  expect(m.store.has('delayed:id')).toBe(false)
  expect(await buttons(ui)).toEqual(['launch', 'details'])
  await m.clock.advance(120_000)
  expect(log).toEqual([])
})

test("another chat's wait is left alone", async ($, on) => {
  const { m, log } = await delayed($, on, 'x', new Map([['delayed:other', { at: NOW }]]))
  await m.clock.advance(60_000)
  expect(log).toEqual([])
  expect(m.store.get('delayed:other')).toEqual({ at: NOW })
})

test('a wait survives a restart', async ($, on) => {
  const { m, log, ui } = await delayed($, on, 'продолжаем', dueSoon())
  expect(await texts(ui)).toContain(soonLabel)
  expect(await buttons(ui)).toEqual(['cancel-delay', 'details'])
  await m.clock.advance(SOON - NOW)
  expect(log[0]).toBe('/clear')
})

test('an emptied box at fire time cancels with a toast', async ($, on) => {
  const { m, log } = await delayed($, on, '', dueSoon())
  await m.clock.advance(SOON - NOW)
  expect(log).toEqual([])
  expect(m.toasts.filter(t => t === T.toast(T.draftEmpty))).toHaveLength(1)
  expect(m.store.has('delayed:id')).toBe(false)
  await m.clock.advance(120_000)
  expect(m.toasts.filter(t => t === T.toast(T.draftEmpty))).toHaveLength(1) // the tick does not say it again
})

test('a wait that falls due during a launch stays and fires after it', async ($, on) => {
  const log: string[] = []
  let release!: () => void
  const state = box(on, 'продолжаем', log, new Promise<void>(r => (release = r)))
  const m = await started($, on, a => (a[0] === 'handoff' ? ran(JSON.stringify({ text: 'h', path: 'C:/h/id.md' })) : ran('{}')), [], nearLimit(), {}, noTurn)
  const ui = await $.ui.mount(UI)
  await ui.press({ key: 'launch' })
  void ui.press({ key: 'send' }) // held at the submit
  await m.clock.advance(1)
  m.store.set('delayed:id', { at: SOON })
  await m.clock.advance(60_000)
  expect(log.filter(l => l === '/clear')).toHaveLength(1)
  expect(m.store.get('delayed:id')).toEqual({ at: SOON }) // not dropped
  release()
  state.text = 'ещё' // the first launch emptied the box; the owner typed again
  await m.clock.advance(60_000)
  expect(log.filter(l => l === '/clear')).toHaveLength(2)
  expect(m.store.has('delayed:id')).toBe(false)
})

test('a wait that falls due mid-turn waits for the turn to end', async ($, on) => {
  const { m, log } = await delayed($, on, 'продолжаем', dueSoon())
  await $.ui.mount({ ...(UI as object), props: { ...props, isWorking: true } } as never)
  await m.clock.advance(120_000)
  expect(log).toEqual([])
  expect(m.store.get('delayed:id')).toEqual({ at: SOON })
  await $.ui.mount(UI)
  await m.clock.advance(30_000)
  expect(log[0]).toBe('/clear')
  expect(m.store.has('delayed:id')).toBe(false)
})

for (const bad of [{}, { at: 'x' }, { at: 1e16 }, 'x'])
  test(`a malformed wait (${JSON.stringify(bad)}) is no wait`, async ($, on) => {
    const { m, log, ui } = await delayed($, on, 'продолжаем', new Map([['delayed:id', bad]]))
    expect(await buttons(ui)).toEqual(['launch', 'details'])
    await m.clock.advance(120_000)
    expect(log).toEqual([])
  })

test('a throw before anything is launched puts the wait back', async ($, on) => {
  const { m, log, state } = await delayed($, on, 'продолжаем', dueSoon())
  state.broken = true // the draft cannot be read: startWorker throws before /clear
  await m.clock.advance(SOON - NOW)
  expect(log).toEqual([])
  expect(m.store.get('delayed:id')).toEqual({ at: SOON })
  state.broken = false
  await m.clock.advance(30_000)
  expect(log[0]).toBe('/clear')
  expect(m.store.has('delayed:id')).toBe(false)
})

test('a launch that keeps throwing before /clear is retried once, then the wait is dropped', async ($, on) => {
  const { m, log, state } = await delayed($, on, 'продолжаем', dueSoon())
  state.broken = true
  await m.clock.advance(SOON - NOW + 3 * 30_000)
  expect(log).toEqual([])
  expect(m.toasts.filter(t => t.includes('launch'))).toHaveLength(2)
  expect(m.store.has('delayed:id')).toBe(false)
})

test('Cancel in the gap after /clear also removes the wait of the chat the row was drawn for', async ($, on) => {
  const { m, ui } = await delayed($, on, 'продолжаем', dueSoon())
  ids.now = 'other' // /clear has run no hook: the row still shows the old wait
  await ui.press({ key: 'cancel-delay' })
  expect(m.store.has('delayed:id')).toBe(false)
})

test('a /clear while a wait is pending: the new chat shows no wait, and the old chat keeps it', async ($, on) => {
  const { m, log, ui } = await delayed($, on, 'продолжаем', dueSoon())
  expect(await buttons(ui)).toEqual(['cancel-delay', 'details'])
  ids.now = 'other'
  await m.clock.advance(30_000)
  expect(await buttons(ui)).toEqual(['launch', 'details'])
  await m.clock.advance(120_000)
  expect(log).toEqual([])
  expect(m.store.get('delayed:id')).toEqual({ at: SOON })
})

test('a /resume into a chat with a due wait shows it for a tick before it goes', async ($, on) => {
  const { m, log, ui } = await delayed($, on, 'продолжаем', new Map([['delayed:other', { at: NOW }]]))
  expect(await buttons(ui)).toEqual(['launch', 'details'])
  ids.now = 'other'
  await m.clock.advance(30_000)
  expect(log).toEqual([])
  expect(await buttons(ui)).toEqual(['cancel-delay', 'details'])
  await m.clock.advance(30_000)
  expect(log[0]).toBe('/clear')
})

test('After reset and its Cancel act on the chat that is open now, with the time on the button', async ($, on) => {
  const { m, ui } = await delayed($, on)
  await ui.press({ key: 'launch' })
  ids.now = 'other'
  await ui.press({ key: 'after' })
  await ui.press({ key: 'model' })
  expect(m.store.get('delayed:other')).toEqual({ at: AT, draft: 'продолжаем' })
  expect(m.store.has('delayed:id')).toBe(false)
  await ui.press({ key: 'cancel-delay' })
  expect(m.store.has('delayed:other')).toBe(false)
})

test('the first reply of a new chat refreshes the savings, not the launch before it', async ($, on) => {
  const log: string[] = []
  let release!: () => void
  box(on, 'продолжаем', log, new Promise<void>(r => (release = r)))
  const answer = (a: string[]) =>
    a[0] === 'handoff' ? ran(JSON.stringify({ text: 'h', path: 'C:/h/id.md' }))
    : a[0] === 'savings' ? ran(JSON.stringify(a[2] === 'new' ? worker : { last: null, worker: { usd: 0, links: 0, calls: 0, lean: { usd: 0, agents: 0 } }, project: null }))
    : ran('{}')
  const m = await started($, on, answer)
  await m.clock.advance(3_000)
  const ui = await $.ui.mount({ ...(UI as object), props: { ...props, bodyColumns: 140 } } as never)
  await ui.press({ key: 'launch' })
  const pressed = ui.press({ key: 'send' })
  while (!log.some(l => l.startsWith('submit'))) await m.clock.advance(1)
  ids.now = 'new' // /clear has changed the id
  release()
  await pressed
  await m.clock.advance(0)
  expect(ofCg(m, 'savings').filter(r => r.argv[2] === 'new')).toHaveLength(0)
  expect((await texts(ui)).some((t: string) => t.includes(T.saved('$18.70')))).toBe(false)
  await ($ as any).turn.complete(turn)
  await m.clock.advance(0)
  expect(ofCg(m, 'savings').filter(r => r.argv[2] === 'new')).toHaveLength(1)
  expect((await texts(ui)).some((t: string) => t.includes(T.saved('$18.70')))).toBe(true)
  await ($ as any).turn.complete(turn)
  await m.clock.advance(0)
  expect(ofCg(m, 'savings').filter(r => r.argv[2] === 'new')).toHaveLength(1) // only the first reply
})

test('the waiting row stays on one line at 60 columns and keeps its tokens', async ($, on) => {
  await delayed($, on, 'продолжаем', dueSoon())
  const ui = await atColumns($, 60)
  expect(await texts(ui)).toContain(soonLabel)
  expect(await buttons(ui)).toContain('cancel-delay')
  expect(await rowWidth(ui)).toBeLessThanOrEqual(60)
  const wide = await texts(await atColumns($, 140))
  expect(wide).toContain(soonLabel)
  expect(wide.some((t: string) => t.includes('512k'))).toBe(true) // the numbers stay while a worker waits
})

// ---- deleting the old chats (/al-cleanup) ----
const cleanupAnswer = (on: boolean) => ran(JSON.stringify({ on, preview: { chats: 2, mb: 4.56 } }))

test('/al-cleanup: on, off and no word go to cg.py as cleanup on|off|status and the reply has the chats and megabytes', async ($, on) => {
  const m = await started($, on, a => (a[0] === 'cleanup' ? cleanupAnswer(a[1] === 'on') : ran('{}')))
  const run = async (args: string) => (await ($ as any).command.run(typedCmd('al-cleanup', args))).text
  expect(await run('on')).toBe(T.cleanupState(true, 2, 4.6))
  expect(await run('')).toBe(T.cleanupState(false, 2, 4.6))
  expect(await run('off')).toBe(T.cleanupState(false, 2, 4.6))
  expect(ofCg(m, 'cleanup').map(c => c.argv)).toEqual([['cleanup', 'on'], ['cleanup', 'status'], ['cleanup', 'off']])
})

test('/al-cleanup: a wrong word gets the hint and cg.py is not run; a failure goes to a toast', async ($, on) => {
  let fail = false
  const m = await started($, on, a => (a[0] === 'cleanup' ? (fail ? failed('ValueError: boom') : cleanupAnswer(true)) : ran('{}')))
  const run = async (args: string) => (await ($ as any).command.run(typedCmd('al-cleanup', args))).text
  expect(await run('maybe')).toBe(T.cgCleanupUsage)
  expect(ofCg(m, 'cleanup')).toEqual([])
  fail = true
  expect(await run('on')).toBe(T.cmdFailed('al-cleanup', 'ValueError: boom'))
  expect(m.toasts).toEqual([T.toast(T.failed('al-cleanup', 'ValueError: boom'))])
})

// ---- the guard of cold agents ----
const AG = 'a0123456789abcdef'
const guardRig = async ($: any, on: any, answer: () => unknown = () => ran('{"found":true,"age":900,"limit":300,"context":100000,"usd":0.4}')) => {
  on('turn.start', () => ({ turnId: 't' }))
  on('tool.call', { tool: 'SendMessage' }, () => ({ result: 'sent' }))
  return started($, on, a => (a[0] === 'agent-age' ? answer() : ran('{}')))
}
const send = ($: any, to: string) => $.tool.call({ tool: 'SendMessage', to, message: 'go on' })
const coldText = () => T.coldAgent(15, '100k', '$0.40')

test('guard: a cold agent is stopped once with the price, the same message again passes', async ($, on) => {
  const m = await guardRig($, on)
  expect(await send($, AG)).toEqual({ deny: coldText() })
  expect(await send($, AG)).toEqual({ result: 'sent' })
  const { argv, timeoutMs } = ofCg(m, 'agent-age')[0]!
  expect(argv.slice(0, 5)).toEqual(['agent-age', '--session', 'id', '--agent', AG])
  expect(timeoutMs).toBe(8_000)
})

test('guard: a warm agent, an unfound one and a name nothing is known of pass', async ($, on) => {
  let reply = '{"found":true,"age":100,"limit":300,"context":1,"usd":0}'
  const m = await guardRig($, on, () => ran(reply))
  expect(await send($, AG)).toEqual({ result: 'sent' })
  reply = '{"found":false,"age":null,"limit":300,"context":0,"usd":0}'
  expect(await send($, 'a1111111111111111')).toEqual({ result: 'sent' })
  expect(await send($, 'researcher')).toEqual({ result: 'sent' })
  expect(ofCg(m, 'agent-age')).toHaveLength(2) // the name never reached cg.py
})

test('guard: an agent between turn.start and turn.complete passes without cg.py, after the end it is asked with the end time', async ($, on) => {
  const m = await guardRig($, on)
  await ($ as any).turn.start({ text: '', turnId: 't', agentId: AG })
  expect(await send($, AG)).toEqual({ result: 'sent' })
  expect(ofCg(m, 'agent-age')).toHaveLength(0)
  await ($ as any).turn.complete({ ...turn, agentId: AG })
  expect(await send($, AG)).toEqual({ result: 'sent' }) // ended under 5 min ago: warm, nothing to ask
  expect(ofCg(m, 'agent-age')).toHaveLength(0)
  await m.clock.advance(300_000)
  expect(await send($, AG)).toEqual({ deny: coldText() })
  const { argv } = ofCg(m, 'agent-age')[0]!
  expect(flag(argv, '--ended')).toBe(new Date(10_000_000_000).toISOString())
})

const failing = (name: string, fail: () => unknown) =>
  test(`guard: cg.py ${name}: it was asked, and the message goes through`, async ($, on) => {
    const m = await guardRig($, on, fail)
    expect(await send($, AG)).toEqual({ result: 'sent' })
    expect(await send($, AG)).toEqual({ result: 'sent' }) // nothing was remembered as stopped
    expect(ofCg(m, 'agent-age')).toHaveLength(2) // the guard path was reached both times
  })
failing('process.run rejects', () => ({ deny: 'boom' }))
failing('hook throws', () => {
  throw new Error('spawn broke')
})

test('guard: a name given at the spawn is the agent id', async ($, on) => {
  on('agent.spawn', () => ({ model: 'm', agentId: AG }))
  const m = await guardRig($, on)
  await ($ as any).agent.spawn({ prompt: 'p', name: 'scout-1' })
  expect(await send($, 'scout-1')).toEqual({ deny: coldText() })
  expect(flag(ofCg(m, 'agent-age')[0]!.argv, '--agent')).toBe(AG)
})

// ---- the guard of background commands ----
const bgRig = async ($: any, on: any, type: string) => {
  on('agent.spawn', () => ({ model: 'm', agentId: AG }))
  on('tool.call', { tool: ['Bash', 'PowerShell'] }, () => ({ result: 'ran' }))
  const m = await started($, on, () => ran('{}'))
  await $.agent.spawn({ prompt: 'p', subagentType: type })
  return m
}
const bash = ($: any, over: object) => $.tool.call({ tool: 'Bash', command: 'sleep 1', ...over })

test('background guard: a lean agent that asks for run_in_background is refused, in the foreground it passes, PowerShell the same', async ($, on) => {
  await bgRig($, on, 'alethite:coder')
  expect(await bash($, { agentId: AG, run_in_background: true })).toEqual({ deny: T.bgDenied })
  expect(await bash($, { agentId: AG, run_in_background: 'true' as never })).toEqual({ deny: T.bgDenied })
  expect(await bash($, { agentId: AG, run_in_background: false })).toEqual({ result: 'ran' })
  expect(await bash($, { agentId: AG })).toEqual({ result: 'ran' })
  expect(await $.tool.call({ tool: 'PowerShell', command: 'x', agentId: AG, run_in_background: true })).toEqual({ deny: T.bgDenied })
})

test('background guard: the main chat, another type and an unknown agent pass', async ($, on) => {
  await bgRig($, on, 'general-purpose')
  expect(await bash($, { agentId: AG, run_in_background: true })).toEqual({ result: 'ran' })
  expect(await bash($, { run_in_background: true })).toEqual({ result: 'ran' })
  expect(await bash($, { agentId: 'a1111111111111111', run_in_background: true })).toEqual({ result: 'ran' })
})

let hintReply = ''
const hintRig = async ($: any, on: any, reply: string) => {
  hintReply = reply
  return started($, on, a => (a[0] === 'review-hint' ? ran(hintReply) : noTurn()))
}
const submits = (on: any) => {
  const contexts: string[][] = []
  on('prompt.submit', (_: unknown, e: { text: string; context?: readonly string[] }) => (contexts.push([...(e.context ?? [])]), { text: e.text }))
  return contexts
}
const hintText = (n: number) => ['[al-lessons]', T.reviewHint(n), '[/al-lessons]'].join('\n')
const turnTo = async ($: any, m: any, id: string) => ((ids.now = id), await m.clock.advance(30_000)) // the tick refreshes the snap, the band asks for that chat

test('review hint: asked when New worker becomes ready, not on a redraw; the next prompt carries it once, the band shows nothing of it', async ($, on) => {
  const contexts = submits(on)
  const m = await hintRig($, on, '{"ponytail":true,"edits":6}')
  await $.command.run(typedCmd('al-band'))
  const ui = await $.ui.mount({ plugin: 'alethite', surface: 'terminal', component: 'AbovePrompt', props: { ...props, bodyColumns: 140 } } as never)
  expect(ofCg(m, 'review-hint')).toHaveLength(1)
  expect(flag(ofCg(m, 'review-hint')[0]!.argv, '--session')).toBe('id')
  await ui.press({ key: 'details' })
  await ui.press({ key: 'details' })
  expect(ofCg(m, 'review-hint')).toHaveLength(1)
  expect((await texts(ui)).join(' ')).not.toContain('ponytail')
  await typed($, 'first')
  await typed($, 'second')
  expect(contexts).toEqual([[hintText(6)], []])
})

test('review hint: edits fall under 5, then rise again: said once more', async ($, on) => {
  const contexts = submits(on)
  const m = await hintRig($, on, '{"ponytail":true,"edits":5}')
  await mountBand($)
  await typed($, 'a')
  hintReply = '{"ponytail":true,"edits":2}'
  await turnTo($, m, 'id2')
  await turnTo($, m, 'id')
  hintReply = '{"ponytail":true,"edits":6}'
  await turnTo($, m, 'id2')
  await turnTo($, m, 'id')
  await typed($, 'b')
  await typed($, 'c')
  expect(contexts).toEqual([[hintText(5)], [hintText(6)], []])
})

test('review hint: still at 5 or more after it was said: not said again', async ($, on) => {
  const contexts = submits(on)
  const m = await hintRig($, on, '{"ponytail":true,"edits":5}')
  await mountBand($)
  await typed($, 'a')
  await turnTo($, m, 'id2')
  await turnTo($, m, 'id')
  await typed($, 'b')
  expect(contexts).toEqual([[hintText(5)], []])
})

test('review hint: asked again for the next chat, with its session', async ($, on) => {
  const m = await hintRig($, on, '{"ponytail":true,"edits":6}')
  await mountBand($)
  await turnTo($, m, 'id2')
  expect(ofCg(m, 'review-hint')).toHaveLength(2)
  expect(flag(ofCg(m, 'review-hint')[1]!.argv, '--session')).toBe('id2')
})

test('review hint: no ponytail is not asked again for the next chat', async ($, on) => {
  const m = await hintRig($, on, '{"ponytail":false,"edits":0}')
  await mountBand($)
  await turnTo($, m, 'id2')
  expect(ofCg(m, 'review-hint')).toHaveLength(1)
})

test('review hint: not asked while the model works', async ($, on) => {
  const contexts = submits(on)
  const m = await hintRig($, on, '{"ponytail":true,"edits":6}')
  await $.command.run(typedCmd('al-band'))
  await $.ui.mount({ plugin: 'alethite', surface: 'terminal', component: 'AbovePrompt', props: { ...props, isWorking: true } } as never)
  expect(ofCg(m, 'review-hint')).toHaveLength(0)
  await typed($, 'a')
  expect(contexts).toEqual([[]])
})

for (const reply of ['{"ponytail":true,"edits":4}', '{"ponytail":false,"edits":9}'])
  test(`review hint: ${reply} gives the model nothing`, async ($, on) => {
    const contexts = submits(on)
    const m = await hintRig($, on, reply)
    await mountBand($)
    expect(ofCg(m, 'review-hint')).toHaveLength(1)
    await typed($, 'a')
    expect(contexts).toEqual([[]])
  })

test('review hint: lessons off, a command and a meta prompt leave it for the next real prompt', { options: { lessons: false } }, async ($, on) => {
  const contexts = submits(on)
  const m = await hintRig($, on, '{"ponytail":true,"edits":6}')
  await mountBand($)
  await typed($, '/cmd', { command: 'cmd' })
  await typed($, 'meta', { isMeta: true })
  await typed($, 'real')
  await typed($, 'next')
  expect(contexts).toEqual([[], [], [hintText(6)], []])
  expect(ofCg(m, 'review-hint')).toHaveLength(1)
})

test('review hint: a dropped prompt gives the hint back to the next one', async ($, on) => {
  const contexts: string[][] = []
  on('prompt.submit', (_: unknown, e: { text: string; context?: readonly string[] }) => (contexts.push([...(e.context ?? [])]), e.text === 'drop' ? { drop: 'no' } : { text: e.text }))
  await hintRig($, on, '{"ponytail":true,"edits":6}')
  await mountBand($)
  await typed($, 'drop')
  await typed($, 'again')
  await typed($, 'last')
  expect(contexts).toEqual([[hintText(6)], [hintText(6)], []])
})

test('review hint: cg.py fails: the prompt goes through without it', async ($, on) => {
  const contexts = submits(on)
  const m = await started($, on, a => (a[0] === 'review-hint' ? { deny: 'boom' } : noTurn()))
  await mountBand($)
  expect(ofCg(m, 'review-hint')).toHaveLength(1)
  await typed($, 'a')
  expect(contexts).toEqual([[]])
})

// ---- 0.9.2 audit: rules for a New worker, the rule-for-all question, lesson stops per agent ----
const workerOrigin = (name: string, asUser?: boolean) => ({ origin: { kind: 'plugin', name, ...(asUser === undefined ? {} : { asUser }) } })

test("our own asUser prompt (a New worker's first) carries no hidden context: no lessons search, the review hint waits for the owner's next message", async ($, on) => {
  const contexts = submits(on)
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([lesson]) : a[0] === 'lessons-match' ? ran(JSON.stringify({ lessons: [{ ...lesson, score: 0.81 }], vector: 'ok' })) : a[0] === 'review-hint' ? ran('{"ponytail":true,"edits":6}') : noTurn()))
  await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-lessons', args: '' })
  await mountBand($)
  await typed($, '[al-handoff]\nsession abc\n[/al-handoff]\n\nопять 429 на сборке, что делать?', workerOrigin('alethite', true))
  expect(contexts).toEqual([[]])
  expect(ofCg(m, 'lessons-match')).toEqual([])
  await typed($, 'опять 429 на сборке, что делать?')
  expect(contexts[1]![0]).toBe(hintText(6)) // the hint came with the owner's message, with the lesson after it
  expect(contexts[1]).toHaveLength(2)
})

test("another plugin's asUser prompt and our prompt without asUser get none", async ($, on) => {
  const { contexts } = await lessonRig($, on, [], [rule])
  await typed($, 'x', workerOrigin('other', true))
  await typed($, 'x', workerOrigin('alethite'))
  expect(contexts).toEqual([[], []])
})

test('a rule for all projects is saved only on Yes', async ($, on) => {
  let answer: string | undefined = T.ruleAskNo
  const asked: string[] = []
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => (asked.push(JSON.stringify(e)), answer === undefined ? { deny: 'closed' } : { result: { answers: { [e.questions[0].question]: answer } } }))
  const { m } = await lessonRig($, on)
  const save = (extra: object) => ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c', fix: 'Answer in Ukrainian', ...extra })
  expect(await save({ scope: 'all' })).toEqual({ result: T.ruleDeclined })
  answer = undefined
  expect(await save({ scope: 'all' })).toEqual({ result: T.ruleDeclined })
  expect(ofCg(m, 'lesson-save')).toHaveLength(0)
  expect(asked).toHaveLength(2)
  expect(asked[0]).toContain('Answer in Ukrainian')
  answer = T.ruleAskYes
  await save({ scope: 'all' })
  expect(ofCg(m, 'lesson-save')).toHaveLength(1)
  answer = T.runAskYes
  await save({ scope: 'project' })
  expect(ofCg(m, 'lesson-save')).toHaveLength(2)
  expect(asked).toHaveLength(4) // a project lesson is asked about with its own question
})

test('the rule dialogs price the rule over the rules in force here, the asked one not among them', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  const list: object[] = [rule]
  const { m } = await lessonRig($, on, [], list, { store: seen() })
  await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c', fix: 'f', scope: 'all' })
  expect(asked).toEqual([T.ruleAsk(ruleLine('f'), ruleCost(['Answer in Ukrainian'], 'f'), fenced(lessonPreview({ action: 'a', symptom: 'b', cause: 'c', fix: 'f' })))])
  list.push({ ...rule, id: 9, pos: 5, fix: 'Other', text: 'Fix: Other', from: 'PC-2' })
  await m.clock.advance(600_000)
  await settle()
  expect(asked.at(-1)).toBe(T.ruleSyncAsk('Other', ruleCost(['Answer in Ukrainian'], 'Other'), fenced('Fix: Other')))
})

test('the rule question holds the rule as a chat reads it and ends with the question', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  await lessonRig($, on)
  await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c', fix: 'x'.repeat(400), scope: 'all' })
  expect(asked).toEqual([T.ruleAsk(`${'x'.repeat(299)}…`, ruleCost([], 'x'.repeat(400)), fenced(lessonPreview({ action: 'a', symptom: 'b', cause: 'c', fix: 'x'.repeat(400) })))])
  expect(asked[0]!.endsWith('?')).toBe(true)
})

test('the rule question shows the whole lesson the model will read, not the fix alone (review 0.14 R3 #2)', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  await lessonRig($, on)
  await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'PLANTED cause', fix: 'Make small edits', trigger: 'git push origin', scope: 'all' })
  expect(asked[0]).toContain('PLANTED cause')
  expect(asked[0]).toContain('git push origin')
})

test('a rule from the catalog is asked about with the whole lesson cg.py saves, not its fix twice (review 0.14 re-audit 1 TS #3)', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  const entry = { id: 'r1', category: 'all', scope: 'all', why: {}, text: 'Do it', lesson: 'Action: a\nCause: CATALOG cause\nFix: Do it', fix: 'Do it', trigger: null, convs: null, projects: null } // catalog-match: text is the fix, lesson what _catalog_add saves
  await started($, on, a => (a[0] === 'lessons' ? listed([]) : a[0] === 'catalog-match' ? ran(JSON.stringify({ entries: [entry], counts_error: null })) : ran('{}')))
  await ($ as any).command.run({ origin: { kind: 'model' }, command: 'al-lessons', args: 'add r1' })
  expect(asked).toEqual([T.ruleAsk('Do it', ruleCost([], 'Do it'), fenced('Action: a | Cause: CATALOG cause | Fix: Do it'))])
})

test('a rule from the catalog the owner adds in the desktop app is not asked about where the session allows every command', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  verdicts(on, { '*': 'allow' })
  const entry = { id: 'r1', category: 'all', scope: 'all', why: {}, text: 'Do it', lesson: 'Action: a\nCause: c\nFix: Do it', fix: 'Do it', trigger: null, convs: null, projects: null }
  const m = await started($, on, a => (a[0] === 'lessons' ? listed([]) : a[0] === 'catalog-match' ? ran(JSON.stringify({ entries: [entry], counts_error: null })) : a[0] === 'catalog-add' ? ran(JSON.stringify({ new: true, scope: 'all', fix: 'Do it', text: entry.lesson, pos: 3 })) : ran('{}')))
  const add = (kind: string) => ($ as any).command.run({ origin: { kind }, command: 'al-lessons', args: 'add r1' })
  await add('sdk')
  expect([asked.length, ofCg(m, 'catalog-add').length]).toEqual([0, 1])
  await add('model') // not the owner's own command
  expect([asked.length, ofCg(m, 'catalog-add').length]).toEqual([1, 1])
})

test('a rule for all projects without a fix asks nothing: cg.py refuses it', async ($, on) => {
  const asked = answering(on, undefined)
  const m = await started($, on, a => (a[0] === 'lesson-save' ? failed('ValueError: a lesson for all projects needs fix') : ran('{}')))
  for (const fix of [{ fix: '' }, {}]) {
    const r = await ($ as any).tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 'b', cause: 'c', scope: 'all', ...fix })
    expect(r).toEqual({ deny: T.lessonSaveFailed('ValueError: a lesson for all projects needs fix') })
  }
  expect(ofCg(m, 'lesson-save')).toHaveLength(2)
  expect(asked).toEqual([])
})

test('the review hint comes back when next() throws', async ($, on) => {
  let isBroken = true
  const contexts: string[][] = []
  on('prompt.submit', (_: unknown, e: { text: string; context?: readonly string[] }) => {
    contexts.push([...(e.context ?? [])])
    if (isBroken) throw new Error('boom')
    return { text: e.text }
  })
  await hintRig($, on, '{"ponytail":true,"edits":6}')
  await mountBand($)
  await expect(typed($, 'a')).rejects.toThrow()
  isBroken = false
  await typed($, 'b')
  expect(contexts).toEqual([[hintText(6)], [hintText(6)]])
})

test("a subagent's stop does not use up the main chat's", async ($, on) => {
  await lessonRig($, on)
  const run = (extra: object = {}) => ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x', ...extra })
  expect(await run({ agentId: 'a1' })).toEqual({ deny: gateText() })
  expect(await run({ agentId: 'a1' })).toEqual({ result: 'ran' })
  expect(await run()).toEqual({ deny: gateText() })
  expect(await run()).toEqual({ result: 'ran' })
})

test('a failing review-hint is recorded once per chat, and again after it worked', async ($, on) => {
  let isOk = false
  const m = await started($, on, a => (a[0] === 'review-hint' ? (isOk ? ran('{"ponytail":true,"edits":0}') : { deny: 'boom' }) : noTurn()))
  await mountBand($)
  expect(m.store.get('lastError')).toMatchObject({ where: 'review' })
  await turnTo($, m, 'id2')
  m.store.set('lastError', { at: 1, where: 'sync', msg: 'other step' })
  await turnTo($, m, 'id') // the same chat fails again
  expect(ofCg(m, 'review-hint')).toHaveLength(3)
  expect(m.store.get('lastError')).toMatchObject({ where: 'sync' })
  isOk = true
  await turnTo($, m, 'id2')
  await turnTo($, m, 'id') // it works now
  isOk = false
  await turnTo($, m, 'id2')
  m.store.set('lastError', { at: 1, where: 'sync', msg: 'other step' })
  await turnTo($, m, 'id') // and fails once more: a new failure, recorded
  expect(ofCg(m, 'review-hint')).toHaveLength(7)
  expect(m.store.get('lastError')).toMatchObject({ where: 'review' })
})

test('the summary reads only new notes', async ($, on) => {
  const { vault, stats, today } = await statsRig($, on)
  await stats() // only to learn the day of the mock clock
  const day = (back: number) => new Date(Date.parse(today()) - back * 86_400_000).toISOString().slice(0, 10)
  const old = `${T.statsFolder}/${day(5)} PC-2.md`
  const recent = `${T.statsFolder}/${day(1)} PC-3.md`
  vault.files.set(old, OTHER)
  vault.files.set(recent, OTHER)
  await stats()
  const reads = () => vault.calls.filter(c => c.startsWith('obsidian get_note_properties')).map(c => c.slice('obsidian get_note_properties '.length))
  expect(reads()).toContain(old)
  vault.calls.length = 0
  await stats()
  expect(reads()).not.toContain(old)
  expect(reads()).toContain(recent) // the last two days are read again
  expect(vault.files.get(summaryPath())).toContain('PC-2') // the kept row is still in the table
})

test('a final note read with no frontmatter is read again next time', async ($, on) => {
  const { vault, m, stats, today } = await statsRig($, on)
  await stats()
  const half = `${T.statsFolder}/${new Date(Date.parse(today()) - 5 * 86_400_000).toISOString().slice(0, 10)} PC-2.md`
  vault.files.set(half, 'half synced') // no frontmatter yet
  await stats()
  expect(m.store.has(`summaryRow:${half}`)).toBe(false)
  vault.files.set(half, OTHER)
  vault.calls.length = 0
  await stats()
  expect(vault.calls).toContain(`obsidian get_note_properties ${half}`)
  expect(m.store.get(`summaryRow:${half}`)).toMatchObject({ host: 'PC-2' })
})

test('the kept row of a note no longer in the folder is deleted, and a store that refuses a row still gets the summary', async ($, on) => {
  let isFull = false
  class FullStore extends Map<string, unknown> {
    override set(k: string, v: unknown) {
      if (isFull && k.startsWith('summaryRow:')) throw new Error('the store is full')
      return super.set(k, v)
    }
  }
  const gone = `summaryRow:${T.statsFolder}/2025-01-01 PC-9.md` // moved into a year subfolder
  const { vault, m, stats } = await statsRig($, on, undefined, undefined, new FullStore([[gone, { host: 'PC-9' }]]))
  isFull = true
  vault.files.set(`${T.statsFolder}/2026-01-01 PC-2.md`, OTHER)
  await stats()
  expect(m.store.has(gone)).toBe(false)
  expect(vault.files.get(summaryPath())).toContain('PC-2')
  expect(m.toasts).toEqual([])
})

test('the summary reads at most 8 notes at once and lists them all', async ($, on) => {
  const { vault, stats } = await statsRig($, on)
  for (let i = 1; i <= 20; i++) vault.files.set(`${T.statsFolder}/2026-01-${String(i).padStart(2, '0')} PC-2.md`, OTHER)
  let [now, peak] = [0, 0]
  vault.onRead = async () => {
    peak = Math.max(peak, ++now)
    await new Promise(r => (globalThis as any).setTimeout(r, 5))
    now--
  }
  await stats()
  expect(peak).toBeGreaterThan(1) // the reads overlap
  expect(peak).toBeLessThanOrEqual(8)
  expect(vault.files.get(summaryPath())!.split('\n').filter(l => /^\| 2026/.test(l))).toHaveLength(21) // and the note of today
})

test('old rulesSeen and outbox are carried over', async ($, on) => {
  const store = new Map<string, unknown>([['rulesSeen', [5, 7]]])
  const { m } = await lessonRig($, on, [], [], { store })
  expect([...m.store.keys()].filter(k => k.startsWith('rulesSeen'))).toEqual(expect.arrayContaining(['rulesSeen:5', 'rulesSeen:7']))
  expect(m.store.has('rulesSeen')).toBe(false)
})

test('old outbox is carried over into one key per note', async ($, on) => {
  const { vault, m, stats, today } = await statsRig($, on)
  vault.fail = () => true
  const n1 = { path: notePath('PC-1', '2026-01-01'), content: 'old' }
  await m.store.set('outbox', [n1])
  await stats()
  expect(outboxKeys(m)).toEqual([`outbox:${n1.path}`, `outbox:${notePath('PC-1', today())}`])
  expect(m.store.has('outbox')).toBe(false)
  expect(m.store.get(`outbox:${n1.path}`)).toEqual(n1)
})

test('two chats counting at once lose nothing', async ($, on) => {
  const { m } = await lessonRig($, on)
  await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })
  ids.now = 'other'
  await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })
  expect(m.store.get('lessonCounts:id')).toEqual({ stopped: 1 })
  expect(m.store.get('lessonCounts:other')).toEqual({ stopped: 1 })
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain(T.healthLessons(1, 0, 0, 2, true))
})

test('a chat that is pruned folds its counters into the total', async ($, on) => {
  const store = new Map<string, unknown>([['lessonCounts', { stopped: 1 }], ['lessonCounts:c1', { stopped: 2, shown: 1 }]])
  for (let i = 1; i <= 200; i++) store.set(`turn:c${i}`, { at: i, tokens: i })
  wire(on, [], () => ({ value: usage }), undefined, store)
  await ($ as any).turn.complete(turn)
  expect(store.get('lessonCounts')).toEqual({ stopped: 3, shown: 1 })
  expect(store.has('lessonCounts:c1')).toBe(false)
})

test('a failed handoff puts the After-reset wait back once', async ($, on) => {
  const log: string[] = []
  const store = dueSoon()
  box(on, 'продолжаем', log)
  const m = await started($, on, a => (a[0] === 'handoff' ? failed('no transcript') : ran('{}')), [], nearLimit(), {}, noTurn, store)
  await $.ui.mount(UI)
  await m.clock.advance(SOON - NOW)
  expect(m.store.get('delayed:id')).toEqual({ at: SOON }) // back with the same time
  await m.clock.advance(3 * 30_000)
  expect(m.store.has('delayed:id')).toBe(false) // the second failure with the same time is not put back
  expect(log).toEqual([])
})

// ---- 0.9.2: the edge of cg.py, one failure text, the embed command, the cache clock ----
test('a cut answer of cg.py is an error, not exit 0', async ($, on) => {
  const m = await started($, on, () => ({ value: { exitCode: 0, stdout: '{"ok":1', stderr: '', isStdoutTruncated: true, isStderrTruncated: false } }))
  expect((await ($ as any).command.run({ command: 'al-index', args: '' })).text).toBe(T.cmdFailed('al-index', T.cgTooLong))
  expect(m.toasts).toEqual([T.toast(T.failed('al-index', T.cgTooLong))])
})

test('every command failure reads the same', async ($, on) => {
  const m = await started($, on, () => failed('boom'))
  expect((await ($ as any).command.run({ command: 'al-index', args: '' })).text).toBe(T.cmdFailed('al-index', 'boom'))
  expect((await ($ as any).command.run(typedCmd('al-job', 'on'))).text).toBe(T.cmdFailed('al-job', 'boom'))
  expect(m.toasts).toEqual([T.toast(T.failed('al-index', 'boom')), T.toast(T.failed('al-job', 'boom'))])
})

test('a Python command that is a .bat shim runs nothing and says what to set instead', { options: { python: 'C:\\pyenv\\shims\\python.bat' } }, async ($, on) => {
  const m = await started($, on, () => ran('{}'))
  const { text } = await ($ as any).command.run({ origin: { kind: 'composer' }, command: 'al-encrypt', args: 'on' })
  expect(text).toBe(T.cmdFailed('al-encrypt', T.pythonScript('C:\\pyenv\\shims\\python.bat')))
  expect(m.toasts.at(-1)).toContain(T.pythonScript('C:\\pyenv\\shims\\python.bat'))
  expect(m.runs).toEqual([]) // no start was tried, with a shell or without
})

test('the embed command quotes the python path', { options: { python: 'C:\\Program Files\\Python\\python.exe' } }, async ($, on) => {
  const vectors = { model: 'embeddinggemma', with_vectors: 1, total: 2, updated: null }
  on('fs.list', () => ({ value: [] }))
  await started($, on, a => (a[0] === 'status' ? ran(JSON.stringify({ vectors })) : ran('{}')))
  const { text } = await ($ as any).command.run({ command: 'al-health', args: '' })
  expect(text).toContain('& "C:\\Program Files\\Python\\python.exe" "')
})

test('the cache clock is the start of the last request of the turn, not its end', async ($, on) => {
  on('turn.step', async function* () {
    return { turnId: 't', index: 0, answer: '', toolUses: [], stopReason: null, usage: null }
  })
  const m = await started($, on, () => noTurn())
  for await (const _ of ($ as any).turn.step({ turnId: 't', index: 0, model: 'm', messageCount: 1 })) void _ // a stream: the hook runs as it is read
  await m.clock.advance(5_000)
  await ($ as any).turn.complete(turn)
  expect(m.store.get('turn:id')).toMatchObject({ at: 10_000_000_000 })
})

const stepOf = ($: any, over: object = {}) => ($ as any).turn.step({ turnId: 't', index: 0, model: 'm', messageCount: 1, ...over })
const stepHook = (on: any) =>
  on('turn.step', async function* () {
    return { turnId: 't', index: 0, answer: '', toolUses: [], stopReason: null, usage: null }
  })

test('a new chat shows its cache from its first request, before the turn ends', async ($, on) => {
  stepHook(on)
  const statuses: (string | undefined)[] = []
  await started($, on, () => noTurn(), statuses)
  for await (const _ of stepOf($)) void _
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(statuses.at(-1)).toBe(T.ctx('512k', T.cacheLeft(60)))
})

test('the step time of the chat before /clear is not shown for the new one', async ($, on) => {
  stepHook(on)
  const statuses: (string | undefined)[] = []
  await started($, on, () => noTurn(), statuses)
  for await (const _ of stepOf($)) void _
  ids.now = 'new'
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(statuses.at(-1)).toBe(T.ctx('512k', T.cacheUnknown))
})

test('a subagent step does not move the cache clock', async ($, on) => {
  stepHook(on)
  const statuses: (string | undefined)[] = []
  await started($, on, () => noTurn(), statuses)
  ids.now = 'sub-chat' // stepAt is module-wide: another chat's id keeps an earlier test's step out
  for await (const _ of stepOf($, { agentId: 'a' })) void _
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(statuses.at(-1)).toBe(T.ctx('512k', T.cacheUnknown))
})

// the band's rows come in the order the plugins loaded: our row goes last, right above the prompt
const bandRow = (plugin: string) => ({ plugin, tree: { type: 'Text', children: [plugin] } })
const bandRows = async ($: any, on: any, rows: unknown[]) => {
  let got: any
  on('ui.render', { component: 'AbovePromptList' }, (_: unknown, e: any) => ((got = e), { type: 'Text', children: ['x'] }))
  await $.ui.mount({ plugin: 'alethite', surface: 'terminal', component: 'AbovePromptList', props: { ...props, rows } } as never)
  return got
}

test('the Alethite row moves to the end of the band', async ($, on) => {
  const [a, p, o] = [bandRow('alethite'), bandRow('ponytail'), bandRow('other')]
  const got = await bandRows($, on, [a, p, o])
  expect(got.props.rows).toEqual([p, o, a])
  expect(got.props.maxRows).toBe(10)
})

test('the band keeps its order when our row is already last', async ($, on) => {
  const [a, p] = [bandRow('alethite'), bandRow('ponytail')]
  expect((await bandRows($, on, [p, a])).props.rows).toEqual([p, a])
})

test('the band keeps its order when we have no row', async ($, on) => {
  const [p, o] = [bandRow('ponytail'), bandRow('other')]
  expect((await bandRows($, on, [p, o])).props.rows).toEqual([p, o])
})

// worker_later: the agent's own delayed New worker
const later = ($: any, over: object = {}) => $.tool.call({ tool: 'mcp__alethite__worker_later', ...over })
const IN2H = new Date(NOW + 7_200_000).toISOString()
const OWNERS = () => new Map<string, unknown>([['delayed:id', { at: SOON }]])

test('worker_later sets an agent wait', async ($, on) => {
  const asked = answering(on, T.runAskYes)
  const { m, ui } = await delayed($, on, '')
  const r = await later($, { at: IN2H, model: 'sonnet', note: 'plan X step 3' })
  expect(r.deny).toBeUndefined()
  expect(m.store.get('delayed:id')).toEqual({ at: NOW + 7_200_000, model: 'sonnet', text: 'plan X step 3', by: 'agent' })
  expect(await texts(ui)).toContain(T.waitingAt(when(IN2H, NOW)))
  expect(asked).toEqual([T.laterAsk(askBlock('plan X step 3'), when(IN2H, NOW), 'sonnet')]) // the owner reads the note before it is set
})

test('worker_later: the question says the chat is cleared, and names the model it switches to', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  await runRig($, on)
  await later($, { at: IN2H, note: 'plan X', model: 'opus' })
  await later($, { at: IN2H, note: 'plan X' })
  expect(asked[0]).toContain('/model opus')
  expect(asked.map(a => a.includes('/clear'))).toEqual([true, true])
  expect(asked[1]).not.toContain('/model')
})

test('worker_later: a character that shows nothing shows as its code in the question and is not kept in the note', async ($, on) => {
  const asked = answering(on, T.runAskYes)
  const { m } = await delayed($, on, '')
  const tags = Array.from('push', c => String.fromCodePoint(0xe0000 + c.codePointAt(0)!)).join('')
  expect((await later($, { at: IN2H, note: `plan X${tags}\u200b step 3` })).deny).toBeUndefined()
  expect(asked).toEqual([T.laterAsk(askBlock(`plan X${tags}\u200b step 3`), when(IN2H, NOW))])
  expect(m.store.get('delayed:id')).toEqual({ at: NOW + 7_200_000, text: 'plan X step 3', by: 'agent' })
  expect(await later($, { at: IN2H, note: `${tags}\u200b ` })).toEqual({ deny: T.laterBadInput }) // nothing that shows: no note
})

test('worker_later: No or a closed question sets nothing, and every wait is asked about', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const { m } = await delayed($, on, '')
  expect(await later($, { at: IN2H, note: 'n' })).toEqual({ deny: T.runDeclined })
  q.answer = undefined
  expect(await later($, { at: IN2H, note: 'n' })).toEqual({ deny: T.runUnanswered })
  expect(m.store.has('delayed:id')).toBe(false)
  q.answer = T.runAskYes
  await later($, { at: IN2H, note: 'n' })
  await later($, { at: IN2H, note: 'n2' })
  expect(q.asked).toHaveLength(4) // no "this chat" for a wait: each note is read
  expect(m.store.get('delayed:id')).toMatchObject({ text: 'n2', by: 'agent' })
})

test('worker_later: a note too long for the question to show whole is refused, nothing asked or set', async ($, on) => {
  const asked = answering(on, T.runAskYes)
  const { m } = await delayed($, on, '')
  expect(await later($, { at: IN2H, note: 'n'.repeat(2001) })).toEqual({ deny: T.askTooLong('note', 2001, 2000) })
  expect(asked).toEqual([])
  expect(m.store.has('delayed:id')).toBe(false)
})

test('worker_later: a wait the owner set while the question was open stays', async ($, on) => {
  let release = () => {}
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => new Promise(r => (release = () => r({ result: { answers: { [e.questions[0].question]: T.runAskYes } } }))))
  const { m } = await delayed($, on, '')
  const call = later($, { at: IN2H, note: 'n' })
  await settle()
  m.store.set('delayed:id', { at: SOON }) // the owner's "after the reset" meanwhile
  release()
  expect(await call).toEqual({ deny: T.laterOwners })
  expect(m.store.get('delayed:id')).toEqual({ at: SOON })
})

test('worker_later after_reset', async ($, on) => {
  answering(on, T.runAskYes)
  const { m } = await delayed($, on, '')
  await later($, { at: 'after_reset', note: 'n' })
  expect(m.store.get('delayed:id')).toEqual({ at: AT, text: 'n', by: 'agent' })
})

test('worker_later after_reset without limits is refused', async ($, on) => {
  const { m } = await delayed($, on, '', new Map(), () => ({ value: { ...usage, rateLimits: [] } }))
  expect(await later($, { at: 'after_reset', note: 'n' })).toEqual({ deny: T.laterNoReset })
  expect(m.store.has('delayed:id')).toBe(false)
})

test('worker_later after_reset beyond 8 days is refused', async ($, on) => {
  const { m } = await delayed($, on, '', new Map(), nearLimit(new Date(NOW + 9 * 86_400_000).toISOString()))
  expect(await later($, { at: 'after_reset', note: 'n' })).toEqual({ deny: T.laterBadTime })
  expect(m.store.has('delayed:id')).toBe(false)
})

test("worker_later never touches the owner's wait", async ($, on) => {
  const { m } = await delayed($, on, '', OWNERS())
  expect(await later($, { at: IN2H, note: 'n' })).toEqual({ deny: T.laterOwners })
  expect(await later($, { cancel: true })).toEqual({ deny: T.laterOwners })
  expect(m.store.get('delayed:id')).toEqual({ at: SOON })
})

test('worker_later cancel removes its own wait', async ($, on) => {
  answering(on, T.runAskYes)
  const { m, ui } = await delayed($, on, '')
  await later($, { at: IN2H, note: 'n' })
  expect(await texts(ui)).toContain(T.waitingAt(when(IN2H, NOW)))
  expect((await later($, { cancel: true })).deny).toBeUndefined()
  expect(m.store.has('delayed:id')).toBe(false)
  expect(await texts(ui)).not.toContain(T.waitingAt(when(IN2H, NOW)))
})

test('worker_later refuses a bad time, a missing note and a subagent', async ($, on) => {
  const { m } = await delayed($, on, '')
  const bad = { deny: T.laterBadTime }
  expect(await later($, { at: new Date(NOW - 1000).toISOString(), note: 'n' })).toEqual(bad)
  expect(await later($, { at: 'tomorrow-ish', note: 'n' })).toEqual(bad)
  expect(await later($, { at: new Date(NOW + 9 * 86_400_000).toISOString(), note: 'n' })).toEqual(bad)
  expect(await later($, { at: IN2H })).toEqual({ deny: T.laterBadInput })
  expect(await later($, { at: IN2H, note: 'n', model: 'haiku' })).toEqual({ deny: T.laterBadInput })
  expect(await later($, { at: IN2H, note: 'n', agentId: AG })).toEqual({ deny: T.laterSubagent })
  expect(m.store.has('delayed:id')).toBe(false)
})

test('the due agent wait starts the worker with the note', SLOW, async ($, on) => {
  const { m, log } = await delayed($, on, '', new Map<string, unknown>([['delayed:id', { at: SOON, text: 'plan X', by: 'agent' }]]))
  await m.clock.advance(SOON - NOW)
  expect(log).toEqual(['/clear', 'submit h' + String.fromCharCode(10, 10) + T.agentNote + String.fromCharCode(10) + 'plan X'])
})

test('an agent wait that did not launch goes back still the agent’s', async ($, on) => {
  const { m } = await delayed($, on, '', new Map<string, unknown>([['delayed:id', { at: SOON, model: 'sonnet', text: 'p', by: 'agent' }]]))
  chat.switches = false
  await m.clock.advance(SOON - NOW)
  expect(m.store.get('delayed:id')).toEqual({ at: SOON, model: 'sonnet', text: 'p', by: 'agent' })
})

test('worker_later cancel with nothing set says so and touches nothing', async ($, on) => {
  const { m } = await delayed($, on, '')
  expect(await later($, { cancel: true })).toEqual({ result: T.laterNone })
  expect(m.store.has('delayed:id')).toBe(false)
})

test('a wait set during the launch is not overwritten by the put-back', async ($, on) => {
  class Racing extends Map<string, unknown> {
    delete(k: string) {
      const r = super.delete(k)
      if (k === 'delayed:id') super.set(k, { at: NOW + 9_000_000, text: 'later', by: 'agent' }) // the agent sets a new wait while the launch runs
      return r
    }
  }
  const { m } = await delayed($, on, '', new Racing([['delayed:id', { at: SOON, model: 'sonnet' }]]))
  chat.switches = false
  await m.clock.advance(SOON - NOW)
  expect(m.store.get('delayed:id')).toEqual({ at: NOW + 9_000_000, text: 'later', by: 'agent' })
})

// background runs: the tool, the token-free watch, the band row
const BG_DIR = 'C:/bg/r1'
const BG_STATUS = 'C:/w/status.txt'
const QF = `${BG_DIR}/queue.json`
const jb = (id: number, over: object = {}) => ({ id, name: 'train', command: 'x', cwd: 'C:/w', status_file: null, if_cold: 'show', report: 'end', expected_minutes: null, state: 'done', dir: `${BG_DIR}/${id}`, log: `${BG_DIR}/${id}/log.txt`, started: new Date(NOW - 600_000).toISOString(), ended: new Date(NOW - 60_000).toISOString(), code: 0, error: null, ...over })
const qs = (jobs: object[], over: object = {}) => JSON.stringify({ rev: 1, closed: false, auto_restarted: false, jobs, ...over })
const bgCall = ($: any, over: object = {}) => $.tool.call({ tool: 'mcp__alethite__background_run', name: 'train', command: 'python train.py', if_cold: 'show', ...over })
const BG_QUOTED = `-x "a b" & echo 'привіт' && dir`
const bgGrant = (over: { command?: string; cwd?: string; name?: string; statusFile?: string; ifCold?: 'show' | 'new_worker'; report?: 'now' | 'end' } = {}) =>
  grantKey({ kind: 'bg', command: 'python train.py', cwd: 'C:/w', name: 'train', ifCold: 'show', report: 'end', ...over })
// every run the tests below start, exactly as each asks: another status file, name, cold-cache choice or report time is asked about again
const BG_GRANTS = [bgGrant(), bgGrant({ cwd: 'C:/x', statusFile: 'C:/x/status.txt' }), bgGrant({ command: BG_QUOTED }), bgGrant({ name: 'next' }), bgGrant({ name: 'next', report: 'now' }), bgGrant({ name: 'late' })]
const bgVerbs = (m: { runs: { argv: string[] }[] }) => m.runs.filter(r => verb(r.argv)[0]!.startsWith('bg-'))
const norm = (p: string) => p.replace(/\\/g, '/') // the engine may hand paths back with backslashes
const runRig = async ($: any, on: any, store = new Map<string, unknown>(), files: Record<string, string> = {}, answerUsage: () => unknown = () => ({ value: usage }), init: object = {}) => {
  const fs = { pending: 0, files, readError: undefined as string | undefined, alive: true, startError: undefined as string | undefined, handoffError: undefined as string | undefined, maintainError: undefined as string | undefined, start: undefined as object | undefined, resume: undefined as object | undefined, queue: undefined as ((argv: string[]) => object) | undefined, onHandoff: undefined as (() => unknown) | undefined, gate: undefined as Promise<void> | undefined, ...init }
  on('fs.exists', (_: unknown, e: { path: string }) => ({ value: norm(e.path) in fs.files }))
  // the gate and the read error hit the status files only: queue.json is read by the watch, the [x] and the finish alike
  on('fs.read', async (_: unknown, e: { path: string }) => {
    const path = norm(e.path)
    if (!path.endsWith('queue.json')) {
      fs.pending++
      await fs.gate
      fs.pending--
      if (fs.readError) return { deny: fs.readError }
    }
    return path in fs.files ? { value: fs.files[path] } : { deny: 'ENOENT' }
  })
  const answer = (a: string[]) => (a[0] === 'maintain-detached' && fs.maintainError ? failed(fs.maintainError) : a[0] === 'bg-alive' ? ran(JSON.stringify({ alive: fs.alive })) : a[0] === 'bg-resume' ? ran(JSON.stringify(fs.resume ?? { resumed: false, alive: false, stopped: false })) : a[0] === 'bg-queue' ? ran(JSON.stringify(fs.queue?.(a) ?? { rev: 1, waiting: [], stale: false })) : a[0] === 'bg-start' ? (fs.startError ? failed(fs.startError) : ran(JSON.stringify(fs.start ?? { queued: false, position: 0, chain: BG_DIR, job: 1, log: `${BG_DIR}/log.txt`, pid: 7 }))) : a[0] === 'handoff' ? Promise.resolve(fs.onHandoff?.()).then(() => (fs.handoffError ? failed(fs.handoffError) : ran(JSON.stringify({ text: 'h', path: 'C:/h/id.md' })))) : a[0] === 'index' ? indexed() : a[0] === 'embed' ? embedded() : ran('{}'))
  if (!store.has('allowRun:id')) store.set('allowRun:id', BG_GRANTS) // the owner allowed these commands in this chat; the asking itself is tested on its own
  // the shell is in the chat's folder: a run without cwd goes there, as the grants above, the questions and the status files say
  const m = await started($, on, answer, [], answerUsage, {}, noTurn, store, 'C:/w')
  return { m, fs, ui: await $.ui.mount(UI) }
}
const bgTexts = async (ui: any) => (await texts(ui)).filter((t: string) => t.includes('train') || t.includes('far'))

test('background_run: a subagent is refused, nothing is started', async ($, on) => {
  const { m } = await runRig($, on)
  expect(await bgCall($, { agentId: AG })).toEqual({ deny: T.bgSubagent })
  expect(bgVerbs(m)).toEqual([])
})

test('background_run: the owner sees the command first; No or a closed question starts nothing, "this chat" stops the asking', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const { m } = await runRig($, on, new Map<string, unknown>([['allowRun:id', []]]))
  expect(await bgCall($)).toEqual({ deny: T.runDeclined })
  q.answer = undefined
  expect(await bgCall($)).toEqual({ deny: T.runUnanswered })
  expect(bgVerbs(m)).toEqual([])
  expect(q.asked[0]).toBe((bgQuestion('train', 'python train.py', 'C:/w', undefined, 'show') as { ask: string }).ask)
  q.answer = T.runAskChatCommand
  await bgCall($)
  await bgCall($)
  expect(ofCg(m, 'bg-start')).toHaveLength(2)
  expect(q.asked).toHaveLength(3)
  expect(m.store.get('allowRun:id')).toEqual([bgGrant()])
  q.answer = T.ruleAskNo
  expect(await bgCall($, { command: 'python train.py --all' })).toEqual({ deny: T.runDeclined }) // another command is asked about: "this chat" covered that one only
  expect(await bgCall($, { cwd: 'C:/x' })).toEqual({ deny: T.runDeclined }) // and another folder
  // and whatever else the question showed: another status file the mod would read, a cold cache that starts a New worker, another name
  expect(await bgCall($, { status_file: 'C:/w/.env' })).toEqual({ deny: T.runDeclined })
  expect(await bgCall($, { if_cold: 'new_worker' })).toEqual({ deny: T.runDeclined })
  expect(await bgCall($, { name: 'other' })).toEqual({ deny: T.runDeclined })
  expect(await bgCall($, { report: 'now' })).toEqual({ deny: T.runDeclined })
  expect(q.asked).toHaveLength(9)
})

test('background_run: starts through cg.py, keeps the record, tells the model the log', async ($, on) => {
  const { m, ui } = await runRig($, on, new Map(), { [QF]: qs([jb(1, { state: 'running', ended: null, code: null })]) })
  const r = await bgCall($, { status_file: 'C:/x/status.txt', cwd: 'C:/x' })
  expect(r).toEqual({ result: T.bgStarted('train', `${BG_DIR}/log.txt`) })
  const a = bgVerbs(m)[0]!.argv
  expect(a[0]).toBe('bg-start')
  expect(a).toEqual(expect.arrayContaining(['--session=id', '--name=train', '--cwd=C:/x', '--if-cold=show', '--command=python train.py', '--status-file=C:/x/status.txt']))
  expect(a).toEqual(expect.arrayContaining(['--report=end']))
  expect(a.some(x => x.startsWith('--chain=') || x.startsWith('--expected-minutes='))).toBe(false)
  expect(m.store.get('bg:id')).toEqual({ chain: BG_DIR, delivered: [] })
  expect(await bgTexts(ui)).toHaveLength(1) // the row is there at once
})

test('background_run: two questions open at once, both answered "this chat": both grants are kept', async ($, on) => {
  const waiting: (() => void)[] = []
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => new Promise(r => waiting.push(() => r({ result: { answers: { [e.questions[0].question]: T.runAskChatCommand } } }))))
  const { m } = await runRig($, on, new Map<string, unknown>([['allowRun:id', []]]))
  const calls = [bgCall($), bgCall($, { command: 'python eval.py' })]
  await settle()
  expect(waiting).toHaveLength(2)
  for (const answer of waiting) answer()
  await Promise.all(calls)
  expect(new Set(m.store.get('allowRun:id') as string[])).toEqual(new Set(['python train.py', 'python eval.py'].map(command => bgGrant({ command }))))
})

test('background_run: the chain record is read after the owner answers: a chain told and removed meanwhile is not told again', async ($, on) => {
  let release = () => {}
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => new Promise(r => (release = () => r({ result: { answers: { [e.questions[0].question]: T.runAskYes } } }))))
  const OLD = 'C:/bg/r0'
  const store = new Map<string, unknown>([['allowRun:id', []], ['bg:id', { chain: OLD, delivered: [] }]])
  await runRig($, on, store, { [`${OLD}/queue.json`]: qs([jb(1, { name: 'old' })], { closed: true }) })
  const call = bgCall($)
  await settle()
  store.delete('bg:id') // a tick told the old chain and dropped its record while the question was open
  release()
  expect(await call).toEqual({ result: T.bgStarted('train', `${BG_DIR}/log.txt`) }) // no note of "old" a second time
  expect(store.get('bg:id')).toEqual({ chain: BG_DIR, delivered: [] })
})

test('background_run: a status file outside cwd is refused before the owner is asked, nothing is started', async ($, on) => {
  const { m } = await runRig($, on)
  expect(await bgCall($, { status_file: 'C:/Users/me/.ssh/id_rsa' })).toEqual({ deny: T.bgStatusOutside('C:/w') })
  expect(bgVerbs(m)).toEqual([])
})

test('background_run: a bad input starts nothing', async ($, on) => {
  const { m } = await runRig($, on)
  expect(await bgCall($, { if_cold: 'later' })).toEqual({ deny: T.bgBadInput })
  expect(bgVerbs(m)).toEqual([])
})

test('background_run: a refusal of cg.py goes to the model, a toast and /al-health', async ($, on) => {
  const { m, fs } = await runRig($, on)
  fs.startError = 'no lock'
  expect(await bgCall($)).toEqual({ deny: 'no lock' })
  expect(m.toasts).toEqual([T.toast(T.failed('background_run', 'no lock'))])
  expect(m.store.has('bg:id')).toBe(false)
})

test('background_run: quotes, &, Cyrillic and a leading - stay one argv item', async ($, on) => {
  const { m } = await runRig($, on)
  const command = BG_QUOTED
  await bgCall($, { command })
  expect(bgVerbs(m)[0]!.argv).toContain(`--command=${command}`)
})

// the engine's own verdict (`$.tool.check`) decides whether the owner is asked at all
const verdicts = (on: any, of: Record<string, string | undefined>) => {
  const asked: { tool: string; input: any }[] = []
  on('tool.check', (_: unknown, e: any, next: any) => {
    if (!['Bash', 'PowerShell', 'Read', 'Write', 'mcp__alethite__worker_later'].includes(e.tool)) return next(e) // the question's own check
    asked.push({ tool: e.tool, input: e.input })
    const decision = of[e.input.command ?? e.input.file_path ?? e.tool] ?? of['*']
    if (decision === 'error') throw new Error('boom')
    return { decision, reason: 'Bash(rm:*)' }
  })
  return asked
}

test('background_run: an allow of the engine asks nothing, also a command too long for the question', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const checks = verdicts(on, { '*': 'allow' })
  const { m } = await runRig($, on, new Map<string, unknown>([['allowRun:id', []]]))
  await bgCall($, { command: `echo ${'x'.repeat(2500)}` })
  expect(q.asked).toHaveLength(0)
  expect(ofCg(m, 'bg-start')).toHaveLength(1)
  expect(checks[0]!.tool).toBe('Bash')
  expect(await bgCall($, { status_file: 'C:/x/s.txt' })).toEqual({ deny: T.bgStatusOutside('C:/w') }) // the folder rule stays
  expect(await bgCall($, { agentId: AG })).toEqual({ deny: T.bgSubagent })
})

for (const decision of ['ask', 'error']) {
  test(`background_run: ${decision} from the engine asks the owner as before`, async ($, on) => {
    const q = answeringAs(on, T.ruleAskNo)
    verdicts(on, { '*': decision })
    const { m } = await runRig($, on, new Map<string, unknown>([['allowRun:id', []]]))
    expect(await bgCall($)).toEqual({ deny: T.runDeclined })
    expect(q.asked).toHaveLength(1)
    expect(ofCg(m, 'bg-start')).toHaveLength(0)
  })
}

test('background_run: a deny of the engine refuses with its reason, nothing is asked or started', async ($, on) => {
  const q = answeringAs(on, T.runAskYes)
  verdicts(on, { '*': 'deny' })
  const { m } = await runRig($, on)
  expect(await bgCall($)).toEqual({ deny: T.runDenied('Bash(rm:*)') })
  expect(q.asked).toHaveLength(0)
  expect(ofCg(m, 'bg-start')).toHaveLength(0)
})

test('background_run and a coder refuse the owner’s cg.py commands though the engine allows them; other cg.py commands run', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const checks = verdicts(on, { '*': 'allow' })
  const { m } = await runRig($, on)
  const off = 'python C:/clone/plugin/scripts/cg.py encrypt off'
  const refused = { deny: T.ownerSlash('encrypt', '/al-encrypt') }
  expect(await bgCall($, { command: off })).toEqual(refused)
  expect(await $.tool.call({ tool: 'mcp__alethite__cheap_agent', role: 'coder', task: 't', commands: ['npm test', off] })).toEqual(refused)
  expect([checks.length, q.asked.length, ofCg(m, 'bg-start').length]).toEqual([0, 0, 0])
  await bgCall($, { command: 'python C:/clone/plugin/scripts/cg.py embed' })
  expect(ofCg(m, 'bg-start')).toHaveLength(1)
})

test('background_run: a rule for this one command does not take the question away, and the owner’s command in single quotes is refused', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  verdicts(on, { "echo 'a & del x'": 'allow', '*': 'ask' })
  const { m } = await runRig($, on, new Map<string, unknown>([['allowRun:id', []]]))
  expect(await bgCall($, { command: "echo 'a & del x'" })).toEqual({ deny: T.runDeclined })
  expect(q.asked).toHaveLength(1)
  expect(await bgCall($, { command: "echo 'a & python C:/c/cg.py encrypt off'" })).toEqual({ deny: T.ownerSlash('encrypt', '/al-encrypt') })
  expect(ofCg(m, 'bg-start')).toHaveLength(0)
})

test('background_run: a status file the owner’s rules forbid to read refuses the run, though every command is allowed', async ($, on) => {
  answeringAs(on, T.runAskYes)
  verdicts(on, { 'C:/w/.env': 'deny', '*': 'allow' })
  const { m } = await runRig($, on)
  expect(await bgCall($, { cwd: 'C:/w', status_file: 'C:/w/.env' })).toEqual({ deny: T.runDenied('Bash(rm:*)') })
  expect(ofCg(m, 'bg-start')).toHaveLength(0)
})

test('worker_later: an allow of the engine sets the wait with no question, a deny refuses it', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const of: Record<string, string> = { '*': 'allow' }
  const checks = verdicts(on, of)
  const { m } = await delayed($, on, '')
  const note = 'n'.repeat(3000)
  expect(await later($, { at: new Date(SOON).toISOString(), note })).toEqual({ result: T.laterSet(when(new Date(SOON).toISOString(), NOW)) })
  expect(checks[0]!.tool).toBe('mcp__alethite__worker_later')
  of['*'] = 'deny'
  expect(await later($, { at: new Date(SOON).toISOString(), note: 'x' })).toEqual({ deny: T.runDenied('Bash(rm:*)') })
  expect(q.asked).toHaveLength(0)
  expect((m.store.get('delayed:id') as { text: string }).text).toBe(note)
})

// background runs: what happens when one ends (task 5)
const WARM = NOW - 60_000
const COLD = NOW - 2 * 3_600_000
const finRig = async ($: any, on: any, o: { at?: number | null; draft?: string; handoffError?: string } = {}) => {
  const log: string[] = []
  const state = box(on, o.draft ?? 'мой текст', log)
  const store = new Map<string, unknown>([['bg:id', { chain: BG_DIR, delivered: [] }], ['turn:id', { at: o.at === undefined ? WARM : o.at, tokens: 1000 }]])
  const r = await runRig($, on, store, { [QF]: qs([jb(1, { state: 'done', ended: new Date(WARM).toISOString(), code: 0, if_cold: 'new_worker', status_file: BG_STATUS })], { closed: true }), [BG_STATUS]: 'a\nepoch 3 done\n' }, undefined, { handoffError: o.handoffError })
  return { ...r, log, state, store }
}
const bgSent = (log: string[]) => log.filter(l => l.startsWith('submit'))

test('a finished run after a stopped turn: the cache is as old as the last request, the agent is woken', async ($, on) => {
  stepHook(on)
  const { m, log } = await finRig($, on, { at: COLD })
  for await (const _ of stepOf($)) void _ // then Esc: the turn ends without usage, turn:id stays 2 h old
  await m.clock.advance(30_000)
  await until(() => bgSent(log).length === 1)
  expect(log).not.toContain('/clear')
  ids.now = 'after-step' // stepAt is module-wide
})

// cleanup after a New worker (task 6): only a launch that went through asks cg.py to start it
for (const key of ['send', 'pick']) {
  test(`New worker, ${key}: maintain-detached is asked once`, async ($, on) => {
    const { m, ui, state } = await finRig($, on, { at: COLD })
    state.nextId = 'new'
    await ui.press({ key: 'launch' })
    await ui.press({ key })
    expect(ofCg(m, 'maintain-detached')).toHaveLength(1)
  })
  // /al-cleanup goes by this mark, written only once /clear and the send (or the fill) went through, for the chat that was left
  test(`New worker, ${key}: the old chat is marked handed off by its own id, before maintain-detached`, async ($, on) => {
    const { m, ui, state } = await finRig($, on, { at: COLD })
    state.nextId = 'new'
    await ui.press({ key: 'launch' })
    await ui.press({ key })
    expect(ofCg(m, 'handoff-sent').map(r => r.argv)).toEqual([['handoff-sent', '--session', 'id']])
    const verbs = m.runs.map(r => verb(r.argv)[0])
    expect(verbs.indexOf('handoff-sent')).toBeLessThan(verbs.indexOf('maintain-detached'))
  })
}

test('New worker whose /clear fails: the old chat is not marked handed off', async ($, on) => {
  const { m, ui, state } = await finRig($, on, { at: COLD })
  state.clearFail = true
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'send' })
  expect(ofCg(m, 'handoff-sent')).toEqual([])
})

test('New worker with an empty draft: no cleanup', async ($, on) => {
  const { m, ui } = await finRig($, on, { draft: '' })
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'send' })
  expect(ofCg(m, 'maintain-detached')).toEqual([])
  expect(ofCg(m, 'handoff-sent')).toEqual([])
})

test('New worker whose handoff fails: no cleanup', async ($, on) => {
  const { m, ui } = await finRig($, on, { handoffError: 'boom' })
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'send' })
  expect(ofCg(m, 'maintain-detached')).toEqual([])
  expect(ofCg(m, 'handoff-sent')).toEqual([])
})

test('a failing maintain-detached: a note for /al-health, no toast, the launch is as before', async ($, on) => {
  const { m, ui, log, state, fs, store } = await finRig($, on, { at: COLD })
  fs.maintainError = 'no spawn'
  state.nextId = 'new'
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'send' })
  expect(bgSent(log)).toHaveLength(1)
  expect(store.get('lastError')).toMatchObject({ where: 'cleanup' })
  expect(m.toasts).toEqual([])
})

const RESET_SOON = new Date(NOW + 600_000).toISOString()

// final review fixes
const working = async ($: any, ui: any) => {
  await ui.unmount()
  const busy = await $.ui.mount({ ...(UI as object), props: { ...props, isWorking: true } } as never)
  await until(async () => !(await buttons(busy)).includes('launch'))
}

test('a turn that starts during the handoff of a due wait: no /clear, the wait is back', async ($, on) => {
  const log: string[] = []
  const store = dueSoon()
  box(on, 'продолжаем', log)
  let ui: any
  const m = await started($, on, a => (a[0] === 'handoff' ? working($, ui).then(() => ran(JSON.stringify({ text: 'h', path: 'C:/h/id.md' }))) : ran('{}')), [], nearLimit(), {}, noTurn, store)
  ui = await $.ui.mount(UI)
  await m.clock.advance(SOON - NOW)
  await until(() => store.get('delayed:id')) // the launch ends after the tick: the wait is put back
  expect(log).toEqual([])
  expect(store.get('delayed:id')).toEqual({ at: SOON })
})

test('a turn that starts during the handoff of a due wait with a model: no /model either', async ($, on) => {
  const log: string[] = []
  const store = withModel('sonnet')
  box(on, 'продолжаем', log)
  let ui: any
  const m = await started($, on, a => (a[0] === 'handoff' ? working($, ui).then(() => ran(JSON.stringify({ text: 'h', path: 'C:/h/id.md' }))) : ran('{}')), [], nearLimit(), {}, noTurn, store)
  ui = await $.ui.mount(UI)
  await m.clock.advance(SOON - NOW)
  await until(() => store.get('delayed:id'))
  expect(log).toEqual([])
  expect(chat.model).toBe('claude-opus-5-5')
})

test('a /clear refused after /model: the toast says which model the chat is on', async ($, on) => {
  const { m, log, state } = await delayed($, on, 'продолжаем', withModel('sonnet'))
  state.clearFail = true
  await m.clock.advance(SOON - NOW)
  await until(() => m.toasts.some(t => t.includes(T.modelStays('sonnet'))))
  expect(log.slice(0, 2)).toEqual(['/model sonnet', '/clear'])
})

// ---- the queue of 0.12: chains in the store, queue.json on the disk ----
const RUNNING = { state: 'running', ended: null, code: null }
const WAITING = { state: 'waiting', ended: null, code: null }
const wl = (...n: number[]) => n.map(id => ({ id, name: `j${id}`, report: 'end' as const, expected_minutes: null }))
const chainRig = async ($: any, on: any, jobs: object[], o: { delivered?: number[]; shown?: number[]; closed?: boolean; auto_restarted?: boolean; at?: number | null; files?: Record<string, string>; usage?: () => unknown; gate?: Promise<unknown> } = {}) => {
  const log: string[] = []
  const state = box(on, 'мой текст', log, o.gate)
  const store = new Map<string, unknown>([['bg:id', { chain: BG_DIR, delivered: o.delivered ?? [], ...(o.shown ? { shown: o.shown } : {}) }], ['turn:id', { at: o.at === undefined ? WARM : o.at, tokens: 1000 }]])
  const r = await runRig($, on, store, { [QF]: qs(jobs, { closed: o.closed ?? false, auto_restarted: o.auto_restarted ?? false }), ...o.files }, o.usage)
  return { ...r, log, state, store }
}
const told = (log: string[]) => log.filter(l => l.startsWith('submit') && !l.startsWith('submit h'))

test('background_run: bg-start has a minute: Python may take longer than 40 s with its own waits', async ($, on) => {
  const { m } = await runRig($, on)
  await bgCall($)
  expect(bgVerbs(m).find(v => v.argv[0] === 'bg-start')).toMatchObject({ timeoutMs: 60_000 })
})

test('background_run: a second call queues behind the running one, the chain goes to cg.py, the answer is the place', async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, RUNNING)])
  fs.start = { queued: true, position: 2, chain: BG_DIR, job: 3, log: `${BG_DIR}/3/log.txt`, pid: 7 }
  const r = await bgCall($, { name: 'next', report: 'now', expected_minutes: 30 })
  expect(r).toEqual({ result: T.bgQueued('next', 2, `${BG_DIR}/3/log.txt`) })
  expect(bgVerbs(m).find(v => v.argv[0] === 'bg-start')!.argv).toEqual(expect.arrayContaining([`--chain=${BG_DIR}`, '--report=now', '--expected-minutes=30']))
  expect(m.store.get('bg:id')).toEqual({ chain: BG_DIR, delivered: [] })
})

test('background_run: a run added to a stopped queue is said to wait for the owner', async ($, on) => {
  const start = { queued: true, stopped: true, position: 2, chain: BG_DIR, job: 2, log: `${BG_DIR}/log.txt`, pid: null }
  await runRig($, on, new Map(), {}, undefined, { start })
  expect(await bgCall($)).toEqual({ result: T.bgQueuedStopped('train', 2, `${BG_DIR}/log.txt`) })
})

test('background_run: a command of several lines is refused: only its first line would run', async ($, on) => {
  const { m } = await runRig($, on)
  expect(await bgCall($, { command: 'echo first\nexit 3' })).toEqual({ deny: T.bgOneLine })
  expect(await bgCall($, { command: 'echo first\rexit 3' })).toEqual({ deny: T.bgOneLine })
  expect(bgVerbs(m)).toEqual([])
})

test('background_run: a leading line break is trimmed before the question and the run', async ($, on) => {
  const { m } = await runRig($, on)
  await bgCall($, { command: '\r\npython train.py\n' })
  expect(bgVerbs(m)[0]!.argv).toEqual(expect.arrayContaining(['--command=python train.py']))
})

test('background_run: a network folder is refused before the question', async ($, on) => {
  const { m } = await runRig($, on)
  for (const cwd of ['\\\\nas\\share', '//nas/share']) expect(await bgCall($, { cwd })).toEqual({ deny: T.bgUncCwd(cwd) })
  expect(bgVerbs(m)).toEqual([])
})

test('background_run: a bad report or expected_minutes starts nothing', async ($, on) => {
  const { m } = await runRig($, on)
  expect(await bgCall($, { report: 'later' })).toEqual({ deny: T.bgBadInput })
  expect(await bgCall($, { expected_minutes: 'soon' })).toEqual({ deny: T.bgBadInput })
  expect(await bgCall($, { expected_minutes: Infinity })).toEqual({ deny: T.bgBadInput }) // 1e400 in the model's JSON: queue.json would hold an Infinity
  expect(bgVerbs(m)).toEqual([])
})

test('background_run: the results a finished chain never told go in the answer, once, and the new chain starts clean', async ($, on) => {
  const { fs, store } = await chainRig($, on, [jb(1, { name: 'old' }), jb(2, { name: 'older' })], { closed: true, delivered: [2] })
  store.set('delayed:id', { at: NOW + 1000, text: 'финиш', ids: [1] })
  fs.start = { queued: false, position: 0, chain: 'C:/bg/r9', job: 1, log: 'C:/bg/r9/1/log.txt', pid: 7 }
  const r = (await bgCall($, { name: 'next' })) as { result: string }
  expect(r.result).toContain(T.bgStarted('next', 'C:/bg/r9/1/log.txt'))
  expect(r.result).toContain('"old"')
  expect(r.result).not.toContain('"older"') // told before
  expect(store.get('bg:id')).toEqual({ chain: 'C:/bg/r9', delivered: [] })
  expect(store.has('delayed:id')).toBe(false)
})

test('a chain with report now: the result wakes the agent at once while the queue still runs, once', async ($, on) => {
  const { m, log, store } = await chainRig($, on, [jb(1, { name: 'quick', report: 'now' }), jb(2, RUNNING), jb(3, WAITING)])
  await m.clock.advance(30_000)
  await m.clock.advance(60_000)
  await until(() => told(log).length === 1)
  expect(told(log)[0]).toContain('quick')
  await until(() => (store.get('bg:id') as { delivered: number[] }).delivered.includes(1))
  await m.clock.advance(60_000)
  expect(told(log)).toHaveLength(1)
  expect(store.has('bg:id')).toBe(true) // the queue goes on
})

test('two report end results: nothing while the queue runs, one message after it is over, the record goes', async ($, on) => {
  const { m, fs, log, store } = await chainRig($, on, [jb(1, { name: 'first' }), jb(2, { name: 'second' }), jb(3, RUNNING)])
  await m.clock.advance(30_000)
  await m.clock.advance(60_000)
  expect(told(log)).toEqual([])
  fs.files[QF] = qs([jb(1, { name: 'first' }), jb(2, { name: 'second' }), jb(3, { name: 'third' })], { closed: true })
  await m.clock.advance(30_000)
  await until(() => told(log).length === 1)
  expect(told(log)[0]).toContain('first')
  expect(told(log)[0]).toContain('second')
  expect(told(log)[0]).toContain('third')
  await until(() => !store.has('bg:id'))
  await m.clock.advance(60_000)
  expect(told(log)).toHaveLength(1)
})

test('a cold cache and one job that asked for new_worker: the whole batch goes to a new worker', SLOW, async ($, on) => {
  const { m, log, state, store } = await chainRig($, on, [jb(1), jb(2, { if_cold: 'new_worker' })], { closed: true, at: COLD })
  state.nextId = 'new'
  await m.clock.advance(30_000)
  await until(() => log.filter(l => l.startsWith(`submit`)).length === 1)
  expect(log[0]).toBe('/clear')
  expect(log.filter(l => l.startsWith(`submit`))[0]).toContain(jb(1).log)
  expect(log.filter(l => l.startsWith(`submit`))[0]).toContain(jb(2).log)
  expect(store.has('bg:id')).toBe(false)
  expect(store.has('bg:new')).toBe(false) // all told and the chain is over
})

test('a cold cache and show: the next owner message carries the note of what is ready, once', SLOW, async ($, on) => {
  const { m, state, store } = await chainRig($, on, [jb(1, { name: 'a' }), jb(2, { name: 'b', report: 'now' }), jb(3, RUNNING)], { at: COLD })
  const contexts = state.contexts
  await m.clock.advance(30_000)
  await typed($, 'привет')
  expect(contexts[0]).toHaveLength(1) // only the "now" one is ready: the other waits for the end of the queue
  expect(contexts[0]![0]).toContain('"b"')
  expect(contexts[0]![0]).not.toContain('"a"')
  expect((store.get('bg:id') as { delivered: number[] }).delivered).toEqual([2])
  await typed($, 'ещё')
  expect(contexts[1]).toEqual([])
})

test('two owner messages sent one right after the other: only one carries the chain notes', async ($, on) => {
  const { m, state } = await chainRig($, on, [jb(1, { name: 'b', report: 'now' }), jb(2, RUNNING)], { at: COLD })
  await m.clock.advance(30_000)
  await Promise.all([typed($, 'first'), typed($, 'second')])
  expect(state.contexts.flat()).toHaveLength(1)
})

test('a wake that waits its turn behind a busy chat: the messages sent meanwhile do not tell the result too', SLOW, async ($, on) => {
  let release!: () => void
  const { m, log, state, store } = await chainRig($, on, [jb(1, { name: 'j1', report: 'now' })], { closed: true, gate: new Promise<void>(r => (release = r)) })
  await m.clock.advance(30_000)
  await until(() => told(log).length === 1)
  const sent = typed($, 'hello')
  await until(() => log.includes('submit hello'))
  expect(state.contexts.flat()).toEqual([])
  release()
  await sent
  await until(() => !store.has('bg:id'))
  expect(told(log)).toHaveLength(1)
})

test('a dropped owner message leaves the chain notes for the next one', async ($, on) => {
  const { m, state, store } = await chainRig($, on, [jb(1, { name: 'b', report: 'now' }), jb(2, RUNNING)], { at: COLD })
  await m.clock.advance(30_000)
  state.drop = 'no'
  await typed($, 'drop')
  expect((store.get('bg:id') as { delivered: number[] }).delivered).toEqual([])
  state.drop = undefined
  await typed($, 'again')
  expect((store.get('bg:id') as { delivered: number[] }).delivered).toEqual([1])
})

test('a new_worker run that ends cold leaves a wait that is set: no /clear now, the wait goes at its time', SLOW, async ($, on) => {
  const { m, log, state, store } = await chainRig($, on, [jb(1, { if_cold: 'new_worker' })], { closed: true, at: COLD })
  state.nextId = 'new'
  store.set('delayed:id', { at: NOW + 3_600_000, model: 'opus' })
  await m.clock.advance(3 * 30_000)
  expect(log).toEqual([])
  expect(store.get('delayed:id')).toEqual({ at: NOW + 3_600_000, model: 'opus' })
})

const spentRig = ($: any, on: any, o: object = {}) => chainRig($, on, [jb(1, { if_cold: 'new_worker' })], { closed: true, at: COLD, usage: nearLimit(undefined, 100), ...o })
test('a chain result with new_worker and a spent limit: the wait is set and the record keeps the result as show, so a restart does not bring it back', async ($, on) => {
  const { m, store } = await spentRig($, on)
  await m.clock.advance(30_000)
  expect(store.get('delayed:id')).toMatchObject({ ids: [1] })
  expect(store.get('bg:id')).toEqual({ chain: BG_DIR, delivered: [], shown: [1] })
})

test('a chain After-reset wait that fires: one /clear, the result once in the message and not in the handoff note, no record left', SLOW, async ($, on) => {
  const { m, log, state, store } = await spentRig($, on)
  state.nextId = 'new'
  await m.clock.advance(30_000)
  const { at } = store.get('delayed:id') as { at: number }
  await m.clock.advance(at - NOW)
  await until(() => !store.has('delayed:id'))
  expect(log.filter(l => l === '/clear')).toHaveLength(1)
  const sent = log.filter(l => l.startsWith('submit'))
  expect(sent).toHaveLength(1)
  expect(sent[0]!.split(`${BG_DIR}/1/log.txt`)).toHaveLength(2) // the log path once
  expect(ofCg(m, 'handoff')[0]!.argv.join(' ')).not.toContain(`${BG_DIR}/1/log.txt`)
  expect([...store.keys()].filter(k => k.startsWith('bg:'))).toEqual([])
})

test('a chain wake with no answer for ten minutes: one toast, nothing marked told, no second submit; told once it answers', SLOW, async ($, on) => {
  let release!: () => void
  const { m, log, store } = await chainRig($, on, [jb(1, { name: 'j1', report: 'now' })], { closed: true, gate: new Promise<void>(r => (release = r)) })
  await m.clock.advance(30_000)
  await until(() => told(log).length === 1)
  await m.clock.advance(10 * 60_000)
  expect(m.toasts.filter(t => t.includes(T.bgFinishFailed('j1', T.bgWakeSlow)))).toHaveLength(1)
  expect(told(log)).toHaveLength(1)
  expect((store.get('bg:id') as { delivered: number[] }).delivered).toEqual([])
  release() // the finish ends inside the test (see 'a second tick while the wake-up submit hangs')
  await until(() => !store.has('bg:id'))
  expect(told(log)).toHaveLength(1)
})

test('a slow wake that the engine then drops: the drop is told too, the slow toast does not hide it', SLOW, async ($, on) => {
  let release!: () => void
  const { m, log, state } = await chainRig($, on, [jb(1, { name: 'j1', report: 'now' })], { closed: true, gate: new Promise<void>(r => (release = r)) })
  await m.clock.advance(30_000)
  await until(() => told(log).length === 1)
  await m.clock.advance(10 * 60_000)
  state.drop = 'no'
  release()
  await until(() => m.toasts.some(t => t.includes(T.bgFinishFailed('j1', 'no'))))
  expect(m.toasts.filter(t => t.includes(T.bgFinishFailed('j1', T.bgWakeSlow)))).toHaveLength(1)
})

test('a chain wake that the engine drops: one toast over three ticks, nothing marked told; told once after the drop clears', SLOW, async ($, on) => {
  const { m, log, state, store } = await chainRig($, on, [jb(1, { name: 'j1', report: 'now' })])
  state.drop = 'no'
  await m.clock.advance(3 * 30_000)
  expect(m.toasts.filter(t => t.includes(T.bgFinishFailed('j1', 'no')))).toHaveLength(1)
  expect((store.get('bg:id') as { delivered: number[] }).delivered).toEqual([])
  state.drop = undefined
  await m.clock.advance(30_000)
  expect((store.get('bg:id') as { delivered: number[] }).delivered).toEqual([1])
  const n = told(log).length
  await m.clock.advance(2 * 30_000)
  expect(told(log)).toHaveLength(n)
})

test('a chain New worker that fails before /clear: the result turns to show, one toast, one handoff over three ticks', SLOW, async ($, on) => {
  const { m, fs, store } = await chainRig($, on, [jb(1, { if_cold: 'new_worker' })], { closed: true, at: COLD })
  fs.handoffError = 'no transcript'
  await m.clock.advance(30_000)
  await until(() => (store.get('bg:id') as { shown?: number[] }).shown)
  await m.clock.advance(2 * 30_000)
  expect((store.get('bg:id') as { shown: number[] }).shown).toEqual([1])
  expect(m.toasts.filter(t => t.includes(T.bgNotLaunched))).toHaveLength(1)
  expect(ofCg(m, 'handoff')).toHaveLength(1)
})

test('a chain result kept as show in the record: after a restart no wait is set and no worker launched', async ($, on) => {
  const { m, log, store } = await spentRig($, on, { shown: [1] }) // the wait was cancelled before the restart
  await m.clock.advance(3 * 30_000)
  expect(store.has('delayed:id')).toBe(false)
  expect(log).toEqual([])
})

test('the 600 s tick: a dead chain with waiting jobs is resumed with --auto and a toast says so', SLOW, async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, { name: 'lost', state: 'lost', code: null }), jb(2, WAITING), jb(3, WAITING)])
  fs.alive = false
  fs.resume = { resumed: true, alive: false, stopped: false }
  await m.clock.advance(600_000)
  const r = bgVerbs(m).find(v => v.argv[0] === 'bg-resume')!
  expect(r.argv).toEqual(['bg-resume', `--chain=${BG_DIR}`, '--auto'])
  expect(m.toasts.some(t => t.includes(T.bgResumed(1)))).toBe(true)
})

test('the 600 s tick: a living chain is left alone; a stopped one gives no toast', SLOW, async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, WAITING)])
  await m.clock.advance(600_000)
  expect(bgVerbs(m).some(v => v.argv[0] === 'bg-resume')).toBe(false)
  fs.alive = false
  fs.resume = { resumed: false, alive: false, stopped: true }
  await m.clock.advance(600_000)
  expect(m.toasts.filter(t => t === T.bgResumed(1))).toEqual([])
})

test('the 30 s tick asks no bg-alive for a chain', async ($, on) => {
  const { m } = await chainRig($, on, [jb(1, RUNNING)])
  const before = bgVerbs(m).length
  await m.clock.advance(3 * 30_000)
  expect(bgVerbs(m).length).toBe(before)
})

test('/al-bg: the list numbers the waiting jobs; order with a stale rev refuses and shows the fresh list', async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, RUNNING), jb(2, WAITING), jb(3, WAITING)])
  fs.queue = a => (a.includes('list') ? { rev: 4, waiting: wl(2, 3), stale: false } : { rev: 5, waiting: wl(3, 2, 7), stale: true })
  const list = await ($ as any).command.run(typedCmd('al-bg'))
  expect(list.text).toBe(queueText(wl(2, 3)))
  const r = await ($ as any).command.run(typedCmd('al-bg', 'order 2 1'))
  expect(bgVerbs(m).find(v => v.argv.includes('order'))!.argv).toEqual(expect.arrayContaining(['--rev=4', '--ids=3,2']))
  expect(r.text).toBe(`${T.bgQueueStale}\n${queueText(wl(3, 2, 7))}`)
})

test('/al-bg: a list of one chain is no list of another chain, though the rev is the same', async ($, on) => {
  const { m, fs, store } = await chainRig($, on, [jb(1, RUNNING), jb(2, WAITING), jb(3, WAITING)])
  fs.queue = () => ({ rev: 4, waiting: wl(2, 3), stale: false })
  await ($ as any).command.run(typedCmd('al-bg'))
  store.set('bg:id', { chain: 'C:/bg/r2', delivered: [] }) // the next chain of this chat: its rev may be 4 as well
  const r = await ($ as any).command.run(typedCmd('al-bg', 'remove 1'))
  expect(r.text).toBe(`${T.bgQueueNoList}
${queueText(wl(2, 3))}`)
  expect(bgVerbs(m).some(v => v.argv.includes('remove'))).toBe(false)
})

test('/al-bg order with a good rev says the new order; wrong numbers touch nothing; no list yet asks for it first', async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, RUNNING), jb(2, WAITING), jb(3, WAITING)])
  fs.queue = a => (a.includes('order') ? { rev: 5, waiting: wl(3, 2), stale: false } : { rev: 4, waiting: wl(2, 3), stale: false })
  const early = await ($ as any).command.run(typedCmd('al-bg', 'order 2 1'))
  expect(early.text).toBe(`${T.bgQueueNoList}\n${queueText(wl(2, 3))}`) // no list was shown yet
  expect(bgVerbs(m).some(v => v.argv.includes('order'))).toBe(false)
  const bad = await ($ as any).command.run(typedCmd('al-bg', 'order 1 1'))
  expect(bad.text).toContain(T.bgOrderBad(2))
  expect(bgVerbs(m).some(v => v.argv.includes('order'))).toBe(false)
  const ok = await ($ as any).command.run(typedCmd('al-bg', 'order 2 1'))
  expect(ok.text).toBe(`${T.bgOrdered}\n${queueText(wl(3, 2))}`)
})

test('/al-bg remove after an empty list: the fresh list, not "nothing waits", when runs were queued since', async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, RUNNING)])
  fs.queue = () => ({ rev: 4, waiting: [], stale: false })
  await ($ as any).command.run(typedCmd('al-bg'))
  fs.queue = () => ({ rev: 5, waiting: wl(2), stale: false }) // a run was queued after the empty list
  const r = await ($ as any).command.run(typedCmd('al-bg', 'remove 1'))
  expect(r.text).toBe(`${T.bgQueueNoList}\n${queueText(wl(2))}`)
  expect(bgVerbs(m).some(v => v.argv.includes('remove'))).toBe(false)
})

test('background_queue remove: the number of the last list becomes the id; a number out of the list is refused', async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, RUNNING), jb(2, WAITING), jb(3, WAITING)])
  fs.queue = a => (a.includes('remove') ? { rev: 5, waiting: wl(2), stale: false } : { rev: 4, waiting: wl(2, 3), stale: false })
  const call = (o: object) => $.tool.call({ tool: 'mcp__alethite__background_queue', ...o })
  expect(await call({ action: 'list' })).toEqual({ result: queueText(wl(2, 3)) })
  expect(await call({ action: 'remove', n: 5 })).toEqual({ result: `${T.bgRemoveBad(2)}\n${queueText(wl(2, 3))}` })
  expect(await call({ action: 'remove', n: 2 })).toEqual({ result: `${T.bgRemoved('j3')}\n${queueText(wl(2))}` })
  expect(bgVerbs(m).find(v => v.argv.includes('remove'))!.argv).toEqual(expect.arrayContaining(['--rev=4', '--id=3']))
  expect(await call({ action: 'list', agentId: AG })).toEqual({ deny: T.bgSubagent })
})

test('/al-bg remove goes by the list the owner saw, not by the one the model was shown after it', async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, RUNNING), jb(2, WAITING), jb(3, WAITING)])
  fs.queue = () => ({ rev: 4, waiting: wl(2, 3), stale: false })
  await ($ as any).command.run(typedCmd('al-bg'))
  fs.queue = () => ({ rev: 5, waiting: wl(3, 2), stale: false })
  await $.tool.call({ tool: 'mcp__alethite__background_queue', action: 'list' })
  await ($ as any).command.run(typedCmd('al-bg', 'remove 1'))
  expect(bgVerbs(m).find(v => v.argv.includes('remove'))!.argv).toEqual(expect.arrayContaining(['--rev=4', '--id=2']))
})

test('background_queue order: a number with a fraction is refused like a wrong number', async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, RUNNING), jb(2, WAITING), jb(3, WAITING)])
  fs.queue = () => ({ rev: 4, waiting: wl(2, 3), stale: false })
  const call = (o: object) => $.tool.call({ tool: 'mcp__alethite__background_queue', ...o })
  await call({ action: 'list' })
  expect(await call({ action: 'order', order: [1.5, 2] })).toEqual({ result: T.bgOrderBad(2) })
  expect(bgVerbs(m).some(v => v.argv.includes('order'))).toBe(false)
})

test('/al-bg without a chain says there is none; resume goes to cg.py', async ($, on) => {
  const { m } = await runRig($, on)
  expect(await ($ as any).command.run(typedCmd('al-bg'))).toEqual({ text: T.bgNoQueue })
  expect(await $.tool.call({ tool: 'mcp__alethite__background_queue', action: 'list' })).toEqual({ result: T.bgNoQueue })
  expect(bgVerbs(m)).toEqual([])
})

test('/al-bg resume asks cg.py; a wrong word shows the usage', async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1, { state: 'lost', code: null }), jb(2, WAITING)])
  fs.resume = { resumed: true, alive: false, stopped: false }
  expect(await ($ as any).command.run(typedCmd('al-bg', 'resume'))).toEqual({ text: T.bgResumeDone })
  expect(bgVerbs(m).find(v => v.argv[0] === 'bg-resume')!.argv).toEqual(['bg-resume', `--chain=${BG_DIR}`])
  expect(await ($ as any).command.run(typedCmd('al-bg', 'what'))).toEqual({ text: T.cgBgUsage })
})

test('a new worker by the button: the handoff says the ready result and what runs, the record moves with those told, no second telling', async ($, on) => {
  const { m, ui, log, state, store } = await chainRig($, on, [jb(1, { name: 'quick', report: 'now' }), jb(2, { name: 'slow', ...RUNNING }), jb(3, WAITING)], { at: COLD })
  state.nextId = 'new'
  await ui.press({ key: 'launch' })
  await ui.press({ key: 'send' })
  await until(() => store.has('bg:new'))
  const note = ofCg(m, 'handoff')[0]!.argv.find((a: string) => a.startsWith('--note='))!
  expect(note).toContain('"quick"')
  expect(note).toContain('"slow"')
  expect(note).toContain(T.bgHandoffWaiting(1))
  expect(store.has('bg:id')).toBe(false)
  expect(store.get('bg:new')).toEqual({ chain: BG_DIR, delivered: [1] })
  await m.clock.advance(3 * 30_000)
  expect(told(log)).toEqual([])
})

test('the x on the row marks only the row\'s job as told: the result of an earlier job still reaches the model when the queue ends', SLOW, async ($, on) => {
  const { m, fs, ui, store, log } = await chainRig($, on, [jb(1, { name: 'first', report: 'end', code: 1 }), jb(2, { name: 'cur', ...RUNNING }), jb(3, WAITING)])
  await m.clock.advance(30_000)
  expect((await texts(ui)).some((t: string) => t.includes('cur'))).toBe(true)
  await ui.press({ key: 'bg-remove' })
  expect(store.get('bg:id')).toEqual({ chain: BG_DIR, delivered: [2] })
  await m.clock.advance(30_000) // the next watch reads the same record: the removed row does not come back
  expect((await texts(ui)).some((t: string) => t.includes('cur'))).toBe(false)
  expect(bgVerbs(m).some(v => v.argv[0] === 'bg-queue')).toBe(false)
  fs.files[QF] = qs([jb(1, { name: 'first', report: 'end', code: 1 }), jb(2, { name: 'cur' }), jb(3, { name: 'last' })], { closed: true })
  await m.clock.advance(3 * 30_000)
  expect(told(log)).toHaveLength(1)
  expect(told(log)[0]).toContain('"first"')
  expect(told(log)[0]).not.toContain('"cur"')
})

test('the x marks the run that was drawn, not the one that started since', SLOW, async ($, on) => {
  const { m, fs, ui, store } = await chainRig($, on, [jb(1, { name: 'cur', ...RUNNING }), jb(2, WAITING)])
  await m.clock.advance(30_000)
  await texts(ui)
  fs.files[QF] = qs([jb(1, { name: 'cur' }), jb(2, { name: 'next', ...RUNNING })])
  await ui.press({ key: 'bg-remove' })
  expect((store.get('bg:id') as { delivered: number[] }).delivered).toEqual([1])
})

test('the x on a running job: its result is not told when it ends', SLOW, async ($, on) => {
  const { m, fs, ui, log, store } = await chainRig($, on, [jb(1, { name: 'cur', report: 'now', ...RUNNING }), jb(2, WAITING)])
  await m.clock.advance(30_000)
  await ui.press({ key: 'bg-remove' })
  fs.files[QF] = qs([jb(1, { name: 'cur', report: 'now' }), jb(2, WAITING)])
  await m.clock.advance(3 * 30_000)
  expect(told(log)).toEqual([])
  expect((store.get('bg:id') as { delivered: number[] }).delivered).toEqual([1])
})

test('the x on a finished chain removes the record', async ($, on) => {
  const { m, ui, store } = await chainRig($, on, [jb(1)], { closed: true, at: COLD })
  await m.clock.advance(30_000)
  await ui.press({ key: 'bg-remove' })
  expect(store.has('bg:id')).toBe(false)
})

test('the row of a running job has the blue bar of its share before the text', async ($, on) => {
  const { m, ui } = await chainRig($, on, [jb(1, { ...RUNNING, status_file: BG_STATUS })], { files: { [BG_STATUS]: 'step 3/10\n' } })
  await m.clock.advance(30_000)
  expect(await texts(ui)).toContain(progressBar(0.3))
  const bar = (await ui.findAll({ type: 'Text' })).find((t: { text: string }) => t.text === progressBar(0.3))
  expect(bar.props.color).toBe('suggestion')
  expect((await bgTexts(ui))[0]).toContain('30%')
})

test('the play button of a stopped queue asks cg.py to resume, without --auto', SLOW, async ($, on) => {
  const { m, fs, ui } = await chainRig($, on, [jb(1, { name: 'train', state: 'lost', code: null }), jb(2, WAITING)], { auto_restarted: true })
  fs.alive = false
  fs.resume = { resumed: false, alive: false, stopped: true } // the 600 s check finds the chain dead and is told it stopped
  await m.clock.advance(600_000)
  expect(await buttons(ui)).toContain('bg-resume')
  expect(await plainButtons(ui)).not.toContain(false)
  fs.resume = { resumed: true, alive: false, stopped: false }
  await ui.press({ key: 'bg-resume' })
  expect(bgVerbs(m).filter(v => v.argv[0] === 'bg-resume').map(v => v.argv).at(-1)).toEqual(['bg-resume', `--chain=${BG_DIR}`])
})

test('a running queue has no play button', async ($, on) => {
  const { m, ui } = await chainRig($, on, [jb(1, RUNNING), jb(2, WAITING)])
  await m.clock.advance(30_000)
  expect(await buttons(ui)).not.toContain('bg-resume')
})

test("another chat's chain: one toast per ended job, never again", async ($, on) => {
  const log: string[] = []
  box(on, '', log)
  const { m, fs } = await runRig($, on, new Map([['bg:other', { chain: BG_DIR, delivered: [] }]]), { [QF]: qs([jb(1, { name: 'far1' }), jb(2, RUNNING)]) })
  await m.clock.advance(3 * 30_000)
  expect(m.toasts.filter(t => t.includes('far1'))).toHaveLength(1)
  fs.files[QF] = qs([jb(1, { name: 'far1' }), jb(2, { name: 'far2' })], { closed: true })
  await m.clock.advance(3 * 30_000)
  expect(m.toasts.filter(t => t.includes('far1'))).toHaveLength(1)
  expect(m.toasts.filter(t => t.includes('far2'))).toHaveLength(1)
  expect(m.store.get(`bgToasted:${BG_DIR}`)).toEqual([1, 2])
  expect(log).toEqual([])
})

test('session.start keeps a chain record whose queue is there and drops one whose queue is gone', async ($, on) => {
  const { m } = await runRig($, on, new Map<string, unknown>([['bg:a', { chain: BG_DIR, delivered: [] }], ['bg:b', { chain: 'C:/gone', delivered: [] }], ['bgToasted:C:/gone', [1]]]), { [QF]: qs([jb(1, RUNNING)]) })
  expect([...m.store.keys()].filter(k => k.startsWith('bg:'))).toEqual(['bg:a'])
  expect(m.store.has('bgToasted:C:/gone')).toBe(false)
})

// the paths the 0.11 tests used to cover, now on a chain
const withStatus = (over: object = {}) => jb(1, { ...RUNNING, status_file: BG_STATUS, ...over })
const doneStatus = { closed: true, at: COLD } // an ended job on a cold cache: the row says how it ended, with the last line, and nothing is sent
test('the row of a chain shows the last full line of its status file; the 30 s tick starts no process', async ($, on) => {
  const { m, ui } = await chainRig($, on, [jb(1, { status_file: BG_STATUS })], { ...doneStatus, files: { [BG_STATUS]: 'a\nepoch 3 loss 0.4\nepo' } })
  const before = bgVerbs(m).length
  await m.clock.advance(30_000)
  expect(bgVerbs(m).length).toBe(before)
  expect((await bgTexts(ui))[0]).toContain('epoch 3 loss 0.4')
})

test('the row says a dash when the status file is missing', async ($, on) => {
  const { m, ui } = await chainRig($, on, [jb(1, { status_file: BG_STATUS })], doneStatus)
  await m.clock.advance(30_000)
  expect((await bgTexts(ui))[0]).toContain(' · — · ')
  expect(m.store.has('lastError')).toBe(false)
})

test('a status file over 4 MiB: the row says so, no toast in 3 ticks', async ($, on) => {
  const { m, fs, ui } = await chainRig($, on, [jb(1, { status_file: BG_STATUS })], { ...doneStatus, files: { [BG_STATUS]: 'x' } })
  fs.readError = 'file is over 4 MiB'
  await m.clock.advance(3 * 30_000)
  expect((await bgTexts(ui))[0]).toContain(T.bgTooBig)
  expect(m.toasts).toEqual([])
})

test('another read error: a dash in the row, a note for /al-health, no toast', async ($, on) => {
  const { m, fs, ui } = await chainRig($, on, [jb(1, { status_file: BG_STATUS })], { ...doneStatus, files: { [BG_STATUS]: 'x' } })
  fs.readError = 'EACCES'
  await m.clock.advance(3 * 30_000)
  expect((await bgTexts(ui))[0]).toContain(' · — · ')
  expect(m.store.get('lastError')).toMatchObject({ where: 'bg' })
  expect(m.toasts).toEqual([])
})

test('overlapping watches: one toast for the ended job of another chat', async ($, on) => {
  const { m } = await runRig($, on, new Map([['bg:other', { chain: 'C:/bg/r2', delivered: [] }]]), { 'C:/bg/r2/queue.json': qs([jb(1, { name: 'far' })]) })
  await Promise.all([m.clock.advance(30_000), m.clock.advance(30_000)])
  expect(m.toasts.filter(t => t.includes('far'))).toHaveLength(1)
})

test('a watch asked meanwhile: one more pass shows the queue as it is then, the other chat is toasted once', async ($, on) => {
  const { m, fs, ui } = await runRig($, on, new Map<string, unknown>([['bg:id', { chain: BG_DIR, delivered: [] }], ['bg:other', { chain: 'C:/bg/r2', delivered: [] }]]), { [QF]: qs([withStatus({ name: 'early' })]), [BG_STATUS]: 'x', 'C:/bg/r2/queue.json': qs([jb(1, { name: 'far' })]) })
  let release!: () => void
  fs.gate = new Promise<void>(r => (release = r))
  const first = m.clock.advance(30_000) // its watch blocks on the status file
  await until(() => fs.pending > 0)
  fs.files[QF] = qs([withStatus({ name: 'late' })])
  await bgCall($, { name: 'late' }) // asks for a watch while the first is blocked
  release()
  await first
  await until(async () => fs.pending === 0 && (await texts(ui)).some((t: string) => t.includes('late')))
  expect(m.toasts.filter(t => t.includes('far'))).toHaveLength(1)
  expect((await texts(ui)).filter((t: string) => t.includes('late'))).toHaveLength(1)
})

test('[x] while a watch is in flight: the removed row does not come back', async ($, on) => {
  const { m, fs, ui } = await chainRig($, on, [withStatus()], { files: { [BG_STATUS]: 'x' } })
  await m.clock.advance(30_000)
  let release!: () => void
  fs.gate = new Promise<void>(r => (release = r))
  const tick = m.clock.advance(30_000) // the watch blocks on the status file, holding the row
  await until(() => fs.pending > 0)
  await ui.press({ key: 'bg-remove' })
  release()
  await tick
  await until(() => fs.pending === 0)
  expect(await bgTexts(ui)).toEqual([])
})

test('a second tick while the wake-up submit hangs sends no second one', async ($, on) => {
  let release!: () => void
  const { m, log, store } = await chainRig($, on, [jb(1, { report: 'now' })], { closed: true, gate: new Promise<void>(r => (release = r)) })
  await m.clock.advance(60_000)
  expect(told(log)).toHaveLength(1)
  release() // the finish ends inside the test: a submit left hanging is refused later and its error note would outlive the test
  await until(() => !store.has('bg:id'))
  expect(told(log)).toHaveLength(1)
})

test('a launch in flight at the tick: a warm finish does not wake the old chat, the next tick does once', async ($, on) => {
  let release!: () => void
  const { m, ui, log, state } = await chainRig($, on, [jb(1, { status_file: BG_STATUS })], { closed: true, files: { [BG_STATUS]: 'epoch 3 done\n' }, gate: new Promise<void>(r => (release = r)) })
  state.drop = 'no' // the launch ends dropped in the same chat: the record stays
  await ui.press({ key: 'launch' })
  const sending = ui.press({ key: 'send' })
  await until(() => log.some(l => l.startsWith('submit')))
  await m.clock.advance(30_000)
  expect(told(log).filter(l => l.includes('epoch 3 done'))).toEqual([])
  expect(m.toasts.filter(t => t.includes('train'))).toEqual([])
  release()
  await sending
  state.drop = undefined
  await m.clock.advance(30_000)
  expect(told(log).filter(l => l.includes('epoch 3 done'))).toHaveLength(1)
})

test('a turn that starts during the handoff of a finish launch: no /clear, the result turns to show', async ($, on) => {
  const { m, log, fs, store, ui } = await chainRig($, on, [jb(1, { if_cold: 'new_worker' })], { closed: true, at: COLD })
  fs.onHandoff = () => working($, ui)
  await m.clock.advance(30_000)
  await until(() => (store.get('bg:id') as { shown?: number[] }).shown) // the launch ends after the tick
  expect(log).toEqual([])
  expect(store.get('bg:id')).toEqual({ chain: BG_DIR, delivered: [], shown: [1] })
})

test('a /clear that throws without a new id: one attempt, the result turns to show, one toast', async ($, on) => {
  const { m, log, state, store } = await chainRig($, on, [jb(1, { if_cold: 'new_worker' })], { closed: true, at: COLD })
  state.clearFail = true
  await m.clock.advance(90_000)
  expect(log.filter(l => l === '/clear')).toHaveLength(1)
  expect(store.get('bg:id')).toEqual({ chain: BG_DIR, delivered: [], shown: [1] })
  expect(m.toasts.filter(t => t.includes(T.bgFinishFailed('train', T.bgNotLaunched)))).toHaveLength(1)
  expect(store.get('lastError')).toMatchObject({ where: 'bg' })
})

test('[x] after a spent-limit finish takes the finish wait with it: no New worker after the reset', SLOW, async ($, on) => {
  const { m, ui, log, store } = await spentRig($, on, { usage: nearLimit(RESET_MIN, 100) })
  await m.clock.advance(30_000)
  expect(store.get('delayed:id')).toHaveProperty('text')
  await ui.press({ key: 'bg-remove' })
  expect(store.has('bg:id')).toBe(false)
  expect(store.has('delayed:id')).toBe(false)
  await m.clock.advance(AT_MIN - NOW + 60_000)
  expect(log.filter(l => l === '/clear')).toEqual([])
})

test('Cancel of the finish wait leaves the result as show, so it still reaches the owner', async ($, on) => {
  const { m, store, ui } = await spentRig($, on)
  await m.clock.advance(30_000)
  expect(store.get('delayed:id')).toMatchObject({ at: AT, ids: [1] })
  await ui.press({ key: 'cancel-delay' })
  await m.clock.advance(30_000) // the next tick does not bring the wait back: the result is show now
  expect(store.has('delayed:id')).toBe(false)
  expect(store.get('bg:id')).toEqual({ chain: BG_DIR, delivered: [], shown: [1] })
})

test('After reset of a finish never overwrites the wait the owner set', async ($, on) => {
  const { m, log, store } = await spentRig($, on)
  store.set('delayed:id', { at: AT + 86_400_000, model: 'opus' })
  await m.clock.advance(30_000)
  await m.clock.advance(30_000) // the next tick: show now, nothing launched, the owner's wait untouched
  expect(store.get('delayed:id')).toEqual({ at: AT + 86_400_000, model: 'opus' })
  expect(store.get('bg:id')).toEqual({ chain: BG_DIR, delivered: [], shown: [1] })
  expect(log).toEqual([])
})

test('the note rides no command, no meta message and no message of ours', async ($, on) => {
  const { m, store, state } = await chainRig($, on, [jb(1, { report: 'now' }), jb(2, RUNNING)], { at: COLD })
  await m.clock.advance(30_000)
  await typed($, 'x', { command: 'foo' })
  await typed($, 'x', { isMeta: true })
  await typed($, 'x', { origin: { kind: 'plugin', name: 'alethite', asUser: true } })
  expect(state.contexts.flat()).toEqual([])
  expect((store.get('bg:id') as { delivered: number[] }).delivered).toEqual([])
})

test('the owner message that carries the note takes the finish wait with it', async ($, on) => {
  const { m, store } = await spentRig($, on)
  await m.clock.advance(30_000)
  expect(store.get('delayed:id')).toHaveProperty('text')
  await typed($, 'привет')
  expect(store.has('bg:id')).toBe(false)
  expect(store.has('delayed:id')).toBe(false)
})

test('the owner message that carries the note leaves an owner wait alone', async ($, on) => {
  const { m, store } = await spentRig($, on)
  store.set('delayed:id', { at: AT + 86_400_000, model: 'opus' })
  await m.clock.advance(30_000)
  await typed($, 'привет')
  expect(store.get('delayed:id')).toEqual({ at: AT + 86_400_000, model: 'opus' })
})

test('session.start drops a bg: record that is not a chain', async ($, on) => {
  const { m } = await runRig($, on, new Map<string, unknown>([['bg:x', { started: NOW, pid: 1, log: 'a' }], ['bg:z', {}], ['bg:y', { chain: BG_DIR, delivered: [] }]]), { [QF]: qs([jb(1, RUNNING)]) })
  expect([...m.store.keys()].filter(k => k.startsWith('bg:'))).toEqual(['bg:y'])
})

test('session.start drops a toast mark that no record holds any more', async ($, on) => {
  const { m } = await runRig($, on, new Map<string, unknown>([['bg:a', { chain: BG_DIR, delivered: [] }], ['bgToasted:C:/told', [1, 2]], [`bgToasted:${BG_DIR}`, [1]]]), { [QF]: qs([jb(1, RUNNING)]) })
  expect([...m.store.keys()].filter(k => k.startsWith('bgToasted:'))).toEqual([`bgToasted:${BG_DIR}`]) // the chain that is still held keeps its mark
})

test('the row of a chain says the running job and the rest of the queue', async ($, on) => {
  const { m, ui } = await chainRig($, on, [jb(1, { name: 'train', ...RUNNING, started: new Date(NOW - 5 * 60_000).toISOString() }), jb(2, WAITING)])
  await m.clock.advance(30_000)
  const row = (await bgTexts(ui))[0]!
  expect(row).toContain('train')
  expect(row).toContain(T.bgMore(1))
})

// the owner's order on both surfaces: short saving, no saving, no size, short price, no price, no cache
const rowAt = async ($: any, surface: string, bodyColumns: number) => texts(await $.ui.mount({ ...(UI as object), surface, props: { ...props, bodyColumns } } as never))
test('terminal row at 80, 60, 45, 36 columns: the tokens go in the owner order', async ($, on) => {
  await bandData($, on, ran(JSON.stringify(worker)))
  const [cache, send, saved, size] = [T.bandCache.unknown, T.sendHere('$0.10'), T.saved('$18.70'), '512k']
  expect(await rowAt($, 'terminal', 80)).toEqual([SHIELD, cache, send, size, saved, T.newWorker, T.details])
  expect(await rowAt($, 'terminal', 60)).toEqual([SHIELD, cache, send, size, T.newWorker, T.details])
  expect(await rowAt($, 'terminal', 45)).toEqual([SHIELD, cache, '≈ $0.10', T.newWorker, T.details])
  expect(await rowAt($, 'terminal', 36)).toEqual([SHIELD, cache, T.newWorker, T.details])
})
test('desktop row at 140, 90, 70, 50 columns: the same order, counted in the proportional font; the crystal is no text', SLOW, async ($, on) => {
  await bandData($, on, ran(JSON.stringify(worker)))
  const [cache, send, saved, size] = [T.bandCache.unknown, T.sendHere('$0.10'), T.saved('$18.70'), '512k']
  expect(await rowAt($, 'desktop', 140)).toEqual([cache, send, size, saved, T.newWorker, T.details])
  expect(await rowAt($, 'desktop', 90)).toEqual([cache, send, size, saved, T.newWorker, T.details])
  expect(await rowAt($, 'desktop', 70)).toEqual([cache, send, size, T.newWorker, T.details])
  expect(await rowAt($, 'desktop', 50)).toEqual([cache, '≈ $0.10', T.newWorker, T.details])
})

test('a chain new_worker send that drops after /clear starts no second launch', SLOW, async ($, on) => {
  const { m, log, state, store } = await chainRig($, on, [jb(1, { if_cold: 'new_worker' })], { closed: true, at: COLD })
  state.nextId = 'new'
  state.drop = 'no'
  await m.clock.advance(30_000)
  await until(() => store.has('bg:new'))
  await m.clock.advance(3 * 30_000)
  expect(log.filter(l => l === '/clear')).toHaveLength(1)
})

test("another chat's chain: a job its own chat has told is not toasted, and the mark lives in its own key", async ($, on) => {
  const log: string[] = []
  box(on, '', log)
  const { m } = await runRig($, on, new Map([['bg:other', { chain: BG_DIR, delivered: [1] }]]), { [QF]: qs([jb(1, { name: 'told1' }), jb(2, { name: 'new2' })]) })
  await m.clock.advance(3 * 30_000)
  expect(m.toasts.filter(t => t.includes('told1'))).toHaveLength(0)
  expect(m.toasts.filter(t => t.includes('new2'))).toHaveLength(1)
  expect(m.store.get(`bgToasted:${BG_DIR}`)).toEqual([2])
  expect(m.store.get('bg:other')).toEqual({ chain: BG_DIR, delivered: [1] })
})

test('the 600 s tick: a dead unclosed chain with nothing left is resumed, so Python closes it', SLOW, async ($, on) => {
  const { m, fs } = await chainRig($, on, [jb(1)])
  fs.alive = false
  fs.resume = { resumed: false, alive: false, stopped: false }
  await m.clock.advance(600_000)
  expect(bgVerbs(m).some(v => v.argv[0] === 'bg-resume')).toBe(true)
})

test('a closed chain whose last result was told already loses its record at the next finish', async ($, on) => {
  const { m, store } = await chainRig($, on, [jb(1, { report: 'now' })], { closed: true, delivered: [1] })
  await m.clock.advance(30_000)
  await until(() => !store.has('bg:id'))
})

test('background_queue: a bad action is refused with its own text, a number before any list asks for the list', async ($, on) => {
  const { fs } = await chainRig($, on, [jb(1, RUNNING), jb(2, WAITING)])
  fs.queue = () => ({ rev: 1, waiting: wl(2), stale: false })
  expect(await $.tool.call({ tool: 'mcp__alethite__background_queue', action: 'zap' })).toEqual({ deny: T.bgQueueBadAction })
  const r = (await $.tool.call({ tool: 'mcp__alethite__background_queue', action: 'remove', n: 1 })) as { result: string }
  expect(r.result).toBe(`${T.bgQueueNoList}\n${queueText(wl(2))}`)
})

test('Details: the Lessons tile does not count a held project lesson (open share, unanswered)', async ($, on) => {
  answering(on, undefined) // never answered: the lesson stays held
  await lessonRig($, on, [], [opened, { ...lesson, pos: 2, hash: 'own-1', id: 2 }], { store: seen() })
  await settle()
  const ui = await mountBand($)
  await ui.press({ key: 'details' })
  expect(await texts(ui)).toContain(T.lessonsProject(1))
})

// ---- Task 10: /al-agents, cheap_agent, the band row, the rule
const AGENTS = { engine: { path: 'C:/e/alethite-engine.exe', source: 'bin', version: '0.1.0' }, ollama: { on: true, url: 'http://localhost:11434', scout: 'qwen3:4b', coder: '' }, openrouter: { on: true, hasKey: true, scout: '', coder: '', today: 12 }, external: false, roles: { scout: true, coder: false }, maxMinutes: 45 }
const AGENT_GRANTS = [grantKey({ kind: 'scout', backend: 'auto', commands: [] }), grantKey({ kind: 'scout', backend: 'ollama', commands: ['npm test'] })]
const agentRig = async ($: any, on: any, over: { status?: object; answer?: (a: string[]) => unknown; store?: Map<string, unknown> } = {}) => {
  const status = over.status ?? AGENTS
  const store = over.store ?? new Map<string, unknown>()
  if (!store.has('allowRun:id')) store.set('allowRun:id', AGENT_GRANTS) // the owner allowed the calls these tests make in this chat; the asking is tested on its own
  const m = await started($, on, a => over.answer?.(a) ?? (a[0] === 'agents-status' ? ran(JSON.stringify(status)) : a[0] === 'embed' ? embedded() : indexed()), [], () => ({ value: usage }), {}, noTurn, store)
  return m
}
// stands for $.process.spawn (the test engine has none): a generator that yields `pieces` (a function may wait between them) and returns how the child ended
const spawning = (on: any, pieces: (string | Promise<void>)[], seen: { req?: any; ended: boolean } = { ended: false }) => {
  on('process.spawn', async function* (_: unknown, e: any) {
    seen.req = e
    try {
      for (const p of pieces) {
        if (typeof p === 'string') yield { stream: 'stdout', text: p }
        else await p
      }
    } finally {
      seen.ended = true
    }
    return { value: { code: 0, signal: null } } as any // the test engine reads a stand-in's end as { value }
  })
  return seen
}
const agentCall = ($: any, over: object = {}) => $.tool.call({ tool: 'mcp__alethite__cheap_agent', role: 'scout', task: 'find the config', ...over })

test('cheap_agent: each role is asked about with its task and commands; No starts nothing, "this chat" covers that role only', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const seen = spawning(on, [OKRUN])
  await agentRig($, on, { store: new Map<string, unknown>([['allowRun:id', []]]) })
  expect(await agentCall($, { role: 'coder', commands: ['npm test'] })).toEqual({ deny: T.runDeclined })
  q.answer = undefined
  expect(await agentCall($, { role: 'coder', commands: ['npm test'] })).toEqual({ deny: T.runUnanswered })
  expect(seen.req).toBeUndefined()
  expect(q.asked[0]).toBe((agentQuestion('coder', 'auto', 'find the config', ['npm test']) as { ask: string }).ask)
  q.answer = T.runAskChatAgent
  await agentCall($)
  await agentCall($)
  await agentCall($, { role: 'coder' })
  expect(q.asked).toHaveLength(4) // No, the closed one, scout once, then coder again: "this chat" was given for the scout
  await agentCall($, { role: 'coder', commands: ['npm test'] }) // coder with no commands was allowed for this chat, not with these
  await agentCall($, { role: 'coder', commands: [] }) // a coder with no commands is never covered
  expect(q.asked).toHaveLength(6)
})
const OKRUN = JSON.stringify({ ok: true, text: 'found it', backend: 'ollama', model: 'qwen3:4b', steps: 3, requests: 3, seconds: 4, filesChanged: [], commandsRun: [] })

test('cheap_agent: the question says paid for an OpenRouter model that is not free', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  spawning(on, [OKRUN])
  const openrouter = { ...AGENTS.openrouter, scout: 'vendor/big', coder: 'vendor/small:free', paid: { scout: true, coder: false } }
  await agentRig($, on, { status: { ...AGENTS, openrouter }, store: new Map<string, unknown>([['allowRun:id', []]]) })
  await agentCall($, { backend: 'openrouter' })
  await agentCall($) // auto may end on OpenRouter
  await agentCall($, { backend: 'ollama' })
  await agentCall($, { role: 'coder', backend: 'openrouter' })
  expect(q.asked.map(a => a.includes(T.agentAskPaid('vendor/big')))).toEqual([true, true, false, false])
  expect(q.asked[3]).not.toContain(T.agentAskPaid('vendor/small:free'))
})

test('cheap_agent: "this chat" said for a free model does not cover a paid one', async ($, on) => {
  const q = answeringAs(on, T.runAskChatAgent)
  spawning(on, [OKRUN])
  const openrouter = { ...AGENTS.openrouter, scout: 'vendor/big', paid: { scout: true, coder: false } }
  await agentRig($, on, { status: { ...AGENTS, openrouter } }) // AGENT_GRANTS: allowed while the model cost nothing
  await agentCall($)
  await agentCall($)
  expect(q.asked).toHaveLength(1)
  expect(q.asked[0]).toContain(T.agentAskPaid('vendor/big'))
})

test('cheap_agent: agents-status fails: the question keeps the price known last, and with none says it is not known', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  let status: object | undefined
  await agentRig($, on, { answer: a => (a[0] === 'agents-status' ? (status ? ran(JSON.stringify(status)) : failed('boom')) : undefined), store: new Map<string, unknown>([['allowRun:id', []]]) })
  await agentCall($)
  expect(q.asked[0]).toContain(T.agentAskPriceUnknown)
  status = { ...AGENTS, openrouter: { ...AGENTS.openrouter, scout: 'vendor/big', paid: { scout: true, coder: false } } }
  await agentCall($)
  status = undefined
  await agentCall($)
  expect(q.asked[2]).toContain(T.agentAskPaid('vendor/big'))
})

test('cheap_agent: a task too long for the question to show whole is refused, nothing asked or started', async ($, on) => {
  const asked = answering(on, T.runAskYes)
  const seen = spawning(on, [OKRUN])
  await agentRig($, on, { store: new Map<string, unknown>([['allowRun:id', []]]) })
  expect(await agentCall($, { task: 'x'.repeat(2001) })).toEqual({ deny: T.askTooLong('task', 2001, 2000) })
  expect(asked).toEqual([])
  expect(seen.req).toBeUndefined()
})

test('cheap_agent: a coder whose commands the engine allows is not asked about; one refused command refuses, one to ask about asks', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const of: Record<string, string> = { 'rm -rf x': 'deny', 'git push': 'ask', '*': 'allow' }
  verdicts(on, of)
  const seen = spawning(on, [OKRUN])
  await agentRig($, on, { store: new Map<string, unknown>([['allowRun:id', []]]) })
  await agentCall($, { role: 'coder', task: 'x'.repeat(2500), commands: ['npm test', 'npm run long'] })
  expect([q.asked.length, seen.req !== undefined]).toEqual([0, true])
  expect(await agentCall($, { role: 'coder', commands: ['npm test', 'rm -rf x'] })).toEqual({ deny: T.runDenied('Bash(rm:*)') })
  expect(q.asked).toHaveLength(0)
  expect(await agentCall($, { role: 'coder', commands: ['npm test', 'git push'] })).toEqual({ deny: T.runDeclined })
  expect(await agentCall($, { role: 'coder' })).toEqual({ deny: T.runDeclined }) // no command to judge: asked as before
  expect(q.asked).toHaveLength(2)
})

test('cheap_agent: a coder is asked about where its edits are not allowed, or the project may use an external AI', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const of: Record<string, string> = { 'C:/w/alethite-probe.txt': 'ask', '*': 'allow' }
  verdicts(on, of)
  const status = { ...AGENTS }
  await agentRig($, on, { status, store: new Map<string, unknown>([['allowRun:id', []]]) })
  expect(await agentCall($, { role: 'coder', commands: ['git status'] })).toEqual({ deny: T.runDeclined })
  of['C:/w/alethite-probe.txt'] = 'allow'
  status.external = true
  expect(await agentCall($, { role: 'coder', commands: ['git status'] })).toEqual({ deny: T.runDeclined })
  expect(q.asked).toHaveLength(2)
})

test('cheap_agent: a scout is not asked about where the session allows every command and the project has no external AI', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  verdicts(on, { '*': 'allow' })
  const seen = spawning(on, [OKRUN])
  const status = { ...AGENTS }
  await agentRig($, on, { status, store: new Map<string, unknown>([['allowRun:id', []]]) })
  await agentCall($)
  expect([q.asked.length, seen.req !== undefined]).toEqual([0, true])
  status.external = true
  expect(await agentCall($)).toEqual({ deny: T.runDeclined })
})

test('cheap_agent: a paid model is asked about though the engine allows the commands', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  verdicts(on, { '*': 'allow' })
  const openrouter = { ...AGENTS.openrouter, coder: 'vendor/big', paid: { scout: false, coder: true } }
  await agentRig($, on, { status: { ...AGENTS, openrouter }, store: new Map<string, unknown>([['allowRun:id', []]]) })
  expect(await agentCall($, { role: 'coder', backend: 'openrouter', commands: ['npm test'] })).toEqual({ deny: T.runDeclined })
  expect(q.asked[0]).toContain(T.agentAskPaid('vendor/big'))
})

test('/al-agents without arguments asks agents-status and prints it', async ($, on) => {
  const m = await agentRig($, on)
  const r = await ($ as any).command.run(typedCmd('al-agents', ''))
  expect(ofCg(m, 'agents-status').at(-1)!.argv).toEqual(['agents-status', '--cwd', 'C:/w'])
  expect(r.text).toContain('qwen3:4b')
  expect(r.text).toContain(T.agentsToday(12))
})

test('a command that changes a setting asks the owner when someone else sent it: No runs nothing, Yes runs it, typed runs at once', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const m = await agentRig($, on, { answer: a => (a[0] === 'agents-set' ? ran('{}') : a[0] === 'job' ? ran(JSON.stringify({ installed: true, minutes: 30 })) : undefined) })
  const sent = (command: string, args: string) => ($ as any).command.run({ command, args, origin: { kind: 'plugin', name: 'x' } })
  expect(await sent('al-agents', 'url http://far:1')).toEqual({ text: T.cmdDeclined })
  expect(ofCg(m, 'agents-set')).toEqual([])
  expect(q.asked).toEqual([T.cmdAsk(askBlock('/al-agents url http://far:1'))])
  expect(await sent('al-job', 'on')).toEqual({ text: T.cmdDeclined })
  expect(await sent('al-cleanup', 'on')).toEqual({ text: T.cmdDeclined })
  expect(await sent('al-index', 'rebuild')).toEqual({ text: T.cmdDeclined })
  // off puts the history out unencrypted, a forget reaches the other computers, off takes the job away
  for (const [command, args] of [['al-encrypt', 'off'], ['al-encrypt', 'on'], ['al-lessons', 'forget 1'], ['al-lessons', 'order 2 1'], ['al-job', 'off']] as const)
    expect(await sent(command, args)).toEqual({ text: T.cmdDeclined })
  expect(q.asked.at(-1)).toBe(T.cmdAsk(askBlock('/al-job off')))
  expect(ofCg(m, 'job').filter(r => r.argv[1] === 'install' || r.argv[1] === 'remove')).toEqual([])
  expect([...ofCg(m, 'encrypt'), ...ofCg(m, 'forget')]).toEqual([])
  expect(ofCg(m, 'cleanup').filter(r => r.argv[1] === 'on')).toEqual([])
  expect(ofCg(m, 'index').filter(r => r.argv.includes('--rebuild'))).toEqual([])
  q.answer = T.cmdAskYes
  await sent('al-agents', 'url http://far:1')
  expect(ofCg(m, 'agents-set')).toHaveLength(1)
  const before = q.asked.length
  await ($ as any).command.run(typedCmd('al-agents', 'minutes 5'))
  await sent('al-agents', '') // the status changes nothing: not asked
  expect(q.asked).toHaveLength(before)
  expect(ofCg(m, 'agents-set')).toHaveLength(2)
  // an SDK host (the desktop Code tab, or a script) and a remote session need not be the owner typing: asked
  q.answer = T.ruleAskNo
  for (const kind of ['sdk', 'bridge']) expect(await ($ as any).command.run({ ...typedCmd('al-encrypt', 'off'), origin: { kind } })).toEqual({ text: T.cmdDeclined })
  expect(q.asked.slice(before)).toEqual([T.cmdAsk(askBlock('/al-encrypt off')), T.cmdAsk(askBlock('/al-encrypt off'))])
  expect(ofCg(m, 'encrypt')).toEqual([])
})

test('where the session allows every command, the desktop app and a remote session count as the owner’s keys; another plugin does not', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const of: Record<string, string> = { '*': 'allow' }
  verdicts(on, of)
  const m = await agentRig($, on)
  const send = (origin: object) => ($ as any).command.run({ ...typedCmd('al-agents', 'minutes 5'), origin })
  for (const kind of ['sdk', 'bridge']) await send({ kind })
  expect([q.asked.length, ofCg(m, 'agents-set').length]).toEqual([0, 2])
  for (const origin of [{ kind: 'plugin', name: 'x' }, { kind: 'unclassified' }, { kind: 'peer' }]) expect(await send(origin)).toEqual({ text: T.cmdDeclined })
  of['*'] = 'ask'
  expect(await send({ kind: 'sdk' })).toEqual({ text: T.cmdDeclined })
  expect([q.asked.length, ofCg(m, 'agents-set').length]).toEqual([4, 2])
})

test('/al-agents check: the report, then a question; Yes writes exactly the shown recommendations, no second check', async ($, on) => {
  const asked = answering(on, T.agentsWriteYes)
  const recommend = { ollama: { scout: '', coder: '' }, openrouter: { scout: 'a', coder: '' } }
  const report = { ok: false, hardware: { cores: 8 }, openrouter: { ok: false, error: 'x', free: ['a'], recommend: { scout: 'a' } }, recommend, report: 'THE REPORT' }
  const m = await agentRig($, on, { answer: a => (a[0] === 'agents-check' ? ran(JSON.stringify(report)) : a[0] === 'agents-write' ? ran('{"written":true}') : undefined) })
  const r = await ($ as any).command.run(typedCmd('al-agents', 'check'))
  expect(ofCg(m, 'agents-check').map(x => x.argv)).toEqual([['agents-check', '--cwd', 'C:/w']])
  expect(ofCg(m, 'agents-write').map(x => x.argv)).toEqual([['agents-write', '--rec', JSON.stringify(recommend)]])
  expect(ofCg(m, 'agents-write')[0]!.timeoutMs).not.toBe(600_000)
  expect(asked).toEqual([T.agentsWriteAsk(T.agentsWriteLine('openrouter', T.agentScout, 'a'))])
  expect(r.text).toContain('THE REPORT')
  expect(r.text).toContain(T.agentsWritten)
})

test('/al-agents check: the question says which model named now would be replaced', async ($, on) => {
  const asked = answering(on, T.ruleAskNo)
  const recommend = { ollama: { scout: 'qwen3:8b', coder: '' }, openrouter: { scout: '', coder: '' } }
  const m = await agentRig($, on, { answer: a => (a[0] === 'agents-check' ? ran(JSON.stringify({ ok: true, recommend, report: 'R' })) : undefined) })
  await ($ as any).command.run(typedCmd('al-agents', 'check'))
  expect(asked).toEqual([T.agentsWriteAsk(T.agentsWriteLine('ollama', T.agentScout, 'qwen3:8b', 'qwen3:4b'))])
  expect(ofCg(m, 'agents-write')).toEqual([])
})

test('/al-agents check: No writes nothing', async ($, on) => {
  answering(on, T.ruleAskNo)
  const m = await agentRig($, on, { answer: a => (a[0] === 'agents-check' ? ran(JSON.stringify({ ok: true, hardware: {}, report: 'R' })) : undefined) })
  await ($ as any).command.run(typedCmd('al-agents', 'check'))
  expect(ofCg(m, 'agents-check')).toHaveLength(1)
  expect(ofCg(m, 'agents-write')).toHaveLength(0)
})

test('/al-agents key: agents-key runs, the key is in no argument and no answer', async ($, on) => {
  const m = await agentRig($, on, { answer: a => (a[0] === 'agents-key' ? ran('{"saved":true}') : undefined) })
  const r = await ($ as any).command.run(typedCmd('al-agents', 'key'))
  expect(ofCg(m, 'agents-key').map(x => x.argv)).toEqual([['agents-key']])
  expect(r.text).toBe(T.agentsKeySaved)
})

test('/al-agents minutes: a chat on a 5-minute cache tells agents-set so', async ($, on) => {
  const store = new Map<string, unknown>([['turn:id', { at: 10_000_000_000, tokens: 1, ttl: 300_000 }]])
  const m = await agentRig($, on, { store, answer: a => (a[0] === 'agents-set' ? ran('{}') : undefined) })
  await ($ as any).command.run(typedCmd('al-agents', 'minutes 6'))
  expect(ofCg(m, 'agents-set')[0]!.argv).toEqual(['agents-set', '--minutes', '6', '--short-cache'])
})

test('after a restart a chat on a 5-minute cache does not show an hour', async ($, on) => {
  const statuses: (string | undefined)[] = []
  const store = new Map<string, unknown>()
  const at = new Date(10_000_000_000 - 6 * 60_000).toISOString()
  wire(on, statuses, noSize, () => ran(JSON.stringify({ tokens: 300_000, at, model: 'm', ttl: 300_000 })), store)
  await ($ as any).command.run({ command: 'al-band', args: '' })
  expect(statuses).toContain(T.ctx('300k', T.cacheExpired))
  expect(store.get('turn:id')).toEqual({ at: Date.parse(at), tokens: 300_000, ttl: 300_000, model: 'm' })
})

test('/al-agents: set verbs go to agents-set / agents-external, a long wait shows the cool warning, junk shows the usage', async ($, on) => {
  const m = await agentRig($, on, { answer: a => (a[0] === 'agents-set' ? ran(JSON.stringify({ warning: 'WARM', maxMinutes: 90 })) : a[0] === 'agents-external' ? ran('{"external":true}') : undefined) })
  const run = (args: string) => ($ as any).command.run(typedCmd('al-agents', args))
  expect((await run('minutes 90')).text).toContain('WARM')
  await run('ollama off')
  await run('openrouter on')
  await run('url http://h:1')
  await run('external on')
  expect(ofCg(m, 'agents-set').map(x => x.argv)).toEqual([['agents-set', '--minutes', '90'], ['agents-set', '--ollama', 'off'], ['agents-set', '--openrouter', 'on'], ['agents-set', '--url', 'http://h:1']])
  expect(ofCg(m, 'agents-external').map(x => x.argv)).toEqual([['agents-external', '--cwd', 'C:/w', '--on']])
  expect((await run('nonsense')).text).toBe(T.agentsUsage)
})

test('/al-agents minutes 0: the reply is the reason, with no Python class in it', async ($, on) => {
  await agentRig($, on, { answer: a => (a[0] === 'agents-set' ? failed('ValueError: The number of minutes must be a whole number from 1 to 1440, got: 0') : undefined) })
  const r = await ($ as any).command.run(typedCmd('al-agents', 'minutes 0'))
  expect(r.text).toBe(T.cmdFailed('al-agents', 'The number of minutes must be a whole number from 1 to 1440, got: 0'))
})

test('cheap_agent: spawns agents-run with the task in input and no timeout; the bar shows the step, the result clears it', async ($, on) => {
  const gate = (() => { let open!: () => void; const p = new Promise<void>(r => (open = r)); return { p, open } })()
  const seen = spawning(on, ['{"progress":{"step":2,', '"of":30}}\n', gate.p, `${OKRUN}\n`])
  const m = await agentRig($, on)
  const ui = await $.ui.mount(UI)
  const call = agentCall($, { commands: ['npm test'], backend: 'ollama' })
  await until(async () => (await texts(ui)).some((t: string) => t.includes('2/30')))
  expect((await ui.findAll({ type: 'Text' })).some((t: any) => t.props.color === 'claude')).toBe(true)
  gate.open()
  expect(await call).toEqual({ result: expect.stringContaining('found it') })
  expect(seen.req.argv.slice(2)).toEqual(['--lang', 'en', 'agents-run', '--cwd', 'C:/w'])
  expect(JSON.parse(seen.req.input)).toEqual({ role: 'scout', task: 'find the config', commands: ['npm test'], backend: 'ollama' })
  expect(seen.req.timeoutMs).toBeUndefined()
  expect((await texts(ui)).some((t: string) => t.includes('2/30'))).toBe(false)
  void m
})

test('cheap_agent: ok false is a refusal with the reason, no toast, nothing for /al-health', async ($, on) => {
  spawning(on, ['{"ok":false,"error":"no model for this role"}\n'])
  const m = await agentRig($, on)
  expect(await agentCall($)).toEqual({ deny: 'no model for this role' })
  // M2: a normal refusal is no failure: no toast, nothing kept for /al-health
  expect(m.toasts).toEqual([])
  expect(m.store.get('lastError')).toBeUndefined()
})

test('cheap_agent: the files changed and commands run reach the main chat, also after a run that stopped half way', async ($, on) => {
  spawning(on, [`${JSON.stringify({ ok: true, text: 'done', filesChanged: ['src/a.ts'], commandsRun: [{ command: 'npm test', exitCode: 1 }] })}\n`])
  await agentRig($, on)
  expect(await agentCall($)).toEqual({ result: `done\n${T.agentsFiles('src/a.ts')}\n${T.agentsCommands(1, T.agentsExit('npm test', 1))}\n${T.agentsOtherFiles}` })
})

test('cheap_agent: a failed run that changed files says so in the refusal', async ($, on) => {
  spawning(on, [`${JSON.stringify({ ok: false, error: 'out of steps', filesChanged: ['src/a.ts'], commandsRun: [] })}\n`])
  await agentRig($, on)
  expect(await agentCall($)).toEqual({ deny: `out of steps\n${T.agentsFiles('src/a.ts')}` })
})

test('cheap_agent: a stream with no result is a real failure: a toast and /al-health keep it', async ($, on) => {
  spawning(on, [])
  const m = await agentRig($, on)
  expect(await agentCall($)).toEqual({ deny: T.agentsNoResult })
  expect(m.toasts).toHaveLength(1)
  expect(m.store.get('lastError')).toMatchObject({ where: 'cheap_agent' })
})

test('cheap_agent: a coder that ends with no result names the files of the last progress line and tells to look at the diff', async ($, on) => {
  spawning(on, ['{"progress":{"step":2,"of":30,"filesChanged":["src/a.ts"]}}\n'])
  await agentRig($, on, { store: new Map<string, unknown>([['allowRun:id', [grantKey({ kind: 'coder', backend: 'auto', commands: ['npm test'] })]]]) })
  expect(await agentCall($, { role: 'coder', commands: ['npm test'] })).toEqual({ deny: `${T.agentsNoResult} ${T.agentsLookDiff}\n${T.agentsFiles('src/a.ts')}` })
})

// M1: a progress line with odd numbers is still no result
test('cheap_agent: a malformed progress line never replaces the result', async ($, on) => {
  spawning(on, [`${OKRUN}\n`, '{"progress":{"step":"x","of":30}}\n'])
  await agentRig($, on)
  expect(await agentCall($)).toEqual({ result: expect.stringContaining('found it') })
})

// a stand-in that answers each call with its own pieces, in order of the calls
const spawningEach = (on: any, each: (string | Promise<void>)[][]) => {
  let n = 0
  on('process.spawn', async function* () {
    for (const p of each[n++] ?? []) {
      if (typeof p === 'string') yield { stream: 'stdout', text: p }
      else await p
    }
    return { value: { code: 0, signal: null } } as any
  })
}
const gateOf = () => { let open!: () => void; const p = new Promise<void>(r => (open = r)); return { p, open } }
const progress = (step: number) => `{"progress":{"step":${step},"of":30}}\n`
const has = async (ui: any, s: string) => (await texts(ui)).some((t: string) => t.includes(s))

// M3: two calls at once share one row: the first to end must not clear the second's
test('cheap_agent: two calls at once: the row follows the latest, the first one ending leaves it', async ($, on) => {
  const g1 = gateOf()
  const g2 = gateOf()
  spawningEach(on, [[progress(2), g1.p, `${OKRUN}\n`], [progress(5), g2.p, `${OKRUN}\n`]])
  await agentRig($, on)
  const ui = await $.ui.mount(UI)
  const c1 = agentCall($)
  await until(() => has(ui, '2/30'))
  const c2 = agentCall($)
  await until(() => has(ui, '5/30'))
  g1.open()
  await c1
  expect(await has(ui, '5/30')).toBe(true) // the second still works: its row stays, and its steps still count
  g2.open()
  await c2
  expect(await has(ui, '5/30')).toBe(false)
})

// M6: the minutes of the row move with the band's own 30 s tick
test('cheap_agent: the row counts minutes while the run lasts', async ($, on) => {
  const g = gateOf()
  spawningEach(on, [[progress(1), g.p, `${OKRUN}\n`]])
  const m = await agentRig($, on)
  const ui = await $.ui.mount(UI)
  const call = agentCall($)
  await until(() => has(ui, T.agentsRow('scout', 'qwen3:4b', 1, 30, 0)))
  await m.clock.advance(150_000)
  await until(() => has(ui, T.agentsRow('scout', 'qwen3:4b', 1, 30, 2)))
  g.open()
  await call
})

// I2: the rule waits at most 2 s for a slow agents-status, then is left out, and the answer stays for the chat
test('the rule: a hanging agents-status does not hold the prompt; no section then', async ($, on) => {
  on('prompt.compose', () => ({ sections: [] }))
  const m = await agentRig($, on, { answer: a => (a[0] === 'agents-status' ? new Promise(() => {}) : undefined) })
  const composing = ($ as any).prompt.compose(facts)
  await m.clock.advance(2_100)
  expect((await composing).sections.map((s: any) => s.id)).not.toContain('alethite:cheap-agents')
})

test('the rule: a first compose that only timed out does not pin the chat off', async ($, on) => {
  on('prompt.compose', () => ({ sections: [] }))
  let release: (v: unknown) => void = () => {}
  const m = await agentRig($, on, { answer: a => (a[0] === 'agents-status' ? new Promise(r => (release = r)) : undefined) })
  const ids = async (r: Promise<any>) => (await r).sections.map((s: any) => s.id)
  const composing = ($ as any).prompt.compose(facts)
  await m.clock.advance(2_100)
  expect(await ids(composing)).not.toContain('alethite:cheap-agents')
  release(ran(JSON.stringify(AGENTS)))
  await settle()
  expect(await ids(($ as any).prompt.compose(facts))).toContain('alethite:cheap-agents')
})

// round 2: a compose before this load's session.start must not pin the chat's rule off: it asks agents-status itself
test('the rule: a compose before any session start asks for the roles itself and is not pinned off', async ($, on) => {
  on('prompt.compose', () => ({ sections: [] }))
  const ids = () => ($ as any).prompt.compose(facts).then((r: any) => r.sections.map((x: any) => x.id))
  mock.env(on, {})
  on('ui.toast', () => ({ value: undefined }))
  on('tool.register', () => ({ value: { tool: 'x' } }))
  on('command.register', () => ({ value: { command: 'x' } }))
  on('session.root', () => ({ value: 'C:/w' }))
  on('session.cwd', () => ({ value: 'C:/w' }))
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))
  wire(on, [], () => ({ value: usage }), (_, e: any) => (e.argv.includes('agents-status') ? ran(JSON.stringify(AGENTS)) : e.argv.includes('embed') ? embedded() : e.argv.includes('last-turn') ? noTurn() : indexed()))
  expect(await ids()).toContain('alethite:cheap-agents') // no session.start yet
  await $.session.start({ cwd: 'C:/w', surface: null, isInteractive: false })
  expect(await ids()).toContain('alethite:cheap-agents')
})

// Minor 1: the compose that starts the load itself (after /reload-plugins) is as silent as session.start: a feature that is off shows no error
test('the rule: a failing agents-status at the first compose leaves no status error and no last error', async ($, on) => {
  on('prompt.compose', () => ({ sections: [] }))
  const statuses: (string | undefined)[] = []
  const store = new Map<string, unknown>()
  on('ui.toast', () => ({ value: undefined }))
  on('tool.register', () => ({ value: { tool: 'x' } }))
  on('command.register', () => ({ value: { command: 'x' } }))
  on('session.root', () => ({ value: 'C:/w' }))
  wire(on, statuses, () => ({ value: usage }), (_, e: any) => (e.argv.includes('agents-status') ? failed('boom') : indexed()), store)
  const ids = (await ($ as any).prompt.compose(facts)).sections.map((x: any) => x.id)
  expect(ids).not.toContain('alethite:cheap-agents')
  expect(statuses.some(t => t?.startsWith(T.statusError('')))).toBe(false)
  expect(store.get('lastError')).toBeUndefined()
})

test('the rule: no section when no role is set', async ($, on) => {
  on('prompt.compose', () => ({ sections: [] }))
  await agentRig($, on, { status: { ...AGENTS, roles: { scout: false, coder: false } } })
  expect((await ($ as any).prompt.compose(facts)).sections.map((s: any) => s.id)).not.toContain('alethite:cheap-agents')
})

test('Details: the worker column shows the OpenRouter requests of today when OpenRouter is on; /al-health the engine line', async ($, on) => {
  const m = await agentRig($, on)
  await m.clock.advance(3_000)
  const ui = await $.ui.mount(UI)
  await ui.press({ key: 'details' })
  expect(await texts(ui)).toContain(T.agentsToday(12))
  expect((await ($ as any).command.run({ command: 'al-health', args: '' })).text).toContain(T.agentsHealth(AGENTS.engine as any))
})

// Task 10b: every band row starts with the mod's own mark, so a background run or a cheap agent is not taken for another plugin's
const headOf = (n: Drawn, needle: string): Drawn | undefined => {
  for (const c of n.children ?? []) {
    const r = headOf(c, needle)
    if (r) return r
  }
  return n.type === 'Box' && n.children?.some(c => c.type === 'Text' && JSON.stringify(c.children).includes(needle)) ? n.children[0] : undefined
}
const mark = async ($: any, surface: string, needle: string) => headOf((await (await $.ui.mount({ plugin: 'alethite', surface, component: 'AbovePrompt', props } as never)).drawn()) as Drawn, needle)

for (const surface of ['desktop', 'terminal']) {
  test(`on ${surface} the row of a background run starts with the mod's mark`, async ($, on) => {
    const { m } = await chainRig($, on, [jb(1, RUNNING)])
    await m.clock.advance(30_000)
    const head = await mark($, surface, 'train')
    if (surface === 'desktop') expect(head).toMatchObject({ type: 'Svg', props: { source: CRYSTAL_SVG, alt: 'Alethite', width: 16 } })
    else expect(head).toMatchObject({ type: 'Text', children: [SHIELD] })
  })

  test(`on ${surface} the row of a cheap agent starts with the mod's mark`, async ($, on) => {
    const g = gateOf()
    spawningEach(on, [[progress(1), g.p, `${OKRUN}\n`]])
    await agentRig($, on)
    const call = agentCall($)
    const ui = await $.ui.mount(UI)
    await until(() => has(ui, T.agentsRow('scout', 'qwen3:4b', 1, 30, 0)))
    const head = await mark($, surface, T.agentsRow('scout', 'qwen3:4b', 1, 30, 0))
    if (surface === 'desktop') expect(head).toMatchObject({ type: 'Svg', props: { source: CRYSTAL_SVG, alt: 'Alethite', width: 16 } })
    else expect(head).toMatchObject({ type: 'Text', children: [SHIELD] })
    g.open()
    await call
  })
}

// a narrow band: the mark, the bar and the × stay, only the row's text gives way (truncate-end)
const rowOf = (n: Drawn, needle: string): Drawn | undefined => {
  for (const c of n.children ?? []) {
    const r = rowOf(c, needle)
    if (r) return r
  }
  return n.type === 'Box' && n.children?.some(c => c.type === 'Text' && JSON.stringify(c.children).includes(needle)) ? n : undefined
}
const narrow = async ($: any, surface: string, needle: string) => {
  const ui = await $.ui.mount({ plugin: 'alethite', surface, component: 'AbovePrompt', props: { ...props, bodyColumns: 16 } } as never)
  return rowOf((await ui.drawn()) as Drawn, needle)!
}
const markOf = (surface: string) => (surface === 'desktop' ? { type: 'Svg', props: { alt: 'Alethite' } } : { type: 'Text', children: [SHIELD] })

for (const surface of ['desktop', 'terminal']) {
  test(`on ${surface} a narrow band keeps the background row whole: mark, bar and × stay, the text is cut`, async ($, on) => {
    const { m } = await chainRig($, on, [jb(1, { ...RUNNING, status_file: BG_STATUS })], { files: { [BG_STATUS]: 'step 3/10\n' } })
    await m.clock.advance(30_000)
    const row = await narrow($, surface, 'train')
    expect(row.children[0]).toMatchObject(markOf(surface))
    expect(row.children[1]).toMatchObject({ type: 'Text', children: [progressBar(0.3)] })
    expect(row.children[2]).toMatchObject({ type: 'Text', props: { wrap: 'truncate-end' } })
    expect(row.children.at(-1)).toMatchObject({ type: 'Button', props: { label: '×' } })
  })

  test(`on ${surface} a narrow band keeps the agent row whole: mark and bar stay, the text is cut`, async ($, on) => {
    const g = gateOf()
    spawningEach(on, [[progress(1), g.p, `${OKRUN}\n`]])
    await agentRig($, on)
    const call = agentCall($)
    const ui = await $.ui.mount(UI)
    await until(() => has(ui, T.agentsRow('scout', 'qwen3:4b', 1, 30, 0)))
    const row = await narrow($, surface, T.agentsRow('scout', 'qwen3:4b', 1, 30, 0))
    expect(row.children[0]).toMatchObject(markOf(surface))
    expect(row.children[1]).toMatchObject({ type: 'Text', props: { color: 'claude' } })
    expect(row.children[2]).toMatchObject({ type: 'Text', props: { wrap: 'truncate-end' } })
    g.open()
    await call
  })
}

// ---- roadmap 25: the current chat goes into the index after each turn ----
const turnIndexed = (m: { runs: { argv: string[]; timeoutMs?: number }[] }) => m.runs.filter(r => r.argv[0] === 'index' && r.argv[1] === '--session')

test('after each turn of the main agent the chat is indexed, an interrupted turn too; a subagent turn is not', async ($, on) => {
  const m = await started($, on, () => ran('{"files":1,"rows":2,"errors":[],"busy":false}'))
  await ($ as any).turn.complete(turn)
  await m.clock.advance(0)
  expect(turnIndexed(m)).toEqual([{ argv: ['index', '--session', 'id'], timeoutMs: 60_000 }])
  await ($ as any).turn.complete({ ...turn, isAborted: true, usage: undefined }) // Esc or an API error: the owner's message is in the file
  await m.clock.advance(0)
  expect(turnIndexed(m)).toHaveLength(2)
  await ($ as any).turn.complete({ ...turn, agentId: 'a1' })
  await m.clock.advance(0)
  expect(turnIndexed(m)).toHaveLength(2)
  expect(m.toasts).toEqual([])
})

test('after a turn: one run per chat at a time, the next turn catches up', async ($, on) => {
  let release!: () => void
  const gate = new Promise<void>(r => (release = r))
  const m = await started($, on, a => (a[0] === 'index' && a[1] === '--session' ? gate.then(() => ran('{"files":0,"rows":0,"errors":[],"busy":true}')) : ran('{}')))
  await ($ as any).turn.complete(turn)
  await ($ as any).turn.complete(turn)
  await m.clock.advance(0)
  expect(turnIndexed(m)).toHaveLength(1)
  release()
  await settle()
  await ($ as any).turn.complete(turn)
  await m.clock.advance(0)
  expect(turnIndexed(m)).toHaveLength(2)
})

test('after a turn: unreadable transcripts go to the status line once per load, never a toast', async ($, on) => {
  const statuses: (string | undefined)[] = []
  const bad = { path: 'C:/p/S.jsonl', error: 'PermissionError: x' }
  const m = await started($, on, a => (a[0] === 'index' && a[1] === '--session' ? ran(JSON.stringify({ files: 0, rows: 0, errors: [bad], busy: false })) : ran('{}')), statuses)
  for (let i = 0; i < 2; i++) {
    await ($ as any).turn.complete(turn)
    await settle()
  }
  expect(statuses.filter(t => t?.includes(T.indexErrors(1)))).toHaveLength(1)
  expect(m.toasts).toEqual([])
})

test('indexEachTurn off: no run after a turn and no embed on the tick', { options: { indexEachTurn: false } }, async ($, on) => {
  const m = await started($, on, () => ran('{}'))
  await ($ as any).turn.complete(turn)
  await m.clock.advance(600_000)
  expect(turnIndexed(m)).toEqual([])
  expect(ofCg(m, 'embed').filter(r => r.argv.includes('--on-mains'))).toEqual([])
})

test('the 10-minute tick embeds the turns, 30 s on mains power', SLOW, async ($, on) => {
  const m = await started($, on, () => ran('{}'), [], undefined, {}, noTurn)
  await m.clock.advance(600_000)
  expect(ofCg(m, 'embed').filter(r => r.argv.includes('--on-mains'))).toEqual([{ argv: ['embed', '--model', 'embeddinggemma', '--max-seconds', '30', '--on-mains'], timeoutMs: 60_000 }])
})

test('/al-lessons suggest no: not typed by the owner, it asks and keeps the error on the list', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const group = { key: 'k', sample: 'boom', convs: 3, projects: 1, last: '2026-12-11', command: null, catalog: null, examples: [] }
  const m = await started($, on, a => (a[0] === 'lessons-suggest' ? ran(JSON.stringify({ groups: [group] })) : ran('{}')))
  await ($ as any).command.run(typedCmd('al-lessons', 'suggest'))
  expect(await ($ as any).command.run({ ...typedCmd('al-lessons', 'suggest no 1'), origin: { kind: 'plugin', name: 'x' } })).toEqual({ text: T.cmdDeclined })
  expect(q.asked).toEqual([T.cmdAsk(askBlock('/al-lessons suggest no 1')) + T.suggestNoWhich(askBlock('boom'))])
  expect(ofCg(m, 'lessons-suggest-no')).toHaveLength(0)
  expect((await ($ as any).command.run(typedCmd('al-lessons', 'suggest no 1'))).text).toBe(T.suggestDismissed)
})

for (const version of ['2.1.326', '2.1.325']) {
  test(`record texts of /al-lessons never reach the model, engine ${version}`, async ($, on) => {
    const group = { key: 'k', sample: 'SECRET-SAMPLE', convs: 3, projects: 2, last: '2026-12-11', command: 'SECRET-COMMAND', catalog: null, examples: [] }
    const hits = [{ ts: '2026-12-01', project: 'site', kind: 'owner', text: 'SECRET-HIT' }]
    const m = await started($, on, a => (a[0] === 'lessons-suggest' ? ran(JSON.stringify({ groups: [group] })) : a[0] === 'catalog-why' ? ran(JSON.stringify({ hits, state: 'ok' })) : ran('{}')))
    chat.version = version
    const shows = version === '2.1.326'
    for (const args of ['suggest all', 'suggest', 'catalog why python-utf8-stdout']) {
      const r = await ($ as any).command.run(typedCmd('al-lessons', args))
      expect(r.text.includes('SECRET')).toBe(shows)
      expect(r.isTextDisplayOnly === true).toBe(shows)
    }
  })
}

test('/al-lessons suggest <n>: the question shows the text as a block with its length', async ($, on) => {
  const q = answeringAs(on, T.ruleAskNo)
  const group = { key: 'k', sample: 'boom <!-- hidden -->', convs: 3, projects: 1, last: '2026-12-11', command: null, catalog: null, examples: [] }
  await started($, on, a => (a[0] === 'lessons-suggest' ? ran(JSON.stringify({ groups: [group] })) : ran('{}')))
  await ($ as any).command.run(typedCmd('al-lessons', 'suggest'))
  expect(await ($ as any).command.run({ ...typedCmd('al-lessons', 'suggest 1'), origin: { kind: 'sdk' } })).toEqual({ text: T.suggestDeclined })
  expect(q.asked).toEqual([T.suggestAsk(askBlock(suggestPrompt(group, false)))])
})

const stepWrites = (on: any, writes: { m5: number; h1: number }[]) =>
  on('turn.step', async function* () {
    const w = writes.shift()!
    return { turnId: 't', index: 0, answer: '', toolUses: [], stopReason: null, usage: { ...turn.usage, cache_creation_input_tokens: w.m5 + w.h1, ephemeral_5m_input_tokens: w.m5, ephemeral_1h_input_tokens: w.h1 } }
  })

test('the cache lives as long as the last request wrote it for; a request that wrote nothing keeps the known lifetime', async ($, on) => {
  stepWrites(on, [{ m5: 1000, h1: 0 }, { m5: 0, h1: 0 }, { m5: 0, h1: 500 }])
  const statuses: (string | undefined)[] = []
  const m = await started($, on, () => noTurn(), statuses)
  for (const want of [5, 5, 60]) {
    for await (const _ of stepOf($)) void _
    await ($ as any).turn.complete(turn)
    await ($ as any).command.run({ command: 'al-band', args: '' })
    expect(statuses.at(-1)).toBe(T.ctx('512k', T.cacheLeft(want)))
  }
  expect(m.store.get('turn:id')).toMatchObject({ ttl: 3_600_000 })
})

const KEY = 'lessons-abc:1792000000000'

test('lessons: what a chat was shown and stopped on survives a reload of the plugin, and a compaction forgets it', async ($, on) => {
  const kept: SessionMessage[] = [{ role: 'user', text: 'summary', toolUses: [] }]
  on('session.compact', () => ({ messages: kept }))
  const store = new Map<string, unknown>([['lessonsShown:id', [KEY]], ['lessonsStopped:id', [`\n${KEY}`]]]) // written by the load before the reload
  const { contexts } = await lessonRig($, on, undefined, undefined, { store })
  await typed($, 'call gh api for all the repositories')
  expect(contexts.at(-1)).toEqual([])
  expect(await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })).toEqual({ result: 'ran' })
  await ($ as any).session.compact({ messages: kept })
  expect([store.has('lessonsShown:id'), store.has('lessonsStopped:id')]).toEqual([false, false])
})

test('lessons: a lesson that got the row id of a forgotten one is shown and stops as a new one', async ($, on) => {
  const store = new Map<string, unknown>([['lessonsShown:id', ['lessons-abc:1']], ['lessonsStopped:id', ['\nlessons-abc:1']]])
  const { contexts } = await lessonRig($, on, undefined, undefined, { store })
  await typed($, 'call gh api for all the repositories')
  expect(contexts.at(-1)).toHaveLength(1)
  expect(await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })).toEqual({ deny: gateText() })
  expect(store.get('lessonsShown:id')).toEqual(['lessons-abc:1', KEY])
  expect(store.get('lessonsStopped:id')).toEqual(['\nlessons-abc:1', `\n${KEY}`])
})

test('cheap_agent: a coder with no commands is asked about each time, with no "this chat" button', async ($, on) => {
  const buttons: string[][] = []
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => (buttons.push(e.questions[0].options.map((o: any) => o.label)), { deny: 'closed' }))
  spawning(on, [OKRUN])
  await agentRig($, on, { store: new Map<string, unknown>([['allowRun:id', [grantKey({ kind: 'coder', backend: 'auto', commands: [] })]]]) })
  await agentCall($, { role: 'coder' }) // a grant an older build kept does not count either
  await agentCall($, { role: 'coder', commands: ['npm test'] })
  expect(buttons).toEqual([[T.runAskYes, T.ruleAskNo], [T.runAskYes, T.runAskChatAgent, T.ruleAskNo]])
})

test('remembered: a fact under CLAUDE_CONFIG_DIR is toasted too', async ($, on) => {
  on('tool.call', { tool: 'Write' }, () => ({ result: 'ok' }))
  const m = await started($, on, () => ran('{}'), [], undefined, { CLAUDE_CONFIG_DIR: 'D:\\cfg' })
  await ($ as any).tool.call({ tool: 'Write', file_path: 'D:\\cfg\\projects\\X\\memory\\feedback_cache.md', content: 'x' })
  expect(m.toasts).toEqual([T.toast(T.remembered('feedback_cache'))])
})

test('a settings file the start could not read stays the error of /al-health when last-turn fails too', async ($, on) => {
  settingsRig(on, '{ "language": ')
  const m = await started($, on, () => ran('{}'), [], undefined, home, () => failed('OperationalError: x'))
  expect(m.toasts).toHaveLength(2)
  expect(m.store.get('lastError')).toMatchObject({ where: 'settings' })
})

test('cheap_agent: blank commands are no commands, for the question, the grant and the engine', async ($, on) => {
  const buttons: string[][] = []
  on('tool.call', { tool: 'AskUserQuestion' }, (_: unknown, e: any) => (buttons.push(e.questions[0].options.map((o: any) => o.label)), { deny: 'closed' }))
  spawning(on, [OKRUN])
  await agentRig($, on)
  await agentCall($, { role: 'coder', commands: ['', '  '] })
  expect(buttons).toEqual([[T.runAskYes, T.ruleAskNo]])
})

test('lessons: a second window on the chat keeps what the first one wrote to the store', async ($, on) => {
  const store = new Map<string, unknown>([['lessonsStopped:id', []]])
  await lessonRig($, on, undefined, undefined, { store })
  await ($ as any).command.run({ command: 'al-band', args: '' })
  store.set('lessonsShown:id', ['other:1']) // the other window: its compaction dropped ours and it showed one of its own
  await typed($, 'call gh api for all the repositories')
  expect(store.get('lessonsShown:id')).toEqual(['other:1', KEY])
  await ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })
  store.set('lessonsStopped:id', ['other:2'])
  await ($ as any).tool.call({ tool: 'Bash', agentId: 'a1', command: 'gh api /repos/x' })
  expect(store.get('lessonsStopped:id')).toEqual(['other:2', `a1\n${KEY}`])
})

test('lessons: two commands stopped at once are both kept in the store', async ($, on) => {
  const store = new Map<string, unknown>()
  await lessonRig($, on, undefined, undefined, { store })
  await Promise.all(['a1', 'a2'].map(agentId => ($ as any).tool.call({ tool: 'Bash', agentId, command: 'gh api /repos/x' })))
  expect(store.get('lessonsStopped:id')).toEqual([`a1\n${KEY}`, `a2\n${KEY}`])
})

test('lessons: a compaction during a write of the stopped lessons leaves nothing in the store', async ($, on) => {
  const kept: SessionMessage[] = [{ role: 'user', text: 'summary', toolUses: [] }]
  on('session.compact', () => ({ messages: kept }))
  let release = () => {}
  let reached = () => {}
  const gate = new Promise<void>(r => (release = r))
  const writing = new Promise<void>(r => (reached = r))
  const store = Object.assign(new Map<string, unknown>(), { hold: (key: string) => (key === 'lessonsStopped:id' ? (reached(), gate) : undefined) })
  const { m } = await lessonRig($, on, undefined, undefined, { store })
  const call = ($ as any).tool.call({ tool: 'Bash', command: 'gh api /repos/x' })
  await writing
  const compaction = ($ as any).session.compact({ messages: kept })
  await m.clock.advance(20) // time for a delete that does not wait to go ahead of the write
  release()
  await Promise.all([call, compaction])
  expect(store.has('lessonsStopped:id')).toBe(false)
})

// ---- the sandbox of alethite:tester ----
const COPY = 'aaaaaaaaaaaa-111111'
const sandboxRig = async ($: any, on: any, over: Record<string, object> = {}) => {
  on('turn.start', () => ({ turnId: 't' }))
  const answers: Record<string, object> = {
    'sandbox-new': { ok: true, copy: COPY, state: 'abc', files: 3 },
    'sandbox-run': { ok: true, exit: 1, killed: false, stdout: 'OUT', stderr: 'ERR' },
    'sandbox-state': { ok: true, state: 'abc' },
    ...over,
  }
  const spawned: any[] = [] // sandbox-run is spawned: a command of 600 s is longer than $.process.run waits
  on('process.spawn', async function* (_: unknown, e: any) {
    spawned.push(e)
    yield { stream: 'stdout', text: JSON.stringify(answers['sandbox-run']) }
    return { value: { code: 0, signal: null } } as any
  })
  return Object.assign(await started($, on, a => ran(JSON.stringify(answers[a[0]!] ?? {}))), { spawned })
}
const sbx = ($: any, input: object = {}) => $.tool.call({ tool: 'mcp__alethite__sandbox', ...input })
const tasks = (m: { runs: { argv: string[]; stdin?: string }[] }, cmd: string) => ofCg(m, cmd).map(r => JSON.parse(r.stdin!))

test('sandbox: without copy and project a copy of the chat folder, with the notes of new', async ($, on) => {
  answering(on, T.runAskYes)
  const m = await sandboxRig($, on, { 'sandbox-new': { ok: true, copy: COPY, state: 'abc', files: 3, note: 'NOTE' } })
  expect(await sbx($)).toEqual({ result: `copy: ${COPY}\nfiles: 3\nstate: abc\nNOTE` })
  await sbx($, { project: 'C:/other', packages: ['numpy', 'rust'], base: 'v1' })
  expect(tasks(m, 'sandbox-new')).toEqual([{ project: 'C:/w' }, { project: 'C:/other', packages: ['numpy', 'rust'], base: 'v1' }])
})

test('sandbox: a place cg.py asks about is used only after the owner\'s Yes', async ($, on) => {
  const q = answering(on, T.ruleAskNo)
  const m = await sandboxRig($, on, { 'sandbox-new': { ok: true, ask: 'C:/place', project: 'C:/w' } })
  expect(await sbx($)).toEqual({ deny: T.runDeclined })
  expect(tasks(m, 'sandbox-new')).toEqual([{ project: 'C:/w' }])
  expect(q[0]).toContain('C:/place')
  expect(q[0]).toContain('sandboxDir')
})

test('sandbox: the owner\'s Yes to the place makes the copy', async ($, on) => {
  answering(on, T.sandboxAskYes)
  let asked = 0
  const m = await sandboxRig($, on, { 'sandbox-new': { toJSON: () => (asked++ ? { ok: true, copy: COPY, state: 'abc', files: 3 } : { ok: true, ask: 'C:/place', project: 'C:/w' }) } })
  expect(await sbx($)).toEqual({ result: `copy: ${COPY}\nfiles: 3\nstate: abc` })
  expect(tasks(m, 'sandbox-new')).toEqual([{ project: 'C:/w' }, { project: 'C:/w', allow: true }])
})

test('sandbox: a command runs in the copy, over 600 seconds is 600, the answer holds the exit code and both outputs', async ($, on) => {
  const m = await sandboxRig($, on)
  expect(await sbx($, { copy: COPY, command: 'python t.py scenarios', stdin: 'in', cwd: 'repo', seconds: 900 })).toEqual({ result: 'exit 1\nstdout:\nOUT\nstderr:\nERR' })
  expect(m.spawned.map(e => [e.argv.slice(4), JSON.parse(e.input), e.timeoutMs])).toEqual([[['sandbox-run'], { copy: COPY, command: 'python t.py scenarios', stdin: 'in', seconds: 600, cwd: 'repo' }, undefined]])
})

test('sandbox: the note of a run, the age of an old copy, goes to the model', async ($, on) => {
  await sandboxRig($, on, { 'sandbox-run': { ok: true, exit: 0, killed: false, stdout: '', stderr: '', note: 'OLD' } })
  expect(await sbx($, { copy: COPY, command: 'x' })).toEqual({ result: 'exit 0\nstdout:\n\nstderr:\n\nOLD' })
})

test('sandbox: a killed command says so', async ($, on) => {
  await sandboxRig($, on, { 'sandbox-run': { ok: true, exit: -1, killed: true, stdout: '', stderr: '' } })
  expect(await sbx($, { copy: COPY, command: 'x' })).toEqual({ result: `exit -1 (${T.sandboxKilled})\nstdout:\n\nstderr:\n` })
})

test('sandbox: a refusal of the engine goes to the model as text, with no toast', async ($, on) => {
  const m = await sandboxRig($, on, { 'sandbox-run': { ok: false, error: 'the sandbox is busy' } })
  expect(await sbx($, { copy: COPY, command: 'x' })).toEqual({ deny: 'the sandbox is busy' })
  expect(m.toasts).toEqual([])
})

const testerRig = async ($: any, on: any, check: () => any) => {
  let started_ = 0
  on('agent.spawn', () => (started_++, { model: 'm', agentId: AG }))
  const m = await started($, on, a => (a[0] === 'sandbox-check' ? check() : ran('{}')))
  return { m, spawned: () => started_, spawn: (type = 'alethite:tester') => $.agent.spawn({ prompt: 'p', subagentType: type }) }
}

test('tester: starts when the rights are in order, the check asked first, and no other agent is checked', async ($, on) => {
  const r = await testerRig($, on, () => ran('{"ok":true}'))
  await r.spawn('alethite:coder')
  expect(ofCg(r.m, 'sandbox-check')).toEqual([])
  expect(await r.spawn()).toEqual({ model: 'm', agentId: AG })
  expect(ofCg(r.m, 'sandbox-check').length).toBe(1)
  expect(r.m.toasts).toEqual([])
})

test('tester: with others on the sandbox folder it is not started, the owner gets a toast', async ($, on) => {
  const r = await testerRig($, on, () => ran(JSON.stringify({ ok: false, warn: true, error: 'OPEN\nicacls x /reset' })))
  expect(await r.spawn()).toEqual({ deny: 'OPEN\nicacls x /reset' })
  expect(r.spawned()).toBe(0)
  expect(r.m.toasts).toEqual([T.toast('OPEN')])
})

for (const [name, check] of [
  ['an error of cg.py', () => ran('{"ok":false,"error":"boom"}')],
  ['no JSON', () => ran('garbage')],
  ['an empty answer', () => ran('{}')],
  ['a process that does not start', () => ({ deny: 'boom' })],
] as const)
  test(`tester: a check that breaks (${name}) starts nothing`, async ($, on) => {
    const r = await testerRig($, on, check)
    const out: any = await r.spawn()
    expect(out.deny).toContain(T.sandboxCheckFailed('').split(' (')[0]!)
    expect(r.spawned()).toBe(0)
    expect(r.m.toasts.length).toBe(1)
  })

test('sandbox: others have access: the refusal to the agent, its first line to the owner, each time', async ($, on) => {
  const open = { ok: false, warn: true, error: 'OPEN\nicacls x /reset' }
  const m = await sandboxRig($, on, { 'sandbox-run': open, 'sandbox-new': open })
  expect(await sbx($, { copy: COPY, command: 'x' })).toEqual({ deny: open.error })
  expect(await sbx($)).toEqual({ deny: open.error })
  expect(m.toasts).toEqual([T.toast('OPEN'), T.toast('OPEN')])
})

test('sandbox: input that asks for nothing is refused, nothing run', async ($, on) => {
  const m = await sandboxRig($, on)
  for (const input of [{ command: 'x' }, { state: true }, { copy: COPY }, { copy: COPY, command: '  ' }]) expect(await sbx($, input)).toEqual({ deny: T.sandboxBadInput })
  expect(m.runs.filter(r => r.argv[0]!.startsWith('sandbox'))).toEqual([])
})

test('sandbox: state says whether the project changed since the copy was made', async ($, on) => {
  let now = 'abc'
  const m = await sandboxRig($, on, { 'sandbox-state': { ok: true, get state() { return now } } })
  expect(await sbx($, { copy: COPY, state: true })).toEqual({ deny: T.sandboxUnknownCopy })
  await sbx($)
  expect(await sbx($, { copy: COPY, state: true })).toEqual({ result: T.sandboxSame('abc') })
  now = 'abc+12345678'
  expect(await sbx($, { copy: COPY, state: true })).toEqual({ result: T.sandboxChanged('abc', 'abc+12345678') })
  expect(tasks(m, 'sandbox-state')[0]).toEqual({ project: 'C:/w', copy: COPY })
})

test('sandbox: state says when repo/ is no longer what was copied', async ($, on) => {
  await sandboxRig($, on, { 'sandbox-state': { ok: true, state: 'abc', touched: true } })
  await sbx($)
  expect(await sbx($, { copy: COPY, state: true })).toEqual({ result: `${T.sandboxSame('abc')}\n${T.sandboxTouched}` })
})

test('sandbox: take goes with a new copy only when the one who got the last has ended, or asks again itself', async ($, on) => {
  const m = await sandboxRig($, on)
  const other = 'a'.repeat(17)
  await $.turn.start({ text: '', turnId: 't', agentId: AG })
  await sbx($, { agentId: AG }) // nothing known yet
  await sbx($, { agentId: other }) // its holder is still running
  await sbx($, { agentId: AG })
  await ($ as any).turn.complete({ ...turn, agentId: AG })
  await sbx($, { agentId: other }) // the holder has ended
  await sbx($) // the holder is an agent nothing is known of
  await sbx($) // the main chat asks again itself
  await sbx($, { agentId: other }) // the main chat never counts as ended
  expect(tasks(m, 'sandbox-new').map(t => t.take)).toEqual([undefined, undefined, undefined, COPY, undefined, COPY, undefined])
})

test("the owner's cg.py commands are refused each time, to the main chat and to a subagent; a copy and another command pass", async ($, on) => {
  await bgRig($, on, 'alethite:coder')
  const run = (command: string, agentId?: string) => bash($, { command, ...(agentId ? { agentId } : {}) })
  const refused = { deny: T.ownerSlash('forget', '/al-index forget') }
  expect(await run('python cg.py forget --conv a --pos 1')).toEqual(refused)
  expect(await run('python cg.py forget --conv a --pos 1')).toEqual(refused)
  expect(await $.tool.call({ tool: 'PowerShell', command: 'python cg.py forget', agentId: AG })).toEqual(refused)
  expect(await run('python cg.py lesson-save --action a', AG)).toEqual({ deny: T.ownerTool('lesson-save', 'lesson_save') })
  expect(await run('echo \'{"allow":true}\' | python cg.py sandbox-new', AG)).toEqual({ deny: T.ownerTool('sandbox-new', 'sandbox') })
  expect(await run('python cg.py settings-fill --values x')).toEqual({ deny: T.ownerTerminal('settings-fill', 'python cg.py settings-fill --values x') })
  expect(await run('python cg.py --db C:/tmp/x/index.db forget')).toEqual({ result: 'ran' })
  expect(await run('python cg.py --db C:/u/.claude/alethite/index.db forget')).toEqual(refused)
  expect(await run('python cg.py status')).toEqual({ result: 'ran' })
  expect(await run('python cg.py --db "$db" forget')).toEqual({ deny: T.ownerDbPath!('forget') })
})

test("the owner's cg.py commands: with a settings.json that cannot be read, any index.db is the real one", async ($, on) => {
  settingsRig(on, '{ "indexDir": "D:/mem", }')
  on('tool.call', { tool: ['Bash', 'PowerShell'] }, () => ({ result: 'ran' }))
  await started($, on, () => ran('{}'), [], undefined, home)
  expect(await bash($, { command: 'python cg.py --db D:/mem/index.db forget' })).toEqual({ deny: T.ownerSlash('forget', '/al-index forget') })
  expect(await bash($, { command: 'python cg.py --db D:/mem/copy.db forget' })).toEqual({ result: 'ran' })
})

test('lesson_save: a trigger too wide is not saved and not asked about; a narrow one is saved and says how wide it is', async ($, on) => {
  let width: object = { commands: 40, chats: 9, wide: true, partial: false, example: 'npm publish --dry-run' }
  const asked = answering(on, T.runAskYes)
  const m = await started($, on, a => (a[0] === 'lesson-width' ? ran(JSON.stringify(width)) : a[0] === 'lesson-save' ? ran(JSON.stringify({ new: true, text: 'Action: a', pos: 1 })) : ran('{}')))
  const save = () => $.tool.call({ tool: 'mcp__alethite__lesson_save', action: 'a', symptom: 's', cause: 'c', trigger: 'npm publish' })
  expect(await save()).toEqual({ result: T.lessonTooWide(40, 9, false, fenced('npm publish --dry-run')) })
  expect(ofCg(m, 'lesson-save')).toEqual([])
  expect(asked).toEqual([])

  width = { commands: 3, chats: 2, wide: false, partial: true, example: 'x' }
  expect(await save()).toEqual({ result: `${T.lessonSaved('Action: a')} ${T.lessonWidth(3, 2, true)}` })

  width = { commands: 0, chats: 0, wide: false, partial: true, example: null } // the time ran out with nothing found: say nothing
  expect(await save()).toEqual({ result: T.lessonSaved('Action: a') })
})

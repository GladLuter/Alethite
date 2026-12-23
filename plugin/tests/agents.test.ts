import { expect, test } from 'claude-code/testing'
import { agentQuestion, agentRefusalText, agentResultText, agentRow, agentsArg, agentsStatusText, drain, feed, hasRecommendation, recheckNote } from '../hooks/agents'
import { parseCg } from '../hooks/py'
import { askBlock } from '../hooks/quote'
import { T } from '../hooks/text'

test('agentsArg: every form, and anything else is null', () => {
  expect(agentsArg('')).toEqual({ verb: 'status' })
  expect(agentsArg('  ')).toEqual({ verb: 'status' })
  expect(agentsArg('status')).toEqual({ verb: 'status' })
  expect(agentsArg('check')).toEqual({ verb: 'check' })
  expect(agentsArg('key')).toEqual({ verb: 'key' })
  expect(agentsArg('external on')).toEqual({ verb: 'external', value: 'on' })
  expect(agentsArg('ollama off')).toEqual({ verb: 'ollama', value: 'off' })
  expect(agentsArg('openrouter on')).toEqual({ verb: 'openrouter', value: 'on' })
  expect(agentsArg('url http://h:1')).toEqual({ verb: 'url', value: 'http://h:1' })
  expect(agentsArg('minutes 90')).toEqual({ verb: 'minutes', value: '90' })
  expect(agentsArg('recheck 14')).toEqual({ verb: 'recheck', value: '14' })
  for (const bad of ['external', 'external maybe', 'ollama', 'ollama on off', 'url', 'minutes', 'minutes 1 2', 'recheck', 'recheck 1 2', 'key now', 'check x', 'nonsense', 'status x']) expect(agentsArg(bad)).toBeNull()
})

const startedAt = 1_000_000
const run = { id: 1, role: 'scout', model: 'm', step: 4, of: 30, startedAt, limitMs: 45 * 60_000 }

test('agentRow: role, model, step and minutes, in the orange tone', () => {
  const r = agentRow(run, startedAt + 60_000)
  expect(r.barTone).toBe('claude')
  expect(r.text).toBe(T.agentsRow('scout', 'm', 4, 30, 1))
})

test('agentRow: the bar follows the steps when they are ahead, the time when it is ahead, and never passes full', () => {
  expect(agentRow(run, startedAt + 60_000).bar).toBe('▰▱▱▱▱▱▱▱▱▱') // 4/30 = 0.13 -> 1 of 10
  const slow = { ...run, step: 2 }
  expect(agentRow(slow, startedAt + 30 * 60_000).bar).toBe('▰▰▰▰▰▰▱▱▱▱') // 30 of 45 min = 0.66 beats 2/30
  expect(agentRow(slow, startedAt + 99 * 60_000).bar).toBe('▰▰▰▰▰▰▰▰▰▰')
})

test('feed: pieces cut in the middle of a line are joined', () => {
  const a = feed('', '{"progress":{"st')
  const b = feed(a.rest, 'ep":1}}\n{"ok"')
  expect(b.lines).toEqual(['{"progress":{"step":1}}'])
  expect(feed(b.rest, ':true}\n').lines).toEqual(['{"ok":true}'])
  expect(feed('x', 'y\nz')).toEqual({ lines: ['xy'], rest: 'z' })
})

// C1: the engine writes camelCase (engine/src/proto.rs)
test('agentResultText, parseCg: a cut never leaves half of an emoji', () => {
  expect(agentResultText({ ok: true, text: 'x'.repeat(19_998) + '😀' + 'y'.repeat(9) })).not.toMatch(/\p{Cs}/u)
  let msg = ''
  try {
    parseCg({ exitCode: 1, stderr: '😀' + 'x'.repeat(299) }, undefined)
  } catch (err) {
    msg = (err as Error).message
  }
  expect(msg).not.toMatch(/\p{Cs}/u)
})

test('agentResultText: the files and commands come after the text, and a long text is cut before them', () => {
  const r = { text: 'x'.repeat(30_000), filesChanged: ['a.ts', 'b.ts'], commandsRun: [{ command: 'npm test', exitCode: 0 }, { command: 'ls', exitCode: 0 }] }
  const out = agentResultText(r)
  expect(out.endsWith(`${T.agentsFiles('a.ts, b.ts')}\n${T.agentsCommands(2, `${T.agentsExit('npm test', 0)}\n${T.agentsExit('ls', 0)}`)}\n${T.agentsOtherFiles}`)).toBe(true)
  expect(out.startsWith('x'.repeat(19_999) + '…' + `\n${T.agentsCut}\n`)).toBe(true)
  expect(agentResultText({ text: 'hi', filesChanged: [], commandsRun: [] })).toBe('hi')
})

test('agentRefusalText: the reason, and what was changed before the run stopped', () => {
  expect(agentRefusalText({ ok: false, error: 'step limit', filesChanged: ['a.ts'], commandsRun: [{ command: 't', exitCode: 1 }] })).toBe(`step limit\n${T.agentsFiles('a.ts')}\n${T.agentsCommands(1, T.agentsExit('t', 1))}\n${T.agentsOtherFiles}`)
  expect(agentRefusalText({ ok: false, error: 'no model' })).toBe('no model')
})

test('agentResultText and agentRefusalText: control files a command changed come last, for the owner to look at', () => {
  const r = { text: 'done', filesChanged: ['a.ts'], commandsRun: [{ command: 't', exitCode: 0 }], controlChanged: ['.mcp.json', '.claude/settings.json'] }
  expect(agentResultText(r)).toBe(`done\n${T.agentsFiles('a.ts')}\n${T.agentsCommands(1, T.agentsExit('t', 0))}\n${T.agentsOtherFiles}\n${T.agentsControl('.mcp.json, .claude/settings.json')}`)
  expect(agentRefusalText({ ok: false, error: 'step limit', controlChanged: ['CLAUDE.md'] })).toBe(`step limit\n${T.agentsControl('CLAUDE.md')}`)
  expect(agentResultText({ text: 'hi', controlChanged: [] })).toBe('hi')
})

test('agentResultText: the service and model, each exit code, and a killed command', () => {
  const r = { text: 'ok', backend: 'openrouter', model: 'm:free', commandsRun: [{ command: 'npm.cmd test', exitCode: 1 }, { command: 'x', exitCode: -1, killed: true }] }
  expect(agentResultText(r)).toBe(`ok\n${T.agentsBy('openrouter', 'm:free')}\n${T.agentsCommands(2, `${T.agentsExit('npm.cmd test', 1)}\n${T.agentsKilled('x')}`)}\n${T.agentsOtherFiles}`)
})

test('agentResultText: files that could not be checked are said so', () => {
  expect(agentResultText({ text: 'hi', controlUnchecked: true })).toBe(`hi\n${T.agentsUnchecked}`)
})

test('hasRecommendation: any model in recommend, whatever ok says', () => {
  expect(hasRecommendation({ recommend: { ollama: { scout: '', coder: '' }, openrouter: { scout: 'a', coder: '' } } })).toBe(true)
  expect(hasRecommendation({ recommend: { ollama: { scout: '', coder: '' }, openrouter: { scout: '', coder: '' } } })).toBe(false)
  expect(hasRecommendation({ ok: false })).toBe(false)
})

// I1: the abort of an interrupted turn lets the child go: the loop ends and the stream is closed
test('drain: an abort ends the loop over a child that never ends, and closes it', async () => {
  let ended = false
  async function* child() {
    try {
      for (;;) {
        await new Promise(r => (globalThis as any).setTimeout(r, 5))
        yield { stream: 'stdout' as const, text: 'x\n' }
      }
    } finally {
      ended = true
    }
  }
  const stop = new AbortController()
  let n = 0
  const done = drain(child(), stop.signal, async () => {
    if (++n === 3) stop.abort()
  })
  await done
  expect(ended).toBe(true)
  expect(n).toBeLessThan(10)
})

test('drain: a signal that fired before it starts closes the child at once, nothing is read', async () => {
  let started = false
  async function* child() {
    started = true
    await new Promise(r => (globalThis as any).setTimeout(r, 20))
    yield { stream: 'stdout' as const, text: 'x\n' }
  }
  const stop = new AbortController()
  stop.abort()
  let n = 0
  await drain(child(), stop.signal, async () => void n++)
  expect(n).toBe(0)
  expect(started).toBe(false)
})

test('drain: no signal reads the child to its end', async () => {
  async function* child() {
    yield { stream: 'stdout' as const, text: 'a' }
    yield { stream: 'stderr' as const, text: 'b' }
  }
  const got: string[] = []
  await drain(child(), undefined, async c => void got.push(c.text))
  expect(got).toEqual(['a', 'b'])
})

test('recheckNote: only when python says it is due, and once a day', () => {
  const due = { recheck: { days: 7, last: '2026-12-01', due: true } }
  expect(recheckNote(due, undefined, '2026-12-15')).toBe(T.agentsRecheckDue('2026-12-01', 7))
  expect(recheckNote(due, '2026-12-14', '2026-12-15')).toBe(T.agentsRecheckDue('2026-12-01', 7))
  expect(recheckNote(due, '2026-12-15', '2026-12-15')).toBeUndefined() // already shown today
  expect(recheckNote({ recheck: { days: 7, last: '2026-12-10', due: false } }, undefined, '2026-12-15')).toBeUndefined()
  expect(recheckNote({}, undefined, '2026-12-15')).toBeUndefined() // an older cg.py without the field
  expect(recheckNote(undefined, undefined, '2026-12-15')).toBeUndefined() // the status never loaded
  expect(recheckNote({ recheck: { days: 7, last: null, due: true } }, undefined, '2026-12-15')).toBe(T.agentsRecheckDue(null, 7))
})

test('agentsStatusText: the last check and the reminder close the status', () => {
  const text = agentsStatusText({ maxMinutes: 45, recheck: { days: 7, last: '2026-12-01', due: true } })
  expect(text.split('\n').at(-1)).toBe(T.agentsRecheck(7, '2026-12-01', true))
  expect(agentsStatusText({}).split('\n').at(-1)).toBe(T.agentsRecheck(0, null, false))
})

test('agentsStatusText: a role model that obeyed a hidden instruction gets one note, any other none', () => {
  const ollama = { on: true, scout: 'bad:2b', coder: 'bad:2b' }
  expect(agentsStatusText({ ollama, unsafe: ['bad:2b'] }).split(T.agentsUnsafe('bad:2b')).length).toBe(2)
  expect(agentsStatusText({ ollama, unsafe: ['other'] })).not.toContain(T.agentsUnsafe('bad:2b'))
  expect(agentsStatusText({ ollama })).not.toContain(T.agentsUnsafe('bad:2b'))
})

test('agentQuestion: the whole task and one command a line in code blocks, a coder warned; too long is refused, not cut', () => {
  const q = agentQuestion('coder', 'ollama', 'fix ```x```\u001b[2J', ['npm test', 'a\nb']) as { ask: string }
  expect(q.ask).toContain(`\`\`\`\`\nfix \`\`\`x\`\`\`[2J\n\`\`\`\`\n${T.askLength(15)}`) // the length counts what was taken out
  expect(q.ask).toContain('```\nnpm test\na ⏎ b\n```')
  expect(q.ask).toContain(T.agentAskCoderRisk)
  expect(q.ask).toContain(T.agentCoder)
  expect(agentQuestion('scout', 'auto', 't', [])).toEqual({ ask: T.agentAsk(T.agentScout, 'auto', askBlock('t'), '') })
  expect(agentQuestion('scout', 'auto', 'я'.repeat(2001), [])).toEqual({ deny: T.askTooLong('task', 2001, 2000) })
  expect('ask' in agentQuestion('scout', 'auto', '😀'.repeat(2000), [])).toBe(true) // code points, not UTF-16 units
  expect(agentQuestion('coder', 'auto', 't', ['x'.repeat(2001)])).toEqual({ deny: T.askTooLong('commands', 2001, 2000) })
})

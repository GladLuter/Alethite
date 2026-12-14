import { expect, test } from 'claude-code/testing'
import { agentRow, agentsArg, drain, feed, lines } from '../hooks/agents'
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
  for (const bad of ['external', 'external maybe', 'ollama', 'ollama on off', 'url', 'minutes', 'minutes 1 2', 'key now', 'check x', 'nonsense', 'status x']) expect(agentsArg(bad)).toBeNull()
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

test('lines: pieces cut in the middle of a line are joined', () => {
  expect(lines(['{"progress":{"st', 'ep":1}}\n{"ok"', ':true}'])).toEqual(['{"progress":{"step":1}}', '{"ok":true}'])
  expect(lines(['a\nb\n\n'])).toEqual(['a', 'b'])
  expect(lines([])).toEqual([])
  expect(feed('x', 'y\nz')).toEqual({ lines: ['xy'], rest: 'z' })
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

test('drain: no signal reads the child to its end', async () => {
  async function* child() {
    yield { stream: 'stdout' as const, text: 'a' }
    yield { stream: 'stderr' as const, text: 'b' }
  }
  const got: string[] = []
  await drain(child(), undefined, async c => void got.push(c.text))
  expect(got).toEqual(['a', 'b'])
})

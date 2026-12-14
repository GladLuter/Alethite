import { expect, test } from 'claude-code/testing'
import { agentRow, agentsArg, feed, lines } from '../hooks/agents'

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
const run = { role: 'scout', model: 'm', step: 4, of: 30, startedAt, limitMs: 45 * 60_000 }

test('agentRow: role, model, step and minutes, in the orange tone', () => {
  const r = agentRow(run, startedAt + 60_000)
  expect(r.barTone).toBe('claude')
  expect(r.text).toContain('scout')
  expect(r.text).toContain('m')
  expect(r.text).toContain('4/30')
  expect(r.text).toContain('1')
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

import { expect, test } from 'claude-code/testing'
import { chatLabel, grantKey } from '../hooks/grant'
import { T } from '../hooks/text'

test('grantKey: a background run by its exact command and folder, an agent by role, service and set of commands, lessons as one', () => {
  const run = grantKey({ kind: 'bg', command: 'npm test', cwd: 'C:/w' })
  expect(grantKey({ kind: 'bg', command: 'npm test', cwd: 'C:/w' })).toBe(run)
  expect(grantKey({ kind: 'bg', command: 'npm test ', cwd: 'C:/w' })).not.toBe(run)
  expect(grantKey({ kind: 'bg', command: 'npm test', cwd: 'C:/x' })).not.toBe(run)
  const coder = grantKey({ kind: 'coder', backend: 'auto', commands: ['b', 'a'] })
  expect(grantKey({ kind: 'coder', backend: 'auto', commands: ['a', 'b', 'a'] })).toBe(coder) // a set: order and repeats do not matter
  expect(grantKey({ kind: 'coder', backend: 'auto', commands: ['a', 'b', 'c'] })).not.toBe(coder)
  expect(grantKey({ kind: 'coder', backend: 'openrouter', commands: ['a', 'b'] })).not.toBe(coder)
  expect(grantKey({ kind: 'scout', backend: 'auto', commands: ['a', 'b'] })).not.toBe(coder)
  expect(grantKey({ kind: 'lesson' })).toBe('lesson')
  for (const old of ['bg', 'scout', 'coder']) expect([run, coder]).not.toContain(old) // what an older build kept grants nothing now
})

test('chatLabel: the button says what it grants', () => {
  expect(chatLabel({ kind: 'bg', command: 'x', cwd: 'C:/w' })).toBe(T.runAskChatCommand)
  expect(chatLabel({ kind: 'scout', backend: 'auto', commands: [] })).toBe(T.runAskChatAgent)
  expect(chatLabel({ kind: 'lesson' })).toBe(T.runAskChatLesson)
})

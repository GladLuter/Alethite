import { expect, test } from 'claude-code/testing'
import { chatLabel, grantKey, typedByOwner } from '../hooks/grant'
import { T } from '../hooks/text'

const bg = { kind: 'bg', command: 'npm test', cwd: 'C:/w', name: 'tests', ifCold: 'show', report: 'end' } as const

test('grantKey: a background run as the question showed it, an agent by role, service and set of commands, lessons as one', () => {
  const run = grantKey(bg)
  expect(grantKey({ ...bg })).toBe(run)
  expect(grantKey({ ...bg, command: 'npm test ' })).not.toBe(run)
  expect(grantKey({ ...bg, cwd: 'C:/x' })).not.toBe(run)
  // the status file the mod reads, what a cold cache does, the name in the finish message, when it reports: each was in the question
  for (const other of [{ statusFile: 'C:/w/.env' }, { ifCold: 'new_worker' }, { name: 'tests2' }, { report: 'now' }] as const) expect(grantKey({ ...bg, ...other })).not.toBe(run)
  const coder = grantKey({ kind: 'coder', backend: 'auto', commands: ['b', 'a'] })
  expect(grantKey({ kind: 'coder', backend: 'auto', commands: ['a', 'b', 'a'] })).toBe(coder) // a set: order and repeats do not matter
  expect(grantKey({ kind: 'coder', backend: 'auto', commands: ['a', 'b', 'c'] })).not.toBe(coder)
  expect(grantKey({ kind: 'coder', backend: 'openrouter', commands: ['a', 'b'] })).not.toBe(coder)
  expect(grantKey({ kind: 'scout', backend: 'auto', commands: ['a', 'b'] })).not.toBe(coder)
  expect(grantKey({ kind: 'lesson' })).toBe('lesson')
  for (const old of ['bg', 'scout', 'coder']) expect([run, coder]).not.toContain(old) // what an older build kept grants nothing now
})

test('chatLabel: the button says what it grants', () => {
  expect(chatLabel(bg)).toBe(T.runAskChatCommand)
  expect(chatLabel({ kind: 'scout', backend: 'auto', commands: [] })).toBe(T.runAskChatAgent)
  expect(chatLabel({ kind: 'lesson' })).toBe(T.runAskChatLesson)
})

test('typedByOwner: the terminal, the desktop Code tab and a remote session are the owner typing; anything else is not', () => {
  for (const kind of ['composer', 'sdk', 'bridge']) expect(typedByOwner({ kind })).toBe(true)
  for (const origin of [undefined, null, {}, { kind: 'plugin', name: 'x' }, { kind: 'unclassified' }, { kind: 'task-notification' }, 'composer']) expect(typedByOwner(origin)).toBe(false)
})

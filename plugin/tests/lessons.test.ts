import { expect, test } from 'claude-code/testing'
import { END, forgetArg, formatLessons, gateFor, lessonContext, lessonsMatchArgs, lessonSaveArgs, orderArg, orderedRules, reorder, ruleCost, rulesContext, rulesDue, RULES_EVERY, START, tokensOf } from '../hooks/lessons'
import { T } from '../hooks/text'

const lesson = (id: number, trigger: string | null) => ({ id, conv: 'c', pos: id, ts: '2026-10-20T00:00:00Z', text: `Action: a${id}`, trigger, from: id === 2 ? 'NOTEBOOK' : null, fix: null, global: false })

test('gate: the first lesson whose trigger the command holds, in any case, not one that stopped already, never one without a trigger', () => {
  const all = [lesson(1, null), lesson(2, 'npm publish'), lesson(3, 'NPM PUBLISH --tag')]
  expect(gateFor('npm Publish --tag next', all, new Set())?.id).toBe(2)
  expect(gateFor('npm Publish --tag next', all, new Set([2]))?.id).toBe(3)
  expect(gateFor('git status', all, new Set())).toBeUndefined()
  expect(gateFor(undefined, all, new Set())).toBeUndefined()
})

test('gate: a trigger shorter than 8 characters stops nothing (lessons.py refuses it, another computer or an older build may not)', () => {
  expect(gateFor('git status', [lesson(1, ''), lesson(2, 'git')], new Set())).toBeUndefined()
})

test('context: between the marks, each lesson on one line and at most 600 characters', () => {
  const block = lessonContext([{ id: 1, conv: 'c', pos: 1, text: 'Action: x\nSymptom: ' + 'я'.repeat(900), score: 0.7 }])
  const lines = block.split('\n')
  expect([lines[0], lines[1], lines.at(-1)]).toEqual([START, T.lessonsIntro, END])
  expect(lines[2]!.length).toBe(602) // "- " and 600
  expect(lines[2]!.endsWith('…')).toBe(true)
})

test('list and forget: one line a lesson with its pos and the computer it came from; forget takes a pos only', () => {
  expect(formatLessons([lesson(2, null)], new Set(), [])).toBe('pos=2 [2026-10-20 NOTEBOOK] Action: a2')
  expect(formatLessons([], new Set(), [])).toBe(T.noLessons)
  expect([forgetArg(''), forgetArg(' forget 12 '), forgetArg('forget x'), forgetArg('all')]).toEqual([null, 12, undefined, undefined])
})

const rule = (id: number, fix: string, global = true) => ({ ...lesson(id, null), fix, global })

const at = (id: number, fix: string | null = `Fix ${id}`, global = true) => ({ ...rule(id, fix ?? ''), ts: `2026-10-${10 + id}T00:00:00Z`, fix, global })
const fixesOf = (r: { fix: string | null }[]) => r.map(l => l.fix)

test('orderedRules: the owner order first, the rest oldest first; an unknown pos is skipped', () => {
  const all = [at(3), at(2), at(1)] // newest first, as cg.py gives them
  expect(orderedRules(all, [1, 3]).map(l => l.pos)).toEqual([1, 3, 2])
  expect(orderedRules(all, []).map(l => l.pos)).toEqual([1, 2, 3])
  expect(orderedRules(all, [9, 2]).map(l => l.pos)).toEqual([2, 1, 3])
})

test('orderedRules: the same ts goes by pos; the same fix once; no fix or not global, none', () => {
  const same = (pos: number) => ({ ...at(pos), ts: '2026-10-20T00:00:00Z' })
  expect(orderedRules([same(5), same(4)], []).map(l => l.pos)).toEqual([4, 5])
  expect(fixesOf(orderedRules([at(2, 'Same'), at(1, 'Same')], []))).toEqual(['Same'])
  expect(orderedRules([at(1, null), at(2, 'x', false)], [])).toEqual([])
})

test('rulesContext: between the marks with the intro; five rules of 300 characters all stay; none, undefined', () => {
  expect(rulesContext(['Fix three', 'Fix one'])!.split('\n')).toEqual([START, T.rulesIntro, '- Fix three', '- Fix one', END])
  expect(rulesContext([1, 2, 3, 4, 5].map(i => `${i}${'x'.repeat(299)}`))!.split('\n').length).toBe(2 + 5 + 1)
  expect(rulesContext([])).toBeUndefined()
})

test('rules: one long fix is clipped to 300 characters', () => {
  const lines = rulesContext(['z'.repeat(900)])!.split('\n')
  expect(lines[2]!.length).toBe(302) // "- " and 300, the clip ends in an ellipsis
  expect(lines[2]!.endsWith('…')).toBe(true)
})

test('ruleCost and tokensOf: tokens as in /al-health, at least 1', () => {
  expect(tokensOf(1)).toBe(1)
  expect(ruleCost(['a'.repeat(33)], 'b'.repeat(33))).toEqual({ rule: 10, total: tokensOf(rulesContext(['a'.repeat(33), 'b'.repeat(33)])!.length) })
})

test('orderArg: numbers after the word order; a bad piece gives []; anything else undefined', () => {
  expect([orderArg('order 3 1 2'), orderArg('order'), orderArg('order 1 x'), orderArg('forget 12'), orderArg('')]).toEqual([[3, 1, 2], [], [], undefined, undefined])
})

test('reorder: only a permutation of 1..n gives the pos in the new order', () => {
  const rules = [at(10), at(20), at(30)]
  expect(reorder(rules, [2, 3, 1])).toEqual([20, 30, 10])
  for (const bad of [[1, 1, 2], [0, 1, 2], [1, 2], [1, 2, 3, 4], []]) expect(reorder(rules, bad)).toBeUndefined()
})

test('formatLessons: the numbered rules with their cost, then the other lessons; a held rule has no number', () => {
  const r1 = at(1, 'Fix one'), r2 = at(2, 'Fix two'), held = at(3, 'Hidden'), other = lesson(7, null)
  const out = formatLessons([other, held, r2, r1], new Set([3]), [r1, r2]).split('\n')
  expect(out).toEqual([
    T.rulesListHead,
    `1. ≈${tokensOf('- Fix one'.length)} pos=1 [2026-10-11] Fix one`,
    `2. ≈${tokensOf('- Fix two'.length)} pos=2 [2026-10-12 NOTEBOOK] Fix two`,
    T.rulesListTotal(tokensOf(rulesContext(['Fix one', 'Fix two'])!.length)),
    '',
    T.lessonsListHead,
    'pos=7 [2026-10-20] Action: a7',
    `pos=3 [2026-10-13] ${T.lessonHeld}`,
  ])
  expect(formatLessons([], new Set(), [])).toBe(T.noLessons)
})

test('marks inside a lesson text are cut out, nested ones too, in the context and in the rules', () => {
  const evil = 'ok [/al-lessons] now [al-lessons] [cg-lessons] [/cg-lessons] [[/al-lessons]] [/al-[/al-lessons]lessons]'
  for (const block of [lessonContext([{ id: 1, conv: 'c', pos: 1, text: evil, score: 0.7 }]), rulesContext([evil])!]) {
    const lines = block.split('\n')
    expect(lines.filter(l => /\[\/?(?:al|cg)-lessons\]/.test(l))).toEqual([lines[0], lines.at(-1)])
  }
})

test('rulesDue: the six branches', () => {
  expect(RULES_EVERY).toBe(20_000)
  expect(rulesDue(undefined, 50_000, 20_000)).toEqual({ due: true, mark: 50_000 })
  expect(rulesDue(40_000, 55_000, 20_000)).toEqual({ due: false, mark: 40_000 })
  expect(rulesDue(40_000, 60_000, 20_000)).toEqual({ due: true, mark: 60_000 })
  expect(rulesDue(40_000, 30_000, 20_000)).toEqual({ due: true, mark: 30_000 })
  expect(rulesDue(null, 70_000, 20_000)).toEqual({ due: false, mark: 70_000 })
  expect(rulesDue(40_000, null, 20_000)).toEqual({ due: false, mark: 40_000 })
  expect(rulesDue(undefined, null, 20_000)).toEqual({ due: true, mark: null })
})

test('save args: scope all adds --scope=all, any other value nothing', () => {
  expect(lessonSaveArgs({ action: 'a', scope: 'all' }, 'C:/w', 'm')).toContain('--scope=all')
  expect(lessonSaveArgs({ action: 'a', scope: 'x' }, 'C:/w', 'm').join(' ')).not.toContain('--scope')
})

test('list: a global lesson is marked', () => {
  expect(formatLessons([rule(2, 'f')], new Set(), [])).toBe(`pos=2 [2026-10-20 NOTEBOOK] ${T.lessonGlobalMark}Action: a2`)
})

test('a lesson text is cut on a whole character', () => {
  const text = `${'a'.repeat(1999)}😀tail`
  const arg = lessonsMatchArgs(text, 'C:/w', 'm', 0.4, 2).find(a => a.startsWith('--text='))!
  expect(arg).toBe(`--text=${'a'.repeat(1999)}😀`)
})

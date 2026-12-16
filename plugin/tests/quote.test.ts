import { expect, test } from 'claude-code/testing'
import { cut, fenced, lengthOf, linesOf, oneLine } from '../hooks/quote'

test('oneLine: every line break a reader may take for one is a " | ", and no control or bidi character is left', () => {
  expect(oneLine('a\nb\r\nc\rd\u2028e\u2029f\u0085g\vh\fi')).toBe('a | b | c | d | e | f | g | h | i')
  expect(oneLine('x\u001b[31my\u0007‮z\tw')).toBe('x[31myz\tw') // the tab stays
  expect(linesOf('one\r\ntwo\u2028three')).toEqual(['one', 'two', 'three'])
})

test('cut: whole code points, never half a surrogate pair, and … only when cut', () => {
  expect(cut('abc', 3)).toBe('abc')
  expect(cut('😀😀😀😀', 3)).toBe('😀😀…')
  expect(lengthOf('😀a')).toBe(2)
})

test('fenced: the fence is longer than any run of backticks inside', () => {
  expect(fenced('ls')).toBe('```\nls\n```')
  expect(fenced('a ```` b ` c')).toBe('`````\na ```` b ` c\n`````')
})

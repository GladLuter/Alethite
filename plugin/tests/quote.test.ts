import { expect, test } from 'claude-code/testing'
import { askBlock, askLine, cut, fenced, lengthOf, linesOf, oneLine } from '../hooks/quote'
import { T } from '../hooks/text'

test('oneLine: every line break a reader may take for one is a " | ", and no control or bidi character is left', () => {
  expect(oneLine('a\nb\r\nc\rd\u2028e\u2029f\u0085g\vh\fi')).toBe('a | b | c | d | e | f | g | h | i')
  expect(oneLine('x\u001b[31my\u0007‮z\tw')).toBe('x[31myz\tw') // the tab stays
  expect(linesOf('one\r\ntwo\u2028three')).toEqual(['one', 'two', 'three'])
})

test('linesOf, oneLine: a character that shows nothing (tags, zero width, BOM, variation selectors) is taken out', () => {
  const tags = Array.from('push', c => String.fromCodePoint(0xe0000 + c.codePointAt(0)!)).join('')
  expect(oneLine(`build${tags}\u200b ok\ufeff\ufe0f\u{e0100}\nnext\u2060`)).toBe('build ok | next')
  expect(linesOf(`a${tags}`)).toEqual(['a'])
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

test('askBlock, askLine: a character that shows nothing (tags, zero width, BOM, direction marks, variation selectors) shows as its code', () => {
  const tags = Array.from('rm -rf', c => String.fromCodePoint(0xe0000 + c.codePointAt(0)!)).join('')
  const text = `ls${tags}`
  expect(askBlock(text)).toBe(`${fenced('ls⟨U+E0072⟩⟨U+E006D⟩⟨U+E0020⟩⟨U+E002D⟩⟨U+E0072⟩⟨U+E0066⟩')}\n${T.askLength(8)}`)
  expect(askLine('a\u200bb\ufeffc\u202ed\u2060e\ufe0f\u{e0100}')).toBe('a⟨U+200B⟩b⟨U+FEFF⟩c⟨U+202E⟩d⟨U+2060⟩e⟨U+FE0F⟩⟨U+E0100⟩')
  expect(askLine('x\u0007y\nz')).toBe('xy ⏎ z') // a control character is still taken out, a break still shows
  expect(askLine('C:/работа/проект')).toBe('C:/работа/проект')
})

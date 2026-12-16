// Text that someone else wrote (the model, a command's output, a synced record), made safe to show: one line in a list, a quoted line for the
// model, a block in the owner's question. Pure: everything that touches `$` lives in register.tsx.

// The C0 and C1 controls but the tab, and the marks that reorder text on screen (direction marks, bidi embeddings, overrides and isolates):
// a planted text must not garble a dialog or turn a command around. The line breaks are split on before this is applied.
// eslint-disable-next-line no-control-regex
const CONTROL = /[\u0000-\u0008\u000a-\u001f\u007f-\u009f‎‏‪-‮⁦-⁩]/g
// Every line break a reader may take for one (Python's splitlines): a quoted line must not go on without its mark after a \r or U+2028.
const BREAKS = /\r\n|[\n\v\f\r\u001c-\u001e\u0085\u2028\u2029]/

export const linesOf = (text: string) => text.split(BREAKS).map(l => l.replace(CONTROL, ''))
export const oneLine = (text: string) => linesOf(text).join(' | ')

// At most `max` code points, never half of a surrogate pair; a cut text ends with …
export const cut = (s: string, max: number) => {
  const all = Array.from(s)
  return all.length <= max ? s : `${all.slice(0, max - 1).join('')}…`
}

export const lengthOf = (s: string) => Array.from(s).length

// A code block whose fence is longer than any run of backticks inside: nothing in the text closes it or reads as markdown (a comment, a link).
export const fenced = (text: string) => {
  const f = '`'.repeat(Math.max(3, ...(text.match(/`+/g) ?? []).map(r => r.length + 1)))
  return `${f}\n${text}\n${f}`
}

// Text that someone else wrote (the model, a command's output, a synced record), made safe to show: one line in a list, a quoted line for the
// model, a block in the owner's question. Pure: everything that touches `$` lives in register.tsx.
import { T } from './text'

// The C0 and C1 controls but the tab, and the marks that reorder text on screen (direction marks, bidi embeddings, overrides and isolates):
// a planted text must not garble a dialog or turn a command around. The line breaks are split on before this is applied.
// eslint-disable-next-line no-control-regex
const CONTROL = /[\u0000-\u0008\u000a-\u001f\u007f-\u009f‎‏‪-‮⁦-⁩]/g
// Every line break a reader may take for one (Python's splitlines): a quoted line must not go on without its mark after a \r or U+2028.
const BREAKS = /\r\n|[\n\v\f\r\u001c-\u001e\u0085\u2028\u2029]/

// Characters that show nothing: the format characters (zero-width spaces and joiners, the BOM, the direction marks, the tags that can spell
// a whole hidden text) and the variation selectors. A model can read what they spell; the owner cannot, so a question shows each as its code.
export const HIDDEN = /[\p{Cf}\u{FE00}-\u{FE0F}\u{E0100}-\u{E01EF}]/gu

// A tag Claude Code injects, or a handoff mark, broken by a space so someone else's text cannot pass for one (transcripts.py `defused`).
const TAGS = /<(?=\/?(?:local-command-|(?:task-notification|system-reminder|command-(?:name|message|args)|bash-(?:input|stdout|stderr))(?![\w-])))/gi
const HANDOFF = /(\[\/?(?:al|cg)-handoff)\]/gi
export const noTags = (text: string) => text.replace(TAGS, '< ').replace(HANDOFF, '$1 ]')

// The lines of a text, each without control characters and without the characters that show nothing: a line goes on as the owner's words
// (a run's name, a status file in the finish message) or into a list, where nobody would see what they spell.
export const linesOf = (text: string) => text.split(BREAKS).map(l => l.replace(HIDDEN, '').replace(CONTROL, ''))
const shownLines = (text: string) => text.split(BREAKS).map(l => l.replace(HIDDEN, c => `⟨U+${c.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0')}⟩`).replace(CONTROL, ''))
export const oneLine = (text: string) => linesOf(text).join(' | ')

// At most `max` code points, never half of a surrogate pair; a cut text ends with …
export const cut = (s: string, max: number) => {
  const all = Array.from(s)
  return all.length <= max ? s : `${all.slice(0, max - 1).join('')}…`
}

// The last `max` code points, never half of a surrogate pair.
export const lastChars = (s: string, max: number) => Array.from(s).slice(-max).join('')

export const lengthOf = (s: string) => Array.from(s).length

// A code block whose fence is longer than any run of backticks inside: nothing in the text closes it or reads as markdown (a comment, a link).
export const fenced = (text: string) => {
  const f = '`'.repeat(Math.max(3, ...(text.match(/`+/g) ?? []).map(r => r.length + 1)))
  return `${f}\n${text}\n${f}`
}

// What the owner reads of the model's text in a question: its lines cleaned, in a code block, with its length (a length above what shows means
// characters were taken out); a character that shows nothing shows as its code. The owner must see all of what is agreed to, so a text over `max` code points is refused by the caller, never cut.
export const askBlock = (text: string) => `${fenced(shownLines(text).join('\n'))}\n${T.askLength(lengthOf(text))}`
// The same for a value that is one line (a name, a folder): its breaks show as ⏎.
export const askLine = (text: string) => shownLines(text).join(' ⏎ ')
// The first of [field, text, max] whose text is over its max, for the refusal.
export const overLong = (fields: readonly (readonly [string, string, number])[]) => fields.find(([, text, max]) => lengthOf(text) > max)

// The "New worker" launch as plain steps. register.tsx hands in closures that call `$`: the loader follows `$` only inside its own file.
import { message as errorText } from './py'
import { T } from './text'

export type Model = 'opus' | 'sonnet'

export type LaunchIO = {
  draft: () => Promise<string>
  handoff: () => Promise<{ text: string; path: string }>
  clear: () => Promise<unknown>
  submit: (text: string) => Promise<{ drop?: string }>
  fill: (text: string) => Promise<void>
  handedOff: () => Promise<void> // the old chat handed off for good: /al-cleanup may remove it once cold
  emptyBox: (draft: string) => Promise<void>
  toast: (text: string) => void
  save: (path: string, text: string) => Promise<unknown>
  keepNote?: (text: string, path: string) => Promise<void> // an agent's note that did not go out: kept where the owner finds it
  currentModel: () => Promise<string>
  switchModel: (model: string) => Promise<boolean> // true: the chat is now on that model
}

// The text a wait was set with, when the launch does not send it: into the empty box, else after the saved handoff (without one, under
// what the box holds). The toast says where.
export const keptBack = async (io: Pick<LaunchIO, 'draft' | 'fill' | 'toast' | 'save'>, kept: string, handoff?: { text: string; path: string }) => {
  try {
    const box = await io.draft()
    if (box.includes(kept)) return
    if (box.trim() && handoff) {
      await io.save(handoff.path, `${handoff.text}\n\n${kept}`)
      return io.toast(T.keptInFile(handoff.path))
    }
    try {
      await io.fill(box.trim() ? `${box}\n\n${kept}` : kept)
    } catch (err) {
      if (!handoff) throw err
      await io.save(handoff.path, `${handoff.text}\n\n${kept}`)
      return io.toast(T.keptInFile(handoff.path))
    }
    io.toast(T.keptInBox)
  } catch (err) {
    io.toast(T.keptLost(errorText(err), kept))
  }
}

// With `message` (a background run ended) the text sent is handoff + message, the box is never read, filled or emptied, and a failure after /clear only names the saved file.
// Until /clear the chat is untouched; after it, a failed step puts handoff + draft back in the box so nothing is lost.
// 'send' submits them as the first message; 'fill' leaves them in the box ('ready') for the owner to pick model and effort in the app and send.
// A model (After reset) is switched after the handoff, before /clear, and holds through /clear; one that did not switch stops the launch with the chat and the draft untouched.
// `kept`: the draft a wait was set with, the agreed text: it is sent at its time, and what the box holds then goes back into the box of the
// new chat; a box that begins with the agreed text (the owner added to it) is sent as it is. A kept text that did not go out is put back.
export const launch = async (io: LaunchIO, mode: 'send' | 'fill', model?: Model, message?: string, kept?: string): Promise<'empty' | 'failed' | 'dropped' | 'sent' | 'ready'> => {
  const box = message === undefined ? await io.draft() : '' // with a message the draft is never read
  const isKept = !!kept?.trim() && !box.trim().startsWith(kept.trim())
  const draft = isKept ? kept! : box
  const aside = isKept && box.trim() ? box : ''
  const rescue = async (saved: { text: string; path: string }) => (isKept ? keptBack(io, kept!, saved) : undefined)
  if (message === undefined && draft.trim() === '') {
    io.toast(T.draftEmpty)
    return 'empty'
  }

  let handoff
  try {
    handoff = await io.handoff()
  } catch (err) {
    io.toast(T.handoffFailed(errorText(err)))
    return 'failed'
  }
  let switched = false
  if (model) {
    let isSwitched = false
    let why = ''
    try {
      isSwitched = (await io.currentModel()).includes(model) || (switched = await io.switchModel(model)) // already on it: no /model
    } catch (err) {
      why = errorText(err) // a throw counts as a model that did not switch
    }
    if (!isSwitched) {
      io.toast(T.modelSwitchFailed(model, why)) // the wait keeps the draft; its last failure puts it back (fireDue)
      return 'failed'
    }
  }
  try {
    await io.clear()
  } catch (err) {
    io.toast(T.clearFailed(errorText(err), handoff.path) + (switched ? T.modelStays(model!) : ''))
    await rescue(handoff)
    return 'failed'
  }

  const text = `${handoff.text}\n\n${message ?? draft}`
  const keep = async () => io.keepNote?.(text, handoff.path).catch(() => {})
  // every failure from here on names the saved file; if even the box refuses the text, the draft is most likely still there
  const back = async (why: string) => {
    if (message !== undefined) return (await keep(), io.toast(T.dropped(why, handoff.path)), false) // no draft to protect
    try {
      const typed = await io.draft().catch(() => '') // read again: what was typed during the handoff stays
      const rest = typed.trim() ? typed : aside
      await io.fill(rest.trim() ? `${handoff.text}\n\n${isKept && !rest.includes(draft) ? `${draft}\n\n` : ''}${rest}` : text)
      return true
    } catch (err) {
      io.toast(T.fillFailed(why, errorText(err), handoff.path))
      return false
    }
  }
  // Only now is the old chat handed off: a handoff that failed before leaves it on disk, even if its saved text is pasted later. A mark that
  // fails only keeps the old chat (the caller notes why).
  const handedOff = () => io.handedOff().catch(() => {})
  if (mode === 'fill') {
    if (!(await back(T.notSent))) return 'failed'
    await handedOff() // /clear went through and the text waits in the box: the old chat is left
    return 'ready' // register.tsx tells the owner what to do next
  }
  let sent
  try {
    sent = await io.submit(text)
  } catch (err) {
    const why = errorText(err)
    if (await back(why)) io.toast(T.submitFailed(why, handoff.path))
    return 'failed'
  }
  // the box of the new chat gets what it held before
  const giveBack = async () => {
    if (!aside) return
    try {
      if (!(await io.draft()).trim()) await io.fill(aside)
      io.toast(T.waitBoxKept)
    } catch (err) {
      io.toast(T.keptLost(errorText(err), aside))
    }
  }
  if (sent.drop !== undefined) {
    if (message !== undefined) await keep()
    io.toast(T.dropped(sent.drop, handoff.path))
    await giveBack()
    await rescue(handoff)
    return 'dropped'
  }

  try {
    if (message === undefined) await io.emptyBox(draft)
  } finally {
    await giveBack()
    await handedOff() // after the box: Python's start must not keep the sent draft in it
  }
  return 'sent'
}

import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { AgentRun, BgChain, BgQueue, BgView, BgWaiting, Review, Savings, Snap } from '../types'
import { cardAlt, cardSvg, columns, CRYSTAL_CELLS, CRYSTAL_SVG, SHIELD, delayTimes, money, newerLimits, desktopWidth, fitRow, lineTokens, termWidth, when } from './band'
import { agentModel, agentQuestion, agentRefusalText, agentResultText, drain, agentRow, agentsArg, agentsStatusText, feed, hasRecommendation, recheckNote, writeQuestion } from './agents'
import type { AgentsStatus } from './agents'
import { CACHE_MS, isRealIndex, isStale, isUnresolved, lifetimeOf, ownerCommands, sameModel, shouldDenyBackground, shouldStop, size, statusText } from './guard'
import { autoMemDir, autoMemTokens, compressionLevel, isMemoryFact } from './memory'
import type { Compression } from './memory'
import { flush, notePath, shareArg, summaryNote, summaryPath } from './notes'
import type { Note } from './notes'
import { encryptArgs, encryptHealth, encryptReply, isTimeout } from './encrypt'
import type { EncryptResult, EncryptStatus } from './encrypt'
import { cleanupArgs, cleanupReply } from './cleanup'
import type { CleanupResult } from './cleanup'
import { indexDirArgs, indexDirRefusal, indexDirReply } from './indexdir'
import type { IndexDirResult } from './indexdir'
import { healthLines, homeNotesOf, indexProblemOf, isPythonScript, message, parseCg, parseJson } from './py'
import type { LastError } from './py'
import { jobArgs, jobHealth } from './job'
import type { JobRun } from './job'
import { CATALOG_CATEGORIES, catalogArg, catalogList, catalogTokens, clip, END, forgetArg, forgetPreview, formatCatalog, formatLessons, formatSuggest, formatWhy, canHideText, gateFor, heldPreview, lessonContext, lessonKey, lessonPreview, lessonSaveArgs, lessonsMatchArgs, lessonsView, oneLine, orderArg, orderedRules, plain, reorder, ruleCost, ruleLine, RULES_CONV, rulesSection, sectionTokens, shownPreview, START, suggestArg, suggestPrompt, formatShare, lessonShareArg } from './lessons'
import type { CatalogEntry, Found, Lesson, ShareResult, SuggestGroup, WhyHit } from './lessons'
import { expandArgs, fitHide, formatHits, formatRows, HIDE_MAX, isPassable, recallArgs, ROW_FORM, rowOf, tickEmbedArgs, turnIndexArgs, turnIndexErrors } from './recall'
import type { Hit, IndexError, Row } from './recall'
import { batchText, bgArg, bgRow, chainDone, chainNote, finishAction, isChain, jobNote, lastLine, queueText, readyAll, readyBatches, rowJob, tailLines, bgQuestion } from './bg'
import { skipArgs, syncArgs, syncFailure, syncReport } from './sync'
import type { SyncResult } from './sync'
import { oldSettingsPath, settingsPath, withFile } from './settings'
import { language, setLanguage, T } from './text'
import { keptBack, launch } from './worker'
import { askBlock, askLine, fenced, HIDDEN, lengthOf, overLong, lastChars } from './quote'
import { chatLabel, fromHost, grantKey, typedByOwner } from './grant'
import type { Grant } from './grant'
import type { LaunchIO, Model } from './worker'

const snap = atom({ plugin: 'alethite', key: 'snap' } as const, null)
const hiddenId = atom({ plugin: 'alethite', key: 'hiddenId' } as const, '')
const isArmed = atom({ plugin: 'alethite', key: 'isArmed' } as const, false)
const afterLevel = atom({ plugin: 'alethite', key: 'afterLevel' } as const, null)
const isBusy = atom({ plugin: 'alethite', key: 'isBusy' } as const, false)
const info = atom({ plugin: 'alethite', key: 'info' } as const, null)
const isDetails = atom({ plugin: 'alethite', key: 'isDetails' } as const, false)
const delayedAt = atom({ plugin: 'alethite', key: 'delayedAt' } as const, null)
// what the band shows of this chat's background runs: a BgView
const bgView = atom({ plugin: 'alethite', key: 'bgView' } as const, null)
// the cheap agent that works now (null: none): the band draws a row for it
const agentRun = atom({ plugin: 'alethite', key: 'agentRun' } as const, null)
// the New worker picker closes and opens next time at its first level
const disarm = ($: EngineInterface) => Promise.all([update($, isArmed, () => false), update($, afterLevel, () => null)])

// A timer of the engine is not awaited: if setting it fails (the mod unloading), that must not end as an unhandled rejection. What
// $.clock.after and every give back is not known here (a promise, a handle or nothing), so anything is taken.
const quietly = (timer: unknown) => void Promise.resolve(timer).catch(() => {})
// Stops a timer by what $.clock.every gave back, when that is a function or has dispose(); anything else (nothing, an id) is left, and the
// caller's own check keeps its ticks empty. A promise is waited for first.
// The well-known dispose symbol is read off Symbol at run time: the mod's types (lib) do not declare Symbol.dispose, and the runtime may lack it.
const DISPOSE = (Symbol as unknown as { dispose?: unknown }).dispose
const stopTimer = (timer: unknown) =>
  void Promise.resolve(timer)
    .then(t => {
      const d = t as { [key: PropertyKey]: unknown } | null | undefined
      if (typeof t === 'function') t()
      else if (typeof d?.dispose === 'function') (d.dispose as () => void).call(d)
      else if (typeof DISPOSE === 'symbol' && typeof d?.[DISPOSE] === 'function') (d[DISPOSE] as () => void).call(d)
    })
    .catch(() => {})

// The helpers below take `$` and so stay in this file: the loader follows `$` only into functions declared here, never across an import.

// The notice of cg.py about where the index is (not in its folder, a merge done) that was shown last: a toast only when it changes or comes back
// after an answer with none, /al-health keeps saying it.
let lastNotice = ''

// The notes of cg.py about the one-time move of the mod folder (home_notes) that were toasted: each one once per load of the mod.
// /al-health tells the notes of its own fresh status answer instead, so a note that is no longer true does not stay on the report.
const toastedNotes: string[] = []

// Why cg.py cannot use the index, kept until an answer comes without it, and what the status line shows besides the warning about it.
let indexProblem = ''
let statusLine = ''

// The one door for the status line: while the index cannot be used, the warning goes with whatever else is shown.
const showStatus = ($: EngineInterface, text: string) => {
  statusLine = text
  $.ui.status(indexProblem ? [text, T.indexProblemStatus].filter(Boolean).join(' · ') : text)
}

const setProblem = ($: EngineInterface, text: string) => {
  if (text === indexProblem) return
  indexProblem = text
  showStatus($, statusLine)
}

const runCg = async ($: EngineInterface, python: string, args: string[], timeoutMs = 120_000, stdin?: string) => {
  // run() rejects only when the child cannot start or times out; cg.py speaks the language of the mod
  if (isPythonScript(python)) throw new Error(T.pythonScript(python))
  const r = await $.process.run([python, `${$.plugin.root}/scripts/cg.py`, '--lang', language(), ...args], { timeoutMs, stdin }).catch((err: unknown) => {
    throw new Error(`${T.pythonMissing(python)} (${message(err)})`)
  })
  if (r.isStdoutTruncated) throw new Error(T.cgTooLong) // the engine cut it at 4 MiB: what is left is no answer, and exit 0 would pass it for one
  const json = parseJson(r.stdout)
  const problem = indexProblemOf(json) // before parseCg throws: an error answer carries it too
  if (problem !== undefined) setProblem($, problem)
  for (const note of homeNotesOf(json)) {
    if (toastedNotes.includes(note)) continue
    toastedNotes.push(note)
    toast($, note)
  }
  const out = parseCg(r, json)
  const notice = typeof out.index_notice === 'string' ? out.index_notice : ''
  if (!notice) lastNotice = ''
  else if (notice !== lastNotice) {
    toast($, notice)
    lastNotice = notice // told once, until an answer comes without it
  }
  return out
}

// The one door for toasts: everything this mod puts in one starts with its name (the texts in text.ts do not). The status line needs no mark: the engine labels it with the plugin name.
const toast = ($: EngineInterface, text: string) => $.ui.toast(T.toast(text))
const TESTER = 'alethite:tester'

// An owner's prompt while the index cannot be used (none otherwise: a healthy chat pays nothing): ask again with a command that needs no index (its
// answer sets or clears the problem), and say it again if it is still there. A failed check leaves the problem as it was and never holds the prompt.
const recheck = async ($: EngineInterface, python: string) => {
  if (!indexProblem) return
  try {
    await runCg($, python, ['last-turn', '--session', await $.session.id()], 8_000)
  } catch {}
  if (indexProblem) toast($, indexProblem)
}

// What /al-health shows as the last error; every path that reports a failure leaves it here.
// It never rejects: `guarded` and the background catches await it, and a bare `void guarded(...)` would leak the rejection.
const noteError = async ($: EngineInterface, where: string, err: unknown) => {
  try {
    await $.store.set('lastError', { at: await $.clock.now(), where, msg: message(err) })
  } catch {} // unloading ($.clock.now refused), or a store that fails
}

let loadedAt = 0 // when the latest start of the mod began: an error older than that is not this start's first cause
// For what fails at a start or because of it: an error noted since then stays, it is the first cause.
const noteFirst = async ($: EngineInterface, where: string, err: unknown) => {
  const last = (await $.store.get('lastError').catch(() => undefined)) as LastError | undefined
  if (!last || last.at < loadedAt) await noteError($, where, err)
}

// An owner-started action failed: tell them now and keep it for /al-health.
const fail = async ($: EngineInterface, where: string, err: unknown) => {
  toast($, T.failed(where, message(err)))
  await noteError($, where, err)
}

// cg.py skips transcripts it cannot read and retries them next time, but the owner must hear of it: on the status line when nobody asked, in a toast when they did.
const indexErrors = async ($: EngineInterface, where: string, errors: IndexError[], isAsked: boolean, isStart = false) => {
  if (errors.length === 0) return
  const text = T.indexErrors(errors.length)
  if (isAsked) toast($, text)
  else showStatus($, text)
  const why = T.indexErrorFirst(errors.length, errors[0]!.path, errors[0]!.error)
  if (isStart) await noteFirst($, where, why)
  else await noteError($, where, why)
}

// An owner-started command failed: the reason in a toast and /al-health, and in the reply too.
const failedCmd = async ($: EngineInterface, name: string, err: unknown) => {
  await fail($, name, err)
  return { text: T.cmdFailed(name, message(err)) } // the toast may be gone before it is read
}

// A memory tool call: its text for the model, or a refusal the model reads as an error, and the owner sees the failure too.
const served = async ($: EngineInterface, where: string, work: () => Promise<string>, failed: (msg: string) => string = T.recallFailed) => {
  try {
    return { result: await work() }
  } catch (err) {
    await fail($, where, err)
    return { deny: failed(message(err)) }
  }
}

// What agents-status said last (the roles, the models, today's OpenRouter requests, the time limit): memory only, asked again after a change and a run.
let agentsInfo: AgentsStatus | undefined
const agentsLoad = async ($: EngineInterface, python: string, timeoutMs = 20_000) => (agentsInfo = (await runCg($, python, ['agents-status', '--cwd', await $.session.root()], timeoutMs)) as AgentsStatus)
// The first agents-status of a session start, running beside the rest of it, and what each chat's first compose made of it: the rule is fixed then,
// so a change of settings does not rewrite the system prompt mid-chat.
let agentsStart: Promise<unknown> | undefined // none until this load's session.start (a /reload-plugins raises it too) or a compose that comes before it asks
const agentsRuleOf = new Map<string, boolean>()
let agentRunSeq = 0 // each cheap_agent call gets a number: the row is the latest one's, and a call touches the row only while it is its own

// The reminder to run /al-agents check again (roadmap 17): a toast at session start, once a calendar day across chats. A toast and not a band row or a
// chat rule: it is for the owner, not the model (a rule would cost tokens in every chat), and it is as rare as the other session-start notices.
const remindRecheck = async ($: EngineInterface) => {
  const today = calendarDay(await $.clock.now())
  const note = recheckNote(agentsInfo, await $.store.get('agentsRecheckShown'), today)
  if (note === undefined) return
  await $.store.set('agentsRecheckShown', today)
  toast($, note)
}

// Does this chat get the cheap-agents rule: decided once, at the chat's first compose, after waiting at most 2 s for the first agents-status; any failure is no rule.
const agentsRuleOn = async ($: EngineInterface, python: string) => {
  try {
    const id = await $.session.id()
    const kept = agentsRuleOf.get(id)
    if (kept !== undefined) return kept
    agentsStart ??= agentsLoad($, python, 8_000).catch(() => undefined) // silent like session.start: the feature may be off
    const isDone = await Promise.race([agentsStart.then(() => true), $.clock.sleep(2_000).then(() => false)])
    const isOn = isDone && (agentsInfo?.roles?.scout === true || agentsInfo?.roles?.coder === true)
    if (isDone) agentsRuleOf.set(id, isOn) // a timeout is not pinned: the next compose asks again
    return isOn
  } catch {
    return false
  }
}

// The settings file that is there now: the new one, else the old one, even if only its folder is there (cg.py moves that folder on its first run, and
// a folder made here first would stand beside it and strand the index there), else the new one, to be written. Asked at every use: the move happens
// under a running chat.
const settingsFileOf = async ($: EngineInterface, home: string) => {
  const old = oldSettingsPath(home)
  const isOld = !(await $.fs.exists(settingsPath(home))) && ((await $.fs.exists(old)) || (await $.fs.exists(old.replace(/[\\/][^\\/]+$/, ''))))
  return isOld ? old : settingsPath(home)
}

// The settings file as it is now over /config's values: a chat not reloaded after an edit holds the old ones, and its `embed` with the old
// model would replace every vector. `why`: the file cannot be read.
const freshSettings = async ($: EngineInterface, home: string | undefined, options: Record<string, unknown>, apply: (o: Record<string, unknown>) => void): Promise<{ file?: string; why?: string }> => {
  if (home === undefined) return {}
  let file = settingsPath(home) // the name for a failure below
  try {
    file = await settingsFileOf($, home) // cg.py may have moved the folder since the start
    if (await $.fs.exists(file)) apply(withFile(options, await $.fs.read(file)).options)
    return { file }
  } catch (err) {
    return { file, why: `${file}: ${message(err)}` }
  }
}

// The memory files loaded in this chat, as the engine counts them.
const memoryFiles = async ($: EngineInterface) => (await $.session.usage({ breakdown: 'summary' })).context.breakdown?.memoryFiles ?? []

const memoryDir = async ($: EngineInterface) => autoMemDir(await memoryFiles($))

// The periodic and background paths: the error goes to the status line (a toast every 30 s would be spam) and is kept for /al-health.
const guarded = async ($: EngineInterface, where: string, work: () => Promise<unknown>, isStart = false) => {
  try {
    await work()
    return true
  } catch (err) {
    showStatus($, T.statusError(message(err)))
    if (isStart) await noteFirst($, where, err)
    else await noteError($, where, err)
    return false
  }
}

// Background runs. The watch below only reads (store, files), so the 30 s tick starts no process; `bgCheck` asks Python whether a run is alive.
const bgWarned = new Set<string>() // runs whose files failed to read: /al-health hears of each once, never a toast per tick

const bgOnce = async ($: EngineInterface, key: string, err: unknown) => {
  if (bgWarned.has(key)) return
  bgWarned.add(key)
  await noteError($, 'bg', err)
}

const bgLast = async ($: EngineInterface, file: string | null | undefined, key: string) => {
  if (!file || !(await $.fs.exists(file))) return '—'
  try {
    return lastLine(await $.fs.read(file))
  } catch (err) {
    if (/4 MiB/.test(message(err))) return T.bgTooBig // the engine reads no file over 4 MiB
    await bgOnce($, key, err)
    return '—'
  }
}

// A chain of 0.12: its queue.json is the truth. Whether its wrapper lives is asked of Python by bgCheck only (every 10 min), so the 30 s tick starts no process;
// until then a dead chain may look alive (and a chain not yet asked is taken as alive).
const chainAlive = new Map<string, boolean>()
let ollamaQuietUntil = 0 // lessons by meaning are not asked for before this
const isAliveOf = (chain: string) => chainAlive.get(chain) ?? true
const readQueue = async ($: EngineInterface, chain: string) => JSON.parse(await $.fs.read(`${chain}/queue.json`)) as BgQueue

// Drops the finish wait of that chat (only a finish writes `text`); with `ids`, only a wait that holds one of them: one delivery per finish.
const dropWait = async ($: EngineInterface, key: string, ids?: number[]) => {
  const wait = `delayed:${key.slice(3)}`
  const w = (await $.store.get(wait)) as { text?: unknown; ids?: number[] } | undefined
  if (typeof w?.text !== 'string' || (ids && !w.ids?.some(i => ids.includes(i)))) return
  await $.store.delete(wait)
  await update($, delayedAt, () => null)
}

// Marks results as told; the record goes when the chain is over and all are told. A wait holding one of them goes too: one delivery per result.
const chainTold = async ($: EngineInterface, key: string, ids: number[]) => {
  const cur = (await $.store.get(key)) as BgChain | undefined
  if (!isChain(cur)) return
  const delivered = [...new Set([...cur.delivered, ...ids])]
  let q: BgQueue | undefined
  try {
    q = await readQueue($, cur.chain)
  } catch {} // unreadable: the record stays
  if (q && chainDone(q, delivered, isAliveOf(cur.chain))) await $.store.delete(key)
  else await $.store.set(key, { ...cur, delivered })
  await dropWait($, key, ids)
}

// Marks results as "show" in the record (kept across restarts, so a cancelled New worker or wait does not come back): they go as the owner's note, not by launch or wait again.
const chainShown = async ($: EngineInterface, key: string, ids: number[]) => {
  const cur = (await $.store.get(key)) as BgChain | undefined // the record as it is now (a read before an await may be stale), never recreated
  if (isChain(cur)) await $.store.set(key, { ...cur, shown: [...new Set([...(cur.shown ?? []), ...ids])] })
}

// `chain#id` of the finished runs on a message under way (the owner's, or a wake waiting for the chat to be free): no other one tells them too
const riding = new Set<string>()
let bgWatching = false // one watch at a time: two at once would each toast the same ended run
let bgAgain = false // a call that came meanwhile: the running watch makes one more pass, its keys and view may be stale

const watchBg = async ($: EngineInterface) => {
  if (bgWatching) {
    bgAgain = true
    return
  }
  bgWatching = true
  try {
    do {
      bgAgain = false
      await watchBgOnce($)
    } while (bgAgain)
  } finally {
    bgWatching = false
  }
}

const watchBgOnce = async ($: EngineInterface) => {
  const [id, now] = [await $.session.id(), await $.clock.now()]
  let view: BgView | null = null
  for (const key of (await $.store.keys()).filter(k => k.startsWith('bg:'))) {
    const rec = (await $.store.get(key)) as BgChain | undefined
    if (!rec) continue
    if (isChain(rec)) {
      try {
        const q = await readQueue($, rec.chain)
        if (key === `bg:${id}`) view = { q, last: await bgLast($, rowJob(q)?.status_file, rec.chain), isAlive: isAliveOf(rec.chain), delivered: rec.delivered }
        else {
          // another chat's chain: each ended job told once, nothing else is done; the mark has its own key, the owner's record is not written here
          const seen = ((await $.store.get(`bgToasted:${rec.chain}`)) as number[] | undefined) ?? []
          const fresh = q.jobs.filter(j => j.ended && !seen.includes(j.id) && !rec.delivered.includes(j.id))
          for (const j of fresh) toast($, jobNote(j, now))
          if (fresh.length) await $.store.set(`bgToasted:${rec.chain}`, [...seen, ...fresh.map(j => j.id)])
        }
      } catch (err) {
        await bgOnce($, rec.chain, err)
      }
      continue
    }
  }
  await update($, bgView, () => view)
}

// The owner's resume (the button and /al-bg resume) never passes --auto: only the 600 s check does.
const resumeChain = async ($: EngineInterface, python: string, chain: string, auto = false) => {
  const r = await runCg($, python, ['bg-resume', `--chain=${chain}`, ...(auto ? ['--auto'] : [])], 40_000)
  if (r.alive || r.resumed) chainAlive.set(chain, true)
  return r
}

// A chain whose wrapper is gone: the running job is lost and the waiting ones go on (once on its own; the second death stops and waits for the owner).
const bgCheckChain = async ($: EngineInterface, python: string, chain: string) => {
  const q = await readQueue($, chain)
  if (q.closed) return
  const { alive } = await runCg($, python, ['bg-alive', `--dir=${chain}`], 20_000)
  chainAlive.set(chain, alive !== false)
  if (alive !== false) return
  const r = await resumeChain($, python, chain, true)
  if (r.resumed) toast($, T.bgResumed(Math.max(0, q.jobs.filter(j => j.state === 'waiting').length - 1))) // the wrapper takes one at once
}

// A chain whose wrapper is gone is resumed or its job lost.
const bgCheck = async ($: EngineInterface, python: string) => {
  for (const key of (await $.store.keys()).filter(k => k.startsWith('bg:'))) {
    const rec = (await $.store.get(key)) as BgChain | undefined // it may be gone since keys() was read
    if (isChain(rec)) await guarded($, 'bg', () => bgCheckChain($, python, rec.chain))
  }
  await watchBg($)
}

// A watched run that ended: only the open chat's record is acted on, one finish at a time (a wake-up that hangs must not go out twice).
// Wake the agent on a warm cache, else the owner's choice; a spent limit waits for the reset (`delayed:<id>` with the text).
// A finish has no timeout on purpose: a submit that answers late would then go out twice. One that has not answered in WAKE_SLOW is told once
// (toast and /al-health line), since later finishes of that chat wait behind it until the engine restarts.
const WAKE_SLOW = 10 * 60_000
let isFinishing = false
const bgFailed = new Set<string>() // runs whose finish failed: one toast and one /al-health line per run, not per tick

const bgFailure = async ($: EngineInterface, name: string, key: string, why: string) => {
  if (bgFailed.has(key)) return
  bgFailed.add(key)
  toast($, T.bgFinishFailed(name, why))
  await noteError($, 'bg', why)
}

// The lines of a status file (batchText keeps the last 5); a file that cannot be read gives none, the text goes without the tail.
const tailOf = async ($: EngineInterface, file?: string | null) => {
  try {
    return file ? tailLines(await $.fs.read(file)) : []
  } catch {
    return []
  }
}
// The wake-up of the agent with a finish text: `told` marks it passed on once the engine took it, else the failure is said (and the next tick tries again).
const wake = async ($: EngineInterface, text: string, told: () => Promise<unknown>, name: string, tag: string) => {
  let why: string
  let answered = false
  // its own mark: a drop or an error that comes after it is still told
  quietly($.clock.after(WAKE_SLOW, () => void (answered || bgFailure($, name, `${tag}#slow`, T.bgWakeSlow).catch(() => {}))))
  try {
    const r = await $.prompt.submit({ text, asUser: true })
    if (r.drop === undefined) await told()
    why = r.drop ?? ''
  } catch (err) {
    why = message(err)
  } finally {
    answered = true
  }
  if (why) await bgFailure($, name, tag, why)
}
// What of a chain is ready goes out: results marked "now" one by one, then the results of the whole queue in one message once it is over. One delivery per call.
const finishChain = async ($: EngineInterface, python: string, compression: string, key: string, rec: BgChain) => {
  let q: BgQueue
  try {
    q = await readQueue($, rec.chain)
  } catch {
    return // the watch reports it
  }
  if (chainDone(q, rec.delivered, isAliveOf(rec.chain))) return await chainTold($, key, []) // over and all told: the record goes
  const ready = readyBatches(q, rec.delivered, isAliveOf(rec.chain))
  const id = key.slice(3)
  const [now, turn, s, model] = await Promise.all([$.clock.now(), $.store.get(`turn:${id}`), read($, snap), $.session.model()])
  for (const jobs of [...ready.now.map(j => [j]), ready.end]) {
    if (!jobs.length) continue
    const ids = jobs.map(j => j.id)
    const tag = `${rec.chain}#${ids.join(',')}`
    const rides = ids.map(i => `${rec.chain}#${i}`)
    if (rides.some(r => riding.has(r))) continue
    const ifCold = jobs.some(j => j.if_cold === 'new_worker' && !rec.shown?.includes(j.id)) ? 'new_worker' : 'show'
    const prev = turn as { at: number | null; model?: string; ttl?: number } | undefined
    const action = finishAction({ ifCold, at: cachedAt(latestOf(id, prev), model), ttl: ttlOf.get(id) ?? prev?.ttl, now, limits: s?.limits ?? [], isWorking })
    if (action === 'wait') return
    if (action === 'show') continue // the band row says it, the owner's next message carries the note
    // a New worker now would leave the wait that is set behind, under the old chat's id: shown instead, the worker of the wait carries it
    if (action === 'newWorker' && (await waitOf($, id)).at !== null) continue
    const tails = await Promise.all(jobs.map(j => tailOf($, j.status_file)))
    const text = batchText(jobs, tails, now)
    const name = jobs.map(j => j.name).join(', ')
    if (action === 'wake') {
      rides.forEach(r => riding.add(r))
      try {
        await wake($, text, () => chainTold($, key, ids), name, tag) // not marked told on a failure: the next tick tries again
      } finally {
        rides.forEach(r => riding.delete(r))
      }
    } else if (action === 'newWorker') {
      const r = await startWorker($, python, 'send', compression, undefined, text, ids) // startWorker marks them told and moves the record
      const cur = (await $.store.get(key)) as BgChain | undefined
      if (r !== false && isChain(cur) && !ids.every(i => cur.delivered.includes(i))) {
        await chainShown($, key, ids)
        await bgFailure($, name, tag, T.bgNotLaunched)
      }
    } else {
      await chainShown($, key, ids) // the wait holds the text; a wait the owner set is never overwritten (the show note covers it)
      if ((await $.store.get(`delayed:${id}`)) === undefined) {
        await $.store.set(`delayed:${id}`, { at: action.afterReset, text, ids })
        await update($, delayedAt, () => action.afterReset)
      }
    }
    break
  }
  await watchBg($)
}

const finishOwn = async ($: EngineInterface, python: string, compression: string) => {
  if (isFinishing) return
  isFinishing = true
  try {
    const id = await $.session.id()
    const key = `bg:${id}`
    if (await read($, isBusy)) return // a launch in flight: a wake now would be cut by its /clear
    const rec = (await $.store.get(key)) as BgChain | undefined
    if (isChain(rec)) await finishChain($, python, compression, key, rec)
  } finally {
    isFinishing = false
  }
}

// One sync with the other computers through the shared folder, for the current project's short memory too (none known, none synced).
// cg.py stops itself after 60 s and leaves the rest for the next run.
const runSync = async ($: EngineInterface, python: string, syncDir: string, model: string, shareCipher: string, skip: string[] = []) => {
  const [dir, root] = await Promise.all([memoryDir($), $.session.root()])
  return (await runCg($, python, syncArgs(syncDir, model, dir, root, skip, shareCipher), 120_000)) as unknown as SyncResult
}

// Three seconds into a session: bring the index up to date, give the records without vectors up to 2 minutes of the embedding model
// (the rest waits for the next start), then push our new records and take in the other computers'.
// With the settings file unread (`isUnread`) no vectors: the model of /config would replace all of them.
// Returns the steps that failed, if any did. The index run carries --follow-job (as /al-health's status does): cg.py points the background job at this copy of itself.
const catchUp = async ($: EngineInterface, python: string, model: string, syncDir: string, shareCipher: string, isUnread: boolean) => {
  const isIndexed = await guarded($, 'index', async () => indexErrors($, 'index', (await runCg($, python, ['--follow-job', 'index'], 600_000)).errors as IndexError[], false, true), true)
  if (!isIndexed) return 'index' // the same database would fail the same way, and the first cause must stay in /al-health
  const isEmbedded = isUnread || await guarded($, 'embed', async () => {
    const [first] = (await runCg($, python, ['embed', '--model', model, '--max-seconds', '120'], 180_000)).errors as { error: string }[]
    if (first) throw new Error(first.error)
  }, true)
  // records without vectors go out all the same, and their vectors with a later batch
  const isSynced =
    syncDir === '' ||
    (await guarded($, 'sync', async () => {
      const failure = syncFailure(await runSync($, python, syncDir, model, shareCipher))
      if (failure) throw new Error(failure)
    }, true))
  const failed = [...(isEmbedded ? [] : ['embed']), ...(isSynced ? [] : ['sync'])]
  return failed.length ? failed.join(', ') : null
}

// Memory facts of other computers wait in the sync folder for the owner's Yes when askSyncedFacts is on (cg.py `lessons` lists them, `facts-decide` answers).
type HeldFact = { id: string; project: string; peer: string; name: string; line: string; sealed?: boolean } // sealed: always true now, an unencrypted folder is not read
let heldFacts: { python: string; items: HeldFact[] } = { python: '', items: [] }
const factsAsked = new Set<string>() // as rulesAsked
// The lessons of this chat's project (stage 4).
let listRoot: string | undefined // the project of the list in use: `/cd` moves the root with no session.start
let listReadAt = 0 // when the read whose list is in use began (epoch ms): a failed read must not mark the list fresh
const lessonsOf = async ($: EngineInterface, python: string) => {
  const at = await $.clock.now() // before the read: a change during it is read again next time
  const root = await $.session.root()
  const r = await runCg($, python, ['lessons', '--cwd', root])
  listRoot = root
  const list = (r.lessons as Lesson[] | undefined) ?? []
  heldFacts = { python, items: (r.facts as HeldFact[] | undefined) ?? [] }
  listReadAt = at // the last list to arrive is the one in use, even if its read began earlier
  return list
}

// The same, quietly, for the paths nobody asked on: a failure keeps the list there was, and must not push the first cause of a failed
// start out of /al-health (the database that failed the index fails this too); /al-lessons tells it when asked.
const lessonsOr = async ($: EngineInterface, python: string, kept: Lesson[]) => {
  try {
    return await lessonsOf($, python)
  } catch {
    return kept
  }
}

// A rule for all projects from the other computer (brought by the sync, maybe while no chat was open) that this computer has not accepted yet is
// asked about: it becomes a standing order in every chat here and must not arrive silently. This computer's own rules are always in force.
// The answer is true (accepted), false (declined), or missing (not answered: asked again at the next chat start, used in no chat meanwhile).
// A rule of the other computer is kept under `rulesSeen:<pos>`; anything read from an open share under `rulesSeen:<conv>:<hash>`: a writer of the share picks a pos (and can copy
// an accepted one), but never the text of an item the owner answered, and the same text is never asked again. See `answerKey`.
// One store key per item (so two chats never overwrite each other). A new store asks as any run does: the rules there before it may have been declined.
// The old single array `rulesSeen` is carried over into keys on its first read.
let rulesChain: Promise<void> = Promise.resolve() // one run at a time in this process: two at once would each take the other's half-written keys for news
let askChain: Promise<void> = Promise.resolve() // the dialogs one by one, outside rulesChain: an open dialog must not hold a save or a command
const rulesAsked = new Set<string>() // asked in this chat start (cleared at session.start): a closed dialog is not reopened by the next timer tick
const noteRules = ($: EngineInterface, list: Lesson[]) => (rulesChain = rulesChain.then(() => noteRulesNow($, list)))
const noteRulesNow = async ($: EngineInterface, list: Lesson[]) => {
  try {
    const old = (await $.store.get('rulesSeen')) as number[] | undefined
    const keys = new Set((await $.store.keys()).filter(k => k.startsWith('rulesSeen:')))
    const key = (pos: number) => `rulesSeen:${pos}`
    const fresh = list.filter(l => needsYes(l) && !keys.has(answerKey(l)) && (l.open || !old?.includes(l.pos))) // an old answer by pos is no answer for an item of an open share
    const held = fresh.filter(l => l.open)
    for (const pos of old ?? []) if (!keys.has(key(pos))) await $.store.set(key(pos), true)
    if (old !== undefined) await $.store.delete('rulesSeen') // after the keys are written: a cut run carries over again
    const synced = fresh.filter(l => !l.open && !rulesAsked.has(answerKey(l))).slice(0, HELD_MAX)
    for (const l of synced) rulesAsked.add(answerKey(l))
    if (synced.length === 1) askChain = askChain.then(() => askRule($, synced[0]!, list))
    else if (synced.length) askChain = askChain.then(() => askHeld($, synced, [], list, heldFacts.python)) // one dialog, not one per rule
    const lessons = held.filter(l => !rulesAsked.has(answerKey(l))).slice(0, HELD_MAX) // the rest next time: one dialog and one command line stay small
    const facts = heldFacts.items.filter(f => !factsAsked.has(f.id)).slice(0, HELD_MAX - lessons.length)
    if (lessons.length || facts.length) {
      for (const l of lessons) rulesAsked.add(answerKey(l))
      for (const f of facts) factsAsked.add(f.id)
      askChain = askChain.then(() => askHeld($, lessons, facts, list, heldFacts.python))
    }
  } catch {} // the list matters more than the notice
}
// `rulesRev` (store, shared by the windows): when a rule last changed. A new chat reads the list again only when that is newer than this process's last read of it:
// prompt.compose may run for a subagent too, so no read on every compose.
// shortcut: a forget that arrives by sync sets no rulesRev, so a window keeps the rule up to the 10-minute timer; upgrade if that is too long.
const rulesChanged = ($: EngineInterface) => $.clock.now().then(now => $.store.set('rulesRev', now)).catch(() => {})
const askRule = async ($: EngineInterface, l: Lesson, list: Lesson[]) => {
  try {
    const key = answerKey(l)
    if ((await $.store.get(key)) !== undefined) return // another chat answered already
    const fix = l.fix ?? l.text
    const cost = ruleCost(await rulesOf($, list), fix) // the asked rule is not accepted yet: not among them
    const answer = await $.ui.ask(T.ruleSyncAsk(ruleLine(fix), cost, fenced(shownPreview(l.text))), [T.ruleSyncYes, T.ruleAskNo]).catch(() => undefined) // the whole lesson: the model reads more than the fix
    if ((answer === T.ruleSyncYes || answer === T.ruleAskNo) && (await $.store.get(key)) === undefined) (await $.store.set(key, answer === T.ruleSyncYes), answer === T.ruleSyncYes && (await rulesChanged($)))
  } catch {}
}
// The one question for what is held back until Yes: rules and lessons of the project an older version read from an open (unencrypted) share, and memory facts (askSyncedFacts). `rulesSeen` is the same record as for a rule.
const askHeld = async ($: EngineInterface, items: Lesson[], facts: HeldFact[], list: Lesson[], python: string) => {
  try {
    const todo: Lesson[] = []
    for (const l of items) if ((await $.store.get(answerKey(l))) === undefined) todo.push(l) // another chat answered already
    if (!todo.length && !facts.length) return
    const accepted = await rulesOf($, list)
    const rules = todo.filter(l => l.global && l.fix !== null)
    const lines = [
      ...todo.map(l => T.heldLine(l.global ? 'rule' : 'lesson', l.from, heldPreview(l), l.global && l.fix !== null ? ruleCost(accepted, l.fix).rule : undefined)), // a rule too by its whole lesson, which the model reads
      ...facts.map(f => T.heldLine('fact', f.peer, forgetPreview([f.line]))), // one line each, no control characters, 300 characters: a planted text must not fill or garble the dialog
    ]
    const total = rules.length ? sectionTokens([...new Set([...accepted, ...rules.map(l => l.fix!)].map(ruleLine))]) : null
    const answer = await $.ui.ask(T.heldAsk(lines.join('\n'), total, todo.some(l => l.open) || facts.some(f => f.sealed !== true), todo.length > 0) + (facts.length ? `\n\n${T.heldFactsNote}` : ''), [T.heldYes, T.ruleAskNo]).catch(() => undefined)
    if (answer !== T.heldYes && answer !== T.ruleAskNo) return
    const yes = answer === T.heldYes
    for (const l of todo) if ((await $.store.get(answerKey(l))) === undefined) await $.store.set(answerKey(l), yes)
    if (yes && rules.length) await rulesChanged($) // before the facts: their failure must not keep the rules from the other windows
    if (facts.length) await runCg($, python, ['facts-decide', yes ? 'yes' : 'no', ...facts.map(f => f.id)]).catch(err => fail($, 'facts', err))
  } catch {}
}
// What `foreign`, `needsYes` and `usable` judge: a lesson of the list, or one a search found (which has no `global`)
type Judged = { pos: number; conv: string; hash: string; global?: boolean; from?: string | null; open?: boolean }
const HELD_MAX = 30 // items in one consent dialog
// A rule from the other computer (`from` is its name; null is this computer's own, always in force)
const foreign = (l: Judged) => l.global === true && l.from !== null
// What needs the owner's Yes here: such a rule, and anything read from an open generation of the share (another computer's, or our own history read back), key or none.
const needsYes = (l: Judged) => foreign(l) || l.open === true
// Where the answer for such an item is kept: an item of an open share by its text (conv and hash), a rule of the other computer by its pos
const answerKey = (l: Judged) => (l.open ? `rulesSeen:${l.conv}:${l.hash}` : `rulesSeen:${l.pos}`)
// What reaches a chat: the lessons of the project, this computer's own rules and the other computer's rules the owner said Yes to here. A store that fails keeps the foreign ones out.
// `onFail` hears of a read that failed (the rule stays out then): a caller that fixes the result must not fix a partial one.
const usable = async <L extends Judged>($: EngineInterface, list: readonly L[], onFail?: () => void): Promise<L[]> => {
  const ok = new Set<L>()
  for (const l of list) if (needsYes(l) && (await $.store.get(answerKey(l)).catch(() => (onFail?.(), undefined))) === true) ok.add(l)
  return list.filter(l => !needsYes(l) || ok.has(l))
}
// The lessons held back from a chat (a rule of the other computer, declined or not answered yet), by lessonKey: what a search or a list must not show.
// `ok`: the usable ones, when the caller has them from the same pass.
const heldLessons = async ($: EngineInterface, list: readonly Lesson[], ok?: readonly Lesson[]) => {
  const usableNow = new Set(ok ?? (await usable($, list)))
  return list.filter(l => !usableNow.has(l))
}
// Whether `i` is one of the held lessons: a rule of the other computer by its key, a lesson of an open share by its record (an open item
// with that text), so that a copy of ours at the same conv:pos is judged as itself.
const isHeldItem = (held: readonly Lesson[], key: string, i: { open?: boolean; hash?: string }) =>
  held.some(l => lessonKey(l) === key && (l.open !== true || (i.open === true && String(i.hash) === l.hash)))
// The first read of the lesson list, one per process; a failed one is kept for 60 s (composes in that minute fail at once, no Python on every prompt), then dropped so that a later compose reads again.
let firstRead: Promise<Lesson[]> | undefined
const readFirst = ($: EngineInterface, python: string) => {
  if (firstRead) return firstRead
  const p: Promise<Lesson[]> = (firstRead = lessonsOf($, python).catch(err => {
    quietly(
      $.clock.after(60_000, () => {
        if (firstRead === p) firstRead = undefined // not a newer read of a later session.start
      }),
    )
    throw err
  }))
  return p
}
// `p`, or a rejection after `ms` (the promise itself goes on)
const within = <T,>($: EngineInterface, p: Promise<T>, ms: number) => new Promise<T>((ok, no) => (quietly($.clock.after(ms, () => no(new Error('timeout')))), void p.then(ok, no)))
// The rules for all projects in the owner's order; a store that fails or holds junk gives the default order, the rules stay.
const orderOf = async ($: EngineInterface, onFail?: () => void) => {
  const saved = await $.store.get('rulesOrder').catch(() => (onFail?.(), undefined))
  return Array.isArray(saved) && saved.every(n => typeof n === 'number') ? (saved as number[]) : []
}
const rulesOf = async ($: EngineInterface, list: readonly Lesson[], onFail?: () => void) => orderedRules(await usable($, list, onFail), await orderOf($, onFail)).map(l => l.fix!)
// What a dialog gave back: `yes` is the labels that mean it, any other text is what the owner typed under Other.
const saidOf = (answer: string | undefined, yes: string[]): Said => (answer === undefined || !answer.trim() ? 'none' : yes.includes(answer) ? 'yes' : answer === T.ruleAskNo ? 'no' : { words: answer })
// The owner's yes to a new rule for all projects: its line in every request and its price, and `lesson`, the whole text the model reads of it.
const ruleYes = async ($: EngineInterface, list: readonly Lesson[], fix: string, lesson: string) =>
  saidOf(await $.ui.ask(T.ruleAsk(ruleLine(fix), ruleCost(await rulesOf($, list), fix), lesson), [T.ruleAskYes, T.ruleAskNo]).catch(() => undefined), [T.ruleAskYes])

// The owner typed the command, or said Yes to this very text, and the index has it already: a rule of the other computer held here (declined, or not
// answered) is accepted now, else it would stay held for good. By the whole text: nothing else at that pos is accepted unseen. True when it was held.
const acceptHeld = async ($: EngineInterface, list: readonly Lesson[], text: string) => {
  const same = list.filter(l => l.text === text) // a lesson of the project too
  if (!same.length || (await usable($, same)).length) return false // not listed, or in force already
  for (const l of same) await $.store.set(answerKey(l), true)
  await rulesChanged($)
  return true
}

// The owner's command only (no tool for the model: a page or a file must not make the model erase memory): the record is shown before it goes.
const forgetFrom = async ($: EngineInterface, python: string, args: string[]) => {
  const [conv, pos, more] = args
  if (!conv || !/^\d+$/.test(pos ?? '') || more !== undefined) return T.cgForgetUsage
  const at = [`--conv=${conv}`, `--pos=${pos}`]
  const r = await runCg($, python, ['forget', ...at, '--dry-run'])
  if (!(r.texts as string[]).length) return T.cgForgetNone
  const yes = await $.ui.ask(T.cgForgetAsk(forgetPreview(r.texts as string[]), r.copies as number, Number(r.handoffs ?? 0)), [T.cgForgetYes, T.ruleAskNo]).catch(() => undefined)
  if (yes !== T.cgForgetYes) return T.cgForgotten(0)
  const done = await runCg($, python, ['forget', ...at])
  return T.cgForgotten(done.forgotten as number) + (done.note ? ` ${done.note}` : '')
}

// The same, with the question about new rules.
const reloadLessons = async ($: EngineInterface, python: string, kept: Lesson[]) => {
  const list = await lessonsOr($, python, kept)
  await noteRules($, list)
  return list
}

// What a search may show of the lessons: a held rule never, a rule the list does not know yet (saved or synced since its last read) only after a re-read shows it is not held (closed on doubt).
const shownLessons = async <I extends { kind: string; open?: boolean; hash?: string }>($: EngineInterface, python: string, kept: Lesson[], items: I[], keyOf: (i: I) => { conv: string; pos: number }) => {
  // known: a list entry of that record (key, text, open or not; an item without a hash, by its key), so that another record at the key of a
  // listed one (a rule synced since, a planted row) is read in and judged, and closed on doubt
  const isKnown = (l: Lesson, i: I) =>
    lessonKey(l) === lessonKey(keyOf(i)) && (i.hash === undefined || (l.hash === String(i.hash) && (l.open === true) === (i.open === true)))
  const isNew = (list: Lesson[], i: I) => i.kind === 'lesson' && keyOf(i).conv === RULES_CONV && !list.some(l => isKnown(l, i))
  const list = items.some(i => isNew(kept, i)) ? await reloadLessons($, python, kept) : kept
  const held = await heldLessons($, list)
  const shown: I[] = []
  for (const i of items) {
    // a lesson read from an open share shows only after Yes, in the list or not (another project's, or one that came after the last read)
    const isOpen = i.kind === 'lesson' && i.open === true && (await usable($, [{ ...keyOf(i), hash: String(i.hash), open: true }])).length === 0
    if (i.kind !== 'lesson' || !(isHeldItem(held, lessonKey(keyOf(i)), i) || isNew(list, i) || isOpen)) shown.push(i)
  }
  return { list, shown }
}

// How often the lessons came back, on this computer, for /al-health: what they cost and whether they stop anything.
// One key per chat (`lessonCounts:<id>`): two chats counting at once never overwrite each other. `lessonCounts` is the total of the chats pruneTurns folded in.
type Counts = Record<string, number>
const countLessons = async ($: EngineInterface, key: 'shown' | 'chars' | 'stopped', n: number) => {
  const at = `lessonCounts:${await $.session.id()}`
  const all = ((await $.store.get(at)) as Counts | undefined) ?? {}
  await $.store.set(at, { ...all, [key]: (all[key] ?? 0) + n })
}
const sumCounts = async ($: EngineInterface) => {
  const total: Counts = {}
  for (const k of (await $.store.keys()).filter(k => k === 'lessonCounts' || k.startsWith('lessonCounts:')))
    for (const [f, n] of Object.entries(((await $.store.get(k)) as Counts | undefined) ?? {})) total[f] = (total[f] ?? 0) + n
  return total
}

// The turn size is kept for the last 200 chats; the oldest by `at` go first, their counters are folded into the total.
// One prune at a time in this process, so two chat starts here never fold one chat twice.
// shortcut: two windows (two processes) pruning at the same moment still may; /al-health figures only, move the fold into the background job if it matters
const KEEP_TURNS = 200
let pruneChain: Promise<void> = Promise.resolve()
const pruneTurns = ($: EngineInterface) => {
  const run = pruneChain.then(() => pruneTurnsNow($))
  pruneChain = run.catch(() => {}) // a failure is the caller's to report, the next prune still runs
  return run
}
const pruneTurnsNow = async ($: EngineInterface) => {
  const keys = (await $.store.keys()).filter(k => k.startsWith('turn:'))
  if (keys.length <= KEEP_TURNS) return
  const ageOf = (r?: { at: number | null; made?: number }) => r?.at ?? r?.made ?? 0 // a chat in its first turn has no `at` yet
  const ats = await Promise.all(keys.map(async k => [k, ageOf((await $.store.get(k)) as Parameters<typeof ageOf>[0])] as const))
  for (const [k] of ats.sort((a, b) => a[1] - b[1]).slice(0, keys.length - KEEP_TURNS)) {
    await $.store.delete(k)
    await $.store.delete(`rulesShown:${k.slice('turn:'.length)}`) // the pinned rules text of that chat
    await $.store.delete(`allowRun:${k.slice('turn:'.length)}`) // what the owner allowed for that chat
    await $.store.delete(`delayed:${k.slice('turn:'.length)}`) // a wait of a chat that was never opened again
    await $.store.delete(`lessonsShown:${k.slice('turn:'.length)}`)
    await $.store.delete(`lessonsStopped:${k.slice('turn:'.length)}`)
    const own = `lessonCounts:${k.slice('turn:'.length)}`
    const mine = (await $.store.get(own)) as Counts | undefined
    if (mine === undefined) continue
    const total = ((await $.store.get('lessonCounts')) as Counts | undefined) ?? {}
    for (const [f, n] of Object.entries(mine)) total[f] = (total[f] ?? 0) + n
    await $.store.set('lessonCounts', total)
    await $.store.delete(own)
  }
}

// chats whose size was already asked of cg.py in this load, so a failure is not retried on every tick
const asked = new Set<string>()

// The start of the latest request of the main chat's turn: the cache lifetime counts from it, not from the turn's end (a few seconds on).
let stepAt: { id: string; turn: string; at: number; model: string } | undefined
// By chat: the cache lifetime the latest main-chat request wrote; kept in `turn:<id>` for a reload.
const ttlOf = new Map<string, number>()

// When the cache `model` can read was last written; 0 (cold) when the last request was another model's. A record of 0.14 has no model.
const cachedAt = (last: { at: number | null; model?: string } | undefined, model: string) =>
  last?.at != null && last.model && !sameModel(last.model, model) ? 0 : (last?.at ?? null)

// The latest request of the chat known: the turn's end wrote one, and a turn stopped later leaves its requests in `stepAt` only.
const latestOf = (id: string, rec: { at: number | null; model?: string } | undefined) =>
  stepAt?.id === id && stepAt.at > (rec?.at ?? 0) ? stepAt : { at: rec?.at ?? null, model: rec?.model }

// Measures the session once; the status line and the band both draw from the result.
const refresh = async ($: EngineInterface, python: string) => {
  const [id, model, usage, now] = await Promise.all([$.session.id(), $.session.model(), $.session.usage(), $.clock.now()])
  let rec = (await $.store.get(`turn:${id}`)) as { at: number | null; tokens: number | null; ttl?: number; made?: number; model?: string } | undefined
  if (rec === undefined && !asked.has(id)) {
    asked.add(id)
    try {
      const last = await runCg($, python, ['last-turn', '--session', id], 30_000)
      rec = { at: Date.parse(last.at as string) || null, tokens: last.tokens as number | null, ttl: last.ttl as number | undefined, ...(last.model ? { model: last.model as string } : {}), ...(Date.parse(last.at as string) ? {} : { made: now }) } // `made`: what pruneTurns goes by while there is no `at`
      await $.store.set(`turn:${id}`, rec)
    } catch (err) {
      toast($, T.failed('last-turn', message(err)))
      await noteFirst($, 'last-turn', err)
    }
  }
  // the engine reports the windows of this chat's last reply only: a new chat has none until its first reply, and an idle chat's reading may be hours old, so keep the newer window of this chat's and the stored one
  // the latest request, the turn's own while it is still running: its time is when the engine read the limits, and it refreshed the cache of its model
  const last = latestOf(id, rec)
  let limits: Snap['limits'] = usage.rateLimits.map(({ kind, percentUsed, resetsAt }) => ({ kind, percentUsed, resetsAt, ...(last.at ? { at: last.at } : {}) }))
  try {
    const kept = ((await $.store.get('limits')) as typeof limits | undefined) ?? []
    const merged = newerLimits(kept, limits)
    if (JSON.stringify(merged) !== JSON.stringify(kept)) await $.store.set('limits', merged)
    limits = merged.filter(l => !(Date.parse(l.resetsAt ?? '') <= now))
  } catch {} // the reading matters more than its memory
  const fresh: Snap = {
    id,
    model,
    now,
    // a resumed chat has no live token count until its first reply, so fall back to the last one stored
    tokens: usage.context.tokens ?? rec?.tokens ?? null,
    at: cachedAt(last, model),
    ttl: ttlOf.get(id) ?? rec?.ttl,
    cost: usage.cost?.usd ?? null,
    limits,
  }
  showStatus($, statusText(fresh.tokens, fresh.at, now, fresh.ttl))
  await update($, snap, () => fresh)
}

// The owner's calendar day (local time) as YYYY-MM-DD.
const calendarDay = (now: number) => new Date(now - new Date(now).getTimezoneOffset() * 60_000).toISOString().slice(0, 10)

// A call to the Obsidian server; a throw and an answer with isError are both a failure, with the server's words when it gave any.
const obsidian = async ($: EngineInterface, tool: string, args: Record<string, unknown>) => {
  const r = await $.mcp.call('obsidian', tool, args)
  const text = r.content.map(c => c.text ?? '').join('')
  if (r.isError) {
    let why = text || tool // the server's JSON { error, errorCode } when it is one, else the raw text
    try {
      const { error, errorCode } = JSON.parse(text)
      if (error) why = `${error}${errorCode ? ` (${errorCode})` : ''}`
    } catch {}
    throw new Error(why)
  }
  return text
}

// The summary note: the frontmatter of every .md note directly in the folder, as one table (not the summary itself).
// A note dated before the last two days is final: its row is kept in the store (`summaryRow:<path>`) and not read again. Newer ones are read each time.
// At most 8 calls to Obsidian at once.
const rebuildSummary = async ($: EngineInterface, today: string) => {
  const [folder, summary] = [T.statsFolder, summaryPath()]
  // shortcut: list_vault_files gives at most 1000 notes (~1.4 years on two PCs), move old notes into a year subfolder when it bites
  const { files, truncated } = JSON.parse(await obsidian($, 'list_vault_files', { directory: folder, limit: 1000 })) as { files: string[]; truncated: boolean }
  if (truncated === true) throw new Error(T.summaryTruncated)
  const notes = files.filter(p => p.endsWith('.md') && p !== summary && p.startsWith(`${folder}/`) && !p.includes('/', folder.length + 1))
  const final = new Date(Date.parse(today) - 2 * 86_400_000).toISOString().slice(0, 10)
  const fronts: Record<string, unknown>[] = []
  let cursor = 0
  const worker = async () => {
    while (cursor < notes.length) {
      const [i, path] = [cursor, notes[cursor++]!]
      const day = path.slice(folder.length + 1, folder.length + 11)
      const isFinal = /^\d{4}-\d\d-\d\d$/.test(day) && day < final
      const kept = isFinal ? ((await $.store.get(`summaryRow:${path}`)) as Record<string, unknown> | undefined) : undefined
      const front = kept ?? ((JSON.parse(await obsidian($, 'get_note_properties', { path })).frontmatter ?? {}) as Record<string, unknown>)
      fronts[i] = front
      // a note with no frontmatter yet (half synced) is read again next time; a full store must not cost the summary
      if (isFinal && kept === undefined && Object.keys(front).length > 0) await $.store.set(`summaryRow:${path}`, front).catch(() => {})
    }
  }
  await Promise.all(Array.from({ length: Math.min(8, notes.length) }, worker))
  await obsidian($, 'create_vault_file', { path: summary, content: summaryNote(fronts) })
  // the rows of notes no longer in the folder (moved into a year subfolder) go: the store has a hard size cap
  const listed = new Set(notes.map(p => `summaryRow:${p}`))
  for (const k of await $.store.keys().catch(() => [] as string[])) if (k.startsWith('summaryRow:') && !listed.has(k)) await $.store.delete(k).catch(() => {})
}

// One /al-stats run: measure, queue the note, send the queue, rebuild the summary. Returns what the owner reads.
const runStats = async ($: EngineInterface, python: string, days: number, compression: string) => {
  const [now, host, usage, files] = await Promise.all([$.clock.now(), $.env.get('COMPUTERNAME'), $.session.usage(), memoryFiles($)])
  if (!host) throw new Error(T.noHost)
  const today = calendarDay(now)
  // the start of the owner's day, as a full UTC time: today and the days before it, `days` in all
  const start = new Date(now)
  start.setHours(0, 0, 0, 0)
  start.setDate(start.getDate() - (days - 1))
  const since = start.toISOString().slice(0, 19)
  // the band's reading, the newest of all chats: this chat's own is that of its last reply, and a new chat has none
  await refresh($, python).catch(() => {})
  const limits = ((await read($, snap))?.limits ?? usage.rateLimits).map(({ kind, percentUsed }) => ({ kind, percentUsed }))
  const args = ['stats', '--since', since, '--host', host, '--today', today, '--limits', JSON.stringify(limits), '--rule-chars', String(T.memoryRule.length + T.leanRule.length)]
  args.push('--memory-tokens', String(autoMemTokens(files)), '--compression', compression) // what the memory takes of every request (stage 3)
  const { note, errors } = (await runCg($, python, args, 600_000)) as { note: string; errors: IndexError[] }
  await indexErrors($, 'al-stats', errors, true) // an unreadable transcript lowers the figures; the note is written all the same
  const path = notePath(host, today)
  // one note, one key (`outbox:<path>`): one note per computer and day, so a note still waiting for this day is replaced, not doubled
  const old = (await $.store.get('outbox')) as Note[] | undefined // the single array of before 0.9.2: carried over into keys
  for (const n of old ?? []) await $.store.set(`outbox:${n.path}`, n)
  if (old !== undefined) await $.store.delete('outbox')
  await $.store.set(`outbox:${path}`, { path, content: note }) // kept before sending, so nothing is lost if the send is cut short
  const keys = (await $.store.keys()).filter(k => k.startsWith('outbox:'))
  const queue = ((await Promise.all(keys.map(k => $.store.get(k)))) as (Note | undefined)[]).filter((n): n is Note => n !== undefined)
  const sent = await flush(queue, async n => {
    await obsidian($, 'create_vault_file', n)
    await $.store.delete(`outbox:${n.path}`)
  })
  const figures = note.replace(/^---\n[\s\S]*?\n---\n/, '').trim() + (errors.length ? `\n\n${T.cgStatsErrors(errors.length)}` : '') // the frontmatter is for the vault
  if (sent.error !== undefined) {
    await fail($, 'al-stats', sent.error)
    return `${figures}\n\n${T.cgStatsQueued(sent.left.length)}`
  }
  try {
    await rebuildSummary($, today)
  } catch (err) {
    await fail($, 'al-stats-summary', err)
    return `${figures}\n\n${T.cgStatsSummaryFailed}`
  }
  return `${figures}\n\n${T.cgStatsSent(sent.sent)}`
}

// /al-stats share (roadmap 21): the block for the savings report form; nothing goes to Obsidian, the block is for one paste.
const runShare = async ($: EngineInterface, python: string, days: number, installed: string | null) => {
  const args = ['stats-share', '--today', calendarDay(await $.clock.now()), '--days', String(days), ...(installed ? ['--installed', installed] : [])]
  const r = (await runCg($, python, args, 600_000)) as { block: string; installed: string; errors: IndexError[] }
  await indexErrors($, 'al-stats', r.errors, true) // as /al-stats: an unreadable transcript lowers the figures, the block comes all the same
  return T.shareReply(r.block, r.installed, !installed) + (r.errors.length ? `\n\n${T.cgStatsErrors(r.errors.length)}` : '')
}

// What the band's «База» and «сэкономлено» draw from: asked of cg.py when something changes, never while drawing. A field that did not come is null;
// the first failure of a load goes to /al-health, no toast (a broken index would repeat it every 10 minutes).
let isInfoNoted = false
let isSyncOn = false // the sync folder is set: a stored sync error means something only then
let infoSeq = 0 // an older, slower answer must not replace a newer one
// The flag goes up before anything is awaited (two failures at once note one); an error of this load stays, it is the first cause (a broken index fails these too).
const noteInfoOnce = async ($: EngineInterface, err: unknown) => {
  if (isInfoNoted) return
  isInfoNoted = true
  await noteFirst($, 'band', err)
}
const refreshInfo = async ($: EngineInterface, python: string) => {
  const seq = ++infoSeq
  try {
    const [id, root] = await Promise.all([$.session.id(), $.session.root()])
    const ask = (args: string[], bad: (err: unknown) => unknown = () => null) => runCg($, python, args).catch(async (err: unknown) => (await noteInfoOnce($, err), bad(err)))
    // a status that fails (cg.py exits 1 for an index it cannot use) keeps its reason: the band must light the base alarm for it
    const [status, savings] = await Promise.all([ask(['status', `--cwd=${root}`], err => ({ index_problem: indexProblem || message(err) })), ask(['savings', '--session', id, '--cwd', root])])
    if (seq === infoSeq) await update($, info, () => ({ status: status as Record<string, unknown>, savings: savings as Savings | null, isSyncOn }))
  } catch (err) {
    await noteInfoOnce($, err).catch(() => {}) // never throws: callers run it bare
  }
}

// Whether the model is mid-turn, as the last band render saw it (only the render is told): /clear then is dangerous.
let isWorking = false

// When this chat's wait comes due and the model it asks for (an old wait has none: the current one); a stored value that is not a time the clock can show counts as no wait.
const waitOf = async ($: EngineInterface, id: string) => {
  const wait = (await $.store.get(`delayed:${id}`)) as { at?: unknown; model?: unknown; text?: unknown; ids?: unknown; by?: unknown; draft?: unknown } | undefined
  const at = typeof wait?.at === 'number' && !Number.isNaN(new Date(wait.at).getTime()) ? wait.at : null
  const model: Model | undefined = wait?.model === 'opus' || wait?.model === 'sonnet' ? wait.model : undefined
  return { at, model, text: typeof wait?.text === 'string' ? wait.text : undefined, ids: Array.isArray(wait?.ids) ? (wait.ids as number[]) : undefined, by: wait?.by === 'agent' ? ('agent' as const) : undefined, draft: typeof wait?.draft === 'string' ? wait.draft : undefined }
}

// The text a wait was set with, when the wait is given up with no launch: back into the box (worker.ts).
const giveUpDraft = async ($: EngineInterface, draft: string | undefined) => {
  if (!draft?.trim()) return
  await keptBack(
    {
      draft: async () => (await $.prompt.read()).text,
      fill: async text => {
        const r = await $.prompt.fill({ text })
        if (!r.isFilled) throw new Error(T.fillRefused[r.refusal ?? 'other'])
      },
      toast: text => toast($, text),
      save: (path, text) => $.fs.write(path, text),
    },
    draft,
  )
}

// The delayed New worker: the wait is a store key of its chat; the 30 s tick starts it once due. The key goes first, so it never fires twice.
// A turn or a launch in progress leaves the wait where it is for the next tick. The band shows the wait of the chat that is open (a /clear or /resume
// changes the id without a session.start), so a wait goes only after the band has shown it for a tick.
let threwAt = 0
const fireDue = async ($: EngineInterface, python: string, compression: string) => {
  const [id, now] = await Promise.all([$.session.id(), $.clock.now()])
  const { at, model, text, ids, by, draft } = await waitOf($, id)
  const kept = draft ?? (by === 'agent' && text !== undefined ? `${T.agentNote}\n${text}` : undefined) // a worker_later note has no other copy
  let shown: number | null = null
  await update($, delayedAt, v => ((shown = v), at))
  // over a day late (the app was closed): not started, and said here, in the chat that set it (the key waits for that chat to open)
  if (at !== null && at < now - 86_400_000) {
    await $.store.delete(`delayed:${id}`)
    await update($, delayedAt, () => null)
    toast($, T.waitExpired(when(new Date(at).toISOString(), now)))
    return await giveUpDraft($, kept)
  }
  if (at === null || at > now || isWorking || shown !== at) return
  await $.store.delete(`delayed:${id}`)
  await update($, delayedAt, () => null)
  // false = nothing was launched (busy, the busy flag could not be set, or a step before /clear threw or failed): the wait goes back. A throw from startWorker's tail comes after the launch: no put-back.
  const r = await startWorker($, python, 'send', compression, model, by === 'agent' && text !== undefined ? `${T.agentNote}\n${text}` : text, ids, draft)
  if (r) return
  if (r === null) {
    if (threwAt === at) return await giveUpDraft($, kept) // a step before /clear keeps throwing: one put-back per wait, not a toast every tick
    threwAt = at
  }
  if ((await $.store.get(`delayed:${id}`)) !== undefined) return // a worker_later set or cancel during the launch decides: no overwrite, no resurrection
  await $.store.set(`delayed:${id}`, { at, ...(model ? { model } : {}), ...(text !== undefined ? { text } : {}), ...(ids ? { ids } : {}), ...(by ? { by } : {}), ...(draft !== undefined ? { draft } : {}) })
  await update($, delayedAt, () => at)
}

// "Новый работник": binds launch() to the engine through closures made here. One launch at a time.
const startWorker = async ($: EngineInterface, python: string, mode: 'send' | 'fill', compression: string, model?: Model, finish?: string, finishIds?: number[], kept?: string) => {
  let wasBusy = false
  try {
    await update($, isBusy, busy => ((wasBusy = busy), true)) // atomic: a second press before the redraw is refused here
  } catch (err) {
    await fail($, 'launch', err)
    return false
  }
  if (wasBusy) return false
  let outcome: Awaited<ReturnType<typeof launch>> | undefined
  let isCleared = false
  let from: string | undefined // the old chat's id when it holds a run record: it follows the owner below
  let handed = '' // the old chat's id, once its handoff text is written
  let toldIds: number[] = [] // a chain: the results this launch carries (the finish text's and the handoff note's)
  try {
    await disarm($)
    let told = '' // the last thing launch told the owner; it is the reason when the launch did not go through
    const io: LaunchIO = {
      draft: async () => (await $.prompt.read()).text,
      handoff: async () => {
        const [id, now, dir] = await Promise.all([$.session.id(), $.clock.now(), memoryDir($)])
        handed = id
        const rec = (await $.store.get(`bg:${id}`)) as BgChain | undefined
        let note: string[] = []
        if (rec) from = id
        if (isChain(rec)) {
          toldIds = finishIds ?? [] // before the read: when it fails the finish text still goes, and its ids must be marked
          try {
            const q = await readQueue($, rec.chain)
            const ready = readyAll(q, rec.delivered, isAliveOf(rec.chain)).filter(j => !finishIds?.includes(j.id)) // the finish text carries its own
            toldIds = [...toldIds, ...ready.map(j => j.id)]
            const text = chainNote(q, ready, now)
            if (text) note = [`--note=${text}`]
          } catch {} // the handoff goes without the note, nothing is marked told
        }
        const args = ['handoff', '--session', id, '--today', calendarDay(now), ...(dir ? ['--memory-dir', dir] : []), '--compress', compression, ...note]
        return (await runCg($, python, args)) as { text: string; path: string }
      },
      clear: () => (isWorking ? Promise.reject(new Error(T.turnStarted)) : ((isCleared = true), $.command.run({ command: 'clear' }))), // the handoff took seconds: a turn may have started
      submit: text => $.prompt.submit({ text, asUser: true }),
      // the mark /al-cleanup goes by (handoffs/<id>.sent): written only now, so a handoff that failed never removes the old chat
      handedOff: () => runCg($, python, ['handoff-sent', '--session', handed]).then(
        () => {},
        err => noteError($, 'cleanup', err),
      ),
      fill: async text => {
        const r = await $.prompt.fill({ text })
        if (!r.isFilled) throw new Error(T.fillRefused[r.refusal ?? 'other'])
      },
      // the draft stays in the box after submit; clear it unless the owner has typed something new meanwhile
      emptyBox: async draft => {
        if ((await $.prompt.read()).text === draft) await $.prompt.fill({ text: '' })
      },
      toast: text => {
        toast($, text)
        told = text
      },
      save: (path, text) => $.fs.write(path, text),
      currentModel: () => $.session.model(),
      // a worker_later note (a message with no result ids) has no other copy: into the empty box, else into the file the toast names
      ...(finish !== undefined && finishIds === undefined && {
        keepNote: async (text: string, path: string) => {
          if (!(await $.prompt.read()).text.trim() && (await $.prompt.fill({ text })).isFilled) return
          await $.fs.write(path, text)
        },
      }),
      // the handoff took seconds: a turn may have started, and its chat must not change the model under it
      switchModel: async m => {
        if (isWorking) throw new Error(T.turnStarted)
        await $.command.run({ command: 'model', args: m })
        return (await $.session.model()).includes(m)
      },
    }
    outcome = await launch(io, mode, model, finish, kept)
    if (from !== undefined) {
      const [to, rec] = await Promise.all([$.session.id(), $.store.get(`bg:${from}`) as Promise<BgChain | undefined>])
      if (isChain(rec)) {
        // the chain follows the owner as it is (its path); what was said goes in `delivered` only when it was sent
        if (to !== from) {
          await $.store.set(`bg:${to}`, rec)
          await $.store.delete(`bg:${from}`)
        }
        const isSent = outcome === 'sent' || outcome === 'ready'
        // a send that failed after /clear: the results move on as show, or the next tick would launch another worker for them
        if (!isSent && to !== from) await chainShown($, `bg:${to}`, toldIds)
        await chainTold($, `bg:${to}`, isSent ? toldIds : [])
      }
    }
    if (outcome === 'ready') toast($, T.pickThenEnter)
    if (outcome === 'failed' || outcome === 'dropped') await noteError($, 'launch', told)
    if (outcome === 'sent' || outcome === 'ready') await runCg($, python, ['maintain-detached'], 20_000).catch(err => noteError($, 'cleanup', err)) // after the toast: Python's start must not hold it
  } catch (err) {
    await fail($, 'launch', err)
  } finally {
    // /clear changed the session id: the picker must not stay armed for the new chat
    await disarm($)
    await update($, isBusy, () => false)
    await guarded($, 'launch', () => refresh($, python))
  }
  // null: a throw or a 'failed' before /clear launched nothing, the delayed wait goes back (once, see fireDue)
  return outcome === 'failed' && !isCleared ? null : outcome !== undefined || isCleared ? true : null
}
// The numbers of the queue are the places in the list last shown in this chat to whoever names them, the owner (/al-bg) or the model (its tool):
// its rev goes to Python, which refuses a queue that changed since.
const bgLists = new Map<string, { rev: number; waiting: BgWaiting[] }>() // by reader and chain: a rev belongs to one queue.json and starts at 1 in each
const bgQueueDo = async ($: EngineInterface, python: string, a: NonNullable<ReturnType<typeof bgArg>>, reader: 'owner' | 'model' = 'owner') => {
  const id = await $.session.id()
  const rec = (await $.store.get(`bg:${id}`)) as BgChain | undefined
  if (!isChain(rec)) return T.bgNoQueue
  const ask = async (...args: string[]) => {
    const r = (await runCg($, python, ['bg-queue', `--chain=${rec.chain}`, ...args], 40_000)) as unknown as NonNullable<ReturnType<typeof bgLists.get>> & { stale: boolean }
    bgLists.set(`${reader} ${rec.chain}`, r)
    return r
  }
  if (a.action === 'resume') {
    const r = await resumeChain($, python, rec.chain)
    await watchBg($)
    return r.resumed ? T.bgResumeDone : r.alive ? T.bgResumeAlive : T.bgQueueEmpty
  }
  if (a.action === 'list') return queueText((await ask('list')).waiting)
  const last = bgLists.get(`${reader} ${rec.chain}`)
  if (!last?.waiting.length) return `${T.bgQueueNoList}\n${queueText((await ask('list')).waiting)}` // no list (or an empty one) was shown: the numbers mean nothing yet
  const stale = (r: { waiting: typeof last.waiting; stale: boolean }, head: string) => `${r.stale ? T.bgQueueStale : head}\n${queueText(r.waiting)}`
  if (a.action === 'order') {
    const next = reorder(last.waiting, a.nums)
    if (!next) return T.bgOrderBad(last.waiting.length)
    return stale(await ask('order', `--rev=${last.rev}`, `--ids=${next.map(j => j.id).join(',')}`), T.bgOrdered)
  }
  const job = last.waiting[a.n - 1]
  if (!job) return `${T.bgRemoveBad(last.waiting.length)}\n${queueText(last.waiting)}`
  return stale(await ask('remove', `--rev=${last.rev}`, `--id=${job.id}`), T.bgRemoved(job.name))
}

// What the engine would say to a call now (`$.tool.check`: the session's mode and the owner's rules; nothing runs, no dialog opens). `allow`
// spares the owner the mod's question, `deny` refuses; anything else, an error or no answer is `ask`: the question as before.
type Verdict = { decision: 'allow' | 'ask' | 'deny'; reason?: string }
const engineSays = async ($: EngineInterface, tool: string, input: Record<string, unknown>): Promise<Verdict> => {
  const r = (await $.tool.check({ tool, input })) as Verdict | undefined
  return r?.decision === 'allow' || r?.decision === 'deny' ? r : { decision: 'ask' }
}
// A command line, as it would be judged in the terminal: by `Bash`, by `PowerShell` where there is no Bash. `allow` only where the session asks
// about no command at all (the bypass mode, a rule for every command): a rule for this one says nothing of what the mod adds to it. cmd.exe
// reads quotes, `%` and `#` in its own way, the run may start in another folder, the mod reads its status file.
const ANY_COMMAND = 'alethite-no-such-command' // no rule is for it alone
const commandSays = async ($: EngineInterface, command: string): Promise<Verdict> => {
  for (const tool of ['Bash', 'PowerShell']) {
    try {
      const says = await engineSays($, tool, { command })
      return says.decision === 'allow' && command !== ANY_COMMAND ? await engineSays($, tool, { command: ANY_COMMAND }) : says
    } catch {} // no such tool in this session
  }
  return { decision: 'ask' }
}

// ownerTyped, ownerAllows and grantNow take $, so the mod validator wants them at the top level; they read none of the register's state.
// A command that changes a setting, deletes data or sends data out runs at once only when the owner typed it in the terminal. From anywhere
// else (an SDK host, a remote session, another plugin, a task notification, the model through a tool) the owner reads the whole command first
// and says yes, as for a rule from the catalog.
// Whether the session asks about no command at all: then the mod does not ask either about what the model could do in the terminal unasked.
const allowsAll = async ($: EngineInterface) => (await commandSays($, ANY_COMMAND)).decision === 'allow'
// The desktop app's Code tab and a remote session are taken for the owner's own keys there; another plugin or a notification never is.
const isOwners = async ($: EngineInterface, origin: unknown) => typedByOwner(origin) || (fromHost(origin) && (await allowsAll($)))
const ownerTyped = async ($: EngineInterface, e: { command: string; args: string; origin?: unknown }, about = '') => {
  if (await isOwners($, e.origin)) return true
  const line = `/${e.command} ${e.args.trim()}`.trim()
  if (lengthOf(line) > 1000) return false // no question the owner cannot read whole
  const yes = await $.ui.ask(T.cmdAsk(askBlock(line)) + about, [T.cmdAskYes, T.ruleAskNo]).catch(() => undefined)
  return yes === T.cmdAskYes
}

// tool.call runs ahead of the permission check, so what the model asks to run, save or send later as the owner's message needs the owner's
// yes here. `grant` names what a "for this chat" answer covers (grant.ts; kept under `allowRun:<chat>`, dropped with the chat's turn record);
// null offers no such answer. Only a yes does it: 'no' is the owner's No, 'none' a dialog closed, refused or never shown (with -p, headless, or
// a host without AskUserQuestion nothing can be asked, so nothing of this runs there), and the model is told which.
const ownerAllows = async ($: EngineInterface, grant: Grant | null, question: string): Promise<Said> => {
  const key = `allowRun:${await $.session.id()}`
  const kept = grant === null ? [] : ((await $.store.get(key).catch(() => undefined)) as unknown)
  const list = Array.isArray(kept) ? (kept as string[]) : []
  if (grant !== null && list.includes(grantKey(grant))) return 'yes'
  const forChat = grant === null ? undefined : chatLabel(grant)
  const answer = await $.ui.ask(question, forChat === undefined ? [T.runAskYes, T.ruleAskNo] : [T.runAskYes, forChat, T.ruleAskNo]).catch(() => undefined)
  if (grant !== null && answer === forChat) await grantNow($, key, grantKey(grant)).catch(() => {})
  return saidOf(answer, forChat === undefined ? [T.runAskYes] : [T.runAskYes, forChat])
}
// The list is read again as it is written, one write at a time: another question answered "this chat" while this one was open must keep its
// grant. The questions themselves are not queued, so one the engine never closes (an interrupted turn) does not hold every later one.
let grantChain: Promise<unknown> = Promise.resolve()
const grantNow = ($: EngineInterface, key: string, grant: string) =>
  (grantChain = grantChain
    .catch(() => {})
    .then(async () => {
      const kept = (await $.store.get(key)) as unknown
      const list = Array.isArray(kept) ? (kept as string[]) : []
      if (!list.includes(grant)) await $.store.set(key, [...list, grant])
    }))

// Roadmap 25: one chat's index run after its turn. At the top level, as the mod validator requires of a function that takes $; its state
// (the chats running now, what the owner already heard) lives in register and comes in as `t`.
type TurnIndex = { running: Set<string>; isNoted: boolean; isErrorsShown: boolean }
const indexTurn = async ($: EngineInterface, python: string, t: TurnIndex) => {
  const id = await $.session.id()
  if (t.running.has(id)) return
  t.running.add(id)
  try {
    const errors = turnIndexErrors(await runCg($, python, turnIndexArgs(id), 60_000)) // {busy: true} is no error: the next turn catches up
    if (errors.length && !t.isErrorsShown) {
      t.isErrorsShown = true
      await indexErrors($, 'index', errors, false)
    }
  } catch (err) {
    // silent but kept for /al-health, once: a missing Python is said by the band's own refresh, and a background run must not toast each turn
    if (!t.isNoted) {
      t.isNoted = true
      await noteError($, 'index', err)
    }
  } finally {
    t.running.delete(id)
  }
}

// What a chat was shown and stopped on, by lessonKey (a row id is given out again after a forget). Kept in the store as `rulesShown:<id>` is, so
// /reload-plugins does not show a lesson again or stop a command again; `m` is the copy in memory.
type Seen = 'lessonsShown' | 'lessonsStopped'
const seenSet = async ($: EngineInterface, m: Map<string, Set<string>>, kind: Seen, id: string) => {
  if (!m.has(id)) {
    const kept = await $.store.get(`${kind}:${id}`).catch(() => undefined)
    if (!m.has(id)) m.set(id, new Set(Array.isArray(kept) ? (kept as string[]) : [])) // a call beside this one may have read it first
  }
  return m.get(id)!
}
// Another window on the same chat writes the same key: read it again and add only what this one has new, so neither drops the other's
// (nor brings back what the other's compaction dropped). In this process the writes and deletes run one at a time, so none undoes another.
// shortcut: two windows are two processes, between them the read-merge-write stays best effort
let seenChain: Promise<void> = Promise.resolve()
const inSeenOrder = (step: () => Promise<void>) => {
  const run = seenChain.then(step)
  seenChain = run.catch(() => {}) // a failure is the caller's, the next step still runs
  return run
}
const keepSeen = ($: EngineInterface, kind: Seen, id: string, added: readonly string[]) =>
  inSeenOrder(async () => {
    const kept = await $.store.get(`${kind}:${id}`)
    await $.store.set(`${kind}:${id}`, [...new Set([...(Array.isArray(kept) ? (kept as string[]) : []), ...added])])
  }).catch(() => {})
const forgetSeen = ($: EngineInterface, id: string) =>
  inSeenOrder(async () => {
    await $.store.delete(`lessonsShown:${id}`)
    await $.store.delete(`lessonsStopped:${id}`)
  })

// The /al-lessons helpers sit at the top level, as the mod validator requires of every function that takes $: the register's state they read
// comes in as `c`, and the ones that re-read the lesson list hand it back.
type LessonsCtx = {
  python: string
  embedModel: string
  catalogShown: Map<string, CatalogEntry[]>
  suggestShown: Map<string, { groups: SuggestGroup[]; all: boolean }>
  accepted?: number[] // the lessons held back until Yes that the owner said Yes to: they cover an error in suggest
}

// The ready lessons with how often their signals came up in this computer's chats (cg.py catalog-match): no index still gives the list.
// withMeaning (roadmap 23): also the chats close in meaning, from the Ollama vectors; only the list asks, as it costs one call to Ollama.
const catalogOf = async ($: EngineInterface, c: LessonsCtx, withMeaning = false) => {
  const r = await runCg($, c.python, ['catalog-match', ...(withMeaning ? ['--model', c.embedModel] : [])])
  return { entries: r.entries as CatalogEntry[], countsError: (r.counts_error as string | null) ?? null, fuzzyError: (r.fuzzy_error as string | null) ?? null }
}

const showCatalog = async ($: EngineInterface, c: LessonsCtx, category: string | null) => {
  const { entries, countsError, fuzzyError } = await catalogOf($, c, true)
  const list = catalogList(entries, category)
  if (!list) return T.catalogBadCategory(CATALOG_CATEGORIES.join(', '))
  c.catalogShown.set(await $.session.id(), list)
  return formatCatalog(list, language(), countsError, fuzzyError)
}

// /al-lessons catalog why: the records of this computer closest to one catalog record, so the owner sees what the count rests on.
const catalogWhy = async ($: EngineInterface, c: LessonsCtx, ref: number | string) => {
  const id = typeof ref === 'number' ? c.catalogShown.get(await $.session.id())?.[ref - 1]?.id : ref
  if (!id) return T.catalogShowAgain
  const r = await runCg($, c.python, ['catalog-why', `--id=${id}`, `--model=${c.embedModel}`])
  return await ownerText($, shows => formatWhy(id, r.hits as WhyHit[], r.state as string, !shows))
}

// A command's text that holds records of past chats: for the owner's eyes only, or without the records where the engine cannot keep it from the model.
const ownerText = async ($: EngineInterface, build: (shows: boolean) => string) => {
  const shows = canHideText((await $.session.version()).version)
  return { text: build(shows), ...(shows ? { isTextDisplayOnly: true as const } : {}) }
}

// After lesson_save or /al-lessons add: the list read again, and for a new rule the rules noted and the windows told. `stale`: the read failed,
// the new rule is missing from the list.
const afterSave = async ($: EngineInterface, python: string, old: Lesson[], isNewRule: boolean) => {
  let list = old
  let stale = false
  try {
    list = await lessonsOf($, python)
  } catch {
    stale = true
  }
  if (isNewRule) {
    if (!stale) await noteRules($, list)
    await rulesChanged($)
  }
  return { list, stale }
}

// As lesson_save saves: a rule needs the owner's yes with its price, unless the command is the owner's own (isOwners).
const addFromCatalog = async ($: EngineInterface, c: LessonsCtx, lessons: Lesson[], isLessonsOn: boolean, e: { command: string; args: string; origin?: unknown }, ref: number | string) => {
  let entry: CatalogEntry | undefined
  if (typeof ref === 'number') {
    entry = c.catalogShown.get(await $.session.id())?.[ref - 1]
    if (!entry) return { text: T.catalogShowAgain, lessons }
  } else entry = (await catalogOf($, c)).entries.find(x => x.id === ref) // unknown: cg.py catalog-add says so in the owner's language
  const isRule = entry?.scope === 'all'
  if (entry && !isRule && !(await ownerTyped($, e, `\n\n${fenced(shownPreview(entry.lesson))}`))) return { text: T.cmdDeclined, lessons } // saved after a Yes, as any lesson of a project
  if (isRule && !(await isOwners($, e.origin))) {
    if ((await ruleYes($, lessons, entry!.fix!, fenced(shownPreview(entry!.lesson)))) !== 'yes') return { text: T.ruleDeclined, lessons }
  }
  const id = entry?.id ?? String(ref)
  const r = await runCg($, c.python, ['catalog-add', `--id=${id}`, `--cwd=${await $.session.root()}`, `--model=${c.embedModel}`])
  const { list, stale } = await afterSave($, c.python, lessons, Boolean(r.new) && r.scope === 'all')
  lessons = list
  if (!r.new && !(await acceptHeld($, list, String(r.text)))) return { text: T.catalogKnown(id, r.pos as number), lessons }
  const tokens = catalogTokens({ scope: r.scope as 'all' | 'project', fix: r.fix as string | null, text: String(r.text) })
  return { text: T.catalogAdded(id, r.scope === 'all', tokens, r.pos as number, { isOn: isLessonsOn, stale: stale && r.scope === 'all' }), lessons }
}

// /al-lessons suggest: the groups of repeated errors with no lesson (cg.py lessons-suggest); a pick goes to the agent of this chat as the
// owner's message, at once only when the owner typed the command, else after a Yes (another plugin or the SDK must not start the agent).
const suggestCmd = async ($: EngineInterface, c: LessonsCtx, e: { command: string; args: string; origin?: unknown }, s: NonNullable<ReturnType<typeof suggestArg>>) => {
  const id = await $.session.id()
  if (s.verb === 'suggest') {
    const r = await runCg($, c.python, ['lessons-suggest', ...(s.all ? ['--all'] : ['--cwd', await $.session.root()]), ...(c.accepted ?? []).map(id => `--accepted=${id}`)])
    const groups = r.groups as SuggestGroup[]
    c.suggestShown.set(id, { groups, all: s.all })
    return await ownerText($, shows => formatSuggest(groups, s.all, !shows))
  }
  const shown = c.suggestShown.get(id)
  const g = shown?.groups[s.n - 1]
  if (!shown || !g) return T.suggestShowAgain
  if (s.verb === 'no') {
    if (!(await ownerTyped($, e, T.suggestNoWhich(askBlock(clip(g.sample, 200)))))) return T.cmdDeclined // no undo, as /al-lessons forget
    await runCg($, c.python, ['lessons-suggest-no', '--key', g.key])
    return T.suggestDismissed
  }
  const text = suggestPrompt(g, shown.all)
  if (!(await isOwners($, e.origin))) {
    const yes = await $.ui.ask(T.suggestAsk(askBlock(text)), [T.suggestAskYes, T.ruleAskNo]).catch(() => undefined)
    if (yes !== T.suggestAskYes) return T.suggestDeclined
  }
  const r = await $.prompt.submit({ text, asUser: true })
  return r.drop === undefined ? T.suggestSent : T.suggestNotSent(r.drop)
}

// /al-lessons share: one lesson as a block for the catalog form; cg.py prints none that holds a path, a project, this computer or a person.
// A rule of the other computer not accepted here keeps its text hidden, as in the list. Hands back the lesson list it re-read.
const shareLesson = async ($: EngineInterface, python: string, pos: number) => {
  const lessons = await lessonsOf($, python)
  const lesson = lessons.find(l => l.pos === pos)
  if (lesson && (await heldLessons($, lessons)).includes(lesson)) return { text: T.lessonShareHeld, lessons }
  return { text: formatShare((await runCg($, python, ['lessons-share', '--pos', String(pos), '--cwd', await $.session.root()])) as unknown as ShareResult), lessons }
}

// Who does each of the owner's cg.py commands for the owner; one with neither goes to the owner's terminal.
const OWNER_SLASH: Record<string, string> = {
  forget: '/al-index forget',
  index: '/al-index rebuild',
  sync: '/al-sync skip',
  encrypt: '/al-encrypt',
  'index-dir': '/al-index-dir',
  cleanup: '/al-cleanup on|off',
  job: '/al-job install|remove',
  'lessons-suggest-no': '/al-lessons suggest no',
  'lessons-share': '/al-lessons share',
  'catalog-add': '/al-lessons add',
  'agents-write': '/al-agents check',
  'agents-key': '/al-agents key',
  'agents-external': '/al-agents external on|off',
  'agents-set': '/al-agents',
  'agents-check': '/al-agents check',
  'bg-resume': '/al-bg resume',
}
const OWNER_TOOL: Record<string, string> = { 'lesson-save': 'lesson_save', 'agents-run': 'cheap_agent', 'bg-start': 'background_run', 'bg-queue': 'background_queue', 'sandbox-new': 'sandbox' }

const BUTTON_COLOR = 'ide' // theme key, blue, follows the theme
const NOTE_MAX = 2000 // a worker_later note the owner reads whole before it is set
type Said = 'yes' | 'no' | 'none' | { words: string } // the owner's answer to a question of ownerAllows; `words`: typed under Other

// Why a command line with one of the owner's cg.py commands (guard.ts) is refused, else undefined: for the terminal's tools and for what a
// background run or a cheap agent would run past them. A failure lets the command run.
const ownerRefusal = async ($: EngineInterface, command: unknown, settingsFile: string | undefined, homeDir: string | undefined) => {
  let deny: string | undefined
  try {
    for (const { sub, db, line } of ownerCommands(command)) {
      if (db !== undefined) {
        if (isUnresolved(db)) {
          deny = T.ownerDbPath(sub)
          break
        }
        let indexDir: string | null | undefined // read from the file only now: it matters for a --db alone
        try {
          if (settingsFile && (await $.fs.exists(settingsFile))) indexDir = (JSON.parse((await $.fs.read(settingsFile)).replace(/^\uFEFF/, '')) as { indexDir?: string }).indexDir
        } catch {
          indexDir = null
        }
        if (!isRealIndex(db, indexDir, homeDir)) continue
      }
      deny = OWNER_SLASH[sub] ? T.ownerSlash(sub, OWNER_SLASH[sub]!) : OWNER_TOOL[sub] ? T.ownerTool(sub, OWNER_TOOL[sub]!) : T.ownerTerminal(sub, line)
      break
    }
  } catch {}
  return deny
}

export const register: Register = (on, options) => {
  // the settings: /config's values now, the mod's own file over them once session.start has read it
  let syncDir: string, shareCipher: string, indexCipher: string, minTokens: number, idleMinutes: number, python: string, embedModel: string, compression: Compression
  let isLessonsOn: boolean, lessonsMinScore: number, isIndexEachTurn: boolean
  const apply = (o: Record<string, unknown>) => {
    setLanguage(o.language as string)
    syncDir = (o.syncDir as string).trim().replace(/^"(.*)"$/, '$1') // Explorer's "Copy as path" puts quotes around it
    isSyncOn = syncDir !== ''
    shareCipher = (o.shareCipher as string | undefined) ?? 'sqlcipher' // sqlcipher or cryptography; any other word is refused by cg.py, not turned into the other
    indexCipher = (o.indexCipher as string | undefined) ?? 'sqlcipher' // sqlcipher or efs; likewise refused by cg.py when unknown
    minTokens = o.bandMinTokens as number
    idleMinutes = o.bandIdleMinutes as number
    python = o.python as string
    embedModel = o.embedModel as string
    compression = compressionLevel(o.compression) // what the model reads of the memory: off, lite, full, ultra (stage 3)
    isLessonsOn = o.lessons !== false
    lessonsMinScore = typeof o.lessonsMinScore === 'number' ? o.lessonsMinScore : 0.45
    isIndexEachTurn = o.indexEachTurn !== false // roadmap 25: the current chat goes into the index after each reply
  }
  apply(options)
  let homeDir: string | undefined
  let settingsFile: string | undefined
  let isSettingsUnread = false // the start could not read the settings file: cg.py's sync stops on the same file
  let isVectorToasted = false // the owner hears of a missing vector search once per load of the mod, not on every recall
  let isIndexToasted = false // likewise of unreadable transcripts a search came across
  let isCatchUpToasted = false // likewise a failed background catch-up: the status line shows it for 30 s only
  // session.start can come again in the same load (a resumed chat): only the newest start's timers do work, older ones tick empty, and are
  // stopped if the engine gave back something to stop them with (stopTimer)
  let tickGen = 0
  let timers: unknown[] = []
  // the lessons of this chat's project (stage 4), read at the start, after a sync and after a save; what each chat was shown or stopped
  let lessonList: Lesson[] = []
  // lessons of an open share a search found held, by rowid: a later search leaves them out before the limit while the owner's answer holds them
  const openHeld = new Map<number, { conv: string; pos: number; hash: string }>()
  const OPEN_HELD_MAX = HIDE_MAX / 2 // all of them go into argv, beside the held rows of the list
  const shownIn = new Map<string, Set<string>>()
  const stoppedIn = new Map<string, Set<string>>() // `<agent>\n<lessonKey>`: a subagent has its own stop
  // The rules section of each chat, fixed at its first prompt.compose (null: no rules then): a text that changed mid-chat would rewrite the chat's cache.
  // Also kept in the store as `rulesShown:<id>`, so /reload-plugins does not rebuild it from the current list.
  const rulesShown = new Map<string, string | null>()
  const catalogShown = new Map<string, CatalogEntry[]>() // by chat: what /al-lessons catalog numbered last, for `add <n>`; gone after /reload-plugins
  const suggestShown = new Map<string, { groups: SuggestGroup[]; all: boolean }>() // by chat: what /al-lessons suggest numbered last; gone after /reload-plugins
  let isFirstRead = false // the first read of the lesson list came in
  const takeFirst = (l: Lesson[]) => ((lessonList = l), (isFirstRead = true), l)
  let readyIn = '' // the chat whose New worker button was ready at the last draw ('' when none)
  const REVIEW_EDITS = 5 // unreviewed code edits from which the main chat is told to offer /ponytail-review
  const reviewDue = new Map<string, number>() // by chat: the edits count of a review hint the main chat has not been told yet
  const reviewFailed = new Set<string>() // chats whose failing review-hint was recorded already: one line in /al-health per chat, not one per turn
  const reviewSaid = new Set<string>() // chats told since their count was last under the limit; in memory only, a reload may say it once more
  let isPonytailOff = false // the last hint said ponytail is not installed: stop asking
  let isLessonsNoted = false // a lesson search that fails on every message is kept for /al-health once, not on each
  // Roadmap 25: the chats whose index run after a turn is still going (one at a time per chat: a skipped turn loses nothing, the offset
  // waits), and what the owner already heard of it in this load of the mod (each turn would say it again otherwise).
  const turnIndex: TurnIndex = { running: new Set<string>(), isNoted: false, isErrorsShown: false }

  on('session.start', async ($, e, next) => {
    loadedAt = await $.clock.now()
    factsAsked.clear()
    rulesAsked.clear() // a rule left unanswered is asked about again at each chat start
    isInfoNoted = false // once per load of the mod
    // first, so the language and every other setting of the file hold before anything is drawn or said; a reload reads it again
    homeDir = (await $.env.get('USERPROFILE')) ?? (await $.env.get('HOME'))
    isSettingsUnread = false
    if (homeDir !== undefined) {
      settingsFile = settingsPath(homeDir) // the name for a failure below
      try {
        settingsFile = await settingsFileOf($, homeDir)
        // missing, it is born with every value of the day; shortcut: a default changed later reaches it only once its key is deleted
        if (await $.fs.exists(settingsFile)) {
          const file = withFile(options, await $.fs.read(settingsFile))
          apply(file.options)
          if (file.bad.length) await fail($, 'settings', T.settingsBad(settingsFile, file.bad))
          // the keys of a later version: the job reads this file only, cg.py adds them under the lock the other writers take; never awaited
          if (file.missing.length) {
            const values = JSON.stringify(Object.fromEntries(file.missing.map(k => [k, options[k]])))
            void runCg($, python, ['settings-fill', `--values=${values}`], 20_000).catch(err => noteFirst($, 'settings', err))
          }
        } else await $.fs.write(settingsFile, `${JSON.stringify(options, null, 2)}\n`)
      } catch (err) {
        isSettingsUnread = true
        await fail($, 'settings', `${settingsFile}: ${message(err)}`)
      }
    }


    // timers outlive /clear (no session.start after it), so one tick also keeps a new session's figures fresh
    const gen = ++tickGen
    for (const t of timers) stopTimer(t)
    timers = []
    timers.push($.clock.every(30_000, () => {
      if (gen !== tickGen) return
      void guarded($, 'timer', () => refresh($, python))
      void guarded($, 'delayed', () => fireDue($, python, compression))
      void guarded($, 'bg', async () => (await watchBg($), await finishOwn($, python, compression)))
    }))
    // a chat open for hours learns of a lesson saved in another chat or brought by the job's sync
    // and the band's data (never awaited together: one slow answer must not hold the other)
    timers.push($.clock.every(600_000, () => {
      if (gen !== tickGen) return
      void reloadLessons($, python, lessonList).then(l => void (lessonList = l))
      void refreshInfo($, python)
      void guarded($, 'bg', () => bgCheck($, python))
      // roadmap 25: the vectors of what the turns indexed. Silent: Ollama off or missing is no news every 10 minutes, the session start's
      // embed tells it once already, and a busy lock (another chat, the job) or a battery only means later
      void freshSettings($, homeDir, options, apply).then(async ({ why }) => {
        if (why) return noteFirst($, 'settings', why)
        if (isIndexEachTurn && !indexProblem) await runCg($, python, tickEmbedArgs(embedModel), 60_000)
      }).catch(() => undefined)
    }))
    for (const t of timers) quietly(t)
    // session.end has 1.5 s, too little to index: a closed chat is picked up here, or by the next recall. Never awaited, so session.start is not held.
    quietly(
      $.clock.after(
        3_000,
        () =>
          // with the file unread the sync is not run: its error would be a second toast of the cause just told, and would take the place of
          // an error of the vectors in /al-health. /al-sync still runs it and tells its error
          void freshSettings($, homeDir, options, apply).then(async ({ why }) => {
            isSettingsUnread = why !== undefined
            const failed = await catchUp($, python, embedModel, isSettingsUnread ? '' : syncDir, shareCipher, isSettingsUnread)
            if (failed && !isCatchUpToasted) toast($, T.catchUpFailed(failed))
            if (failed) isCatchUpToasted = true
            lessonList = await reloadLessons($, python, lessonList) // the sync may have brought the other computer's
            await refreshInfo($, python)
          }),
      ),
    )
    void guarded($, 'session.start', () => refresh($, python), true) // not awaited: a slow last-turn must not hold the commands and tools back
    agentsRuleOf.clear()
    // not awaited: a slow Python must not hold session.start; the first compose waits for it a little (2 s)
    agentsStart = agentsLoad($, python, 8_000).catch(() => undefined) // silent: the feature may be off
    void agentsStart.then(() => guarded($, 'agents', () => remindRecheck($))) // never awaited, like the load itself
    await guarded($, 'session.start', async () => {
      const live = new Set<string>() // the chains that keep a record: the toast marks of the others go
      for (const k of (await $.store.keys()).filter(k => k.startsWith('bg:'))) {
        const rec = (await $.store.get(k)) as BgChain | undefined
        if (isChain(rec)) {
          if (!(await $.fs.exists(`${rec.chain}/queue.json`))) await $.store.delete(k) // its folder was cleaned away
          else live.add(rec.chain)
          continue
        }
        await $.store.delete(k) // a 0.11 record, empty or garbled: gone at once
      }
      for (const k of (await $.store.keys()).filter(k => k.startsWith('bgToasted:'))) if (!live.has(k.slice('bgToasted:'.length))) await $.store.delete(k)
      await watchBg($) // a finish waits for the first tick (30 s): no band render has told isWorking yet
      void guarded($, 'bg', () => bgCheck($, python)) // never awaited: a slow Python must not hold session.start
      const isOpen = (await $.store.get('details')) === true
      await update($, isDetails, () => isOpen)
      // $.state outlives a reload, the old copy's `finally` does not run: a launch or a cheap agent cut by it must not stay on the band
      await update($, isBusy, () => false)
      await update($, agentRun, () => null)
      const { at } = await waitOf($, await $.session.id()) // a wait outlives a restart
      await update($, delayedAt, () => at)
    }, true)

    // after the status line and the timers: a refusal of one schema must not leave the owner without the rest
    // two short schemas in every request cost less than the extra ToolSearch turn a deferred tool needs in each new chat
    const registrations = [
      () => $.command.register({ name: 'al-band', description: T.cgBandDescription, argumentHint: '[off]' }),
      () => $.command.register({ name: 'al-health', description: T.cgHealthDescription }),
      () => $.command.register({ name: 'al-index', description: T.cgIndexDescription, argumentHint: T.cgIndexHint }),
      () => $.command.register({ name: 'al-stats', description: T.cgStatsDescription, argumentHint: T.cgStatsHint }),
      () => $.command.register({ name: 'al-sync', description: T.cgSyncDescription, argumentHint: T.cgSyncHint }),
      () => $.command.register({ name: 'al-lessons', description: T.cgLessonsDescription, argumentHint: T.cgLessonsHint }),
      () => $.command.register({ name: 'al-job', description: T.cgJobDescription, argumentHint: T.cgJobHint }),
      () => $.command.register({ name: 'al-encrypt', description: T.cgEncryptDescription, argumentHint: T.cgEncryptHint }),
      () => $.command.register({ name: 'al-index-dir', description: T.cgIndexDirDescription, argumentHint: T.cgIndexDirHint }),
      () => $.command.register({ name: 'al-cleanup', description: T.cgCleanupDescription, argumentHint: T.cgCleanupHint }),
      () => $.command.register({ name: 'al-bg', description: T.cgBgDescription, argumentHint: T.cgBgHint }),
      () => $.command.register({ name: 'al-agents', description: T.cgAgentsDescription, argumentHint: T.cgAgentsHint }),
      () =>
        $.tool.register({
          name: 'recall',
          description: T.recallDescription,
          inputSchema: {
            type: 'object',
            properties: {
              query: { type: 'string', description: T.recallQuery },
              also: { type: 'array', items: { type: 'string' }, maxItems: 3, description: T.recallAlso },
              scope: { type: 'string', enum: ['project', 'all'] },
              limit: { type: 'integer', minimum: 1, maximum: 20 },
            },
            required: ['query'],
          },
          isDeferred: false,
          isReadOnly: true,
        }),
      () =>
        $.tool.register({
          name: 'recall_more',
          description: T.recallMoreDescription,
          inputSchema: { type: 'object', properties: { conv: { type: 'string' }, pos: { type: 'integer' }, scope: { type: 'string', enum: ['project', 'all'] } }, required: ['conv', 'pos'] },
          isDeferred: false,
          isReadOnly: true,
        }),
      () =>
        $.tool.register({
          name: 'lesson_save',
          description: T.lessonSaveDescription,
          inputSchema: {
            type: 'object',
            properties: {
              action: { type: 'string', description: T.lessonAction },
              symptom: { type: 'string', description: T.lessonSymptom },
              cause: { type: 'string', description: T.lessonCause },
              fix: { type: 'string', description: T.lessonFix },
              trigger: { type: 'string', description: T.lessonTrigger },
              scope: { type: 'string', enum: ['project', 'all'], description: T.lessonScope },
            },
            required: ['action', 'symptom', 'cause'],
          },
          isDeferred: false,
        }),
      () =>
        $.tool.register({
          name: 'background_run',
          description: T.bgDescription,
          inputSchema: {
            type: 'object',
            properties: {
              name: { type: 'string' },
              command: { type: 'string' },
              cwd: { type: 'string' },
              status_file: { type: 'string' },
              if_cold: { type: 'string', enum: ['show', 'new_worker'] },
              report: { type: 'string', enum: ['now', 'end'] },
              expected_minutes: { type: 'number', exclusiveMinimum: 0 },
            },
            required: ['name', 'command', 'if_cold'],
          },
          isDeferred: false,
          runsCode: true,
        }),
      () =>
        $.tool.register({
          name: 'worker_later',
          description: T.laterDescription,
          inputSchema: {
            type: 'object',
            properties: {
              at: { type: 'string' },
              model: { type: 'string', enum: ['opus', 'sonnet'] },
              note: { type: 'string' },
              cancel: { type: 'boolean' },
            },
          },
          isDeferred: false,
        }),
      () =>
        $.tool.register({
          name: 'background_queue',
          description: T.bgQueueDescription,
          inputSchema: {
            type: 'object',
            properties: {
              action: { type: 'string', enum: ['list', 'order', 'remove'] },
              order: { type: 'array', items: { type: 'integer' } },
              n: { type: 'integer' },
            },
            required: ['action'],
          },
          isDeferred: false,
        }),
      () =>
        $.tool.register({
          name: 'cheap_agent',
          description: T.cheapAgentDescription,
          inputSchema: {
            type: 'object',
            properties: {
              role: { type: 'string', enum: ['scout', 'coder'] },
              task: { type: 'string' },
              commands: { type: 'array', items: { type: 'string' } },
              backend: { type: 'string', enum: ['auto', 'ollama', 'openrouter'] },
            },
            required: ['role', 'task'],
          },
          isDeferred: false,
          runsCode: true,
        }),
      () =>
        $.tool.register({
          name: 'sandbox',
          description: T.sandboxDescription,
          inputSchema: {
            type: 'object',
            properties: {
              project: { type: 'string' },
              packages: { type: 'array', items: { type: 'string' } },
              base: { type: 'string' },
              copy: { type: 'string' },
              command: { type: 'string' },
              stdin: { type: 'string' },
              cwd: { type: 'string' },
              seconds: { type: 'integer' },
              state: { type: 'boolean' },
            },
          },
          isDeferred: true,
          runsCode: true,
        }),
    ]
    for (const work of registrations) await guarded($, 'register', work)
    firstRead = undefined
    // never awaited: a slow Python must not hold session.start
    void readFirst($, python)
      .then(l => void noteRules($, takeFirst(l)))
      .catch(() => {})

    return next(e)
  })

  // The subagents the engine says are running, when each last finished, and the (agent, end) pairs a resume was stopped for: in memory only,
  // after a reload the worst case is one more stop. A name given to Agent({ name }) is linked to the agent's id at its spawn.
  const running = new Set<string>()
  const ended = new Map<string, number>()
  const stoppedAgent = new Set<string>()
  const agentNames = new Map<string, string>()
  const agentTypes = new Map<string, string>()

  on('agent.spawn', async ($, e, next) => {
    if (e.subagentType === TESTER) {
      // the tester is not even started while others have access to the sandboxes, or while that cannot be told
      let refusal: string | undefined
      try {
        const r = await runCg($, python, ['sandbox-check'])
        if (r.ok !== true) refusal = T.sandboxCheckFailed('no answer')
      } catch (err) {
        refusal = (err as { warn?: boolean }).warn ? message(err) : T.sandboxCheckFailed(message(err))
      }
      if (refusal !== undefined) {
        try {
          toast($, refusal.split('\n')[0]!)
        } catch {}
        return { deny: refusal }
      }
    }
    const r = await next(e)
    if (e.name !== undefined && r.agentId !== undefined) agentNames.set(e.name, r.agentId)
    if (r.agentId !== undefined) agentTypes.set(r.agentId, e.subagentType)
    return r
  }).catch(($, e, next) => (next.called || e.subagentType !== TESTER ? next(e) : { deny: T.sandboxCheckFailed(message(next.error)) }))

  on('turn.start', async (_, e, next) => {
    if (e.agentId !== undefined) running.add(e.agentId)
    return next(e)
  })

  on('turn.step', async function* ($, e, next) {
    const at = e.agentId === undefined ? Promise.all([$.session.id(), $.clock.now(), $.session.model()]).catch(() => undefined) : undefined // asked now, awaited after: the request does not wait for it
    const r = yield* next(e)
    const t = await at
    if (t !== undefined) {
      stepAt = { id: t[0], turn: e.turnId, at: t[1], model: t[2] }
      const ttl = r.usage ? lifetimeOf(r.usage) : undefined
      if (ttl !== undefined) ttlOf.set(t[0], ttl)
    }
    return r
  })

  on('turn.complete', async ($, e, next) => {
    if (e.agentId !== undefined) {
      running.delete(e.agentId)
      try {
        ended.set(e.agentId, await $.clock.now())
      } catch {}
    }
    // roadmap 25: the main agent's turn, an interrupted one too (the owner's message is in the file already); a subagent's file is taken by the
    // next turn of the main agent. Never awaited: the reply is out, nobody waits for the index. An index that cannot be used is told elsewhere.
    if (e.agentId === undefined && isIndexEachTurn && !indexProblem) void indexTurn($, python, turnIndex).catch(() => {})
    // a subagent's turn or one that cost nothing (interrupted, API error) does not move the cache clock
    if (e.agentId === undefined && e.usage !== undefined) {
      await guarded($, 'turn.complete', async () => {
        // an armed picker never outlives a turn
        await disarm($)
        const [id, now, usage, model] = await Promise.all([$.session.id(), $.clock.now(), $.session.usage(), $.session.model()])
        const step = stepAt?.turn === e.turnId ? stepAt : undefined
        const prev = (await $.store.get(`turn:${id}`)) as { at: number | null; ttl?: number } | undefined
        await $.store.set(`turn:${id}`, { at: step?.at ?? now, tokens: usage.context.tokens ?? null, ttl: ttlOf.get(id) ?? prev?.ttl, model: step?.model ?? model })
        await pruneTurns($)
        await refresh($, python)
        if (!prev?.at) void refreshInfo($, python) // the first reply of a chat (a new worker's): only now has its transcript a call for the savings to read
      })
    }

    return next(e)
  })

  on('command.run', { command: 'al-band' }, async ($, e) => {
    const isOff = e.args.trim() === 'off'
    const isOk = await guarded($, 'al-band', async () => {
      await refresh($, python)
      const id = await $.session.id()
      await update($, hiddenId, () => (isOff ? id : ''))
    })

    return { text: !isOk ? T.cgBandFailed : isOff ? T.cgBandOff : T.cgBandOn }
  })

  on('command.run', { command: 'al-health' }, async $ => {
    try {
      const mem = await memoryFiles($)
      const dir = autoMemDir(mem)
      // the root, as recall scopes by it: this is what «в этом проекте» means
      const root = await $.session.root()
      const [{ version }, index, files, lastError] = await Promise.all([
        $.session.version(),
        runCg($, python, ['--follow-job', 'status', `--cwd=${root}`]).catch((err: Error) => err.message),
        dir === null ? [] : $.fs.list(dir),
        $.store.get('lastError'),
      ])
      const facts = files.filter(f => f.name.endsWith('.md') && f.name !== 'MEMORY.md').length
      const memory = dir === null ? null : { dir, facts, tokens: autoMemTokens(mem) }
      const embedCmd = `& "${python}" "${$.plugin.root}/scripts/cg.py" --lang ${language()} embed --model ${embedModel} --max-seconds 100000`
      const counts = await sumCounts($)
      const ok = await usable($, lessonList) // what reaches a chat: a held item is not counted
      const lessons = { count: ok.filter(l => !l.global).length, shown: counts.shown ?? 0, chars: counts.chars ?? 0, stopped: counts.stopped ?? 0, isOn: isLessonsOn }
      const rules = { global: ok.filter(l => l.global).length, tokens: sectionTokens(await rulesOf($, lessonList)) } // what this computer's chats get
      if (homeDir !== undefined) settingsFile = await settingsFileOf($, homeDir) // after the status run, which may have moved the folder
      const agents = await agentsLoad($, python).catch(() => undefined) // a failure leaves the line out: the rest of the report stands
      return {
        text: [...healthLines({ version, index, memory, root, embedCmd, lastError: lastError as LastError | undefined, syncDir, compression, settingsFile, shareCipher, lessons, rules, homeNotes: typeof index === 'string' ? [] : (index.home_notes as string[] | undefined) }), ...(agents ? [T.agentsHealth(agents.engine ?? {})] : [])].join('\n'),
      }
    } catch (err) {
      return await failedCmd($, 'al-health', err)
    }
  })

  on('command.run', { command: 'al-index' }, async ($, e) => {
    try {
      const [word, ...rest] = e.args.trim().split(/\s+/)
      if (word === 'forget') return { text: await forgetFrom($, python, rest) }
      if (e.args.trim() === 'rebuild' && !(await ownerTyped($, e))) return { text: T.cmdDeclined }
      const i = await runCg($, python, ['index', ...(e.args.trim() === 'rebuild' ? ['--rebuild'] : [])], 600_000)
      await indexErrors($, 'al-index', i.errors as IndexError[], true)
      void refreshInfo($, python)
      return { text: T.cgIndexDone(i) }
    } catch (err) {
      return await failedCmd($, 'al-index', err)
    }
  })

  on('command.run', { command: 'al-sync' }, async ($, e) => {
    const { why } = await freshSettings($, homeDir, options, apply)
    if (why) await fail($, 'settings', why) // the sync goes on: cg.py stops on the same file and says so
    if (syncDir === '') return { text: T.cgSyncOff }
    const skip = skipArgs(e.args)
    if (skip === null) return { text: T.cgSyncSkipUsage }
    if (skip.length && !(await ownerTyped($, e))) return { text: T.cmdDeclined } // the batches skipped are never read
    try {
      const r = await runSync($, python, syncDir, embedModel, shareCipher, skip)
      lessonList = await reloadLessons($, python, lessonList) // the other computer's lessons, if it brought any
      void refreshInfo($, python)
      if (r.errors.length) {
        // the reply lists them all; the toast and /al-health keep the first one for when the reply has scrolled away
        toast($, T.syncErrors(r.errors.length))
        await noteError($, 'al-sync', r.errors[0]!.error)
      }
      return { text: syncReport(r).join('\n') }
    } catch (err) {
      return await failedCmd($, 'al-sync', err)
    }
  })

  // on, join and off open windows in the Python process (the recovery code, the questions), and the owner's time in them counts. The host
  // cuts a process.run at 10 minutes (1_800_000 is refused outright), so cg.py keeps its own waits near 190 s of locks and 120 s of push
  // (ENCRYPT_WAITS, ENCRYPT_PUSH_SECONDS); a run cut all the same is safe to repeat. The state asks nothing.
  on('command.run', { command: 'al-encrypt' }, async ($, e) => {
    // a chat that was not reloaded after the settings were edited holds the old ciphers, and the flags below would turn the index back: the file as it is now decides
    const fresh = await freshSettings($, homeDir, options, apply)
    settingsFile = fresh.file ?? settingsFile
    if (fresh.why) await fail($, 'settings', fresh.why)
    const args = encryptArgs(e.args, syncDir, shareCipher, indexCipher, embedModel)
    if (args === null) return { text: T.cgEncryptUsage }
    const isState = args[1] === 'status'
    // off takes the encryption off the index and stops the sync here; on and join change the key of the index and the share
    if (!isState && !(await ownerTyped($, e))) return { text: T.cmdDeclined }
    try {
      if (!isState) toast($, T.encryptWindow)
      const r = await runCg($, python, args, isState ? 120_000 : 600_000)
      if (!isState) void refreshInfo($, python)
      return { text: isState ? encryptHealth(r as unknown as EncryptStatus, shareCipher).join('\n') : encryptReply(r as unknown as EncryptResult) }
    } catch (err) {
      // cut at the time limit: not "Python did not start" (what runCg says of any failure of the process), but what to do
      if (isState || !isTimeout(message(err))) return await failedCmd($, 'al-encrypt', err)
      const cut = T.encryptTimeout(args[1]!)
      await fail($, 'al-encrypt', cut)
      return { text: `al-encrypt ${args[1]}: ${cut}` }
    }
  })

  // Without a path a window asks for the folder (and a Yes/No box about the old copy), so the owner's time counts: the same 10 minutes as encrypt.
  // A refusal (not a local disk, no space, a merge not done yet, busy) is what the owner must act on, so it is in the reply, not in a toast alone.
  on('command.run', { command: 'al-index-dir' }, async ($, e) => {
    // with a path the index moves at once; without one cg.py's window asks the owner for the folder
    if (indexDirArgs(e.args).length > 1 && !(await ownerTyped($, e))) return { text: T.cmdDeclined }
    try {
      if (indexDirArgs(e.args).length === 1) toast($, T.indexDirWindow) // only the run without a path opens the window
      const r = (await runCg($, python, indexDirArgs(e.args), 600_000)) as unknown as IndexDirResult
      void refreshInfo($, python)
      return { text: indexDirReply(r) }
    } catch (err) {
      const cut = isTimeout(message(err)) ? T.indexDirTimeout : undefined
      await fail($, 'al-index-dir', cut ?? err)
      return { text: indexDirRefusal(cut ?? message(err)) }
    }
  })

  on('command.run', { command: 'al-cleanup' }, async ($, e) => {
    const args = cleanupArgs(e.args)
    if (!args) return { text: T.cgCleanupUsage }
    if (args[1] === 'on' && !(await ownerTyped($, e))) return { text: T.cmdDeclined } // removes old chats from then on
    try {
      return { text: cleanupReply((await runCg($, python, args, 60_000)) as unknown as CleanupResult) }
    } catch (err) {
      return await failedCmd($, 'al-cleanup', err)
    }
  })

  on('command.run', { command: 'al-stats' }, async ($, e) => {
    const share = shareArg(e.args)
    if (share === null) return { text: T.shareUsage }
    if (share) {
      try {
        return { text: await runShare($, python, share.days, share.installed) }
      } catch (err) {
        return await failedCmd($, 'al-stats', err)
      }
    }
    const days = Number(e.args.trim() || 7)
    if (!Number.isInteger(days) || days < 1) return { text: T.cgStatsDays }
    try {
      return { text: await runStats($, python, days, compression) }
    } catch (err) {
      return await failedCmd($, 'al-stats', err)
    }
  })

  on('tool.call', { tool: 'mcp__alethite__recall' }, ($, e) =>
    served($, 'recall', async () => {
      const input = e as unknown as { query: string; also?: unknown; scope?: string; limit?: number }
      if (typeof input.query !== 'string' || !input.query.trim()) throw new Error(T.noQuery) // the schema asks for it, but nothing makes the model obey
      // the root, not cwd(): a shell `cd` into a subfolder moves cwd but not the project the conversations are filed under
      const root = await $.session.root()
      // what Python leaves out before the limit, so that a held lesson takes no place of a hit: the held keys of the list, the keys of
      // lessons judged only after a search, and single records of an open share still held (by rowid, text and conv: a copy of ours stays)
      const keys = new Set<string>()
      let seenHits!: { list: Lesson[]; shown: Hit[] }
      let vector = 'ok'
      for (let run = 1; ; run++) {
        const kept = lessonList
        const listed: string[] = []
        // a held lesson of an open share in the list goes by its record as well: a copy of ours at that key is no held lesson
        for (const l of await heldLessons($, kept))
          if (l.open === true && isPassable(rowOf(l), ROW_FORM)) listed.push(rowOf(l))
          else keys.add(lessonKey(l)) // a row that cannot be named goes by its key, as before
        const remembered: string[] = []
        for (const [id, l] of openHeld)
          if ((await usable($, [{ ...l, open: true }])).length) openHeld.delete(id) // the owner said Yes meanwhile
          else remembered.push(rowOf({ ...l, id }))
        // once each, the remembered last: the newest end, which argv keeps, holds the rows a re-run is for
        const rows = [...new Set([...listed, ...remembered].reverse())].reverse()
        // a re-run does not read the transcripts again, and after a first run without vectors it does not wait on Ollama again
        const again = run === 1 ? [] : ['--no-update', ...(vector === 'ok' ? [] : ['--words-only'])]
        // what reaches Python (fitHide cuts): a held hit that was not passed must still give its place back
        const passedKeys = new Set(fitHide([...keys]))
        const passedRows = new Set(fitHide(rows, ROW_FORM))
        let r
        try {
          r = await runCg($, python, [...recallArgs(input, root, embedModel, compression, [...keys], rows), ...again])
        } catch (err) {
          if (run === 1) throw err
          break // a re-run that fails leaves the result of the run before, held lessons already out
        }
        if (vector === 'ok' && r.vector !== 'ok') vector = String(r.vector) // the first cause; the runs after it search the words only
        for (const g of (r.gone as string[] | undefined) ?? []) {
          // no longer that record: it hides nothing (only the entry of that very row, text and conv: a stale list row names another)
          const id = Number(g.split(':')[0])
          const l = openHeld.get(id)
          if (l && rowOf({ ...l, id }) === g) openHeld.delete(id)
        }
        // a transcript that stays unreadable would toast on every search: once per load, as the vector search below
        if (!isIndexToasted && (r.errors as IndexError[]).length) {
          isIndexToasted = true
          await indexErrors($, 'recall', r.errors as IndexError[], true)
        }
        // a rule of the other computer that is declined or unanswered must not reach the model through a search either
        seenHits = await shownLessons($, python, kept, r.hits as Hit[], h => h)
        if (seenHits.list !== kept) lessonList = seenHits.list // a re-read: one that came meanwhile from elsewhere is not put back to an older list
        // a lesson judged only here (new since the last read, or from an open share) still took a place of the limit: once more without it,
        // three runs at most (each one may bring the next such lesson); an open one is remembered, so the next search leaves it out at once
        // one argv drops anyway is no reason to search again
        let isMore = false
        for (const h of (r.hits as Hit[]).filter(h => !seenHits.shown.includes(h))) {
          const row = h.open === true ? rowOf(h) : undefined
          if (row !== undefined && isPassable(row, ROW_FORM)) {
            if (!passedRows.has(row)) {
              const id = Number(h.id)
              openHeld.delete(id) // to the newest end, which argv keeps
              openHeld.set(id, { conv: h.conv, pos: h.pos, hash: String(h.hash) })
              if (openHeld.size > OPEN_HELD_MAX) openHeld.delete(openHeld.keys().next().value!) // the oldest goes
              isMore = true
            }
          } else if (!passedKeys.has(lessonKey(h)) && isPassable(lessonKey(h))) {
            keys.delete(lessonKey(h))
            keys.add(lessonKey(h)) // a row that cannot be named goes by its key, at the newest end
            isMore = true
          }
        }
        if (!isMore || run === 3) break
      }
      const hits = formatHits(seenHits.shown, input.query, input.scope ?? 'project')
      if (vector === 'ok') return hits
      // only the words were searched: the model reads why every time; the owner gets a toast once per load, and /al-health keeps
      // that cause without it pushing out every later error (the first run's cause: a re-run after it searched the words only on purpose)
      const off = T.vectorOff(vector)
      if (!isVectorToasted) {
        isVectorToasted = true // before the await: two searches at once must not both toast
        toast($, off)
        await noteError($, 'recall', off)
      }
      return `${hits}\n${off}`
    }),
  )

  on('tool.call', { tool: 'mcp__alethite__recall_more' }, ($, e) =>
    served($, 'recall_more', async () => {
      const input = e as unknown as { conv: unknown; pos: unknown; scope?: string }
      const rows = (await runCg($, python, expandArgs(input, await $.session.root(), compression))).rows as Row[]
      const kept = lessonList
      const seenRows = await shownLessons($, python, kept, rows, row => ({ conv: String(input.conv), pos: row.pos })) // a held rule is no neighbour row either
      if (seenRows.list !== kept) lessonList = seenRows.list // a re-read: one that came meanwhile from elsewhere is not put back to an older list
      return formatRows(seenRows.shown)
    }),
  )

  const deniedBy = (v: Verdict) => ({ deny: T.runDenied(v.reason ?? '') })
  const refusalOf = (said: Said) => ({ deny: typeof said === 'object' ? T.runOther(said.words) : said === 'no' ? T.runDeclined : T.runUnanswered })

  on('tool.call', { tool: 'mcp__alethite__lesson_save' }, ($, e, next) =>
    served($, 'lesson_save', async () => {
      const input = e as unknown as Record<string, unknown>
      // how wide the trigger is, before the owner is asked: a too wide one saves nothing. A count that fails says nothing and saves as before
      let width: { commands?: number; chats?: number; wide?: boolean; partial?: boolean; example?: string | null } = {}
      if (typeof input.trigger === 'string' && input.trigger.trim()) {
        const args = ['lesson-width', ...lessonSaveArgs(input, await $.session.root(), embedModel).slice(1)]
        width = await runCg($, python, args, 15_000).then(r => r as typeof width, () => ({})) // cg.py stops counting after 5 s
        if (width.wide) return T.lessonTooWide(width.commands!, width.chats!, width.partial === true, fenced(oneLine(width.example ?? '')))
      }
      const howWide = width.commands !== undefined && (width.commands > 0 || !width.partial) ? ` ${T.lessonWidth(width.commands, width.chats!, width.partial === true)}` : ''
      // tool.call runs ahead of the permission check, so the owner is asked here; where the session asks about no command (bypass), the main chat's lesson and rule
      // are saved unasked: it could write them into CLAUDE.md as well. A subagent reads pages and files nobody checked: it asks each time.
      const isFree = input.agentId === undefined && (await allowsAll($))
      let cost: number | undefined // of a rule saved unasked, for the notice
      // without a fix there is no rule to ask about: cg.py refuses it, and the model reads why
      if (input.scope === 'all' && typeof input.fix === 'string' && input.fix.trim()) {
        if (isFree) cost = ruleCost([], input.fix).rule
        const said = isFree ? 'yes' : await ruleYes($, lessonList, input.fix, fenced(lessonPreview(input))) // the whole lesson, as for one of the project
        if (said !== 'yes') return typeof said === 'object' ? T.lessonOther(said.words) : T.ruleDeclined
      } else if (input.scope !== 'all') {
        // a subagent's session id is the main chat's: the owner's "this chat" is not for it
        const said = isFree ? 'yes' : await ownerAllows($, input.agentId === undefined ? { kind: 'lesson' } : null, T.lessonAsk(fenced(lessonPreview(input))))
        if (said !== 'yes') return typeof said === 'object' ? T.lessonOther(said.words) : said === 'no' ? T.lessonDeclined : T.lessonUnanswered
      } // a rule with no fix: cg.py refuses it unasked
      if ((next.signal as AbortSignal | undefined)?.aborted) return T.runInterrupted // Esc while the question was open: a yes after it saves nothing
      const r = await runCg($, python, lessonSaveArgs(input, await $.session.root(), embedModel))
      const { list, stale } = await afterSave($, python, lessonList, Boolean(r.new) && input.scope === 'all')
      lessonList = list
      if (!r.new && (isFree || !(await acceptHeld($, list, String(r.text))))) return T.lessonKnown // unasked accepts nothing the owner said No to, or was not asked about yet
      if (input.scope === 'all') {
        const g = { isOn: isLessonsOn, stale, cost }
        toast($, T.lessonToast(oneLine(String(r.text)), g))
        return T.lessonSaved(String(r.text), g) + howWide
      }
      toast($, T.lessonToast(oneLine(String(r.text))))
      return T.lessonSaved(String(r.text)) + howWide
    }, T.lessonSaveFailed),
  )

  on('tool.call', { tool: 'mcp__alethite__background_run' }, async ($, e, next) => {
    const input = e as unknown as { agentId?: string; name?: unknown; command?: unknown; cwd?: unknown; status_file?: unknown; if_cold?: unknown; report?: unknown; expected_minutes?: unknown }
    if (input.agentId !== undefined) return { deny: T.bgSubagent }
    const id = await $.session.id()
    const { name, if_cold: ifCold, report = 'end', expected_minutes: minutes } = input
    const command = typeof input.command === 'string' ? input.command.trim() : input.command // what the owner sees is what runs
    if (typeof name !== 'string' || !name.trim() || typeof command !== 'string' || !command || (ifCold !== 'show' && ifCold !== 'new_worker')) return { deny: T.bgBadInput }
    if ((report !== 'now' && report !== 'end') || (minutes !== undefined && (typeof minutes !== 'number' || !(minutes > 0 && minutes < Infinity)))) return { deny: T.bgBadInput }
    if (/[\r\n]/.test(command)) return { deny: T.bgOneLine } // cmd.exe stops at the first line break, with code 0
    const statusFile = typeof input.status_file === 'string' && input.status_file ? input.status_file : undefined
    let cwd: string
    try {
      cwd = typeof input.cwd === 'string' && input.cwd ? input.cwd : await $.session.cwd()
    } catch (err) {
      await fail($, 'background_run', err)
      return { deny: message(err) }
    }
    if (/^[\\/]{2}/.test(cwd)) return { deny: T.bgUncCwd(askLine(cwd)) } // cmd.exe would run in C:\Windows
    // the terminal's guard does not see this run; it skips what stands in '...' or backticks, and to cmd.exe these are letters
    for (const line of new Set([command, command.replace(/['`]/g, ' ')])) {
      const owners = await ownerRefusal($, line, settingsFile, homeDir)
      if (owners !== undefined) return { deny: owners }
    }
    const says = await commandSays($, command)
    if (says.decision === 'deny') return deniedBy(says)
    const reads = statusFile === undefined ? undefined : await engineSays($, 'Read', { file_path: statusFile }).catch(() => undefined) // the mod reads it itself
    if (reads?.decision === 'deny') return deniedBy(reads)
    const isAllowed = says.decision === 'allow'
    const q = bgQuestion(name, command, cwd, statusFile, ifCold, isAllowed)
    if ('deny' in q) return q
    if (!isAllowed) {
      const said = await ownerAllows($, { kind: 'bg', command, cwd, name, statusFile, ifCold, report }, q.ask).catch(() => 'none' as const)
      if (said !== 'yes') return refusalOf(said)
    }
    if ((next.signal as AbortSignal | undefined)?.aborted) return { deny: T.runInterrupted } // Esc while the question was open: a yes after it starts nothing
    return served($, 'background_run', async () => {
      // read after the owner's answer, which may take minutes: a chain told and removed meanwhile must not be told again from a stale record
      const old = (await $.store.get(`bg:${id}`)) as BgChain | undefined
      let oldQueue: BgQueue | undefined
      if (isChain(old)) oldQueue = await readQueue($, old.chain).catch(() => undefined)
      // a closed chain is over: the new run starts a chain of its own; any other (even one that cannot be read) is joined, Python decides
      const join = isChain(old) && !oldQueue?.closed ? [`--chain=${old.chain}`] : []
      const args = ['bg-start', `--session=${id}`, `--name=${name}`, `--cwd=${cwd}`, `--if-cold=${ifCold}`, `--command=${command}`, `--report=${report}`, ...(statusFile ? [`--status-file=${statusFile}`] : []), ...(minutes !== undefined ? [`--expected-minutes=${minutes}`] : []), ...join]
      const r = await runCg($, python, args, 60_000) // the wrapper may take 20 s to start and wait 15 s for its lock, besides Python's own start
      const now = await $.clock.now()
      chainAlive.set(String(r.chain), !r.stopped)
      let notes = ''
      if (isChain(old) && r.chain !== old.chain) {
        // the old chain was over (it may have closed since we looked): what it never told goes in this answer, and a wait holding it must not tell it again
        const q = (await readQueue($, old.chain).catch(() => undefined)) ?? oldQueue
        const jobs = q ? readyAll(q, old.delivered, false) : [] // over: the "end" ones are ready too
        notes = jobs.map(j => `\n${jobNote(j, now)}`).join('')
        await dropWait($, `bg:${id}`, jobs.map(j => j.id))
        await $.store.delete(`bg:${id}`)
      }
      if (!isChain(old) || r.chain !== old.chain) await $.store.set(`bg:${id}`, { chain: r.chain, delivered: [] })
      await guarded($, 'bg', () => watchBg($)) // the run has started: a failed first look is the next tick's to report
      return (r.stopped ? T.bgQueuedStopped(name, Number(r.position), String(r.log)) : r.queued ? T.bgQueued(name, Number(r.position), String(r.log)) : T.bgStarted(name, String(r.log))) + notes
    }, msg => msg)
  })

  on('tool.call', { tool: 'mcp__alethite__worker_later' }, async ($, e, next) => {
    const input = e as unknown as { agentId?: string; at?: unknown; model?: unknown; note?: unknown; cancel?: unknown }
    if (input.agentId !== undefined) return { deny: T.laterSubagent }
    const { at: asked, model, note, cancel } = input
    try {
      const id = await $.session.id()
      const rec = (await $.store.get(`delayed:${id}`)) as { by?: unknown } | undefined
      if (rec !== undefined && rec.by !== 'agent') return { deny: T.laterOwners } // the owner's wait is not ours to set, move or cancel
      if (cancel === true) {
        if (rec === undefined) return { result: T.laterNone }
        await $.store.delete(`delayed:${id}`)
        await update($, delayedAt, () => null)
        return { result: T.laterCancelled }
      }
      if (typeof note !== 'string' || !note.replace(HIDDEN, '').trim() || (model !== undefined && model !== 'opus' && model !== 'sonnet')) return { deny: T.laterBadInput }
      const now = await $.clock.now()
      let at: number | undefined
      if (asked === 'after_reset') {
        await refresh($, python)
        at = delayTimes((await read($, snap))?.limits ?? [], now)[0]
        if (at === undefined) return { deny: T.laterNoReset }
        if (at > now + 8 * 86_400_000) return { deny: T.laterBadTime } // a stored reading can be stale: the same cap as an exact time
      } else {
        at = typeof asked === 'string' ? Date.parse(asked) : NaN
        if (!(at > now && at <= now + 8 * 86_400_000)) return { deny: T.laterBadTime }
      }
      const says = await engineSays($, 'mcp__alethite__worker_later', { at: asked, note, ...(model ? { model } : {}) }).catch((): Verdict => ({ decision: 'ask' }))
      if (says.decision === 'deny') return deniedBy(says)
      if (says.decision !== 'allow') {
        // the note goes later as the owner's own message: the owner reads all of it now, each time
        const long = overLong([['note', note, NOTE_MAX]])
        if (long) return { deny: T.askTooLong(long[0], lengthOf(long[1]), long[2]) }
        const said = await ownerAllows($, null, T.laterAsk(askBlock(note), when(new Date(at).toISOString(), now), model))
        if (said !== 'yes') return refusalOf(said)
      }
      if ((next.signal as AbortSignal | undefined)?.aborted) return { deny: T.runInterrupted } // Esc while the question was open: a yes after it sets nothing
      // the answer may come minutes later: a wait the owner or a finished run set meanwhile stays, and a time gone by is not set
      const [cur, after] = await Promise.all([$.store.get(`delayed:${id}`) as Promise<{ by?: unknown } | undefined>, $.clock.now()])
      if (cur !== undefined && cur.by !== 'agent') return { deny: T.laterOwners }
      if (!(at > after)) return { deny: T.laterBadTime }
      // the question showed a character that shows nothing as its code: none goes out in the owner's message
      await $.store.set(`delayed:${id}`, { at, ...(model ? { model } : {}), text: note.replace(HIDDEN, ''), by: 'agent' })
      await update($, delayedAt, () => at!)
      return { result: T.laterSet(when(new Date(at).toISOString(), now)) }
    } catch (err) {
      await fail($, 'worker_later', err)
      return { deny: message(err) }
    }
  })

  on('tool.call', { tool: 'mcp__alethite__background_queue' }, async ($, e) => {
    const input = e as unknown as { agentId?: string; action?: unknown; order?: unknown; n?: unknown }
    if (input.agentId !== undefined) return { deny: T.bgSubagent }
    const a = input.action === 'list' ? { action: 'list' as const } : input.action === 'order' ? { action: 'order' as const, nums: Array.isArray(input.order) ? (input.order as unknown[]).map(Number) : [] } : input.action === 'remove' ? { action: 'remove' as const, n: Number(input.n) } : null
    if (!a) return { deny: T.bgQueueBadAction }
    return served($, 'background_queue', () => bgQueueDo($, python, a, 'model'), msg => msg)
  })

  on('command.run', { command: 'al-bg' }, async ($, e) => {
    const a = bgArg(e.args)
    if (a === null) return { text: T.cgBgUsage }
    if ((a.action === 'remove' || a.action === 'resume') && !(await ownerTyped($, e))) return { text: T.cmdDeclined }
    try {
      return { text: await bgQueueDo($, python, a) }
    } catch (err) {
      return await failedCmd($, 'al-bg', err)
    }
  })

  on('command.run', { command: 'al-agents' }, async ($, e) => {
    const a = agentsArg(e.args)
    if (a === null) return { text: T.agentsUsage }
    // every verb but these writes a setting: where the agents' tasks and code go (url, external, openrouter), and how long they run
    if (a.verb !== 'status' && a.verb !== 'check' && a.verb !== 'key' && !(await ownerTyped($, e))) return { text: T.cmdDeclined }
    try {
      const root = await $.session.root()
      if (a.verb === 'status') return { text: agentsStatusText(await agentsLoad($, python)) }
      if (a.verb === 'check') {
        const rep = await runCg($, python, ['agents-check', '--cwd', root], 600_000) // python's own budget (agents.CHECK_SECONDS, 540 s) ends first
        const text = String(rep.report ?? '')
        if (!hasRecommendation(rep)) return { text }
        // read whatever ok says: a failed OpenRouter probe still names free models
        const now = await agentsLoad($, python).catch(() => agentsInfo)
        const answer = await $.ui.ask(writeQuestion(rep.recommend as Record<string, any>, now), [T.agentsWriteYes, T.ruleAskNo]).catch(() => undefined)
        if (answer !== T.agentsWriteYes) return { text }
        await runCg($, python, ['agents-write', '--rec', JSON.stringify(rep.recommend)])
        return { text: `${text}\n${T.agentsWritten}` }
      }
      if (a.verb === 'key') {
        const r = await runCg($, python, ['agents-key'], 600_000) // a window: the owner's time counts, the key never comes back
        return { text: r.saved === true ? T.agentsKeySaved : T.agentsKeyNotSaved }
      }
      if (a.verb === 'external') {
        const r = await runCg($, python, ['agents-external', '--cwd', root, a.value === 'on' ? '--on' : '--off'])
        return { text: T.agentsExternalSet(r.external === true) }
      }
      const ttl = a.verb !== 'minutes' ? undefined : (ttlOf.get(await $.session.id()) ?? ((await $.store.get(`turn:${await $.session.id()}`)) as { ttl?: number } | undefined)?.ttl)
      const r = await runCg($, python, ['agents-set', `--${a.verb}`, a.value!, ...(ttl !== undefined && ttl < CACHE_MS ? ['--short-cache'] : [])])
      return { text: typeof r.warning === 'string' ? `${T.agentsSetDone}\n${r.warning}` : T.agentsSetDone }
    } catch (err) {
      return await failedCmd($, 'al-agents', new Error(message(err).replace(/^\w*(Error|Exception|Broken): /, ''))) // the reason cg.py gives, without the Python class
    } finally {
      if (a.verb !== 'status') await agentsLoad($, python).catch(() => undefined) // what a verb changed: the band and the status read it
    }
  })

  // The cheap agent: cg.py agents-run through $.process.spawn, with no limit of ours (the engine stops itself at maxMinutes, cg.py kills it a minute later).
  // Leaving the loop (an interrupted turn, an unloaded mod) kills the child, so the row goes in `finally` whatever happens.
  on('tool.call', { tool: 'mcp__alethite__cheap_agent' }, async ($, e, next) => {
    const input = e as unknown as { agentId?: string; role?: unknown; task?: unknown; commands?: unknown; backend?: unknown }
    if (input.agentId !== undefined) return { deny: T.agentsSubagent }
    const { role, task, backend = 'auto' } = input
    let { commands = [] } = input
    if ((role !== 'scout' && role !== 'coder') || typeof task !== 'string' || !task.trim() || !Array.isArray(commands) || commands.some(c => typeof c !== 'string') || (backend !== 'auto' && backend !== 'ollama' && backend !== 'openrouter')) return { deny: T.agentsBadInput }
    commands = (commands as string[]).filter(c => c.trim()) // a blank one is no command: the engine refuses it, and it must not buy the "this chat" grant
    // read anew: a model named in settings.json by hand a moment ago is asked about as what it is
    const known = backend === 'ollama' ? undefined : await agentsLoad($, python).catch(() => agentsInfo) // a failure keeps what was said last
    const or = known?.openrouter
    // the paid model, '?' when nothing says whether there is one: it goes into the question and into the grant, so a yes for a free run covers no other
    const paid = backend !== 'ollama' && !known ? '?' : or?.on === true && or.paid?.[role] === true ? or[role] : undefined
    for (const c of role === 'coder' ? (commands as string[]) : []) {
      const owners = await ownerRefusal($, c, settingsFile, homeDir)
      if (owners !== undefined) return { deny: owners }
    }
    // a coder's commands are judged as the terminal's: all allowed, and its edits too, no question; a scout only reads. A paid model is still asked about, and a
    // project whose files may go to an external AI
    const says = role === 'coder' ? await Promise.all((commands as string[]).map(c => commandSays($, c))) : []
    const denied = says.find(v => v.decision === 'deny')
    if (denied) return deniedBy(denied)
    const edits = async () => (await engineSays($, 'Write', { file_path: `${await $.session.root()}/alethite-probe.txt`, content: '' }).catch(() => undefined))?.decision === 'allow'
    const isAllowed = paid === undefined && (known ?? agentsInfo)?.external === false && (role === 'scout' ? await allowsAll($) : says.length > 0 && says.every(v => v.decision === 'allow') && (await edits()))
    const q = agentQuestion(role, backend, task, commands as string[], paid, isAllowed)
    if ('deny' in q) return q
    if (!isAllowed) {
      const said = await ownerAllows($, role === 'coder' && !(commands as string[]).length ? null : { kind: role, backend, commands: commands as string[], paid }, q.ask).catch(() => 'none' as const)
      if (said !== 'yes') return refusalOf(said)
    }
    const signal = next.signal as AbortSignal | undefined
    if (signal?.aborted) return { deny: T.runInterrupted } // Esc while the question was open: a yes after it starts nothing
    let refusal: string | undefined // what the engine or cg.py said no with: not a failure, so no toast and nothing for /al-health
    const out = await served($, 'cheap_agent', async () => {
      const root = await $.session.root()
      const info = agentsInfo ?? (await agentsLoad($, python).catch(() => undefined))
      const now = await $.clock.now()
      const id = ++agentRunSeq
      // shortcut: the row shows the model of the backend most likely used (`auto` tries Ollama first); the real choice is Python's pick, and the engine's result names the one used
      await update($, agentRun, () => ({ id, role, model: agentModel(info, role, backend), startedAt: now, step: 0, of: 30, limitMs: (info?.maxMinutes ?? 45) * 60_000 }) as AgentRun)
      let result: Record<string, unknown> | undefined
      let stderr = ''
      let changed: unknown // the files the last progress line named: all there is when no result comes
      const noResult = () => ({ error: role === 'coder' ? `${T.agentsNoResult} ${T.agentsLookDiff}` : T.agentsNoResult, filesChanged: changed })
      const take = async (line: string) => {
        const j = parseJson(line)
        const p = j?.progress as { step?: unknown; of?: unknown; filesChanged?: unknown } | undefined
        changed = p?.filesChanged ?? changed
        if (p && typeof p.step === 'number' && typeof p.of === 'number') await update($, agentRun, r => (r && r.id === id ? { ...r, step: p.step as number, of: p.of as number } : r))
        else if (j && !('progress' in j)) result = j // a progress line of odd shape is no result
      }
      if (isPythonScript(python)) throw new Error(T.pythonScript(python))
      try {
        const child = $.process.spawn({ argv: [python, `${$.plugin.root}/scripts/cg.py`, '--lang', language(), 'agents-run', '--cwd', root], input: JSON.stringify({ role, task, commands, backend }) })
        let rest = ''
        await drain(child, signal, async ({ stream, text }) => {
          if (stream === 'stderr') {
            stderr = lastChars(stderr + text, 300)
            return
          }
          const f = feed(rest, text)
          rest = f.rest
          for (const line of f.lines) await take(line)
        })
        if (rest.trim() && !signal?.aborted) await take(rest)
      } finally {
        await update($, agentRun, r => (r && r.id === id ? null : r))
        void guarded($, 'agents', () => agentsLoad($, python)) // today's requests moved
      }
      if (signal?.aborted) return (refusal = agentRefusalText(noResult())) // the owner stopped it: not an error
      if (result === undefined) throw new Error([agentRefusalText(noResult()), stderr.trim()].filter(Boolean).join(' '))
      if (result.ok !== true) return (refusal = agentRefusalText(result))
      return agentResultText(result)
    }, msg => msg)
    return refusal !== undefined ? { deny: refusal } : out
  })

  // The sandbox of alethite:tester: cg.py sandbox-*. Nothing leaves the computer and nothing is written outside the copy; the owner is
  // asked once per project where to put it, unless `sandboxDir` of the settings names a folder (cg.py knows both).
  // By the project asked for, the last copy made for it and who got it (the main chat has no id); after a reload nothing is known.
  const sandboxes = new Map<string, { copy: string; state: string; agent?: string }>()
  on('tool.call', { tool: 'mcp__alethite__sandbox' }, async ($, e, next) => {
    const input = e as unknown as { agentId?: string; project?: unknown; packages?: unknown; base?: unknown; copy?: unknown; command?: unknown; stdin?: unknown; cwd?: unknown; seconds?: unknown; state?: unknown }
    const { agentId, packages, base, copy, command, stdin, cwd } = input
    const ask = (name: string, task: object, timeoutMs?: number) => runCg($, python, [name], timeoutMs, JSON.stringify(task))
    try {
      if (copy === undefined) {
        if (command !== undefined || input.state === true) return { deny: T.sandboxBadInput }
        const project = typeof input.project === 'string' && input.project ? input.project : await $.session.root()
        const held = sandboxes.get(project)
        // `take` frees the sandbox of a run that is over without the 15 minutes: its agent has ended, or it asks again itself
        const isOver = held && (held.agent === agentId || (held.agent !== undefined && ended.has(held.agent) && !running.has(held.agent)))
        const task = { project, packages, base, take: isOver ? held.copy : undefined }
        let r = await ask('sandbox-new', task, 600_000)
        if (typeof r.ask === 'string') {
          // a copy lets a command print the files, and no permission is asked for reading them: the owner says yes to the folder
          const top = r.project as string
          if (lengthOf(top) > 1000) return { deny: T.sandboxBadInput } // no question the owner cannot read whole
          const said = saidOf(await $.ui.ask(T.sandboxAsk(askBlock(top), r.ask), [T.sandboxAskYes, T.ruleAskNo]).catch(() => undefined), [T.sandboxAskYes])
          if (said !== 'yes') return refusalOf(said)
          if ((next.signal as AbortSignal | undefined)?.aborted) return { deny: T.runInterrupted }
          r = await ask('sandbox-new', { ...task, allow: true }, 600_000)
        }
        sandboxes.set(project, { copy: r.copy as string, state: r.state as string, agent: agentId })
        return { result: [`copy: ${r.copy}`, `files: ${r.files}`, `state: ${r.state}`, r.note].filter(Boolean).join('\n') }
      }
      if (input.state === true) {
        const made = [...sandboxes].find(([, s]) => s.copy === copy)
        if (!made) return { deny: T.sandboxUnknownCopy }
        const [project, { state }] = made
        const r = await ask('sandbox-state', { project, copy })
        const now = r.state as string
        return { result: [now === state ? T.sandboxSame(now) : T.sandboxChanged(state, now), r.touched === true ? T.sandboxTouched : ''].filter(Boolean).join('\n') }
      }
      if (typeof command !== 'string' || !command.trim()) return { deny: T.sandboxBadInput }
      const seconds = typeof input.seconds === 'number' ? Math.min(input.seconds, 600) : undefined
      // spawn, not runCg: $.process.run waits 600 s at most, less than a command of 600 s with the start around it; cg.py stops the engine itself
      if (isPythonScript(python)) throw new Error(T.pythonScript(python))
      const child = $.process.spawn({ argv: [python, `${$.plugin.root}/scripts/cg.py`, '--lang', language(), 'sandbox-run'], input: JSON.stringify({ copy, command, stdin, seconds, cwd }) })
      let out = ''
      let stderr = ''
      await drain(child, next.signal as AbortSignal | undefined, async ({ stream, text }) => {
        if (stream === 'stderr') stderr = lastChars(stderr + text, 300)
        else out += text
      })
      const json = parseJson(out)
      const r = parseCg({ exitCode: json && !json.error ? 0 : 1, stderr }, json)
      return { result: [`exit ${r.exit}${r.killed ? ` (${T.sandboxKilled})` : ''}`, 'stdout:', r.stdout, 'stderr:', r.stderr, ...(r.note ? [r.note] : [])].join('\n') }
    } catch (err) {
      if ((err as { warn?: boolean }).warn) toast($, message(err).split('\n')[0]!) // others have access: the owner is told each time
      return { deny: message(err) } // a refusal in words (busy, made anew) is no failure of the mod: no toast
    }
  })

  on('command.run', { command: 'al-job' }, async ($, e) => {
    const args = jobArgs(e.args)
    if (args === null) return { text: T.cgJobUsage }
    if ((args[1] === 'install' || args[1] === 'remove') && !(await ownerTyped($, e))) return { text: T.cmdDeclined } // a task of the computer's scheduler
    try {
      const r = await runCg($, python, args, 60_000)
      if (args[1] === 'install') return { text: T.cgJobOn(r.minutes as number) }
      if (args[1] === 'remove') return { text: T.cgJobOff }
      return { text: [r.off ? T.cgJobSwitchedOff : T.cgJobState(r.minutes as number | null), ...jobHealth(r.last as JobRun | null)].join('\n') }
    } catch (err) {
      return await failedCmd($, 'al-job', err)
    }
  })

  on('command.run', { command: 'al-lessons' }, async ($, e) => {
    const share = lessonShareArg(e.args)
    if (share === null) return { text: T.cgLessonsUsage }
    if (share !== undefined) {
      try {
        const shared = await shareLesson($, python, share)
        lessonList = shared.lessons
        return { text: shared.text }
      } catch (err) {
        return await failedCmd($, 'al-lessons', err)
      }
    }
    const cat = catalogArg(e.args)
    const sug = suggestArg(e.args)
    if (sug === null) return { text: T.cgLessonsUsage }
    if (sug) {
      try {
        const accepted = (await usable($, await lessonsOr($, python, lessonList))).filter(needsYes).map(l => l.id)
        const said = await suggestCmd($, { python, embedModel, catalogShown, suggestShown, accepted }, e, sug)
        return typeof said === 'string' ? { text: said } : said
      } catch (err) {
        return await failedCmd($, 'al-lessons', err)
      }
    }
    if (cat === null) return { text: T.cgLessonsUsage }
    if (cat) {
      try {
        const c = { python, embedModel, catalogShown, suggestShown }
        if (cat.verb === 'catalog') return { text: await showCatalog($, c, cat.category) }
        if (cat.verb === 'why') {
          const why = await catalogWhy($, c, cat.ref)
          return typeof why === 'string' ? { text: why } : why
        }
        const before = lessonList
        const added = await addFromCatalog($, c, before, isLessonsOn, e, cat.ref)
        if (added.lessons !== before) lessonList = added.lessons // a re-read: the timer's newer list, read while the question was open, stays
        return { text: added.text }
      } catch (err) {
        return await failedCmd($, 'al-lessons', err)
      }
    }
    const nums = orderArg(e.args)
    const pos = nums ? null : forgetArg(e.args)
    if (pos === undefined) return { text: T.cgLessonsUsage }
    // what goes for good is shown in the question, not only its number
    const known = pos === null ? [] : await lessonsOr($, python, lessonList)
    const gone = known.find(l => l.pos === pos)
    // every text at that place is shown: a copy from an older version's folder can hold two
    const about = gone ? T.forgetWhich(known.filter(l => l.conv === gone.conv && l.pos === pos).map(l => fenced(shownPreview(l.text))).join('\n'), gone.global) : ''
    if ((nums?.length || pos !== null) && !(await ownerTyped($, e, about))) return { text: T.cmdDeclined } // the order of the rules; a forget here and on the other computers
    try {
      lessonList = await lessonsOf($, python)
      await noteRules($, lessonList)
      if (nums || pos === null) {
        const ok = await usable($, lessonList) // once: the list and the numbering come from the same pass
        let order = await orderOf($)
        let head = ''
        if (nums) {
          const rules = orderedRules(ok, order)
          const next = reorder(rules, nums)?.map(r => r.pos)
          if (next) (await $.store.set('rulesOrder', next), (order = next))
          head = `${next ? T.rulesOrdered : rules.length ? T.rulesOrderBad(rules.length) : T.rulesOrderNone}\n\n`
        }
        return { text: head + formatLessons(lessonList, new Set(await heldLessons($, lessonList, ok)), orderedRules(ok, order)) }
      }
      const lesson = lessonList.find(l => l.pos === pos)
      const wasInForce = !!lesson?.global && (await usable($, [lesson])).length > 0 // a held foreign rule never reached a chat
      const done = lesson ? await runCg($, python, ['forget', `--conv=${lesson.conv}`, `--pos=${pos}`, ...(lesson.global ? [] : ['--here'])]) : undefined
      const n = done ? (done.forgotten as number) : 0
      if (n && wasInForce) await rulesChanged($) // before the re-read: a failed read must not leave the other windows on the forgotten rule
      lessonList = await lessonsOf($, python)
      return { text: T.cgLessonsForgotten(n) + (n && wasInForce ? ` ${T.ruleForgottenLater}` : '') + (done?.note ? ` ${done.note}` : '') }
    } catch (err) {
      return await failedCmd($, 'al-lessons', err)
    }
  })

  // The lessons that fit the owner's message go to the model beside it, in the hidden context, not the system prompt: the prompt cache
  // stays whole. Only the owner's own words; nothing when the project has no lessons (no Python then), when none is close enough, or
  // when the chat was shown it already. A failure costs the owner nothing but a line in /al-health.
  on('prompt.submit', async ($, e, next) => {
    // an engine older than the origin (2.1.29x) stamps none: there a prompt is the owner's; in the desktop Code tab (an SDK host) it is `sdk`, or `unclassified` from a channel the engine cannot attest
    const kind = (e.origin as { kind?: string } | undefined)?.kind
    const origin = e.origin as { kind?: string; name?: string; asUser?: boolean } | undefined
    // our own New worker sends its first message as the owner's (asUser); another plugin's, or ours without asUser, is not
    // what the lessons ride on is the owner's words, typed or not attested (an SDK host, a remote session): a command that changes something asks more (typedByOwner)
    const isOwners = kind === undefined || kind === 'unclassified' || kind === 'sdk' || kind === 'bridge' || typedByOwner(origin) || (kind === 'plugin' && origin?.name === 'alethite' && origin.asUser === true)
    if (isOwners && !e.isMeta) await recheck($, python)
    // the review hint rides the owner's next message once; a failure here costs nothing but the hint
    const blocks: string[] = []
    let hint: [id: string, edits: number] | undefined
    let chainSaid: [key: string, ids: number[], rides: string[]] | undefined // the owner's next message carries the results of a chain that are ready (cold cache, "show")
    // a dropped prompt never reached the model: the hint comes back for the next one
    const pass = async () => {
      try {
        const r = await next(blocks.length ? { ...e, context: [...(e.context ?? []), ...blocks] } : e)
        // the owner sent the text a wait keeps: it must not go again at the set time
        if (isOwnerText && r.drop === undefined) {
          const id = await $.session.id()
          const kept = (await waitOf($, id)).draft?.trim()
          const said = e.text.trim()
          if (kept && said.startsWith(kept) && !/^[\p{L}\p{N}]/u.test(said.slice(kept.length))) { // with a word more too, as at the set time (worker.ts)
            await $.store.delete(`delayed:${id}`)
            await update($, delayedAt, () => null)
            toast($, T.waitSent)
          }
        }
        if (hint && r.drop !== undefined) (reviewDue.set(hint[0], hint[1]), reviewSaid.delete(hint[0]))
        if (chainSaid && r.drop === undefined) await chainTold($, chainSaid[0], chainSaid[1]).catch(() => {})
        return r
      } catch (err) {
        if (hint) (reviewDue.set(hint[0], hint[1]), reviewSaid.delete(hint[0]))
        throw err
      } finally {
        chainSaid?.[2].forEach(r => riding.delete(r)) // told by now, or free for the next message
      }
    }
    // a prompt the mod submits itself carries no hidden context: it never reached the model (0 of 71 by the logs); the hint and the lessons wait for the owner's next message
    const isOwnerText = isOwners && !e.isMeta && e.command === undefined && kind !== 'plugin'
    if (isOwnerText) {
      try {
        const id = await $.session.id()
        const edits = reviewDue.get(id)
        if (edits !== undefined) {
          reviewDue.delete(id)
          reviewSaid.add(id)
          hint = [id, edits]
          blocks.push([START, T.reviewHint(edits), END].join('\n'))
        }
      } catch {}
      try {
        const key = `bg:${await $.session.id()}`
        const rec = (await $.store.get(key)) as BgChain | undefined
        if (isChain(rec)) {
          const [q, now] = [await readQueue($, rec.chain), await $.clock.now()]
          const rideOf = (j: { id: number }) => `${rec.chain}#${j.id}`
          const jobs = readyAll(q, rec.delivered, isAliveOf(rec.chain)).filter(j => !riding.has(rideOf(j)))
          if (jobs.length) {
            chainSaid = [key, jobs.map(j => j.id), jobs.map(rideOf)]
            chainSaid[2].forEach(r => riding.add(r))
            blocks.push([START, jobs.map(j => jobNote(j, now)).join(' '), END].join('\n'))
          }
        }
      } catch {}
    }
    if (!isLessonsOn || !isOwnerText) return pass()
    if (listRoot !== undefined && listRoot !== (await $.session.root())) lessonList = await reloadLessons($, python, lessonList)
    const own = lessonList.filter(l => !l.global)
    if (own.length && e.text.trim().length >= 12) {
      try {
        const [root, id] = await Promise.all([$.session.root(), $.session.id()])
        const shown = await seenSet($, shownIn, 'lessonsShown', id)
        // every lesson shown already: no Python; else ask for the shown ones too, so they do not take the places of the fresh ones
        let found: Found[] = []
        if (!own.every(l => shown.has(lessonKey(l))) && (await $.clock.now()) >= ollamaQuietUntil) {
          const r = await runCg($, python, lessonsMatchArgs(e.text, root, embedModel, lessonsMinScore, 2 + shown.size + own.filter(l => l.open).length), 8_000)
          if (r.down) ollamaQuietUntil = (await $.clock.now()) + 5 * 60_000 // a dead Ollama costs seconds on every message
          found = r.lessons as Found[]
          // Ollama off, or vectors of another model: cg.py says so beside an empty list, and /al-health keeps it once
          if (r.vector && r.vector !== 'ok' && !isLessonsNoted) (await noteError($, 'lessons', r.vector), (isLessonsNoted = true))
        }
        const fresh = (await usable($, found.filter(l => !shown.has(lessonKey(l))))).slice(0, 2) // a held one is no lesson yet; cg.py matches the project's lessons only
        if (fresh.length) {
          const block = lessonContext(fresh)
          blocks.push(block)
          for (const l of fresh) shown.add(lessonKey(l))
          await keepSeen($, 'lessonsShown', id, fresh.map(lessonKey))
          await countLessons($, 'shown', fresh.length)
          await countLessons($, 'chars', block.length)
        }
      } catch (err) {
        if (!isLessonsNoted) await noteError($, 'lessons', err)
        isLessonsNoted = true
      }
    }
    return pass()
  })

  // The owner's cg.py commands (guard.ts) are refused each time, to the main chat and every subagent. The mod's own runs do not pass here
  // ($.process), and a failure lets the command run.
  on('tool.call', { tool: ['Bash', 'PowerShell'] }, async ($, e, next) => {
    const deny = await ownerRefusal($, e.command, settingsFile, homeDir)
    return deny === undefined ? next(e) : { deny }
  })

  // A lean agent asking for a background command is refused with the way to run it in the foreground; the main chat, other types, unknown
  // ids and any failure pass.
  on('tool.call', { tool: ['Bash', 'PowerShell'] }, async (_, e, next) => {
    try {
      if (e.agentId !== undefined && shouldDenyBackground(agentTypes.get(e.agentId), e.run_in_background)) return { deny: T.bgDenied }
    } catch {}
    return next(e)
  })

  // A Bash or PowerShell command that holds a lesson's trigger is stopped once in a chat, with the lesson; the same command again passes.
  // Whatever goes wrong here lets the command run: the lessons must never be what stops the owner's work.
  on('tool.call', { tool: ['Bash', 'PowerShell'] }, async ($, e, next) => {
    if (isLessonsOn && listRoot !== undefined && listRoot !== (await $.session.root().catch(() => listRoot))) lessonList = await reloadLessons($, python, lessonList)
    if (!isLessonsOn || lessonList.length === 0) return next(e)
    let lesson: Lesson | undefined
    try {
      const id = await $.session.id()
      const stopped = await seenSet($, stoppedIn, 'lessonsStopped', id)
      const lessons = await usable($, lessonList)
      const agent = `${e.agentId ?? ''}\n`
      // no await from here to the add: a call beside this one must see the stop
      lesson = gateFor(e.command, lessons, new Set([...stopped].filter(k => k.startsWith(agent)).map(k => k.slice(agent.length))))
      if (lesson !== undefined) {
        stopped.add(agent + lessonKey(lesson))
        await keepSeen($, 'lessonsStopped', id, [agent + lessonKey(lesson)])
        await countLessons($, 'stopped', 1)
      }
    } catch {
      lesson = undefined
    }
    // between the marks: a denial the engine records as an error result must not enter the index as the lesson's text a second time (transcripts.py)
    return lesson === undefined ? next(e) : { deny: [START, T.lessonGate(clip(plain(lesson.text)), lesson.global), END].join('\n') }
  })

  // A message to a subagent that finished long ago, so that its cache has gone cold, is stopped once with the price of the rewrite; the same
  // message again passes. An agent that is running, a name or an id nothing is known of, another session and any failure here pass untouched:
  // the guard must never be what stops a needed resume.
  on('tool.call', { tool: 'SendMessage' }, async ($, e, next) => {
    try {
      const to = typeof e.to === 'string' ? (agentNames.get(e.to) ?? e.to) : ''
      if (/^a[0-9a-f]{16}$/.test(to) && !running.has(to)) {
        const end = ended.get(to)
        if (end !== undefined && (await $.clock.now()) - end < 300_000) return next(e) // warm whatever the limit: nothing to ask
        const a = (await runCg($, python, ['agent-age', '--session', await $.session.id(), '--agent', to, ...(end === undefined ? [] : ['--ended', new Date(end).toISOString()])], 8_000)) as { found: boolean; age: number | null; limit: number; context: number; usd: number }
        const key = `${to}|${end ?? ''}`
        if (shouldStop(a, false, stoppedAgent.has(key))) {
          stoppedAgent.add(key)
          return { deny: T.coldAgent(Math.round((a.age ?? 0) / 60), size(a.context), money(a.usd).text) }
        }
      }
    } catch {}
    return next(e)
  })

  // After a compaction the model no longer has what it was shown: this chat's lessons may be shown and may stop a command once more.
  // Only the main conversation's own, finished compaction (a subagent's, a precompute and a skipped one leave the chat as it was); the
  // result goes back whatever happens here.
  on('session.compact', async ($, e, next) => {
    const r = await next(e)
    try {
      if (e.trigger !== 'precompute' && e.agentId === undefined && r.skip === undefined) {
        const id = await $.session.id()
        shownIn.delete(id)
        stoppedIn.delete(id)
        await forgetSeen($, id)
        await $.store.delete(`rulesShown:${id}`)
        rulesShown.delete(id) // the new text is read at the next compose, the cache is rewritten by the compaction anyway
      }
    } catch {}
    return r
  })

  // The rules for all projects: a section of the system prompt, so every request of the chat has them, also when no owner message comes for hours.
  // Fixed at the chat's first compose; the first one of the process waits up to 5 s for the first read of the lesson list. Any failure: no section, nothing fixed.
  // last and on the session side: every shared section must precede it; the rules section differs by chat but is fixed within one, so the prompt cache is not spent
  on('prompt.compose', async ($, e, next) => {
    const sections = [...(await next(e)).sections, { id: 'alethite:lean-agents', text: T.leanRule, scope: 'session' as const }, { id: 'alethite:memory-rule', text: T.memoryRule, scope: 'session' as const }, ...(await agentsRuleOn($, python) ? [{ id: 'alethite:cheap-agents', text: T.cheapRule, scope: 'session' as const }] : [])]
    let rules: string | undefined
    try {
      const id = await $.session.id()
      // the pin, whatever the setting: in memory (null: no rules), else from the store (it outlives /reload-plugins; '' is no rules); a store that fails reads as not pinned
      let pinned: string | null | undefined = rulesShown.get(id)
      if (pinned === undefined) {
        const kept = await $.store.get(`rulesShown:${id}`).catch(() => undefined)
        if (typeof kept === 'string') rulesShown.set(id, (pinned = kept || null))
      }
      if (pinned !== undefined) rules = pinned ?? undefined
      else if (!isLessonsOn) {
        // not pinned: lessons turned on later would add the section mid-chat, so the chat is pinned as no rules
        rulesShown.set(id, null)
        await $.store.set(`rulesShown:${id}`, '').catch(() => {})
      } else {
        // the first read and the notice of the rules a sync brought (their keys) come first, together within 5 s
        await within(
          $,
          (async () => {
            if (!isFirstRead) {
              const l = await readFirst($, python)
              if (!isFirstRead) void noteRules($, takeFirst(l))
            }
            const rev = await $.store.get('rulesRev').catch(() => undefined)
            if (typeof rev === 'number' && rev > listReadAt) lessonList = await reloadLessons($, python, lessonList)
            await rulesChain
          })(),
          5_000,
        )
        let isPartial = false // a store read failed: this text is not fixed, the next compose tries again
        rules = rulesSection(await rulesOf($, lessonList, () => (isPartial = true)))
        if (!isPartial) {
          rulesShown.set(id, rules ?? null)
          await $.store.set(`rulesShown:${id}`, rules ?? '').catch(() => {}) // not kept: the next load computes it again
        }
      }
    } catch {} // no section, nothing fixed: the next compose tries again
    return { sections: rules === undefined ? sections : [...sections, { id: 'alethite:rules', text: rules, scope: 'session' as const }] }
  })

  // The worker's or a subagent's write into the auto-memory folder; the owner's Write/Edit result always comes back as it was.
  on('tool.call', { tool: ['Write', 'Edit'] }, async ($, e, next) => {
    const ran = await next(e)
    await guarded($, 'remembered', async () => {
      const config = await $.env.get('CLAUDE_CONFIG_DIR').catch(() => undefined)
      if (ran.deny === undefined && !ran.isError && ran.result?.staged !== true && isMemoryFact(e.file_path, config)) toast($, T.remembered(e.file_path.split(/[\\/]/).pop()!.slice(0, -3)))
    })
    return ran
  })

  // The engine stacks the rows in the order the plugins loaded: ours goes last, right above the prompt. Any failure leaves the band as it was.
  on('ui.render', { component: 'AbovePromptList' }, (_, e, next) => {
    let sorted = e
    try {
      const { rows } = e.props
      sorted = { ...e, props: { ...e.props, rows: [...rows.filter(r => r.plugin !== 'alethite'), ...rows.filter(r => r.plugin === 'alethite')] } }
    } catch {} // a bad shape: the band as it came
    return next(sorted) // outside the try: a failure of the band beneath is not ours to hide
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    // every read first, so the band is subscribed to all of them even when it draws nothing
    const s = await read($, snap)
    const hidden = await read($, hiddenId)
    const armed = await read($, isArmed)
    const busy = await read($, isBusy)
    const wait = await read($, delayedAt)
    const data = await read($, info)
    const isOpen = await read($, isDetails)
    const rawLevel = await read($, afterLevel)
    const bg = await read($, bgView)
    const run = await read($, agentRun)

    isWorking = e.props.isWorking // /clear in the middle of a turn is dangerous: no New worker then, and no waiting one either
    if (s === null || e.props.hasSurvey || s.id === hidden) return next(e)

    const els = $.ui.resolve(e)
    const { Box, Button, Text } = els
    // flat, as ponytail's band: a line high, so a desktop button no longer sits on the row below; the color tells it from text
    // in the frame (plain = false) no row sits below, so a native button (taller than a line, with its background) is fine; the collapsed row and Details stay plain, a line high, so the run row's × never lands on them
    const act = (key: string, label: string, onPress: () => unknown, plain = true) => (
      <Button key={key} {...(plain ? { plain } : {})} onPress={onPress}>
        <Text color={BUTTON_COLOR}>{label}</Text>
      </Button>
    )
    const framed = (key: string, label: string, onPress: () => unknown) => act(key, label, onPress, false)
    const Svg = e.surface === 'desktop' && 'Svg' in els ? els.Svg : null // the `in` narrows the union for the types
    const title = Svg ? <Svg source={CRYSTAL_SVG} alt="Alethite" width={16} height={16} /> : <Text dimColor>{SHIELD}</Text>
    // the band above the prompt is one area for every mod: ours is a row or a frame of its own, and what the mods beneath draw stays under it
    const below = await next(e)
    const isLit = isStale(s, minTokens, idleMinutes)
    const times = delayTimes(s.limits, s.now)
    // a new usage snapshot may leave one time (no list to pick from) or put the picked time in the past: back to the first level then
    const level = (rawLevel === 'time' && times.length < 2) || (typeof rawLevel === 'number' && rawLevel <= s.now) ? null : rawLevel

    if (armed && !isWorking) {
      const whenOf = (t: number) => T.afterReset(when(new Date(t).toISOString(), s.now))
      const setWait = (at: number, model?: string) =>
        guarded($, 'band', async () => {
          await disarm($)
          const { text: draft } = await $.prompt.read()
          if (!draft.trim()) return toast($, T.draftEmpty)
          await $.store.set(`delayed:${await $.session.id()}`, model ? { at, model, draft } : { at, draft }) // the time printed on the button; the chat that is open now (a /clear may have come)
          await update($, delayedAt, () => at)
        })
      const cancel = framed('cancel', T.cancel, () => disarm($))
      const menu =
        typeof level === 'number' ? (
          <>
            <Text dimColor>{whenOf(level)}</Text>
            <Box gap={1} flexWrap="wrap">
              {framed('model', T.currentModel, () => setWait(level))}
              {(['opus', 'sonnet'] as const).map(model => framed(`model-${model}`, model, () => setWait(level, model)))}
              {cancel}
            </Box>
          </>
        ) : level === 'time' ? (
          <Box gap={1} flexWrap="wrap">
            {times.map((t, i) => framed(`at-${i + 1}`, whenOf(t), () => update($, afterLevel, () => t)))}
            {cancel}
          </Box>
        ) : (
          <Box gap={1} flexWrap="wrap">
            {framed('send', T.sendNow, () => startWorker($, python, 'send', compression))}
            {framed('pick', T.pickInMenu, () => startWorker($, python, 'fill', compression))}
            {times.length > 0 && framed('after', T.afterResetMenu, () => update($, afterLevel, () => (times.length > 1 ? 'time' : times[0])))}
            {cancel}
          </Box>
        )
      return (
        <Box flexDirection="column">
          <Box borderStyle="round" borderDimColor flexDirection="column" paddingX={1}>
            {title}
            <Text>{T.willClear}</Text>
            {menu}
            <Text dimColor>{T.atFilesHint}</Text>
          </Box>
          {below}
        </Box>
      )
    }

    const launchLabel = busy ? T.busy : T.newWorker
    // the hint is asked of cg.py when the New worker button becomes ready, not on every redraw; a draw while it stays ready asks nothing
    const readyId = wait === null && !isWorking && !busy ? s.id : ''
    if (readyId !== readyIn) {
      readyIn = readyId
      if (readyId && !isPonytailOff)
        void guarded($, 'review', async () => {
          const id = await $.session.id()
          let r: Review
          try {
            r = (await runCg($, python, ['review-hint', '--session', id], 8_000)) as unknown as Review
          } catch (err) {
            if (reviewFailed.has(id)) return
            reviewFailed.add(id)
            throw err
          }
          reviewFailed.delete(id) // it works again: its next failure is a new one
          isPonytailOff = r.ponytail === false
          if (r.ponytail && r.edits >= REVIEW_EDITS) {
            if (!reviewSaid.has(id)) reviewDue.set(id, r.edits)
          } else {
            reviewSaid.delete(id) // under the count again: the next time it reaches it, the model hears of it once more
            reviewDue.delete(id)
          }
        })
    }
    const detailsLabel = isOpen ? T.compact : T.details
    const toggle = () => guarded($, 'band', async () => (await update($, isDetails, () => !isOpen), await $.store.set('details', !isOpen)))
    const waitText = wait === null ? '' : T.waitingAt(when(new Date(wait).toISOString(), s.now))
    const cancelWait = () =>
      guarded($, 'band', async () => {
        const id = await $.session.id()
        const draft = (await waitOf($, s.id)).draft ?? (await waitOf($, id)).draft
        await Promise.all([$.store.delete(`delayed:${s.id}`), $.store.delete(`delayed:${id}`)])
        await update($, delayedAt, () => null)
        await giveUpDraft($, draft)
      })
    // a cheap agent at work: an orange row of its own, no button (leaving the call is the model's turn to stop)
    const agentLine = (() => {
      if (run === null) return null
      const r = agentRow(run, s.now)
      return (
        <Box gap={1}>
          {title}
          <Text color={r.barTone}>{r.bar}</Text>
          <Text wrap="truncate-end">{r.text}</Text>
        </Box>
      )
    })()
    // the run of this chat, a line of its own above the band row
    const bgLine = (() => {
      if (bg === null) return null
      const r: ReturnType<typeof bgRow> = bgRow(bg.q, bg.last, s.now, bg.isAlive, bg.delivered)
      if (!r.text) return null
      const remove = () => guarded($, 'band', async () => {
        const key = `bg:${await $.session.id()}`
        const cur = (await $.store.get(key)) as BgChain | undefined
        // a chain: only the job of the row is told (the queue goes on, the other results stay); its result is not told again
        if (isChain(cur)) {
          const j = rowJob(bg!.q) // the run that was drawn: by now the next one may run
          if (j) await chainTold($, key, [j.id])
        }
        await update($, bgView, () => null)
        await watchBg($)
      }) // a watch in flight may hold the removed row: it passes again
      const resume = () => guarded($, 'band', () => bgQueueDo($, python, { action: 'resume' }))
      return (
        <Box gap={1}>
          {title}
          {r.bar && <Text color="suggestion">{r.bar}</Text>}
          <Text color={r.tone} wrap="truncate-end">{r.text}</Text>
          {r.isStopped && <Button key="bg-resume" plain dimColor label="▶" onPress={resume} />}
          <Button key="bg-remove" plain dimColor label="×" onPress={remove} />
        </Box>
      )
    })()
    const actions = (wrap: boolean, hasDetails = true) => (
      <Box gap={1} flexWrap={wrap ? 'wrap' : undefined}>
        {wait !== null && <Text color="warning">{waitText}</Text>}
        {wait !== null && act('cancel-delay', T.cancel, cancelWait)}
        {wait === null && !isWorking && act('launch', launchLabel, () => (busy ? undefined : update($, isArmed, () => true)))}
        {hasDetails && act('details', detailsLabel, toggle)}
      </Box>
    )

    if (!isOpen) {
      // the terminal counts cells; the desktop counts the proportional font in code-font cells (desktopWidth); both fit the row the same way (fitRow)
      const buttons = wait !== null ? [waitText, T.cancel, detailsLabel] : [launchLabel, detailsLabel].slice(isWorking ? -1 : 0)
      // the row is the title, the tokens (one box, gap 2), a spacer and the buttons, one gap between neighbours; a plain Button draws its label alone.
      // Besides the labels: the gaps between the buttons, the gap before the tokens and the two around the spacer, and two cells spare (one in the waiting row, whose ⏰ is two cells wide).
      const width = e.surface === 'terminal' ? termWidth : desktopWidth
      const room = e.props.bodyColumns - width(buttons.join('')) - buttons.length - 4
      const left = room - (Svg ? CRYSTAL_CELLS : width(SHIELD))
      const tokens = fitRow(lineTokens(s, data, isLit), left, width)
      // Details goes too when a waiting row still cannot hold it (the row stays one line)
      return (
        <Box flexDirection="column">
          {agentLine}
          {bgLine}
          <Box gap={1}>
            {title}
            {tokens.length > 0 && (
              <Box gap={2}>
                {tokens.map(t => (
                  <Box key={t.key} gap={1}>
                    {t.bar && <Text color={t.barTone}>{t.bar}</Text>}
                    <Text color={t.tone} dimColor={t.dim}>{t.text}</Text>
                  </Box>
                ))}
              </Box>
            )}
            <Box flexGrow={1} />
            {actions(false, wait === null || left >= 0)}
          </Box>
          {below}
        </Box>
      )
    }

    // Details: the title and the buttons, then the desktop's card (C) or, where no Svg is drawn, a thin line over equal columns (A)
    const chatId = await $.session.id()
    let pinned = rulesShown.get(chatId)
    if (pinned === undefined) {
      const kept = await $.store.get(`rulesShown:${chatId}`).catch(() => undefined)
      pinned = typeof kept === 'string' ? kept || null : undefined // not pinned yet: no rules to count
    }
    const stopped = (await seenSet($, stoppedIn, 'lessonsStopped', chatId)).size
    const cols = columns(s, data, isLit, !Svg, lessonsView(isLessonsOn, pinned, (await usable($, lessonList)).filter(l => !l.global), await seenSet($, shownIn, 'lessonsShown', chatId), stopped), bg, agentsInfo?.openrouter?.on ? (agentsInfo.openrouter.today ?? 0) : null)
    const body = Svg ? (
      <Svg source={cardSvg(cols)} alt={cardAlt(cols)} />
    ) : (
      <Box flexDirection="column">
        <Text dimColor wrap="truncate-end">{'─'.repeat(e.props.bodyColumns)}</Text>
        <Box columnGap={2}>
          {cols.map(c => (
            <Box key={c.key} flexDirection="column" width={`${100 / cols.length}%`}>
              <Text dimColor wrap="truncate-end">{c.label}</Text>
              <Text bold color={c.tone} wrap="truncate-end">{c.value}</Text>
              {c.lines.map((l, i) => (
                <Text key={`${i}`} dimColor={!l.tone} color={l.tone}>{l.text}</Text>
              ))}
            </Box>
          ))}
        </Box>
      </Box>
    )
    return (
      <Box flexDirection="column">
        {agentLine}
        {bgLine}
        <Box gap={1}>
          {title}
          <Box flexGrow={1} />
          {actions(true)}
        </Box>
        {body}
        {below}
      </Box>
    )
  })
}

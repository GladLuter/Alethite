// Pure side of the cheap agents: the words of /al-agents, the band row, the result text. `$` lives in register.tsx.
import { progressBar, minutes } from './bg'
import { askBlock, askLine, cut, lengthOf, overLong } from './quote'
import { T } from './text'
import type { AgentRun } from '../types'

type Backend = { on?: boolean; url?: string; scout?: string; coder?: string; hasKey?: boolean; today?: number }
export type AgentsStatus = {
  engine?: { path?: string | null; source?: string; version?: string }
  ollama?: Backend
  openrouter?: Backend & { paid?: { scout?: boolean; coder?: boolean } }
  external?: boolean
  unsafe?: string[] // local models that obeyed a hidden instruction in a file, from the last checks
  roles?: { scout?: boolean; coder?: boolean }
  maxMinutes?: number
  recheck?: { days?: number; last?: string | null; due?: boolean }
}

// The owner reads the whole task and every command before a cheap agent starts: a longer one is refused, not cut (the agent would get all of it).
export const TASK_MAX = 2000
export const COMMANDS_MAX = 2000
export const agentQuestion = (role: 'scout' | 'coder', backend: string, task: string, commands: readonly string[], paid?: string, isAllowed = false): { ask: string } | { deny: string } => {
  const list = commands.map(askLine).join('\n') // one command a line: a break inside one must not pass it off as two
  const long = isAllowed ? undefined : overLong([['task', task, TASK_MAX], ['commands', list, COMMANDS_MAX]])
  if (long) return { deny: T.askTooLong(long[0], lengthOf(long[1]), long[2]) }
  const more = (commands.length ? T.agentAskCommands(askBlock(list)) + (role === 'coder' ? T.agentAskCoderRisk : '') : '') + (paid === '?' ? T.agentAskPriceUnknown : paid ? T.agentAskPaid(askLine(paid)) : '')
  return { ask: T.agentAsk(role === 'coder' ? T.agentCoder : T.agentScout, backend, askBlock(task), more) }
}

// The question before the recommendations are written: each name, and the one set now that it replaces.
export const writeQuestion = (rec: Record<string, any> | undefined, now: AgentsStatus | undefined) =>
  T.agentsWriteAsk(
    (['ollama', 'openrouter'] as const)
      .flatMap(kind =>
        (['scout', 'coder'] as const).flatMap(role => {
          const [model, was] = [String(rec?.[kind]?.[role] ?? ''), now?.[kind]?.[role]]
          return model ? [T.agentsWriteLine(kind, role === 'scout' ? T.agentScout : T.agentCoder, askLine(model), was && was !== model ? askLine(was) : undefined)] : []
        }),
      )
      .join('\n'),
  )

const VERBS = ['check', 'key', 'status'] as const
const SWITCHES = ['external', 'ollama', 'openrouter'] as const

// `/al-agents` words: nothing is the status; null is a mistake (the usage text).
export const agentsArg = (args: string): { verb: 'status' | 'check' | 'key' | 'external' | 'ollama' | 'url' | 'openrouter' | 'minutes' | 'recheck'; value?: string } | null => {
  const [verb, value, ...extra] = args.trim().split(/\s+/).filter(Boolean)
  if (verb === undefined) return { verb: 'status' }
  if ((VERBS as readonly string[]).includes(verb)) return value === undefined ? { verb: verb as 'check' | 'key' | 'status' } : null
  if (value === undefined || extra.length) return null
  if ((SWITCHES as readonly string[]).includes(verb)) return value === 'on' || value === 'off' ? { verb: verb as (typeof SWITCHES)[number], value } : null
  return verb === 'url' || verb === 'minutes' || verb === 'recheck' ? { verb, value } : null
}

// The band row of a running agent: the bar goes by the steps or by the time, whichever is ahead.
export const agentRow = (run: AgentRun, now: number): { bar: string; barTone: 'claude'; text: string } => {
  const share = Math.min(1, Math.max(run.of > 0 ? run.step / run.of : 0, run.limitMs > 0 ? (now - run.startedAt) / run.limitMs : 0))
  return { bar: progressBar(share), barTone: 'claude', text: T.agentsRow(run.role, run.model, run.step, run.of, minutes(run.startedAt, now)) }
}

// Whole lines out of text pieces that may end anywhere: what is left over waits for the next piece.
export const feed = (rest: string, text: string) => {
  const parts = (rest + text).split('\n')
  return { lines: parts.slice(0, -1), rest: parts.at(-1)! }
}

// The model a call will most likely use, for the row: Ollama first when it is on (what `auto` tries), else OpenRouter.
export const agentModel = (s: AgentsStatus | undefined, role: string, backend: string) => {
  const key = role === 'coder' ? 'coder' : 'scout'
  const first = backend === 'openrouter' || (backend !== 'ollama' && !s?.ollama?.on) ? s?.openrouter : s?.ollama
  return first?.[key] || '?'
}

const dash = (v: string | undefined) => v || '—'

export const agentsStatusText = (s: AgentsStatus) =>
  [
    T.agentsHealth(s.engine ?? {}),
    T.agentsOllama(s.ollama?.on === true, s.ollama?.url ?? '', dash(s.ollama?.scout), dash(s.ollama?.coder)),
    ...[...new Set([s.ollama?.scout, s.ollama?.coder])].filter(m => m && s.unsafe?.includes(m)).map(m => T.agentsUnsafe(m!)),
    T.agentsOpenrouter(s.openrouter?.on === true, s.openrouter?.hasKey === true, dash(s.openrouter?.scout), dash(s.openrouter?.coder)),
    ...(s.openrouter?.on ? [T.agentsToday(s.openrouter.today ?? 0)] : []),
    T.agentsRoles(s.roles?.scout === true, s.roles?.coder === true),
    T.agentsExternal(s.external === true),
    T.agentsLimit(s.maxMinutes ?? 0),
    T.agentsRecheck(s.recheck?.days ?? 0, s.recheck?.last ?? null, s.recheck?.due === true),
  ].join('\n')

// The reminder to check the models again (python decides when it is due: recheckDays after the last check, while an agent is on), at most once a day:
// `shownOn` is the day it was last shown, `today` the owner's calendar day.
export const recheckNote = (s: AgentsStatus | undefined, shownOn: unknown, today: string) =>
  s?.recheck?.due === true && shownOn !== today ? T.agentsRecheckDue(s.recheck.last ?? null, s.recheck.days ?? 0) : undefined

// Who answered, and what a run changed or ran (the engine's backend, model, filesChanged, commandsRun and controlChanged), also when it stopped half way: edits made before a limit are still on disk.
// controlChanged: control or secret files a command changed (the write tools cannot), so the owner looks before a later session runs them.
const tailOf = (r: Record<string, unknown>) => {
  const files = Array.isArray(r.filesChanged) ? r.filesChanged.map(String) : []
  const cmds = Array.isArray(r.commandsRun) ? (r.commandsRun as { command?: unknown; exitCode?: unknown; killed?: unknown }[]) : []
  const control = Array.isArray(r.controlChanged) ? r.controlChanged.map(String) : []
  return [
    ...(r.backend && r.model ? [T.agentsBy(String(r.backend), String(r.model))] : []),
    ...(files.length ? [T.agentsFiles(files.join(', '))] : []),
    ...(cmds.length ? [T.agentsCommands(cmds.length, cmds.map(c => (c.killed === true ? T.agentsKilled(String(c.command)) : T.agentsExit(String(c.command), Number(c.exitCode)))).join('\n')), T.agentsOtherFiles] : []),
    ...(control.length ? [T.agentsControl(control.join(', '))] : []),
    ...(r.controlUnchecked === true ? [T.agentsUnchecked] : []),
  ]
}

// What the model reads of a finished run: the text (at most 20 000 characters) and then what it changed or ran, never cut.
export const agentResultText = (r: Record<string, unknown>) => {
  const text = String(r.text ?? '')
  return [cut(text, 20_000), ...(lengthOf(text) > 20_000 ? [T.agentsCut] : []), ...tailOf(r)].join('\n')
}

// A run that did not finish: the engine's reason, and the tail when it changed files or ran commands before it stopped.
export const agentRefusalText = (r: Record<string, unknown>) => [String(r.error ?? T.agentsNoResult), ...tailOf(r)].join('\n')

// A CheckReport names a model to write (what python put in `recommend`: an Ollama one fit for a role, or what OpenRouter recommends), whatever its `ok` says.
export const hasRecommendation = (rep: Record<string, any>) => Object.values((rep.recommend ?? {}) as Record<string, Record<string, unknown>>).some(r => Object.values(r).some(Boolean))

// Reads a child's pieces to its end, or until `signal` aborts: then the loop is left and the child closed. An interrupted turn goes on without the tool's hook,
// so only this lets the child (a coder may keep editing files) go.
export const drain = async (child: AsyncGenerator<{ stream: 'stdout' | 'stderr'; text: string }, unknown>, signal: AbortSignal | undefined, onPiece: (piece: { stream: 'stdout' | 'stderr'; text: string }) => Promise<void>) => {
  const stop = () => void child.return(undefined).catch(() => {})
  signal?.addEventListener('abort', stop, { once: true })
  if (signal?.aborted) stop() // a listener added to a signal that fired already never runs
  try {
    for await (const piece of child) {
      if (signal?.aborted) break
      await onPiece(piece)
    }
  } finally {
    signal?.removeEventListener('abort', stop)
  }
}

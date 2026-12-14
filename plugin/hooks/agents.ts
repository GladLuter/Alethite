// Pure side of the cheap agents: the words of /al-agents, the band row, the result text. `$` lives in register.tsx.
import { progressBar, minutes } from './bg'
import { T } from './text'

export type AgentRun = { id: number; role: string; model: string; startedAt: number; step: number; of: number; limitMs: number }
type Backend = { on?: boolean; url?: string; scout?: string; coder?: string; hasKey?: boolean; today?: number }
export type AgentsStatus = {
  engine?: { path?: string | null; source?: string; version?: string }
  ollama?: Backend
  openrouter?: Backend
  external?: boolean
  roles?: { scout?: boolean; coder?: boolean }
  maxMinutes?: number
}

const VERBS = ['check', 'key', 'status'] as const
const SWITCHES = ['external', 'ollama', 'openrouter'] as const

// `/al-agents` words: nothing is the status; null is a mistake (the usage text).
export const agentsArg = (args: string): { verb: 'status' | 'check' | 'key' | 'external' | 'ollama' | 'url' | 'openrouter' | 'minutes'; value?: string } | null => {
  const [verb, value, ...extra] = args.trim().split(/\s+/).filter(Boolean)
  if (verb === undefined) return { verb: 'status' }
  if ((VERBS as readonly string[]).includes(verb)) return value === undefined ? { verb: verb as 'check' | 'key' | 'status' } : null
  if (value === undefined || extra.length) return null
  if ((SWITCHES as readonly string[]).includes(verb)) return value === 'on' || value === 'off' ? { verb: verb as (typeof SWITCHES)[number], value } : null
  if (verb === 'url') return { verb, value }
  return verb === 'minutes' ? { verb, value } : null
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
export const lines = (chunks: string[]) => {
  let rest = ''
  const out: string[] = []
  for (const c of chunks) {
    const f = feed(rest, c)
    out.push(...f.lines)
    rest = f.rest
  }
  return [...out, rest].filter(Boolean)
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
    T.agentsOpenrouter(s.openrouter?.on === true, s.openrouter?.hasKey === true, dash(s.openrouter?.scout), dash(s.openrouter?.coder)),
    ...(s.openrouter?.on ? [T.agentsToday(s.openrouter.today ?? 0)] : []),
    T.agentsRoles(s.roles?.scout === true, s.roles?.coder === true),
    T.agentsExternal(s.external === true),
    T.agentsLimit(s.maxMinutes ?? 0),
  ].join('\n')

// What the model reads of a finished run: the text and what it changed or ran, one result at most 20 000 characters.
export const agentResultText = (r: Record<string, unknown>) => {
  const files = Array.isArray(r.files_changed) ? r.files_changed.map(String) : []
  const cmds = Array.isArray(r.commands_run) ? r.commands_run.length : 0
  const tail = [...(files.length ? [T.agentsFiles(files.join(', '))] : []), ...(cmds ? [T.agentsCommands(cmds)] : [])]
  return [String(r.text ?? ''), ...tail].join('\n').slice(0, 20_000)
}

// A CheckReport names a model to write (an Ollama one fit for a role, or what OpenRouter recommends), whatever its `ok` says.
export const hasRecommendation = (rep: Record<string, any>) =>
  Boolean(rep.hardware) && (((rep.ollama?.models ?? []) as { scout?: boolean; coder?: boolean }[]).some(m => m.scout || m.coder) || Object.values(rep.openrouter?.recommend ?? {}).some(Boolean))

// Reads a child's pieces to its end, or until `signal` aborts: then the loop is left and the child closed. An interrupted turn goes on without the tool's hook,
// so only this lets the child (a coder may keep editing files) go.
export const drain = async (child: AsyncGenerator<{ stream: 'stdout' | 'stderr'; text: string }, unknown>, signal: AbortSignal | undefined, onPiece: (piece: { stream: 'stdout' | 'stderr'; text: string }) => Promise<void>) => {
  const stop = () => void child.return(undefined).catch(() => {})
  signal?.addEventListener('abort', stop, { once: true })
  try {
    for await (const piece of child) {
      if (signal?.aborted) break
      await onPiece(piece)
    }
  } finally {
    signal?.removeEventListener('abort', stop)
  }
}

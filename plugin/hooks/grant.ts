// What a "yes, and not again in this chat" answer covers, as the text kept under `allowRun:<chat>`: a background run exactly as the question
// showed it (command, folder, name, status file, what a cold cache does) and when it reports, a cheap agent's role, backend and set of commands,
// or project lessons. An answer for one command never covers another the owner has
// not seen. Pure: `$` lives in register.tsx.
import { T } from './text'

export type Grant =
  | { kind: 'bg'; command: string; cwd: string; name: string; statusFile?: string; ifCold: 'show' | 'new_worker'; report: 'now' | 'end' }
  | { kind: 'scout' | 'coder'; backend: string; commands: readonly string[] } | { kind: 'lesson' }

// An older build kept the bare kind ('bg', 'scout', 'coder'): such a record matches no key here, so the owner is asked again.
export const grantKey = (g: Grant) => (g.kind === 'lesson' ? 'lesson' : JSON.stringify(g.kind === 'bg' ? ['bg', g.cwd, g.command, g.name, g.statusFile ?? '', g.ifCold, g.report] : [g.kind, g.backend, [...new Set(g.commands)].sort()]))

// Whether a prompt or a command came from the owner's own keys: the composer of the terminal, the Code tab of the desktop app (an SDK host:
// `sdk`) or a remote session of the owner's (`bridge`). Another plugin, a task notification or the model through a tool is not.
export const typedByOwner = (origin: unknown) => ['composer', 'sdk', 'bridge'].includes(String((origin as { kind?: unknown } | undefined)?.kind))

// The button says what it grants.
export const chatLabel = (g: Grant) => (g.kind === 'bg' ? T.runAskChatCommand : g.kind === 'lesson' ? T.runAskChatLesson : T.runAskChatAgent)

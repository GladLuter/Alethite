// Pure side of the sync of two computers: the cg.py command line and what the owner reads of a run and of its state.
// Everything that touches `$` (runCg, memoryDir, the toasts) lives in register.tsx: the loader follows `$` only inside its own file.
import { T } from './text'

// needs_key: no key here, so the sync did nothing with the folder (/al-health says so as a note of the folder); absent from an older cg.py
export type SyncError = { where: string; machine?: string; batch?: number; error: string; needs_key?: boolean }
export type SyncMemory = { pushed: number; pulled: number; conflicts: number }
export type SyncResult = {
  machine: string
  pushed: number
  pulled: number
  vectors: { pushed: number; pulled: number }
  forgotten: number
  skipped_vectors: number
  peers: Record<string, number>
  memory: SyncMemory | null
  memory_waits?: boolean // `memory` is null because this computer's own generation is not all read yet; absent from an older cg.py
  warnings: string[]
  errors: SyncError[]
}
export type SyncStatus = {
  machine: string
  last: { at: string; dir: string; pushed: number; pulled: number; memory: SyncMemory | null; errors: number; error: string | null } | null
  peers: { machine: string; last_batch: number; skipped: number[]; model: string | null; error: string | null }[]
  origins: Record<string, number>
  // what the owner has to do for the sync to run at all (no key here: sync goes only through an encrypted folder); absent from an older cg.py
  notes?: string[]
}

// Values go as `--flag=value`: a folder that starts with `-` must not be read as a flag. No memory folder known, no memory step.
// shareCipher: how the folder is sealed once the index has a key (the setting); cg.py ignores it while there is none.
export const syncArgs = (syncDir: string, model: string, memoryDir: string | null, root: string, skip: string[], shareCipher: string) => [
  'sync',
  `--sync-dir=${syncDir}`,
  '--model',
  model,
  '--max-seconds',
  '60',
  ...(memoryDir ? [`--memory-dir=${memoryDir}`] : []),
  `--project-cwd=${root}`,
  `--share-cipher=${shareCipher}`,
  ...(skip.length ? ['--skip-batch', ...skip] : []),
]

// `/al-sync skip NOTEBOOK 12` → ['NOTEBOOK', '12']; [] for a plain run; null when skip is asked without a computer and a number.
export const skipArgs = (args: string): string[] | null => {
  const words = args.trim().split(/\s+/).filter(Boolean)
  if (words.length === 0) return []
  return words[0] === 'skip' && words.length === 3 && /^[1-9]\d*$/.test(words[2]!) ? [words[1]!, words[2]!] : null
}

const list = (pairs: [string, number][]) => pairs.map(([name, n]) => `${name} ${n}`).join(', ')

// The reply of /al-sync: what moved, how far each computer is, the short memory, and every warning and error. A run that failed as a
// whole (an unavailable folder) never reached the memory: its error says why, not a missing auto-memory folder. Nor is that folder missing
// when the memory step waits for our own generation.
export const syncReport = (r: SyncResult) => [
  T.cgSyncDone(r),
  Object.keys(r.peers).length ? T.cgSyncPeers(list(Object.entries(r.peers))) : T.cgSyncNoPeers,
  ...(r.memory ? [T.syncMemory(r.memory)] : r.errors.some(e => e.where === 'sync') ? [] : [r.memory_waits ? T.syncMemoryWaits : T.syncMemoryOff]),
  ...(r.forgotten ? [T.cgSyncForgotten(r.forgotten)] : []),
  ...(r.skipped_vectors ? [T.cgSyncSkippedVectors(r.skipped_vectors)] : []),
  ...r.warnings.map(T.cgSyncWarning),
  ...r.errors.map(e => T.cgSyncError(e.error)),
]

// What a sync at the session start tells as its failure (the status line, the catch-up toast, /al-health's last error): its first error,
// but not that this computer has no key. /al-health says that already as a note of the folder, on every start it would be news to nobody,
// and it must not push out the error of an earlier step of the same start (the first cause stays in /al-health).
export const syncFailure = (r: SyncResult) => r.errors.find(e => !e.needs_key)?.error ?? null

// The /al-health lines of the sync: the folder, what the owner has to do for it to run, the records by computer, how far each computer is,
// the last run and its errors. A last error that only repeats a note is not said twice.
export const syncHealth = (syncDir: string, s: SyncStatus | undefined) => {
  if (!syncDir) return [T.healthSyncOff]
  if (!s) return [T.healthSync(syncDir, '?')]
  const own = s.peers.find(p => p.machine === s.machine)
  const notes = s.notes ?? []
  return [
    T.healthSync(syncDir, s.machine),
    ...notes,
    ...(Object.keys(s.origins).length ? [T.healthOrigins(list(Object.entries(s.origins)))] : []),
    ...(own ? [T.healthOwnBatches(s.machine, own.last_batch)] : []),
    ...s.peers
      .filter(p => p.machine !== s.machine)
      .flatMap(p => [
        T.healthPeer(p.machine, p.last_batch, p.model),
        ...(p.skipped.length ? [T.healthPeerSkipped(p.machine, p.skipped.join(', '))] : []),
        ...(p.error ? [T.healthPeerError(p.machine, p.error)] : []),
      ]),
    ...(s.last
      ? [
          T.healthSyncLast(new Date(s.last.at).toLocaleString(T.locale), s.last.pushed, s.last.pulled, s.last.errors),
          ...(s.last.error && !notes.includes(s.last.error) ? [T.healthSyncError(s.last.error)] : []),
          // the last run may come from another chat or /al-encrypt: without its memory step there is nothing to tell of the memory
          ...(s.last.memory ? [T.syncMemory(s.last.memory)] : []),
        ]
      : [T.healthSyncNever]),
  ]
}

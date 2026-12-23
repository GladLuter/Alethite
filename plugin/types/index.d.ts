// queue.json of a chain of jobs (plugin/scripts/bg.py), the keys as in the file; times are ISO strings.
export type BgJob = {
  id: number
  name: string
  command: string
  cwd: string
  status_file: string | null
  if_cold: 'show' | 'new_worker'
  report: 'now' | 'end'
  expected_minutes: number | null
  state: 'waiting' | 'running' | 'done' | 'lost'
  dir: string
  log: string
  started: string | null
  ended: string | null
  code: number | null
  error: string | null
}
export type BgQueue = { rev: number; closed: boolean; auto_restarted: boolean; jobs: BgJob[] }
// The record `bg:<session id>` of 0.12: the chain's folder and which job results were already passed on.
export type BgChain = { chain: string; delivered: number[]; shown?: number[] } // shown: results that go as the owner's note, never by launch or wait again (a cancel or a failure of one)
// The cheap agent that works now: the band draws its row.
export type AgentRun = { id: number; role: string; model: string; startedAt: number; step: number; of: number; limitMs: number }
// What the band shows of this chat's background runs.
export type BgView = { q: BgQueue; last: string; isAlive: boolean; delivered?: number[] }
// A waiting job as /al-bg and background_queue list it.
export type BgWaiting = { id: number; name: string; report: 'now' | 'end'; expected_minutes: number | null }

// What refresh() last measured, kept in $.state; the band draws from it and from Info.
export type Snap = {
  id: string
  model: string
  now: number
  tokens: number | null
  at: number | null
  ttl?: number // the cache lifetime, ms; absent: not known
  cost: number | null // USD spent in this chat, when the engine says
  limits: { kind: string; percentUsed: number; resetsAt?: string; at?: number }[] // at: when the reading was taken, ms
}

// What `cg.py savings` answers; usd is what was saved (negative: it cost more). project is null when the index could not list the chats.
export type Savings = {
  last: { usd: number; old_tokens: number; new_tokens: number } | null
  worker: { usd: number; links: number; calls: number; lean: { usd: number; agents: number } }
  project: { usd: number; links: number; lean: { usd: number; agents: number } } | null
}

// The band's other source: `cg.py status` as it came, and the savings; null where the answer did not come.
export type Info = { status: Record<string, unknown> | null; savings: Savings | null; isSyncOn: boolean }

// What `cg.py review-hint` answers: ponytail is installed, and the code edits since the last /ponytail-review.
export type Review = { ponytail: boolean; edits: number }

declare module 'claude-code' {
  interface PluginState {
    alethite: {
      snap: Snap | null
      // session id the band is hidden for (/al-band off); a /clear changes the id and ends it
      hiddenId: string
      // the band is showing the model picker instead of its row
      isArmed: boolean
      // After reset menu level: null = first menu, 'time' = pick the time, a number = pick the model for that time
      afterLevel: null | 'time' | number
      // a new-worker launch is running: the band shows T.busy and ignores presses
      isBusy: boolean
      info: Info | null
      isDetails: boolean
      delayedAt: number | null
      // this chat's background run as the band shows it
      bgView: BgView | null
      // the cheap agent that works now: the band draws its row
      agentRun: AgentRun | null
    }
  }
}

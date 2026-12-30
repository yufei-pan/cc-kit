// idle-compact's decision, as a pure function: what a heartbeat tick does next, from what it knows so far.
// register.ts gathers the facts one at a time, cheapest first, and asks again after each; everything that
// decides lives here, so the tests in ../tests/decide.test.ts cover every rule without a session.
//
// One decision per idle stretch (a stretch runs from one main-loop model request to the next): the first tick from
// the window's opening on decides it, once, and the stretch is over whatever the answer was. Nothing is retried. Which
// steps decide it is commits' (below). One thing leaves it undecided, the session's own work: while a subagent (from the live agent list), or a
// background shell, workflow, Monitor-tool or MCP monitor (from the snapshot the last Stop or SubagentStop wrote: core.ts, ownWorkOf) still runs,
// the decision WAITS. The keep-alive keeps the cache warm meanwhile, at any size (a session with something left to do is kept warm), and the window is
// measured from the last cache read (`lastRead`: the keep-alive's last fork), so the decision asks again at the next window. When the work is
// gone without a hand-back, or the keep-alive has reached its cap (KEEP_CAP: own work is no longer asked), the stretch is decided there as any:
// compacted from the threshold up, else cold (in the band under a raised threshold, coldBelow: kept warm when the work is gone, and cold at the
// cap, where the keep-alive stops). A task that ended with no turn after it is seen at that decision only once a fork's own SubagentStop has
// refreshed the snapshot, so one window late. A hand-back is a new request, which starts a new stretch. So the cap's compaction and the hold on
// Claude Code's own idle compaction (register.ts, heldOff: "the stretch is undecided") both come from this one decision. A keep-alive's end (a
// cold or failed fork, another process, a missed window, the cap) decides the stretch. Nothing in the stretch's keep says it waits for own work:
// the tick's decision does, afresh (KeepFacts.work).
//
// A stretch the decision could not compact for another safe reason is kept warm instead (keepAlive, below).

import type { ModelForkResult, ModelUsage } from 'claude-code'

export const MINUTE = 60_000

// The window, measured from the main loop's last model request (the last time the prompt cache was read).
//
// 59:00, the close: the 1-hour cache expires at 60 min, and the compaction's own request must start while the prefix
// is still cached. The first tick from the opening on falls within a minute of it, so the request starts by 57:00 and
// a compaction of 258K tokens (12.5 s on the author's machine) is done well before 60: unless Claude Code's own compaction still
// runs then, which every tick waits for (register.ts, compacting), past 59:00 too.
//
// 56:00, the opening: Claude Code's own idle compaction starts at 54 min and goes first when it isn't refused. A call of
// ours while it runs is refused (it holds the turn guard), and with one try per stretch the log would show a refusal
// that was no one's choice, and a re-send would go out for nothing. Most of its compactions are over by 56:00 (on the author's machine a p95 of 117 s
// when this was set, later 172 s, and 206 s in a session of a large context), and a tick that comes while one still runs leaves the stretch to the
// next (register.ts, compacting): the window holds three.
// 56 is also under the 57 at which a try could start too late for the cache.
export const WINDOW_OPENS_MS = 56 * MINUTE
export const WINDOW_CLOSES_MS = 59 * MINUTE

// The heartbeat. The window is 3 minutes wide, so a tick that runs a minute or two late still finds it open. One long
// `after` timer would die with its worker.
export const TICK_MS = MINUTE

// Claude Code's own idle threshold: max(100000, CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS ?? 200000) (its docs). The same knob, floor and default, so one
// setting moves both. CLAUDE_CODE_IDLE_THRESHOLD_MINUTES and CLAUDE_CODE_IDLE_TOKEN_THRESHOLD look related but aren't: they only time the hint that a
// /clear would save tokens, and move neither the built-in's timing nor its threshold, so they are ignored here (not documented; check it after an
// update).
export const MIN_TOKENS_FLOOR = 100_000
export const MIN_TOKENS_DEFAULT = 200_000

// The forms of a whole number that Claude Code takes for that variable, so that a value reads the same here as there (not documented; check it after an
// update): plain digits, digits grouped in threes by one of these marks throughout (200_000, 200,000), or an exponent that comes out whole (2e5). A sign and
// white space around it are fine; the last two forms have a length limit. Anything else, and any number under 1, is unset.
const GROUP_MARKS = ['_', ',', ' ', '\u00A0', '\u202F'] // the last two, a no-break and a narrow no-break space, as escapes: an editor could turn them into plain ones
const LONGEST = 32

const isDigits = (text: string) => /^\d+$/.test(text)

function wholeNumber(raw: string): number | undefined {
  const text = raw.trim()
  const digits = text.startsWith('+') ? text.slice(1) : text // a `-` stays, and makes it no number of at least 1 in every form
  const mark = GROUP_MARKS.find(each => digits.includes(each))
  let value = NaN
  if (isDigits(digits)) value = Number(digits)
  else if (text.length > LONGEST) return undefined
  else if (mark !== undefined) {
    const [head = '', ...groups] = digits.split(mark)
    if (isDigits(head) && head.length <= 3 && groups.every(group => isDigits(group) && group.length === 3)) value = Number(head + groups.join(''))
  } else if (/e/i.test(text) && !/[^\de.+-]/i.test(text)) value = Number(text) // Number judges the exponent's form; of these characters it takes no other form with an `e`
  return Number.isInteger(value) && value >= 1 ? value : undefined
}

/** The context size at which an idle session compacts, from CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS (undefined: unset). */
export function minTokens(raw: string | undefined): number {
  const value = raw === undefined ? undefined : wholeNumber(raw)
  return Math.max(MIN_TOKENS_FLOOR, value ?? MIN_TOKENS_DEFAULT)
}

/**
 * The size under which an idle session goes cold and an ask is refused: the threshold, or 200K (MIN_TOKENS_DEFAULT) when the threshold is raised
 * above that. So a raised threshold moves only where idle compaction starts: from this size to under the threshold (the band) an idle stretch is not
 * compacted but kept warm (`under-threshold`), as a warm re-send costs about a twentieth of the context at the input price on Opus and Sonnet 5.5
 * and 5.6 and a cold return about twice the context, and an ask is taken. At or under the default threshold the band is empty.
 */
export function coldBelow(minTokens: number): number {
  return Math.min(minTokens, MIN_TOKENS_DEFAULT)
}

/** What a tick knows. A field left undefined hasn't been read yet; decide asks for it when it matters. */
export type Facts = {
  now: number
  /** When the main loop last sent a model request; undefined: none in this session yet ($.state outlives a reload of the mod). */
  lastStep?: number
  /** The request (its `lastStep`) whose stretch has been decided; undefined: none yet. */
  decidedStep?: number
  /**
   * When the stretch's cache was last read, if not by its request: the start of its keep-alive's last fork (the keep's
   * `last`, while the stretch waits for its own work). The window is measured from it; undefined: from `lastStep`.
   */
  lastRead?: number
  /** The forks the stretch's keep-alive has sent (the keep's `n`); undefined: none. At KEEP_CAP own work is no longer asked. */
  forks?: number
  /** An off switch is on (isOff in core.ts): the mod does nothing, and says nothing. */
  off?: boolean
  /**
   * The session's own work still runs (core.ts, ownWorkOf): a subagent that isn't done in the live agent list, or an own
   * background task (a shell, a workflow, a Monitor tool's or an MCP monitor) in the snapshot the last Stop or SubagentStop wrote.
   */
  ownWork?: boolean
  /** The context's size in tokens; null: Claude Code has no figure (until the first response after a compaction). */
  context?: number | null
  /** The main conversation's prompt cache lives 5 minutes, not the hour the window assumes (read with the context: core.ts, contextOf). */
  fiveMinutes?: boolean
  /** The threshold, from minTokens(). */
  minTokens?: number
  /** The prompt box's draft. */
  draft?: string
  /** Whether a dialog holds the keys: 'unknown' when the box gave no clear answer. */
  dialog?: 'none' | 'open' | 'unknown'
  /** Whether another live process has this session open: 'unknown' when the session records couldn't be read through. */
  open?: 'no' | 'yes' | 'unknown'
  /** Whether compact-hold holds this session: 'unknown' when it couldn't be asked. */
  held?: 'no' | 'yes' | 'unknown'
  /** When the main loop of this conversation last sent a model request, in whichever process, in ms (core.ts, newestRequestOf); 0: none is noted. */
  newestRequest?: number
}

export type Fact = 'off' | 'ownWork' | 'context' | 'minTokens' | 'draft' | 'dialog' | 'open' | 'held' | 'newestRequest'

export type SkipReason =
  | 'off'
  | 'small'
  | 'cold'
  | 'under-threshold'
  | 'no-tick-in-window'
  | 'own-work'
  | 'draft'
  | 'dialog'
  | 'prompt-unknown'
  | 'open-elsewhere'
  | 'open-unknown'
  | 'held'
  | 'hold-unknown'
  | 'older-copy'

/**
 * The reasons that end a stretch without a line, because it never was a candidate: the mod was switched off, or the
 * session was too small (no context figure counts as small). The log explains why a session that was big enough went
 * cold, so a stretch that ends on one of these leaves no line, and no file for a session with no other. (A compaction
 * of Claude Code's own leaves no context figure until the next response, so it reads as small and stays unlogged: the
 * transcript has its own compact_boundary.)
 */
export const SILENT_REASONS: readonly string[] = ['off', 'small'] satisfies readonly SkipReason[] // a renamed reason fails to compile

export type Action =
  /** Nothing to do at this tick. */
  | { do: 'wait' }
  /** Read this fact, then ask again. */
  | { do: 'read'; fact: Fact }
  /**
   * No compaction: log why (register.ts logs none for SILENT_REASONS). The stretch is decided, except for `own-work`, the wait
   * (logged once per stretch; the keep-alive forks, and the next window asks again).
   */
  | { do: 'skip'; reason: SkipReason }
  /** Compact the session. */
  | { do: 'compact' }

/** A read that failed, which register.ts ends the tick with as it would a skip: logged as `error`, with the read in `detail`. */
export type Failed = { do: 'skip'; reason: 'error' }

/**
 * The next step of a tick. register.ts marks the stretch decided (decidedStep = lastStep) at the first step that commits
 * (below), before it acts on it. Cheapest checks first; each read is asked for only once every check before it passed.
 */
export function decide(f: Facts): Action {
  if (f.lastStep === undefined || f.decidedStep === f.lastStep) return { do: 'wait' }
  // The window runs from the last cache read: the request, or the last fork of an own-work wait.
  const idle = f.now - (f.lastRead ?? f.lastStep)
  if (idle < WINDOW_OPENS_MS) return { do: 'wait' }
  // While a switch is on the mod is silent, so nothing else is read.
  if (f.off === undefined) return { do: 'read', fact: 'off' }
  if (f.off) return { do: 'skip', reason: 'off' }
  // No tick ran inside the window (the process slept, or the host was too loaded for a tick): the cache may be cold
  // already, so nothing is compacted. A check that couldn't look is no evidence of "small", so this is logged at any size.
  if (idle > WINDOW_CLOSES_MS) return { do: 'skip', reason: 'no-tick-in-window' }
  // The session's own work still runs: the decision waits, and the session is kept warm meanwhile, whatever its size
  // (KEEP_REASONS), so the size isn't read. Not at the keep-alive's cap: work that never
  // ends (a dev server, a monitor with no end, a hung subagent) would leave the session cold and uncompacted there, where with
  // no work a session over the threshold is compacted at 56 minutes. That compaction may run cold though each fork read the cache: the one on the author's
  // machine (2026-12-12) read 21K from it and sent 333K (cause not proven), still about half of a cold return. The cap is the bound on holding warm (KEEP_CAP).
  if ((f.forks ?? 0) < KEEP_CAP) {
    if (f.ownWork === undefined) return { do: 'read', fact: 'ownWork' }
    if (f.ownWork) return { do: 'skip', reason: 'own-work' }
  }
  if (f.context === undefined) return { do: 'read', fact: 'context' }
  if (f.minTokens === undefined) return { do: 'read', fact: 'minTokens' }
  // No context figure (right after a compaction, or a /clear) is small too: there is nothing to judge by.
  if (f.context === null || f.context < coldBelow(f.minTokens)) return { do: 'skip', reason: 'small' }
  // On the 5-minute cache the context went cold about 50 minutes ago: a compaction would read it all at the full input price, for a person who may not come
  // back, and a re-send would write it all again. So neither, as Claude Code's own idle compaction has it (its docs: on the one-hour cache only).
  if (f.fiveMinutes) return { do: 'skip', reason: 'cold' }
  // The band, from 200K to under a threshold raised above it: not compacted, and kept warm (KEEP_REASONS) to the cap, as under a
  // hold. Nothing after this is read, as nothing is compacted. At the default threshold the band is empty.
  if (f.context < f.minTokens) return { do: 'skip', reason: 'under-threshold' }
  // No check of a usage limit: at one the compaction fails like anyone's request (the server refuses it at once), and its
  // refusal is logged and starts the stretch's keep-alive as any refusal does; that keep-alive's first fork is refused too,
  // which ends it (register.ts, the header).
  if (f.draft === undefined) return { do: 'read', fact: 'draft' }
  if (f.draft !== '') return { do: 'skip', reason: 'draft' }
  // The dialog probe runs only on an empty draft: over a draft it would move the cursor.
  if (f.dialog === undefined) return { do: 'read', fact: 'dialog' }
  if (f.dialog === 'open') return { do: 'skip', reason: 'dialog' }
  if (f.dialog === 'unknown') return { do: 'skip', reason: 'prompt-unknown' }
  // Open in another process: compacting here would write a boundary into a transcript someone else is extending.
  if (f.open === undefined) return { do: 'read', fact: 'open' }
  if (f.open === 'yes') return { do: 'skip', reason: 'open-elsewhere' }
  if (f.open === 'unknown') return { do: 'skip', reason: 'open-unknown' }
  if (f.held === undefined) return { do: 'read', fact: 'held' }
  if (f.held === 'yes') return { do: 'skip', reason: 'held' }
  if (f.held === 'unknown') return { do: 'skip', reason: 'hold-unknown' }
  // A request later than this window's own last one: another process has gone on with the session since, so this copy is the older one, and a summary of
  // it would take that process's turns out of the next resume's context. Claude Code's own idle compaction refuses this too; $.session.compact doesn't.
  if (f.newestRequest === undefined) return { do: 'read', fact: 'newestRequest' }
  if (f.newestRequest > f.lastStep) return { do: 'skip', reason: 'older-copy' }
  return { do: 'compact' }
}

/**
 * Whether a step of decide's (or a read that failed) decides the stretch: register.ts marks it decided before it acts, so a
 * hot reload in the middle of a long compaction or a slow read after own work (a worker runs one tick's idle part at a time,
 * register.ts, tick, and a reload's worker starts that over) and the ticks after a refusal all find it decided. Every end
 * does but the own-work wait, and every read after own work was asked (the decision proper; the two before it, the off switches
 * and own work, are quick reads of settings, the environment and the agent list).
 */
export function commits(action: Action | Failed): boolean {
  switch (action.do) {
    case 'wait':
      return false
    case 'compact':
      return true
    case 'read':
      return action.fact !== 'off' && action.fact !== 'ownWork'
    case 'skip':
      return action.reason !== 'own-work'
  }
}

// The keep-alive: a stretch the decision could not compact for a safe reason is kept warm instead, by re-sending the
// main thread's last request ($.model.fork) once per window, so the next message reads the context from the cache.

/**
 * The decision's skips that start a keep-alive: the person may be there (a draft, a question or permission prompt),
 * the person keeps the context on purpose (a hold), Claude Code refused the compaction (`refused`, `blocked`, which
 * register.ts sees from the compaction call), the session waits for its own work (`own-work`: a keep-alive then
 * has no size floor, KeepFacts.work), or the context is in the band under a raised threshold (`under-threshold`, coldBelow).
 * Not after `open-elsewhere` or `older-copy` (another process), a check that couldn't tell, a missed
 * window, or for a session that was never a candidate (off, small). The keep-alive of an own-work wait goes on when the decision
 * at a later window skips for one of these (its fork count carried), and ends when it skips for another (register.ts, tick).
 */
export const KEEP_REASONS: readonly string[] = ['draft', 'dialog', 'held', 'refused', 'blocked', 'own-work', 'under-threshold'] satisfies readonly (
  | SkipReason
  | 'refused'
  | 'blocked'
)[]

// The most forks one stretch sends: 13, which keeps the cache warm about 13 hours after the stretch's request (the
// first fork, in the decision's own tick, carries it to about 116 minutes, and each later one adds about 57). Measured
// on the author's machine (2026-11-13): idle stretches of 200K and more, replayed through caps of 1 to 48, pricing a
// fork at 0.1 x the context and a cold return at 2.0 x, with boots and quit-and-resume gaps ending the keep-alive. 13
// saves the most for the stretches with a turn in flight (most of them with a question open), and is within 1% of the
// best for all stretches (the best is 12 if sessions that never came back went on running, 14 if they didn't). Past 13,
// forks cost more than the rare later returns save. Re-priced for a fork that pays the last request's new part in full
// (a last reply that was only a tool call; isHit), the best stays 13 for a turn in flight.
// Opus and Sonnet 5.5 and 5.6 charge half of that for a fork, 0.05 x the context. Measured again at that price
// (2026-12-28) on the stretches kept warm since: about 1 in 100 of them had reached 13, and the best cap, 18, would
// have saved at most 0.6% more, all of it on a few of those. So 13 stays. It is under the break-even, where the
// forks and the read on return cost as much as one cold re-send: 19 forks at 0.1, 39 at 0.05.
// At the cap an own-work wait is decided as any stretch (decide asks no more for own work), so a session over the
// threshold is compacted there instead of left cold (the one such compaction seen read almost nothing from the cache:
// decide's note); one in the band under a raised threshold (coldBelow) is `under-threshold` there, and its keep-alive,
// at the cap, stops: cold and uncompacted.
export const KEEP_CAP = 13

// The fork's one message, from a live probe (2026-11-13, Haiku 5.5): 3 output tokens in 10 of 11 forks. Other wordings
// made the model try a tool, which every fork has denied, and that costs a second request.
export const PAUSED = 'The conversation is paused. Do not continue the task. Do not call any tools: none exist. Output only a single period.'

/**
 * A kept stretch, in $.state. It has no field for what it is kept for: whether the stretch waits for its own work is the
 * tick's decision (KeepFacts.work), so no value left in $.state across a reload can claim it. A key that this type does
 * not name is ignored.
 */
export type Keep = {
  /** The stretch: its request's time (`lastStep`). A new request moves `lastStep`, which ends the keep-alive. */
  step: number
  /** When the cache was last read: the stretch's request at first, then each fork's start. */
  last: number
  /** The forks sent so far. */
  n: number
}

/** What a keep-alive tick knows. A field left undefined hasn't been read yet. */
export type KeepFacts = {
  now: number
  lastStep?: number
  /** The kept stretch; null or undefined: none. */
  keep?: Keep | null
  /**
   * This tick's decision answered own work (`skip own-work`: register.ts, tick, passes it): the keep-alive then has no size
   * floor, so a session is kept warm while its own subagent, shell, monitor or workflow runs. Undefined or
   * false for every other tick: the keep-alive of a decided stretch, one a reload found, and a later window's skip for a
   * draft or a hold. The decision asked the work just now, so nothing stale can keep a small session warm.
   */
  work?: boolean
  /** As in Facts. */
  off?: boolean
  context?: number | null
  fiveMinutes?: boolean
  minTokens?: number
  open?: 'no' | 'yes' | 'unknown'
}

/**
 * Why a keep-alive ends before a fork. `off` (a switch turned on since the decision) and `small` (no context figure, or
 * below coldBelow, the threshold or 200K under a raised one, for one not kept for own work) are silent.
 */
export type KeepStop = 'off' | 'small' | 'cold' | 'cap' | 'missed-window' | 'open-elsewhere' | 'open-unknown'

export type KeepAction =
  /** Nothing to do at this tick. */
  | { do: 'wait' }
  /** Read this fact, then ask again. */
  | { do: 'read'; fact: 'off' | 'context' | 'minTokens' | 'open' }
  /** The keep-alive ends: register.ts removes `keep`, marks the stretch decided, then logs why (nothing for `off` or `small`). */
  | { do: 'stop'; reason: KeepStop }
  /** Re-send, after writing `keep` with this fork counted. */
  | { do: 'fork' }

/**
 * The next step of a keep-alive tick. The window is the decision's own, measured from `last`, so the first fork comes in
 * the decision's tick. No compaction is retried, and the draft, the dialog and the hold the decision judged are not judged
 * again. Only what decides whether a fork still makes sense is checked before each one: the off switches, the cap, the
 * context, another process that has the session open. Not whether one has gone on with it and closed (`newestRequest`, asked before a compaction only): a
 * re-send of an older copy costs a cache read and changes nothing. An own-work wait comes here in the same tick as its decision's `own-work`, which asked again whether the work
 * still runs (decide); at its cap that decision decides the stretch instead, so the cap here ends any keep-alive that is still running.
 */
export function keepAlive(f: KeepFacts): KeepAction {
  const keep = f.keep
  // No keep-alive, or a new request since (a new stretch): nothing to do, and nothing to clean up.
  if (keep == null || keep.step !== f.lastStep) return { do: 'wait' }
  const idle = f.now - keep.last
  if (idle < WINDOW_OPENS_MS) return { do: 'wait' }
  // An off switch turned on since the decision stops the keep-alive, silently, as the decision is silent while one is on:
  // a person who turns idle compaction off two hours into a question-open stretch doesn't get the forks that are left.
  if (f.off === undefined) return { do: 'read', fact: 'off' }
  if (f.off) return { do: 'stop', reason: 'off' }
  if (keep.n >= KEEP_CAP) return { do: 'stop', reason: 'cap' }
  // No tick ran inside the window: the entry may have lapsed, and a fork on a cold cache writes the whole context.
  if (idle > WINDOW_CLOSES_MS) return { do: 'stop', reason: 'missed-window' }
  // Claude Code compacted (its own idle compaction, /compact) or the context is gone: a fork would keep a stale prefix. Under
  // coldBelow (the threshold, or 200K under a raised one, so a stretch kept in the band lives down to 200K) it stops too, unless
  // this tick's decision answered own work, which keeps it warm at any size.
  if (f.context === undefined) return { do: 'read', fact: 'context' }
  if (f.minTokens === undefined) return { do: 'read', fact: 'minTokens' }
  if (f.context === null || (!f.work && f.context < coldBelow(f.minTokens))) return { do: 'stop', reason: 'small' }
  if (f.fiveMinutes) return { do: 'stop', reason: 'cold' } // a wait for own work reaches here with no such check (decide asks the work first)
  // The session resumed in another process: forking this process's stale copy would keep the wrong prefix warm.
  if (f.open === undefined) return { do: 'read', fact: 'open' }
  if (f.open === 'yes') return { do: 'stop', reason: 'open-elsewhere' }
  if (f.open === 'unknown') return { do: 'stop', reason: 'open-unknown' }
  return { do: 'fork' }
}

/**
 * Whether a fork read the context from the cache: it read at least half the context and wrote under half.
 * - Half, for the read: a warm fork read 99.9% or more of the context in every long-context probe. A fork misses the last
 *   request's own new part when that request's reply was only a tool call (a question or permission prompt with no
 *   sentence before it; seen live in both permission modes), a median of 0.5% of the context with a question open
 *   (measured on the author's machine, an upper bound). A cold one reads only the system prefix shared across
 *   sessions: 27,615 tokens at the median, 30,434 at the p95 and 42,903 at most (first requests of sessions on the
 *   author's machine, 2026-11-16), which is 15.2% of a context of 200K at the p95 and 21.5% at most, and less in a
 *   larger one.
 * - No floor under that, for a small context (the keep-alive keeps one warm while the session's own work runs, at any size:
 *   a floor under the read would judge such a fork cold, and end the keep with a `cold` line though the cache is warm). Under twice the shared prefix (about 61K
 *   at the p95 above) a cold fork's read passes half the context, and the fork is called kept. It wrote the part it didn't
 *   read (under half the context, about 30K at most there), which makes the cache warm again, so the next fork is a true hit: one
 *   cache write of that part, no runaway. Other keep-alives start only from coldBelow, where half the context is above the
 *   prefix.
 * - Half is also a cost guard. The part a fork doesn't read is sent at the full input price, and a fork doesn't write
 *   it either, so every later fork pays it again: 1.0 times its size against 0.05 for a read on Opus and Sonnet 5.5 and 5.6. Live (2026-11-13, Opus in
 *   auto mode, a last message of two file reads, 61% of an 85K context) a fork on a warm cache read 32,978, wrote 276
 *   and sent 51,872 uncached. Each later fork would pay more than half a context at the full price, so the keep-alive
 *   stops there (`uncached`), although the cache is warm.
 * - The write test: a fork's usage is summed over its requests. A cold fork that tries a tool writes the context in its
 *   first request and reads it in its second, so its read alone would pass.
 */
export function isHit(usage: ModelUsage, context: number): boolean {
  return usage.cache_read_input_tokens >= context / 2 && usage.cache_creation_input_tokens < context / 2
}

/**
 * What a fork's result means for the stretch: still warm (`kept`), or the stop it ends in. A reply with no usage to judge
 * (an API error, an abort, nothing to fork) is `error`; one that answered, or answered with no text, is judged by its
 * usage. Not a hit is `uncached` when the fork sent half the context or more uncached (`input_tokens`): the cache was
 * warm, but most of the context lies past what it holds (a last request's part over half the context, as in the 85K live
 * run). Else `cold`: what it neither read nor sent uncached it wrote, so the entry had lapsed or the model changed (this rule, not "wrote half or more", which would call a cold fork of a large context
 * (over twice the shared prefix, about 61K at the p95 above) uncached: it writes the rest of the context, which is over half of it).
 */
export function afterFork(result: ModelForkResult, context: number): 'kept' | 'cold' | 'uncached' | 'error' {
  if (!result.isAnswered && result.reason !== 'empty-reply') return 'error'
  if (isHit(result.usage, context)) return 'kept'
  return result.usage.input_tokens >= context / 2 ? 'uncached' : 'cold'
}

// The ask: an agent at a milestone, its progress file up to date, asks for a compaction at the end of its turn
// (mcp__idle-compact__compact_when_done), and is woken after it to read the file and go on. Nothing above changes for it.

/** Why an ask is refused. judgeAsk judges them in this order, and the first that applies is the answer. */
export type AskRefusal = 'subagent' | 'path' | 'held' | 'hold-unknown' | 'small'

/** What the tool's call knows. A field left undefined hasn't been read yet. */
export type AskFacts = {
  /** The subagent that called, as the call's event carries it; undefined for the main session. */
  agentId?: string
  /** The progress file's path as the call gave it (`progress`, else `path`): whatever the model sent. */
  progress: unknown
  /** Whether that path leads to a file. */
  file?: boolean
  /** As in Facts. */
  held?: 'no' | 'yes' | 'unknown'
  /** The context's size; null: Claude Code has no figure (right after a compaction), or it couldn't be read. */
  context?: number | null
  minTokens?: number
}

export type AskAction =
  /** Read this fact, then ask again. */
  | { do: 'read'; fact: 'file' | 'held' | 'context' | 'minTokens' }
  /** Answer the call with this refusal: nothing is compacted. */
  | { do: 'refuse'; code: AskRefusal }
  /** Write the ask: the session compacts when the turn ends. */
  | { do: 'accept' }

/**
 * The tool's answer, given while the agent is still there to read it: after the turn only the wake-up can tell it anything.
 * Judged here: that the caller is the main session, that the path is a file, that no hold is set, and the context's size.
 * Not judged here: a hold set during the turn (register.ts asks it again at the turn end), `DISABLE_COMPACT` (never read at
 * the call: the engine refuses the compaction at the turn end, and the did-not-run wake-up says so), a PreCompact hook, and
 * a turn of the person's that holds the conversation by then.
 *
 * The floor is coldBelow, so an ask in the band is taken. It checks size only: a session under it is not compacted at a
 * milestone, as it is not when idle.
 * Of the idle decision's other checks only the hold is asked of an ask (above), not a draft, a dialog or another process with
 * the session open. Without a floor, a woken agent that reaches for the tool again would compact in a loop with nobody watching.
 */
export function judgeAsk(f: AskFacts): AskAction {
  // A subagent compacting would compact its parent's conversation, which isn't its own to shed.
  if (f.agentId !== undefined) return { do: 'refuse', code: 'subagent' }
  // The wake-up tells the agent to read this file: one that isn't a file would wake it to nothing.
  if (typeof f.progress !== 'string' || !f.progress.startsWith('/')) return { do: 'refuse', code: 'path' }
  if (f.file === undefined) return { do: 'read', fact: 'file' }
  if (!f.file) return { do: 'refuse', code: 'path' }
  if (f.held === undefined) return { do: 'read', fact: 'held' }
  if (f.held === 'yes') return { do: 'refuse', code: 'held' }
  if (f.held === 'unknown') return { do: 'refuse', code: 'hold-unknown' }
  if (f.context === undefined) return { do: 'read', fact: 'context' }
  if (f.minTokens === undefined) return { do: 'read', fact: 'minTokens' }
  if (f.context === null || f.context < coldBelow(f.minTokens)) return { do: 'refuse', code: 'small' }
  return { do: 'accept' }
}

/**
 * What a $.session.compact that threw means for an ask, from the engine's words (2.1.325), which the call puts after the
 * plugin's name and `$.session.compact: `:
 * - `busy`: any turn that isn't the agent's has begun (seen: a prompt of the person's queued during the asking turn, and a
 *   typed /compact). The ask is put back: that turn's end takes it again, so the person's prompt goes first and the
 *   milestone still happens; a /compact compacts, and its SessionStart settles the ask. The call has three texts:
 *   "a turn is running (<id>)" once the turn is bound (two runs of a live probe), "a turn is in flight; the
 *   conversation compacts between turns" while it holds the turn guard before that (the live check of 2026-11-14,
 *   where the queued turn began during the hold's check at the turn end), and "a newer turn began", when a turn begins
 *   during the summary (not documented; check it after an update). The "in flight" text is also what the call gets while
 *   Claude Code's wait dialog is open after a turn cut off by a usage limit (seen live: refused within milliseconds, no
 *   request): busy, so that ask waits for the next completed turn, with no wake-up.
 * - `canceled`: "Compaction canceled.": the person pressed Esc during it, and has taken over (seen in a live probe).
 * - `refused`: anything else (DISABLE_COMPACT, too few messages, a host that can't): it did not run, and the agent is told.
 */
export function afterThrow(message: string): 'busy' | 'canceled' | 'refused' {
  if (/\ba turn is (running|in flight)\b|\ba newer turn began\b/.test(message)) return 'busy'
  if (/\bCompaction canceled\./.test(message)) return 'canceled'
  return 'refused'
}

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)
const isNumber = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)

function parsed(text: string): unknown {
  try {
    return JSON.parse(text)
  } catch {
    return undefined
  }
}

/** The transcript's newest main-thread assistant line: its uuid (kept for the seam alone), its `timestamp` in ms, and whether it records a request refused at a usage limit. */
export type MainLine = { uuid: string | null; at: number; cut: boolean }

/**
 * The newest main-thread assistant line of a piece of the transcript: `type: "assistant"` and `isSidechain: false`, with a
 * `timestamp` that parses; later `system`, `queue-operation`, `user` and bookkeeping lines are passed over, and so is a line
 * whose JSON doesn't parse. A synthetic error line (model `<synthetic>`; an API error, the usage limit: `isApiErrorMessage` true) is such a line too: it
 * records a request that ran. Any other synthetic line is passed over: Claude Code writes some of its own at a start (seen on 2.1.353), and one would
 * settle an owed wake-up that no request had answered. The piece after the last newline (a torn line still being written, or nothing) is passed over,
 * and so is the first line unless the piece starts the file (`isFileStart`): a read from the middle cuts it. Null when none.
 *
 * `cut`: the line records a request refused at a usage limit, in our own strict form (text from outside never decides on
 * its own; never the message's text): `apiError` "usage_limit_reached" and `quotaLimits` an object, as seen on 2.1.337. A
 * transient 429 (its `error` is "rate_limit" too) and a credits refusal (`billing_error`) carry neither field: `cut` is
 * false for both.
 */
export function newestMainLine(chunk: string, isFileStart: boolean): MainLine | null {
  const lines = chunk.split('\n')
  lines.pop() // after the last newline
  const first = isFileStart ? 0 : 1
  for (let i = lines.length - 1; i >= first; i--) {
    const line = lines[i] as string
    // A cheap look first: a transcript's lines run to megabytes, and this text appears unescaped only as a key and its value.
    if (!line.includes('"assistant"')) continue
    const entry = parsed(line)
    if (!isRecord(entry) || entry.type !== 'assistant' || entry.isSidechain !== false || typeof entry.timestamp !== 'string') continue
    if (isRecord(entry.message) && entry.message.model === '<synthetic>' && entry.isApiErrorMessage !== true) continue // Claude Code's own line, no request
    const at = Date.parse(entry.timestamp)
    if (!Number.isFinite(at)) continue
    return { uuid: typeof entry.uuid === 'string' ? entry.uuid : null, at, cut: entry.apiError === 'usage_limit_reached' && isRecord(entry.quotaLimits) }
  }
  return null
}

/** Why the record was written: the ask's own compaction, another compaction that settled the ask, or an ask that did not run. */
export type AskWhy = 'compacted' | 'other-compaction' | 'did-not-run'
/**
 * The mod's record of an ask, `<config dir>/idle-compact/<session id>.ask.json`: the progress file, the session, when it
 * was written (ms), why, and the wake-up's full text; `settled` (ms) once the ask was answered.
 */
export type AskRecord = { progress: string; session: string; at: number; why: AskWhy; wake: string; settled?: number }

const ASK_WHYS: readonly string[] = ['compacted', 'other-compaction', 'did-not-run']

/** The record in `text` when it is of `sessionId`, open or settled; null when another session's or in another form (a `settled` of any form is read as the time: the mod writes a number or none, and every reader tests only for its absence). */
export function recordOf(text: string, sessionId: string): AskRecord | null {
  const data = parsed(text)
  if (!isRecord(data)) return null
  const { progress, session, at, why, wake, settled } = data
  if (typeof progress !== 'string' || session !== sessionId || !isNumber(at) || typeof why !== 'string' || !ASK_WHYS.includes(why) || typeof wake !== 'string') return null
  return { progress, session, at, why: why as AskWhy, wake, ...(settled === undefined ? {} : { settled: settled as number }) }
}

/** The record in `text` when it is open (no `settled`) and of `sessionId`; null when settled, another session's, or in another form. */
export function openRecordOf(text: string, sessionId: string): AskRecord | null {
  const asked = recordOf(text, sessionId)
  return asked !== null && asked.settled === undefined ? asked : null
}

/**
 * Whether the session is owed its wake-up: an open record, and no main-thread assistant line at or after its time (no request
 * has run since: a prompt of the person's or a hand-back answers it, and a local slash command, which writes no assistant line,
 * doesn't).
 */
export function isOwed(record: AskRecord | null, newest: MainLine | null): boolean {
  return record !== null && record.settled === undefined && (newest === null || newest.at < record.at)
}

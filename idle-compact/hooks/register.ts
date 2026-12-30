// idle-compact: compacts an idle interactive session before its 1-hour prompt cache expires, when Claude Code's own
// idle compaction didn't. See the mod's README (idle-compact/README.md) and decide.ts, which holds every rule.
//
// The idle decision: one per idle stretch. The first heartbeat tick from the window's opening on marks the stretch decided,
// runs every check once, and compacts or logs why not; what leaves it undecided for the next window is a wait for the session's own
// work (below). No compaction is retried. The state is two numbers, and a third value for the keep-alive. A tick
// acts on its decision only: when the decision says `wait` for an undecided stretch the tick ends, so nothing forks or stops
// in a tick whose decision did not see the window, which the keep-alive's own clock read could find open (tick).
//
// The keep-alive: a stretch the decision skipped for a safe reason (KEEP_REASONS) is kept warm by re-sending the main
// thread's last request once per window ($.model.fork), until a new request, the cap, an off switch turned on, or a fork
// that finds the cache cold.
//
// Own work: while the session's own work runs, the decision waits instead, undecided, and the keep-alive forks at each
// window; the decision asks again at the next one (decide.ts, the header). Own work is a subagent of the live agent list,
// or what the last Stop or SubagentStop (any agent's: the keep-alive's own fork raises one) listed in `background_tasks`
// (ownWorkOf, noteBackground). Meanwhile Claude Code's own idle compaction is held off (heldOff).
//
// Failing working: every call on $ is guarded but the tool's answer (answerAsk), where a read that throws fails that one tool call:
// the agent sees the error, and no ask is stored. Anything else that throws costs this decision and leaves the session alone, except
// the two reads of own work, which count as none when they fail (a failed agent list as no agent, an unreadable snapshot as
// none, one error line each): the decision then goes on as it would with no own-work check. Nothing here can break a turn.
// What shows in the session: the compaction's own notice and one dim line of ours after each compaction the mod made (notify,
// and the ask's), the ask's wake-up prompt, and, while Claude Code's own idle compaction is held off, its line with our reason
// (HELD_OFF).
//
// The ask (answerAsk and the functions after it through wakeAfterOther, and askTick, the ask's part of a tick): a tool the
// agent calls at a milestone, a compaction at the end of its turn, and a prompt that wakes it to read its progress file. The
// ask's record (<config dir>/idle-compact/<id>.ask.json) is written before the compaction and owes the wake-up until it is
// answered, so a reload during the compaction does not lose it: a tick wakes a record still owed.
//
// At a usage limit the mod's requests fail like anyone's: the server refuses them at once, so the mod has no check of its own
// there. A refused compaction is logged and starts the stretch's keep-alive as any refusal does, whose first fork is refused too
// and ends it. An ask whose compaction is refused sends its did-not-run wake-up; where Claude Code continues the cut-off turn
// itself at the reset (its autoContinueAtUsageLimit setting), that continuation runs too. Where Claude Code's wait dialog is
// open at the turn's end, the compaction is refused as busy instead: the ask is put back for the next completed turn, with no
// wake-up (one sent then would queue until the person answers the dialog), and nothing is lost: the progress file is current.
//
// The gate: every act the mod makes of its own accord that shows in, or changes, the conversation that runs (a compaction, the
// keep-alive's re-send, a wake-up, a dim line) is made through `inConversation`, the one place that asks which conversation runs
// and makes the act in the same step, with nothing awaited between the answer and the engine's call. A hook's answer (the
// held-off skip, the reminder) is not such an act: it answers the event in hand. A /clear or an in-process /resume lands
// in the reads that come before any act, and a check placed among them is not the last await before the act; so there is
// no check of the conversation among them. What the reads stop early (the tick's checks,
// decideAfterAsk's first look) are early exits: they save work and stop a read across a switch, and guard no act.
//
// The reminder: one line of context after a compaction, or a clear, start, resume or fork of the main session (a headless one: after a
// compaction only), pointing at the progress file.
//
// hooks/machine.ts is an empty seam (its header says what for). Its functions are called at fixed points below, each marked
// `the seam`.
import type { EngineInterface, ModelForkResult, Register, SessionCompactResult, TurnCompleteReason } from 'claude-code'

import {
  configDirOf,
  conversationNow,
  DETAIL_CHARS,
  GAVE_WAY,
  holdOf,
  inConversation,
  lineRead,
  messageOf,
  noteError,
  noteRequest,
  openOf,
  ownWorkOf,
  read,
  record,
  report,
  say,
  sessionHeard,
  setSessionHeard,
  setSwitchEnded,
  switchEnded,
  switchSeen,
  textOr,
  turnInFlight,
  UNCONFIRMED,
  UNLESS,
} from './core'
import type { AskLine } from './core'
import {
  afterFork,
  afterThrow,
  coldBelow,
  commits,
  decide,
  isOwed,
  judgeAsk,
  keepAlive,
  KEEP_REASONS,
  openRecordOf,
  PAUSED,
  recordOf,
  SILENT_REASONS,
  TICK_MS,
} from './decide'
import type { Action, AskFacts, AskRecord, AskRefusal, AskWhy, Facts, Failed, Keep, KeepFacts, KeepStop } from './decide'
import { onClear, onFlight, onNewStretch, onStopFailure, onStopOrBatch, onTickAtLimit, onTickNoAsk, onToolBatch } from './machine'

// The state: when the main loop last sent a model request, and the request whose stretch has been decided. A stretch is
// new whenever the two differ, and it is decided at most once.
const LAST_STEP = { plugin: 'idle-compact', key: 'lastStep' } as const
const DECIDED_STEP = { plugin: 'idle-compact', key: 'decidedStep' } as const
// The kept stretch (decide.ts, Keep). Only the decision starts one, and every stop writes null, so a stopped keep-alive
// never forks or logs again. A new request needs no write: it moves lastStep, which no longer matches `step`. While the
// stretch waits for its own work, its `last` and `n` are the decision's `lastRead` and `forks` (tick).
const KEEP = { plugin: 'idle-compact', key: 'keep' } as const
// Own work: the main loop's turn in flight (its id from its turn.start to its turn.complete), and the background work the last
// Stop or SubagentStop listed. The turn is read by the hold on Claude Code's own idle compaction (heldOff) and the ask's part
// of a tick (askTick), the background work by the idle decision and heldOff (core.ts, ownWorkOf).
const TURN = { plugin: 'idle-compact', key: 'turn' } as const
const BACKGROUND = { plugin: 'idle-compact', key: 'background' } as const

// This worker's own: a hot reload starts them over, and session.start (which every load runs) sets them again.
let heartbeat: { cancel(): void } | undefined // set only in an interactive session: never a -p run or an SDK host
let heldOffLogged: number | undefined // the stretch (its lastStep; -1 for none) whose held-off line has been written: once per stretch
let heldWakeLogged: number | undefined // the ask's record (its `at`) whose held-back wake-up has its line: once per wake-up, not at every tick
// The one flight the decisions after an ask take, one at a time (queued, tryFly).
let flight: Promise<unknown> = Promise.resolve()
let flying = 0 // decisions queued or running
// A tick's idle part (idleTick) is running: one at a time in this worker, and a tick that finds one running skips its own (tick). No queue:
// the skipped tick waits for nothing, and the next tick after the running one ends looks again.
let idling = false
// Claude Code's own automatic compaction of the main conversation runs (the session.compact hook): the idle part waits for it (idleTick).
let compacting = false

/** Minutes from the request to a time, to a tenth. */
const minutesSince = (step: number, now: number) => Math.round((now - step) / 6000) / 10

/**
 * Writes the line that says why the decision did not compact. The stretch is already marked decided, so no later tick decides it
 * again, but for an own-work wait's: that leaves it undecided, and the next window looks again.
 * The silent reasons (off, small) leave no line: the stretch never was a candidate.
 * Every line of an outcome carries all of that outcome's fields, null when empty.
 * Written through record, which catches: a line that can't be written (a full disk, a failed id read for the file's name) costs only
 * itself, and the decision acts on its skip as it would with the line written.
 */
async function skip($: EngineInterface, step: number, now: number, reason: string, detail?: string): Promise<void> {
  if (SILENT_REASONS.includes(reason)) return
  await record($, { outcome: 'skipped', idleMinutes: minutesSince(step, now), reason, detail: detail ?? null })
}

const kilo = (tokens: number) => `${Math.round(tokens / 1000)}K`

/**
 * The one line our compaction leaves in the session (a dim system notice, not sent to the model, and kept in the
 * transcript): why the context is short when the person is back. Claude Code puts the plugin's name in front, so the
 * line reads "idle-compact: compacted after 56 min idle, 349K → 12K".
 */
async function notify($: EngineInterface, here: string, idleMinutes: number, before: number | null, after: number | null): Promise<void> {
  const size = before !== null && after !== null ? `, ${kilo(before)} → ${kilo(after)}` : ''
  await say($, here, `compacted after ${Math.round(idleMinutes)} min idle${size}`)
}

/**
 * The one $.session.compact() call of the stretch: a compaction, or why there wasn't one (the reason it returns). Made through the gate,
 * for `here`, the conversation the tick began in and the decision read its facts for: the reads (the hold alone 0.54 s cold, 10 s
 * timeout) take long enough for a /clear or an in-process /resume to land, and the call would compact the conversation switched to on the
 * old one's facts. When the gate gives way, the stretch counts as decided (as every decision does) and nothing is compacted: the line says
 * `switch`, with no detail when the mod's own events saw one (switchSeen), else with UNCONFIRMED: the reason `switch` covers a conversation
 * that could not be confirmed too (a failed id read, or an id no event named), and the detail tells them apart.
 */
async function compact($: EngineInterface, facts: Facts, step: number, here: string): Promise<string | undefined> {
  const started = await $.clock.now()
  let result: SessionCompactResult | typeof GAVE_WAY
  try {
    result = await inConversation($, here, () => $.session.compact())
  } catch (error) {
    // A turn running, Claude Code compacting, too few messages, an Esc: the stretch is decided, so it isn't asked again.
    await skip($, step, started, 'refused', messageOf(error))
    return 'refused'
  }
  if (result === GAVE_WAY) {
    await skip($, step, started, 'switch', switchSeen(here) ? undefined : UNCONFIRMED)
    return 'switch'
  }
  if (result.skip !== undefined) {
    await skip($, step, started, 'blocked', result.skip) // a PreCompact hook said no
    return 'blocked'
  }
  const ended = await $.clock.now()
  const idleMinutes = minutesSince(step, started)
  // Before the log write: the person sees it whether or not the file can be written.
  await notify($, here, idleMinutes, result.tokensBefore ?? facts.context ?? null, result.tokensAfter ?? null)
  await report($, {
    outcome: 'compacted',
    idleMinutes,
    contextTokens: facts.context,
    minTokens: facts.minTokens,
    tokensBefore: result.tokensBefore ?? null,
    tokensAfter: result.tokensAfter ?? null,
    durationMs: ended - started,
    usage: result.usage ?? null,
  })
  return undefined
}

/** What a tick's decision came to: nothing yet (`wait`), a compaction, or a skip. */
type Outcome = 'wait' | 'compacted' | { reason: string; detail?: string; facts: Facts }

/**
 * The stretch's decision, when this tick is in its window: marks it decided at the first step that commits (decide.ts,
 * commits: before anything acts), then compacts or skips. Returns the reason it skipped for and what it read, so the
 * keep-alive can start or go on from there.
 *
 * The own-work skip leaves the stretch undecided (the wait): its line is written once per stretch, at the first, when
 * no keep-alive of the stretch runs yet (`lastRead` unset: tick passes the stretch's keep's last fork). A compaction clears
 * that keep-alive before the call, so nothing forks while it runs or after it; a refusal starts it again from what it was
 * (tick).
 */
async function decision($: EngineInterface, first: Facts, here: string): Promise<Outcome> {
  let facts = first
  let isMarked = false
  for (;;) {
    const action = decide(facts)
    if (action.do === 'wait') return 'wait'
    // decide waits whenever lastStep is unknown, so every other action has it.
    const at = facts.lastStep as number
    const mark = async (step: Action | Failed) => {
      if (isMarked || !commits(step)) return
      await $.state.set(DECIDED_STEP, at)
      isMarked = true
    }
    const ended = async (reason: string, detail?: string): Promise<Outcome> => {
      if (reason !== 'own-work' || facts.lastRead === undefined) await skip($, at, facts.now, reason, detail)
      return { reason, detail, facts }
    }
    await mark(action)
    switch (action.do) {
      case 'read': {
        let got: Partial<Facts>
        try {
          got = await read($, action.fact, here)
          // decide asks again for a fact that is still undefined, so one that stays so (an API that changed) would
          // loop here for good: it is an error like a throw.
          if (got[action.fact] === undefined) throw new Error('the answer had no value')
        } catch (error) {
          await mark({ do: 'skip', reason: 'error' })
          return await ended('error', `${action.fact}: ${messageOf(error)}`)
        }
        facts = { ...facts, ...got }
        continue
      }
      case 'skip':
        return await ended(action.reason)
      case 'compact': {
        if (facts.lastRead !== undefined) await $.state.set(KEEP, null) // the stretch's keep-alive (lastRead is its last fork)
        const reason = await compact($, facts, at, here)
        return reason === undefined ? 'compacted' : { reason, facts }
      }
    }
  }
}

/**
 * Ends the keep-alive: `keep` goes first, so whatever happens to the line, nothing forks again; then the stretch is marked
 * decided, as an own-work wait is not until its keep-alive ends (decide.ts, commits).
 */
async function stop($: EngineInterface, keep: Keep, reason: KeepStop | 'cold' | 'uncached' | 'error', detail?: string): Promise<void> {
  await $.state.set(KEEP, null)
  await $.state.set(DECIDED_STEP, keep.step)
  if (reason === 'off') return // a switch was turned on: the mod says nothing while one is on
  if (reason === 'small') return // Claude Code compacted, or the context is gone: the transcript says so
  await report($, { outcome: 'keep-alive-stopped', n: keep.n, reason, detail: detail ?? null })
}

/** The words for a fork that came back with nothing to judge: its reason, and the API error's status and kind. */
function whyNot(result: ModelForkResult): string {
  if (result.isAnswered) return ''
  return result.reason === 'api-error' ? `api-error ${result.status ?? 'no response'} ${result.error}` : result.reason
}

/**
 * One fork, counted in `keep` before it is sent, so a reload during it finds this window used (no idle part of this worker overlaps it:
 * tick). Sent through the gate, for `here`: the fork re-sends the main thread's last request, whichever conversation that is by then, and
 * the reads before it (the off switches, the context, whether another process has it open: the session records are many files) take
 * seconds. When the gate gives way, nothing is sent and the window stays counted: the old conversation's stretch is over (the engine
 * emptied $.state at its end, so nothing written to it since matches a stretch of the new one), and the idle part ends (the tick goes on to its ask's part).
 */
async function fork($: EngineInterface, keep: Keep, context: number, here: string): Promise<void> {
  const started = await $.clock.now()
  const sent: Keep = { step: keep.step, last: started, n: keep.n + 1 }
  await $.state.set(KEEP, sent)
  let result: ModelForkResult | undefined
  let thrown: string | undefined
  try {
    // No effort: a level other than the session's would, on a model without per-message effort, write the whole
    // conversation into the cache again.
    const answer = await inConversation($, here, () => $.model.fork({ prompt: PAUSED }))
    if (answer === GAVE_WAY) return
    result = answer
  } catch (error) {
    thrown = messageOf(error)
  }
  const ended = await $.clock.now()
  const verdict = result === undefined ? 'error' : afterFork(result, context)
  // The stop's writes come before any line, so a log that can't be written never leaves a cold stretch forking; the stretch
  // is marked decided, as an own-work wait is not until its keep-alive ends (stop).
  if (verdict !== 'kept') {
    await $.state.set(KEEP, null)
    await $.state.set(DECIDED_STEP, keep.step)
  }
  await report($, {
    outcome: 'kept-alive',
    n: sent.n,
    idleMinutes: minutesSince(keep.step, started),
    contextTokens: context,
    usage: result !== undefined && 'usage' in result ? result.usage : null,
    durationMs: ended - started,
    reason: result === undefined ? 'threw' : result.isAnswered ? null : result.reason,
  })
  if (verdict === 'kept') return
  const detail = verdict === 'error' ? (thrown ?? whyNot(result as ModelForkResult)) : null
  await report($, { outcome: 'keep-alive-stopped', n: sent.n, reason: verdict, detail })
}

/** The keep-alive's part of a tick: a fork when the window has opened since the last one, or the stop that ends it. */
async function keepWarm($: EngineInterface, lastStep: number | undefined, keep: Keep | null, known: Partial<KeepFacts>, here: string): Promise<void> {
  let facts: KeepFacts = { now: await $.clock.now(), lastStep, keep, ...known }
  for (;;) {
    const action = keepAlive(facts)
    if (action.do === 'wait') return
    const kept = keep as Keep // keepAlive waits whenever there is none
    switch (action.do) {
      case 'read': {
        let got: Partial<Facts>
        try {
          got = await read($, action.fact, here)
          if (got[action.fact] === undefined) throw new Error('the answer had no value')
        } catch (error) {
          await stop($, kept, 'error', `${action.fact}: ${messageOf(error)}`)
          return
        }
        // The clock is read again with the answer: the reads can take a while (the session records are many files), and the
        // window test runs on the answer. A tick that began inside the window must not fork after it has closed.
        facts = { ...facts, ...got, now: await $.clock.now() }
        continue
      }
      case 'stop':
        await stop($, kept, action.reason)
        return
      case 'fork':
        await fork($, kept, facts.context as number, here) // keepAlive forks only on a context figure (a keep for own work: of any size, not the threshold's)
        return
    }
  }
}

/**
 * The heartbeat's tick: the idle decision and its keep-alive (idleTick), then the ask's part on the one flight (askTick: an ask owed
 * its wake-up; the seam's onFlight before it), each guarded on its own, so a failure in one costs the other nothing. The idle part goes
 * first, so in a tick that runs one, the ask's part comes after the idle decision; a tick that finds an idle part running skips its own
 * and goes on to the ask's part. The tick starts only while no switch of conversation is under way (conversationNow, which gives the
 * conversation it is in), and goes on to askTick only if none is, again, after the idle part's reads, which take seconds. These two
 * checks are early exits: they stop a read across a switch (an emptied store read as "nothing runs"), and guard no act. Each ACT of the
 * tick goes through the gate with the conversation it was decided for: the idle decision's compaction and the keep-alive's fork
 * (`here`), an owed ask's wake-up, the dim lines.
 *
 * Each part runs one at a time in this worker: the idle part while `idling` is clear, the ask's part on the flight (tryFly). A tick that
 * finds a part still running (slow reads, a long compaction or re-send) skips that part (the other still runs), so no two ticks read the
 * same keep (its count and its last read: two that did sent two re-sends in one window, or the second, past the window, stopped the
 * keep-alive with `missed-window`). A slow idle part holds up the ask's part of the tick that runs it, and no later tick's: those skip
 * the idle part and go on to the ask's part. A hung idle part leaves the ticks after it with no idle part until it ends. Of its calls only
 * compact-hold's run has a timeout of the mod's (10 s, core.ts); the compaction and the re-send are model requests under Claude Code's own
 * timeouts and retries; the rest are the engine's local reads and the log's writes.
 */
async function tick($: EngineInterface): Promise<void> {
  let here: string | undefined
  try {
    here = await conversationNow($)
  } catch (error) {
    return await noteError($, 'tick', error)
  }
  if (here === undefined) return
  if (!idling) {
    idling = true // set and tested with no await between, so two ticks can't both pass
    try {
      await idleTick($, here)
    } catch (error) {
      await noteError($, 'tick', error)
    } finally {
      idling = false
    }
  }
  try {
    await tryFly(async () => {
      await onFlight($) // the seam: ahead of the ask's part, on the one flight, so no decision after an ask runs beside it
      const now = await conversationNow($) // after the idle part's reads: a /resume can have landed in them
      if (now !== undefined) await askTick($, now)
    })
  } catch (error) {
    await noteError($, 'tick', error)
  }
}

async function idleTick($: EngineInterface, here: string): Promise<void> {
  // Claude Code's own idle compaction starts at 54 minutes and can still run at 56 (decide.ts, WINDOW_OPENS_MS): a call of ours meanwhile is refused, which would
  // decide the stretch and send a re-send for nothing. The next tick, still in the window, sees how it ended: a small context, or one left to compact.
  if (compacting) return
  const [step, decided, kept] = await Promise.all([$.state.get(LAST_STEP), $.state.get(DECIDED_STEP), $.state.get(KEEP)])
  const now = await $.clock.now()
  const lastStep = typeof step.value === 'number' ? step.value : undefined
  const decidedStep = typeof decided.value === 'number' ? decided.value : undefined
  const stored = kept.value ?? null
  // The stretch's own keep-alive (a keep of an older stretch is over: its request is no longer the last). While the stretch
  // waits for its own work, its last fork is the decision's last cache read and its count the decision's forks (decide.ts).
  const ours = stored !== null && stored.step === lastStep ? stored : null
  const waited = { lastRead: ours?.last, forks: ours?.n }
  const outcome = await decision($, { now, lastStep, decidedStep, ...waited }, here)
  if (outcome === 'compacted') return // the stretch's keep-alive, if any, ended in it (decision)
  // The decision said `wait` for an undecided stretch: before the window (the keep-alive's too: it measures from the same
  // last read). Nothing more is done in this tick. keepWarm reads the clock again, and could find the window open there, and fork
  // for work the decision did not ask about, or stop at the cap and lose the cap's compaction. The next tick decides. A decided stretch has
  // no decision to wait for: its keep-alive goes on below.
  if (outcome === 'wait' && decidedStep !== lastStep) return
  let keep = stored
  let known: Partial<KeepFacts> = {}
  if (outcome !== 'wait' && KEEP_REASONS.includes(outcome.reason)) {
    // Only the decision starts a keep-alive, or keeps the stretch's going: the own-work wait at each window, and a later
    // window's skip for another safe reason (its count carried, so the cap counts every fork of the stretch). Its next fork
    // comes in this tick, as the decision ran at the window, measured from the last read. It reuses what the
    // decision read (the off switches, the context, and whether the session is open elsewhere). One kept for the session's
    // own work is not stopped by the size (coldBelow): `work` is this tick's decision having answered own work (KeepFacts),
    // never read back from `keep`. One kept in the band (`under-threshold`) goes on down to coldBelow, as every other.
    keep = { step: lastStep as number, last: ours?.last ?? (lastStep as number), n: ours?.n ?? 0 }
    await $.state.set(KEEP, keep)
    const { off, context, minTokens, open } = outcome.facts
    known = { off, context, minTokens, open, work: outcome.reason === 'own-work' }
  } else if (outcome !== 'wait') {
    // The decision ended the stretch for another reason (the work gone, then small, another process, a missed window, ...):
    // the keep-alive it waited with ends with it, `keep` first. Its line carries the decision's reason, beside the
    // decision's own; nothing for the silent ones (off, small), as the decision says nothing for them either.
    if (ours !== null) {
      await $.state.set(KEEP, null)
      if (!SILENT_REASONS.includes(outcome.reason)) await report($, { outcome: 'keep-alive-stopped', n: ours.n, reason: outcome.reason, detail: outcome.detail ?? null })
    }
    return
  }
  await keepWarm($, lastStep, keep, known, here)
}

// The ask (decide.ts, judgeAsk).

// The tool, as the model calls it: mcp__<this plugin's name>__<its name>.
const TOOL = 'mcp__idle-compact__compact_when_done'
// The ask, in $.state: written at the tool's accept, taken at the main loop's next turn end. It carries the id of the session
// it was made in, so a /clear that has run between the turn's end and the wake-up (a queued one runs within tens of
// milliseconds of the turn end, as live checks showed) is seen: the person has taken over, and nothing of this ask
// reaches the new session.
type Ask = { progress: string; session: string }
const ASK = { plugin: 'idle-compact', key: 'ask' } as const

/**
 * Whether the ask still stands: false only when the mod knows its conversation has gone, the engine answering another id (a /clear since,
 * anything that gives the session a new id: the person has taken over) or the mod's own events saying a switch (switchSeen: an in-process
 * /resume, whose engine id can still be the old one for a moment after its hook (core.ts, sessionHeard), and whose end
 * event says so before that). The engine answering another id voids it also while the mod's last SessionStart still names the ask's
 * conversation (conversationNow answers none there, and no event says a switch: the engine's id changed before the hooks heard an end or a
 * start, which a fork's SessionStart might bring: not seen in a live run, and the tests cover it; kept there, the ask would leave
 * its record owed, and the agent would be woken with nothing compacted when that conversation ran again). Only a read that cannot
 * answer (the engine's id read failed, and no event says a switch) never voids the ask: the ask goes on, and the gate decides again before
 * each act (it gives way, and the record it leaves stays owed). An EARLY EXIT of the ask path, never a guard of an act (those go through
 * the gate), at three places: askedTurnEnd's, after the hold's read and before the record is written (an ask whose conversation has gone
 * is void: no record); decideAfterAsk's first look; and settleAsk's.
 */
async function inAskSession($: EngineInterface, ask: Ask): Promise<boolean> {
  const engine: { id?: string } = {}
  const here = await conversationNow($, engine)
  return here === ask.session || (engine.id === undefined && !switchSeen(ask.session))
}

// Deferred: only its name is announced, as a message row, so loading the mod changes no session's cached prefix. The
// model loads it with ToolSearch, and it stays loaded across compactions (seen live).
// `progress` is not `required`, so a call that names the file `path` instead reaches judgeAsk and counts (the tool.call hook reads
// `progress`, else `path`).
const TOOL_SPEC = {
  name: 'compact_when_done',
  description:
    'Compacts this session when your current turn ends, then wakes you to carry on. Call it at a milestone that ' +
    'leaves more work to do, after bringing the project\'s progress file up to date, with that file\'s absolute path ' +
    'as "progress". It answers at once. Accepted: end your turn; after the compaction a prompt from this plugin wakes ' +
    'you to read the file whole and go on. Refused: nothing is compacted, and you go straight on in this turn. Only the ' +
    'main session can ask; a subagent never calls it. Do not call it in a turn that ends waiting for the person (a ' +
    'question in the last message): the wake-up tells you to go on, and you would answer your own question.',
  inputSchema: {
    type: 'object',
    properties: { progress: { type: 'string', description: "The absolute path of the project's progress file, up to date." } },
  },
  isDeferred: true,
} as const

const GO_ON = 'Not compacted. Go on with the next step now.'

/** The model's view of a value it sent: as JSON, cut short. */
const shown = (value: unknown) => (value === undefined ? 'no "progress"' : String(JSON.stringify(value)).slice(0, DETAIL_CHARS))

/** The tool's answer to a refusal: what the mod checked, and what the agent does instead. */
function refusalText(code: AskRefusal, f: AskFacts): string {
  switch (code) {
    case 'subagent':
      return `Refused (subagent): only the main session can ask for a compaction; finish your task and hand back to it. ${GO_ON}`
    case 'path':
      return (
        `Refused (path): got ${shown(f.progress)}, which is not the absolute path of an existing file. Bring the ` +
        `project's progress file up to date first, then pass its absolute path as "progress". ${GO_ON}`
      )
    case 'held':
      return `Refused (held): the person asked to keep this session's context (compact-hold). ${GO_ON}`
    case 'hold-unknown':
      return (
        "Refused (hold-unknown): compact-hold didn't answer, so it can't tell whether the person asked to keep this " +
        `session's context, and leaves it alone. ${GO_ON}`
      )
    case 'small': {
      // Exact figures: rounded, 199,999 would read as "200K, under the 200K". The figure is the floor (coldBelow), not the idle
      // threshold: under a raised threshold an ask is taken from 200K.
      const size =
        f.context == null ? "the context's size is not known (as right after a compaction), which counts as" : `the context is ${f.context} tokens,`
      return `Refused (small): ${size} under the ${coldBelow(f.minTokens as number)} from which this session can be compacted at its ask. ${GO_ON}`
    }
  }
}

/** The log line's `detail` for a refusal. */
function refusalDetail(code: AskRefusal, f: AskFacts): string | null {
  if (code === 'subagent') return f.agentId as string
  if (code === 'path') return shown(f.progress)
  if (code === 'small') return `${f.context ?? 'no figure'} < ${coldBelow(f.minTokens as number)}` // judgeAsk refuses `small` only once it has the threshold
  return null
}

/** One fact for judgeAsk. Each read answers a value or throws, so the judgement can't ask again for good. */
async function readAsk($: EngineInterface, fact: 'file' | 'held' | 'context' | 'minTokens', progress: string): Promise<Partial<AskFacts>> {
  switch (fact) {
    case 'file':
      try {
        return { file: (await $.fs.stat(progress)).kind === 'file' }
      } catch {
        return { file: false } // a path that leads nowhere, or can't be stat'ed
      }
    case 'context':
      try {
        return await read($, 'context')
      } catch {
        return { context: null } // a size that can't be read is judged as none
      }
    default:
      // holdOf answers 'unknown' when compact-hold can't be asked or answers in another form; a failed id read throws, and the tool call fails with its
      // error, as answerAsk's own read does
      return await read($, fact)
  }
}

/** The answer to a call of the tool: a refusal, or the ask written to $.state. */
async function answerAsk($: EngineInterface, agentId: string | undefined, progress: unknown): Promise<string> {
  let facts: AskFacts = { agentId, progress }
  for (;;) {
    const action = judgeAsk(facts)
    switch (action.do) {
      case 'read':
        facts = { ...facts, ...(await readAsk($, action.fact, progress as string)) } // judgeAsk reads only for a string path
        continue
      case 'refuse':
        await record($, { outcome: 'ask-refused', code: action.code, detail: refusalDetail(action.code, facts) })
        return refusalText(action.code, facts)
      case 'accept':
        await $.state.set(ASK, { progress: progress as string, session: await $.session.id() }) // a second ask in the turn replaces the first
        return (
          'Accepted: this session compacts when this turn ends. End your turn now. A prompt from this plugin will then ' +
          `wake you to read ${progress} whole and go on with the next step.`
        )
    }
  }
}

/** What the compaction is told: the summary should keep the file's path, and leave its rows to the file. */
const instructionsFor = (progress: string) =>
  `The agent asked for this compaction itself, at a milestone, and goes on with its work right after it, beginning by ` +
  `reading ${progress} whole. Keep that path in the summary, and don't restate the file's rows: the agent reads the file.`

/** Why an asked compaction didn't run, in the wake-up's words. */
function whyNotCompacted(reason: 'held' | 'hold-unknown' | 'blocked' | 'refused', detail: string | null): string {
  switch (reason) {
    case 'held':
      return "the person asked to keep this session's context (compact-hold)"
    case 'hold-unknown':
      return "compact-hold didn't answer, so it couldn't tell whether the person asked to keep this session's context, and left it alone"
    case 'blocked':
      return `a PreCompact hook said no (${detail})`
    case 'refused':
      return `Claude Code refused it (${detail})`
  }
}

/**
 * The wake-up: a prompt of the mod's, in the plugin's own framing (the text is the mod's, and says only what it checked),
 * that starts a turn once the session is idle; one made while the compaction runs waits for it (seen live). Its outcome for
 * the log: `sent`, or what the engine said instead (a `drop`: the person stopped the session, a hook, a host's limit);
 * null when the gate gave way, the session no longer being the one the ask was made in (a /clear ran, an in-process /resume ran or is
 * under way): nothing is sent and nothing is logged. A switch that begins after the gate's answer, in the submit's own call, is not seen
 * (a /clear still queued behind the compaction has not run yet), and a prompt already submitted can't be withdrawn: the wake-up then
 * reaches the new session (seen in a live check; docs/limitations.md, "a /clear during an agent's own compaction lets its wake-up reach the
 * new session", which covers every act).
 */
async function wakeUp($: EngineInterface, ask: Ask, text: string): Promise<string | null> {
  try {
    const result = await inConversation($, ask.session, () => $.prompt.submit({ text }))
    if (result === GAVE_WAY) return null
    return result.drop === undefined ? 'sent' : result.drop.slice(0, DETAIL_CHARS)
  } catch (error) {
    return messageOf(error)
  }
}

// The wake-up texts: one per sender. A wake-up queues behind a turn that a message sent during the compaction starts first (about one
// wake-up in nine on the author's machine, 2026-12-24). In that turn the reminder (AFTER_COMPACT) has had the agent read its file, so the file is
// read only by one that has not since its context was last compacted: the text is stored before the compaction and is sent too when none ran (a
// reload, a process end), so it names no compaction of its own. The agent can have asked again in that turn, and that ask runs at the end of this
// wake-up's turn; the text says nothing of it: an agent that took the ask in its summary for a later one would end its turn with nothing left to wake
// it, which is worse than one compaction a turn late.
const readThenGoOn = (progress: string) =>
  `Read ${progress} whole unless you have read it since your context was last compacted, then go on with the next step, ${UNLESS}.`
const compactedText = (progress: string) => `This is the wake-up for the compaction you asked for (compact_when_done). ${readThenGoOn(progress)}`
const otherCompactionText = (progress: string) =>
  `The session was compacted, but not by the compact_when_done you asked for: the person or Claude Code compacted ` +
  `first, so that ask was dropped. ${readThenGoOn(progress)}`
const notRunText = (reason: 'held' | 'hold-unknown' | 'blocked' | 'refused', detail: string | null) =>
  `The compaction you asked for (compact_when_done) did not run: ${whyNotCompacted(reason, detail)}. The context is as ` +
  `it was. Go on with the next step, ${UNLESS}. Do not ask again before your next milestone.`

// The ask's record: <config dir>/idle-compact/<id>.ask.json, one per session, one writer (this mod), written open just before the
// ask's compaction and before every decision after an ask, and settled once the ask is answered: by a wake-up, or by the
// transcript showing a request after it (askTick). A record still open while the transcript shows no request after it is owed its
// wake-up (decide.ts, isOwed), at any tick with no other process on the session: it outlives a reload, a reboot and a resume of the
// conversation, so a reload during the compaction does not lose the wake-up. A log is evidence, not state: the record is the state.

async function recordPath($: EngineInterface, session: string): Promise<string> {
  return `${await configDirOf($)}/idle-compact/${session}.ask.json`
}

/** Writes the record whole. One that can't be written costs an error line and nothing else: the decision in hand goes on. */
async function writeRecord($: EngineInterface, asked: AskRecord): Promise<void> {
  try {
    await $.fs.write(await recordPath($, asked.session), JSON.stringify(asked) + '\n')
  } catch (error) {
    await noteError($, 'ask record', error)
  }
}

/** A new open record of an ask, stamped now: the text is the wake-up that a decision after it sends. */
async function openRecord($: EngineInterface, ask: Ask, why: AskWhy, wake: string): Promise<AskRecord> {
  const asked: AskRecord = { progress: ask.progress, session: ask.session, at: await $.clock.now(), why, wake }
  await writeRecord($, asked)
  return asked
}

/** The ask is answered: a wake-up's submit resolved, a busy or Esc'd compaction, a /clear, or a request since. */
async function settleRecord($: EngineInterface, asked: AskRecord): Promise<void> {
  await writeRecord($, { ...asked, settled: await $.clock.now() })
}

/**
 * The decisions after an ask run one at a time in this worker, a single flight: the ask's
 * success path and the other senders queue (queued), and a tick that finds one queued or running skips (tryFly). So in the seconds
 * after an asked compaction, while its own path decides, a tick sends no second wake-up.
 */
function queued<T>(fn: () => Promise<T>): Promise<T> {
  flying += 1
  const run = async () => {
    try {
      return await fn()
    } finally {
      flying -= 1
    }
  }
  const done = flight.then(run, run)
  flight = done.catch(() => undefined)
  return done
}

async function tryFly(fn: () => Promise<void>): Promise<void> {
  if (flying > 0) return
  await queued(fn)
}

/**
 * What follows an ask, for every sender of a wake-up after it: the ask's own compaction, another compaction that settled it, and
 * an asked compaction that did not run; from the sender's path (`askLine`: its own line, carrying the wake's outcome) and from a
 * tick while the record is owed (null: a wake-up then logs `woken`). Nothing for a record of another session (a /clear since: the
 * person has taken over), nor for one another decision has settled since this copy was taken (settleAsk writes its record outside
 * the flight, so a tick on the flight can decide it first). Else the wake-up is sent.
 */
async function decideAfterAsk($: EngineInterface, asked: AskRecord, askLine: AskLine | null): Promise<void> {
  // The record as its file has it now. Stopped when it says this ask was settled, or holds a newer ask; a file that doesn't
  // hold this record (one that could not be written: a full disk) or can't be read leaves the copy in hand to decide.
  const onFile = recordOf(await textOr($, await recordPath($, asked.session), 'ask record'), asked.session)
  if (onFile !== null && (onFile.at > asked.at || (onFile.at === asked.at && onFile.settled !== undefined))) return
  // Another conversation than the ask was made in (a /clear, or an in-process /resume, under way or done): nothing reaches the new session,
  // and the record is not settled here. A /clear's record is settled by noteSession (the person has taken over, which answers the ask); an
  // in-process /resume leaves it open (it is owed again if that conversation is resumed), which a settle here would not. An early exit:
  // it stops the reads below across a switch and guards no act; every act below goes through the gate. A failed id read is no switch:
  // the decision goes on, and where the gate gives way the record stays open. The engine answering another id is one, whether or not an
  // event named it.
  if (!(await inAskSession($, asked))) return
  await wakeAndSettle($, asked, askLine)
}

/** Sends the record's wake-up; the record is settled once its submit resolves (sent, dropped or thrown), then the line. */
async function wakeAndSettle($: EngineInterface, asked: AskRecord, askLine: AskLine | null): Promise<void> {
  const wake = await wakeUp($, asked, asked.wake)
  if (wake === null) return // the gate gave way: nothing was sent, and the record stays open (a switch, or an engine that could not answer)
  await settleRecord($, asked)
  await record($, askLine !== null ? askLine(wake) : { outcome: 'woken', wake })
}

/**
 * An asked compaction that didn't run: decideAfterAsk decides what follows, with the did-not-run text (the context is as it was). No check
 * of its own: the one early exit of the ask path before the record (askedTurnEnd's, before the held branch) has been passed, and a refusal
 * or a block that comes back with a switch under way writes this record all the same, whose text is true whatever happened since;
 * decideAfterAsk's first look then gives way, and the record is owed when that conversation is resumed.
 */
async function notCompacted($: EngineInterface, ask: Ask, reason: 'held' | 'hold-unknown' | 'blocked' | 'refused', full: string | null): Promise<void> {
  // Cut as every message from Claude Code the mod keeps (a PreCompact hook's reason can run long), so the record stays small.
  const detail = full === null ? null : full.slice(0, DETAIL_CHARS)
  const asked = await openRecord($, ask, 'did-not-run', notRunText(reason, detail))
  await decideAfterAsk($, asked, wake => ({ outcome: 'ask-skipped', progress: ask.progress, reason, detail, wake }))
}

/**
 * The main loop's turn end, detached from its hook: an ask left there by the tool is taken, then compacted once and decided
 * (decideAfterAsk) on the one flight (queued).
 */
async function atTurnEnd($: EngineInterface, reason: TurnCompleteReason): Promise<void> {
  try {
    const { value: ask } = await $.state.get(ASK)
    if (ask == null) return
    // Taken before anything acts (state that says "done" is written before the act, not after): a reload during the compaction then finds no ask, so no
    // second compaction; the record written before it (askedTurnEnd) is what owes the wake-up from then on.
    await $.state.set(ASK, null)
    // Esc: the person has taken over, and no record is written. Every other end goes on: after an API error or a full
    // context the agent must still be woken, and a compaction is what a full context needs.
    if (reason === 'aborted') return
    await queued(() => askedTurnEnd($, ask))
  } catch (error) {
    await noteError($, 'turn.complete', error)
  }
}

/**
 * The ask's compaction and what follows it: the wake-up (decideAfterAsk). Every wake-up
 * contains UNLESS: a prompt of the person's can have run in between, and a turn that ended on a question waits for its answer.
 *
 * What a switch of conversation does to the ask depends on whether the asked compaction has RETURNED:
 * - before it has, a switch met at one of these leaves nothing compacted or woken in the conversation switched to: an early exit before the
 *   record (the ask is void, as after an Esc, and no record is written: the person has taken over, or the conversation will not be asked for
 *   the wake-up of a compaction that never ran), the gate's give-way (the record just written is settled when the mod's own events say a
 *   switch, switchSeen; when no event says one, the engine answered no id or one no event has named, and the record stays open and owed),
 *   the busy refusal and the cancelled one (the record settled, with no check: a busy turn is often the switch itself, and the engine decides
 *   the order; the busy refusal also puts the ask back, to whichever store is current, and it reaches the new conversation's at most: each
 *   taker of an ASK drops one of another conversation, the turn end's at askedTurnEnd's early exit and settleAsk's at its own). A read
 *   that fails voids nothing: the early exits go on, and the gate decides again; the engine answering another id
 *   voids the ask at the early exits whether or not an event named that id;
 * - once it has returned, and for a switch inside its own call that none of these stopped (the call went out through the gate; a /resume
 *   typed during the compaction: the limitation "a /clear during an agent's own compaction lets its wake-up reach the new session", in the
 *   kit's docs/limitations.md), the record says what happened, and the ask's record applies unchanged: a give-way writes nothing and the record
 *   stays open, a /clear's SessionStart settles it (noteSession), and an in-process /resume leaves it owed, to be woken when that
 *   conversation runs again. A refusal or a block writes its did-not-run record (true text) and decides as ever.
 */
async function askedTurnEnd($: EngineInterface, ask: Ask): Promise<void> {
  // Asked again: a hold set during the turn counts, and a manual compaction passes the hold's hook and ends it (seen live). Of the
  // ask's own conversation: the id read that tells a switch is the early exit's below.
  const held = await holdOf($, ask.session)
  // A /clear or an in-process /resume queued behind the turn runs within tens of milliseconds of its end, about when the hold's process runs
  // (as live checks showed): if it has run, there is nothing here to compact (the engine says there are too few messages), and
  // the person has taken over. An early exit, before the record and before the held branch: the ask is void, and no record says
  // otherwise. A failed id read is no switch: the ask goes on, and the gate decides again; another id is one, whether or not an event
  // named it. It guards no act: the compaction below goes through the gate.
  if (!(await inAskSession($, ask))) return
  if (held !== 'no') return await notCompacted($, ask, held === 'yes' ? 'held' : 'hold-unknown', null)
  // A usage limit reached during the turn needs no check here: the compaction is refused at once, and the did-not-run
  // decision below follows; where Claude Code's wait dialog is open at the turn's end, the call is refused as "a turn is in flight": busy, so the ask
  // is put back below for the next completed turn, with no wake-up (the header, on a usage limit). A dropped ask would leave the agent asleep
  // instead.
  // The record goes first, so a reload during the compaction still finds the wake-up owed. Its text claims no outcome (it is the wake-up of
  // the compaction asked for, whatever follows: a refusal writes its own record, a reload or a process end finds this
  // one): no wake-up claims a compaction that did not run.
  const asked = await openRecord($, ask, 'compacted', compactedText(ask.progress))
  const started = await $.clock.now()
  // Through the gate: a /clear or an in-process /resume that landed in the early exit's read, the record's write or the clock would have
  // this compact the conversation switched to. When the gate gives way nothing is compacted, and the record just written is settled at a switch (below).
  let result: SessionCompactResult | typeof GAVE_WAY
  try {
    result = await inConversation($, ask.session, () => $.session.compact({ instructions: instructionsFor(ask.progress) }))
  } catch (error) {
    const message = messageOf(error)
    const meaning = afterThrow(message)
    // Any turn that isn't the agent's holds the conversation (seen: a prompt of the person's queued in the asking turn, and
    // a typed /compact). The ask is put back: that turn's end takes it again, and a /compact's compaction settles it
    // (settleAsk, at its SessionStart). A /clear typed during that turn is queued behind it, and that turn's end takes the
    // ask first, so the clear's SessionStart finds none. No check here: the busy turn is often a switch itself (a /resume or /clear
    // queued behind the asking turn: seen live, 2026-12-01, 2.1.333: the compaction was called as its `session.end` was raised and refused as
    // "a turn is in flight"), and the ask is void until its compaction has returned: the record is settled whoever the busy turn is, and the
    // put-back is for the next completed turn, whose end takes it again and checks its conversation (an ask carries its session). The put-back has
    // no check either (one would leave its own await as a window): one that reaches the NEW conversation's store before its SessionStart is taken
    // there (settleAsk), and one that comes after it is taken and dropped at that conversation's first turn end (askedTurnEnd's early exit).
    if (meaning === 'busy') {
      await settleRecord($, asked)
      await $.state.set(ASK, ask)
      return
    }
    // Refused: decided again with the did-not-run text, in a record of its own stamped after the refusal.
    if (meaning === 'refused') return await notCompacted($, ask, 'refused', message)
    return await settleRecord($, asked) // canceled: the person pressed Esc, and has taken over; silent, as atTurnEnd makes an Esc before the turn's end
  }
  // The gate gave way before the compaction was called. A switch got in (the mod's own events say so): the ask is void, as after an Esc, and the
  // record is settled. When no event says one (the engine answered no id, or one no event has named: conversationNow), the record stays open
  // and owed, and the first tick that can read the id, in its conversation, wakes it (askTick), with the text that claims no outcome; settling it
  // would leave the agent asleep.
  if (result === GAVE_WAY) return switchSeen(ask.session) ? await settleRecord($, asked) : undefined
  if (result.skip !== undefined) return await notCompacted($, ask, 'blocked', result.skip)
  const ended = await $.clock.now()
  const [before, after] = [result.tokensBefore ?? null, result.tokensAfter ?? null]
  await say($, ask.session, `compacted at the agent's ask${before !== null && after !== null ? `, ${kilo(before)} → ${kilo(after)}` : ''}`)
  // The wake-up before the log line: a full disk must not leave the agent asleep.
  const seconds = Math.round((ended - started) / 100) / 10
  await decideAfterAsk($, asked, wake => ({ outcome: 'ask-compacted', progress: ask.progress, tokensBefore: before, tokensAfter: after, seconds, wake }))
}

/**
 * A pending ask settled by a SessionStart of the main session: every compaction, clear, start or resume ends it, whoever
 * made it. The ask is taken first (read, then cleared), as at the turn end, so no turn end or second SessionStart finds it.
 * - `compact`: the compaction the agent wanted has happened, by another hand (the person's /compact, which put the ask
 *   back as busy; or Claude Code's own, inside the asking turn or a queued one). The agent was told to end its turn and wait
 *   for a prompt, so the record is written and decideAfterAsk decides, as at the turn end: detached, on the flight, because the
 *   wake-up queues behind a running turn, which this hook can be inside of (an auto-compaction in the asking turn).
 * - any other source: the person has taken over, and the ask is dropped without a word.
 * The mod's own asked compaction has taken its ask before it compacts, so its SessionStart finds none. An ask whose turn has
 * ended is a record (the ask's record), not this pending ask, and is not touched here: after a resume or a restart the first tick
 * finds it owed and wakes it, and a /clear settles the old id's record (noteSession).
 */
async function settleAsk($: EngineInterface, source: string): Promise<void> {
  try {
    const { value: ask } = await $.state.get(ASK)
    if (ask == null) return
    await $.state.set(ASK, null)
    if (source !== 'compact' || !(await inAskSession($, ask))) return // an early exit: the ask is of another conversation (a switch under way or done), so nothing of it reaches the new one; a failed read is none
    const asked = await openRecord($, ask, 'other-compaction', otherCompactionText(ask.progress))
    void queued(() => wakeAfterOther($, asked))
  } catch (error) {
    await noteError($, 'classic.SessionStart', error)
  }
}

/** decideAfterAsk for an ask another compaction settled, then its line. */
async function wakeAfterOther($: EngineInterface, asked: AskRecord): Promise<void> {
  try {
    await decideAfterAsk($, asked, wake => ({ outcome: 'ask-skipped', progress: asked.progress, reason: 'other-compaction', detail: null, wake }))
  } catch (error) {
    await noteError($, 'classic.SessionStart', error)
  }
}

// Own work: the main loop's turn and the session's own work, which keeps the session warm while it runs.

// The skip's words: Claude Code shows them as the line that says why its compaction didn't run.
const HELD_OFF =
  "idle-compact: own work is still running (a subagent, a background shell or monitor, or a workflow); the session is " +
  "kept warm until it hands back, until the keep-alive's cap, or until idle-compact compacts it"

/**
 * Whether Claude Code's own automatic compaction of the main session is to be held off: no turn is in flight (so it is the
 * idle one, which comes 54 minutes after the last request, and not one at a full window, which comes inside a turn), the
 * session's own work runs, no other process has the session open (where the mod can't tell, as without /proc or
 * CLAUDE_PID, it neither compacts nor keeps warm, so Claude Code's compaction is the only one the session gets), and the
 * stretch is undecided: before the mod's decision at 56 minutes, and through its own-work wait, which leaves the stretch
 * undecided until the work is gone, the cap or a keep-alive's end decides it (decide.ts, the header). A decided
 * stretch is not held: the mod's own decision has said what happens to it.
 *
 * Claude Code's idle timer tries once per request (whatever the answer was, it does not arm again for that request: not
 * documented; check it after an update), so its one try normally comes at 54 minutes, before the mod's decision, and is held; after the wait the
 * compaction, where there is one, is the mod's own. The `held-off` line is written once per stretch. A check that fails lets
 * the compaction run, as it would with no own-work check.
 */
async function heldOff($: EngineInterface): Promise<boolean> {
  try {
    if (await turnInFlight($)) return false
    if (!(await ownWorkOf($)).work) return false
    const [{ value: step }, { value: decided }, now] = await Promise.all([$.state.get(LAST_STEP), $.state.get(DECIDED_STEP), $.clock.now()])
    if (typeof step === 'number' && decided === step) return false
    if ((await openOf($)) !== 'no') return false
    const stretch = typeof step === 'number' ? step : -1
    if (heldOffLogged !== stretch) {
      heldOffLogged = stretch
      await record($, { outcome: 'held-off', reason: 'own-work', idleMinutes: stretch === -1 ? null : minutesSince(stretch, now) })
    }
    return true
  } catch (error) {
    await noteError($, 'session.compact', error)
    return false
  }
}

/**
 * A main turn has begun: it is in flight. The snapshot of background work stays as the last Stop or SubagentStop left it: a turn
 * can end with no Stop (an Esc, an API error), and wiping it at the start would forget a shell that still runs. A stale
 * entry costs one fork, which its own SubagentStop corrects.
 */
async function turnBegan($: EngineInterface, id: string): Promise<void> {
  onNewStretch() // the seam: before this turn is marked in flight, so a write the engine refuses does not lose the call
  try {
    await $.state.set(TURN, { id })
  } catch (error) {
    await noteError($, 'turn.start', error)
  }
}

/** The main turn has ended, whatever ended it (an answer, an Esc, an API error, the usage limit): none is in flight. */
async function turnEnded($: EngineInterface): Promise<void> {
  try {
    await $.state.set(TURN, null)
  } catch (error) {
    await noteError($, 'turn.complete', error)
  }
}

// The `type` labels of a background_tasks entry that can be the session's own work, as the Stop payload carries them (Claude
// Code's docs, the Stop input): these three, a `monitor` only when it is the Monitor tool's own (a `command`) or an MCP one
// (a `server` and a `tool`: isOwnWork). A `subagent` is not counted
// from a snapshot, even though the label is its own: a Stop's list is as old as the Stop, and a background subagent killed
// since would keep the session warm to the cap. The live agent list ($.agent.list(), ownWorkOf) has
// the session's subagents. The rest is Claude Code's own: `dream`, `auto-mode scan`, `memory import`, `memory save`, an
// in-process `teammate`. Two of them end with no main turn (`dream`, `auto-mode scan`), so a session that is done would be
// held warm to the cap. A `cloud session` and an `MCP task` are work the session started, but they are not used here: they
// are left out too, and revisited if either shows up. An unknown label is not own work either: the session is then handled
// as it would be with no own-work check.
const OWN_WORK_TYPES: readonly string[] = ['shell', 'monitor', 'workflow']

/**
 * Whether a background_tasks entry is the session's own work: a record with one of OWN_WORK_TYPES as its `type`, and for a
 * `monitor`, a string `command` (the Monitor tool's own monitor: from 2.1.333 a `monitor` with `command`, where 2.1.326
 * labelled it `shell`) or string `server` and `tool` (an MCP monitor). Claude Code's own artifact watchers never end, and the
 * Stop payload lists them as a `monitor` with a description and none of the three, and nothing that says whose they are (not
 * documented; check it after an update). So the
 * session's own websocket Monitor is not counted either: a known limitation (docs/limitations.md, "a session's own websocket
 * Monitor does not keep it warm").
 */
function isOwnWork(task: unknown): boolean {
  if (typeof task !== 'object' || task === null) return false
  const { type, command, server, tool } = task as { type?: unknown; command?: unknown; server?: unknown; tool?: unknown }
  if (typeof type !== 'string' || !OWN_WORK_TYPES.includes(type)) return false
  return type !== 'monitor' || typeof command === 'string' || (typeof server === 'string' && typeof tool === 'string')
}

/**
 * What of its own still runs in the background, counted, from a Stop's or a SubagentStop's lists (an input without an array:
 * none). Both carry the session's in-flight backgrounded tasks, so the last of them is the freshest account of what runs. `where` is the hook that
 * called it, which an error line names (errors are logged once per `where` and message).
 */
async function noteBackground(
  $: EngineInterface,
  where: 'classic.Stop' | 'classic.SubagentStop',
  tasks: readonly unknown[] | undefined,
): Promise<void> {
  try {
    await $.state.set(BACKGROUND, { tasks: tasks?.filter(isOwnWork).length ?? 0 })
  } catch (error) {
    await noteError($, where, error)
  }
}

/**
 * The ask's part of a tick, on the one flight (tryFly), with no turn in flight, at any idle age. With no open record there is nothing to do (the
 * seam's onTickNoAsk), and the transcript is not read. An open one is decided (decideAfterAsk) while the transcript shows no request after it, and
 * settled silently once it does. A record is not woken while the newest line is a usage-limit cut-off (the seam's onTickAtLimit): it waits for the
 * person's next request, which settles it. A transcript not found, or a tail that could not be read, is one error line and no decision.
 */
async function askTick($: EngineInterface, id: string): Promise<void> {
  if (await turnInFlight($)) return
  const asked = recordOf(await textOr($, await recordPath($, id), 'ask record'), id)
  // the seam: on the flight, no turn in flight, and no ask owed: the transcript has not been read in this tick
  if (asked === null || asked.settled !== undefined) return await onTickNoAsk($, id)
  const read = await lineRead($, id) // the transcript of the conversation the tick (and its record) is of, not of whichever the engine answers by now
  if (read === null) return // a tail that couldn't be read is no evidence either way: the next tick looks again
  const { line, tail } = read
  const owed = isOwed(asked, line)
  if (!owed) await settleRecord($, asked)
  // the seam: reached only with an ask record open in this tick (with none the tick has ended above, at onTickNoAsk, before the transcript was
  // read). One that a request has answered is settled by now, and one still owed is not woken at a cut-off line (the return)
  if (line !== null && line.cut) return await onTickAtLimit($, id, line, tail)
  if (!owed) return
  // Not while another process has the session open, or where that can't be told: the record may be the one that process is compacting for this minute, whose
  // wake-up would go into this process's older copy, leaving the agent that asked asleep (seen live, 2.1.357). Once it is closed, a record still open is woken
  // here. Without /proc (macOS) it can never be told, so there a tick never sends an owed wake-up: the record waits for the person's next request.
  const open = await openOf($, id)
  if (open === 'no') return await decideAfterAsk($, asked, null)
  if (heldWakeLogged === asked.at) return
  heldWakeLogged = asked.at
  await record($, { outcome: 'waiting', reason: open === 'yes' ? 'open-elsewhere' : 'open-unknown' })
}

/**
 * The main session's SessionStart. What happened is told by the engine's own events, never by comparing ids remembered or read at other
 * times: `switchEnded` is the conversation a `session.end` of this process ended before this hook (and `source` says which kind of
 * start this is: `resume` is both a process start (`claude --resume ID`) and an in-process `/resume`;
 * a `clear` is told by its own source). The id is the hook's own `session_id`: `$.session.id()` can answer the old one for a moment
 * after an in-process /resume (core.ts, sessionHeard). `switchEnded` holds the tick until this
 * is done with what it settles, and is cleared in its `finally`.
 * - a new conversation (any SessionStart whose id is not the one heard: a /clear, an in-process /resume to another conversation, a fork, with a
 *   `session.end` seen or none; with none heard since a load, a /clear, a fork or a start whose end was seen and named another id) starts a new
 *   idle stretch (the seam's onNewStretch);
 * - a /clear: the cleared conversation's open ask record is settled (the person has taken over; open, it would be owed again if that conversation
 *   were resumed), between the seam's onClear and onFlight;
 * - else (a boot's `--resume`, a compaction, a start, a resume, a fork) nothing but `sessionHeard`.
 * Awaited in the hook; a failure costs one error line.
 */
async function noteSession($: EngineInterface, source: string, hooked: string): Promise<void> {
  const leaving = switchEnded
  try {
    const changed = leaving !== undefined && leaving !== hooked // a /clear always gives a new id; a /resume of the open conversation keeps it
    // the seam: before this function's first await, so a read or a write that fails below does not lose the call
    if (source === 'clear' && changed) onClear(leaving, hooked)
    // The seam's onNewStretch, before the new id is recorded: a new conversation starts a new idle stretch, whatever brought it. Any
    // SessionStart whose id is not the one heard is a new conversation: a /clear always gives a new id, an in-process /resume of another
    // conversation and a fork do too, with an end seen or none (`/branch` raises one first: seen on 2.1.358); a compaction and a /resume of
    // the open conversation keep it. With none heard yet (a reload has no SessionStart) only the end event or a /clear's or a fork's own source
    // says a new conversation: a compaction then is none.
    if (changed || source === 'clear' || source === 'fork' || (sessionHeard !== undefined && hooked !== sessionHeard)) onNewStretch()
    setSessionHeard(hooked)
    if (source !== 'clear') return
    if (changed) {
      const old = openRecordOf(await textOr($, await recordPath($, leaving as string), 'ask record'), leaving as string)
      if (old !== null) await settleRecord($, old)
    }
    void queued(() => onFlight($)) // the seam: on the one flight, behind what is on it, and the hook does not wait for it
  } catch (error) {
    await noteError($, 'classic.SessionStart', error)
  } finally {
    if (switchEnded === leaving) setSwitchEnded(undefined)
  }
}

/**
 * A main turn starts while `switchEnded` is still set: the switch ended with no SessionStart (a /resume that failed or was cancelled after its
 * `session.end`: not seen live). The tick goes on, with one error line. Not a time
 * bound: the resume routine may wait on a dialog with the store already empty (not seen live).
 */
async function releaseEnded($: EngineInterface): Promise<void> {
  const leaving = switchEnded
  if (leaving === undefined) return
  setSwitchEnded(undefined)
  await noteError($, 'turn.start', new Error(`a turn started with session ${leaving} ended and no SessionStart noted after it: released`))
}

// The reminder, one line of context at every SessionStart of the main session (in a -p run or the SDK, after a compaction only:
// the classic.SessionStart hook below). No path is given: a session can run from a folder above the projects,
// and each project keeps its progress file somewhere else.
const AFTER_COMPACT =
  'A compaction just ran. Before any other work, read the progress file of the project you are working on whole (the ' +
  'one the summary names, or the one your instructions or memory name), and never rebuild the list of open work from the summary.'
// The start line carries its time because Claude Code drops a hook's line that the conversation already holds (seen on 2.1.358: a fixed line came
// once over a start and four restarts of one conversation, and one with the time in it came each time). At a restart the old copy can be far back in
// the context. A compaction takes the old copy with it, so the compact line needs no time.
const afterStart = (now: number) =>
  `This session has just started, been cleared, or been resumed (${new Date(now).toISOString()}): if your instructions or memory name a progress file for the ` +
  "project you are working on, read it whole before continuing that project's work."

/**
 * Whether someone is at this session: Claude Code sets CLAUDE_CODE_SESSION_ATTENDED to 1 for the programs of an interactive session's hooks and to 0 in a `-p`
 * run (seen on 2.1.358 at a start, a `--resume` and a `-p` run). Asked at a SessionStart that comes before `session.start` has set the heartbeat: Claude Code raises the two side by side, and on a
 * loaded machine the second can finish late. A read that fails is no.
 */
async function isAttended($: EngineInterface): Promise<boolean> {
  try {
    return (await $.process.hookEnv()).CLAUDE_CODE_SESSION_ATTENDED === '1'
  } catch {
    return false
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    try {
      heartbeat?.cancel() // a second start in this worker (a respawn) must not leave two heartbeats
      heartbeat = undefined
      if (e.isInteractive) {
        heartbeat = $.clock.every(TICK_MS, () => void tick($))
        // No id is read here: a hot reload raises this event but no SessionStart, and what the engine answers at a load is not an
        // event of the conversation. `sessionHeard` is set by the first SessionStart this worker handles after its session.start (noteSession; one that comes before it is skipped), and a /clear after a
        // reload is told by its own `session.end` (`switchEnded`), which names the conversation it cleared.
        await $.tool.register(TOOL_SPEC) // awaited here, it is listed from the first prompt; a reload registers it again
      }
    } catch (error) {
      await noteError($, 'session.start', error)
    }
    return next(e)
  })

  // The engine's own word that a conversation of the main session ended and another begins in this process (a /clear, an in-process
  // /resume), raised before it empties $.state and before the SessionStart that follows (live on 2.1.333, 2026-12-01: its
  // `sessionId` was the ending conversation's id, and the SessionStart followed 2 to 58 ms later). Never at a boot
  // or a compaction, and for an exit (`prompt_input_exit`, `logout`, `other`) or an unload no SessionStart follows, so only these two
  // set `switchEnded` (the tick waits, conversationNow), which names the conversation that ended: noteSession tells from it the ask record to
  // settle.
  on('session.end', async ($, e, next) => {
    if (heartbeat !== undefined && (e.reason === 'clear' || e.reason === 'resume')) setSwitchEnded(e.sessionId)
    return next(e)
  })

  on('tool.call', { tool: TOOL }, async ($, e) => ({ result: await answerAsk($, e.agentId, e.progress ?? e.path) }))

  // The turn's end is marked first, awaited (a state write). The ask's part is detached: awaited
  // here, the compaction and the wake-up would hold this plugin's other hooks for as long as the queue ahead of the
  // wake-up (the compaction's time: the README's section on the ask). An ask is only ever written in an interactive session.
  on('turn.complete', async ($, e, next) => {
    if (heartbeat !== undefined && e.agentId === undefined) {
      await turnEnded($) // first: whatever ended the turn, none is in flight from here on
      void atTurnEnd($, e.reason)
    }
    return next(e)
  })

  // Nothing for a subagent's own SessionStart. For the main session: a pending ask is settled (settleAsk), and one line of
  // context follows every compaction (ours, an idle one, /compact, the limit, in a -p run or the SDK too: a long headless
  // run compacts at the limit), and every clear, start, resume or fork of a session someone is at; a -p start would put it in
  // every one-shot script. `next(e)` answers an object: `additionalContext` is optional in the type, and the engine's own
  // answer is never undefined.
  on('classic.SessionStart', async ($, e, next) => {
    const result = await next(e)
    if (e.agent_id !== undefined) return result
    if (heartbeat !== undefined) {
      await noteSession($, e.source, e.session_id)
      await settleAsk($, e.source)
    }
    if (heartbeat === undefined && e.source !== 'compact' && !(await isAttended($))) return result
    const line = e.source === 'compact' ? AFTER_COMPACT : afterStart(await $.clock.now())
    return { ...result, additionalContext: [...(result.additionalContext ?? []), line] }
  })

  // Own work: the main loop's turn in flight, from its start (turnBegan) to its end (turnEnded, in the turn.complete hook above).
  // Awaited, a state write, so it lands before the turn's first request. Only in a session someone is at: nothing reads it in a
  // -p run. The snapshot of background work is not touched here (turnBegan says why).
  on('turn.start', async ($, e, next) => {
    if (heartbeat !== undefined && e.agentId === undefined) {
      await releaseEnded($) // a turn means the switch is over
      await turnBegan($, e.turnId)
    }
    return next(e)
  })

  // Own work: Claude Code's own idle compaction (54 minutes after the last request, trigger `auto`) is held off while the session's
  // own work runs, so the keep-alive keeps it warm instead (heldOff). Only the main session's, with no turn in flight: a
  // compaction during a turn is one at a full window, which a skip would only push past the limit. Every other compaction
  // (the person's /compact, a plugin's, the mod's own, a precompute, a subagent's) goes on as it would.
  on('session.compact', async ($, e, next) => {
    if (heartbeat === undefined || e.trigger !== 'auto' || e.agentId !== undefined) return next(e)
    if (await heldOff($)) return { skip: HELD_OFF }
    compacting = true
    try {
      return await next(e)
    } finally {
      compacting = false
    }
  })

  // Own work: the main loop's Stop carries its background work (background_tasks, session_crons; only Stop's and SubagentStop's
  // inputs have them), kept until the next main-loop Stop, or a SubagentStop that carries `background_tasks`, writes it again (noteBackground). The person's own Stop hooks'
  // answer stays.
  // The seam's onStopOrBatch, here and after a tool batch: the main loop's only, in a session someone is at, and awaited. It is given the hook's
  // event as it came.
  on('classic.Stop', async ($, e, next) => {
    const result = await next(e)
    if (heartbeat !== undefined && e.agent_id === undefined) {
      await noteBackground($, 'classic.Stop', e.background_tasks)
      await onStopOrBatch($, e)
    }
    return result
  })

  // Own work: any agent's SubagentStop carries the session's in-flight backgrounded tasks too, so it refreshes the snapshot: a task that
  // ended with no turn (a shell stopped from the tasks dialog, a killed monitor) is seen when the next agent stops, and the mod's own
  // keep-alive fork is one (a forked agent run raises SubagentStop; a live run showed this hook sees it): the
  // wait's next decision then finds the work gone, one window late. A SubagentStop with no `background_tasks` array leaves the
  // snapshot. The person's own SubagentStop hooks' answer stays.
  on('classic.SubagentStop', async ($, e, next) => {
    const result = await next(e)
    if (heartbeat !== undefined && Array.isArray(e.background_tasks)) await noteBackground($, 'classic.SubagentStop', e.background_tasks)
    return result
  })

  // The seam's onStopFailure: every error of the main loop's StopFailure, in a session someone is at, detached from the hook, which waits
  // for nothing it does. A subagent's (or a compaction's) StopFailure carries an `agent_id` and is passed over. The person's own StopFailure
  // hooks' answer stays.
  on('classic.StopFailure', async ($, e, next) => {
    const result = await next(e)
    if (heartbeat !== undefined && e.agent_id === undefined) void onStopFailure($, e)
    return result
  })

  // The seam's onToolBatch: lines of context after a batch of the main loop's tool calls (none as shipped). PostToolBatch runs
  // once per batch, after every call in it has resolved and before the next request; PostToolUse runs per call, at once for
  // parallel calls, and would give a line twice. Only in a session someone is at. A subagent's own batches fire the hook too,
  // with its `agent_id` (seen live), and get nothing. The person's own PostToolBatch hooks' context stays, ours after it.
  on('classic.PostToolBatch', async ($, e, next) => {
    const result = await next(e)
    if (heartbeat === undefined || e.agent_id !== undefined) return result
    await onStopOrBatch($, e)
    try {
      const lines = await onToolBatch($)
      return lines.length === 0 ? result : { ...result, additionalContext: [...(result.additionalContext ?? []), ...lines] }
    } catch (error) {
      await noteError($, 'classic.PostToolBatch', error)
      return result
    }
  })

  // The clock: the main loop's last model request, the last time the cache was read. A subagent's request carries an
  // agentId and reads its own cache, not the main conversation's. One reading of the clock goes into this window's LAST_STEP
  // and then into the session's note, which every process on the session writes (core.ts, noteRequest): one reading, and in that order,
  // so that a window's own note is never later than its own last request, whichever of the two writes fails.
  on('turn.step', async function* ($, e, next) {
    if (e.agentId === undefined) {
      try {
        const now = await $.clock.now()
        if (heartbeat !== undefined) await $.state.set(LAST_STEP, now)
        await noteRequest($, now, heartbeat !== undefined)
      } catch (error) {
        await noteError($, 'turn.step', error)
      }
    }
    return yield* next(e)
  })
}

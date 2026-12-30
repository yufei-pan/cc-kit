// The wiring, against the engine's own dispatcher and a mocked clock. This file: acts across a switch of conversation (the gate), the ask across one, a stray ask,
// a switch with no start after it and a failed id read, and the gate sweep.
// The register tests are several files, one per subject, so that no one report outgrows the test kit's pipe; the world and the helpers they share are in
// fixtures/register-world.ts. Run: claude plugin test idle-compact
import { describe, expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import {
  MIN,
  T0,
  ID,
  CONFIG,
  PROGRESS,
  OTHER_SESSION,
  ASKED,
  KIT_WORDS,
  LONG,
  sessionStart,
  world,
  start,
  request,
  clearSession,
  endConversation,
  resumeSession,
  resumeAndCatchUp,
  ASK_RECORD,
  call,
  turnEnd,
  turnStart,
  stopHook,
  tline,
  transcriptOf,
  recordIn,
  WOKEN,
  OTHER_WOKEN,
  notRunWoken,
  HELD,
  openAsk,
} from './fixtures/register-world'
import type { World } from './fixtures/register-world'
import { asked, idle, owed, OLD_RECORD, sweepTests } from './fixtures/gate-sweep'
import type { Scenario } from './fixtures/gate-sweep'

/** The same for a `session.id` call whose fake threw (World.idThrows). */
const KIT_ID_WORDS = 'no implementation for session.id'
/** A give-way's words when no event of the mod's says a switch (core.ts, UNCONFIRMED). */
const UNCONFIRMED = 'the conversation could not be confirmed'

// One answer to "which conversation, and is a switch under way" (conversationNow), asked by the gate (inConversation) at the
// moment of each act that depends on which conversation runs: the idle decision's compaction, the keep-alive's fork, the ask's compaction
// and wake-up, and the dim lines. That each act is made in the gate and nowhere else is pinned by a source scan (test_idle_compact.py), and that no
// engine call sits between the gate's answer and an act by the describe at the end of this file (the call right before each act is the gate's read, and a
// switch is landed in each gate's read and in each act's own call). The tests here
// land a switch where one named path reads (the refusal test lands it in the compaction's own call, as the call arrives), and say what the mod then does:
// some have a mutant that removes its site's early exit or gives its act another place. A switch is landed three ways: the engine's id answering another conversation with no event (the stricter case
// of the lag), an in-process /resume whose engine id has not caught up (`resumeSession`), and a /clear that has completed (`clearSession`): the first two are
// "under way", the third only the id says (a switch that is done is no longer under way). The ask across a switch: before the asked compaction has
// returned a switch voids it (no compaction, nothing woken, no open record, also when that conversation is resumed back); from its return the ask's record
// says what happened (a /clear settles it, an in-process /resume leaves it owed).
describe('acts across a switch, and the ask across one', () => {
  /** Every line of every session's log of the run (a switch gives the session a new id, and a line goes to the id's file the engine answers then). */
  const allLines = (w: World) =>
    [...w.files].filter(([path]) => path.startsWith(`${CONFIG}/idle-compact/`) && path.endsWith('.jsonl')).flatMap(([, text]) => text.split('\n').filter(Boolean).map(l => JSON.parse(l)))
  const ofKind = (w: World, ...outcomes: string[]) => allLines(w).filter(l => outcomes.includes(l.outcome))

  async function idleBetweenTurns($: Engine, clock: { settle(): Promise<void> }) {
    await start($)
    await sessionStart($, { source: 'startup' }) // the mod hears ID, as its SessionStart hook does
    await turnStart($)
    await request($)
    await stopHook($, 0)
    await turnEnd($, clock)
  }

  // "The stretch is decided" is pinned by the engine answering the old conversation again with no event: a mutant that left the stretch undecided at a give-way
  // (`DECIDED_STEP` not written before the skip) compacts it at the next tick. Two minutes are enough: the window closes at 59 minutes, so a longer wait could not fail it.
  test('the idle decision: the engine answers another conversation while the hold is read: nothing is compacted, the line says switch, and the stretch is decided', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await idleBetweenTurns($, clock)
    w.afterHold = run => {
      if (run === 1) w.session = OTHER_SESSION // no event: the stricter case of the lag
    }
    await clock.advance(56 * MIN)
    expect([w.calls.hold ?? 0, w.calls.compact ?? 0]).toEqual([1, 0])
    expect(ofKind(w, 'skipped').map(l => [l.reason, l.detail])).toEqual([['switch', UNCONFIRMED]]) // no event says a switch
    expect(w.calls.compact ?? 0).toBe(0) // no later compaction either: the stretch is decided (a decision always marks it), and the new conversation has none of its own
    w.session = ID // the engine answers the old conversation again, with no event: the ticks go on, and the stretch is still decided
    await clock.advance(2 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
  })

  // The other fact of "under way": `switchEnded` alone (a session.end whose SessionStart has not come: the store emptied, the engine still
  // answering the old id). A mutant that ignored it in conversationNow (the `switchEnded` branch removed) fails this test and "a /resume queued behind the asking turn, in the engine lag".
  test('the idle decision: a session.end whose SessionStart has not come (store emptied, engine still answers the old id): nothing is compacted, the line says switch', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await idleBetweenTurns($, clock)
    w.afterHold = run => {
      if (run === 1) void endConversation($, w, 'resume') // the end came; its SessionStart has not
    }
    await clock.advance(56 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(ofKind(w, 'skipped').map(l => [l.reason, l.detail])).toEqual([['switch', null]]) // the mod's own event says the switch: no more is said
  })

  test('the idle decision: a /clear that completes while it reads is no longer under way, and the id says so: nothing is compacted', LONG, async ($, on) => {
    const { w, clock } = world(on, { usageTakes: 1_000 })
    await idleBetweenTurns($, clock)
    void clock.sleep(56 * MIN + 500).then(() => clearSession($, w)) // inside the context's read, which takes 1 s from the decision's start
    await clock.advance(57 * MIN)
    expect(w.session).toBe(OTHER_SESSION)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(ofKind(w, 'skipped').map(l => [l.reason, l.detail])).toEqual([['switch', null]])
  })

  test("the keep-alive's fork: a /clear that completes while the window's reads run: nothing is sent into the conversation switched to", LONG, async ($, on) => {
    const { w, clock } = world(on, { draft: 'half a thought' })
    await idleBetweenTurns($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(1) // the decision's own tick forked
    w.usageTakes = 2_000
    void clock.sleep(56 * MIN + 1_000).then(() => clearSession($, w)) // inside the second window's reads
    await clock.advance(57 * MIN)
    expect(w.session).toBe(OTHER_SESSION)
    expect(w.calls.fork).toBe(1)
  })

  test("the ask's compaction: a /resume that lands in the record's write (the early exit passed) compacts nothing (the gate gives way), and the ask is void: the record is settled, nothing is woken, also when resumed back", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.insideRecordWrite = () => resumeSession($, w, OTHER_SESSION) // the engine's id has not caught up
    await turnEnd($, clock)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
    expect(recordIn(w)).toMatchObject({ session: ID, why: 'compacted' })
    expect(typeof recordIn(w)?.settled).toBe('number') // a switch before the compaction has returned voids the ask, as an Esc does
    w.session = OTHER_SESSION
    await clock.advance(5 * MIN)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
    // resumed back: nothing is owed
    w.transcript = transcriptOf(tline(T0 - MIN))
    await endConversation($, w, 'resume', OTHER_SESSION)
    w.session = ID
    await sessionStart($, { source: 'resume', session_id: ID })
    await clock.advance(5 * MIN)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
  })

  // Seen live (2026-12-01, 2.1.333): with a /resume typed inside the asking turn, the compaction was called as the switch's `session.end` was raised and
  // the engine refused it as "a turn is in flight" (busy). The busy and cancelled branches have no check: until the asked compaction has returned the ask is void,
  // so the record is settled and the put-back is for the next completed turn (live runs show the busy branch; the test kit hands the mod its own
  // words for a text a fake throws, which afterThrow reads as `refused`, so it can't reach busy here). What the test kit shows is the refused branch with the same
  // switch: the record written says what is known (the did-not-run text), and it is owed when that conversation is resumed back.
  test('a refusal with a switch under way: the did-not-run record is written with the text the mod caught, nothing is put back, and it is woken with that text when resumed back', LONG, async ($, on) => {
    const { w, clock } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.onCompact = async () => {
      w.inTurn = true // the engine refuses the compaction (the test kit says `refused`)
      await resumeSession($, w, OTHER_SESSION) // its session.end and SessionStart came as the call arrived; the engine's id has not caught up
    }
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1)
    expect(recordIn(w)).toMatchObject({ session: ID, why: 'did-not-run', wake: notRunWoken(`Claude Code refused it (${KIT_WORDS})`) }) // the outcome is known, and the record says it
    expect(recordIn(w)?.settled).toBeUndefined()
    expect(w.order.filter(o => o.startsWith('ask '))).toEqual([`ask ${ASKED}`, 'ask null']) // written at the accept, taken at the turn end, and not put back
    expect(w.calls.submit ?? 0).toBe(0)
    // resumed back, it is owed and woken at the next tick, once, with that text
    w.inTurn = false
    await endConversation($, w, 'resume', OTHER_SESSION)
    w.session = ID
    await sessionStart($, { source: 'resume', session_id: ID })
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([notRunWoken(`Claude Code refused it (${KIT_WORDS})`)])
    expect(recordIn(w)?.settled).toBeDefined()
  })

  test('the ask gone from the emptied store before the turn end takes it: nothing is compacted, no record is written, and nothing is woken when that conversation is resumed back', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    await resumeSession($, w, OTHER_SESSION) // a /resume queued behind the asking turn ran first: the store was emptied, and the ask with it
    await turnEnd($, clock)
    expect(lines()).toEqual([]) // the turn end found no ask and ended there: no line (a hold read that threw, or a take of nothing, would write one)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0, w.files.has(ASK_RECORD)]).toEqual([0, 0, false])
    w.session = OTHER_SESSION
    await clock.advance(5 * MIN)
    await endConversation($, w, 'resume', OTHER_SESSION)
    w.session = ID
    await sessionStart($, { source: 'resume', session_id: ID })
    await clock.advance(5 * MIN)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0, w.files.has(ASK_RECORD)]).toEqual([0, 0, false])
  })

  test('a /resume queued behind the asking turn, in the engine lag: nothing of the ask reaches the resumed conversation, and no record is written', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.afterHold = run => {
      if (run === 2) {
        void (async () => {
          await resumeSession($, w, OTHER_SESSION)
          void clock.sleep(200).then(() => void (w.session = OTHER_SESSION)) // 2.1.333: 14 to 249 ms (upper bounds)
        })()
      }
    }
    await turnEnd($, clock)
    await clock.advance(1 * MIN)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
    expect(w.files.has(ASK_RECORD)).toBe(false) // the early exit (before the record, after the hold's read) caught it, as it does for a /clear: the ask is void
    // resumed back (the engine's id caught up to the other conversation, then the person resumes back): nothing is owed, and nothing is woken
    await endConversation($, w, 'resume', OTHER_SESSION)
    w.session = ID
    await sessionStart($, { source: 'resume', session_id: ID })
    await clock.advance(5 * MIN)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0, w.files.has(ASK_RECORD)]).toEqual([0, 0, false])
  })
})

// A stray ask costs nothing; a switch whose SessionStart never comes is over at the next main turn; a failed id read gives way.
describe('a stray ask, a switch with no start after it, a failed id read', () => {
  const errorsOf = (w: World) => [...w.files].filter(([path]) => path.endsWith('.jsonl') && path.includes('/idle-compact/')).flatMap(([, text]) => text.split('\n').filter(Boolean).map(l => JSON.parse(l))).filter(l => l.outcome === 'error')

  // In a live run the busy refusal's put-back reached the NEW conversation's store (14 ms after the `session.end`, before the SessionStart that took it); had it
  // come after, the ask of the old conversation would sit in the new one's store. Here the ask is planted as such a put-back would leave it.
  test("an ask of the conversation left, in the new conversation's store: taken at the turn end, and nothing is compacted or woken", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await sessionStart($, { source: 'startup' })
    await resumeAndCatchUp($, w, OTHER_SESSION)
    w.wiped.delete('ask')
    w.stale.ask = { progress: PROGRESS, session: ID } // the put-back, written after the SessionStart's settleAsk
    await turnStart($, 't2')
    await request($)
    await stopHook($, 0)
    await turnEnd($, clock)
    await clock.advance(1 * MIN)
    expect(w.order.filter(o => o.startsWith('ask '))).toEqual(['ask null']) // taken at the turn end, as every ask is, and dropped by askedTurnEnd's early exit
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0, w.files.has(ASK_RECORD)]).toEqual([0, 0, false])
  })

  // A /resume that failed or was cancelled after its `session.end` (not seen live) leaves no SessionStart: the tick waits, whatever the time, until a main turn starts.
  test("a session.end with no SessionStart after it keeps the tick waiting (one error line) until the next main turn's start releases it, a subagent's not", LONG, async ($, on) => {
    const { w, clock } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0 - 30_000)]]), transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await endConversation($, w, 'resume')
    await turnStart($, 's1', 'agent-1')
    await clock.advance(30 * MIN)
    expect(w.submits).toEqual([]) // the record owed its wake-up waits too
    expect(errorsOf(w).map(l => [l.where, l.message])).toEqual([['conversation', 'waiting: a conversation ended and its successor has not started']])
    await turnStart($, 't2')
    expect(errorsOf(w).at(-1)).toMatchObject({ where: 'turn.start', message: `a turn started with session ${ID} ended and no SessionStart noted after it: released` })
    await turnEnd($, clock)
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
    expect(errorsOf(w).length).toBe(2)
  })

  // The engine cannot answer the id inside the ask's gate. That is no refusal of the compaction (a wake-up saying "Claude Code refused it (<the read's error>)"
  // though no compaction was called), and in the wake-up it is not the wake itself (the record settled with no submit).
  test("the engine cannot answer the id when the ask's compaction is to be called: nothing is compacted, the agent is told nothing false, and the record stays owed and is woken at the next tick", LONG, async ($, on) => {
    const { w, clock } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.insideRecordWrite = async () => void (w.idThrows = 1) // the record's write is the last thing before the gate's id read
    await turnEnd($, clock)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(w.submits).toEqual([])
    expect(recordIn(w)).toMatchObject({ session: ID, why: 'compacted', wake: WOKEN })
    expect(recordIn(w)?.settled).toBeUndefined()
    expect(errorsOf(w).map(l => [l.where, l.message])).toEqual([['conversation', KIT_ID_WORDS]])
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
    expect(recordIn(w)?.settled).toBeDefined()
    expect(w.calls.compact ?? 0).toBe(0) // the wake-up of the compaction asked for says what it says whatever happened: it claims no outcome
  })

  // The same rule at the ask path's reads before the gate (inAskSession's three: askedTurnEnd's early exit, decideAfterAsk's first look and settleAsk's). A read that cannot say which conversation runs never voids the ask: only the engine
  // answering another id, or the mod's own events saying a switch (switchSeen), do; then the gate decides again. A failed read taken for another conversation at
  // askedTurnEnd's early exit or settleAsk's would leave no record, nothing compacted and the agent asleep; holdOf, given the ask's id, reads none of its own,
  // so a failed read is not answered 'unknown' (the agent woken with "compact-hold didn't answer", a false cause).
  test("the engine cannot answer the id at the ask's early exit (after the hold answered): the ask goes on: compacted and woken, the record settled by the wake", LONG, async ($, on) => {
    const { w, clock } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.afterHold = run => void (run === 2 && (w.idThrows = 1)) // the hold's answer at the turn end (run 1 is the accept's): the next read is the early exit's
    await turnEnd($, clock)
    await clock.advance(10_000)
    expect([w.calls.compact, w.submits.map(s => s.text)]).toEqual([1, [WOKEN]])
    expect(recordIn(w)).toMatchObject({ session: ID, why: 'compacted' })
    expect(typeof recordIn(w)?.settled).toBe('number')
    expect(errorsOf(w).map(l => [l.where, l.message])).toEqual([['conversation', KIT_ID_WORDS]])
  })

  test("the hold is asked of the ask's own conversation: a failed id read at the turn end is the early exit's, and the agent is not told that compact-hold didn't answer", LONG, async ($, on) => {
    const { w, clock } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.idThrows = 1 // the first id read after the turn end: the early exit's (holdOf is given the ask's id and reads none)
    await turnEnd($, clock)
    await clock.advance(10_000)
    expect([w.calls.hold, w.calls.compact, w.submits.map(s => s.text)]).toEqual([2, 1, [WOKEN]])
  })

  test("two failed id reads, the early exit's and the gate's: nothing is compacted, the record stays open and owed, and the next tick wakes the agent", LONG, async ($, on) => {
    const { w, clock } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.idThrows = 1 // the early exit's read
    w.insideRecordWrite = async () => void (w.idThrows = 1) // and the gate's: the record's write is the last thing before it
    await turnEnd($, clock)
    expect([w.calls.compact ?? 0, w.submits]).toEqual([0, []])
    expect(recordIn(w)).toMatchObject({ session: ID, why: 'compacted', wake: WOKEN })
    expect(recordIn(w)?.settled).toBeUndefined()
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
    expect(typeof recordIn(w)?.settled).toBe('number')
  })

  test("a compaction by another hand (SessionStart compact) while the ask is pending, the id read failing at settleAsk: the other-compaction record is written and the agent woken with its text", LONG, async ($, on) => {
    const { w, clock } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.idThrows = 1 // settleAsk's early exit (the SessionStart of a compaction reads no id before it)
    await sessionStart($, { source: 'compact' })
    await clock.advance(10_000)
    expect(recordIn(w)).toMatchObject({ session: ID, why: 'other-compaction' })
    expect(w.submits.map(s => s.text)).toEqual([OTHER_WOKEN])
    expect(typeof recordIn(w)?.settled).toBe('number')
  })

  test("the engine cannot answer the id at the tick: nothing is done, the error is said once however many ticks meet it, and the decision is made at the first tick it answers", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await sessionStart($, { source: 'startup' })
    await turnStart($)
    await request($)
    await stopHook($, 0)
    await turnEnd($, clock)
    await clock.advance(55 * MIN + 30_000)
    w.idThrows = 1 // the first id read of the tick at 56 minutes (with every read failing the error could not be written either: the log's file is named by the id)
    await clock.advance(30_000)
    expect(w.calls.compact ?? 0).toBe(0)
    expect([w.notices, w.calls.hold ?? 0]).toEqual([[], 0]) // nothing is done: no dim line, and not even the decision's first read
    expect(errorsOf(w).map(l => [l.where, l.message])).toEqual([['conversation', KIT_ID_WORDS]])
    w.idThrows = 1 // and at 57 minutes: the same words are not said again
    await clock.advance(1 * MIN)
    expect([w.calls.compact ?? 0, errorsOf(w).length]).toEqual([0, 1])
    await clock.advance(1 * MIN) // 58 minutes: the engine answers, and the stretch is decided
    expect(w.calls.compact).toBe(1)
  })

  // The idle decision hands the hold and the open check the id its tick read (`here`): neither reads the id, so an id read that fails during the decision's reads
  // is met by the gate's, which gives way (`switch`, the conversation could not be confirmed), not a `hold-unknown` skip whose line names compact-hold, which never ran.
  // Which id the two are asked about is pinned in register.test.ts, not here: mutants that ask the hold, or the open check, about another id pass this file.
  test("the idle decision's hold and open check read no id of their own: an id read failing in the decision's reads is the gate's, not a hold-unknown or open-unknown skip", LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await sessionStart($, { source: 'startup' })
    await turnStart($)
    await request($)
    await stopHook($, 0)
    await turnEnd($, clock)
    await clock.advance(55 * MIN + 30_000)
    w.usageTakes = 1_000 // the decision's context read, at the tick of 56 minutes: after it, the threshold, the box, the open check and the hold
    void clock.sleep(30_500).then(() => void (w.idThrows = 1))
    await clock.advance(1 * MIN)
    expect([w.calls.hold, w.calls.compact ?? 0]).toEqual([1, 0])
    expect(lines().filter(l => l.outcome === 'skipped').map(l => [l.reason, l.detail])).toEqual([['switch', UNCONFIRMED]])
    expect(errorsOf(w).map(l => [l.where, l.message])).toEqual([['conversation', KIT_ID_WORDS]])
  })
})

// The gate, pinned directly. Every act that shows in, or changes, the conversation that runs is made through `inConversation`: it asks which conversation runs
// and makes the act in the same step, with nothing awaited between the answer and the engine's call, so no await can come between an act's check and the act.
// The sweep's machinery and what it pins: fixtures/gate-sweep.ts. These are the mod's own paths.
describe('the gate', () => {
  const SCENARIOS: Scenario[] = [
    { name: 'the ask: its compaction, the dim line, the wake-up', over: () => ({}), run: ($, _w, clock, s) => asked($, clock, s, 2 * MIN), expected: ['session.compact', 'ui.log', 'prompt.submit'], actAt: [14, 18, 25], record: true, compactionFirst: true },
    { name: 'the ask refused by the engine: its compaction, the did-not-run wake-up', over: () => ({ compactThrows: 1 }), run: ($, _w, clock, s) => asked($, clock, s, 2 * MIN), expected: ['session.compact', 'prompt.submit'], actAt: [14, 25], record: true, compactionFirst: true },
    { name: 'the ask vetoed by a PreCompact hook: its compaction, the did-not-run wake-up', over: () => ({ compactSkip: 'a hook said no' }), run: ($, _w, clock, s) => asked($, clock, s, 2 * MIN), expected: ['session.compact', 'prompt.submit'], actAt: [14, 25], record: true, compactionFirst: true },
    { name: 'the ask of a held session (compact-hold): the did-not-run wake-up', over: () => ({}), run: ($, w, clock, s) => asked($, clock, s, 2 * MIN, () => void (w.hold = HELD.hold)), expected: ['prompt.submit'], actAt: [19], record: true, compactionFirst: false },
    { name: 'the ask with compact-hold not answering: the did-not-run wake-up', over: () => ({}), run: ($, w, clock, s) => asked($, clock, s, 2 * MIN, () => void (w.hold = { exitCode: 1, stdout: '' })), expected: ['prompt.submit'], actAt: [19], record: true, compactionFirst: false },
    {
      name: "the ask settled by another compaction (the person's): the wake-up",
      over: () => ({}),
      run: async ($, _w, clock, s) => {
        await start($)
        await sessionStart($, { source: 'startup' })
        await call($)
        s.armed = true
        await sessionStart($, { source: 'compact' }) // the person compacted: the ask is settled and the wake-up is decided on the flight
        await clock.settle()
        await clock.advance(10_000)
      },
      expected: ['prompt.submit'],
      actAt: [14],
      record: true,
      compactionFirst: false,
    },
    { name: 'the record owed at a tick after a resume back: the wake-up', over: () => ({ files: OLD_RECORD(), transcript: transcriptOf(tline(T0 - MIN)) }), run: ($, w, clock, s) => owed($, w, clock, s), expected: ['prompt.submit'], actAt: [28], record: true, compactionFirst: false },
    { name: 'the idle decision: its compaction and the dim line', over: () => ({ transcript: transcriptOf(tline(T0)) }), run: ($, _w, clock, s) => idle($, clock, s, 55 * MIN + 30_000), expected: ['session.compact', 'ui.log'], actAt: [32, 36], record: false, compactionFirst: false },
    { name: "the keep-alive's fork", over: () => ({ draft: 'half a thought', transcript: transcriptOf(tline(T0)) }), run: ($, _w, clock, s) => idle($, clock, s, 55 * MIN + 30_000), expected: ['model.fork'], actAt: [33], record: false, compactionFirst: false },
  ]
  sweepTests(SCENARIOS)
})

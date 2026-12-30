// The wiring, against the engine's own dispatcher and a mocked clock. This file: an ask's record still owed its wake-up, woken or settled at a tick.
// The register tests are several files, one per subject; the world they share is fixtures/register-world.ts. Run: claude plugin test idle-compact
import { describe, expect, test } from 'claude-code/testing'
import {
  MIN,
  LONG,
  T0,
  ID,
  OTHER_SESSION,
  sessionStart,
  world,
  start,
  ASK_RECORD,
  call,
  turnStart,
  tline,
  transcriptOf,
  recordIn,
  WOKEN,
  OTHER_WOKEN,
  openAsk,
  readsWithNoAsk,
  record,
} from './fixtures/register-world'

/** The lines a compaction leaves: its boundary and the summary (no main-thread assistant line, as a live check showed). */
const compactionLines = (at: number) => [
  JSON.stringify({ type: 'system', subtype: 'compact_boundary', isSidechain: false, timestamp: new Date(at).toISOString(), compactMetadata: { trigger: 'manual' } }),
  JSON.stringify({ type: 'user', isSidechain: false, isCompactSummary: true, timestamp: new Date(at).toISOString(), message: { role: 'user', content: 'A summary of the work so far ü→ …' } }),
]

describe('owed at ticks', () => {
  // The README's "The ask's record": a mod reload during the compaction does not lose the wake-up (the next check sends it).
  test('a record still open after a reload during the compaction gets its wake-up at the next tick', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0 - 30_000)]]), transcript: transcriptOf(tline(T0 - MIN), ...compactionLines(T0 - 10_000)) })
    await start($) // the new worker
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
    expect(lines()).toEqual([{ at: new Date(T0 + MIN).toISOString(), session: ID, outcome: 'woken', wake: 'sent' }]) // the one line: the wake-up's
    expect(recordIn(w)?.settled).toBe(T0 + MIN)
    await clock.advance(5 * MIN)
    expect(w.calls.submit).toBe(1)
  })

  // A process that ended before the wake-up, and the session resumed in a new one (a worker of its own, which finds the record open): it settles the record when the
  // transcript shows a request after it, and else wakes it at its first tick.
  test("a worker started over an open record whose transcript shows no request after it: it is woken at the first tick", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0 - 30_000)]]), transcript: transcriptOf(tline(T0 - MIN), ...compactionLines(T0 - 10_000)) })
    await start($)
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
    expect(lines().map(l => l.outcome)).toEqual(['woken'])
  })
  test("a worker started over an open record whose transcript shows a request after it: it is settled with no wake-up", LONG, async ($, on) => {
    const { w, clock } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0 - 30_000)]]), transcript: transcriptOf(tline(T0 - MIN), ...compactionLines(T0 - 10_000), tline(T0 + 5_000)) })
    await start($)
    await clock.advance(1 * MIN)
    expect([w.calls.submit ?? 0, recordIn(w)?.settled]).toEqual([0, T0 + MIN])
  })

  test("nor does a line Claude Code writes itself at a start (model <synthetic>, no API error): the record is still owed, and woken", LONG, async ($, on) => {
    const own = tline(T0 + 5_000, { isApiErrorMessage: false, message: { model: '<synthetic>', role: 'assistant', content: [{ type: 'text', text: 'nothing to answer' }] } })
    const { w, clock } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: transcriptOf(tline(T0 - MIN), own) })
    await start($)
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
  })

  test('a local slash command does not: a user line with <command-name> and no assistant line after it', LONG, async ($, on) => {
    const slash = JSON.stringify({ type: 'user', isSidechain: false, timestamp: new Date(T0 + 30_000).toISOString(), message: { role: 'user', content: '<command-name>/context</command-name>' } })
    const { w, clock } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: transcriptOf(tline(T0 - MIN), slash) })
    await start($)
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
  })

  test('the decision another compaction queues reads its record again: one a tick decided meanwhile is not woken twice', LONG, async ($, on) => {
    // A tick is on the flight, reading the record's file slowly (5 s here), when Claude Code's own compaction settles a pending
    // ask: settleAsk writes the record outside the flight and queues its decision. The tick then reads that record, owed, and
    // wakes the session; the queued decision, with its copy, must not wake it again.
    const { w, clock } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0 - 60 * MIN, { settled: T0 - 59 * MIN })]]), transcript: transcriptOf(tline(T0 - MIN)), recordTakes: 5_000 })
    await start($)
    await call($)
    await clock.advance(1 * MIN + 1_000) // the tick at 1 min is in its 5-second read
    await sessionStart($, { source: 'compact' })
    await clock.advance(30_000)
    expect(w.submits.map(s => s.text)).toEqual([OTHER_WOKEN])
    expect(recordIn(w)?.settled).toEqual(expect.any(Number))
  })

  // The README's "The ask's record": it waits for the person's next request, which settles it.
  test('a record is not woken while the newest line is a usage-limit cut-off older than it', LONG, async ($, on) => {
    const cut = tline(T0 - MIN, {
      isApiErrorMessage: true,
      apiError: 'usage_limit_reached',
      quotaLimits: { rateLimitType: 'seven_day', resetsAt: 1_800_000_000 },
      message: { model: '<synthetic>', role: 'assistant', content: [{ type: 'text', text: 'limit' }] },
    })
    const { w, clock } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: transcriptOf(cut) })
    await start($)
    await clock.advance(3 * MIN)
    expect([w.calls.submit ?? 0, recordIn(w)?.settled]).toEqual([0, undefined])
  })

  test('no tick decision while a turn is in flight', LONG, async ($, on) => {
    const { w, clock } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await turnStart($)
    await clock.advance(70 * MIN)
    expect(w.calls.submit ?? 0).toBe(0)
    expect(w.calls.dd ?? 0).toBe(0) // not even the transcript is read
    await $.turn.complete({ answer: '', durationMs: 1, isAborted: true, turnId: 't1', reason: 'aborted' })
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
  })

  // The session open in two terminals, the agent in the other one asking: its compaction (57 s at the median, 2 minutes and more at a large context) runs past
  // this process's tick, which finds the record open and no request after it. Seen live (2.1.357): this process sent the wake-up into its own older copy.
  /** The one line of a wake-up a tick holds back, at the first tick that does. */
  const heldBack = (reason: 'open-elsewhere' | 'open-unknown') => ({ at: new Date(T0 + MIN).toISOString(), session: ID, outcome: 'waiting', reason })

  test('a record still open while another process has the session open is left to that process; once that is closed, it is woken here', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: transcriptOf(tline(T0 - MIN)) })
    w.records.set('5151.json', record(5151, '777000'))
    w.procs.set(5151, '777000')
    await start($)
    await clock.advance(3 * MIN)
    expect([w.calls.submit ?? 0, recordIn(w)?.settled]).toEqual([0, undefined])
    expect(lines()).toEqual([heldBack('open-elsewhere')]) // once for the wake-up, not at each of the three ticks
    w.procs.delete(5151)
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
    expect(lines().map(l => l.outcome)).toEqual(['waiting', 'woken'])
  })

  // Without /proc (macOS) it can never be told, so no tick there ever sends an owed wake-up.
  for (const [name, over] of [['its session records cannot be listed', { sessionsMissing: true }], ['there is no /proc (macOS)', { noProc: true }]] as const) {
    test(`nor is it woken while it cannot be told whether another process has the session open: ${name}`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { files: new Map([[ASK_RECORD, openAsk(T0)]]), transcript: transcriptOf(tline(T0 - MIN)), ...over })
      await start($)
      await clock.advance(70 * MIN)
      expect([w.calls.submit ?? 0, recordIn(w)?.settled]).toEqual([0, undefined])
      expect(lines()).toEqual([heldBack('open-unknown')])
    })
  }

  for (const [name, text] of [['a settled record', openAsk(T0, { settled: T0 + 1 })], ["one of another session's", openAsk(T0, { session: OTHER_SESSION })]]) {
    test(`${name} is left alone: no wake-up, the record as it was${readsWithNoAsk ? '' : ', the transcript not read'}`, LONG, async ($, on) => {
      const { w, clock } = world(on, { files: new Map([[ASK_RECORD, text as string]]), transcript: transcriptOf(tline(T0 - MIN)) })
      await start($)
      await clock.advance(3 * MIN)
      expect([w.calls.submit ?? 0, w.files.get(ASK_RECORD)]).toEqual([0, text])
      expect([w.calls.info ?? 0, w.calls.dd ?? 0]).toEqual(readsWithNoAsk ? [3, 3] : [0, 0]) // the path asked for and the transcript read at each tick
    })
  }
})

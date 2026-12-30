// The wiring, against the engine's own dispatcher and a mocked clock. This file: the idle decision and its keep-alive: the window, the skips, the off switches, the hold, another process, the heartbeat.
// The register tests are several files, one per subject, so that no one report outgrows the test kit's pipe; the world and the helpers they share are in
// fixtures/register-world.ts. Run: claude plugin test idle-compact
import { describe, expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { ModelForkResult, ModelUsage } from 'claude-code'
import { KEEP_CAP, PAUSED } from '../hooks/decide'
import {
  MIN,
  T0,
  ID,
  LOG,
  SUMMARY,
  KIT_WORDS,
  warmFor,
  KEEP_OUTCOMES,
  LONG,
  decided,
  OWN_PID,
  OWN_START,
  record,
  world,
  sessionStart,
  start,
  request,
  turnEnd,
  KIT_RUN_WORDS,
  CONFIG,
  OTHER_SESSION,
  agent,
  tline,
  transcriptOf,
  NOT_HELD,
  ASK_RECORD,
  openAsk,
  call,
  resumeSession,
} from './fixtures/register-world'
import type { World } from './fixtures/register-world'

/** The same for the default 250K session. */
const WARM = warmFor(250_000)

/** The files the mod has written but the session's note, which a window writes at each of its requests: none says that nothing was logged. */
const logged = (w: World) => [...w.files.keys()].filter(path => !path.endsWith('.request'))

describe('an idle session', () => {
  // A Claude Code whose usage carries no promptCache (the README's "The cache it relies on").
  test('a Claude Code that gives no cache lifetime counts as the hour', LONG, async ($, on) => {
    const { w, clock } = world(on, { cacheTtl: undefined })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(57 * MIN)
    expect(w.calls.compact).toBe(1)
  })

  test('compacts once, when the window opens, and logs it with the cache read', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(55 * MIN)
    expect(w.calls.usage ?? 0).toBe(0) // before the window a tick reads nothing
    expect(w.calls.compact ?? 0).toBe(0)
    await clock.advance(1 * MIN)
    expect(w.calls.compact).toBe(1)
    await clock.advance(30 * MIN)
    expect(w.calls.compact).toBe(1)
    const [line, ...more] = lines()
    expect(more).toEqual([])
    expect(line).toEqual({
      at: new Date(T0 + 56 * MIN).toISOString(),
      session: ID,
      outcome: 'compacted',
      idleMinutes: 56,
      contextTokens: 250_000,
      minTokens: 200_000,
      tokensBefore: 250_000,
      tokensAfter: 21_000,
      durationMs: 0,
      usage: { input_tokens: 9, output_tokens: 3000, cache_read_input_tokens: 249_000, cache_creation_input_tokens: 0 },
    })
    // the one dim line in the session: why the context is short when the person is back
    // the engine puts the plugin's name in front of it
    expect(w.notices).toEqual(['compacted after 56 min idle, 250K → 21K'])
  })

  // The fake does what the real engine does: the engine refuses a compaction while a turn runs ("a turn is running"), so a request with no turn
  // end since is a session in a turn, not an idle one: the stretch is skipped as refused. A fake that accepted a compaction mid-turn would let
  // tests pass that the engine fails.
  test('a request with no turn end since is a session in a turn: the window\'s compaction is refused, as the engine refuses it', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await request($)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(w.tokens).toBe(250_000) // nothing was compacted
    expect(decided(lines()).map(line => [line.outcome, line.reason])).toEqual([['skipped', 'refused']])
  })

  test('reads the threshold from CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 120_000 }, { HOME: '/home/someone', CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS: '100000' })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines()[0].minTokens).toBe(100_000)
  })

  test('logs under CLAUDE_CONFIG_DIR when it is set', LONG, async ($, on) => {
    const { w, clock } = world(on, {}, { HOME: '/home/someone', CLAUDE_CONFIG_DIR: '/cfg' })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect([...w.files.keys()]).toEqual([`/cfg/idle-compact/${ID}.request`, `/cfg/idle-compact/${ID}.jsonl`])
  })

  test('a subagent request does not move the clock', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(30 * MIN)
    await request($, 'agent-1')
    await clock.advance(26 * MIN)
    expect(w.calls.compact).toBe(1)
  })

  test('the stretch is decided before the compaction call is made, so nothing that happens during it can decide it again', LONG, async ($, on) => {
    const { w, clock } = world(on, { compactTakes: 3 * MIN })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN - 1) // just before the window opens
    expect(w.order).toEqual([])
    await clock.advance(1) // the decision: the call starts, and takes 3 minutes
    expect(logged(w)).toEqual([]) // still running: nothing logged yet
    expect(w.order).toEqual([`decided ${T0}`, 'compact']) // the mark is written first, and once, for the request's time
  })

  test('the stretch is decided before the checks too: a read that fails leaves it decided', LONG, async ($, on) => {
    const { w, clock } = world(on, { draft: undefined })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.order).toEqual([`decided ${T0}`])
    expect(w.calls.draft).toBe(1)
  })

  test('a compaction that runs for minutes is not joined by a second call from the ticks that pass meanwhile', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { compactTakes: 3 * MIN })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN) // the call starts, and is still running
    await clock.advance(3 * MIN)
    expect(w.calls.compact).toBe(1) // the ticks at 57 and 58 skip their idle part while the call runs; the one at 59 comes after it returns and finds the stretch decided (the mark, set first, still covers a reload's worker)
    await clock.advance(10 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().map(line => [line.outcome, line.durationMs])).toEqual([['compacted', 3 * MIN]])
  })

  test('the decision is one: a second tick in the window does nothing, whatever has changed', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { draft: 'half a thought' })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN) // the decision: a draft is there
    expect(decided(lines()).map(line => line.reason)).toEqual(['draft'])
    w.draft = '' // the person clears it, and the window is still open
    await clock.advance(10 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(w.calls.draft).toBe(1) // not even asked again
    expect(decided(lines()).length).toBe(1) // the stretch is kept warm instead (the keep-alive's tests)
  })

  test('a main-loop request starts a new stretch, with a decision of its own', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(50 * MIN)
    await request($)
    await turnEnd($, clock)
    await clock.advance(55 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    await clock.advance(1 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().length).toBe(1)
  })

  test('a stretch decided on a draft gives way to the next request, which decides afresh', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { draft: 'half a thought' })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(57 * MIN)
    expect(decided(lines()).map(line => line.reason)).toEqual(['draft'])
    w.draft = ''
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(decided(lines()).map(line => line.outcome)).toEqual(['skipped', 'compacted'])
  })

  test('a compaction refused (a turn running) is not tried again; its line is written at the decision, with the words the mod caught (the test kit\'s here, Claude Code\'s live)', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { compactThrows: 1 })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(61 * MIN)
    expect(w.calls.compact).toBe(1) // 56; the ticks at 57 to 59 don't call again
    expect(decided(lines())).toEqual([
      {
        at: new Date(T0 + 56 * MIN).toISOString(),
        session: ID,
        outcome: 'skipped',
        idleMinutes: 56,
        reason: 'refused',
        detail: KIT_WORDS, // what the mod caught, unchanged: the test kit's words (it skips a hook that throws), Claude Code's live
      },
    ])
  })

  // The test kit can't carry a thrown text: it hands the mod its own words in place of the fake's, so this tests only that a
  // refusal of any words leaves the stretch decided, with the compaction not tried again and the context untouched. The
  // engine's words for an Esc, "Compaction canceled.", are read by afterThrow (decide.test.ts, which an ask's turn end uses;
  // the idle decision logs them as `refused`), and were checked live.
  test('a compaction that throws is not answered with another call, and leaves the context alone', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { compactThrows: 1 })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(w.tokens).toBe(250_000) // the context stays
    expect(w.notices).toEqual([])
    expect(decided(lines()).map(line => [line.outcome, line.reason])).toEqual([['skipped', 'refused']])
  })

  test('a compaction a PreCompact hook vetoed is not tried again either', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { compactSkip: 'blocked by a hook' })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(decided(lines()).map(line => [line.outcome, line.reason, line.detail])).toEqual([['skipped', 'blocked', 'blocked by a hook']])
  })

  test('a new request after a refusal starts a new stretch, which makes its own call', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { compactThrows: 1 })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(57 * MIN)
    expect(w.calls.compact).toBe(1)
    await request($) // the person's next prompt: a new request, so a new stretch
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(2)
    expect(decided(lines()).map(line => [line.outcome, line.reason])).toEqual([['skipped', 'refused'], ['compacted', undefined]])
  })

  test('every outcome line carries all of its fields, null when empty', LONG, async ($, on) => {
    const { clock, lines } = world(on, { draft: 'x' })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(Object.keys(lines()[0]).sort()).toEqual(['at', 'detail', 'idleMinutes', 'outcome', 'reason', 'session'])
    expect(lines()[0].detail).toBeNull()
  })
})

// A git worktree the session removed itself (seen 2026-12-22): a program started in the session's folder then fails with
// ENOENT, so an idle session there was neither compacted nor kept warm. Every test's world is such a session (the process.run
// fake, fixtures/register-world.ts); this one runs each program the mod starts.
describe('a session whose folder was removed', () => {
  test('is compacted when idle all the same: compact-hold and dd are each started from /', LONG, async ($, on) => {
    // a hold that has ended is still on file, so compact-hold is asked; a record still open has the transcript read
    const { w, clock, lines } = world(on, { hold: { ...NOT_HELD }, files: new Map([[ASK_RECORD, openAsk(T0 - 30_000)]]), transcript: transcriptOf(tline(T0)) })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(lines().map(line => [line.outcome, line.where ?? line.reason])).toEqual([['compacted', undefined]])
    expect([...new Set(w.runs.map(run => `${run.program} from ${run.cwd}`))].sort()).toEqual(['compact-hold from /', 'dd from /'])
  })
})

describe('a missed window', () => {
  // The process was asleep, or the host too loaded for a tick: the first tick of the stretch finds it already over. A
  // reload has the same shape: the worker starts with the last request in $.state and no tick behind it.
  async function missed(
    $: Engine,
    w: World,
    clock: { set(ms: number): Promise<void>; advance(ms: number): Promise<void> },
  ) {
    await clock.set(T0 + 61 * MIN)
    w.stale.lastStep = T0 // the request stands in $.state, as it does after a reload
    await start($)
    await clock.advance(1 * MIN)
  }

  test('is decided at the first tick and logged, with nothing compacted and nothing read but the off switches', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await missed($, w, clock)
    expect(w.calls.compact ?? 0).toBe(0) // the cache may be cold: a compaction would pay for it for nothing
    expect([w.calls.usage ?? 0, w.calls.draft ?? 0, w.calls.fill ?? 0, w.calls.sessions ?? 0, w.calls.hold ?? 0]).toEqual([0, 0, 0, 0, 0])
    await clock.advance(30 * MIN)
    expect(lines()).toEqual([
      {
        at: new Date(T0 + 62 * MIN).toISOString(),
        session: ID,
        outcome: 'skipped',
        idleMinutes: 62,
        reason: 'no-tick-in-window',
        detail: null,
      },
    ])
  })

  test('is logged for a small session too: a check that could not look is no evidence of small', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 5_000 })
    await missed($, w, clock)
    expect(lines().map(line => line.reason)).toEqual(['no-tick-in-window'])
    expect(w.calls.usage ?? 0).toBe(0)
  })

  test('is silent when the mod is switched off', LONG, async ($, on) => {
    const { w, clock } = world(on, { settings: { idleCompaction: false } })
    await missed($, w, clock)
    expect(logged(w)).toEqual([])
  })

  test('is over once decided: the next request starts a stretch that compacts', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await missed($, w, clock)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().map(line => line.outcome)).toEqual(['skipped', 'compacted'])
  })
})

describe('nothing fires, and the stretch is logged as skipped with its reason', () => {
  // compact-hold where the mod runs it (core.ts, holdOf); a run that throws (it did not start, ran past its time, or answered in another form) is one `error` line
  // naming the program, before the skip.
  const HOLD = `${CONFIG}/skills/compact-hold/bin/compact-hold`
  const holdError = (message: string) => ({ at: new Date(T0 + 56 * MIN).toISOString(), session: ID, outcome: 'error', where: 'compact-hold', message: `${HOLD}: ${message}` })
  const errors: Record<string, Record<string, unknown>> = {
    'compact-hold not starting': holdError(KIT_RUN_WORDS),
    'compact-hold answering in another form': holdError('JSON Parse error: Unexpected identifier "not"'),
  }
  const cases: [string, Partial<World>, string, Record<string, number>][] = [
    // Its cache ran out 51 minutes before the window: a compaction would pay for the whole context, and so would a re-send.
    ['on the 5-minute cache', { cacheTtl: '5m' }, 'cold', { draft: 0, hold: 0, fork: 0 }],
    // The keep-alive that follows a draft reads the session records before its first fork, so only the hold is left.
    ['a draft', { draft: 'half a thought' }, 'draft', { fill: 0, hold: 0 }],
    // A dialog's refusal comes only from the engine (the test kit strips a hook's own), so no test here can give one.
    ['a box that gave no cause', { fill: { isFilled: false } }, 'prompt-unknown', { sessions: 0, hold: 0 }],
    ['held', { hold: { exitCode: 0, stdout: JSON.stringify({ session: ID, held: true }) } }, 'held', {}],
    ['compact-hold failing', { hold: { exitCode: 1, stdout: '' } }, 'hold-unknown', {}],
    ['compact-hold failing but printing an answer', { hold: { exitCode: 1, stdout: JSON.stringify({ session: ID, held: false }) } }, 'hold-unknown', {}],
    ['compact-hold not starting', { hold: 'throw' }, 'hold-unknown', {}],
    ['compact-hold answering without a held field', { hold: { exitCode: 0, stdout: JSON.stringify({ session: ID }) } }, 'hold-unknown', {}],
    ['compact-hold answering in another form', { hold: { exitCode: 0, stdout: 'not held: session x' } }, 'hold-unknown', {}],
  ]
  for (const [name, over, reason, never] of cases) {
    test(name, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, over)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(70 * MIN)
      expect(w.calls.compact ?? 0).toBe(0)
      for (const [call, times] of Object.entries(never)) expect(w.calls[call] ?? 0).toBe(times)
      expect(decided(lines())).toEqual([
        ...(errors[name] === undefined ? [] : [errors[name]]),
        { at: new Date(T0 + 56 * MIN).toISOString(), session: ID, outcome: 'skipped', idleMinutes: 56, reason, detail: null },
      ])
      expect(w.draft).toBe(over.draft ?? '') // a draft is never touched
    })
  }
})

describe("a hold, read from compact-hold's own file", () => {
  test('with none on file nothing is held and compact-hold is not run, so a session without it installed is compacted as any other', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(57 * MIN)
    expect(w.runs.filter(run => run.program === 'compact-hold')).toEqual([])
    expect(lines().map(line => line.outcome)).toEqual(['compacted'])
  })

  test('with one on file compact-hold says whether it still stands, run at <config dir>/skills/compact-hold/bin/compact-hold, CLAUDE_CONFIG_DIR when it is set', LONG, async ($, on) => {
    const { w, clock } = world(on, { hold: { ...NOT_HELD } }, { HOME: '/home/someone', CLAUDE_CONFIG_DIR: '/cfg' }) // the fake answers the hold only under /cfg, and only of a hold on file there
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(57 * MIN)
    expect(w.runs.filter(run => run.program === 'compact-hold')).toHaveLength(1)
    expect([w.calls.hold, w.calls.compact]).toEqual([1, 1])
  })

  test('one that cannot be run costs one error line per worker, whatever the stretches: each skips as hold-unknown', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { hold: 'throw' })
    await start($)
    for (const _ of [1, 2]) {
      await request($)
      await turnEnd($, clock)
      await clock.advance(57 * MIN)
    }
    expect(w.calls.hold).toBe(2)
    expect(decided(lines()).map(l => [l.outcome, l.reason ?? l.where])).toEqual([['error', 'compact-hold'], ['skipped', 'hold-unknown'], ['skipped', 'hold-unknown']])
  })

  test('a registration the engine rejects costs one session.start error line, and the idle stretch still compacts', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { registerThrows: 'this host cannot add tools at run time' })
    await start($)
    expect(w.calls.register).toBe(1)
    await request($)
    await turnEnd($, clock)
    await clock.advance(57 * MIN)
    expect([w.calls.hold, w.calls.compact]).toEqual([1, 1])
    expect(decided(lines()).map(l => [l.outcome, l.where ?? l.reason])).toEqual([['error', 'session.start'], ['compacted', undefined]])
  })
})

describe('a stretch that was never a candidate ends without a line', () => {
  const cases: [string, Partial<World>][] = [
    ['below the threshold', { tokens: 199_999 }],
    ['no context figure', { tokens: undefined }],
  ]
  for (const [name, over] of cases) {
    test(name, LONG, async ($, on) => {
      const { w, clock } = world(on, over)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(70 * MIN)
      expect(logged(w)).toEqual([]) // no file for a session that was never big enough
      expect(w.calls.compact ?? 0).toBe(0)
      expect([w.calls.draft ?? 0, w.calls.fill ?? 0, w.calls.sessions ?? 0, w.calls.hold ?? 0]).toEqual([0, 0, 0, 0])
      expect(w.calls.usage).toBe(1) // one decision, one read of the size; the later ticks read nothing
      expect(w.notices).toEqual([])
    })
  }

  test('a stretch that did reach a later check still gets its line', LONG, async ($, on) => {
    const { lines, clock } = world(on, { draft: 'half a thought' })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(decided(lines()).map(line => line.reason)).toEqual(['draft'])
  })
})

describe("a compaction that wasn't ours", () => {
  // Claude Code's own idle compaction, /compact and the limit leave no context figure until the next response, which
  // reads as small and is silent: the transcript's compact_boundary records them. Ours never fires on top of them.
  test("Claude Code's own idle compaction before the window: ours does not fire, and says nothing", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
    await $.session.compact({ trigger: 'auto', messages: SUMMARY }) // Claude Code's own, at 54 min
    await clock.advance(10 * MIN)
    expect(w.calls.compact).toBe(1) // the engine's, not ours
    expect(logged(w)).toEqual([])
    expect(w.notices).toEqual([])
  })

  test('a /compact typed early, then an hour idle: the same', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(10 * MIN)
    await $.session.compact({ trigger: 'manual', messages: SUMMARY })
    await clock.advance(50 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(logged(w)).toEqual([])
  })

  test('a compaction before the last request does not count: the next stretch compacts', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await $.session.compact({ trigger: 'manual', messages: SUMMARY })
    await clock.advance(1 * MIN)
    w.tokens = 250_000
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(2)
    expect(lines().map(line => line.outcome)).toEqual(['compacted'])
  })

  // Claude Code's own starts at 54 minutes; on the author's machine it took 172 s at the p95 and 206 s at most (December 2026), so some still run when the window opens.
  test("Claude Code's own idle compaction still running when the window opens: the check waits for it, and nothing is refused, re-sent or logged", LONG, async ($, on) => {
    const { w, clock } = world(on, { compactTakes: 150_000 })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
    void $.session.compact({ trigger: 'auto', messages: SUMMARY })
    await clock.advance(16 * MIN)
    expect([w.calls.compact, w.calls.fork ?? 0, logged(w).length]).toEqual([1, 0, 0]) // the engine's alone
  })

  test("Claude Code's own fails after the window opened: ours runs at the next check, inside the window", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { compactTakes: 150_000, compactThrows: 1 })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
    void $.session.compact({ trigger: 'auto', messages: SUMMARY }).catch(() => undefined)
    await clock.advance(2 * MIN + 59_000)
    expect(w.calls.compact).toBe(1)
    await clock.advance(1_000)
    expect(w.calls.compact).toBe(2)
    await clock.advance(150_000)
    expect(lines().map(line => [line.outcome, line.idleMinutes])).toEqual([['compacted', 57]])
  })

  test('a compaction Claude Code refuses for another reason: ours is refused, once, and says so', LONG, async ($, on) => {
    // The engine's words for it can't be carried by the test kit.
    const { w, clock, lines } = world(on, { compactThrows: 1 })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(decided(lines()).map(line => [line.outcome, line.reason])).toEqual([['skipped', 'refused']])
  })
})

describe('the off switches', () => {
  const off: [string, Partial<World>, Record<string, string>][] = [
    ['"idleCompaction": false', { settings: { idleCompaction: false } }, {}],
    ['"autoCompactEnabled": false', { settings: { autoCompactEnabled: false } }, {}],
    ['DISABLE_COMPACT=1', {}, { DISABLE_COMPACT: '1' }],
    ['DISABLE_COMPACT=true', {}, { DISABLE_COMPACT: 'true' }],
    ['DISABLE_COMPACT= YES (case and spaces)', {}, { DISABLE_COMPACT: ' YES ' }],
    ['DISABLE_AUTO_COMPACT=1', {}, { DISABLE_AUTO_COMPACT: '1' }],
    ['DISABLE_AUTO_COMPACT=on', {}, { DISABLE_AUTO_COMPACT: 'on' }],
  ]
  for (const [name, over, env] of off) {
    test(`${name}: nothing compacts, nothing is read, nothing is said`, LONG, async ($, on) => {
      const { w, clock } = world(on, over, { HOME: '/home/someone', ...env })
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(70 * MIN)
      expect(w.calls.compact ?? 0).toBe(0) // not even the one refused call DISABLE_COMPACT would have cost
      expect([w.calls.usage ?? 0, w.calls.draft ?? 0, w.calls.fill ?? 0, w.calls.sessions ?? 0, w.calls.hold ?? 0]).toEqual([0, 0, 0, 0, 0])
      expect(logged(w)).toEqual([]) // silent: no line, no file
      expect(w.notices).toEqual([])
    })
  }

  // 0, false, no, off and an empty value are how the engine reads "not set" for these variables
  for (const value of ['0', 'false', 'no', 'off', '']) {
    test(`DISABLE_COMPACT=${JSON.stringify(value)} is not a switch`, LONG, async ($, on) => {
      const { w, clock } = world(on, {}, { HOME: '/home/someone', DISABLE_COMPACT: value })
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect(w.calls.compact).toBe(1)
    })
  }

  test('"idleCompaction": true and an unrelated setting are not switches', LONG, async ($, on) => {
    const { w, clock } = world(on, { settings: { idleCompaction: true, autoCompactEnabled: true, theme: 'dark' } })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
  })

  test('read at the decision, once: an edit before the window is seen, and the read is not repeated', LONG, async ($, on) => {
    const { w, clock } = world(on, { settings: { idleCompaction: false } })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(30 * MIN)
    w.settings = {} // switched on again before the window opens
    await clock.advance(26 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(w.calls.settings).toBe(2) // the two keys, read once
  })

  test('turned off before the window: nothing compacts', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(30 * MIN)
    w.settings = { idleCompaction: false }
    await clock.advance(40 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(logged(w)).toEqual([])
  })

  test('off at the decision is off for the stretch, even if switched on inside the window; the next stretch decides afresh', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { settings: { idleCompaction: false } })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN) // the decision
    w.settings = {}
    await clock.advance(10 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(logged(w)).toEqual([])
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().map(line => line.outcome)).toEqual(['compacted'])
  })
})

describe('a read that sets nothing', () => {
  test('is an error for the decision, logged once: not a loop, and not tried again in the stretch', LONG, async ($, on) => {
    // the prompt box answers without a text: decide would ask for the draft again, for good
    const { w, clock, lines } = world(on, { draft: undefined })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(w.calls.draft).toBe(1)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(lines()).toEqual([
      {
        at: new Date(T0 + 56 * MIN).toISOString(),
        session: ID,
        outcome: 'skipped',
        idleMinutes: 56,
        reason: 'error',
        detail: 'draft: the answer had no value',
      },
    ])
  })
})

describe('the log file', () => {
  const EARLIER = JSON.stringify({ at: 'earlier', session: ID, outcome: 'skipped' }) + '\n'

  test('a line is added to what is there', LONG, async ($, on) => {
    const { w, clock } = world(on)
    w.files.set(LOG, EARLIER)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    const lines = w.files.get(LOG)!.split('\n').filter(Boolean)
    expect(lines.map(line => JSON.parse(line).outcome)).toEqual(['skipped', 'compacted'])
    expect(lines[0] + '\n').toBe(EARLIER)
  })
})

describe('a session that another live process has open', () => {
  const OTHER = 5151
  const OTHER_START = '777000'
  const open = (w: World, over: Record<string, unknown> = {}) => {
    w.records.set(`${OTHER}.json`, record(OTHER, OTHER_START, over))
    w.procs.set(OTHER, OTHER_START)
  }
  const skipped = (lines: Record<string, unknown>[]) => lines.map(line => [line.outcome, line.reason])

  test('is not compacted; the stretch is skipped with open-elsewhere, before compact-hold is asked', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    open(w)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(w.calls.hold ?? 0).toBe(0)
    expect(skipped(lines())).toEqual([['skipped', 'open-elsewhere']])
  })

  test('is not compacted for the rest of the stretch once the other process has gone; the next stretch compacts', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    open(w)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    w.procs.delete(OTHER) // closed; its record is left behind
    await clock.advance(10 * MIN)
    expect(w.calls.compact ?? 0).toBe(0) // one decision per stretch
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().map(line => line.outcome)).toEqual(['skipped', 'compacted'])
  })

  // 2.1.334 refuses a read of /proc/self/stat, so our own pid comes from the engine's CLAUDE_PID, and the answers are 'no' and 'yes'.
  // A mod that read /proc/self/stat for it would turn both into open-unknown.
  test('on 2.1.334, which refuses a read of /proc/self/stat: open in this process only, it is compacted (no)', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(lines().map(line => line.outcome)).toEqual(['compacted'])
    expect(w.calls.hookEnv).toBe(1)
    expect(w.refused).toEqual([]) // nothing of ours under /proc was asked for
  })

  test('on 2.1.334, which refuses a read of /proc/self/stat: open in another process too, it is skipped (yes)', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    open(w)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(skipped(lines())).toEqual([['skipped', 'open-elsewhere']]) // the other process's /proc/<pid>/stat still reads
    expect(w.refused).toEqual([])
  })

  // The default world holds our own record, with our own pid, and that pid is running: only the skip of our own pid
  // keeps it from counting as another process (the same session id, a running pid, the start time it says).
  test('its own record is not another process', LONG, async ($, on) => {
    const { w, clock } = world(on)
    expect(w.procs.get(OWN_PID)).toBe(OWN_START)
    expect(w.records.has(`${OWN_PID}.json`)).toBe(true)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
  })

  test("a record whose pid isn't running is stale, and is not even read", LONG, async ($, on) => {
    const { w, clock } = world(on)
    w.records.set(`${OTHER}.json`, record(OTHER, OTHER_START)) // no such process
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(w.readPaths).toEqual([]) // our own record's pid is skipped by its name too
  })

  test('a pid that has been reused by another process is not the one that wrote the record', LONG, async ($, on) => {
    const { w, clock } = world(on)
    open(w)
    w.procs.set(OTHER, '999999') // running, but started at another time
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
  })

  test("another session's record, and a parked job's, don't count", LONG, async ($, on) => {
    const { w, clock } = world(on)
    w.records.set('6001.json', record(6001, '1', { sessionId: 'another-session' }))
    w.procs.set(6001, '1')
    w.records.set('6002.json', record(6002, '2', { parkedJobId: 'job-1' }))
    w.procs.set(6002, '2')
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
  })

  test("a parkedJobId that isn't a string is none, as the engine reads it", LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    open(w, { parkedJobId: 7 })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(skipped(lines())).toEqual([['skipped', 'open-elsewhere']])
  })

  test('the records are read under CLAUDE_CONFIG_DIR when it is set', LONG, async ($, on) => {
    const { w, clock } = world(on, {}, { HOME: '/home/someone', CLAUDE_CONFIG_DIR: '/cfg' })
    open(w)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    // Skipped because the other process holds it, not because the records could not be read (open-unknown skips too).
    const logged = (w.files.get(`/cfg/idle-compact/${ID}.jsonl`) ?? '').split('\n').filter(Boolean).map(line => JSON.parse(line))
    expect(logged.map(line => [line.outcome, line.reason])).toEqual([['skipped', 'open-elsewhere']])
  })

  // What the engine reads of the folder: only <pid>.json, with the pid from the name.
  test('the pid is the one in the file name, not the one a record says', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    open(w, { pid: 1 })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(skipped(lines())).toEqual([['skipped', 'open-elsewhere']])
  })

  const ignored: [string, (w: World) => void][] = [
    ['a stray file that is not <pid>.json', w => void w.records.set('notes.json', '{"sessi')],
    ['an editor or temp file next to a record', w => void w.records.set(`${OTHER}.json.tmp`, record(OTHER, OTHER_START))],
    [
      'a record with a leading zero in its name (the engine deletes it), though its pid is running and it names the session',
      w => void (w.records.set(`0${OTHER}.json`, record(OTHER, OTHER_START)), w.procs.set(OTHER, OTHER_START)),
    ],
    ['a torn record of a pid that is not running', w => void w.records.set(`${OTHER}.json`, '{"pid": 5151, "sessi')],
    ['an empty record of a pid that is not running', w => void w.records.set(`${OTHER}.json`, '')],
    ['a record that is JSON but not an object, of a running pid', w => void (w.records.set(`${OTHER}.json`, '42'), w.procs.set(OTHER, OTHER_START))],
    ['a record with a session id that is not a string', w => void (w.records.set(`${OTHER}.json`, record(OTHER, OTHER_START, { sessionId: 7 })), w.procs.set(OTHER, OTHER_START))],
  ]
  for (const [name, spoil] of ignored) {
    test(`${name}: ignored, as Claude Code ignores it`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      spoil(w)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(70 * MIN)
      expect(w.calls.compact).toBe(1)
      expect(lines().map(line => line.outcome)).toEqual(['compacted'])
      expect(w.readPaths.filter(path => path !== `${OWN_PID}.json`)).not.toContain(`${OTHER}.json.tmp`) // nothing outside <pid>.json is read
    })
  }

  test("a record of a pid that isn't running is never read, even torn", LONG, async ($, on) => {
    const { w, clock } = world(on)
    w.records.set(`${OTHER}.json`, '{"torn')
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(w.readPaths).toEqual([])
  })

  const unknown: [string, (w: World) => void][] = [
    ['there is no /proc to look in (macOS)', w => void ((w.noProc = true), w.records.set(`${OTHER}.json`, record(OTHER, OTHER_START)))],
    ['the sessions folder is missing', w => void (w.sessionsMissing = true)],
    ['the engine names no pid of ours (no CLAUDE_PID)', w => void (w.hookEnv = { CLAUDECODE: '1' })],
    ['a CLAUDE_PID that is not a whole number', w => void (w.hookEnv = { CLAUDE_PID: '4242 ' })],
    ['the call that names our pid is refused', w => void (w.hookEnv = 'throw')],
    [
      'a running pid has a torn record',
      w => {
        w.records.set(`${OTHER}.json`, '{"pid": 5151, "sessi')
        w.procs.set(OTHER, OTHER_START)
      },
    ],
    [
      'a running pid has an empty record',
      w => {
        w.records.set(`${OTHER}.json`, '')
        w.procs.set(OTHER, OTHER_START)
      },
    ],
    [
      'a running pid whose record file cannot be read',
      w => {
        w.records.set(`${OTHER}.json`, record(OTHER, OTHER_START))
        w.procs.set(OTHER, OTHER_START)
        w.unreadable.add(`${OTHER}.json`) // listed, but the read throws
      },
    ],
    [
      'a running process whose stat line has a form we do not know',
      w => {
        w.records.set(`${OTHER}.json`, record(OTHER, OTHER_START))
        w.procs.set(OTHER, '!')
      },
    ],
    [
      'a running process has no start time to compare',
      w => {
        w.records.set(`${OTHER}.json`, record(OTHER, undefined))
        w.procs.set(OTHER, OTHER_START)
      },
    ],
  ]
  for (const [name, spoil] of unknown) {
    test(`${name}: skipped as open-unknown, not taken for "not open"`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      spoil(w)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(70 * MIN)
      expect(w.calls.compact ?? 0).toBe(0)
      expect(w.calls.hold ?? 0).toBe(0)
      expect(skipped(lines())).toEqual([['skipped', 'open-unknown']])
    })
  }

  test('a live process with the session open outranks a record that could not be checked', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    w.records.set('7.json', '{"torn') // pid 7, running: unknown
    w.procs.set(7, '1')
    open(w)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(skipped(lines())).toEqual([['skipped', 'open-elsewhere']])
  })
})

describe('a session that went on in another process since this window last asked the model', () => {
  /** The session's note: when its main loop last sent a model request, whichever process sent it. */
  const noteOf = (id: string) => `${CONFIG}/idle-compact/${id}.request`
  const notedAt = (at: number, id = ID) => [noteOf(id), String(at)] as const
  type Clock = { settle(): Promise<void>; advance(ms: number): Promise<void> }
  const asks = async ($: Parameters<typeof start>[0], clock: Clock) => {
    await request($)
    await turnEnd($, clock)
  }
  /**
   * This window and another on one session, played by one worker: each writes the note with its own request, and after the other's `$.state` answers
   * this window's last request again, as its own process would.
   */
  const twoWindows = ($: Parameters<typeof start>[0], w: World, clock: Clock) => {
    let own: unknown
    return {
      mine: async () => {
        await asks($, clock)
        own = w.written.lastStep
      },
      theirs: async () => {
        await asks($, clock)
        w.stale.lastStep = own
      },
    }
  }
  const outcomes = (lines: Record<string, unknown>[]) => lines.map(line => [line.outcome, line.outcome === 'error' ? line.where : line.reason])

  test('is not compacted, nor kept warm: the stretch is skipped with older-copy', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await asks($, clock)
    await clock.advance(10 * MIN)
    w.files.set(...notedAt(T0 + 10 * MIN)) // another process sends a request
    await start($) // a reload of the mod in this window changes nothing
    await clock.advance(60 * MIN)
    expect([w.calls.compact ?? 0, w.calls.fork ?? 0]).toEqual([0, 0])
    expect(lines()).toEqual([{ at: new Date(T0 + 56 * MIN).toISOString(), session: ID, outcome: 'skipped', idleMinutes: 56, reason: 'older-copy', detail: null }])
  })

  test("another session's note is not this one's: compacted", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { files: new Map([notedAt(T0 + 10 * MIN, OTHER_SESSION)]) })
    await start($)
    await asks($, clock)
    await clock.advance(70 * MIN)
    expect(outcomes(lines())).toEqual([['compacted', undefined]])
    expect(w.calls.compact).toBe(1)
  })

  // Two windows can take turns: the other's later requests count, though this window has sent one of its own since the other began.
  test('two windows in turn: this one asks again after the other began, the other goes on and closes: older-copy', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    const { mine, theirs } = twoWindows($, w, clock)
    await mine()
    await clock.advance(5 * MIN)
    await theirs()
    await clock.advance(5 * MIN)
    await mine() // a background task hands back, say
    await clock.advance(5 * MIN)
    await theirs()
    await clock.advance(60 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(outcomes(lines())).toEqual([['skipped', 'older-copy']])
  })

  test("and where this window's request is the newest of the two, it is compacted", LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    const { mine, theirs } = twoWindows($, w, clock)
    await mine()
    await clock.advance(5 * MIN)
    await theirs()
    await clock.advance(5 * MIN)
    await mine()
    await clock.advance(60 * MIN)
    expect(outcomes(lines())).toEqual([['compacted', undefined]])
  })

  /** The turn's request number `index`, answered at once unless the world's `stepTakes` says otherwise. */
  const step = async ($: Parameters<typeof start>[0], clock: Clock, index: number, takes = 0) => {
    const stream = $.turn.step({ turnId: 't2', index, model: 'haiku', messageCount: 4 + index })
    const answered = (async () => {
      for await (const _ of stream) {
      }
      await stream.result
    })()
    await clock.advance(takes)
    await answered
  }

  // The clock moves between two reads and a reply takes time, as in Claude Code: the note must be written before the request, with the very
  // reading the window keeps, or every window would take itself for the older copy.
  test('a window is not its own older copy: a turn of several requests, with time passing', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { readTakes: 1, stepTakes: 30_000 })
    await start($)
    for (const index of [0, 1, 2]) {
      await step($, clock, index, 30_000)
      await clock.advance(MIN)
    }
    await $.turn.complete({ turnId: 't2', answer: 'done', reason: 'answer' } as never)
    await clock.advance(70 * MIN)
    expect(Number(w.files.get(noteOf(ID)))).toBe(w.written.lastStep)
    expect(outcomes(lines())).toEqual([['compacted', undefined]])
  })

  test("a later request of the other window's turn counts: its turn began before this window asked: older-copy", LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await step($, clock, 0) // the other window's turn begins
    await clock.advance(MIN)
    await asks($, clock)
    const own = w.written.lastStep
    await clock.advance(MIN)
    await step($, clock, 1) // and goes on, with a later request
    w.stale.lastStep = own
    await $.turn.complete({ turnId: 't2', answer: 'done', reason: 'answer' } as never)
    await clock.advance(70 * MIN)
    expect(outcomes(lines())).toEqual([['skipped', 'older-copy']])
  })

  test('one only resumed elsewhere, with nothing sent there, is compacted: no SessionStart writes a note', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await asks($, clock)
    await clock.advance(10 * MIN)
    for (const source of ['startup', 'resume', 'fork'] as const) await sessionStart($, { source })
    expect(w.files.get(noteOf(ID))).toBe(String(T0))
    await clock.advance(60 * MIN)
    expect(outcomes(lines())).toEqual([['compacted', undefined]])
  })

  test("a window writes the note at each of its requests, from the first: the time it keeps as its own", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    let at = T0
    for (const later of [0, 7 * MIN, 2 * MIN]) {
      await clock.advance(later)
      at += later
      await asks($, clock)
      expect([w.files.get(noteOf(ID)), w.written.lastStep]).toEqual([String(at), at])
    }
  })

  // After an in-process /resume the engine answers the old id for a moment (core.ts, sessionHeard).
  test('the note is of the conversation the last SessionStart named, while the engine still answers the old id', LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    await resumeSession($, w, OTHER_SESSION)
    await request($)
    expect([w.files.get(noteOf(OTHER_SESSION)), w.files.has(noteOf(ID))]).toEqual([String(T0), false])
  })

  for (const isInteractive of [true, false]) {
    test(`a subagent's request writes nothing (${isInteractive ? 'a window' : 'a -p run'})`, LONG, async ($, on) => {
      const { w } = world(on, { files: new Map([notedAt(T0 - MIN)]) })
      await start($, isInteractive)
      await request($, 'agent-1')
      expect([w.files.get(noteOf(ID)), w.written.lastStep]).toEqual([String(T0 - MIN), undefined])
    })
  }

  test('a -p run or an SDK host writes where the note is, and leaves none where it is not', LONG, async ($, on) => {
    const { w } = world(on)
    await start($, false)
    await sessionStart($, { source: 'resume' })
    await request($)
    expect([...w.files.keys()]).toEqual([])
    w.files.set(...notedAt(T0 - MIN)) // a window has used the session
    await request($)
    expect([...w.files]).toEqual([notedAt(T0)])
    expect(w.written.lastStep).toBeUndefined() // nothing is timed in a session nobody is at
  })

  // The stretch that waits for own work is decided again after the mod's own re-sends: they write no note, so it is this window's still.
  test("the mod's own re-sends and its compaction write no note: the window is not taken for the older copy", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await start($)
    await asks($, clock)
    await clock.advance(57 * MIN)
    w.agents = []
    await clock.advance(60 * MIN)
    expect([w.calls.fork, w.calls.compact]).toEqual([1, 1])
    expect([...w.files.keys()].filter(path => path.endsWith('.request'))).toEqual([noteOf(ID)])
    expect(w.files.get(noteOf(ID))).toBe(String(T0))
    expect(outcomes(lines())).toEqual([['skipped', 'own-work'], ['kept-alive', null], ['compacted', undefined]])
  })

  // The engine's words reach the mod in the test kit's place (fixtures/register-world.ts), the same at each try: one line.
  test("a note that can't be written costs one error line, and no request: each goes on and is timed", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { failWrite: text => /^\d+$/.test(text) })
    await start($)
    await asks($, clock)
    await asks($, clock)
    expect([w.files.has(noteOf(ID)), w.written.lastStep]).toEqual([false, T0])
    await clock.advance(60 * MIN)
    expect(outcomes(lines())).toEqual([['error', 'request'], ['compacted', undefined]])
  })

  for (const torn of ['', 'not a time', '{"at":1']) {
    test(`a note that says ${JSON.stringify(torn)} counts as nobody else: compacted`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await start($)
      await asks($, clock)
      w.files.set(noteOf(ID), torn)
      await clock.advance(60 * MIN)
      expect(outcomes(lines())).toEqual([['compacted', undefined]])
    })
  }

  test("a note that can't be read counts as nobody else: compacted, with one error line", LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await asks($, clock)
    w.files.set(...notedAt(T0 + 10 * MIN))
    w.unreadable.add(noteOf(ID))
    await clock.advance(60 * MIN)
    expect(outcomes(lines())).toEqual([['error', 'request'], ['compacted', undefined]])
  })

  // A stretch kept warm for own work is decided again at the next window, and there the question comes before the compaction as anywhere.
  test('an older copy whose own work still runs is kept warm, and is not compacted at the window after the work has ended', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await start($)
    await asks($, clock)
    w.files.set(...notedAt(T0 + 10 * MIN))
    await clock.advance(57 * MIN)
    w.agents = []
    await clock.advance(60 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(lines().map(line => [line.outcome, line.reason])).toEqual([['skipped', 'own-work'], ['kept-alive', null], ['skipped', 'older-copy'], ['keep-alive-stopped', 'older-copy']])
  })
})

describe('with neither CLAUDE_CONFIG_DIR nor HOME set', () => {
  // A path built with neither is relative (`undefined/.claude`): what the mod wrote there would lie in the folder of the session's project.
  test('the mod has no folder: it writes nothing, compacts and re-sends nothing and refuses an ask; requests go on and the start line comes', LONG, async ($, on) => {
    const { w, clock } = world(on, { draft: 'half a thought' }, {})
    await start($)
    const { additionalContext } = await sessionStart($, { source: 'startup' })
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    w.draft = ''
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(await call($)).toContain('Refused (hold-unknown)')
    expect([...w.files.keys()]).toEqual([])
    expect([w.calls.compact ?? 0, w.calls.fork ?? 0]).toEqual([0, 0])
    expect([additionalContext?.length, w.written.lastStep]).toEqual([1, T0 + 70 * MIN])
  })
})

describe('the heartbeat', () => {
  test('never arms in a session nobody is at (-p, the SDK)', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($, false)
    await request($)
    await turnEnd($, clock)
    await clock.advance(70 * MIN)
    expect(w.calls).toEqual({ exists: 1 }) // the request's look for the session's note (core.ts, noteRequest)
    expect(lines()).toEqual([])
  })

  test('a second session.start replaces the first heartbeat', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await start($)
    await request($)
    await turnEnd($, clock)
    const before = w.calls.stateGet ?? 0
    await clock.advance(10 * MIN)
    // Four reads of state at each of ten ticks (askTick reads the turn in flight, the fourth): one heartbeat.
    expect((w.calls.stateGet ?? 0) - before).toBe(40)
  })

  test("a tick's second part that throws is one `tick` error line per worker, and the idle part's decision still runs", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { getFails: 'turn' })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(58 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(decided(lines()).map(l => [l.outcome, l.where ?? l.reason])).toEqual([['error', 'tick'], ['compacted', undefined]])
  })

  test('no request since start: nothing to time, nothing read', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await clock.advance(120 * MIN)
    expect(w.calls.usage ?? 0).toBe(0)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(w.files.size).toBe(0)
  })
})

describe('the keep-alive', () => {
  // A stretch the decision skipped for a safe reason is kept warm: one fork per window, measured from the last cache read.
  const DRAFT = { draft: 'half a thought' } satisfies Partial<World>
  const HOUR = 60 * MIN
  // Generic, so the log's lines stay as JSON.parse gives them.
  const keepLines = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => KEEP_OUTCOMES.includes(line.outcome as string))
  const outcomes = (lines: Record<string, unknown>[]) => keepLines(lines).map(line => [line.outcome, line.n, line.reason])
  const otherProcess = (w: World) => {
    w.records.set('5151.json', record(5151, '777000'))
    w.procs.set(5151, '777000')
  }

  /** After a stop: hours more pass, with whatever stopped it put right, and nothing forks or logs again. */
  async function quietAfter(w: World, clock: { advance(ms: number): Promise<void> }, lines: () => Record<string, unknown>[]) {
    const [forks, logged] = [w.calls.fork ?? 0, lines().length]
    w.fork = 'warm'
    w.tokens = 250_000
    w.procs.delete(5151)
    w.sessionsMissing = false
    await clock.advance(10 * HOUR)
    expect(w.calls.fork ?? 0).toBe(forks)
    expect(lines().length).toBe(logged)
  }

  const starts: [string, Partial<World>, string][] = [
    ['a draft', DRAFT, 'draft'],
    ['a hold', { hold: { exitCode: 0, stdout: JSON.stringify({ session: ID, held: true }) } }, 'held'],
    ['a compaction Claude Code refused', { compactThrows: 1 }, 'refused'],
    ['a compaction a PreCompact hook vetoed', { compactSkip: 'blocked by a hook' }, 'blocked'],
    // `dialog` starts it too (decide.test.ts, KEEP_REASONS): the test kit strips a hook's own `refusal`, so no test here can give one.
  ]
  for (const [name, over, reason] of starts) {
    test(`${name} starts it, and its first fork comes in the decision's own tick`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, over)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect(w.calls.fork).toBe(1)
      expect(lines().map(line => [line.outcome, line.reason])).toEqual([['skipped', reason], ['kept-alive', null]])
      expect(lines()[1]).toEqual({
        at: new Date(T0 + 56 * MIN).toISOString(),
        session: ID,
        outcome: 'kept-alive',
        n: 1,
        idleMinutes: 56,
        contextTokens: 250_000,
        usage: WARM,
        durationMs: 0,
        reason: null,
      })
    })
  }

  const noStart: [string, Partial<World>, (w: World) => void][] = [
    ['the box gave no clear answer (prompt-unknown)', { fill: { isFilled: false } }, () => {}],
    ['open in another process (open-elsewhere)', {}, otherProcess],
    ['the records could not be read (open-unknown)', { sessionsMissing: true }, () => {}],
    ['compact-hold could not be asked (hold-unknown)', { hold: { exitCode: 1, stdout: '' } }, () => {}],
    ['a read that failed (error)', { draft: undefined }, () => {}],
    ['a small session (silent)', { tokens: 199_999 }, () => {}],
    ['switched off (silent)', { settings: { idleCompaction: false } }, () => {}],
    ['compacted', {}, () => {}],
  ]
  for (const [name, over, spoil] of noStart) {
    test(`no other end of the decision starts it: ${name}`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, over)
      spoil(w)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(10 * HOUR)
      expect(w.calls.fork ?? 0).toBe(0)
      expect(keepLines(lines())).toEqual([])
    })
  }

  test('no other end of the decision starts it: a missed window (no-tick-in-window)', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, DRAFT)
    await clock.set(T0 + 61 * MIN)
    w.stale.lastStep = T0
    await start($)
    await clock.advance(10 * HOUR)
    expect(w.calls.fork ?? 0).toBe(0)
    expect(lines().map(line => line.reason)).toEqual(['no-tick-in-window'])
  })

  test('one fork per window, each timed from the one before', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, DRAFT)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(1)
    await clock.advance(55 * MIN) // 111: 55 minutes after the first fork
    expect(w.calls.fork).toBe(1)
    await clock.advance(1 * MIN) // 112
    expect(w.calls.fork).toBe(2)
    await clock.advance(56 * MIN) // 168
    expect(w.calls.fork).toBe(3)
    expect(keepLines(lines()).map(line => [line.n, line.idleMinutes])).toEqual([[1, 56], [2, 112], [3, 168]])
  })

  test('the fork is sent with the fixed prompt and no effort', LONG, async ($, on) => {
    const { w, clock } = world(on, DRAFT)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.forks).toEqual([{ prompt: PAUSED }])
  })

  test('keep is written before the fork, with the fork counted and its start as the last read', LONG, async ($, on) => {
    const { w, clock } = world(on, DRAFT)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.order).toEqual([
      `decided ${T0}`,
      `keep ${JSON.stringify({ step: T0, last: T0, n: 0 })}`, // the decision starts it
      `keep ${JSON.stringify({ step: T0, last: T0 + 56 * MIN, n: 1 })}`,
      'fork',
    ])
  })

  test('a fork that hangs is not joined by another from the ticks that pass meanwhile', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { ...DRAFT, forkTakes: 3 * MIN })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN) // the fork starts, and is still running
    expect(keepLines(lines())).toEqual([])
    await clock.advance(3 * MIN) // the ticks at 57 and 58 skip their idle part while the fork runs; the one at 59 comes after it returns and finds the window used (the count, written before it is sent, still covers a reload's worker)
    expect(w.calls.fork).toBe(1)
    expect(keepLines(lines()).map(line => [line.n, line.durationMs])).toEqual([[1, 3 * MIN]])
    await clock.advance(52 * MIN) // 111: the next window is measured from the fork's start, not its end
    expect(w.calls.fork).toBe(1)
    await clock.advance(1 * MIN)
    expect(w.calls.fork).toBe(2)
  })

  test('a new request ends it: no fork and no line, and the next stretch decides afresh', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, DRAFT)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(1)
    w.draft = '' // the person sends what they typed
    await clock.advance(24 * MIN)
    await request($) // 80
    await turnEnd($, clock)
    await clock.advance(55 * MIN) // 135: past the old stretch's next window (112)
    expect(w.calls.fork).toBe(1)
    await clock.advance(1 * MIN) // 136: the new stretch's decision compacts
    expect(w.calls.compact).toBe(1)
    await clock.advance(10 * HOUR)
    expect(w.calls.fork).toBe(1)
    expect(lines().map(line => line.outcome)).toEqual(['skipped', 'kept-alive', 'compacted'])
  })

  test('a subagent request does not end it', LONG, async ($, on) => {
    const { w, clock } = world(on, DRAFT)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(80 * MIN)
    await request($, 'agent-1')
    await clock.advance(32 * MIN)
    expect(w.calls.fork).toBe(2)
  })

  test('stops at the cap, at the window after the last fork, and is quiet after', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, DRAFT)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * KEEP_CAP * MIN)
    expect(w.calls.fork).toBe(KEEP_CAP)
    expect(keepLines(lines()).some(line => line.outcome === 'keep-alive-stopped')).toBe(false)
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(KEEP_CAP)
    expect(keepLines(lines()).at(-1)).toEqual({
      at: new Date(T0 + 56 * (KEEP_CAP + 1) * MIN).toISOString(),
      session: ID,
      outcome: 'keep-alive-stopped',
      n: KEEP_CAP,
      reason: 'cap',
      detail: null,
    })
    await quietAfter(w, clock, lines)
  })

  const cold: [string, ModelForkResult][] = [
    ['read only the shared system prefix', { isAnswered: true, text: '.', usage: { input_tokens: 41, output_tokens: 3, cache_read_input_tokens: 26_000, cache_creation_input_tokens: 224_000 } }],
    // A cold fork that tried a tool: its first request wrote the context, its second read it. The usage is summed.
    ['wrote the context and then read it', { isAnswered: false, reason: 'empty-reply', usage: { input_tokens: 80, output_tokens: 60, cache_read_input_tokens: 276_000, cache_creation_input_tokens: 224_000 } }],
  ]
  for (const [name, result] of cold) {
    test(`a fork that ${name} is cold: it stops, and is quiet after`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { ...DRAFT, fork: result })
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect(outcomes(lines())).toEqual([
        ['kept-alive', 1, result.isAnswered ? null : 'empty-reply'],
        ['keep-alive-stopped', 1, 'cold'],
      ])
      expect(keepLines(lines())[0].usage).toEqual(result.isAnswered || result.reason !== 'nothing-to-fork' ? result.usage : null)
      expect(keepLines(lines())[1].detail).toBeNull()
      await quietAfter(w, clock, lines)
    })
  }

  test('a fork that read under half and wrote little is uncached, not cold: its own reason, no detail, and quiet after', LONG, async ($, on) => {
    // The cache is warm, but most of the context went uncached (a last message over half of it): every later fork would pay that.
    const UNCACHED: ModelUsage = { input_tokens: 150_000, output_tokens: 3, cache_read_input_tokens: 99_000, cache_creation_input_tokens: 276 }
    const { w, clock, lines } = world(on, { ...DRAFT, fork: { isAnswered: true, text: '.', usage: UNCACHED } })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(outcomes(lines())).toEqual([['kept-alive', 1, null], ['keep-alive-stopped', 1, 'uncached']])
    expect(keepLines(lines())[0].usage).toEqual(UNCACHED)
    expect(keepLines(lines())[1].detail).toBeNull()
    await quietAfter(w, clock, lines)
  })

  test('a reply with no text that read the cache counts as kept', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { ...DRAFT, fork: { isAnswered: false, reason: 'empty-reply', usage: WARM } })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(112 * MIN)
    expect(w.calls.fork).toBe(2)
    expect(outcomes(lines())).toEqual([['kept-alive', 1, 'empty-reply'], ['kept-alive', 2, 'empty-reply']])
  })

  const errors: [string, ModelForkResult | 'throw', string, unknown][] = [
    ['an API error', { isAnswered: false, reason: 'api-error', status: 529, error: 'overloaded', usage: WARM }, 'api-error', 'api-error 529 overloaded'],
    ['an API error with no response', { isAnswered: false, reason: 'api-error', status: null, error: 'unknown', usage: WARM }, 'api-error', 'api-error no response unknown'],
    // At a usage limit: the server refuses it at once, and nothing is read or written.
    ['the usage limit', { isAnswered: false, reason: 'api-error', status: 429, error: 'rate_limit', usage: { input_tokens: 0, output_tokens: 0, cache_read_input_tokens: 0, cache_creation_input_tokens: 0 } }, 'api-error', 'api-error 429 rate_limit'],
    ['an abort', { isAnswered: false, reason: 'aborted', usage: WARM }, 'aborted', 'aborted'],
    ['nothing to fork', { isAnswered: false, reason: 'nothing-to-fork' }, 'nothing-to-fork', 'nothing-to-fork'],
    // The test kit skips a hook that throws, so the text is the test kit's own; the live check has the engine's.
    ['a throw', 'throw', 'threw', expect.any(String)],
  ]
  for (const [name, result, reason, detail] of errors) {
    test(`${name} is an error: it stops, and is quiet after`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { ...DRAFT, fork: result })
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect(outcomes(lines())).toEqual([['kept-alive', 1, reason], ['keep-alive-stopped', 1, 'error']])
      expect(keepLines(lines())[1].detail).toEqual(detail)
      const usage = typeof result === 'object' && 'usage' in result ? result.usage : null
      expect(keepLines(lines())[0].usage).toEqual(usage)
      await quietAfter(w, clock, lines)
    })
  }

  const before: [string, (w: World) => void, string][] = [
    ['open in another process', otherProcess, 'open-elsewhere'],
    ['the records can no longer be read', w => void (w.sessionsMissing = true), 'open-unknown'],
  ]
  for (const [name, spoil, reason] of before) {
    test(`${name} before a fork: it stops with ${reason}, and is quiet after`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, DRAFT)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      spoil(w) // e.g. the session resumed in another terminal
      await clock.advance(56 * MIN)
      expect(w.calls.fork).toBe(1)
      expect(outcomes(lines())).toEqual([['kept-alive', 1, null], ['keep-alive-stopped', 1, reason]])
      await quietAfter(w, clock, lines)
    })

    test(`${name} before the first fork: no fork at all`, LONG, async ($, on) => {
      // A draft is judged before the records, so the decision skips on the draft and the keep-alive looks them up.
      const { w, clock, lines } = world(on, DRAFT)
      spoil(w)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect(w.calls.fork ?? 0).toBe(0)
      expect(lines().map(line => [line.outcome, line.reason])).toEqual([['skipped', 'draft'], ['keep-alive-stopped', reason]])
      expect(keepLines(lines())[0].n).toBe(0)
    })
  }

  // Only the compaction asks whether the session went on elsewhere: a re-send of an older copy costs a cache read and changes nothing.
  test('an older copy with a draft in the box keeps its re-sends', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { ...DRAFT })
    await start($)
    await request($)
    await turnEnd($, clock)
    w.files.set(`${CONFIG}/idle-compact/${ID}.request`, String(T0 + 10 * MIN)) // another process sends a request
    await clock.advance(113 * MIN)
    expect(outcomes(lines())).toEqual([['kept-alive', 1, null], ['kept-alive', 2, null]])
  })

  const gone: [string, number | undefined][] = [
    ['Claude Code compacted (no context figure)', undefined],
    ['the context is under the threshold', 150_000],
  ]
  for (const [name, tokens] of gone) {
    test(`${name}: a silent stop, and quiet after`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, DRAFT)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      w.tokens = tokens
      await clock.advance(56 * MIN)
      expect(w.calls.fork).toBe(1)
      expect(outcomes(lines())).toEqual([['kept-alive', 1, null]])
      expect(w.order.slice(-2)).toEqual(['keep null', `decided ${T0}`]) // the keep first, then the stretch marked (as it already was)
      await quietAfter(w, clock, lines)
    })
  }

  test('each fork reads the off switches, the context and the session records again; the first reuses what the decision read', LONG, async ($, on) => {
    const { w, clock } = world(on, { hold: { exitCode: 0, stdout: JSON.stringify({ session: ID, held: true }) } })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    // the decision's reads (the off switches, two keys), held, then the fork
    expect([w.calls.usage, w.calls.sessions, w.calls.fork, w.calls.settings]).toEqual([1, 1, 1, 2])
    await clock.advance(56 * MIN)
    expect([w.calls.usage, w.calls.sessions, w.calls.fork, w.calls.settings]).toEqual([2, 2, 2, 4])
    expect(w.calls.hold).toBe(1) // nothing the decision judged is judged again
  })

  test('a hot reload mid-keep-alive goes on from $.state', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, DRAFT)
    // A new worker 60 minutes in, after the first fork (at 56): the request, the decision and keep stand in $.state.
    await clock.set(T0 + 60 * MIN)
    w.stale = { lastStep: T0, decidedStep: T0, keep: { step: T0, last: T0 + 56 * MIN, n: 1 } }
    await start($)
    await clock.advance(51 * MIN) // 111
    expect(w.calls.fork ?? 0).toBe(0)
    await clock.advance(1 * MIN) // 112
    expect(w.calls.fork).toBe(1)
    expect(lines().map(line => [line.outcome, line.n, line.idleMinutes])).toEqual([['kept-alive', 2, 112]]) // no second decision
  })

  test('a reload that missed the window stops it with missed-window, and forks nothing', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, DRAFT)
    await clock.set(T0 + 56 * MIN + 60 * MIN) // the first fork was at 56; the process slept past 115
    w.stale = { lastStep: T0, decidedStep: T0, keep: { step: T0, last: T0 + 56 * MIN, n: 1 } }
    await start($)
    await clock.advance(1 * MIN)
    expect(w.calls.fork ?? 0).toBe(0)
    expect(outcomes(lines())).toEqual([['keep-alive-stopped', 1, 'missed-window']])
    await quietAfter(w, clock, lines)
  })

  test('a stopped keep-alive in $.state stays stopped through a reload', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, DRAFT)
    await clock.set(T0 + 60 * MIN)
    w.stale = { lastStep: T0, decidedStep: T0, keep: null }
    await start($)
    await clock.advance(10 * HOUR)
    expect(w.calls.fork ?? 0).toBe(0)
    expect(lines()).toEqual([])
  })

  // The switches are read before each fork, like the context: a person who turns idle compaction off hours into a kept
  // stretch doesn't get the forks that are left. The mod is silent while one is on, so the stop has no line.
  const switches: [string, (w: World) => void][] = [
    ['"idleCompaction": false', w => void (w.settings = { idleCompaction: false })],
    ['"autoCompactEnabled": false', w => void (w.settings = { autoCompactEnabled: false })],
    ['DISABLE_COMPACT=1', w => void (w.env.DISABLE_COMPACT = '1')],
    ['DISABLE_AUTO_COMPACT=on', w => void (w.env.DISABLE_AUTO_COMPACT = 'on')],
  ]
  for (const [name, turnOn] of switches) {
    test(`${name} turned on mid-stretch: the next window forks nothing and says nothing, and it stays stopped`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, DRAFT)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect(w.calls.fork).toBe(1)
      const logged = lines().length
      turnOn(w)
      await clock.advance(56 * MIN)
      expect(w.calls.fork).toBe(1)
      expect(lines().length).toBe(logged) // no line: not `keep-alive-stopped`, not a second `kept-alive`
      expect(w.order.slice(-2)).toEqual(['keep null', `decided ${T0}`]) // the keep first, then the stretch marked (as it already was)
      w.settings = {} // switched on again
      delete w.env.DISABLE_COMPACT
      delete w.env.DISABLE_AUTO_COMPACT
      await quietAfter(w, clock, lines)
    })
  }

  test('a switch turned on at the window of the cap, or after a missed one, stops it silently, not with the cap or missed-window line', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, DRAFT)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * KEEP_CAP * MIN)
    expect(w.calls.fork).toBe(KEEP_CAP)
    const logged = lines().length
    w.settings = { idleCompaction: false }
    await clock.advance(56 * MIN) // the window where `cap` would have been logged
    expect(lines().length).toBe(logged)
    expect(w.order.slice(-2)).toEqual(['keep null', `decided ${T0}`]) // the keep first, then the stretch marked (as it already was)
  })

  test('the clock is read again after each read: a tick that began inside the window does not fork once it has closed', LONG, async ($, on) => {
    // A new worker at 114:00, the last read at 56:00 (n=1). The tick of 115:00 is 59:00 after it, the window's last second,
    // and reading the context takes 30 s: by then the entry may have lapsed.
    const { w, clock, lines } = world(on, { ...DRAFT, usageTakes: 30_000 })
    await clock.set(T0 + 114 * MIN)
    w.stale = { lastStep: T0, decidedStep: T0, keep: { step: T0, last: T0 + 56 * MIN, n: 1 } }
    await start($)
    await clock.advance(2 * MIN)
    expect(w.calls.fork ?? 0).toBe(0)
    expect(outcomes(lines())).toEqual([['keep-alive-stopped', 1, 'missed-window']])
    await quietAfter(w, clock, lines)
  })

  test('a read before a fork that fails stops it, as an error with what failed', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, DRAFT)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    w.tokens = -1
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(1)
    expect(outcomes(lines())).toEqual([['kept-alive', 1, null], ['keep-alive-stopped', 1, 'error']])
    expect(keepLines(lines())[1].detail).toMatch(/^context: /)
    await quietAfter(w, clock, lines)
  })

  // keep goes before any line, so a log that can't be written never leaves a stopped stretch forking.
  test('a stop whose line cannot be written still stops', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { ...DRAFT, failWrite: text => text.includes('keep-alive-stopped') })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    otherProcess(w)
    await clock.advance(56 * MIN)
    expect(outcomes(lines())).toEqual([['kept-alive', 1, null]]) // the stop's line was lost
    await quietAfter(w, clock, lines)
  })

  test('a cold fork whose lines cannot be written still stops', LONG, async ($, on) => {
    const COLD: ModelUsage = { input_tokens: 41, output_tokens: 3, cache_read_input_tokens: 26_000, cache_creation_input_tokens: 224_000 }
    const { w, clock, lines } = world(on, { ...DRAFT, fork: { isAnswered: true, text: '.', usage: COLD }, failWrite: text => text.includes('kept-alive') })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(1)
    w.fork = { isAnswered: true, text: '.', usage: COLD } // still cold: quietAfter would warm it
    await clock.advance(10 * HOUR)
    expect(w.calls.fork).toBe(1)
    expect(keepLines(lines())).toEqual([])
  })

  test('every line carries all of its fields, null when empty', LONG, async ($, on) => {
    const { clock, lines } = world(on, { ...DRAFT, fork: { isAnswered: true, text: '.', usage: { ...WARM, cache_read_input_tokens: 0 } } })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    const [kept, stopped] = keepLines(lines())
    expect(Object.keys(kept).sort()).toEqual(['at', 'contextTokens', 'durationMs', 'idleMinutes', 'n', 'outcome', 'reason', 'session', 'usage'])
    expect(Object.keys(stopped).sort()).toEqual(['at', 'detail', 'n', 'outcome', 'reason', 'session'])
  })
})

// A threshold raised above 200K moves only where idle compaction starts (decide.ts, coldBelow): a stretch from 200K to under the
// threshold (the band) is skipped as `under-threshold` and kept warm to the cap, as under a hold; under 200K it goes cold, as
// at the default.
describe('a threshold raised above 200K: the band is kept warm', () => {
  const RAISED = { HOME: '/home/someone', CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS: '400000' }
  const HOUR = 60 * MIN
  const keepLines = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => KEEP_OUTCOMES.includes(line.outcome as string))

  test('a 300K stretch at 400000: skipped under-threshold at 56 minutes, a fork at each window to the cap, stopped there, never compacted', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 300_000 }, RAISED)
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(lines()).toEqual([
      { at: new Date(T0 + 56 * MIN).toISOString(), session: ID, outcome: 'skipped', idleMinutes: 56, reason: 'under-threshold', detail: null },
      { at: new Date(T0 + 56 * MIN).toISOString(), session: ID, outcome: 'kept-alive', n: 1, idleMinutes: 56, contextTokens: 300_000, usage: warmFor(300_000), durationMs: 0, reason: null },
    ])
    expect([w.calls.draft ?? 0, w.calls.fill ?? 0, w.calls.hold ?? 0]).toEqual([0, 0, 0]) // nothing is compacted, so none of the compaction's checks is read
    await clock.advance(56 * (KEEP_CAP - 1) * MIN)
    expect(w.calls.fork).toBe(KEEP_CAP)
    expect(keepLines(lines()).map(line => line.n)).toEqual(Array.from({ length: KEEP_CAP }, (_, i) => i + 1))
    await clock.advance(56 * MIN)
    expect(keepLines(lines()).at(-1)).toEqual({ at: new Date(T0 + 56 * (KEEP_CAP + 1) * MIN).toISOString(), session: ID, outcome: 'keep-alive-stopped', n: KEEP_CAP, reason: 'cap', detail: null })
    await clock.advance(10 * HOUR)
    expect([w.calls.fork, w.calls.compact ?? 0]).toEqual([KEEP_CAP, 0])
    expect(lines().filter(line => line.outcome === 'skipped')).toHaveLength(1) // one line per stretch
  })

  const edges: [number, string[]][] = [
    [199_999, []], // under 200K: cold and silent, as at the default
    [200_000, ['skipped under-threshold', 'kept-alive']],
    [399_999, ['skipped under-threshold', 'kept-alive']],
    [400_000, ['compacted']],
  ]
  for (const [tokens, want] of edges) {
    test(`at 400000, a stretch of ${tokens} tokens: ${want.length === 0 ? 'no line' : want.join(', ')}`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { tokens }, RAISED)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect(lines().map(line => (line.outcome === 'skipped' ? `skipped ${line.reason}` : line.outcome))).toEqual(want)
      expect(w.calls.compact ?? 0).toBe(tokens >= 400_000 ? 1 : 0)
    })
  }

  for (const [tokens, forks] of [[199_999, 1], [200_000, 2]] as const) {
    test(`a kept band stretch whose context is ${tokens} at its next window: ${forks === 1 ? 'a silent stop, under 200K' : 'it forks on'}`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { tokens: 300_000 }, RAISED)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      w.tokens = tokens
      await clock.advance(56 * MIN)
      expect(w.calls.fork).toBe(forks)
      expect(keepLines(lines()).map(line => line.outcome)).toEqual(Array.from({ length: forks }, () => 'kept-alive'))
      expect(w.written.keep).toEqual(forks === 1 ? null : { step: T0, last: T0 + 112 * MIN, n: 2 })
    })
  }
})

// A `skipped` line that can't be written (a full disk, say) costs only itself: skip writes it through record, which catches, so the decision acts
// on its skip as it would with the line written. record's own `error` line (`where` log) is lost too when the cause is the disk's or the id
// read's; the fake fails only writes that carry a `skipped` line, so here that one lands.
describe("a decision whose `skipped` line can't be written acts on its skip all the same", () => {
  const NO_SKIPPED = (text: string) => text.includes('"outcome":"skipped"') // every write that would add a `skipped` line fails: the file never holds one
  const RAISED = { HOME: '/home/someone', CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS: '400000' }
  const HOUR = 60 * MIN
  const keepLines = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => KEEP_OUTCOMES.includes(line.outcome as string))

  const keeps: [string, Partial<World>, Record<string, string>][] = [
    ['a draft', { draft: 'half a thought' }, { HOME: '/home/someone' }],
    ['a hold', { hold: { exitCode: 0, stdout: JSON.stringify({ session: ID, held: true }) } }, { HOME: '/home/someone' }],
    ['a compaction Claude Code refused', { compactThrows: 1 }, { HOME: '/home/someone' }],
    ['a compaction a PreCompact hook vetoed', { compactSkip: 'blocked by a hook' }, { HOME: '/home/someone' }],
    ['a context in the band under a raised threshold', { tokens: 300_000 }, RAISED],
    ["the session's own work", { agents: [agent('running')] }, { HOME: '/home/someone' }],
  ]
  for (const [name, over, env] of keeps) {
    test(`${name}: the keep-alive starts in the decision's tick and forks at the next window`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { ...over, failWrite: NO_SKIPPED }, env)
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect(w.calls.fork).toBe(1)
      expect(lines().map(line => [line.outcome, line.n ?? null, line.where ?? null])).toEqual([['error', null, 'log'], ['kept-alive', 1, null]]) // no `skipped` line
      await clock.advance(56 * MIN)
      expect(w.calls.fork).toBe(2)
      expect(w.calls.compact ?? 0).toBe(name.startsWith('a compaction') ? 1 : 0) // the compaction is not tried again
    })
  }

  test("own work whose `own-work` line can't be written is kept warm while it runs, and compacted at the window after it ends", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')], failWrite: NO_SKIPPED })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(2 * 56 * MIN)
    expect([w.calls.fork, w.calls.compact ?? 0]).toEqual([2, 0])
    w.agents = [agent('completed')] // listed completed, with no hand-back
    await clock.advance(56 * MIN)
    expect([w.calls.fork, w.calls.compact]).toEqual([2, 1])
    expect(lines().map(line => line.outcome)).toEqual(['error', 'kept-alive', 'kept-alive', 'compacted'])
    expect(lines().at(-1)).toMatchObject({ outcome: 'compacted', idleMinutes: 168 })
  })

  test("an own-work wait that its decision ends with hold-unknown still stops its keep-alive when that skipped line can't be written", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')], failWrite: NO_SKIPPED })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(1)
    w.agents = [agent('completed')]
    w.hold = { exitCode: 1, stdout: '' } // compact-hold exits 1 with no answer: hold-unknown, which starts no keep-alive
    await clock.advance(56 * MIN)
    expect(keepLines(lines()).map(line => [line.outcome, line.n, line.reason])).toEqual([['kept-alive', 1, null], ['keep-alive-stopped', 1, 'hold-unknown']])
    expect([w.written.keep, w.written.decidedStep]).toEqual([null, T0])
    await clock.advance(10 * HOUR)
    expect([w.calls.fork, w.calls.compact ?? 0]).toEqual([1, 0])
  })
})

// The idle part of a tick runs one at a time (register.ts, tick): a tick that starts while the one before is still in its reads or its act skips it,
// so no two ticks read the same keep (its count and its last read). Reads of the context this slow (a loaded host, a slow engine) made, before
// that: at 90 s two re-sends in a window, both counted as the same one; at 150 s a second tick's `missed-window`, which ended the keep-alive.
describe('one idle part at a time: a tick that starts while the one before still reads skips its idle part', () => {
  const HOUR = 60 * MIN
  const keepLines = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => KEEP_OUTCOMES.includes(line.outcome as string))

  for (const takes of [90_000, 150_000]) {
    test(`context reads of ${takes / 1000} s: one re-send per window, numbered 1 to the cap, then the cap's stop, and no missed-window from an overlap`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { draft: 'half a thought', usageTakes: takes })
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(15 * HOUR)
      expect(w.calls.fork).toBe(KEEP_CAP)
      expect(keepLines(lines()).map(line => [line.outcome, line.n, line.reason])).toEqual([
        ...Array.from({ length: KEEP_CAP }, (_, i) => ['kept-alive', i + 1, null]),
        ['keep-alive-stopped', KEEP_CAP, 'cap'],
      ])
      // A window apart: each re-send 56 to 59 minutes after the one before (the read's time inside the window). At 150 s each lands at 59.0, the window's
      // last minute (keepAlive stops only past it); reads of 130 to 180 s do the same, and those are the reads that showed an overlap's missed-window before the idle part ran one at a time.
      const at = keepLines(lines()).filter(line => line.outcome === 'kept-alive').map(line => line.idleMinutes as number)
      for (let i = 1; i < at.length; i++) expect((at[i] as number) - (at[i - 1] as number)).toBeGreaterThanOrEqual(56)
      for (let i = 1; i < at.length; i++) expect((at[i] as number) - (at[i - 1] as number)).toBeLessThanOrEqual(59)
      // One context read per window, by the one tick that runs in it: the decision's, then one before each later re-send (none at the cap's stop).
      expect(w.calls.usage).toBe(KEEP_CAP)
    })
  }

  // The flag is cleared however the idle part ends: one that throws (a compaction whose line can't be written) holds no later tick's.
  test('an idle part that throws leaves the next ticks theirs: a compaction whose line cannot be written, then the next stretch compacts too', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { failWrite: text => text.includes('"outcome":"compacted"') })
    await start($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().map(line => [line.outcome, line.where ?? null])).toEqual([['error', 'tick']]) // the compacted line was lost: it threw out of the idle part
    w.tokens = 250_000 // the next response's figure
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(2)
  })
})

// The wiring, against the engine's own dispatcher and a mocked clock. This file: own work: the main loop's turn, its own work kept warm, Claude Code's own idle compaction held off, the snapshot.
// The register tests are several files, one per subject, so that no one report outgrows the test kit's pipe; the world and the helpers they share are in
// fixtures/register-world.ts. Run: claude plugin test idle-compact
import { describe, expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { ModelUsage } from 'claude-code'
import { KEEP_CAP } from '../hooks/decide'
import {
  MIN,
  T0,
  ID,
  SUMMARY,
  KIT_WORDS,
  KEEP_OUTCOMES,
  LONG,
  decided,
  record,
  world,
  start,
  request,
  asks,
  call,
  turnEnd,
  snapshot,
  turnStart,
  shellTask,
  cronTask,
  stopHook,
  subagentStop,
  agent,
} from './fixtures/register-world'
import type { World } from './fixtures/register-world'

// Own work (the README's "Own work: warm while it runs"): what the main loop is doing, kept for the
// idle decision and Claude Code's own idle compaction to read.
const TURN = { plugin: 'idle-compact', key: 'turn' } as const

const BACKGROUND = { plugin: 'idle-compact', key: 'background' } as const

/** What the mod last wrote under a key of $.state (undefined: never written). */
const stateOf = (w: World, ref: { plugin: 'idle-compact'; key: 'turn' | 'background' }) => w.written[ref.key]

/** The main loop's Stop with these background_tasks entries as they are, and no crons. */
const stopWithTasks = ($: Engine, tasks: unknown[]) => $.classic.Stop({ stop_hook_active: false, background_tasks: tasks, session_crons: [] } as never)

/** One background_tasks entry as 2.1.326 labels it (`type` is the friendly label, `status` and `description` as the engine gives them). */
const taskOf = (type: string, extra: Record<string, unknown> = {}) => ({ id: `t-${type.replace(/\W/g, '-')}`, type, status: 'running', description: `a ${type}`, ...extra })

describe('the turn in flight and the last Stop\'s snapshot', () => {
  test("turn is set by the main loop's turn.start and cleared by its turn.complete", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    expect(stateOf(w, TURN)).toBeUndefined() // none since the start
    await turnStart($, 't7')
    expect(stateOf(w, TURN)).toEqual({ id: 't7' })
    await request($)
    expect(stateOf(w, TURN)).toEqual({ id: 't7' })
    await turnEnd($, clock)
    expect(stateOf(w, TURN)).toBeNull()
  })

  test("a subagent's turn leaves turn alone", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await turnStart($, 't7')
    await turnStart($, 's1', 'a1')
    expect(stateOf(w, TURN)).toEqual({ id: 't7' })
    await turnEnd($, clock, 'answer', 'a1')
    expect(stateOf(w, TURN)).toEqual({ id: 't7' })
    await turnEnd($, clock)
    await turnStart($, 's2', 'a1') // a background subagent's run after the main turn ended
    expect(stateOf(w, TURN)).toBeNull()
  })

  test('turn is cleared at a turn cut off by the limit, and at an Esc', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    for (const reason of ['error', 'aborted'] as const) {
      await turnStart($)
      await request($)
      await turnEnd($, clock, reason)
      expect(stateOf(w, TURN)).toBeNull()
    }
  })

  test('nothing is kept in a session nobody is at (-p, the SDK)', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($, false)
    await turnStart($)
    await stopHook($, 2, 1)
    await turnEnd($, clock)
    expect([stateOf(w, TURN), stateOf(w, BACKGROUND)]).toEqual([undefined, undefined])
  })

  test("the last Stop's background_tasks are kept until the next main-loop Stop, or a SubagentStop that carries background_tasks, writes them again: a turn's start leaves them", LONG, async ($, on) => {
    const { w, clock } = world(on, { stopContext: ['from a settings hook'] })
    await start($)
    await turnStart($)
    await request($)
    expect(await stopHook($, 2, 1)).toEqual({ additionalContext: ['from a settings hook'] }) // the person's own hooks' answer stays
    await turnEnd($, clock)
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
    await clock.advance(30 * MIN)
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
    await turnStart($, 't2') // a hand-back's turn: it may end with no Stop (an Esc), so the start must not forget what the Stop listed
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
    expect(stateOf(w, TURN)).toEqual({ id: 't2' }) // the start still sets the turn
    await stopHook($, 0)
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0))
    expect(w.calls.agents ?? 0).toBe(0) // nothing asked of the agents for it
  })

  test('a Stop whose input has no such arrays counts them as empty', LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    await $.classic.Stop({ stop_hook_active: false })
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0))
  })

  test("a Stop that carries an agent_id (a subagent's) changes nothing; a SubagentStop refreshes the snapshot", LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    await stopHook($, 1)
    await stopHook($, 3, 2, 'a1')
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1)) // the Stop with an agent_id
    await subagentStop($, [shellTask(0), shellTask(1)], [cronTask(0)])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
  })
})

describe("an idle session whose own work still runs is kept warm, at any size", () => {
  const keepLines = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => KEEP_OUTCOMES.includes(line.outcome as string))
  /** The line the decision writes for own work. */
  const OWN_WORK = (minutes = 56) => ({ at: new Date(T0 + minutes * MIN).toISOString(), session: ID, outcome: 'skipped', idleMinutes: minutes, reason: 'own-work', detail: null })

  test('an idle session at 150K with a running subagent is skipped as own-work at 56 minutes and kept warm', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 150_000, agents: [agent('completed', 'a0'), agent('running')] })
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(decided(lines())).toEqual([OWN_WORK()])
    expect(w.calls.compact ?? 0).toBe(0)
    expect(keepLines(lines()).map(line => [line.outcome, line.n, line.contextTokens])).toEqual([['kept-alive', 1, 150_000]])
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(2) // one per window, under the threshold
    expect(w.written.keep).toEqual({ step: T0, last: T0 + 112 * MIN, n: 2 })
  })

  for (const status of ['pending', 'waiting'] as const) {
    test(`a subagent that is ${status} is own work too`, LONG, async ($, on) => {
      const { clock, lines } = world(on, { tokens: 150_000, agents: [agent(status)] })
      await start($)
      await request($)
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect(decided(lines())).toEqual([OWN_WORK()])
    })
  }

  test("the same with a background shell in the last Stop's snapshot", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 150_000 })
    await start($)
    await turnStart($)
    await request($)
    await stopHook($, 1)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(decided(lines())).toEqual([OWN_WORK()])
    expect(w.calls.fork).toBe(1)
  })

  test('a scheduled job alone (session_crons) is not own work: the session waits for no one', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 150_000 })
    await start($)
    await turnStart($)
    await request($)
    await stopHook($, 0, 2)
    await turnEnd($, clock)
    await clock.advance(120 * MIN)
    expect([lines(), w.calls.fork ?? 0]).toEqual([[], 0]) // small: cold, silently, as any done session
  })

  test("a hand-back's turn ends the keep-alive, and its own stretch is decided afresh", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] }) // 250K: a done one compacts
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(1)
    await clock.advance(20 * MIN)
    w.agents = [agent('completed')] // it handed back: the notification starts a main turn
    await turnStart($, 't2')
    await request($)
    await stopHook($, 0)
    await turnEnd($, clock)
    await clock.advance(10 * MIN)
    expect([w.calls.fork, w.calls.compact ?? 0]).toEqual([1, 0]) // no fork since: the new request ended the old stretch
    await clock.advance(46 * MIN) // 56 minutes after the new request: decided afresh, and nothing of its own runs
    expect([w.calls.fork, w.calls.compact]).toEqual([1, 1])
    expect(lines().map(line => [line.outcome, line.reason ?? null])).toEqual([['skipped', 'own-work'], ['kept-alive', null], ['compacted', null]])
  })

  test('a done session at 250K compacts', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('completed'), agent('failed', 'a2'), agent('killed', 'a3'), agent('idle', 'a4')] })
    await start($)
    await turnStart($)
    await request($)
    await stopHook($, 0)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().map(line => line.outcome)).toEqual(['compacted'])
  })

  test('a done session at 150K goes cold silently', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 150_000 })
    await start($)
    await turnStart($)
    await request($)
    await stopHook($, 0)
    await turnEnd($, clock)
    await clock.advance(10 * 60 * MIN)
    expect([w.calls.compact ?? 0, w.calls.fork ?? 0, lines()]).toEqual([0, 0, []])
  })

  test('the agent list failing counts as no agent, with one error line per worker: the snapshot still speaks', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: 'throw' })
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    w.tokens = 250_000
    await turnStart($, 't2')
    await request($)
    await stopHook($, 1)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(lines().map(line => [line.outcome, line.where ?? line.reason])).toEqual([
      ['error', 'agent.list'],
      ['compacted', undefined],
      ['skipped', 'own-work'],
      ['kept-alive', null],
    ])
  })
})

describe("which background tasks are the session's own work", () => {
  // Claude Code's own internal tasks end with no main turn (`dream`, `auto-mode scan`): a done session would be held warm to the cap.
  const own: [string, Record<string, unknown>][] = [
    ['shell', { command: 'sleep 4000' }],
    ['monitor', { server: 'ci', tool: 'watch' }],
    ['workflow', { name: 'review' }],
  ]
  for (const [type, extra] of own) {
    test(`a ${type} counts`, LONG, async ($, on) => {
      const { w } = world(on)
      await start($)
      await stopWithTasks($, [taskOf(type, extra)])
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1))
    })
  }

  // The labels of the other task kinds, and one Claude Code may add: its own tasks, a `cloud session` and an
  // `MCP task` (work the session started, left out: the README's "Own work: warm while it runs"), and a label the mod does not know.
  const notOwn = ['dream', 'auto-mode scan', 'memory import', 'memory save', 'cloud session', 'teammate', 'MCP task', 'something new']
  for (const type of notOwn) {
    test(`a ${type} entry does not count`, LONG, async ($, on) => {
      const { w } = world(on)
      await start($)
      await stopWithTasks($, [taskOf(type)])
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0))
    })
  }

  // A `subagent` entry is not counted from the snapshot: the live agent list has the session's subagents (ownWorkOf),
  // and the snapshot, written at a Stop, lags behind a subagent killed after it.
  test("a subagent entry is not counted from the snapshot", LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    await stopWithTasks($, [taskOf('subagent', { agent_type: 'general-purpose' })])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0))
  })

  // A `monitor` is the session's own only when it is an MCP monitor, which carries string `server` and `tool` (the payload's
  // fields for 'monitor' and 'MCP task' entries), or, since 2.1.333, the Monitor tool's own command monitor,
  // which carries a string `command` (2.1.326 labelled it `shell`). Claude Code's own artifact watchers, which the Stop
  // payload lists as `monitor` with a description and none of the three fields, don't count, whatever they say: text that a model can write decides nothing.
  test('a monitor with an MCP server and tool counts, whatever its description says; one without does not', LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    await stopWithTasks($, [taskOf('monitor', { description: 'watch ci', server: 'ci', tool: 'watch' })])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1))
    // An empty string is a string: the fields are checked for their type, not for what they say (text that anything outside the mod can write never decides on its own).
    await stopWithTasks($, [taskOf('monitor', { server: '', tool: '' })])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1))
    // A description that reads like the artifact watcher's does not decide either way: an MCP monitor with one is still the session's.
    await stopWithTasks($, [taskOf('monitor', { description: 'watches an artifact at https://example.invalid/x', server: 'ci', tool: 'watch' })])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1))
    await stopWithTasks($, [
      taskOf('monitor', { description: 'ws://localhost:9000/events' }),
      taskOf('monitor', { description: 'watches an artifact at https://example.invalid/x' }),
      taskOf('monitor', { description: 'watch ci' }),
      taskOf('monitor', { description: undefined }),
      taskOf('monitor', { server: 'ci' }), // one of the two is not enough
      taskOf('monitor', { tool: 'watch' }),
      taskOf('monitor', { server: 5, tool: 'watch' }), // a string each
      taskOf('monitor', { server: 'ci', tool: null }),
    ])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0))
  })

  test("the Monitor tool's own monitor (type `monitor`, a string `command`, no server or tool: the 2.1.333 payload) counts, and a `command` that is not a string does not", LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    await stopWithTasks($, [taskOf('monitor', { description: 'watch the build log', command: 'tail -f /tmp/build.log' })])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1))
    // The description does not decide either way, as with an MCP monitor: a command monitor with such a description is the session's.
    await stopWithTasks($, [taskOf('monitor', { description: 'watches an artifact at https://example.invalid/x', command: 'sleep 4000' })])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1))
    await stopWithTasks($, [taskOf('monitor', { command: 5 }), taskOf('monitor', { command: null }), taskOf('monitor', { command: ['tail'] })])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0))
  })

  test('a shell counts whatever its description says: only a `monitor` is looked at for its fields', LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    await stopWithTasks($, [
      taskOf('shell', { description: 'watches an artifact at https://example.invalid/x', command: 'sleep 4000' }),
      taskOf('shell', { description: 'watches an artifact at https://example.invalid/x' }), // no server or tool: still a shell
    ])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
  })

  test("a session whose only task is Claude Code's own artifact watcher (a monitor with no command, server or tool) is done: its compaction at 54 is not held, and the mod neither waits nor forks at 56", LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await turnStart($)
    await request($)
    await stopWithTasks($, [taskOf('monitor', { description: 'watches an artifact at https://example.invalid/x' })])
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
    expect((await $.session.compact({ trigger: 'auto', messages: SUMMARY })).messages).toEqual(SUMMARY)
    expect(lines().filter(line => line.outcome === 'held-off')).toEqual([])
    await clock.advance(2 * MIN)
    expect([w.calls.fork ?? 0, lines().filter(line => line.reason === 'own-work')]).toEqual([0, []])
  })

  test('an entry that is not a record, or has no `type` or a type that is not a string, does not count', LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    await stopWithTasks($, [null, 'shell', 5, {}, { id: 'x' }, { type: 5 }, { type: ['shell'] }, []])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0))
  })

  test('among others, only the own work is counted', LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    await stopWithTasks($, [taskOf('dream'), taskOf('shell'), taskOf('teammate'), taskOf('monitor', { server: 'ci', tool: 'watch' }), taskOf('auto-mode scan'), taskOf('monitor'), taskOf('subagent')])
    expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
  })

  for (const type of ['dream', 'teammate']) {
    test(`a session whose only task is a ${type} is done: compacted at 56 minutes as any done session, not kept warm`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on) // 250K
      await start($)
      await turnStart($)
      await request($)
      await stopWithTasks($, [taskOf(type)])
      await turnEnd($, clock)
      await clock.advance(56 * MIN)
      expect([w.calls.compact, w.calls.fork ?? 0]).toEqual([1, 0])
      expect(lines().map(line => line.outcome)).toEqual(['compacted'])
    })
  }

  test("a done session at 150K whose only task is Claude Code's own goes cold silently, as any done session", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 150_000 })
    await start($)
    await turnStart($)
    await request($)
    await stopWithTasks($, [taskOf('dream'), taskOf('teammate')])
    await turnEnd($, clock)
    await clock.advance(10 * 60 * MIN)
    expect([w.calls.compact ?? 0, w.calls.fork ?? 0, lines()]).toEqual([0, 0, []])
  })
})

describe('an own-work keep-alive of a small context (no floor; the half-read test alone decides)', () => {
  const keepLines = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => KEEP_OUTCOMES.includes(line.outcome as string))

  test('at 40K it forks once per window and stays kept: the fork reads the whole context, as the fake does at any size', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 40_000, agents: [agent('running')] })
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(3 * 56 * MIN)
    expect(w.calls.fork).toBe(3)
    expect(keepLines(lines()).map(line => [line.outcome, line.n, line.contextTokens, line.reason])).toEqual([
      ['kept-alive', 1, 40_000, null],
      ['kept-alive', 2, 40_000, null],
      ['kept-alive', 3, 40_000, null],
    ])
    expect((keepLines(lines())[0].usage as ModelUsage).cache_read_input_tokens).toBe(40_000)
    expect(w.written.keep).toEqual({ step: T0, last: T0 + 168 * MIN, n: 3 })
  })

  test('a cold first fork of a small context (it read the shared prefix, 27K of 40K, and wrote the rest) is judged kept, and the next is a true hit: one re-write, no runaway', LONG, async ($, on) => {
    const COLD: ModelUsage = { input_tokens: 41, output_tokens: 3, cache_read_input_tokens: 27_000, cache_creation_input_tokens: 12_959 }
    const { w, clock, lines } = world(on, { tokens: 40_000, agents: [agent('running')], fork: { isAnswered: true, text: '.', usage: COLD } })
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(keepLines(lines()).map(line => [line.outcome, line.n, line.reason])).toEqual([['kept-alive', 1, null]])
    w.fork = 'warm' // what it wrote made the cache warm again
    await clock.advance(56 * MIN)
    expect(keepLines(lines()).map(line => [line.outcome, line.n])).toEqual([['kept-alive', 1], ['kept-alive', 2]])
    expect((keepLines(lines())[1].usage as ModelUsage).cache_creation_input_tokens).toBe(160)
  })
})

// Own work makes the decision WAIT. The stretch stays undecided, its window measured from the last fork, and the decision asks
// again at each window: the cap and the hold both come from it.
describe('an own-work wait leaves the stretch undecided, and the decision asks again at each window', () => {
  const keepLines = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => KEEP_OUTCOMES.includes(line.outcome as string))
  const HOUR = 60 * MIN
  const marks = (w: World) => w.order.filter(entry => entry.startsWith('decided'))
  /** The session's subagent runs; the decision at 56 minutes waits for it, and the first fork goes out. */
  async function waiting($: Engine, clock: { advance(ms: number): Promise<void>; settle(): Promise<void> }) {
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
  }

  test('through the wait nothing marks the stretch decided, the skip is logged once, and each window forks with its count', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await waiting($, clock)
    await clock.advance(2 * 56 * MIN)
    expect(marks(w)).toEqual([])
    expect(w.written.decidedStep).toBeUndefined()
    expect(lines().map(line => [line.outcome, line.reason ?? null, line.n ?? null, line.idleMinutes])).toEqual([
      ['skipped', 'own-work', null, 56],
      ['kept-alive', null, 1, 56],
      ['kept-alive', null, 2, 112],
      ['kept-alive', null, 3, 168],
    ])
    expect(w.written.keep).toEqual({ step: T0, last: T0 + 168 * MIN, n: 3 })
    expect(w.calls.compact ?? 0).toBe(0)
  })

  test('own work is asked at each window: the agent list once per window, not at the ticks between', LONG, async ($, on) => {
    const { w, clock } = world(on, { agents: [agent('running')] })
    await waiting($, clock)
    const asked = w.calls.agents
    await clock.advance(55 * MIN)
    expect(w.calls.agents).toBe(asked)
    await clock.advance(1 * MIN)
    expect(w.calls.agents).toBe((asked as number) + 1)
  })

  test('a subagent gone with no hand-back ends the wait at the next window: at 250K it is compacted there, once', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await waiting($, clock)
    await clock.advance(20 * MIN)
    w.agents = [agent('killed')] // gone: no notification, no main turn
    await clock.advance(36 * MIN)
    expect([w.calls.fork, w.calls.compact]).toEqual([1, 1])
    expect(lines().map(line => [line.outcome, line.reason ?? null])).toEqual([['skipped', 'own-work'], ['kept-alive', null], ['compacted', null]])
    expect(lines().at(-1)).toMatchObject({ outcome: 'compacted', idleMinutes: 112 }) // from the stretch's request
    expect(w.order.slice(-3)).toEqual([`decided ${T0}`, 'keep null', 'compact']) // marked, the keep-alive ended, then the call
    w.tokens = 250_000
    await clock.advance(10 * HOUR)
    expect([w.calls.fork, w.calls.compact]).toEqual([1, 1])
  })

  test('at 150K it goes cold there, silently, as a done session under the threshold does', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 150_000, agents: [agent('running')] })
    await waiting($, clock)
    const logged = lines().length
    w.agents = []
    await clock.advance(56 * MIN)
    expect([w.calls.fork, w.calls.compact ?? 0, lines().length]).toEqual([1, 0, logged])
    expect([w.written.keep, w.written.decidedStep]).toEqual([null, T0])
    await clock.advance(10 * HOUR)
    expect([w.calls.fork, lines().length]).toEqual([1, logged])
  })

  test('gone, with a draft at the next window: the decision is logged, and the keep-alive goes on with its count', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await waiting($, clock)
    w.agents = []
    w.draft = 'half a thought'
    await clock.advance(56 * MIN)
    expect(lines().slice(2).map(line => [line.outcome, line.reason ?? null, line.n ?? null])).toEqual([
      ['skipped', 'draft', null],
      ['kept-alive', null, 2], // in the decision's own tick, as for any keep-alive
    ])
    expect(w.written.keep).toEqual({ step: T0, last: T0 + 112 * MIN, n: 2 })
    await clock.advance(56 * KEEP_CAP * MIN)
    expect(w.calls.fork).toBe(KEEP_CAP) // the cap counts every fork of the stretch, the wait's too
    expect(keepLines(lines()).at(-1)).toMatchObject({ outcome: 'keep-alive-stopped', n: KEEP_CAP, reason: 'cap' })
  })

  test('gone, with another process holding the session: the decision says why, and the keep-alive ends with the same reason', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await waiting($, clock)
    w.agents = []
    w.records.set('5151.json', record(5151, '777000'))
    w.procs.set(5151, '777000')
    await clock.advance(56 * MIN)
    expect(lines().slice(2)).toEqual([
      { at: new Date(T0 + 112 * MIN).toISOString(), session: ID, outcome: 'skipped', idleMinutes: 112, reason: 'open-elsewhere', detail: null },
      { at: new Date(T0 + 112 * MIN).toISOString(), session: ID, outcome: 'keep-alive-stopped', n: 1, reason: 'open-elsewhere', detail: null },
    ])
    expect([w.written.keep, w.written.decidedStep, w.calls.fork]).toEqual([null, T0, 1])
  })

  test('a window no tick ran in (the process slept): skipped no-tick-in-window, and the keep-alive ends with it', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    const last = T0 + 56 * MIN
    await clock.set(last + 61 * MIN)
    w.stale = { lastStep: T0, keep: { step: T0, last, n: 1 } } // the wait as a reload finds it: no decidedStep
    await start($)
    await clock.advance(1 * MIN)
    expect(lines()).toEqual([
      { at: new Date(last + 62 * MIN).toISOString(), session: ID, outcome: 'skipped', idleMinutes: 118, reason: 'no-tick-in-window', detail: null },
      { at: new Date(last + 62 * MIN).toISOString(), session: ID, outcome: 'keep-alive-stopped', n: 1, reason: 'no-tick-in-window', detail: null },
    ])
    expect([w.calls.fork ?? 0, w.calls.compact ?? 0, w.calls.agents ?? 0]).toEqual([0, 0, 0]) // the cache may have lapsed: nothing sent, own work not asked
  })

  test('a fork that finds the cache cold ends the wait and marks the stretch decided: nothing more in it, whatever still runs', LONG, async ($, on) => {
    const COLD: ModelUsage = { input_tokens: 41, output_tokens: 3, cache_read_input_tokens: 27_000, cache_creation_input_tokens: 223_000 }
    const { w, clock, lines } = world(on, { agents: [agent('running')], fork: { isAnswered: true, text: '.', usage: COLD } })
    await waiting($, clock)
    expect(w.order.slice(-3)).toEqual(['fork', 'keep null', `decided ${T0}`])
    expect(keepLines(lines()).map(line => [line.outcome, line.n, line.reason])).toEqual([['kept-alive', 1, null], ['keep-alive-stopped', 1, 'cold']])
    await clock.advance(10 * HOUR)
    expect([w.calls.fork, w.calls.compact ?? 0, lines().length]).toEqual([1, 0, 3])
  })

  test('a keep-alive stop at the wait (another process, looked up before the fork) marks the stretch decided too', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    w.records.set('5151.json', record(5151, '777000'))
    w.procs.set(5151, '777000')
    await waiting($, clock)
    expect(lines().map(line => [line.outcome, line.reason])).toEqual([['skipped', 'own-work'], ['keep-alive-stopped', 'open-elsewhere']])
    expect([w.written.keep, w.written.decidedStep, w.calls.fork ?? 0]).toEqual([null, T0, 0])
  })

  test('at most one $.session.compact() per stretch: one refused at a later window is not tried again, and the session is kept warm with its count', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await waiting($, clock)
    w.agents = []
    w.compactThrows = 99
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().slice(2).map(line => [line.outcome, line.reason ?? null, line.n ?? null])).toEqual([['skipped', 'refused', null], ['kept-alive', null, 2]])
    await clock.advance(56 * KEEP_CAP * MIN)
    expect([w.calls.compact, w.calls.fork]).toEqual([1, KEEP_CAP]) // the cap counts every fork of the stretch
    expect(lines().at(-1)).toMatchObject({ outcome: 'keep-alive-stopped', n: KEEP_CAP, reason: 'cap' })
  })
})

describe('an own-work wait at its cap is decided as any stretch', () => {
  const keepLines = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => KEEP_OUTCOMES.includes(line.outcome as string))
  const HOUR = 60 * MIN
  /** A session whose own work never ends: its 13th fork is out, and the window after it is the next tick. */
  async function atTheCap($: Engine, clock: { advance(ms: number): Promise<void>; settle(): Promise<void> }, w: World) {
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * KEEP_CAP * MIN)
    expect(w.calls.fork).toBe(KEEP_CAP)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(w.order.filter(entry => entry.startsWith('decided'))).toEqual([]) // undecided through the wait
  }
  /** The window after the 13th fork: 784 minutes after the request. */
  const CAP_AT = new Date(T0 + 56 * (KEEP_CAP + 1) * MIN).toISOString()

  test('at 250K it is compacted at the window after the 13th fork, whatever still runs: own work is not asked there, and nothing forks or compacts after', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await atTheCap($, clock, w)
    const asked = w.calls.agents
    await clock.advance(56 * MIN)
    expect([w.calls.fork, w.calls.compact, w.calls.agents]).toEqual([KEEP_CAP, 1, asked])
    expect(lines().at(-1)).toEqual({
      at: CAP_AT,
      session: ID,
      outcome: 'compacted',
      idleMinutes: 56 * (KEEP_CAP + 1), // from the stretch's request
      contextTokens: 250_000,
      minTokens: 200_000,
      tokensBefore: 250_000,
      tokensAfter: 21_000,
      durationMs: 0,
      usage: expect.anything(),
    })
    expect(keepLines(lines()).filter(line => line.outcome === 'keep-alive-stopped')).toEqual([]) // no stop line: the compaction is its end
    expect(w.order.slice(-3)).toEqual([`decided ${T0}`, 'keep null', 'compact']) // decided by the cap's decision, before the call
    expect(w.notices.at(-1)).toBe('compacted after 784 min idle, 250K → 21K')
    const logged = lines().length
    w.tokens = 250_000
    await clock.advance(10 * HOUR)
    expect([w.calls.fork, w.calls.compact, lines().length]).toEqual([KEEP_CAP, 1, logged])
  })

  // The threshold's edge, at the cap itself (decide.test.ts pins it for the decision).
  test('at exactly 200,000 tokens it is compacted', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 200_000, agents: [agent('running')] })
    await atTheCap($, clock, w)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().at(-1)).toMatchObject({ at: CAP_AT, outcome: 'compacted', contextTokens: 200_000, minTokens: 200_000 })
  })

  const cold: [string, number | undefined][] = [
    ['at 199,999 tokens', 199_999],
    ['with no context figure', undefined],
  ]
  for (const [name, tokens] of cold) {
    test(`${name} it goes cold there, silently, as the decision is for a small session; the stretch is decided`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { tokens: 199_999, agents: [agent('running')] })
      await atTheCap($, clock, w)
      w.tokens = tokens
      const logged = lines().length
      await clock.advance(56 * MIN)
      expect([w.calls.compact ?? 0, w.calls.fork, lines().length]).toEqual([0, KEEP_CAP, logged])
      expect([w.written.keep, w.written.decidedStep]).toEqual([null, T0])
    })
  }

  // In the band under a raised threshold (decide.ts, coldBelow) the cap's decision is `under-threshold`, a keep reason, and the
  // keep-alive, at the cap, stops: cold and uncompacted, where at the default threshold the same session is compacted.
  test('at 300K under a threshold of 400000: skipped under-threshold, the keep-alive stops at its cap, nothing is compacted', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 300_000, agents: [agent('running')] }, { HOME: '/home/someone', CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS: '400000' })
    await atTheCap($, clock, w)
    await clock.advance(56 * MIN)
    expect(lines().slice(-2)).toEqual([
      { at: CAP_AT, session: ID, outcome: 'skipped', idleMinutes: 56 * (KEEP_CAP + 1), reason: 'under-threshold', detail: null },
      { at: CAP_AT, session: ID, outcome: 'keep-alive-stopped', n: KEEP_CAP, reason: 'cap', detail: null },
    ])
    expect([w.calls.compact ?? 0, w.calls.fork, w.written.keep, w.written.decidedStep]).toEqual([0, KEEP_CAP, null, T0])
  })

  // A skip that starts a keep-alive (KEEP_REASONS) goes on with the stretch's count, which is the cap: it stops there.
  const kept: [string, (w: World) => void, string][] = [
    ['a draft', w => void (w.draft = 'half a thought'), 'draft'],
    ['a hold', w => void (w.hold = { exitCode: 0, stdout: JSON.stringify({ session: ID, held: true }) }), 'held'],
  ]
  for (const [name, set, why] of kept) {
    test(`${name}: the decision says so, and the keep-alive, at its cap, stops`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { agents: [agent('running')] })
      await atTheCap($, clock, w)
      set(w)
      await clock.advance(56 * MIN)
      expect(w.calls.compact ?? 0).toBe(0)
      expect(lines().slice(-2)).toEqual([
        { at: CAP_AT, session: ID, outcome: 'skipped', idleMinutes: 56 * (KEEP_CAP + 1), reason: why, detail: null },
        { at: CAP_AT, session: ID, outcome: 'keep-alive-stopped', n: KEEP_CAP, reason: 'cap', detail: null },
      ])
      expect(w.written.keep).toBeNull()
      const [forks, logged] = [w.calls.fork, lines().length]
      await clock.advance(10 * HOUR)
      expect([w.calls.fork, w.calls.compact ?? 0, lines().length]).toEqual([forks, 0, logged])
    })
  }

  // Any other skip ends the keep-alive: the decision's line, and the keep-alive's end with the same reason.
  const ends: [string, (w: World) => void, string][] = [
    // (an open dialog is `dialog`, a keep reason: the test kit strips a hook's own `refusal`, so no test here can give one)
    ['the prompt box giving no clear answer', w => void (w.fill = { isFilled: false }), 'prompt-unknown'],
    ['a hold that could not be asked', w => void (w.hold = { exitCode: 1, stdout: '' }), 'hold-unknown'],
    ['another process with the session', w => { w.records.set('5151.json', record(5151, '777000')); w.procs.set(5151, '777000') }, 'open-elsewhere'],
  ]
  for (const [name, set, why] of ends) {
    test(`${name}: the decision says so, and the keep-alive ends with the same reason; nothing is compacted`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { agents: [agent('running')] })
      await atTheCap($, clock, w)
      set(w)
      await clock.advance(56 * MIN)
      expect(w.calls.compact ?? 0).toBe(0)
      expect(lines().slice(-2)).toEqual([
        { at: CAP_AT, session: ID, outcome: 'skipped', idleMinutes: 56 * (KEEP_CAP + 1), reason: why, detail: null },
        { at: CAP_AT, session: ID, outcome: 'keep-alive-stopped', n: KEEP_CAP, reason: why, detail: null },
      ])
      expect(w.written.keep).toBeNull()
      const [forks, logged] = [w.calls.fork, lines().length]
      w.tokens = 250_000
      await clock.advance(10 * HOUR)
      expect([w.calls.fork, w.calls.compact ?? 0, lines().length]).toEqual([forks, 0, logged])
    })
  }

  test("a reload that missed the window after the last fork: skipped no-tick-in-window, the keep-alive ends with it, and nothing is compacted: the cache may have lapsed", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    const last = T0 + 56 * KEEP_CAP * MIN
    await clock.set(last + 60 * MIN) // the process slept past the window (56 to 59 minutes after the last fork)
    w.stale = { lastStep: T0, keep: { step: T0, last, n: KEEP_CAP } }
    await start($)
    await clock.advance(1 * MIN)
    expect(w.calls.compact ?? 0).toBe(0)
    expect(lines().map(line => [line.outcome, line.reason, line.n ?? null])).toEqual([
      ['skipped', 'no-tick-in-window', null],
      ['keep-alive-stopped', 'no-tick-in-window', KEEP_CAP],
    ])
  })

  test('an off switch turned on since: silent, and the stretch is decided', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await atTheCap($, clock, w)
    const logged = lines().length
    w.settings = { idleCompaction: false }
    await clock.advance(56 * MIN)
    expect([w.calls.compact ?? 0, lines().length]).toEqual([0, logged])
    expect([w.written.keep, w.written.decidedStep]).toEqual([null, T0])
  })

  test('a compaction Claude Code refuses is logged once and not retried; the keep-alive, at its cap, stops', LONG, async ($, on) => { // 11 hours of mocked clock
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await atTheCap($, clock, w)
    w.compactThrows = 99
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(1)
    expect(lines().slice(-2)).toEqual([
      { at: CAP_AT, session: ID, outcome: 'skipped', idleMinutes: 56 * (KEEP_CAP + 1), reason: 'refused', detail: KIT_WORDS },
      { at: CAP_AT, session: ID, outcome: 'keep-alive-stopped', n: KEEP_CAP, reason: 'cap', detail: null },
    ])
    await clock.advance(10 * HOUR)
    expect([w.calls.compact, w.calls.fork]).toEqual([1, KEEP_CAP])
  })

  test('one not kept for own work stops at the cap, with no detail', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { draft: 'half a thought' })
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * (KEEP_CAP + 1) * MIN)
    expect([w.calls.fork, w.calls.compact ?? 0]).toEqual([KEEP_CAP, 0])
    expect(lines().at(-1)).toEqual({ at: CAP_AT, session: ID, outcome: 'keep-alive-stopped', n: KEEP_CAP, reason: 'cap', detail: null })
  })
})

describe("Claude Code's own idle compaction is held off while the session's own work runs", () => {
  const HELD_OFF =
    "idle-compact: own work is still running (a subagent, a background shell or monitor, or a workflow); the session is " +
    "kept warm until it hands back, until the keep-alive's cap, or until idle-compact compacts it"
  /** The engine's own compaction, raised as the engine raises it; what the chain answered. */
  const compaction = ($: Engine, trigger: 'auto' | 'manual' | 'plugin' | 'precompute', agentId?: string) =>
    $.session.compact({ trigger, messages: SUMMARY, ...(agentId ? { agentId } : {}) })
  const heldOff = (lines: Record<string, unknown>[]) => lines.filter(line => line.outcome === 'held-off')

  /** A session idle 54 minutes after its turn, its subagent still running. */
  async function idleWithWork($: Engine, clock: { advance(ms: number): Promise<void>; settle(): Promise<void> }) {
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
  }

  test('an auto compaction of the main session with no turn in flight and own work running is skipped, with one held-off line per stretch', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await idleWithWork($, clock)
    expect(await compaction($, 'auto')).toEqual({ skip: HELD_OFF })
    expect(w.calls.compact ?? 0).toBe(0) // the engine's compaction never ran
    expect(lines()).toEqual([{ at: new Date(T0 + 54 * MIN).toISOString(), session: ID, outcome: 'held-off', reason: 'own-work', idleMinutes: 54 }])
    await clock.advance(30_000)
    expect(await compaction($, 'auto')).toEqual({ skip: HELD_OFF }) // again in the same stretch: skipped, and not logged again
    expect(heldOff(lines()).length).toBe(1)
    await clock.advance(2 * MIN) // the mod's own decision at 56 minutes: own work, kept warm
    expect(decided(lines()).map(line => [line.outcome, line.reason])).toEqual([['held-off', 'own-work'], ['skipped', 'own-work']])
    expect(w.calls.fork).toBe(1)
  })

  // Where the mod can tell of no other process, its decision neither compacts nor keeps warm: to hold Claude Code's own off would leave the session with neither.
  const CANNOT: [string, Partial<World>][] = [
    ['no /proc', { noProc: true }],
    ['no CLAUDE_PID', { hookEnv: { CLAUDECODE: '1', CLAUDE_CODE_SESSION_ATTENDED: '1' } }],
    ['hookEnv refused', { hookEnv: 'throw' }],
    ['no sessions folder', { sessionsMissing: true }],
  ]
  for (const [name, over] of CANNOT) {
    test(`not held off where the mod can't tell whether another process has the session open: ${name}`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { agents: [agent('running')], ...over })
      await idleWithWork($, clock)
      expect((await compaction($, 'auto')).messages).toEqual(SUMMARY)
      expect([w.calls.compact, heldOff(lines())]).toEqual([1, []])
      await clock.advance(3 * MIN)
      expect([w.calls.fork ?? 0, lines().map(l => [l.outcome, l.reason])]).toEqual([0, [['skipped', 'own-work']]])
    })
  }

  test('a new stretch logs its own held-off line', LONG, async ($, on) => {
    const { clock, lines } = world(on, { stale: {}, agents: [agent('running')] })
    await idleWithWork($, clock)
    await compaction($, 'auto')
    await turnStart($, 't2')
    await request($)
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
    await compaction($, 'auto')
    expect(heldOff(lines()).map(line => line.at)).toEqual([new Date(T0 + 54 * MIN).toISOString(), new Date(T0 + 108 * MIN).toISOString()])
  })

  test('a background shell in the last Stop holds it off too', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await turnStart($)
    await request($)
    await stopHook($, 1)
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
    expect(await compaction($, 'auto')).toEqual({ skip: HELD_OFF })
    expect(w.calls.compact ?? 0).toBe(0)
  })

  test('a scheduled job alone (session_crons) does not hold it off: nothing of its own runs', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await turnStart($)
    await request($)
    await stopHook($, 0, 2)
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
    expect((await compaction($, 'auto')).messages).toEqual(SUMMARY)
    expect([w.calls.compact, lines()]).toEqual([1, []])
  })

  // Claude Code's own tasks are not own work: a session whose Stop lists only them is done, so its 54-minute compaction
  // runs, not held (the 56-minute decision's side of this is above).
  for (const type of ['dream', 'teammate']) {
    test(`a ${type} entry alone does not hold it off: the session is done`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await start($)
      await turnStart($)
      await request($)
      await stopWithTasks($, [taskOf(type)])
      await turnEnd($, clock)
      await clock.advance(54 * MIN)
      expect((await compaction($, 'auto')).messages).toEqual(SUMMARY)
      expect([w.calls.compact, heldOff(lines())]).toEqual([1, []])
    })
  }

  test('one during a turn runs: the window is full, and a stop there would cost the turn', LONG, async ($, on) => {
    const { w, lines } = world(on, { agents: [agent('running')], refuseInTurn: false }) // the engine's own runs mid-turn
    await start($)
    await turnStart($)
    await request($)
    const result = await compaction($, 'auto')
    expect(result.messages).toEqual(SUMMARY)
    expect([w.calls.compact, heldOff(lines())]).toEqual([1, []])
  })

  test('one with no own work runs', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('completed')] })
    await idleWithWork($, clock)
    expect((await compaction($, 'auto')).messages).toEqual(SUMMARY)
    expect([w.calls.compact, lines()]).toEqual([1, []])
  })

  // The triggers the engine raises (2.1.326): the person's /compact is `manual`; a plugin's `$.session.compact()` reaches the
  // other plugins' session.compact hooks as `plugin` (seen live, 2026-11-17: another plugin's hook ran when a plugin called
  // it; the caller's own hook is not run, so the mod never sees its own compactions), and a settings PreCompact hook as
  // `manual`; `auto` is the engine's own (the idle one, a full window), `precompute` is ahead of time.
  for (const trigger of ['manual', 'plugin', 'precompute'] as const) {
    test(`a ${trigger} compaction runs`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { agents: [agent('running')] })
      await idleWithWork($, clock)
      expect((await compaction($, trigger)).messages).toEqual(SUMMARY)
      expect([w.calls.compact, lines()]).toEqual([1, []])
    })
  }

  test("a subagent's runs", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await idleWithWork($, clock)
    expect((await compaction($, 'auto', 'a1')).messages).toEqual(SUMMARY)
    expect([w.calls.compact, lines()]).toEqual([1, []])
  })

  test("the mod's own compactions run (an ask's; the engine does not run the calling plugin's own hook), with a subagent running", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: [agent('running')] })
    await start($)
    await turnStart($)
    await request($)
    expect(await call($)).toMatch(/^Accepted: /)
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1)
    expect(asks(lines()).map(line => line.outcome)).toEqual(['ask-compacted'])
  })

  test('in a session nobody is at (-p, the SDK) it runs', LONG, async ($, on) => {
    const { w, clock } = world(on, { agents: [agent('running')] })
    await start($, false)
    await request($)
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
    expect((await compaction($, 'auto')).messages).toEqual(SUMMARY)
    expect(w.calls.compact).toBe(1)
  })

  // Claude Code's idle timer tries once per request (not documented; seen on 2.1.326: it does not re-arm for a request it has fired
  // for), so its one try normally comes at 54 minutes and is held; the hold's end matters only when that try comes late. The
  // hold is "the stretch is undecided": through the own-work wait, and no longer once the decision has said what happens (at
  // the cap here, where a draft declines the compaction): a compaction asked for after that runs.
  test('the hold lasts while the stretch is undecided, through the own-work wait, and ends with its decision: at the cap a draft declines, and a later auto compaction runs', LONG, async ($, on) => { // 11 hours of mocked clock
    const { w, clock, lines } = world(on, { agents: [agent('running')] }) // 250K: the cap's decision would compact, if nothing said no
    await idleWithWork($, clock)
    expect(await compaction($, 'auto')).toEqual({ skip: HELD_OFF }) // before the decision
    await clock.advance(2 * MIN) // the decision's own-work wait: its first fork
    expect(w.written.keep).toMatchObject({ n: 1 })
    expect(await compaction($, 'auto')).toEqual({ skip: HELD_OFF }) // the wait: still undecided
    await clock.advance(56 * 12 * MIN) // forks 2 to 13 (the 13th at 56 x 13 minutes after the request)
    expect(w.calls.fork).toBe(KEEP_CAP)
    expect(await compaction($, 'auto')).toEqual({ skip: HELD_OFF }) // the cap is not reached yet
    w.draft = 'half a thought' // the cap's decision judges it, as any decision does, and says no
    await clock.advance(56 * MIN) // the window after the 13th fork: the cap
    expect(w.calls.compact ?? 0).toBe(0)
    expect(lines().slice(-2).map(line => [line.outcome, line.reason])).toEqual([['skipped', 'draft'], ['keep-alive-stopped', 'cap']])
    expect([w.written.keep, w.written.decidedStep]).toEqual([null, T0])
    expect((await compaction($, 'auto')).messages).toEqual(SUMMARY) // own work still runs, and the stretch is decided
    expect(w.calls.compact).toBe(1)
    expect(heldOff(lines()).length).toBe(1) // the one line of the stretch, from before
  })

  test('a subagent gone with no hand-back: the wait ends at the next window (150K, cold), and the hold with it', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 150_000, agents: [agent('running')] })
    await idleWithWork($, clock)
    expect(await compaction($, 'auto')).toEqual({ skip: HELD_OFF })
    await clock.advance(2 * MIN)
    w.agents = [] // gone
    await clock.advance(56 * MIN)
    expect(w.written.decidedStep).toBe(T0)
    w.agents = [agent('running', 'a2')] // a new one, with no main turn to mark it (a stretch decided is not held)
    expect((await compaction($, 'auto')).messages).toEqual(SUMMARY)
    expect(heldOff(lines()).length).toBe(1) // the line from 54 minutes, and none since
  })

  test('a stretch decided before its own work started (kept warm for a draft) is not held: a subagent that starts later leaves Claude Code its compaction', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { draft: 'half a thought' }) // no own work at the decision: kept warm for the draft
    await idleWithWork($, clock)
    await clock.advance(2 * MIN)
    expect(w.written.keep).toMatchObject({ n: 1 })
    w.agents = [agent('running')]
    expect((await compaction($, 'auto')).messages).toEqual(SUMMARY)
    expect([w.calls.compact, heldOff(lines())]).toEqual([1, []])
  })

  test('a check that fails lets it run, with one error line', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { agents: 'throw' })
    await start($)
    await turnStart($)
    await request($)
    await stopHook($, 0)
    await turnEnd($, clock)
    await clock.advance(54 * MIN)
    expect((await compaction($, 'auto')).messages).toEqual(SUMMARY)
    expect(w.calls.compact).toBe(1)
    expect(lines().map(line => [line.outcome, line.where])).toEqual([['error', 'agent.list']])
  })
})

// Own work is counted from what is known at the time of the
// decision. A subagent is counted from the live agent list only; a shell, monitor or workflow from the snapshot, which the main loop's
// Stop and any SubagentStop with a background_tasks list write (the mod's own fork raises one, with the session's in-flight backgrounded
// tasks), so a task that ended with no turn is seen at the first window after the fork that follows it: one extra fork, never a keep to the cap.
describe("the snapshot is refreshed at the main loop's Stop and at a SubagentStop with the list; a killed task is noticed one window late", () => {
  const keepLines = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => KEEP_OUTCOMES.includes(line.outcome as string))
  const HOUR = 60 * MIN
  const compaction = ($: Engine) => $.session.compact({ trigger: 'auto', messages: SUMMARY })

  describe('the SubagentStop hook', () => {
    test("any agent's SubagentStop with a background_tasks array writes the snapshot", LONG, async ($, on) => {
      const { w } = world(on)
      await start($)
      await stopHook($, 2, 1)
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
      await subagentStop($, [], [])
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0))
      await subagentStop($, [shellTask(0)], [cronTask(0), cronTask(1)], 'fork')
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1))
      await subagentStop($, [taskOf('subagent'), taskOf('dream'), shellTask(1), taskOf('monitor', { server: 'ci', tool: 'watch' })])
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2)) // counted as a Stop's are: the shell and the MCP monitor
    })

    test('an input with no background_tasks array leaves the snapshot, whatever else it carries', LONG, async ($, on) => {
      const { w } = world(on)
      await start($)
      await stopHook($, 2, 1)
      await subagentStop($)
      await subagentStop($, undefined, [cronTask(0), cronTask(1), cronTask(2)]) // crons alone are no reason to write it
      await $.classic.SubagentStop({ stop_hook_active: false, agent_id: 'a1', agent_type: 'general-purpose', agent_transcript_path: '/t/a1.jsonl', background_tasks: 'none', session_crons: [] } as never)
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
    })

    test("the person's own SubagentStop hooks' answer stays", LONG, async ($, on) => {
      const { w } = world(on, { stopContext: ['from a settings hook'] })
      await start($)
      expect(await subagentStop($, [shellTask(0)])).toEqual({ additionalContext: ['from a settings hook'] })
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1))
    })

    test('nothing is written in a session nobody is at (-p, the SDK)', LONG, async ($, on) => {
      const { w } = world(on)
      await start($, false)
      await subagentStop($, [shellTask(0)], [cronTask(0)])
      expect(stateOf(w, BACKGROUND)).toBeUndefined()
    })
  })

  describe('a background subagent killed after the main loop stopped (it is counted from the live list only)', () => {
    /** The turn ended with a subagent running in the background: the Stop lists it, and the agent list has it running. */
    async function ended($: Engine, clock: { advance(ms: number): Promise<void>; settle(): Promise<void> }, w: World) {
      w.agents = [agent('running')]
      w.tasks = [taskOf('subagent', { agent_type: 'general-purpose' })]
      await start($)
      await turnStart($)
      await request($)
      await stopWithTasks($, w.tasks)
      await turnEnd($, clock)
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0)) // the Stop's entry is not counted
      w.agents = [agent('killed')] // killed with no hand-back: no hook, no turn
    }

    test("Claude Code's own compaction at 54 minutes is not held", LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await ended($, clock, w)
      await clock.advance(54 * MIN)
      expect((await compaction($)).messages).toEqual(SUMMARY)
      expect(lines().filter(line => line.outcome === 'held-off')).toEqual([])
    })

    test('at 250K the first window decides the stretch: compacted once, no fork, no keep-alive', LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await ended($, clock, w)
      await clock.advance(56 * MIN)
      expect([w.calls.compact, w.calls.fork ?? 0]).toEqual([1, 0])
      expect(lines().map(line => line.outcome)).toEqual(['compacted'])
    })

    test('at 150K it goes cold there, silently, as a done session under the threshold does', LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { tokens: 150_000 })
      await ended($, clock, w)
      await clock.advance(10 * HOUR)
      expect([w.calls.compact ?? 0, w.calls.fork ?? 0, lines()]).toEqual([0, 0, []])
    })

    test('still running in the live list, the same session is held and kept warm', LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await ended($, clock, w)
      w.agents = [agent('running')]
      await clock.advance(54 * MIN)
      expect((await compaction($)).skip).toBeDefined()
      await clock.advance(2 * MIN)
      expect([w.calls.compact ?? 0, w.calls.fork]).toEqual([0, 1])
      expect(lines().filter(line => line.outcome === 'skipped' && line.reason === 'own-work')).toHaveLength(1)
    })
  })

  // The README's "A window that opens inside a turn" (in "Own work: warm while it runs"): a shell from an earlier turn that the snapshot
  // still lists is own work there too, so the stretch waits and forks, at any size (a turn's start leaves the snapshot).
  for (const tokens of [250_000, 150_000]) {
    test(`a window that opens inside a turn, at ${tokens / 1000}K: the earlier turn's shell makes the decision wait and fork, with no compaction asked`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { tokens })
      await start($)
      await turnStart($)
      await request($)
      await stopHook($, 1)
      await turnEnd($, clock)
      await turnStart($, 't2')
      await request($) // the stretch's request; a long foreground command keeps the turn open
      await clock.advance(56 * MIN)
      expect([w.calls.compact ?? 0, w.calls.fork]).toEqual([0, 1])
      expect(lines().map(line => [line.outcome, line.reason ?? null])).toEqual([['skipped', 'own-work'], ['kept-alive', null]])
    })
  }

  // A main turn's start leaves the snapshot, so a shell the last Stop counted is still counted when the next turn ends with no
  // Stop (an Esc, seen live as `turn.complete` `aborted` with no Stop; an API error ends in StopFailure). A start that wiped it
  // would forget the shell: the first window would compact a 200K+ session while the shell ran, and Claude Code's own compaction
  // at 54 minutes would not be held. A stale entry costs one fork, which its SubagentStop corrects.
  describe("a turn that ends with no Stop leaves the last Stop's snapshot", () => {
    for (const reason of ['aborted', 'error'] as const) {
      /** Turn 1 ends with a Stop that lists one shell; turn 2 starts and ends (`reason`) with no Stop. */
      async function noStopTurn($: Engine, clock: { settle(): Promise<void> }) {
        await start($)
        await turnStart($)
        await request($)
        await stopHook($, 1)
        await turnEnd($, clock)
        await turnStart($, 't2')
        await request($)
        await turnEnd($, clock, reason)
      }

      test(`(${reason}) the shell turn 1's Stop counted is held at 54 minutes, and at 56 the decision waits and forks`, LONG, async ($, on) => {
        const { w, clock, lines } = world(on)
        await noStopTurn($, clock)
        await clock.advance(54 * MIN)
        expect((await compaction($)).skip).toBeDefined() // Claude Code's own idle compaction is held
        expect(w.calls.compact ?? 0).toBe(0)
        await clock.advance(2 * MIN)
        expect([w.calls.compact ?? 0, w.calls.fork]).toEqual([0, 1])
        expect(lines().map(line => [line.outcome, line.reason ?? null])).toEqual([['held-off', 'own-work'], ['skipped', 'own-work'], ['kept-alive', null]])
        expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1)) // the shell still runs: the fork's SubagentStop says so
      })

      test(`(${reason}) the shell gone during turn 2: one fork, its SubagentStop empties the snapshot, and the next window decides`, LONG, async ($, on) => {
        const { w, clock, lines } = world(on)
        await noStopTurn($, clock)
        w.tasks = [] // stopped from the tasks dialog while turn 2 ran: no hook
        await clock.advance(56 * MIN)
        expect(w.calls.fork).toBe(1) // the snapshot is a stale one: it costs one fork
        expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0)) // corrected by that fork's SubagentStop
        expect(w.calls.compact ?? 0).toBe(0)
        await clock.advance(56 * MIN)
        expect([w.calls.fork, w.calls.compact]).toEqual([1, 1]) // decided at the next window: compacted at 250K, with no second fork
        expect(lines().at(-1)).toMatchObject({ outcome: 'compacted', idleMinutes: 112 })
      })
    }
  })

  // This replays a live check (a shell stopped from the tasks dialog, no hook, no turn): the snapshot still says it
  // runs, so the first window forks once; that fork's SubagentStop carries the registry as it is now, so the decision at the
  // next window sees the work gone.
  describe('a shell stopped from the tasks dialog', () => {
    /** One shell at the turn's end, stopped 30 minutes later (the live run stopped it sooner: the mod reads nothing between the Stop and the window); the window at 56 minutes is the first decision. */
    async function stoppedFromTheDialog($: Engine, clock: { advance(ms: number): Promise<void>; settle(): Promise<void> }, w: World) {
      await start($)
      await turnStart($)
      await request($)
      await stopHook($, 1)
      await turnEnd($, clock)
      await clock.advance(30 * MIN)
      w.tasks = [] // stopped from the dialog: the registry changes, no hook fires
      await clock.advance(26 * MIN)
    }

    test('the first window still forks (the snapshot is the last Stop\'s) and the fork\'s SubagentStop refreshes it', LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await stoppedFromTheDialog($, clock, w)
      expect(w.calls.fork).toBe(1)
      expect(lines().map(line => [line.outcome, line.reason ?? null, line.n ?? null])).toEqual([['skipped', 'own-work', null], ['kept-alive', null, 1]])
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(0)) // refreshed by the fork's own SubagentStop
    })

    test('at 250K the decision at the second window compacts once, with no second fork', LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await stoppedFromTheDialog($, clock, w)
      await clock.advance(56 * MIN)
      expect([w.calls.fork, w.calls.compact]).toEqual([1, 1])
      expect(lines().map(line => [line.outcome, line.reason ?? null])).toEqual([['skipped', 'own-work'], ['kept-alive', null], ['compacted', null]])
      expect(lines().at(-1)).toMatchObject({ outcome: 'compacted', idleMinutes: 112 })
      w.tokens = 250_000
      await clock.advance(10 * HOUR)
      expect([w.calls.fork, w.calls.compact]).toEqual([1, 1])
    })

    test('at 150K it goes cold there, silently: one fork in all', LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { tokens: 150_000 })
      await stoppedFromTheDialog($, clock, w)
      const logged = lines().length
      await clock.advance(10 * HOUR)
      expect([w.calls.fork, w.calls.compact ?? 0, lines().length]).toEqual([1, 0, logged])
      expect([w.written.keep, w.written.decidedStep]).toEqual([null, T0])
    })

    test('a shell that still runs forks again: the fork\'s SubagentStop carries the registry, and the snapshot says what it holds now', LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await start($)
      await turnStart($)
      await request($)
      await stopHook($, 1)
      await turnEnd($, clock)
      await clock.advance(56 * MIN) // the first window: the snapshot is the Stop's, one shell
      expect(w.calls.fork).toBe(1)
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(1))
      w.tasks = [shellTask(0), shellTask(1)] // a second shell started meanwhile, with no Stop: the registry changes, no hook fires
      await clock.advance(56 * MIN)
      expect(w.calls.fork).toBe(2)
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2)) // only the second fork's SubagentStop could say so
      expect(keepLines(lines()).map(line => [line.outcome, line.n])).toEqual([['kept-alive', 1], ['kept-alive', 2]])
    })

    test("a subagent's SubagentStop that lists a second shell changes the registry the next fork carries", LONG, async ($, on) => {
      const { w, clock } = world(on)
      await start($)
      await turnStart($)
      await request($)
      await stopHook($, 1)
      await turnEnd($, clock)
      await subagentStop($, [shellTask(0), shellTask(1)]) // a subagent stops, and the registry it lists holds a second shell
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
      await clock.advance(56 * MIN) // the fork's SubagentStop carries the registry as it is now: both shells
      expect(w.calls.fork).toBe(1)
      expect(stateOf(w, BACKGROUND)).toEqual(snapshot(2))
    })
  })
})

// `keep` has no `work`: the tick's decision says each time whether the stretch waits for its own work. A `work` kept in `keep`,
// written beside decidedStep, could outlive a failed write and leave a decided stretch with an own-work keep.
describe('a keep carries no work flag; the decision of the tick says whether own work is asked', () => {
  test('a reload in the middle of the wait (the last stretch, its keep, no decidedStep) at 40K with work running forks at the window', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 40_000, agents: [agent('running')] })
    const last = T0 + 56 * MIN
    await clock.set(last + 55 * MIN)
    w.stale = { lastStep: T0, keep: { step: T0, last, n: 1 } } // as a reload finds it: no decidedStep, and a keep with no `work`
    await start($)
    await clock.advance(1 * MIN)
    expect(w.calls.fork).toBe(1)
    expect(lines().map(line => [line.outcome, line.n ?? null, line.contextTokens ?? null])).toEqual([['kept-alive', 2, 40_000]])
    expect(w.written.keep).toEqual({ step: T0, last: last + 56 * MIN, n: 2 })
    expect(w.written.decidedStep).toBeUndefined()
  })

  test('the same stretch with its work gone goes cold at 40K, silently, and is decided', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 40_000 })
    const last = T0 + 56 * MIN
    await clock.set(last + 55 * MIN)
    w.stale = { lastStep: T0, keep: { step: T0, last, n: 1 } }
    await start($)
    await clock.advance(1 * MIN)
    expect([w.calls.fork ?? 0, lines()]).toEqual([0, []])
    expect([w.written.keep, w.written.decidedStep]).toEqual([null, T0])
  })

  test('a keep of a decided stretch at 150K stops as small at its window, whatever runs: an old `work` key is ignored', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 150_000, agents: [agent('running')] })
    const last = T0 + 56 * MIN
    await clock.set(last + 55 * MIN)
    w.stale = { lastStep: T0, decidedStep: T0, keep: { step: T0, last, n: 1, work: true } }
    await start($)
    await clock.advance(1 * MIN)
    expect([w.calls.fork ?? 0, lines(), w.written.keep]).toEqual([0, [], null])
    expect(w.calls.agents ?? 0).toBe(0) // a decided stretch asks nothing
  })

  test('the same at 250K forks: the size is what a decided stretch is kept for', LONG, async ($, on) => {
    const { w, clock } = world(on, { tokens: 250_000 })
    const last = T0 + 56 * MIN
    await clock.set(last + 55 * MIN)
    w.stale = { lastStep: T0, decidedStep: T0, keep: { step: T0, last, n: 1 } }
    await start($)
    await clock.advance(1 * MIN)
    expect([w.calls.fork, w.written.keep]).toEqual([1, { step: T0, last: last + 56 * MIN, n: 2 }])
  })

  test('a later window with the work gone and a draft open stops the keep as small at 150K, not as a draft skip: the draft is not own work', LONG, async ($, on) => {
    const { w, clock } = world(on, { tokens: 150_000, agents: [agent('running')] })
    await start($)
    await turnStart($)
    await request($)
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.fork).toBe(1)
    w.agents = []
    w.draft = 'half a thought'
    w.tokens = 150_000
    await clock.advance(56 * MIN) // gone, and a draft: 150K is under the threshold, so the decision says small and the keep ends
    expect(w.calls.fork).toBe(1)
    expect(w.written.keep).toBeNull()
  })
})

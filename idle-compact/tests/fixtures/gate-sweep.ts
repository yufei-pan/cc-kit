// The gate sweep's machinery (`sweepTests`), which register-switch.test.ts runs over the mod's paths; a tree that lays its own part over this folder
// (hooks/machine.ts) can sweep the acts it adds with it (`Options`). What it pins, per path of acts:
//  1. the BASE test pins the TIMING: the fake counts every engine call it answers (every hook the world registers, but the events the test itself raises; `clock.now` and
//     `clock.sleep` are among them), and the call right before each act is the gate's `session.id` read, so an await of an engine call the world answers, put between the
//     gate's answer and the act, fails by the path's name, and the acts' call indexes are pinned (`actAt`: a path that grew a call, raise the number). It does not pin
//     the CHECK: an act behind a `session.id` read whose answer it ignores, or behind a read with no gate at all (the same call count), passes every base test and fails the landing tests below; an act moved out of the gate with its read kept just before it
//     passes every test here and fails the form scan only (test_idle_compact.py). An engine call of a kind the world does not register throws in the fake: unguarded
//     it fails the path's tests, but one wrapped in a try/catch is not seen here, only by the scan;
//  2. a switch landed IN THE GATE'S READ, before each act (the act's index - 1): the gate gives way, no act is made after it, and the ask's record is left as a
//     switch leaves it (a /clear settles it, an in-process /resume leaves it open and owed, except before the asked compaction has returned, when it is
//     void and settled); and a READ THAT FAILS there and at every read after it: no act at or after it, and the record stays open and owed;
//  3. a switch landed in each act's OWN CALL: that act goes out (no engine act takes a conversation id) and no act follows it.
// The switch is raised as the engine does: a `session.end` and the SessionStart that follows (endConversation), by the dispatcher, which runs a plugin's hooks one at a
// time, so a call the mod makes from inside a hook the test raised only BEGINS the switch there. A compaction's switch lands as its call returns, after the SessionStart
// the fake raises inside it (the engine queues a switch behind a compaction). What none of this sees: an await on something that is not an engine call (a timer, a bare
// promise), which the form scan cannot see either. An await of an engine call in `conversationNow` after the engine's answer is a call index the base tests see.
import { expect, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { On } from 'claude-code'
import { T0, ID, ASK_RECORD, LONG, OTHER_SESSION, call, clearSession, openAsk, recordIn, resumeAndCatchUp, resumeSession, sessionStart, start, request, stopHook, turnEnd, turnStart, world } from './register-world'
import type { World } from './register-world'

/** What the test itself raises (the dispatcher's events): not calls the mod makes, and not counted. Every other hook the world registers is an engine call the fake answers, and is
 *  counted; a kind the world does not register is not answered (the call throws), so it is seen only when the mod lets the throw stop the path (point 1 above). */
const EVENTS = new Set(['session.start', 'session.end', 'turn.step', 'turn.complete', 'turn.start', 'tool.call', 'classic.SessionStart', 'classic.Stop', 'classic.StopFailure', 'classic.PostToolBatch', 'classic.SubagentStop'])
/** The engine's acts: what shows in, or changes, the conversation that runs. `Options.act` adds to them. */
const ACTS = new Set(['session.compact', 'model.fork', 'prompt.submit', 'ui.log'])

export type Sweep = {
  armed: boolean // counting starts at the path's own start (set by the scenario), not at the setup's calls
  n: number // the engine calls counted since
  at: number | undefined // land the switch in this call
  inAct: number | undefined // or in the call of the act with this index (0 is the first act the path makes)
  actN: number // the acts seen
  land: (() => Promise<void>) | undefined
  landedAt: number | undefined
  landedIn: string | undefined
  acts: { name: string; n: number; after: boolean }[]
  names: string[] // the label of each call counted, in order (names[n - 1] is call n)
  hook: number // the hooks the test is inside of (a compaction's and a fork's own events, the turn's end): the dispatcher runs hooks one at a time
}
export const sweep = (over: Partial<Sweep> = {}): Sweep => ({ armed: false, n: 0, at: undefined, inAct: undefined, actN: 0, land: undefined, landedAt: undefined, landedIn: undefined, acts: [], names: [], hook: 0, ...over })

export type Options = {
  /** An act of the tree's own made through `$.process.run` (its argv): its label, or undefined for a run that is no act. */
  act?: (argv: readonly string[]) => string | undefined
}

/** `on`, counting each engine call the fake answers, and landing the switch in the one asked for. */
export function counting(on: On, s: Sweep, options: Options = {}): On {
  const real = on as unknown as (...a: unknown[]) => unknown
  return ((name: string, ...rest: unknown[]) => {
    if (EVENTS.has(name) || rest.length !== 1 || typeof rest[0] !== 'function') return real(name, ...rest)
    const handler = rest[0] as (...a: unknown[]) => unknown
    return real(name, (...args: unknown[]) => {
      if (!s.armed) return handler(...args)
      s.n += 1
      const n = s.n
      const argv = name === 'process.run' ? ((args[1] as { argv?: string[] }).argv ?? []) : []
      const own = name === 'process.run' ? options.act?.(argv) : undefined // an act of the tree's own
      const label = own ?? (name === 'process.run' ? `run ${String(argv[0]).split('/').pop()}` : name)
      const isAct = ACTS.has(name) || own !== undefined
      if (isAct) s.actN += 1
      const actIndex = s.actN - 1
      s.names.push(label)
      const insideHook = name === 'session.compact' || name === 'model.fork' // the fake raises the compaction's SessionStart and the fork's SubagentStop inside the call
      const serve = () => {
        if (isAct) s.acts.push({ name: label, n, after: s.landedAt !== undefined })
        if (!insideHook) return handler(...args)
        s.hook += 1
        return Promise.resolve(handler(...args)).finally(() => void (s.hook -= 1))
      }
      const lands = s.land !== undefined && s.landedAt === undefined && (n === s.at || (isAct && actIndex === s.inAct))
      if (!lands) return serve()
      s.landedAt = n
      s.landedIn = label
      if (s.hook > 0) {
        void s.land?.() // called from inside a hook the test raised: the switch only begins here, and the dispatcher runs it once that hook is done
        return serve()
      }
      // the engine queues a switch behind a compaction: it lands as the call returns, with the answer or with the refusal (a refused compaction is a call that returned too)
      if (name === 'session.compact') return (serve() as Promise<unknown>).then(async (answer: unknown) => (await s.land?.(), answer), async (error: unknown) => (await s.land?.(), Promise.reject(error)))
      return (s.land as () => Promise<void>)().then(serve)
    })
  }) as unknown as On
}

/** The acts made after the switch landed, other than the one in whose own call it landed (that one is the residual no placement closes). */
export const after = (s: Sweep) => s.acts.filter(a => a.after && a.n !== s.landedAt)
// A switch two ways (a /resume whose engine id lags, a completed /clear), and a read that cannot say which conversation runs: from the gate's read on, every
// `$.session.id()` fails (World.idThrows, Infinity), so no act can follow it, and a record on file stays open (a failed read voids nothing). It is landed in
// the gate's read only: in an act's own call the act goes out whatever a read would answer (no engine act takes a conversation id), and what the next read
// does is the gate's read of the act after it, landed there.
export const KINDS = ['resume-lag', 'clear', 'failed-read'] as const
export type Kind = (typeof KINDS)[number]
const KIND_WORDS: Record<Kind, string> = { 'resume-lag': 'resume-lag', clear: 'clear', 'failed-read': 'failed id read' }
const land = ($: Engine, w: World, kind: Kind) =>
  kind === 'clear' ? () => clearSession($, w) : kind === 'resume-lag' ? () => resumeSession($, w, OTHER_SESSION) : async () => void (w.idThrows = Infinity)

export type Clock = { settle(): Promise<void>; advance(ms: number): Promise<void> }
export type Scenario = {
  name: string
  over: () => Partial<World>
  env?: Record<string, string>
  run: ($: Engine, w: World, clock: Clock, s: Sweep) => Promise<void>
  expected: string[] // the acts the path makes with no switch, in order
  actAt: number[] // the call index of each of them
  record: boolean // the path has an ask's record
  compactionFirst: boolean // its first act is the asked compaction: a switch before it has returned voids the ask, and its record is settled even by a /resume
  /** What the scenario keeps of the world at the gate's read, before a give-way changes it (passed to `gaveWay`). */
  atGate?: (w: World) => unknown
  /** The scenario's own checks after a give-way at act `i`: what the tree's own acts leave. */
  gaveWay?: (w: World, kind: Kind, i: number, atGate: unknown) => void
}

/** The asking turn's end (counting from there) and `then` ms of the mocked clock after it. */
export const asked = async ($: Engine, clock: Clock, s: Sweep, then: number, between: () => void = () => undefined) => {
  await start($)
  await sessionStart($, { source: 'startup' })
  await call($)
  between() // what changes during the asking turn (a hold set after the accept)
  s.armed = true
  s.hook += 1 // the turn's end is a hook the test raises: its calls are made inside it
  await $.turn.complete({ answer: 'done', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' })
  s.hook -= 1
  await clock.settle()
  await clock.advance(then)
}
/** An idle session between turns, counting from `before` ms after its last turn's end, through the first minute of the decision. */
export const idle = async ($: Engine, clock: Clock, s: Sweep, before: number) => {
  await start($)
  await sessionStart($, { source: 'startup' })
  await turnStart($)
  await request($)
  await stopHook($, 0)
  await turnEnd($, clock)
  await clock.advance(before)
  s.armed = true
  await clock.advance(60_000)
}
/** A record left open by a wake-up that did not go (the person resumed another conversation and came back): the first tick after the resume back owes it. */
export const owed = async ($: Engine, w: World, clock: Clock, s: Sweep) => {
  await start($)
  await sessionStart($, { source: 'startup' })
  await resumeAndCatchUp($, w, OTHER_SESSION)
  await resumeAndCatchUp($, w, ID)
  s.armed = true
  await clock.advance(60_000)
}
export const OLD_RECORD = () => new Map([[ASK_RECORD, openAsk(T0 - 30_000)]])

/** The sweep's tests for each scenario: the base test, a switch (each kind) in the gate's read before each act, and one in each act's own call. */
export function sweepTests(scenarios: Scenario[], options: Options = {}) {
  for (const sc of scenarios) {
    const { actAt } = sc
    test(`${sc.name}: base: the acts, each right after the gate's session.id read`, LONG, async ($, on) => {
      const s = sweep()
      const { w, clock } = world(counting(on, s, options), sc.over(), sc.env)
      await sc.run($, w, clock, s)
      expect(s.acts.map(a => a.name)).toEqual(sc.expected)
      expect(s.acts.map(a => `${a.name}@${a.n}`)).toEqual(sc.expected.map((name, i) => `${name}@${actAt[i]}`)) // the table of call indexes (a path that grew a call: raise the number)
      for (const a of s.acts) expect(`${a.name}@${a.n} after ${s.names[a.n - 2]}`).toBe(`${a.name}@${a.n} after session.id`) // the call right before an act is the gate's read: no await of any engine call between
      expect(s.n).toBeGreaterThan(actAt.at(-1) as number)
    })
    for (const kind of KINDS) {
      for (let i = 0; i < sc.expected.length; i++) {
        test(`${sc.name}: a ${KIND_WORDS[kind]} in the gate's read before act ${i + 1} (${sc.expected[i]}): no act${sc.record ? ', the record as the switch leaves it' : ''}`, LONG, async ($, on) => {
          const at = (actAt[i] as number) - 1
          const s = sweep({ at })
          const { w, clock } = world(counting(on, s, options), sc.over(), sc.env)
          const landing = land($, w, kind)
          let atGate: unknown
          s.land = async () => { atGate = sc.atGate?.(w); await landing() } // the world as it is at the gate's read, before any give-way changes it
          await sc.run($, w, clock, s)
          await clock.settle()
          expect(`${s.landedAt}: ${s.landedIn}`).toBe(`${at}: session.id`) // the switch landed in the gate's read (a table that drifted lands elsewhere, and says where)
          expect(s.acts.filter(a => a.n >= at).map(a => `${a.name}@${a.n}`)).toEqual([]) // the act the read was for is not made, nor any after it
          expect(after(s).map(a => `${a.name}@${a.n}`)).toEqual([])
          if (sc.record) {
            // The record is on file (an absent one is no open one). A /clear settles the record of the conversation it cleared (noteSession); an in-process /resume
            // leaves it open, except before the asked compaction has returned (void, settled); a failed read voids nothing, and it stays open and owed.
            const r = recordIn(w)
            const want = kind === 'clear' || (kind === 'resume-lag' && sc.compactionFirst && i === 0) ? 'settled' : 'open'
            expect(`record: ${r === null ? 'none' : 'settled' in r ? 'settled' : 'open'}`).toBe(`record: ${want}`)
          }
          sc.gaveWay?.(w, kind, i, atGate)
        })
      }
      if (kind === 'failed-read') continue
      for (let i = 0; i < sc.expected.length; i++) {
        test(`${sc.name}: a ${kind} in the call of act ${i + 1} (${sc.expected[i]}): it goes out, none follows`, LONG, async ($, on) => {
          const s = sweep({ inAct: i })
          const { w, clock } = world(counting(on, s, options), sc.over(), sc.env)
          s.land = land($, w, kind)
          await sc.run($, w, clock, s)
          await clock.settle()
          expect(s.landedAt).toBe(actAt[i]) // the switch landed in the act's own call, and the call is where the table says
          expect(s.acts.some(a => a.n === s.landedAt && a.name === sc.expected[i])).toBe(true) // the residual: the act whose own call the switch began in is made
          expect(after(s).map(a => `${a.name}@${a.n}`)).toEqual([])
        })
      }
    }
  }
}

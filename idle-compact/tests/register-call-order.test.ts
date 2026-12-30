// The order of the engine's calls at three points around the seam (hooks/machine.ts, whose functions are called there and do nothing as shipped):
// each test records every engine call the world answers, in order (the calls the mod makes; not the events the test raises), and pins the stretch of
// that record around the point. The tick: its own id read, the idle part, then on the one flight the id read again, then askTick's turn and the ask's
// record; askTick with an answered record: its reads, then the settle; an owed record's wake-up: the gate's read, the submit, the settle,
// the woken line.
// Run: claude plugin test idle-compact
import { describe, expect, test } from 'claude-code/testing'
import type { On } from 'claude-code'
import { MIN, T0, ID, CONFIG, LONG, sessionStart, world, start, request, ASK_RECORD, tline, transcriptOf, openAsk, recordIn } from './fixtures/register-world'

/** What the test itself raises (the dispatcher's events): not calls the mod makes, so not recorded (as the gate sweep's, fixtures/gate-sweep.ts). */
const EVENTS = new Set(['session.start', 'session.end', 'turn.step', 'turn.complete', 'turn.start', 'tool.call', 'classic.SessionStart', 'classic.Stop', 'classic.StopFailure', 'classic.PostToolBatch', 'classic.SubagentStop'])

/** A path as the record shows it: the ids and folders by name. */
const short = (path: string) => path.replace(`${CONFIG}/idle-compact/`, '').replace(CONFIG, '~').split(ID).join('ID')

/** One engine call, by kind and what it names: a log write by the outcome of the line it appends, a record write by whether it settles. */
function label(name: string, e: Record<string, unknown>): string {
  if (name === 'state.get' || name === 'state.set') return `${name} ${String(e.key)}`
  if (name === 'env.get') return `env.get ${String(e.name)}`
  if (name === 'process.run') return `run ${String(((e.argv as string[] | undefined) ?? [])[0]).split('/').pop()}`
  if (name === 'fs.write' && typeof e.path === 'string' && e.path.endsWith('.jsonl')) {
    const last = String(e.text).split('\n').filter(Boolean).at(-1) as string
    return `log ${(JSON.parse(last) as { outcome: string }).outcome}`
  }
  if (name === 'fs.write' && typeof e.path === 'string' && e.path.endsWith('.ask.json')) {
    return `fs.write ${short(e.path)} ${(JSON.parse(String(e.text)) as { settled?: unknown }).settled === undefined ? 'open' : 'settled'}`
  }
  if (name.startsWith('fs.') && typeof e.path === 'string') return `${name} ${short(e.path)}`
  return name
}

/** `on`, recording each engine call the world answers once `armed` is set. */
function tracing(on: On, trace: { armed: boolean; calls: string[] }): On {
  const real = on as unknown as (...a: unknown[]) => unknown
  return ((name: string, ...rest: unknown[]) => {
    if (EVENTS.has(name) || rest.length !== 1 || typeof rest[0] !== 'function') return real(name, ...rest)
    const handler = rest[0] as (...a: unknown[]) => unknown
    return real(name, (...args: unknown[]) => {
      if (trace.armed) trace.calls.push(label(name, (args[1] ?? {}) as Record<string, unknown>))
      return handler(...args)
    })
  }) as unknown as On
}

/** The calls from the first `from` (or `back` calls before it) through the first `to` after it. */
function slice(calls: string[], from: string, to: string, back = 0): string[] {
  const a = calls.indexOf(from) - back
  const b = calls.indexOf(to, a)
  return a < 0 || b === -1 ? [`(not found: ${a < 0 ? from : to})`, ...calls] : calls.slice(a, b + 1)
}

describe('the order around the seam', () => {
  test('a tick with an owed record: its own id read, the idle part, the flight\'s id read, then askTick (the turn, then the record)', LONG, async ($, on) => {
    const trace = { armed: false, calls: [] as string[] }
    const { w, clock } = world(tracing(on, trace), { files: new Map([[ASK_RECORD, openAsk(T0 - 30_000)]]), transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    trace.armed = true
    await clock.advance(1 * MIN)
    expect(slice(trace.calls, 'session.id', 'fs.read ID.ask.json')).toEqual([
      'session.id', // the tick's own read (conversationNow)
      'state.get lastStep', // the idle part (idleTick)
      'state.get decidedStep',
      'state.get keep',
      'clock.now',
      'clock.now', // keepWarm's (nothing to fork)
      'session.id', // the flight's id read
      'state.get turn', // askTick: the turn in flight
      'env.get CLAUDE_CONFIG_DIR', // the ask's record
      'env.get HOME',
      'fs.exists ID.ask.json',
      'fs.read ID.ask.json',
    ])
    expect(w.submits.length).toBe(1) // and the record is woken
  })

  test('askTick with an answered record: its reads (the record, the transcript), then the settle', LONG, async ($, on) => {
    const trace = { armed: false, calls: [] as string[] }
    const { w, clock } = world(tracing(on, trace), { files: new Map([[ASK_RECORD, openAsk(T0 - 30_000)]]), transcript: transcriptOf(tline(T0 - 10_000)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    trace.armed = true
    await clock.advance(1 * MIN)
    expect(slice(trace.calls, 'state.get turn', 'fs.write ID.ask.json settled')).toEqual([
      'state.get turn', // askTick: the turn in flight
      'env.get CLAUDE_CONFIG_DIR', // the ask's record, open
      'env.get HOME',
      'fs.exists ID.ask.json',
      'fs.read ID.ask.json',
      'session.info', // the transcript's newest main line: a request after the record
      'fs.exists ~/projects/-work/ID.jsonl',
      'fs.stat ~/projects/-work/ID.jsonl',
      'run dd',
      'clock.now', // the record settled, no wake-up
      'env.get CLAUDE_CONFIG_DIR',
      'env.get HOME',
      'fs.write ID.ask.json settled',
    ])
    expect([w.submits.length, recordIn(w)?.settled]).toEqual([0, T0 + 1 * MIN])
  })

  test("an owed record's wake-up: the gate's read, the submit, the settle, then the woken line", LONG, async ($, on) => {
    const trace = { armed: false, calls: [] as string[] }
    const { w, clock, lines } = world(tracing(on, trace), { files: new Map([[ASK_RECORD, openAsk(T0 - 30_000)]]), transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    trace.armed = true
    await clock.advance(1 * MIN)
    expect(slice(trace.calls, 'prompt.submit', 'log woken', 1)).toEqual([
      'session.id', // the gate's read
      'prompt.submit', // the wake-up
      'clock.now', // the record settled
      'env.get CLAUDE_CONFIG_DIR',
      'env.get HOME',
      'fs.write ID.ask.json settled',
      'session.id', // the woken line
      'clock.now',
      'env.get CLAUDE_CONFIG_DIR',
      'env.get HOME',
      'fs.exists ID.jsonl', // the log's first line: no file to read yet
      'log woken',
    ])
    expect(lines().filter(l => l.outcome === 'woken').map(l => l.wake)).toEqual(['sent'])
    expect(w.submits.length).toBe(1)
  })
})

describe('the order at a request', () => {
  // One reading of the clock: a note with a reading of its own would be later than this window's own last request, and the session its own older copy (decide).
  test("a window's request: one clock read, this window's own time, then the session's note", LONG, async ($, on) => {
    const trace = { armed: false, calls: [] as string[] }
    world(tracing(on, trace))
    await start($)
    await sessionStart($, { source: 'startup' })
    trace.armed = true
    await request($)
    expect(trace.calls).toEqual(['clock.now', 'state.set lastStep', 'env.get CLAUDE_CONFIG_DIR', 'env.get HOME', 'fs.write ID.request'])
  })
})

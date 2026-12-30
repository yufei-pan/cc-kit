// The wiring, against the engine's own dispatcher and a mocked clock. This file: the ask (compact_when_done): the tool, the turn end, a compaction, a clear or a start that settles it; the reminder.
// The register tests are several files, one per subject, so that no one report outgrows the test kit's pipe; the world and the helpers they share are in
// fixtures/register-world.ts. Run: claude plugin test idle-compact
import { describe, expect, test } from 'claude-code/testing'
import {
  MIN,
  LONG,
  T0,
  ID,
  PROGRESS,
  OTHER_SESSION,
  ASKED,
  UNLESS,
  KIT_WORDS,
  sessionStart,
  world,
  start,
  request,
  clearSession,
  endConversation,
  resumeSession,
  resumeAndCatchUp,
  asks,
  HELD,
  ASK_RECORD,
  call,
  turnEnd,
  tline,
  transcriptOf,
  recordIn,
  OTHER_WOKEN,
  WOKEN,
} from './fixtures/register-world'
import type { World } from './fixtures/register-world'

const GO_ON = 'Not compacted. Go on with the next step now.'

describe('the ask: the tool', () => {
  test('is registered deferred at session.start in an interactive session', LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    expect(w.registered).toEqual([expect.objectContaining({ name: 'compact_when_done', isDeferred: true })])
    const spec = w.registered[0] as { description: string; inputSchema: { type: unknown; properties: Record<string, unknown>; required?: unknown } }
    expect(spec.inputSchema.type).toBe('object')
    expect(Object.keys(spec.inputSchema.properties)).toEqual(['progress'])
    expect(spec.inputSchema.properties.progress).toMatchObject({ type: 'string' })
    expect(spec.inputSchema.required).toBeUndefined() // a call that names it `path` still reaches the mod
  })

  test('its description tells the agent not to call it in a turn that ends on a question to the person', LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    const { description } = w.registered[0] as { description: string }
    expect(description).toContain('Do not call it in a turn that ends waiting for the person')
    expect(description).toContain('you would answer your own question')
  })

  test('is not registered in a session nobody is at (-p, the SDK)', LONG, async ($, on) => {
    const { w } = world(on)
    await start($, false)
    expect(w.registered).toEqual([])
  })

  test('accepts: the ask is written, and the answer says what happens next', LONG, async ($, on) => {
    const { w, lines } = world(on)
    await start($)
    const answer = await call($)
    expect(answer).toBe(
      'Accepted: this session compacts when this turn ends. End your turn now. A prompt from this plugin will then wake ' +
        `you to read ${PROGRESS} whole and go on with the next step.`,
    )
    expect(w.order).toEqual([`ask ${ASKED}`])
    expect(w.calls.compact ?? 0).toBe(0) // nothing yet: the turn is still running
    expect(lines()).toEqual([]) // an accept leaves no line; its compaction does
  })

  test('`path` is accepted as the same key', LONG, async ($, on) => {
    const { w } = world(on)
    await start($)
    expect(await call($, { path: PROGRESS })).toMatch(/^Accepted: /)
    expect(w.order).toEqual([`ask ${ASKED}`])
  })

  test('a second ask in the turn replaces the first', LONG, async ($, on) => {
    const { w, clock } = world(on)
    const OTHER = '/work/other/progress.md'
    w.kinds.set(OTHER, 'file')
    await start($)
    await call($)
    await call($, { progress: OTHER })
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1)
    expect(w.submits.map(s => s.text)).toEqual([expect.stringContaining(`Read ${OTHER} whole`)])
  })

  test('the threshold is the idle one, CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS', LONG, async ($, on) => {
    const { lines } = world(on, { tokens: 120_000 }, { HOME: '/home/someone', CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS: '100000' })
    await start($)
    expect(await call($)).toMatch(/^Accepted: /)
    expect(lines()).toEqual([])
  })

  test('the threshold in a refusal is the one in force: its words and its line carry it', LONG, async ($, on) => {
    const { w, lines } = world(on, { tokens: 120_000 }, { HOME: '/home/someone', CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS: '150000' })
    await start($)
    expect(await call($)).toContain('the context is 120000 tokens, under the 150000 from which this session can be compacted at its ask.')
    w.tokens = undefined
    expect(await call($)).toContain('which counts as under the 150000 from which this session can be compacted at its ask.')
    expect(lines().map(line => [line.code, line.detail])).toEqual([
      ['small', '120000 < 150000'],
      ['small', 'no figure < 150000'],
    ])
  })

  // A threshold raised above 200K moves only where idle compaction starts: an ask is taken from 200K (decide.ts, coldBelow), and a
  // refusal names that floor, not the threshold.
  const RAISED = { HOME: '/home/someone', CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS: '400000' }
  test('under a raised threshold (400000) an ask is taken from 200K: at 300K it is accepted, and compacted at the turn end', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { tokens: 300_000 }, RAISED)
    await start($)
    expect(await call($)).toMatch(/^Accepted: /)
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1)
    expect(asks(lines()).map(line => line.outcome)).toEqual(['ask-compacted'])
  })
  test('under a raised threshold (400000) the refusal names the floor, 200000, in its words and its line', LONG, async ($, on) => {
    const { w, lines } = world(on, { tokens: 199_999 }, RAISED)
    await start($)
    expect(await call($)).toContain('the context is 199999 tokens, under the 200000 from which this session can be compacted at its ask.')
    w.tokens = 200_000
    expect(await call($)).toMatch(/^Accepted: /)
    expect(lines().map(line => [line.code, line.detail])).toEqual([['small', '199999 < 200000']])
  })

  const refusals: [string, Partial<World>, Record<string, unknown>, string, string, unknown][] = [
    [
      'a subagent',
      {},
      { progress: PROGRESS, agentId: 'agent-1' },
      'subagent',
      'Refused (subagent): only the main session can ask for a compaction; finish your task and hand back to it.',
      'agent-1',
    ],
    [
      'no path at all',
      {},
      {},
      'path',
      `Refused (path): got no "progress", which is not the absolute path of an existing file. Bring the project's progress file up to date first, then pass its absolute path as "progress".`,
      'no "progress"',
    ],
    ['a relative path', {}, { progress: 'docs/progress.md' }, 'path', 'Refused (path): got "docs/progress.md", which is not', '"docs/progress.md"'],
    ['a path to nothing', {}, { progress: '/work/proj/docs/gone.md' }, 'path', 'Refused (path): got "/work/proj/docs/gone.md", which', '"/work/proj/docs/gone.md"'],
    ['a path to a folder', { kinds: new Map([['/work/proj/docs', 'dir']]) }, { progress: '/work/proj/docs' }, 'path', 'Refused (path): got "/work/proj/docs", which', '"/work/proj/docs"'],
    // $.fs.stat's third kind: what is neither a file nor a folder (a link that leads nowhere, a socket)
    ['a path that is neither a file nor a folder', { kinds: new Map([['/work/proj/docs/link', 'other']]) }, { progress: '/work/proj/docs/link' }, 'path', 'Refused (path): got "/work/proj/docs/link", which', '"/work/proj/docs/link"'],
    ['a path that is not a string', {}, { progress: 7 }, 'path', 'Refused (path): got 7, which is not', '7'],
    ['a held session', HELD, { progress: PROGRESS }, 'held', "Refused (held): the person asked to keep this session's context (compact-hold).", null],
    [
      'compact-hold not answering',
      { hold: { exitCode: 1, stdout: '' } },
      { progress: PROGRESS },
      'hold-unknown',
      "Refused (hold-unknown): compact-hold didn't answer, so it can't tell whether the person asked to keep this session's context, and leaves it alone.",
      null,
    ],
    [
      'a context under the threshold',
      { tokens: 199_999 },
      { progress: PROGRESS },
      'small',
      'Refused (small): the context is 199999 tokens, under the 200000 from which this session can be compacted at its ask.',
      '199999 < 200000',
    ],
    [
      'no context figure',
      { tokens: undefined },
      { progress: PROGRESS },
      'small',
      "Refused (small): the context's size is not known (as right after a compaction), which counts as under the 200000 from which this session can be compacted at its ask.",
      'no figure < 200000',
    ],
    [
      'a context size that cannot be read',
      { tokens: -1 },
      { progress: PROGRESS },
      'small',
      "Refused (small): the context's size is not known (as right after a compaction), which counts as under the 200000 from which this session can be compacted at its ask.",
      'no figure < 200000',
    ],
  ]
  for (const [name, over, input, code, words, detail] of refusals) {
    test(`refuses ${name} (${code}): the answer says why and to go on, the line says so, and no ask is written`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, over)
      await start($)
      const answer = await call($, input)
      expect(answer.startsWith(words)).toBe(true)
      expect(answer.endsWith(GO_ON)).toBe(true)
      expect(lines()).toEqual([{ at: new Date(T0).toISOString(), session: ID, outcome: 'ask-refused', code, detail }])
      expect(w.order).toEqual([]) // no ask
      await turnEnd($, clock)
      expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
    })
  }

  // A refusal's line costs only itself: the agent is still told why, and goes on, though its log line can't be written.
  test('a refusal whose line cannot be written still answers the call', LONG, async ($, on) => {
    const { w } = world(on, { ...HELD, failWrite: text => text.includes('ask-refused') })
    await start($)
    const answer = await call($)
    expect(answer.startsWith("Refused (held): the person asked to keep this session's context (compact-hold).")).toBe(true)
    expect(answer.endsWith(GO_ON)).toBe(true)
    expect(w.order).toEqual([]) // no ask
  })

  // holdOf reads the engine's id before its own try, so a failed read is not answered 'unknown' (the agent refused with "compact-hold didn't answer" though
  // compact-hold never ran, and nothing saying the read had failed): it fails the tool call (what the agent is shown then is seen only in the test kit, which
  // puts its own words there: not seen live), and the agent can call again: loud, as answerAsk's own read of the id is.
  test('the engine cannot answer the id at the accept (the hold\'s read): the tool call fails (in the test kit\'s own words), not a hold-unknown refusal; compact-hold is not asked, no ask is written', LONG, async ($, on) => {
    const { w, lines } = world(on)
    await start($)
    await sessionStart($, { source: 'startup' })
    w.idThrows = 1
    const answer = await call($).then(text => `answered: ${text}`, (error: unknown) => `failed: ${error instanceof Error ? error.message : String(error)}`)
    expect(answer).toBe('failed: no implementation for tool.call') // the call fails: the test kit skips the throwing hook and fails the call in its own words (the engine reports the hook's)
    expect([w.calls.hold ?? 0, w.order, lines().filter(l => l.outcome === 'ask-refused')]).toEqual([0, [], []])
    expect(await call($)).toMatch(/^Accepted: /) // the agent calls again, and the read answers
    expect(w.calls.hold).toBe(1)
  })

  test('the order: subagent, then the path, then the hold, then the size; nothing is read past the first that applies', LONG, async ($, on) => {
    const { w } = world(on, { ...HELD, tokens: 5_000 })
    await start($)
    expect(await call($, { progress: 'relative', agentId: 'agent-1' })).toMatch(/^Refused \(subagent\)/)
    expect(await call($, { progress: 'relative' })).toMatch(/^Refused \(path\)/)
    expect([w.calls.hold ?? 0, w.calls.usage ?? 0]).toEqual([0, 0])
    expect(await call($)).toMatch(/^Refused \(held\)/)
    expect([w.calls.hold, w.calls.usage ?? 0]).toEqual([1, 0])
    w.hold = { exitCode: 0, stdout: JSON.stringify({ session: ID, held: false }) }
    expect(await call($)).toMatch(/^Refused \(small\)/)
    expect([w.calls.hold, w.calls.usage]).toEqual([2, 1])
  })

  test('every ask-refused line carries all of its fields, null when empty', LONG, async ($, on) => {
    const { lines } = world(on, HELD)
    await start($)
    await call($)
    expect(Object.keys(lines()[0]).sort()).toEqual(['at', 'code', 'detail', 'outcome', 'session'])
  })
})

describe('the ask: the turn end', () => {
  test('the wake-ups, word for word: the file only when it was not read since the last compaction, and no claim that this one ran', LONG, () => {
    const rest =
      `Read ${PROGRESS} whole unless you have read it since your context was last compacted, then go on with the next step, unless the person's latest message says ` +
      'otherwise or you were waiting for their answer: then keep waiting.'
    expect(WOKEN).toBe(`This is the wake-up for the compaction you asked for (compact_when_done). ${rest}`)
    expect(OTHER_WOKEN).toBe(`The session was compacted, but not by the compact_when_done you asked for: the person or Claude Code compacted first, so that ask was dropped. ${rest}`)
  })

  // An ask keeps its compaction on the 5-minute cache: the agent wants its context shed, whatever the idle decision makes of the cache.
  test('compacts and wakes on the 5-minute cache as on any', LONG, async ($, on) => {
    const { w, clock } = world(on, { cacheTtl: '5m' })
    await start($)
    expect(await call($)).toMatch(/^Accepted: /)
    await turnEnd($, clock)
    expect([w.calls.compact, w.submits.map(s => s.text)]).toEqual([1, [WOKEN]])
  })

  const notRun = (why: string) =>
    `The compaction you asked for (compact_when_done) did not run: ${why}. The context is as it was. Go on with the ` +
    `next step, ${UNLESS}. Do not ask again before your next milestone.`

  test('compacts once, shows the line, wakes the agent, then logs', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { compactTakes: 12_345 })
    await start($)
    await call($)
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1)
    expect(w.submits).toEqual([]) // the compaction is running: no wake-up yet, nor a line
    await clock.advance(12_345)
    expect(w.notices).toEqual(["compacted at the agent's ask, 250K → 21K"])
    expect(w.submits).toEqual([{ text: WOKEN, origin: expect.anything(), notices: 1, logged: '' }]) // the line shown first, the log after
    expect((w.submits[0]?.origin as { asUser?: unknown }).asUser).toBeUndefined() // in the plugin's own framing
    expect(asks(lines())).toEqual([
      {
        at: new Date(T0 + 12_345).toISOString(),
        session: ID,
        outcome: 'ask-compacted',
        progress: PROGRESS,
        tokensBefore: 250_000,
        tokensAfter: 21_000,
        seconds: 12.3, // to a tenth
        wake: 'sent',
      },
    ])
    await turnEnd($, clock) // the wake-up's own turn
    await clock.advance(60 * MIN)
    expect([w.calls.compact, w.calls.submit]).toEqual([1, 1])
  })

  test('the compaction is told to keep the path', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await call($)
    await turnEnd($, clock)
    expect(w.instructions).toEqual([
      `The agent asked for this compaction itself, at a milestone, and goes on with its work right after it, beginning by reading ${PROGRESS} whole. Keep that path in the summary, and don't restate the file's rows: the agent reads the file.`,
    ])
  })

  test('the ask is gone from state before the compact call starts', LONG, async ($, on) => {
    const { w, clock } = world(on, { compactTakes: 60_000 })
    await start($)
    await call($)
    await turnEnd($, clock)
    expect(w.order).toEqual([`ask ${ASKED}`, 'ask null', 'compact']) // still compacting
  })

  test("a subagent's turn end does nothing: the ask waits for the main loop's", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await call($)
    await turnEnd($, clock, 'answer', 'agent-1')
    expect([w.calls.compact ?? 0, w.calls.hold ?? 0, w.calls.submit ?? 0]).toEqual([0, 1, 0]) // the one hold read is the call's
    expect(w.order).toEqual([`ask ${ASKED}`])
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1)
  })

  test('a turn end with no ask does nothing, and reads nothing but the state', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await turnEnd($, clock)
    expect([w.calls.compact ?? 0, w.calls.hold ?? 0, w.calls.submit ?? 0, w.calls.usage ?? 0]).toEqual([0, 0, 0, 0])
    expect(lines()).toEqual([])
  })

  test('an Esc before the turn ends takes the ask and stops: no compaction, no wake-up, no line', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await call($)
    await turnEnd($, clock, 'aborted')
    expect(w.order).toEqual([`ask ${ASKED}`, 'ask null'])
    expect([w.calls.compact ?? 0, w.calls.hold, w.calls.submit ?? 0]).toEqual([0, 1, 0])
    expect(lines()).toEqual([])
    await turnEnd($, clock) // the person's next turn: the ask is gone
    expect(w.calls.compact ?? 0).toBe(0)
  })

  // A /clear the person typed during the asking turn is queued behind it and runs within tens of milliseconds of its end,
  // around the mod's compaction call (seen live on 2.1.325, 2026-11-14). The person has taken over: nothing of this
  // ask may reach the new session. The session's id is what changes, so the ask carries the one it was made in.
  const CLEARED = (w: World) => (run: number) => {
    if (run === 2) w.session = OTHER_SESSION // the turn end's read of the hold: at the accept it was the first
  }

  test('a /clear that ran before the compaction: no compaction, no wake-up, no line, and the next turn end finds nothing', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await call($)
    w.afterHold = CLEARED(w)
    await turnEnd($, clock)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
    expect(w.order).toEqual([`ask ${ASKED}`, 'ask null'])
    expect([...w.files.keys()]).toEqual([]) // no line in this session's log nor in the new one's
    await turnEnd($, clock) // the new session's first turn end
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
  })

  // The test above hears no SessionStart (a reload), so it pins that path alone. This one pins the other: with the hook's last SessionStart still naming the
  // ask's conversation and no event since, the engine answering another id is not read as "cannot say" (conversationNow answers none, and switchSeen is false);
  // read so, the ask would be kept, its record written and left owed, and the agent woken with nothing compacted when that conversation ran again. Another id
  // voids the ask whether or not an event named it; only a failed read keeps it (register-switch.test.ts).
  test('the same with a SessionStart heard (the hook still names the ask\'s conversation, no event since): another id voids the ask: no compaction, no wake-up, no record', LONG, async ($, on) => {
    const { w, clock } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.afterHold = CLEARED(w)
    await turnEnd($, clock)
    await clock.advance(10_000)
    expect({ compact: w.calls.compact ?? 0, submits: w.submits.map(s => s.text), record: recordIn(w) }).toEqual({ compact: 0, submits: [], record: null })
  })

  test('and when the person resumes the ask\'s conversation back after it: nothing is woken or owed', LONG, async ($, on) => {
    const { w, clock } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    w.afterHold = CLEARED(w)
    await turnEnd($, clock)
    await clock.advance(10_000)
    await resumeAndCatchUp($, w, ID)
    await clock.advance(2 * MIN)
    expect({ submits: w.submits.map(s => s.text), compact: w.calls.compact ?? 0, record: recordIn(w) }).toEqual({ submits: [], compact: 0, record: null })
  })

  test('a /clear that ran while the hold was asked, with a hold set: not even the not-compacted wake-up', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await call($)
    w.hold = HELD.hold
    w.afterHold = CLEARED(w)
    await turnEnd($, clock)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
    expect([...w.files.keys()]).toEqual([])
  })

  test("a /clear during the compaction, seen by the wake-up: the wake-up is not sent, the line is not written, and the clear's SessionStart settles the record", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await call($)
    // The record as the /clear's own SessionStart left it, read before the compaction returns: a mutant that settled it later (queued on the
    // flight, after the compaction's path had gone by) would pass a test that read the file only at the end.
    let settledAtClear: unknown = 'not run'
    w.insideCompact = async () => {
      await clearSession($, w) // the /clear queued behind the turn runs as the engine runs it: session.end, the new id, SessionStart (clear)
      settledAtClear = recordIn(w)?.settled ?? null
    }
    await turnEnd($, clock)
    expect(settledAtClear).toEqual(expect.any(Number))
    expect([w.calls.compact, w.calls.submit ?? 0]).toEqual([1, 0])
    // No log line; the ask's record (written before the compaction) is settled by the /clear's SessionStart (noteSession): the person's /clear answered it.
    expect([...w.files.keys()]).toEqual([ASK_RECORD])
    expect(JSON.parse(w.files.get(ASK_RECORD) as string)).toMatchObject({ session: ID, why: 'compacted', settled: expect.any(Number) })
  })

  // What a switch does to the ask before and once the asked compaction has returned: askedTurnEnd's docstring (register.ts). These two pin an in-process
  // /resume once it has returned, and one inside its call: the record stays open, owed again if that conversation is resumed back; a /clear's (above).
  test('an in-process /resume as the asked compaction ends leaves the conversation left with its record open and no wake-up sent into the resumed one, though the engine has not caught up', LONG, async ($, on) => {
    // The resume lands in the decision's first read, 50 ms after the compaction, with the engine still answering ID for 200 ms (2.1.333: 14 to 249 ms,
    // upper bounds), as a /resume queued behind the compaction runs: with an id caught up at once, a check that only read the engine's id would
    // pass too (the wake-up sent into the resumed conversation).
    const { w, clock } = world(on, { compactTakes: 10_000, recordTakes: 100 })
    await start($)
    await sessionStart($, { source: 'startup' })
    await call($)
    void clock.sleep(10_050).then(async () => {
      await resumeSession($, w, OTHER_SESSION)
      void clock.sleep(200).then(() => void (w.session = OTHER_SESSION))
    })
    await turnEnd($, clock)
    await clock.advance(11_000)
    expect(w.session).toBe(OTHER_SESSION)
    expect([w.calls.compact, w.calls.submit ?? 0]).toEqual([1, 0])
    expect(JSON.parse(w.files.get(ASK_RECORD) as string)).toMatchObject({ session: ID, why: 'compacted' })
    expect(JSON.parse(w.files.get(ASK_RECORD) as string).settled).toBeUndefined()
  })

  test("an in-process /resume inside the asked compaction's own call, resumed back: the wake-up owed is sent at the next tick", LONG, async ($, on) => {
    const { w, clock } = world(on, { transcript: transcriptOf(tline(T0 - MIN)) }) // no request after the record: it is owed
    await start($)
    await call($)
    w.insideCompact = async () => {
      await resumeAndCatchUp($, w, OTHER_SESSION)
    }
    await turnEnd($, clock)
    w.insideCompact = undefined
    // The resumed-back conversation's own SessionStart, with the engine's id already ID, wakes nothing: the wake-up is the next
    // tick's. (The id is caught up before the hook: caught up after it, a wake-up at the hook itself would pass.)
    await endConversation($, w, 'resume', OTHER_SESSION)
    w.session = ID
    await sessionStart($, { source: 'resume', session_id: ID })
    expect(w.calls.submit ?? 0).toBe(0)
    await clock.advance(1 * MIN)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
  })

  const foreign: [string, Record<string, unknown>][] = [
    ['another session made', { progress: PROGRESS, session: OTHER_SESSION }],
    ['names no session', { progress: PROGRESS }],
  ]
  for (const [who, ask] of foreign) {
    test(`an ask that ${who}, left in $.state, is dropped at the turn end: nothing is done for it`, LONG, async ($, on) => {
      const { w, clock } = world(on)
      w.stale.ask = ask
      await start($)
      await turnEnd($, clock)
      expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
      expect(w.order).toEqual(['ask null'])
      expect([...w.files.keys()]).toEqual([])
    })
  }

  test('a turn that ended on an API error still compacts and wakes the agent', LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await call($)
    await turnEnd($, clock, 'error')
    expect(w.calls.compact).toBe(1)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
  })

  const holds: [string, Partial<World>['hold'], string, string][] = [
    ['a hold set after the accept', HELD.hold, 'held', "the person asked to keep this session's context (compact-hold)"],
    [
      'compact-hold not answering at the turn end',
      { exitCode: 1, stdout: '' },
      'hold-unknown',
      "compact-hold didn't answer, so it couldn't tell whether the person asked to keep this session's context, and left it alone",
    ],
  ]
  for (const [name, hold, reason, why] of holds) {
    test(`${name}: no compaction, and the not-compacted wake-up says why`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await start($)
      await call($)
      w.hold = hold as World['hold']
      await turnEnd($, clock)
      expect(w.calls.compact ?? 0).toBe(0)
      expect(w.calls.hold).toBe(2) // at the call, and again at the turn end
      expect(w.submits.map(s => s.text)).toEqual([notRun(why)])
      expect(asks(lines())).toEqual([
        { at: new Date(T0).toISOString(), session: ID, outcome: 'ask-skipped', progress: PROGRESS, reason, detail: null, wake: 'sent' },
      ])
    })
  }

  // The ask is taken before the hold is asked: a held turn end that left it in $.state would
  // compact at the next turn end, once the hold is gone, though the agent was told at the held one that nothing was compacted.
  for (const [name, hold] of holds) {
    test(`${name}: the ask is taken all the same, so a later turn end, with the hold gone, compacts nothing`, LONG, async ($, on) => {
      const { w, clock } = world(on)
      await start($)
      await call($)
      w.hold = hold as World['hold']
      await turnEnd($, clock)
      expect(w.order).toEqual([`ask ${ASKED}`, 'ask null', 'submit']) // taken at the held turn end, not left for the next; then the not-compacted wake-up
      w.hold = { exitCode: 0, stdout: JSON.stringify({ session: ID, held: false }) }
      await turnEnd($, clock)
      expect([w.calls.compact ?? 0, w.calls.submit]).toEqual([0, 1]) // nothing more: no compaction, no second wake-up
    })
  }

  test('a PreCompact hook that says no: the not-compacted wake-up, with its reason', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { compactSkip: 'held by a hook' })
    await start($)
    await call($)
    await turnEnd($, clock)
    expect(w.submits.map(s => s.text)).toEqual([notRun('a PreCompact hook said no (held by a hook)')])
    expect(asks(lines()).map(line => [line.outcome, line.reason, line.detail, line.wake])).toEqual([['ask-skipped', 'blocked', 'held by a hook', 'sent']])
    expect(w.notices).toEqual([])
  })

  // THE GAP: the test kit hands the mod its own words in place of a thrown text (a throwing hook is skipped, and what the mod
  // catches is "test: next() passed an argument with messages that are not a list"; a `{ deny }` is refused the same way, and
  // the test kit has no turn that could be running), so `afterThrow` reads every throw here as `refused`. So this file cannot
  // reach the two other branches of askedTurnEnd's catch: the ask put back when a turn of the person's holds the conversation
  // (the `$.state.set(ASK, ask)` there) and the Esc's settle (`settleRecord`, no wake-up). Delete either and every test the
  // test kit runs still passes. What pins them: afterThrow's own tests with the engine's exact
  // words (decide.test.ts), which read the words only, and live runs: the busy put-back in live trials on 2.1.333, 2026-12-01 (a
  // /resume or /clear typed into the asking turn, queued behind it: five busy refusals); an Esc during the
  // compaction: the settle that follows it has no live run.
  // The same for the try around `$.ui.log` (the notice): the call returns void and the test kit skips a hook of the test's that
  // throws, so no test can make it throw, and one that tried passed with the try deleted. The try is for a synchronous throw
  // the test kit can't produce (an environment unloaded by a hot reload, say), and costs four lines.
  test("a compaction that throws: the not-compacted wake-up and the line carry what the mod caught, unchanged (the test kit's words here, Claude Code's live)", LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { compactThrows: 1 })
    await start($)
    await call($)
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1)
    const [line] = asks(lines())
    expect([line.outcome, line.reason, line.wake]).toEqual(['ask-skipped', 'refused', 'sent'])
    expect(line.detail).toBe(KIT_WORDS) // what the mod caught, unchanged, not a text of its own
    expect(w.submits.map(s => s.text)).toEqual([notRun(`Claude Code refused it (${KIT_WORDS})`)])
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1) // not tried again
  })

  test('a log that cannot be written still wakes the agent', LONG, async ($, on) => {
    const { w, clock } = world(on, { failWrite: text => text.includes('ask-compacted') })
    await start($)
    await call($)
    await turnEnd($, clock)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
  })

  const unsent: [string, World['submit'], unknown][] = [
    ['dropped', { drop: 'the session was stopped and nobody has sent input since' }, 'the session was stopped and nobody has sent input since'],
    ['whose submit throws', 'throw', expect.stringContaining('prompt.submit')], // the test kit's words in place of the thrown text: never 'sent'
  ]
  for (const [name, submit, wake] of unsent) {
    test(`a wake-up ${name} is logged, and nothing more is sent`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on, { submit })
      await start($)
      await call($)
      await turnEnd($, clock)
      expect(w.calls.submit).toBe(1)
      expect(asks(lines()).map(line => [line.outcome, line.wake])).toEqual([['ask-compacted', wake]])
      await turnEnd($, clock)
      await clock.advance(60 * MIN)
      expect(w.calls.submit).toBe(1)
    })
  }

  test('an ask in $.state from before a reload is taken at the next turn end', LONG, async ($, on) => {
    const { w, clock } = world(on)
    w.stale.ask = { progress: PROGRESS, session: ID }
    await start($)
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
  })

  test('nothing happens at a turn end in a session nobody is at, whatever $.state holds', LONG, async ($, on) => {
    const { w, clock } = world(on)
    w.stale.ask = { progress: PROGRESS, session: ID }
    await start($, false)
    await turnEnd($, clock)
    expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
  })

  test('every ask-compacted and ask-skipped line carries all of its fields, null when empty', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await call($)
    await turnEnd($, clock) // compacted
    w.tokens = 250_000
    await call($)
    w.hold = HELD.hold // set after the accept
    await turnEnd($, clock) // skipped
    const [compacted, skipped] = asks(lines())
    expect(Object.keys(compacted).sort()).toEqual(['at', 'outcome', 'progress', 'seconds', 'session', 'tokensAfter', 'tokensBefore', 'wake'])
    expect(Object.keys(skipped).sort()).toEqual(['at', 'detail', 'outcome', 'progress', 'reason', 'session', 'wake'])
  })

  test('the idle decision is untouched: a stretch after an asked compaction is decided as any other', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await request($)
    await call($)
    await turnEnd($, clock)
    w.tokens = 250_000 // the context grew again
    await request($) // the wake-up's request
    await turnEnd($, clock)
    await clock.advance(56 * MIN)
    expect(w.calls.compact).toBe(2)
    expect(lines().map(line => line.outcome)).toEqual(['ask-compacted', 'compacted'])
  })
})

describe('the ask: a compaction, a clear or a start settles it', () => {
  // A pending ask is taken by the main session's next SessionStart, whoever compacted: the person's /compact, which found the
  // ask put back as busy, or Claude Code's own compaction inside the asking turn. Without it the ask would outlive that
  // compaction, and a later turn end would compact again.

  test('a compaction by another hand: one wake-up, one line, and the next turn end does nothing', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await call($)
    await sessionStart($, { source: 'compact' })
    await clock.settle()
    expect(w.submits.map(s => s.text)).toEqual([OTHER_WOKEN])
    expect((w.submits[0]?.origin as { asUser?: unknown }).asUser).toBeUndefined() // in the plugin's own framing
    expect(asks(lines())).toEqual([
      { at: new Date(T0).toISOString(), session: ID, outcome: 'ask-skipped', progress: PROGRESS, reason: 'other-compaction', detail: null, wake: 'sent' },
    ])
    // The ask is cleared and one wake-up goes out. Not the order of the two: the wake-up is detached and the test kit's hooks run
    // as the call arrives, so calling it before clearing the ask prints the same list (a mutation doing so passes).
    expect(w.order).toEqual([`ask ${ASKED}`, 'ask null', 'submit'])
    await turnEnd($, clock) // the asking turn ends (an auto-compaction inside it), or the person's next one
    await clock.advance(60 * MIN)
    expect([w.calls.compact ?? 0, w.calls.submit]).toEqual([0, 1])
  })

  test('the wake-up does not hold the SessionStart: it queues behind the running turn the hook can be inside of', LONG, async ($, on) => {
    // Awaited in the hook, a submit that waits for the turn to end would hold the compaction, which the turn waits on.
    let release!: () => void
    const { w, clock, lines } = world(on, { submitWaits: new Promise<void>(resolve => (release = resolve)) })
    await start($)
    await call($)
    await sessionStart($, { source: 'compact' }) // resolves while the wake-up still waits
    await clock.settle()
    expect(w.calls.submit).toBe(1)
    expect(asks(lines())).toEqual([]) // the line comes after the wake-up
    release()
    await clock.settle()
    expect(asks(lines()).map(line => [line.reason, line.wake])).toEqual([['other-compaction', 'sent']])
  })

  for (const source of ['clear', 'startup', 'resume', 'fork'] as const) {
    test(`a ${source}: the ask is dropped without a word, and the next turn end does nothing`, LONG, async ($, on) => {
      const { w, clock, lines } = world(on)
      await start($)
      await call($)
      await sessionStart($, { source })
      await clock.settle()
      expect(w.order).toEqual([`ask ${ASKED}`, 'ask null'])
      expect([w.calls.submit ?? 0, w.notices.length]).toEqual([0, 0])
      expect(lines()).toEqual([])
      await turnEnd($, clock)
      expect([w.calls.compact ?? 0, w.calls.submit ?? 0]).toEqual([0, 0])
    })
  }

  test('the mod\'s own compaction has taken its ask, so its SessionStart finds none: exactly one wake-up', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await call($) // the fake raises the compaction's SessionStart, as the engine does after the boundary
    await turnEnd($, clock)
    expect(w.calls.compact).toBe(1)
    expect(w.submits.map(s => s.text)).toEqual([WOKEN])
    expect(asks(lines()).map(line => line.outcome)).toEqual(['ask-compacted'])
    expect(w.order).toEqual([`ask ${ASKED}`, 'ask null', 'compact', 'submit'])
  })

  // Whatever the source: a subagent's own start (it has one every time it runs) is not the main session's, and settling the ask
  // there would drop it while the agent that asked is still waiting for its turn to end.
  for (const source of ['compact', 'startup', 'clear', 'resume', 'fork'] as const) {
    test(`a subagent's ${source} leaves the ask alone: the main loop's turn end still compacts`, LONG, async ($, on) => {
      const { w, clock } = world(on)
      await start($)
      await call($)
      await sessionStart($, { source, agent_id: 'agent-1', agent_type: 'general-purpose' })
      await clock.settle()
      expect([w.calls.submit ?? 0, w.calls.compact ?? 0]).toEqual([0, 0])
      expect(w.order).toEqual([`ask ${ASKED}`])
      await turnEnd($, clock)
      expect([w.calls.compact, w.calls.submit]).toEqual([1, 1])
    })
  }

  test('with no ask pending, a SessionStart writes and sends nothing', LONG, async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await sessionStart($, { source: 'compact' })
    await clock.settle()
    expect([w.order, w.calls.submit ?? 0, lines()]).toEqual([[], 0, []])
  })

  test('in a session nobody is at, an ask left in $.state is not touched', LONG, async ($, on) => {
    const { w, clock } = world(on)
    w.stale.ask = { progress: PROGRESS, session: ID }
    await start($, false)
    await sessionStart($, { source: 'compact' })
    await clock.settle()
    expect([w.order, w.calls.submit ?? 0]).toEqual([[], 0])
  })

  // The id answered by the engine is another than the ask's when a compaction settles it (the id alone: no /clear's own events here, which empty
  // $.state first and end the ask at settleAsk's first read): the settle's own session check (an early exit) sees it, so nothing is recorded or sent (the
  // wake-up's own gate is pinned in register-switch.test.ts, by its tests of acts across a switch and by its describe of the gate).
  test("an ask left in $.state that carries the id of another session than the one running now: a compaction does not wake it, and nothing is sent, recorded or logged", LONG, async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await call($)
    w.session = OTHER_SESSION
    await sessionStart($, { source: 'compact' })
    await clock.settle()
    expect(w.order).toEqual([`ask ${ASKED}`, 'ask null'])
    expect(w.calls.submit ?? 0).toBe(0)
    expect([...w.files.keys()]).toEqual([])
  })

  test('a wake-up that is dropped is logged, and nothing more is sent', LONG, async ($, on) => {
    const { w, clock, lines } = world(on, { submit: { drop: 'the session was stopped and nobody has sent input since' } })
    await start($)
    await call($)
    await sessionStart($, { source: 'compact' })
    await clock.settle()
    expect(asks(lines()).map(line => [line.reason, line.wake])).toEqual([['other-compaction', 'the session was stopped and nobody has sent input since']])
    expect(w.calls.submit).toBe(1)
    await turnEnd($, clock) // the next turn end: the ask was taken, so no compaction and no second wake-up
    await clock.advance(60 * MIN)
    expect([w.calls.compact ?? 0, w.calls.submit]).toEqual([0, 1])
  })

  test('a log that cannot be written still wakes the agent', LONG, async ($, on) => {
    const { w, clock } = world(on, { failWrite: text => text.includes('other-compaction') })
    await start($)
    await call($)
    await sessionStart($, { source: 'compact' })
    await clock.settle()
    expect(w.submits.map(s => s.text)).toEqual([OTHER_WOKEN])
  })
})

describe('the reminder', () => {
  const AFTER_COMPACT =
    'A compaction just ran. Before any other work, read the progress file of the project you are working on whole (the ' +
    'one the summary names, or the one your instructions or memory name), and never rebuild the list of open work from the summary.'
  const AFTER_START =
    `This session has just started, been cleared, or been resumed (${new Date(T0).toISOString()}): if your instructions or memory name a progress file for the ` +
    "project you are working on, read it whole before continuing that project's work."

  test('after a compaction: read the progress file, and never rebuild the open work from the summary', LONG, async ($, on) => {
    world(on)
    await start($)
    expect(await sessionStart($, { source: 'compact' })).toEqual({ additionalContext: [AFTER_COMPACT] })
  })

  for (const source of ['clear', 'resume', 'startup', 'fork'] as const) {
    test(`after a ${source}: read the progress file before continuing`, LONG, async ($, on) => {
      world(on)
      await start($)
      expect(await sessionStart($, { source })).toEqual({ additionalContext: [AFTER_START] })
    })
  }

  // Claude Code drops a hook's line that the conversation already holds, so a line that never changed came at one start of a conversation and at none after it.
  test('two starts of one conversation get two different lines, each with its own time', LONG, async ($, on) => {
    const { clock } = world(on)
    await start($)
    const lines = [await sessionStart($, { source: 'startup' })]
    await clock.advance(1_000)
    lines.push(await sessionStart($, { source: 'resume' }))
    expect(lines).toEqual([{ additionalContext: [AFTER_START] }, { additionalContext: [AFTER_START.replace(new Date(T0).toISOString(), new Date(T0 + 1_000).toISOString())] }])
  })

  test("comes after what the person's own SessionStart hooks add, which stays", LONG, async ($, on) => {
    world(on, { settingsContext: ['from a settings hook'] })
    await start($)
    expect(await sessionStart($, { source: 'clear' })).toEqual({ additionalContext: ['from a settings hook', AFTER_START] })
  })

  // Every combination: main session or subagent, someone at it or headless (-p, the SDK), a compaction or another source.
  // A compaction gets the line in a headless run too (a long one compacts at the limit); a headless start, clear or resume
  // gets none (every one-shot script would carry it); a subagent gets none, whichever.
  const sources = ['compact', 'startup', 'clear', 'resume', 'fork'] as const
  for (const source of sources) {
    for (const isInteractive of [true, false]) {
      for (const isSubagent of [false, true]) {
        const line = source === 'compact' ? AFTER_COMPACT : AFTER_START
        const gets = !isSubagent && (isInteractive || source === 'compact')
        const who = `${isSubagent ? "a subagent's" : "the main session's"} ${source}, ${isInteractive ? 'someone at it' : 'headless'}`
        test(`${who}: ${gets ? 'the line' : 'nothing added'}`, LONG, async ($, on) => {
          world(on, { settingsContext: ['from a settings hook'] })
          await start($, isInteractive)
          const answer = await sessionStart($, { source, ...(isSubagent ? { agent_id: 'agent-1', agent_type: 'general-purpose' } : {}) })
          expect(answer).toEqual({ additionalContext: gets ? ['from a settings hook', line] : ['from a settings hook'] })
        })
      }
    }
  }

  test('headless, with no context from settings hooks: a compaction still gets the line, a start the empty answer', LONG, async ($, on) => {
    world(on)
    await start($, false)
    expect(await sessionStart($, { source: 'compact' })).toEqual({ additionalContext: [AFTER_COMPACT] })
    expect(await sessionStart($, { source: 'startup' })).toEqual({})
  })

  // Claude Code raises SessionStart beside session.start, whose handler sets the heartbeat; under load it can come first, so the hook asks the variable Claude Code sets for its programs. No session.start comes first here.
  const early: [string, World['hookEnv'], boolean][] = [
    ['with someone at it', { CLAUDE_CODE_SESSION_ATTENDED: '1' }, true],
    ['headless', { CLAUDE_CODE_SESSION_ATTENDED: '0' }, false],
    ['of a Claude Code that does not say', {}, false],
    ['whose environment is refused', 'throw', false],
  ]
  for (const [who, hookEnv, gets] of early) {
    test(`a start before the mod's session.start handler has run, ${who}: ${gets ? 'the line' : 'nothing'}`, LONG, async ($, on) => {
      world(on, { hookEnv })
      for (const source of ['startup', 'resume'] as const) expect(await sessionStart($, { source })).toEqual(gets ? { additionalContext: [AFTER_START] } : {})
    })
  }
})

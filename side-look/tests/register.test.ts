// The wiring, against the engine's own dispatcher and a mocked clock: when a look starts, its line, the waiting note and
// its three ways to the agent, and the tool. The hooks a test registers sit beneath the mod and stand for the engine.
// Run: claude plugin test side-look
import { describe, expect, mock, test } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { ModelCompleteResult, ModelUsage, On } from 'claude-code'

import { deliveryText, lookPrompt, nearLimitText } from '../hooks/look'

const T0 = 1_800_000_000_000
const ID = 'a1b2c3d4-1111-2222-3333-444444444444'
/** Another session: what `$.session.id()` answers after a /clear. */
const OTHER = 'bbbbbbbb-5555-6666-7777-888888888888'
const HOME = '/home/someone'
const DIR = `${HOME}/.claude/side-look`
const fileFor = (session: string, dir = DIR) => `${dir}/${session}.jsonl`
const FILE = fileFor(ID)
const TOOL = 'mcp__side-look__answer_side_note'
/** errors.log's append, as the mod gives it: the folder is $1, the line comes on stdin. */
const APPEND = ['/bin/sh', '-c', 'mkdir -p -- "$1" && cat >> "$1/errors.log"', 'side-look', DIR]
const MODEL = 'claude-opus-5-5'
/** What a look of a long session costs: the context read from the cache, our prompt and the reply new. */
const USAGE: ModelUsage = { input_tokens: 312, output_tokens: 41, cache_read_input_tokens: 284_120, cache_creation_input_tokens: 0 }
const replyOf = (text: string): ModelCompleteResult => ({ isAnswered: true, text, usage: USAGE, model: MODEL })
const NONE = replyOf('none')
const NOTE_TEXT = 'the test named in the plan checks the parser, not the writer.'
const NOTE = replyOf(`note: ${NOTE_TEXT}`)
/**
 * What the mod catches when a fake throws, in Claude Code's test kit: the test kit skips a throwing hook and, with nothing beneath it,
 * hands the mod these words in its place, whatever the fake threw. So a test pins that the words the mod caught reach
 * the line unchanged, not which text the engine throws.
 */
const kitWords = (event: string) => `no implementation for ${event}`

type World = {
  env: Record<string, string> // what $.env.get answers from (a variable not listed is unset)
  session: string // what $.session.id() answers: a /clear changes it
  failId: boolean // $.session.id() throws
  cwd: string
  files: Map<string, string>
  failRead: (path: string) => boolean // a read that fails: the file is there but can't be read
  failSet: boolean // a $.state.set that fails
  left: number | undefined // the count found in $.state: an earlier load's, or one that a resume brought back
  counts: unknown[] // each count the mod set in $.state
  keeps: unknown[] // the `lasts` of each of those sets
  failStat: boolean // a stat that fails for another reason than a missing file
  failWrite: (path: string, text: string) => boolean // a write that fails: the disk is full, say
  writeTakes: number // how long a write takes on the mocked clock, in ms: two writes can then overlap
  readLag: number // how long a $.state.get's answer takes to arrive after the read, in ms: two paths can then read one moment
  reads: { at: number; found: boolean }[] // each $.state.get of the waiting note: when it was asked, and whether it found a note
  appended: { argv: readonly string[]; cwd: string | undefined; stdin: string | undefined }[] // each $.process.run: errors.log's appends
  // A look's request, a "fork" in these tests: the main conversation's last request again with a prompt after it.
  fork: ModelCompleteResult | 'throw' // what $.model.complete answers
  forkTakes: number // how long it runs on the mocked clock, in ms
  forks: Record<string, unknown>[] // what each was asked
  draft: string // the prompt box's text
  submit: 'sent' | { drop: string } | 'throw' // what $.prompt.submit answers
  submitWaits: Promise<void> | undefined // a submit that waits for this, as one queued behind a running turn does
  submits: { text: string; lines: string[]; entered: boolean }[] // each prompt submitted, with the file's kinds as they stood then, and whether it entered
  registered: Record<string, unknown>[] // each tool $.tool.register declared
  toolName: string | undefined // the full name $.tool.register answers; undefined: mcp__side-look__<name>
  batchContext: string[] | undefined // what the person's own PostToolBatch hooks add
  starts: boolean[] // each session.start that reached the hook beneath the mod (the engine's own and the person's other hooks): its isInteractive
}

/**
 * The engine beneath the mod: every call it makes is answered here. SIDE_LOOK_EVERY is 1 unless `env` says otherwise, so that
 * a look is due at each step a test asks for, whatever its index (but 0, a turn's first); the schedule's own tests take the
 * default.
 */
function world(on: On, over: Partial<World> = {}, env: Record<string, string> = { HOME }) {
  const w: World = {
    env: { SIDE_LOOK_EVERY: '1', ...env },
    session: ID,
    failId: false,
    cwd: '/work',
    files: new Map(),
    failRead: () => false,
    failSet: false,
    left: undefined,
    counts: [],
    keeps: [],
    failStat: false,
    failWrite: () => false,
    writeTakes: 0,
    readLag: 0,
    reads: [],
    appended: [],
    fork: NONE,
    forkTakes: 0,
    forks: [],
    draft: '',
    submit: 'sent',
    submitWaits: undefined,
    submits: [],
    registered: [],
    toolName: undefined,
    batchContext: undefined,
    starts: [],
    ...over,
  }
  const clock = mock.clock(on, { now: T0 })
  /** A session's file as lines (this session's, before any /clear, unless another is named): those that parse, as a reader takes them. */
  const linesOf = (path = FILE) =>
    (w.files.get(path) ?? '').split('\n').flatMap(line => {
      try {
        return [JSON.parse(line) as Record<string, unknown>]
      } catch {
        return []
      }
    })
  on('env.get', (_, e) => ({ value: w.env[e.name] }))
  on('session.start', (_, e) => {
    w.starts.push(e.isInteractive)
    return { cwd: e.cwd }
  })
  on('session.id', () => {
    if (w.failId) throw new Error('no session')
    return { value: w.session }
  })
  on('session.cwd', () => ({ value: w.cwd }))
  on('fs.stat', (_, e) => {
    if (w.failStat) return { deny: 'failed: EIO' }
    // a missing file, as the mod API's types promise it: a refusal that ends `failed: ENOENT`
    if (!w.files.has(e.path)) return { deny: 'failed: ENOENT' }
    return { value: { kind: 'file', size: 1, mtimeMs: 1, isLink: false, version: 1 } }
  })
  on('fs.read', (_, e) => {
    if (w.failRead(e.path)) throw new Error('EACCES')
    return { value: w.files.get(e.path) as string }
  })
  on('fs.write', async (_, e) => {
    if (w.writeTakes > 0) await clock.sleep(w.writeTakes)
    if (w.failWrite(e.path, e.text)) throw new Error('ENOSPC')
    w.files.set(e.path, e.text)
    return { value: undefined }
  })
  on('process.run', (_, e) => {
    // The session's folder is gone in every test's world, as a git worktree the session removed itself: a program starts in
    // that folder unless the call names one, and '/' is the only one here, so any other fails to start.
    if (e.init?.cwd !== '/') throw new Error(`ENOENT: no such file or directory, posix_spawn '${e.argv[0]}'`)
    w.appended.push({ argv: e.argv, cwd: e.init.cwd, stdin: e.init.stdin })
    return { value: { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  on('model.complete', async (_, e) => {
    w.forks.push({ ...e })
    if (w.forkTakes > 0) await clock.sleep(w.forkTakes)
    if (w.fork === 'throw') throw new Error('the fork broke')
    return { value: w.fork }
  })
  on('state.get', async (_, e, next) => {
    const read = await next(e) // the test kit's own state
    if (e.key === 'waiting') w.reads.push({ at: clock.now(), found: read.value?.value != null })
    if (w.readLag > 0) await clock.sleep(w.readLag)
    return e.key === 'counted' && read.value?.value === undefined ? { value: { value: w.left, version: 0 } } : read
  })
  on('state.set', (_, e, next) => {
    if (w.failSet) return { deny: 'failed: too big' }
    if (e.key === 'counted') {
      w.counts.push(e.value)
      w.keeps.push(e.lasts)
    }
    return next(e)
  })
  on('prompt.read', () => ({ value: { text: w.draft, cursor: w.draft.length } }))
  on('prompt.submit', async (_, e) => {
    await w.submitWaits
    w.submits.push({ text: e.text, lines: linesOf(FILE).map(line => line.kind as string), entered: w.submit === 'sent' })
    if (w.submit === 'throw') throw new Error('the queue broke')
    return w.submit === 'sent' ? { text: e.text, origin: e.origin } : w.submit
  })
  on('tool.register', (_, e) => {
    w.registered.push({ ...e })
    return { value: { tool: w.toolName ?? `mcp__side-look__${e.name}` } }
  })
  on('turn.start', (_, e) => ({ turnId: e.turnId }))
  on('turn.step', async function* (_, e) {
    return { turnId: e.turnId, index: e.index, answer: '', toolUses: [], stopReason: 'end_turn', usage: null }
  })
  on('turn.complete', (_, e) => ({ text: e.answer }))
  on('classic.SessionStart', () => ({}))
  on('classic.PostToolBatch', () => (w.batchContext === undefined ? {} : { additionalContext: w.batchContext }))
  /** errors.log's lines, as appended. */
  const errors = () => w.appended.map(a => JSON.parse((a.stdin ?? '').trimEnd()) as Record<string, unknown>)
  return { w, clock, lines: linesOf, errors }
}

async function start($: Engine, isInteractive = true) {
  await $.session.start({ cwd: '/work', surface: isInteractive ? 'terminal' : null, isInteractive })
}

/** One model request of a turn, its stream read to the end. */
async function step($: Engine, index: number, turnId = 't1', agentId?: string) {
  const stream = $.turn.step({ turnId, index, model: 'claude-opus-5-5', messageCount: 4, ...(agentId ? { agentId } : {}) })
  for await (const _ of stream) {
    // the response's pieces
  }
  await stream.result
}

/** A step, then whatever its hook left running, as far as it goes without the clock moving. */
async function stepSettled($: Engine, clock: { settle(): Promise<void> }, index: number, turnId = 't1', agentId?: string) {
  await step($, index, turnId, agentId)
  await clock.settle()
}

const kinds = (lines: Record<string, unknown>[]) => lines.map(line => line.kind)

/** The environment of a machine that sets nothing: one look per 150 requests. */
const DEFAULT = { HOME, SIDE_LOOK_EVERY: '' }

/** `turns` turns of `length` requests each, named `<name>1`, `<name>2`, ... */
async function turnsOf($: Engine, clock: { settle(): Promise<void> }, turns: number, length: number, name: string) {
  for (let turn = 1; turn <= turns; turn++) for (let index = 0; index < length; index++) await stepSettled($, clock, index, `${name}${turn}`)
}

const placesOf = (lines: Record<string, unknown>[]) => lines.map(({ turn, step, requests }) => ({ turn, step, requests }))

describe('when it looks', () => {
  test('one count over many short turns: turns of 4 requests get a look at the 150th request and the 300th', async ($, on) => {
    const { w, clock, lines } = world(on, {}, DEFAULT)
    await start($)
    await turnsOf($, clock, 37, 4, 'a') // 148 requests
    await stepSettled($, clock, 0, 'b1')
    expect(w.forks).toEqual([])
    await stepSettled($, clock, 1, 'b1')
    expect(placesOf(lines())).toEqual([{ turn: 'b1', step: 1, requests: 150 }])
    await stepSettled($, clock, 2, 'b1')
    await stepSettled($, clock, 3, 'b1')
    await turnsOf($, clock, 36, 4, 'c') // 152 and 144: 296
    await turnsOf($, clock, 1, 4, 'd')
    expect(placesOf(lines()).slice(1)).toEqual([{ turn: 'd1', step: 3, requests: 150 }])
    expect(w.forks.length).toBe(2)
  })

  test('the same count in one long turn: its 150th request (index 149) and its 300th', async ($, on) => {
    const { clock, lines } = world(on, {}, DEFAULT)
    await start($)
    await turnsOf($, clock, 1, 301, 't')
    expect(placesOf(lines())).toEqual([
      { turn: 't1', step: 149, requests: 150 },
      { turn: 't1', step: 299, requests: 150 },
    ])
  })

  test("a look that comes due at a turn's first request, or between turns, is taken at the next request that is not a turn's first", async ($, on) => {
    const { w, clock, lines } = world(on, {}, DEFAULT)
    await start($)
    await turnStart($, 'a1')
    await turnsOf($, clock, 1, 149, 'a')
    await turnEnd($, clock, 'answer', 'a1')
    for (const turn of ['b1', 'b2', 'b3']) {
      await turnStart($, turn)
      await stepSettled($, clock, 0, turn) // the 150th request, then two more: each a turn of its own
      await turnEnd($, clock, 'answer', turn)
    }
    await clock.advance(3_600_000)
    expect(w.forks).toEqual([])
    await turnStart($, 'c1')
    await stepSettled($, clock, 0, 'c1')
    expect(w.forks).toEqual([])
    await stepSettled($, clock, 1, 'c1')
    expect(placesOf(lines())).toEqual([{ turn: 'c1', step: 1, requests: 154 }])
  })

  // A reload loads the mod's code anew with $.state as the old load left it, and a resume or a fork brings the count back
  // into it (`lasts`): either way the mod finds a number there, as this test's own load does here, and goes on from it.
  test('the count goes on from what $.state holds: 100 there and 50 more make one look', async ($, on) => {
    const { w, clock, lines } = world(on, { left: 100 }, DEFAULT)
    await start($)
    await turnsOf($, clock, 7, 7, 'a')
    expect(w.forks).toEqual([])
    await stepSettled($, clock, 1, 'b1')
    expect(placesOf(lines())).toEqual([{ turn: 'b1', step: 1, requests: 150 }])
    await stepSettled($, clock, 2, 'b1')
    // what the next load would find: after the request before the look, at the look, and after the request that follows it
    expect(w.counts.slice(-3)).toEqual([149, 0, 1])
    // and what a resume would: every set keeps the count with the conversation, as one without would stop that
    expect([w.keeps.length, ...new Set(w.keeps)]).toEqual([w.counts.length, 'transcript'])
  })

  test('the count goes on over a compaction and a second session.start', async ($, on) => {
    const { clock, lines } = world(on, {}, DEFAULT)
    await start($)
    await turnsOf($, clock, 1, 100, 'a')
    await $.classic.SessionStart({ source: 'compact' })
    await start($)
    await turnsOf($, clock, 1, 60, 'b')
    expect(placesOf(lines())).toEqual([{ turn: 'b1', step: 49, requests: 150 }])
  })

  // It is the engine that starts a /clear without the count (`lasts`), not the mod: a new session id says nothing of it, as a
  // fork has a new id and the count of the conversation it came from.
  test('a new session id does not start the count over', async ($, on) => {
    const { w, clock, lines } = world(on, {}, DEFAULT)
    await start($)
    await turnsOf($, clock, 1, 100, 'a')
    w.session = OTHER
    await turnsOf($, clock, 1, 60, 'b')
    expect(lines()).toEqual([])
    expect(placesOf(lines(fileFor(OTHER)))).toEqual([{ turn: 'b1', step: 49, requests: 150 }])
  })

  test("a subagent's requests count for nothing", async ($, on) => {
    const { w, clock, lines } = world(on, {}, DEFAULT)
    await start($)
    await turnsOf($, clock, 1, 140, 'a')
    for (let index = 0; index < 30; index++) await stepSettled($, clock, index, 'agent-turn', 'agent-1')
    expect(w.forks).toEqual([])
    for (let index = 140; index < 151; index++) await stepSettled($, clock, index, 'a1')
    expect(placesOf(lines())).toEqual([{ turn: 'a1', step: 149, requests: 150 }])
  })

  test('a look that fails counts as one: the next comes 150 requests later, not at the next request', async ($, on) => {
    const { w, clock, lines } = world(on, { fork: 'throw' }, DEFAULT)
    await start($)
    await turnsOf($, clock, 1, 299, 'a')
    expect(lines().map(line => [line.kind, line.step])).toEqual([['failed', 149]])
    w.fork = NONE
    await stepSettled($, clock, 299, 'a1')
    expect(lines().map(line => [line.kind, line.step])).toEqual([['failed', 149], ['none', 299]])
  })

  test("so does one whose session file can't be read: the file is asked for once per 150 requests", async ($, on) => {
    const { w, clock, lines, errors } = world(on, { files: new Map([[FILE, '']]), failRead: () => true }, DEFAULT)
    await start($)
    await turnsOf($, clock, 1, 150, 'a')
    expect(errors().map(e => e.where)).toEqual(['look'])
    w.failRead = () => false
    await turnsOf($, clock, 1, 149, 'b')
    expect(w.forks).toEqual([])
    await stepSettled($, clock, 149, 'b1')
    expect(placesOf(lines())).toEqual([{ turn: 'b1', step: 149, requests: 150 }])
  })

  // Without its new start the count would stay at its mark, and every request after it would pay for a look.
  test("a count that can't be started over: no look, and one errors.log line", async ($, on) => {
    const { w, clock, lines, errors } = world(on)
    await start($)
    w.failSet = true
    for (const index of [1, 2, 3]) await stepSettled($, clock, index)
    expect([w.forks, lines()]).toEqual([[], []])
    expect(errors().map(e => e.where)).toEqual(['look'])
    w.failSet = false
    await stepSettled($, clock, 4)
    expect(placesOf(lines())).toEqual([{ turn: 't1', step: 4, requests: 1 }])
  })

  test("a look is one request, with the look's prompt", async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await stepSettled($, clock, 20)
    // the main conversation's own model, effort, system prompt and reply cap: none is named. A named model would take every
    // look off the session's prompt cache, onto a model the session does not run. Where `from` leaves the model out, a hook
    // reads the id that conversation runs on (the mod API's types): '' here, as the test kit has no conversation.
    expect(w.forks.map(({ from, prompt, model, effort, system, maxTokens }) => ({ from, prompt, model, named: [effort, system, maxTokens] }))).toEqual([
      { from: {}, prompt: lookPrompt([]), model: '', named: [undefined, undefined, undefined] },
    ])
  })

  // Claude Code then writes no transcript: a file of side-look's own would quote the session all the same.
  test('with CLAUDE_CODE_SKIP_PROMPT_HISTORY set: no look, no tool and no file; blank, it looks', async ($, on) => {
    const { w, clock } = world(on, { fork: NOTE }, { HOME, CLAUDE_CODE_SKIP_PROMPT_HISTORY: '1', SIDE_LOOK_EVERY: 'x' })
    await start($)
    await turnsOf($, clock, 1, 151, 't') // past the default, which holds where no setting is read
    expect([w.forks, w.registered, [...w.files.keys()], w.appended]).toEqual([[], [], [], []])
    w.env.CLAUDE_CODE_SKIP_PROMPT_HISTORY = ''
    w.env.SIDE_LOOK_EVERY = '1'
    await start($)
    await stepSettled($, clock, 20)
    expect(w.forks.length).toBe(1)
  })

  test('a session that is not interactive forks nothing and registers no tool', async ($, on) => {
    const { w, clock } = world(on)
    await start($, false)
    await turnsOf($, clock, 1, 151, 't')
    expect(w.forks).toEqual([])
    expect(w.registered).toEqual([])
  })

  // The mod's session.start must pass the event on: every other hook that starts a session (a keep-alive mod's, the person's own)
  // sits beneath it, and a mod that answered itself would stop them all. The cwd it answers is the bottom hook's.
  for (const isInteractive of [true, false]) {
    test(`${isInteractive ? 'an interactive' : 'a non-interactive'} session.start reaches the hooks beneath, once`, async ($, on) => {
      const { w } = world(on)
      await start($, isInteractive)
      expect(w.starts).toEqual([isInteractive])
    })
  }
})

describe('the guards', () => {
  test('two looks never run at once, whatever the turn: the next stays due, and is taken at the first request after the answer, with all that were counted', async ($, on) => {
    const { w, clock, lines } = world(on, { forkTakes: 60_000 })
    await start($)
    await stepSettled($, clock, 20, 't1')
    await stepSettled($, clock, 21, 't1')
    await stepSettled($, clock, 0, 't2')
    await stepSettled($, clock, 1, 't2')
    expect(w.forks.length).toBe(1)
    await clock.advance(60_000)
    expect(w.forks.length).toBe(1) // the answer starts none by itself
    await stepSettled($, clock, 2, 't2')
    await clock.advance(60_000)
    expect(w.forks.length).toBe(2)
    expect(placesOf(lines())).toEqual([
      { turn: 't1', step: 20, requests: 1 },
      { turn: 't2', step: 2, requests: 4 },
    ])
  })

  test('no look while a note of this session waits', async ($, on) => {
    const { w, clock, lines } = world(on, { fork: NOTE })
    await start($)
    await stepSettled($, clock, 20, 't1') // a note, placed: no batch and no turn end has delivered it
    await stepSettled($, clock, 60, 't1')
    await stepSettled($, clock, 20, 't2')
    expect(w.forks.length).toBe(1)
    expect(kinds(lines())).toEqual(['note'])
  })

  test("a look held back by a waiting note stays due: once the batch has delivered the note, the turn's next request takes it", async ($, on) => {
    const { w, clock, lines } = world(on, { fork: NOTE })
    await start($)
    await turnStart($)
    await stepSettled($, clock, 20) // a note, placed
    await stepSettled($, clock, 60) // blocked: the note waits
    expect(w.forks.length).toBe(1)
    expect((await batch($)).additionalContext).toEqual([TEXT]) // the batch delivers it
    await stepSettled($, clock, 100) // the same turn
    expect(w.forks.length).toBe(2)
    expect(lines().map(line => [line.kind, line.step ?? null, line.requests ?? null])).toEqual([
      ['note', 20, 1],
      ['delivered', null, null],
      ['note', 100, 2],
    ])
  })

  test('a waiting note of another session (before a /clear) blocks nothing', async ($, on) => {
    const { w, clock } = world(on, { fork: NOTE })
    await start($)
    await stepSettled($, clock, 20, 't1') // placed for ID
    w.session = OTHER // a /clear
    w.fork = NONE
    await stepSettled($, clock, 20, 't2')
    expect(w.forks.length).toBe(2)
  })

  test('the step goes on at once: the main request is not held by the fork', async ($, on) => {
    const { w, clock, lines } = world(on, { forkTakes: 60_000 })
    await start($)
    let done = false
    const stepped = step($, 20).then(() => {
      done = true
    })
    await clock.settle()
    expect(done).toBe(true) // the stream ended
    expect(w.forks.length).toBe(1) // while the fork runs
    expect(lines()).toEqual([])
    await stepped
    await clock.advance(60_000)
    expect(kinds(lines())).toEqual(['none'])
  })
})

describe("each outcome's line", () => {
  const base = { at: new Date(T0 + 8123).toISOString(), session: ID, cwd: '/work' }
  const look = { turn: 't1', step: 20, requests: 1, usage: USAGE, model: MODEL, ms: 8123 }

  test('none', async ($, on) => {
    const { clock, lines } = world(on, { forkTakes: 8123 })
    await start($)
    await stepSettled($, clock, 20)
    await clock.advance(8123)
    expect(lines()).toEqual([{ ...base, kind: 'none', ...look }])
  })

  test('note: its id and its text', async ($, on) => {
    const { clock, lines } = world(on, { forkTakes: 8123, fork: NOTE })
    await start($)
    await stepSettled($, clock, 20)
    await clock.advance(8123)
    expect(lines()).toEqual([{ ...base, kind: 'note', ...look, id: 'a1b2c3d4-1', note: NOTE_TEXT }])
  })

  test('a sentence before the note: the note goes to the agent without it', async ($, on) => {
    const { clock, lines } = world(on, { fork: replyOf(`One thing stands out.\n\nnote: ${NOTE_TEXT}`) })
    await start($)
    await stepSettled($, clock, 20)
    expect(lines().map(line => [line.kind, line.note])).toEqual([['note', NOTE_TEXT]])
    expect((await batch($)).additionalContext).toEqual([TEXT])
  })

  test('unreadable: the whole reply', async ($, on) => {
    const reply = 'I think note: maybe\nsomething'
    const { clock, lines } = world(on, { forkTakes: 8123, fork: replyOf(reply) })
    await start($)
    await stepSettled($, clock, 20)
    await clock.advance(8123)
    expect(lines()).toEqual([{ ...base, kind: 'unreadable', ...look, reply }])
  })

  const failures: [string, ModelCompleteResult | 'throw', Record<string, unknown>][] = [
    [
      'api-error (the usage limit)',
      { isAnswered: false, reason: 'api-error', status: 429, error: 'rate_limit', usage: { ...USAGE, output_tokens: 0 }, model: MODEL },
      { usage: { ...USAGE, output_tokens: 0 }, model: MODEL, reason: 'api-error', detail: '429 rate_limit' },
    ],
    [
      'api-error with no response',
      { isAnswered: false, reason: 'api-error', status: null, error: 'unknown', usage: { ...USAGE, output_tokens: 0 } },
      { usage: { ...USAGE, output_tokens: 0 }, model: null, reason: 'api-error', detail: 'no response unknown' },
    ],
    ['empty-reply', { isAnswered: false, reason: 'empty-reply', usage: USAGE, model: MODEL }, { usage: USAGE, model: MODEL, reason: 'empty-reply', detail: null }],
    ['aborted', { isAnswered: false, reason: 'aborted', usage: USAGE }, { usage: USAGE, model: null, reason: 'aborted', detail: null }],
    ['threw (the mod API refused the request: nothing to read yet, say)', 'throw', { usage: null, model: null, reason: 'threw', detail: kitWords('model.complete') }],
  ]
  for (const [name, fork, fields] of failures) {
    test(`failed: ${name}`, async ($, on) => {
      const { clock, lines } = world(on, { forkTakes: 290, fork })
      await start($)
      await stepSettled($, clock, 20)
      await clock.advance(290)
      expect(lines()).toEqual([{ ...base, at: new Date(T0 + 290).toISOString(), kind: 'failed', turn: 't1', step: 20, requests: 1, ms: 290, ...fields }])
    })
  }

  test("every line takes the folder the session is in at its own write (cwd), not the one it started in", async ($, on) => {
    const { w, clock, lines } = world(on)
    await start($)
    await stepSettled($, clock, 20, 't1')
    w.cwd = '/work/other' // the session moved
    await stepSettled($, clock, 60, 't1')
    expect(lines().map(line => line.cwd)).toEqual(['/work', '/work/other'])
  })

  test('unreadable keeps the reply exactly as the fork wrote it: padded, and longer than the 300 characters an error message is cut to', async ($, on) => {
    const reply = `   I think note: maybe\n${'x'.repeat(400)}   \n`
    const { clock, lines } = world(on, { fork: replyOf(reply) })
    await start($)
    await stepSettled($, clock, 20)
    expect(lines().map(line => line.reply)).toEqual([reply])
  })

  test('a reply without a model: model null', async ($, on) => {
    const { clock, lines } = world(on, { fork: { isAnswered: true, text: 'none', usage: USAGE } })
    await start($)
    await stepSettled($, clock, 20)
    expect(lines().map(line => line.model)).toEqual([null])
  })
})

describe('the writer', () => {
  test('a line starts with at, session, cwd and kind, in that order, then the kind\'s fields', async ($, on) => {
    const { w, clock } = world(on, { fork: NOTE })
    await start($)
    await stepSettled($, clock, 20)
    const [text] = (w.files.get(FILE) ?? '').split('\n')
    expect(Object.keys(JSON.parse(text as string))).toEqual(['at', 'session', 'cwd', 'kind', 'turn', 'step', 'requests', 'usage', 'model', 'ms', 'id', 'note'])
  })

  test("a look's line and the agent's answer at the same moment: both lines land, in order", async ($, on) => {
    // Each write takes a second: the answer's write is asked for while the look's is still running.
    const { clock, lines } = world(on, { forkTakes: 10_000, writeTakes: 1_000, files: new Map([[FILE, NOTES]]) })
    await start($)
    await stepSettled($, clock, 20)
    await clock.advance(10_000)
    const answered = call($, { id: 'a1b2c3d4-1', did: 'x' })
    await clock.advance(3_000)
    expect(await answered).toMatch(/^Recorded: /)
    expect(kinds(lines()).slice(-2)).toEqual(['none', 'answer'])
    expect(lines().length).toBe(8) // the six of NOTES and these two
  })

  test('after a torn last line, the next line starts on a line of its own', async ($, on) => {
    const torn = '{"at":"2026-11-17T18:00:00.000Z","session":"a1b2c3d4-1111'
    const { w, clock, lines } = world(on, { files: new Map([[FILE, torn]]) })
    await start($)
    await stepSettled($, clock, 20)
    expect(w.files.get(FILE)?.split('\n')[0]).toBe(torn)
    expect(kinds(lines())).toEqual(['none'])
  })

  test('the file goes under CLAUDE_CONFIG_DIR when it is set', async ($, on) => {
    const { w, clock } = world(on, {}, { HOME, CLAUDE_CONFIG_DIR: '/cfg' })
    await start($)
    await stepSettled($, clock, 20)
    expect([...w.files.keys()]).toEqual([`/cfg/side-look/${ID}.jsonl`])
  })

  test('else under $HOME/.claude', async ($, on) => {
    const { w, clock } = world(on)
    await start($)
    await stepSettled($, clock, 20)
    expect([...w.files.keys()]).toEqual([FILE])
  })

  test('the prompt lists the notes the agent was given, oldest first: those with a delivered line, not one dropped or never delivered', async ($, on) => {
    const entry = (fields: Record<string, unknown>) => JSON.stringify({ at: '', session: ID, cwd: '/work', ...fields })
    const earlier = (n: number, note: string) => entry({ kind: 'note', id: `a1b2c3d4-${n}`, note })
    const delivered = (n: number) => entry({ kind: 'delivered', id: `a1b2c3d4-${n}`, how: 'batch' })
    const dropped = (n: number, reason: string) => entry({ kind: 'dropped', id: `a1b2c3d4-${n}`, reason })
    const text = [earlier(1, 'first'), delivered(1), earlier(2, 'second'), dropped(2, 'busy'), earlier(3, 'third'), delivered(3), earlier(4, 'fourth'), dropped(4, 'clear'), earlier(5, 'fifth')]
    const { w, clock, lines } = world(on, { fork: NOTE, files: new Map([[FILE, `${text.join('\n')}\n`]]) })
    await start($)
    await stepSettled($, clock, 20)
    expect(w.forks.map(f => f.prompt)).toEqual([
      lookPrompt([
        { id: 'a1b2c3d4-1', note: 'first' },
        { id: 'a1b2c3d4-3', note: 'third' },
      ]),
    ])
    expect(lines().at(-1)?.id).toBe('a1b2c3d4-6') // the next id still counts every note
  })

  test("a note's id goes on from the largest note in a file that is already there (note 2 lost): the next is 4, never one given twice", async ($, on) => {
    const earlier = (n: number) => JSON.stringify({ at: '', session: ID, cwd: '/work', kind: 'note', id: `a1b2c3d4-${n}`, note: `n${n}` })
    const { clock, lines } = world(on, { fork: NOTE, files: new Map([[FILE, `${earlier(1)}\n${earlier(3)}\n`]]) })
    await start($) // a worker that starts with the file already there (a restart, a reload): the id is read from the file, not kept in the worker
    await stepSettled($, clock, 20)
    expect(lines().map(line => line.id)).toEqual(['a1b2c3d4-1', 'a1b2c3d4-3', 'a1b2c3d4-4'])
  })

  test("with CLAUDE_CONFIG_DIR set, the session's file is read from that folder, not from ~/.claude", async ($, on) => {
    const earlier = (n: number) => `${JSON.stringify({ at: '', session: ID, cwd: '/work', kind: 'note', id: `a1b2c3d4-${n}`, note: `n${n}` })}\n`
    // the session also has a file under ~/.claude (an older run's): the read must not take it
    const { w, clock, lines } = world(on, { fork: NOTE, files: new Map([[`/cfg/side-look/${ID}.jsonl`, earlier(3)], [FILE, earlier(8)]]) }, { HOME, CLAUDE_CONFIG_DIR: '/cfg' })
    await start($)
    await stepSettled($, clock, 20)
    expect(lines(`/cfg/side-look/${ID}.jsonl`).map(line => line.id)).toEqual(['a1b2c3d4-3', 'a1b2c3d4-4'])
    expect(w.files.get(FILE)).toBe(earlier(8)) // and the write did not touch it
  })
})

describe('errors', () => {
  // A path built with neither variable is relative (`undefined/.claude`): the file would lie in the folder of the session's project.
  test('with neither CLAUDE_CONFIG_DIR nor HOME set there is no folder to write in: no look, nothing written or appended, and the tool says why', async ($, on) => {
    const { w, clock } = world(on, { fork: NOTE }, {})
    await start($)
    await stepSettled($, clock, 20)
    expect([w.forks.length, [...w.files.keys()], w.appended.length]).toEqual([0, [], 0])
    const answer = await $.tool.call({ tool: TOOL, id: 'a1b2c3d4-1', did: 'read it' } as never)
    expect((answer as { result: string }).result).toContain('neither CLAUDE_CONFIG_DIR nor HOME is set')
  })

  test("a line that can't be written costs that line (a note is never placed): one errors.log line through /bin/sh", async ($, on) => {
    const { w, clock, errors } = world(on, { fork: NOTE, failWrite: () => true })
    await start($)
    await stepSettled($, clock, 20)
    expect(w.files.has(FILE)).toBe(false)
    expect(w.appended.map(a => a.argv)).toEqual([APPEND])
    expect(w.appended[0]?.stdin).toBe(`${JSON.stringify({ at: new Date(T0).toISOString(), session: ID, where: 'write', message: kitWords('fs.write') })}\n`)
    expect(errors()).toEqual([{ at: new Date(T0).toISOString(), session: ID, where: 'write', message: kitWords('fs.write') }])
    w.failWrite = () => false
    const result = await $.classic.PostToolBatch({ tool_calls: [] })
    expect(result.additionalContext ?? []).toEqual([]) // nothing was placed
  })

  // A git worktree the session removed itself (seen 2026-12-22): a program started in the session's folder fails with ENOENT.
  // Every test's world is such a session (the process.run fake); the append is the one program side-look starts.
  test('a session whose folder was removed still gets its errors.log line: the append is started from /', async ($, on) => {
    const { w, clock, errors } = world(on, { failWrite: () => true })
    await start($)
    await stepSettled($, clock, 20)
    expect(w.appended.map(a => a.cwd)).toEqual(['/'])
    expect(errors().map(e => e.where)).toEqual(['write'])
  })

  test('the same error twice in a worker is logged once; a new start logs it again', async ($, on) => {
    const { clock, errors } = world(on, { failWrite: () => true })
    await start($)
    await stepSettled($, clock, 20, 't1')
    await stepSettled($, clock, 20, 't2')
    expect(errors().map(e => e.where)).toEqual(['write'])
    await start($) // a respawn: the worker starts over
    await stepSettled($, clock, 20, 't3')
    expect(errors().map(e => e.where)).toEqual(['write', 'write'])
  })

  test('two different errors from one place are each logged (the dedupe is by place and message)', async ($, on) => {
    const { w, clock, errors } = world(on, { forkTakes: 1000, files: new Map([[FILE, '']]) })
    await start($)
    await stepSettled($, clock, 20, 't1')
    w.failRead = () => true // the write after the fork reads the file again, and can't
    await clock.advance(1000)
    w.failRead = () => false
    w.failWrite = () => true // the next look's write can read it and can't write it
    await stepSettled($, clock, 60, 't1')
    await clock.advance(1000)
    expect(errors().map(e => [e.where, e.message])).toEqual([
      ['write', kitWords('fs.read')],
      ['write', kitWords('fs.write')],
    ])
  })

  test('the same message from two places is logged for each (the dedupe is by place and message, not by message alone)', async ($, on) => {
    const { w, clock, errors } = world(on, { files: new Map([[FILE, NOTES]]), failWrite: () => true })
    await start($)
    await stepSettled($, clock, 20) // the look's write fails: place `write`
    expect(await call($, { id: 'a1b2c3d4-1', did: 'x' })).toMatch(/^Refused \(io\)/) // the tool's write fails too, with the same message: place `answer`
    expect(errors().map(e => [e.where, e.message])).toEqual([
      ['write', kitWords('fs.write')],
      ['answer', kitWords('fs.write')],
    ])
    expect(w.files.get(FILE)).toBe(NOTES)
  })

  test('with CLAUDE_CONFIG_DIR set, errors.log goes under it too', async ($, on) => {
    const { w, clock } = world(on, { failWrite: () => true }, { HOME, CLAUDE_CONFIG_DIR: '/cfg' })
    await start($)
    await stepSettled($, clock, 20)
    expect(w.appended.map(a => a.argv[4])).toEqual(['/cfg/side-look'])
  })

  test("a file there that can't be read (a read error, not ENOENT) is never started over: one errors.log line", async ($, on) => {
    // on a network mount a read can fail for a moment: the file must stay as it was, not become one line
    const { w, clock, errors } = world(on, { fork: NOTE, forkTakes: 1000, files: new Map([[FILE, NOTES]]) })
    await start($)
    await stepSettled($, clock, 20, 't1')
    w.failRead = () => true // the write after the fork reads the file again, and can't
    await clock.advance(1000)
    expect(w.files.get(FILE)).toBe(NOTES)
    expect(errors().map(e => [e.where, e.message])).toEqual([['write', kitWords('fs.read')]])
  })

  test("a file that can't be asked after (a stat that fails, not with ENOENT) is not taken for a missing one", async ($, on) => {
    const { w, clock, errors } = world(on, { files: new Map([[FILE, NOTES]]), failStat: true })
    await start($)
    await stepSettled($, clock, 20)
    expect(w.forks).toEqual([])
    expect(errors().map(e => [e.where, e.message])).toEqual([['look', 'side-look: $.fs.stat: failed: EIO']])
    expect(w.files.get(FILE)).toBe(NOTES)
  })

  test("a file that can't be read: no fork, one errors.log line", async ($, on) => {
    const { w, clock, errors } = world(on, { files: new Map([[FILE, '']]), failRead: () => true })
    await start($)
    await stepSettled($, clock, 20, 't1')
    expect(w.forks).toEqual([])
    expect(errors().map(e => [e.where, e.message])).toEqual([['look', kitWords('fs.read')]])
    w.failRead = () => false
    await stepSettled($, clock, 60, 't1') // the guard was cleared: the turn's next look runs
    expect(w.forks.length).toBe(1)
  })
})

// A file of this many bytes: one line that is not JSON (every reader skips it), so what the look reads is only its size.
// `unit` is a character of `unitBytes` bytes (UTF-8); the rest of the size is made up with 1-byte letters.
const filledTo = (bytes: number, unit = 'x', unitBytes = 1) => {
  const whole = Math.floor((bytes - 1) / unitBytes)
  return `${unit.repeat(whole)}${'x'.repeat(bytes - 1 - whole * unitBytes)}\n`
}
const START = 4 * 1024 * 1024 - 64 * 1024 // the size from which a look stops: 4 MiB less 64 KiB

describe("a session's file near the mod API's 4 MiB limit", () => {
  test('at the margin: no fork, and one errors.log line (a later look in the worker adds none); one byte under it: a fork, and its line is written', async ($, on) => {
    const { w, clock, errors, lines } = world(on, { files: new Map([[FILE, filledTo(START)]]) })
    await start($)
    await stepSettled($, clock, 20, 't1')
    await stepSettled($, clock, 60, 't1') // the guard is pinned by the test below
    await stepSettled($, clock, 20, 't2')
    expect(w.forks).toEqual([])
    expect(w.files.get(FILE)).toBe(filledTo(START)) // nothing was written
    expect(errors().map(e => [e.where, e.message])).toEqual([['look', nearLimitText]])
    expect(errors()[0]?.session).toBe(ID)
    w.files.set(FILE, filledTo(START - 1)) // the file shrank (the user cleaned it): looks start again
    await stepSettled($, clock, 20, 't3')
    expect(w.forks.length).toBe(1)
    expect(kinds(lines())).toEqual(['none'])
    expect(errors().length).toBe(1)
  })

  test('the size is in bytes: a file of 2-byte letters at the margin stops a look with half as many characters', async ($, on) => {
    const near = filledTo(START, '\u00e9', 2)
    expect(new TextEncoder().encode(near).length).toBe(START)
    expect(near.length).toBeLessThan(START / 2 + 2) // about half as many characters as bytes
    const { w, clock, errors } = world(on, { files: new Map([[FILE, near]]) })
    await start($)
    await stepSettled($, clock, 20)
    expect(w.forks).toEqual([])
    expect(errors().map(e => e.where)).toEqual(['look'])
  })

  test("after a stop the turn's guard is clear: its next look forks once the file allows it", async ($, on) => {
    const { w, clock } = world(on, { files: new Map([[FILE, filledTo(START)]]) })
    await start($)
    await stepSettled($, clock, 20, 't1')
    w.files.set(FILE, '') // a stop clears the turn's guard: the same turn's next look starts once the file allows it
    await stepSettled($, clock, 60, 't1')
    expect(w.forks.length).toBe(1)
  })
  test('a file near the limit still takes the lines of a note placed before it got near: its delivered line, and its answer (the margin is room for them)', async ($, on) => {
    const { w, lines, batchOf } = await placed($, on)
    const before = w.files.get(FILE) ?? ''
    w.files.set(FILE, before + filledTo(START - before.length)) // near the limit from here on
    expect((await batchOf()).additionalContext).toEqual([TEXT])
    expect(await call($, { id: 'a1b2c3d4-1', did: 'x' })).toMatch(/^Recorded: your answer to a1b2c3d4-1 /)
    expect(kinds(lines())).toEqual(['note', 'delivered', 'answer'])
  })
  test("another session's looks are not stopped by this session's file near the limit (the limitation says other sessions are unaffected)", async ($, on) => {
    const { w, clock } = world(on, { files: new Map([[FILE, filledTo(START)]]) })
    await start($)
    await stepSettled($, clock, 20, 't1') // this session's file is near: no fork
    w.session = OTHER // a /clear: the new session's file is not near
    await stepSettled($, clock, 20, 't2')
    expect(w.forks.length).toBe(1)
  })
})

describe('the settings', () => {
  test('SIDE_LOOK_EVERY=3: one look per 3 requests', async ($, on) => {
    const { clock, lines } = world(on, {}, { HOME, SIDE_LOOK_EVERY: ' 3 ' })
    await start($)
    for (let index = 0; index <= 9; index++) await stepSettled($, clock, index)
    expect(lines().map(line => line.step)).toEqual([2, 5, 8])
  })

  test('SIDE_LOOK_EVERY=1, the live check: a turn of two requests gets a look at its second', async ($, on) => {
    const { clock, lines } = world(on)
    await start($)
    await turnsOf($, clock, 1, 2, 't')
    expect(placesOf(lines())).toEqual([{ turn: 't1', step: 1, requests: 2 }])
  })

  test('a SIDE_LOOK_EVERY that is no whole number: one setting line, and 150 is used', async ($, on) => {
    const { w, clock, errors } = world(on, {}, { HOME, SIDE_LOOK_EVERY: 'x' })
    await start($)
    await turnsOf($, clock, 1, 149, 't')
    expect(w.forks).toEqual([])
    await stepSettled($, clock, 149)
    expect(w.forks.length).toBe(1)
    expect(errors()).toEqual([
      { at: new Date(T0).toISOString(), session: ID, where: 'setting', message: 'SIDE_LOOK_EVERY is "x", not a whole number of 1 or more; 150 is used' },
    ])
  })
})

// The waiting note and its three ways to the agent. Each test also checks that the note reached the agent at
// most once: a batch's context and the prompts that entered, together.
const TEXT = deliveryText('a1b2c3d4-1', NOTE_TEXT, TOOL)
const PERSON = 'the person\'s own PostToolBatch context'

/** A batch of the main thread's tool calls, or a subagent's: what the hooks answered. */
async function batch($: Engine, agentId?: string) {
  const tool_calls = [{ tool_name: 'Bash', tool_input: { command: 'true' }, tool_use_id: 'toolu_1', tool_response: 'ok' }]
  return $.classic.PostToolBatch({ tool_calls, ...(agentId ? { agent_id: agentId, agent_type: 'general-purpose' } : {}) })
}

async function turnStart($: Engine, turnId = 't1') {
  await $.turn.start({ text: '', turnId })
}

/** The end of a turn, then whatever its hook left running, as far as it goes without the clock moving. */
async function turnEnd($: Engine, clock: { settle(): Promise<void> }, reason: 'answer' | 'aborted' | 'error' = 'answer', turnId = 't1') {
  await $.turn.complete({ answer: 'done', durationMs: 1, isAborted: reason === 'aborted', turnId, reason })
  await clock.settle()
}

/** A world whose look at step 20 of turn t1 has placed a note, inside the turn. */
async function placed($: Engine, on: On, over: Partial<World> = {}) {
  const made = world(on, { fork: NOTE, ...over })
  await start($)
  await turnStart($)
  await stepSettled($, made.clock, 20)
  expect(kinds(made.lines())).toEqual(['note'])
  const reached: string[] = [] // what reached the agent: batches' context, then the prompts that entered (reachedAll)
  const batchOf = async (agentId?: string) => {
    const result = await batch($, agentId)
    for (const text of result.additionalContext ?? []) if (text.startsWith('side-look note ')) reached.push(text)
    return result
  }
  const reachedAll = () => [...reached, ...made.w.submits.filter(s => s.entered).map(s => s.text)]
  return { ...made, batchOf, reachedAll }
}

describe('delivery inside a turn', () => {
  test("a waiting note goes with the next main batch, after the person's own batch context, its delivered line written before the hook answers", async ($, on) => {
    const { lines, batchOf, reachedAll } = await placed($, on, { batchContext: [PERSON] })
    const result = await batchOf()
    expect(result.additionalContext).toEqual([PERSON, TEXT])
    expect(lines().map(line => [line.kind, line.id, line.how ?? null])).toEqual([
      ['note', 'a1b2c3d4-1', null],
      ['delivered', 'a1b2c3d4-1', 'batch'],
    ])
    expect(Object.keys(lines()[1] as object)).toEqual(['at', 'session', 'cwd', 'kind', 'id', 'how'])
    expect((await batchOf()).additionalContext).toEqual([PERSON]) // the batch after that adds nothing
    expect(reachedAll()).toEqual([TEXT])
  })

  test("the delivered line is written before the hook answers: the batch waits for a slow write, and answers with the line in the file", async ($, on) => {
    const { w, clock, lines } = await placed($, on)
    w.writeTakes = 500
    let answered: Awaited<ReturnType<typeof batch>> | undefined
    const pending = batch($).then(result => (answered = result))
    await clock.advance(499)
    expect(answered).toBeUndefined() // the write of the delivered line is still going
    expect(kinds(lines())).toEqual(['note'])
    await clock.advance(1)
    await pending
    expect(kinds(lines())).toEqual(['note', 'delivered'])
    expect(answered?.additionalContext).toEqual([TEXT])
  })

  test("a subagent's batch delivers nothing; the main thread's next batch does", async ($, on) => {
    const { lines, batchOf, reachedAll } = await placed($, on)
    expect((await batchOf('agent-1')).additionalContext ?? []).toEqual([])
    expect(kinds(lines())).toEqual(['note'])
    await batchOf()
    expect(kinds(lines())).toEqual(['note', 'delivered'])
    expect(reachedAll()).toEqual([TEXT])
  })
})

describe("delivery at the turn's end", () => {
  test('with an empty box: submitted with the delivery text; delivered (how prompt) once the submit resolves, not before', async ($, on) => {
    let entered = () => {}
    const { w, clock, lines, reachedAll } = await placed($, on, { submitWaits: new Promise<void>(resolve => (entered = resolve)) })
    await turnEnd($, clock)
    expect(kinds(lines())).toEqual(['note']) // the submit is still queued
    entered()
    await clock.settle()
    expect(w.submits.map(s => s.text)).toEqual([TEXT])
    expect(lines().map(line => [line.kind, line.id, line.how ?? null])).toEqual([
      ['note', 'a1b2c3d4-1', null],
      ['delivered', 'a1b2c3d4-1', 'prompt'],
    ])
    expect(reachedAll()).toEqual([TEXT])
  })

  test("with a draft: nothing submitted; the next turn's first batch delivers it", async ($, on) => {
    const { w, clock, lines, batchOf, reachedAll } = await placed($, on, { draft: 'half a thought' })
    await turnEnd($, clock)
    expect(w.submits).toEqual([])
    w.draft = ''
    await turnStart($, 't2') // the person sends the draft
    await batchOf()
    expect(lines().map(line => [line.kind, line.how ?? null])).toEqual([
      ['note', null],
      ['delivered', 'batch'],
    ])
    expect(reachedAll()).toEqual([TEXT])
  })

  test("a turn ended by an Esc: nothing submitted; the next turn's end delivers it", async ($, on) => {
    const { w, clock, lines, reachedAll } = await placed($, on)
    await turnEnd($, clock, 'aborted')
    expect(w.submits).toEqual([])
    await turnStart($, 't2')
    await turnEnd($, clock, 'answer', 't2')
    expect(lines().map(line => [line.kind, line.how ?? null])).toEqual([
      ['note', null],
      ['delivered', 'prompt'],
    ])
    expect(reachedAll()).toEqual([TEXT])
  })

  test('a turn that ended with an error (the usage limit): submitted as after an answer', async ($, on) => {
    const { clock, lines, reachedAll } = await placed($, on)
    await turnEnd($, clock, 'error')
    expect(kinds(lines())).toEqual(['note', 'delivered'])
    expect(reachedAll()).toEqual([TEXT])
  })

  test("a subagent's turn end submits nothing", async ($, on) => {
    const { w, clock } = await placed($, on)
    await $.turn.complete({ answer: 'report', durationMs: 1, isAborted: false, turnId: 'a1', reason: 'answer', agentId: 'agent-1' })
    await clock.settle()
    expect(w.submits).toEqual([])
  })

  // A turn end that carries an agentId, whatever its shape, is not the main loop's: it must not mark the session as between
  // turns, or a fork returning inside the main turn would submit its note mid-turn as an extra turn. What this pins is the
  // mod's test (`agentId === undefined`), not any id's shape. Not verified: whether a compaction's
  // turn.complete carries an agentId at all; the second id is one that does not start with `agent-`, in case it does.
  for (const [name, agentId] of [
    ['a subagent-shaped agentId', 'agent-1'],
    ['an agentId of another shape', 'a8f3c2d1e5b7'],
  ] as const) {
    test(`a turn end with ${name} while the main turn runs (the fork still running) marks nothing: the fork returns inside the turn, nothing is submitted, the next batch delivers`, async ($, on) => {
      const { w, clock, lines } = world(on, { fork: NOTE, forkTakes: 10_000 })
      await start($)
      await turnStart($)
      await stepSettled($, clock, 20)
      await clock.advance(5_000)
      await $.turn.complete({ answer: 'report', durationMs: 1, isAborted: false, turnId: 'a1', reason: 'answer', agentId })
      await clock.settle()
      await clock.advance(5_000) // the fork returns; the main turn t1 is still running
      await clock.settle()
      expect(w.submits).toEqual([])
      expect(kinds(lines())).toEqual(['note'])
      expect((await batch($)).additionalContext).toEqual([TEXT])
      expect(kinds(lines())).toEqual(['note', 'delivered'])
    })
  }
})

describe("delivery at the fork's return", () => {
  /** A look at step 20 of t1 whose fork answers 10 s later, after the turn has ended (or not, as the test does). */
  async function lateFork($: Engine, on: On, over: Partial<World> = {}) {
    const made = world(on, { fork: NOTE, forkTakes: 10_000, ...over })
    await start($)
    await turnStart($)
    await stepSettled($, made.clock, 20)
    return made
  }

  test('after the turn ended, box empty, no Esc: submitted at once', async ($, on) => {
    const { w, clock, lines } = await lateFork($, on)
    await turnEnd($, clock)
    expect(w.submits).toEqual([]) // nothing waits yet
    await clock.advance(10_000)
    expect(w.submits.map(s => s.text)).toEqual([TEXT])
    expect(w.submits[0]?.lines).toEqual(['note']) // the note's line was written before it went
    expect(lines().map(line => [line.kind, line.how ?? null])).toEqual([
      ['note', null],
      ['delivered', 'prompt'],
    ])
  })

  for (const [name, over, reason] of [
    ['with a draft', { draft: 'half a thought' }, 'answer'],
    ['after an Esc', {}, 'aborted'],
  ] as const) {
    test(`after the turn ended ${name}: it waits; the next turn delivers it`, async ($, on) => {
      const { w, clock, lines } = await lateFork($, on, over)
      await turnEnd($, clock, reason)
      await clock.advance(10_000)
      expect(w.submits).toEqual([])
      expect(kinds(lines())).toEqual(['note'])
      w.draft = ''
      await turnStart($, 't2')
      const result = await batch($)
      expect(result.additionalContext).toEqual([TEXT])
      expect(w.submits).toEqual([])
    })
  }

  test("the draft is cleared after the turn ended, before the fork answers: the fork's return finds the box empty and delivers the note, once", async ($, on) => {
    const { w, clock, lines } = await lateFork($, on, { draft: 'half a thought' })
    await turnEnd($, clock) // nothing waits yet (the fork still runs), so the turn end submits nothing whatever the box holds
    w.draft = ''
    await clock.advance(10_000)
    expect(w.submits.map(s => s.text)).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })

  test("after a queued prompt started the next turn: it waits for that turn's first batch", async ($, on) => {
    const { w, clock, lines } = await lateFork($, on)
    await turnEnd($, clock)
    await turnStart($, 't2')
    await clock.advance(10_000)
    expect(w.submits).toEqual([])
    expect((await batch($)).additionalContext).toEqual([TEXT])
    expect(lines().map(line => [line.kind, line.how ?? null])).toEqual([
      ['note', null],
      ['delivered', 'batch'],
    ])
  })

  test("the turn ends a moment before the fork answers: the fork's return finds the session between turns: one delivery", async ($, on) => {
    const { w, clock, lines } = await lateFork($, on)
    await clock.advance(9_999)
    const end = $.turn.complete({ answer: 'done', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' })
    await Promise.all([end, clock.advance(1)])
    await clock.settle()
    expect(w.submits.map(s => s.text)).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })

  // The fork answered first: its note line takes 5 ms to write, and the turn ends in those 5 ms, before the note is placed.
  test("the fork answers first and the turn ends while its note line is being written: the placement then finds the turn ended: one delivery", async ($, on) => {
    const { w, clock, lines } = await lateFork($, on, { writeTakes: 5 })
    await clock.advance(10_000) // the fork answers; its note line is being written
    expect(lines()).toEqual([])
    await $.turn.complete({ answer: 'done', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' })
    expect(w.submits).toEqual([]) // nothing was waiting for the turn end to take
    await clock.advance(100)
    await clock.settle()
    expect(w.submits.map(s => s.text)).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })

  // A subagent that starts a turn after the main turn ended (a background one) is not the main loop's next turn: it must not
  // clear the between-turns mark, or the fork's return would find the session "in a turn" and the note would wait for a turn
  // that may be long in coming.
  test("a subagent's turn starts after the main turn ended: the fork's return still finds the session between turns and delivers", async ($, on) => {
    const { w, clock, lines } = await lateFork($, on)
    await turnEnd($, clock) // the main turn ends (box empty); the look is still running
    await $.turn.start({ text: '', turnId: 'a1', agentId: 'agent-1' })
    await clock.settle()
    await clock.advance(10_000)
    expect(w.submits.map(s => s.text)).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })
})

describe("the fork's return and the turn's end", () => {
  // The order: the turn's end marks `ended` before it takes, the fork's return places before it reads `ended`. So whichever
  // comes first, one of the two sees the other. A state read whose answer arrives late (readLag) still reads the moment it was
  // asked at: that is what the third test forces, the turn ending between the placement's read and its set.
  test('the turn ends before the note is placed: the fork\'s return then finds the session between turns and delivers it, once, as a prompt', async ($, on) => {
    const { w, clock, lines } = world(on, { fork: NOTE, forkTakes: 10_000 })
    await start($)
    await turnStart($)
    await stepSettled($, clock, 20)
    await clock.advance(9_999)
    const end = $.turn.complete({ answer: 'done', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' })
    await clock.advance(1) // the fork answers 1 ms after the turn end started: the turn end's take has already found nothing
    await end
    await clock.advance(100)
    await clock.settle()
    expect(w.submits.filter(s => s.entered).map(s => s.text)).toEqual([TEXT])
    expect(lines().map(line => [line.kind, line.how ?? null])).toEqual([
      ['note', null],
      ['delivered', 'prompt'],
    ])
    await turnStart($, 't2') // the prompt's own turn: nothing more waits for its batch
    expect(((await batch($)).additionalContext ?? []).length).toBe(0)
  })

  test("the note is placed before the turn ends: the turn end's take finds it, once", async ($, on) => {
    const { w, clock, lines } = world(on, { fork: NOTE, forkTakes: 10_000 })
    await start($)
    await turnStart($)
    await stepSettled($, clock, 20)
    await clock.advance(10_000) // placed
    await turnEnd($, clock)
    expect(w.submits.filter(s => s.entered).map(s => s.text)).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })

  // The placement's read of the waiting note answers 5 ms late. The fork answers at 10,000 and its placement reads (nothing
  // waits); the turn ends at 10,002, its own take reads (still nothing: the placement has not set); the placement's set lands
  // at 10,005, and only then does it read `ended`. A fork's return that read `ended` before it placed would miss the turn end
  // and the note would wait for the next turn. The window is pinned by the reads' own record (`w.reads`): the turn end's take
  // must have found nothing, or the turn end would have delivered the note itself and the test would pass for any code; if a
  // read is added to `place`, these times move and the test says so here instead of passing without testing the window.
  test("the turn ends between the placement's read and its set: the fork's return placed first, so it reads `ended` after, and delivers, once", async ($, on) => {
    const { w, clock, lines } = world(on, { fork: NOTE, forkTakes: 10_000 })
    await start($)
    await turnStart($)
    await stepSettled($, clock, 20)
    w.readLag = 5
    await clock.advance(10_000) // the fork answers; its placement reads the waiting note (none), the answer due at 10,005
    await clock.advance(2) // 10,002: the turn ends while the placement waits for its answer
    await $.turn.complete({ answer: 'done', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' })
    await clock.advance(100)
    await clock.settle()
    w.readLag = 0
    expect(w.reads.filter(read => read.at >= T0 + 10_000)).toEqual([
      { at: T0 + 10_000, found: false }, // the placement's read
      { at: T0 + 10_002, found: false }, // the turn end's take: the note is not placed yet
      { at: T0 + 10_005, found: true }, // the fork's return, once its set landed: it takes the note
    ])
    expect(w.submits.filter(s => s.entered).map(s => s.text)).toEqual([TEXT])
    expect(lines().map(line => [line.kind, line.how ?? null])).toEqual([
      ['note', null],
      ['delivered', 'prompt'],
    ])
  })
})

describe('one delivery, whatever meets it', () => {
  test("a batch and a turn's end reach it at once, both reading it at one moment: one delivery", async ($, on) => {
    const { w, clock, lines, batchOf, reachedAll } = await placed($, on)
    w.readLag = 1 // each read's answer arrives a moment late: both takes read the note before either sets null
    const both = Promise.all([batchOf(), $.turn.complete({ answer: 'done', durationMs: 1, isAborted: false, turnId: 't1', reason: 'answer' })])
    await clock.advance(10)
    await both
    await clock.settle()
    expect(reachedAll()).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })

  // The mod has no classic.SessionStart hook: a compaction between placing and the batch must neither take the waiting note nor
  // submit it, and the note is still there for the batch ($.state survives it).
  test("a compaction (classic SessionStart, source compact) between placing and the batch: nothing is submitted, the note waits and goes with the batch, once", async ($, on) => {
    const { w, lines, batchOf, reachedAll } = await placed($, on)
    await $.classic.SessionStart({ source: 'compact' })
    expect(w.submits).toEqual([])
    expect(kinds(lines())).toEqual(['note'])
    await batchOf()
    await batchOf()
    expect(reachedAll()).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })

  test("session.start again in the same process while a note waits: the note stays in $.state and goes with the next batch, once", async ($, on) => {
    const { lines, batchOf, reachedAll } = await placed($, on)
    await start($)
    expect(kinds(lines())).toEqual(['note']) // the restart took and dropped nothing
    await batchOf()
    expect(reachedAll()).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })

  test("a /clear after placing: the next batch in the new session delivers nothing, and the old session's file gets dropped (clear)", async ($, on) => {
    const { w, clock, lines, batchOf, reachedAll } = await placed($, on)
    w.session = OTHER
    await batchOf()
    await turnEnd($, clock)
    expect(reachedAll()).toEqual([])
    expect(lines().map(line => [line.kind, line.id, line.reason ?? null])).toEqual([
      ['note', 'a1b2c3d4-1', null],
      ['dropped', 'a1b2c3d4-1', 'clear'],
    ])
    expect(w.files.has(fileFor(OTHER))).toBe(false)
  })

  test('a /clear while the fork runs: the note\'s line goes to the old file, then dropped (clear); nothing is placed', async ($, on) => {
    const { w, clock, lines } = world(on, { fork: NOTE, forkTakes: 10_000 })
    await start($)
    await turnStart($)
    await stepSettled($, clock, 20)
    w.session = OTHER
    await clock.advance(10_000)
    expect(lines().map(line => [line.kind, line.session, line.reason ?? null])).toEqual([
      ['note', ID, null],
      ['dropped', ID, 'clear'],
    ])
    expect((await batch($)).additionalContext ?? []).toEqual([])
    await turnEnd($, clock)
    expect(w.submits).toEqual([])
    expect(w.files.has(fileFor(OTHER))).toBe(false)
  })

  test("a note of the old session still waiting after a /clear: the new session's placement replaces it, and the old file ends with dropped (clear)", async ($, on) => {
    const { w, clock, lines, batchOf, reachedAll } = await placed($, on) // a note for ID, waiting (nothing took it)
    w.session = OTHER // a /clear
    await turnStart($, 't2')
    await stepSettled($, clock, 20, 't2') // the look of the new session: nothing of its own waits, so it looks and places
    expect(lines().map(line => [line.kind, line.id, line.reason ?? null])).toEqual([
      ['note', 'a1b2c3d4-1', null],
      ['dropped', 'a1b2c3d4-1', 'clear'],
    ])
    expect(lines(fileFor(OTHER)).map(line => [line.kind, line.id, line.session])).toEqual([['note', 'bbbbbbbb-1', OTHER]])
    await batchOf() // the new session's own note is the one that goes
    expect(reachedAll()).toEqual([deliveryText('bbbbbbbb-1', NOTE_TEXT, TOOL)])
    expect(lines(fileFor(OTHER)).map(line => [line.kind, line.how ?? null])).toEqual([
      ['note', null],
      ['delivered', 'batch'],
    ])
    expect(kinds(lines())).toEqual(['note', 'dropped']) // the old file got nothing more
  })

  for (const order of ['the batch reads first', 'the fork returns first'] as const) {
    test(`a batch and the fork's return at once, in a turn (${order}): no prompt, and one delivery, at this batch or the next`, async ($, on) => {
      const { w, clock, lines } = world(on, { fork: NOTE, forkTakes: 10_000 })
      await start($)
      await turnStart($)
      await stepSettled($, clock, 20)
      w.readLag = 3 // each read's answer arrives 3 ms after it was read
      const reached: string[] = []
      const batchNow = async () => {
        for (const text of (await batch($)).additionalContext ?? []) reached.push(text)
      }
      let batched: Promise<void>
      if (order === 'the batch reads first') {
        await clock.advance(9_999)
        batched = batchNow() // reads the waiting note (none) at 9,999; the fork answers a millisecond later
        await clock.advance(100)
      } else {
        await clock.advance(10_000) // the fork answers and places
        await clock.advance(100)
        batched = batchNow()
        await clock.advance(100)
      }
      await batched
      w.readLag = 0
      await clock.settle()
      expect(w.submits).toEqual([]) // the session is in a turn: the fork's return submits nothing
      await batchNow() // the next batch delivers it if this one did not
      await batchNow()
      expect(reached).toEqual([TEXT])
      expect(kinds(lines())).toEqual(['note', 'delivered'])
      expect(lines()[1]?.how).toBe('batch')
    })
  }

  // Note 1 is taken at its turn's end, and its submit is still queued when the next look runs; the engine then drops the submit.
  for (const [when, readLag] of [
    ["before the second look's answer", 0],
    ["between the second placement's read and its set", 5],
  ] as const) {
    test(`a second note while the first waits again (its submit was dropped ${when}): its note line, then dropped (busy); the first goes with the batch`, async ($, on) => {
      let answer = () => {}
      const submitWaits = new Promise<void>(resolve => (answer = resolve))
      const { w, clock, lines } = await placed($, on, { submit: { drop: 'a Stop hook stands' }, submitWaits })
      await turnEnd($, clock)
      await turnStart($, 't2')
      w.forkTakes = 10_000
      await stepSettled($, clock, 1, 't2')
      w.readLag = readLag
      if (readLag > 0) await clock.advance(10_000) // the look answers, and its placement reads: nothing waits
      answer()
      await clock.settle() // note 1 is back
      await clock.advance(10_020)
      w.readLag = 0
      expect(lines().map(line => [line.kind, line.turn ?? null, line.id, line.reason ?? null])).toEqual([
        ['note', 't1', 'a1b2c3d4-1', null],
        ['note', 't2', 'a1b2c3d4-2', null],
        ['dropped', null, 'a1b2c3d4-2', 'busy'],
      ])
      expect((await batch($)).additionalContext).toEqual([TEXT])
    })
  }

  test('a submit the engine drops: no delivered line; the note waits and goes with the next batch, once', async ($, on) => {
    const { w, clock, lines, batchOf, reachedAll } = await placed($, on, { submit: { drop: 'a Stop hook stands' } })
    await turnEnd($, clock)
    expect(w.submits.length).toBe(1) // tried, and not entered
    expect(kinds(lines())).toEqual(['note'])
    w.submit = 'sent'
    await turnStart($, 't2')
    await batchOf()
    await batchOf()
    expect(reachedAll()).toEqual([TEXT])
    expect(lines().map(line => [line.kind, line.how ?? null])).toEqual([
      ['note', null],
      ['delivered', 'batch'],
    ])
  })

  test('a submit that throws: the same, and one errors.log line', async ($, on) => {
    const { w, clock, lines, errors, batchOf, reachedAll } = await placed($, on, { submit: 'throw' })
    await turnEnd($, clock)
    expect(kinds(lines())).toEqual(['note'])
    expect(errors().map(e => [e.where, e.message])).toEqual([['deliver', kitWords('prompt.submit')]])
    w.submit = 'sent'
    await batchOf()
    expect(reachedAll()).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })

  test("a session id that can't be read at a batch: the take never happens, the note stays waiting and the next batch delivers it", async ($, on) => {
    const { w, lines, errors, batchOf, reachedAll } = await placed($, on)
    w.failId = true
    expect((await batchOf()).additionalContext ?? []).toEqual([])
    expect(errors().map(e => e.where)).toEqual(['batch'])
    w.failId = false
    await batchOf()
    await batchOf()
    expect(reachedAll()).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note', 'delivered'])
  })

  test("a delivered line that can't be written at a batch: the batch gets nothing and the note waits, one errors.log line; the next batch delivers it with its line, and the answer is taken", async ($, on) => {
    const { w, lines, errors, batchOf, reachedAll } = await placed($, on)
    w.failWrite = () => true
    expect((await batchOf()).additionalContext ?? []).toEqual([])
    expect(reachedAll()).toEqual([]) // never a note without its line: the tool would refuse its answer for good
    expect(kinds(lines())).toEqual(['note'])
    expect(errors().map(e => [e.where, e.message])).toEqual([['batch', kitWords('fs.write')]])
    w.failWrite = () => false
    await batchOf()
    expect(reachedAll()).toEqual([TEXT])
    expect(lines().map(line => [line.kind, line.id, line.how ?? null])).toEqual([
      ['note', 'a1b2c3d4-1', null],
      ['delivered', 'a1b2c3d4-1', 'batch'],
    ])
    expect(await call($, { id: 'a1b2c3d4-1', did: 'checked it' })).toMatch(/^Recorded: your answer to a1b2c3d4-1 /)
    expect(kinds(lines())).toEqual(['note', 'delivered', 'answer'])
  })

  test("a delivered line that can't be written once a prompt entered: the agent has the note, one errors.log line, and its answer is refused as unknown-id", async ($, on) => {
    // the prompt's line comes after the submit, as only an entered prompt is a delivery (the README and limitations say so)
    const { w, clock, lines, errors, reachedAll } = await placed($, on)
    w.failWrite = () => true
    await turnEnd($, clock)
    expect(reachedAll()).toEqual([TEXT])
    expect(kinds(lines())).toEqual(['note'])
    expect(errors().map(e => [e.where, e.message])).toEqual([['deliver', kitWords('fs.write')]])
    w.failWrite = () => false
    expect(await call($, { id: 'a1b2c3d4-1', did: 'checked it' })).toMatch(/^Refused \(unknown-id\): /)
    expect(kinds(lines())).toEqual(['note'])
  })
})

describe('the put-back', () => {
  test('a submit dropped after a newer note was placed: the put-back misses and the older note is dropped (busy); the newer goes', async ($, on) => {
    let answer = () => {}
    const { w, clock, lines } = await placed($, on, { submit: { drop: 'a Stop hook stands' }, submitWaits: new Promise<void>(resolve => (answer = resolve)) })
    await turnEnd($, clock) // note 1 is taken; its submit waits
    await turnStart($, 't2')
    await stepSettled($, clock, 20, 't2') // nothing waits now: a look, and note 2 is placed
    answer()
    await clock.settle()
    expect(lines().map(line => [line.kind, line.id, line.reason ?? null])).toEqual([
      ['note', 'a1b2c3d4-1', null],
      ['note', 'a1b2c3d4-2', null],
      ['dropped', 'a1b2c3d4-1', 'busy'],
    ])
    expect((await batch($)).additionalContext).toEqual([deliveryText('a1b2c3d4-2', NOTE_TEXT, TOOL)])
    expect(w.submits.filter(s => s.entered)).toEqual([])
  })
})

// The tool: the agent records what it did with a note.
const noteAt = (n: number, session = ID) =>
  JSON.stringify({ at: '', session, cwd: '/work', kind: 'note', turn: 't1', step: 20, requests: 150, usage: null, model: null, ms: 1, id: `${session.slice(0, 8)}-${n}`, note: `n${n}` })
const lineAt = (kind: string, n: number, more: Record<string, unknown>, session = ID) =>
  JSON.stringify({ at: '', session, cwd: '/work', kind, id: `${session.slice(0, 8)}-${n}`, ...more })
// The tool answers for the notes this session was given: each of these has its delivered line, as a note the agent saw does.
const NOTES = [1, 2, 3].map(n => `${noteAt(n)}\n${lineAt('delivered', n, { how: 'batch' })}\n`).join('')

/** A call of the tool, as the model makes it: the answer's text. */
async function call($: Engine, input: Record<string, unknown>): Promise<string> {
  const answer = await $.tool.call({ tool: TOOL, ...input } as never)
  return (answer as { result?: unknown }).result as string
}

const answers = (lines: Record<string, unknown>[]) => lines.filter(line => line.kind === 'answer')

describe('the tool', () => {
  test('registered deferred at session.start in an interactive session, with id and did as strings and nothing required', async ($, on) => {
    const { w } = world(on)
    await start($)
    expect(w.registered).toEqual([expect.objectContaining({ name: 'answer_side_note', isDeferred: true })])
    const spec = w.registered[0] as { description: string; inputSchema: { type: unknown; properties: Record<string, unknown>; required?: unknown } }
    expect(spec.inputSchema.type).toBe('object')
    expect(Object.keys(spec.inputSchema.properties)).toEqual(['id', 'did'])
    expect(spec.inputSchema.properties.id).toMatchObject({ type: 'string' })
    expect(spec.inputSchema.properties.did).toMatchObject({ type: 'string' })
    expect(spec.inputSchema.required).toBeUndefined() // a call missing a field reaches the mod and gets its refusal
    expect(spec.description).toContain('side-look note <id>')
    expect(spec.description).toContain("Only the session's main agent calls it")
  })

  test('not registered in a session that is not interactive', async ($, on) => {
    const { w } = world(on)
    await start($, false)
    expect(w.registered).toEqual([])
  })

  test('the delivery text names the tool as $.tool.register answered it', async ($, on) => {
    const { w, clock } = world(on, { fork: NOTE, toolName: 'mcp__side-look-2__answer_side_note' })
    await start($)
    await stepSettled($, clock, 20)
    expect((await batch($)).additionalContext).toEqual([deliveryText('a1b2c3d4-1', NOTE_TEXT, 'mcp__side-look-2__answer_side_note')])
    expect(w.registered.length).toBe(1)
  })

  test('a good answer: one answer line (id as the file has it, did trimmed) and the accepted text', async ($, on) => {
    const { lines } = world(on, { files: new Map([[FILE, NOTES]]) })
    await start($)
    expect(await call($, { id: 'a1b2c3d4-3', did: '  wrote it into the progress file \n' })).toBe(
      "Recorded: your answer to a1b2c3d4-3 is in this session's side-look file.",
    )
    expect(answers(lines())).toEqual([{ at: new Date(T0).toISOString(), session: ID, cwd: '/work', kind: 'answer', id: 'a1b2c3d4-3', did: 'wrote it into the progress file' }])
  })

  test('" A1B2C3D4-3 " is the same id', async ($, on) => {
    const { lines } = world(on, { files: new Map([[FILE, NOTES]]) })
    await start($)
    expect(await call($, { id: ' A1B2C3D4-3 ', did: 'dropped it: already fixed' })).toMatch(/^Recorded: your answer to a1b2c3d4-3 /)
    expect(answers(lines()).map(line => line.id)).toEqual(['a1b2c3d4-3'])
  })

  const unknown: [string, Record<string, unknown>, string][] = [
    ['an unknown id', { id: 'a1b2c3d4-9', did: 'x' }, '"a1b2c3d4-9"'],
    ['a number', { id: 3, did: 'x' }, '3'],
    ['no id', { did: 'x' }, 'no "id"'],
  ]
  for (const [name, input, shown] of unknown) {
    test(`${name}: Refused (unknown-id), naming the session's ids; no line`, async ($, on) => {
      const { lines } = world(on, { files: new Map([[FILE, NOTES]]) })
      await start($)
      expect(await call($, input)).toBe(
        `Refused (unknown-id): got ${shown}, which is not the id of a side-look note of this session (its notes: ` +
          'a1b2c3d4-1, a1b2c3d4-2, a1b2c3d4-3). Nothing was recorded.',
      )
      expect(answers(lines())).toEqual([])
    })
  }

  test('a session with no notes: Refused (unknown-id) names none; no file is written', async ($, on) => {
    const { w } = world(on)
    await start($)
    expect(await call($, { id: 'a1b2c3d4-1', did: 'x' })).toBe(
      'Refused (unknown-id): got "a1b2c3d4-1", which is not the id of a side-look note of this session (its notes: none). Nothing was recorded.',
    )
    expect(w.files.size).toBe(0)
  })

  for (const [name, input] of [
    ['an empty did', { id: 'a1b2c3d4-2', did: '' }],
    ['a blank did', { id: 'a1b2c3d4-2', did: ' \n ' }],
    ['a missing did', { id: 'a1b2c3d4-2' }],
    ['a did that is not a string', { id: 'a1b2c3d4-2', did: 7 }],
  ] as const) {
    test(`${name}: Refused (empty); no line`, async ($, on) => {
      const { lines } = world(on, { files: new Map([[FILE, NOTES]]) })
      await start($)
      expect(await call($, input)).toBe('Refused (empty): "did" is empty or not a string: give one line on what you did with note a1b2c3d4-2. Nothing was recorded.')
      expect(answers(lines())).toEqual([])
    })
  }

  test('a second answer for the same id: a second line', async ($, on) => {
    const { lines } = world(on, { files: new Map([[FILE, NOTES]]) })
    await start($)
    await call($, { id: 'a1b2c3d4-1', did: 'checked it' })
    await call($, { id: 'a1b2c3d4-1', did: 'fixed it after all' })
    expect(answers(lines()).map(line => [line.id, line.did])).toEqual([
      ['a1b2c3d4-1', 'checked it'],
      ['a1b2c3d4-1', 'fixed it after all'],
    ])
  })

  for (const [name, over, event] of [
    ["the file can't be read", { failRead: () => true }, 'fs.read'],
    ["the answer line can't be written", { failWrite: () => true }, 'fs.write'],
  ] as const) {
    test(`${name}: Refused (io); one errors.log line`, async ($, on) => {
      const { w, errors } = world(on, { files: new Map([[FILE, NOTES]]), ...over })
      await start($)
      expect(await call($, { id: 'a1b2c3d4-1', did: 'x' })).toBe(
        `Refused (io): this session's side-look file could not be read or written (${kitWords(event)}). Nothing was recorded; try once more.`,
      )
      expect(w.files.get(FILE)).toBe(NOTES)
      expect(errors().map(e => [e.where, e.message])).toEqual([['answer', kitWords(event)]])
    })
  }

  test("an id of another session's file (before a /clear) is unknown here", async ($, on) => {
    const { w, lines } = world(on, { files: new Map([[FILE, NOTES]]) })
    await start($)
    w.session = OTHER
    expect(await call($, { id: 'a1b2c3d4-1', did: 'x' })).toBe(
      'Refused (unknown-id): got "a1b2c3d4-1", which is not the id of a side-look note of this session (its notes: none). Nothing was recorded.',
    )
    expect(answers(lines())).toEqual([])
    expect(w.files.has(fileFor(OTHER))).toBe(false)
  })

  // Another mod's fork carries the session's tools, this one too once the agent has loaded it, and a tool served at tool.call
  // runs ahead of the permission check that denies a fork's tools: live (the author's machine, 2026-11-17), Haiku's forks called it 3 times in 3
  // sessions, each call with the fork's own agentId. A subagent never gets a note (delivery is the main thread's).
  for (const [name, agentId] of [
    ['a fork', 'a00000000000000f1'],
    ['a subagent', 'agent-1'],
  ] as const) {
    test(`${name}'s call (it carries an agentId): Refused (subagent); no line`, async ($, on) => {
      const { lines } = world(on, { files: new Map([[FILE, NOTES]]) })
      await start($)
      expect(await call($, { id: 'a1b2c3d4-2', did: 'x', agentId })).toBe(
        "Refused (subagent): only the session's main agent records what it did with a side-look note; a side request " +
          'or a subagent answers in its own text. Nothing was recorded.',
      )
      expect(answers(lines())).toEqual([])
    })
  }

  // The agent can only answer a note it was given, and the refusal lists only those: a note a look placed and
  // that waits, or one that was dropped, is not one it has seen.
  test('a note placed but not yet delivered is unknown to the agent: refused and not listed; once delivered it is answered', async ($, on) => {
    const { clock, lines } = world(on, { fork: NOTE })
    await start($)
    await turnStart($)
    await stepSettled($, clock, 20) // placed, waiting: no delivered line yet
    expect(await call($, { id: 'a1b2c3d4-1', did: 'x' })).toBe(
      'Refused (unknown-id): got "a1b2c3d4-1", which is not the id of a side-look note of this session (its notes: none). Nothing was recorded.',
    )
    expect(answers(lines())).toEqual([])
    await batch($) // delivered
    expect(await call($, { id: 'a1b2c3d4-1', did: 'x' })).toMatch(/^Recorded: your answer to a1b2c3d4-1 /)
    expect(answers(lines()).map(line => line.id)).toEqual(['a1b2c3d4-1'])
  })

  test('notes dropped (busy, clear) or never delivered are refused as unknown and not listed: only the delivered ones are', async ($, on) => {
    const text = [
      noteAt(1), lineAt('delivered', 1, { how: 'batch' }),
      noteAt(2), lineAt('dropped', 2, { reason: 'busy' }),
      noteAt(3), lineAt('dropped', 3, { reason: 'clear' }),
      noteAt(4), // placed, then the process ended
      noteAt(5), lineAt('delivered', 5, { how: 'prompt' }),
    ].join('\n')
    const { lines } = world(on, { files: new Map([[FILE, `${text}\n`]]) })
    await start($)
    for (const n of [2, 3, 4]) {
      expect(await call($, { id: `a1b2c3d4-${n}`, did: 'x' })).toBe(
        `Refused (unknown-id): got "a1b2c3d4-${n}", which is not the id of a side-look note of this session (its notes: a1b2c3d4-1, a1b2c3d4-5). Nothing was recorded.`,
      )
    }
    expect(answers(lines())).toEqual([])
    expect(await call($, { id: 'a1b2c3d4-5', did: 'x' })).toMatch(/^Recorded: /)
  })

  test("the session id can't be read: Refused (io), and one errors.log line", async ($, on) => {
    const { w, errors } = world(on, { files: new Map([[FILE, NOTES]]) })
    await start($)
    w.failId = true
    expect(await call($, { id: 'a1b2c3d4-1', did: 'x' })).toBe(
      `Refused (io): this session's side-look file could not be read or written (${kitWords('session.id')}). Nothing was recorded; try once more.`,
    )
    expect(errors().map(e => [e.where, e.message])).toEqual([['answer', kitWords('session.id')]])
    expect(w.files.get(FILE)).toBe(NOTES)
  })

  test('a torn last line: its note is skipped, the others answer', async ($, on) => {
    const { lines } = world(on, { files: new Map([[FILE, `${NOTES}${noteAt(4).slice(0, 30)}`]]) })
    await start($)
    expect(await call($, { id: 'a1b2c3d4-4', did: 'x' })).toMatch(/^Refused \(unknown-id\): .*\(its notes: a1b2c3d4-1, a1b2c3d4-2, a1b2c3d4-3\)/)
    expect(await call($, { id: 'a1b2c3d4-3', did: 'x' })).toMatch(/^Recorded: /)
    expect(answers(lines()).length).toBe(1)
  })
})

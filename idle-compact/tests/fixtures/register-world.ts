// The world the register tests run in, and the helpers they share. The register tests are several files, one per subject: before Claude Code 2.1.349
// the test kit could lose the end of a file's report on a loaded host (seen with a report of about 320 KB), and the file then read as not loaded.
// This module holds what more than one of them needs: the engine beneath the mod, every call it
// makes answered here and counted. A test file imports what it uses; the module's own state (`engine`, the world last made) is per test file, as each file runs in a child of its own.
import { expect, mock } from 'claude-code/testing'
import type { Engine } from 'claude-code/testing'
import type { AgentInfo, ModelForkResult, ModelUsage, On } from 'claude-code'
import { MIN, T0, ID, LOG, CONFIG, PROGRESS, UNLESS, GO_ON, WOKEN, tline } from './world-base'
import { extDefaults, extExists, extRead, extRun, extWrite } from './world-ext'
import type { ExtWorld } from './world-ext'

// The test world is three files: this one; world-base.ts, the base values; and world-ext.ts, its side of the seam in hooks/machine.ts, which answers
// nothing as shipped. A test file imports all of it from here.
export { MIN, T0, ID, LOG, CONFIG, PROGRESS, UNLESS, tline, WOKEN } from './world-base'
export * from './world-ext'

export const SUMMARY = [{ role: 'user' as const, text: 'the summary', toolUses: [] }]

/** Another session: what `$.session.id()` answers after a /clear, and the id an ask from elsewhere carries. */
export const OTHER_SESSION = 'bbbbbbbb-5555-6666-7777-888888888888'

/** The ask as the mod writes it to $.state, in the order its writes print: the file the agent named, and the session it asked in. */
export const ASKED = JSON.stringify({ progress: PROGRESS, session: ID })

/**
 * What the mod catches when the `session.compact` fake throws (`compactThrows`, `refuseInTurn`): the test kit skips the throwing
 * hook and hands the mod this text in place of the fake's. The words depend on the call: a throwing `process.run` fake gives
 * KIT_RUN_WORDS, one of `session.id` gives `no implementation for session.id` (register-switch.test.ts, KIT_ID_WORDS), and one of
 * `env.get` gives `no implementation for env.get`. So a test can pin that the words the mod caught reach the log and the wake-up unchanged, but not which text
 * the engine threw: the live checks hold the engine's.
 */
export const KIT_WORDS = 'test: next() passed an argument with messages that are not a list'

/** The same for a `process.run` call whose fake threw: the test kit's words, whatever the fake threw (the test kit's report shows the fake's own text when a test fails). */
export const KIT_RUN_WORDS = 'no implementation for process.run'

/** What a warm fork of a session of this many tokens costs: the context read from the cache, a few tokens written. */
export const warmFor = (context: number): ModelUsage => ({ input_tokens: 41, output_tokens: 3, cache_read_input_tokens: context, cache_creation_input_tokens: 160 })

export const KEEP_OUTCOMES = ['kept-alive', 'keep-alive-stopped']

/**
 * The test kit gives a test 5 s, and a loaded host takes longer than that for a test that runs hours of mocked clock (a wait through the keep-alive's
 * windows to its cap, the 13th window). On the author's machine, in loaded runs: 27 tests without a limit of their own took 1.0 to 3.2 s (the slowest at
 * load 69, and 5.09 s in another run at a heavy load); the 13th-window test took 9.97 s at loads of 52 to 69 where it took 1.65 to 2.68 s at loads of 15 to 31;
 * two such tests failed at 5003 and 5002 ms at loads of 165 to 224; four more took 1.0 to 1.7 s at loads of 24 to 28. 60 s is six times the slowest of
 * those (9.97 s); nothing else about these tests is loosened. Every test in a register file carries it: each runs the world and the mod's clock, and a test that reaches an hour of mocked
 * clock through a helper takes as long as one that advances it itself.
 */
export const LONG = { timeoutMs: 60_000 }

/** The decision's lines alone: the keep-alive's are checked where it is the subject. */
export const decided = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => !KEEP_OUTCOMES.includes(line.outcome as string))

// This process, and the session record Claude Code keeps for it (<config dir>/sessions/<pid>.json). The engine names the pid
// to the mod as CLAUDE_PID ($.process.hookEnv); from 2.1.334 it refuses a read of /proc/self/stat (the fake's fs.read below).
export const OWN_PID = 4242

export const OWN_START = '1234567'

export const record = (pid: number, procStart: string | undefined, over: Record<string, unknown> = {}) =>
  JSON.stringify({ pid, sessionId: ID, kind: 'interactive', ...(procStart === undefined ? {} : { procStart }), ...over })

/** /proc/<pid>/stat: the name (field 2) may hold spaces and brackets; field 22 is the start time. */
export const statOf = (pid: number, start: string) =>
  `${pid} (claude (code) x) S 1 ${pid} ${pid} 0 -1 4194560 100 0 0 0 1 1 0 0 20 0 5 0 ${start} 1000000 500 18446744073709551615\n`

export type World = ExtWorld & {
  tokens: number | undefined
  cacheTtl: '5m' | '1h' | undefined // the main conversation's prompt cache as $.session.usage() gives its lifetime; undefined: the engine gives none
  usageTakes: number // how long a read of the context takes on the mocked clock, in ms
  draft: string | undefined // undefined: the box answers without a text
  fill: { isFilled: boolean; refusal?: 'no_composer' | 'dialog' } // the engine's own answer; the test kit strips a hook's `refusal`, so no test here gives one
  hold: { exitCode: number; stdout: string } | 'throw' // what compact-hold answers of ID, whose hold is then on file; NOT_HELD: no file, so nothing is run
  compactThrows: number // how many compact calls throw before one succeeds
  compactSkip: string | undefined // a PreCompact hook that says no, with this reason
  compactTakes: number // how long a compaction runs on the mocked clock, in ms
  settings: Record<string, unknown> // what the settings files hold
  env: Record<string, string> // what $.env.get answers from: the environment, which a test can change (a variable not listed is unset)
  records: Map<string, string> // <config dir>/sessions: file name -> text
  sessionsMissing: boolean // the sessions folder isn't there
  hookEnv: Record<string, string> | 'throw' // what $.process.hookEnv answers: CLAUDE_PID is our own pid
  refused: string[] // every $.fs.read the engine refused because its path names this process (2.1.334)
  procs: Map<number, string> // running processes: pid -> start time (field 22 of /proc/<pid>/stat); ours is one
  session: string // what $.session.id() answers: a /clear changes it, as it does in the engine (the live checks of 2026-11-12)
  noProc: boolean // the host has no /proc (macOS)
  afterHold: ((run: number) => void) | undefined // runs after each answer on the hold, by its file or by compact-hold (1 at the ask's accept, 2 at the turn end), as a /clear queued behind the turn does
  calls: Record<string, number>
  readPaths: string[] // every path under the sessions folder that was read
  unreadable: Set<string> // what is there but can't be read: a session record by its name, any other file by its path
  stale: Record<string, unknown> // what $.state answers for a key until the mod writes it: a value from before this worker started
  wiped: Set<string> // keys whose $.state a /clear emptied (clearSession): they answer none until the mod writes them again
  fork: ModelForkResult | 'throw' | 'warm' // what $.model.fork answers; 'warm': a hit for the context as it stands (`tokens`), at any size
  forkTakes: number // how long a fork runs on the mocked clock, in ms
  forks: Record<string, unknown>[] // what each fork was asked
  order: string[] // decidedStep's and keep's writes, and the compact and fork calls, in the order they happened
  files: Map<string, string>
  failWrite: (text: string) => boolean // a log write that fails: the disk is full, say
  notices: string[] // the lines $.ui.log put in the session
  submitWaits: Promise<void> | undefined // a $.prompt.submit that waits for this, as one queued behind a running turn does
  insideCompact: (() => Promise<void>) | undefined // runs inside a compaction, before the SessionStart the fake raises after it (a /clear queued behind it, say)
  // The ask's part of the engine
  registered: Record<string, unknown>[] // each tool $.tool.register declared
  kinds: Map<string, 'file' | 'dir' | 'other'> // what $.fs.stat finds at a path; a path not listed leads nowhere
  instructions: unknown[] // what each $.session.compact call was told
  submit: 'sent' | { drop: string } | 'throw' // what $.prompt.submit answers
  submits: { text: string; origin: unknown; notices: number; logged: string }[] // each prompt submitted, with the notices shown and the log as it stood then
  settingsContext: string[] | undefined // what the person's own SessionStart hooks add
  // The turn's part
  batchContext: string[] | undefined // what the person's own PostToolBatch hooks add
  inTurn: boolean // the main loop's turn is running: set by its request, cleared by its turn end
  refuseInTurn: boolean // a compaction during a turn is refused, as the engine refuses it ("a turn is running"): on by default, so a test that means a compaction gives its request the turn end the engine would
  // Own work's part
  agents: AgentInfo[] | 'throw' // what $.agent.list() answers: the session's subagents and their status
  stopContext: string[] | undefined // what the person's own Stop and SubagentStop hooks answer with (a block's reason, say)
  written: Record<string, unknown> // the last value the mod wrote under each key of $.state (a test's engine has no $.state to read)
  model: string // what $.session.model() answers
  // The engine's task registry: Stop and SubagentStop carry the whole of it in their background_tasks, as seen on 2.1.326
  tasks: unknown[] // what runs in the background now: what the last Stop reported, until a test changes it (a shell stopped from the tasks dialog raises no hook)
  crons: unknown[] // the session's scheduled jobs, the same
  // The transcript, at the path $.session.info() names, read back through dd
  transcript: string | undefined // the transcript's text of the conversation ID; undefined: no file is there
  otherTranscript: string | undefined // the same for OTHER_SESSION, in the same folder
  project: string // the folder the transcripts are in: a session that enters a git worktree takes its own to another
  namedTranscript: string | undefined // what $.session.info() answers as the transcript's path; undefined: <project>/<w.session>.jsonl
  ddReads: { skip: number; count: number }[] // each dd read: where it started and how many bytes
  ddFiles: string[] // the file of each dd read
  ddFails: boolean // dd answers exit 1
  hang: Set<string> // commands (argv[0]) that hang: they run until the timeout the mod gave them, then throw as the engine does
  recordTakes: number // how long a read of the ask's record takes on the mocked clock, in ms
  stateTakes: number // how long each read of $.state takes on the mocked clock, in ms: a tick's idle part is where it spends its time (a switch can land inside it)
  insideRecordWrite: (() => Promise<void>) | undefined // runs once inside the next write of an ask's record (a switch landing in its few milliseconds), before it is stored
  onCompact: (() => Promise<void>) | undefined // runs at the start of the next $.session.compact call, before the engine answers it (a switch starting as the call arrives)
  runs: { program: string; cwd: string | undefined }[] // each $.process.run: its program's file name and the folder it named
  getFails: string | undefined // the $.state key whose read the engine fails (`turn`: the second part of a tick reads it first)
  registerTakes: number // how long $.tool.register takes on the mocked clock, in ms (a tick can land inside a session.start's registration)
  registerThrows: string | undefined // the engine rejects $.tool.register with this message (no in-process MCP server registrar, a server already named like the plugin)
  idThrows: number // how many of the next `$.session.id()` reads the engine fails to answer (Infinity: every one until a test sets it to 0)
  readTakes: number // each read of the clock is this much later than the one before, in ms, as a real clock's reads are
  stepTakes: number // how long a model request takes to be answered on the mocked clock, in ms
}

// A SessionStart carries the session's id, as the engine raises it (its `session_id`: the one the hook's input holds). The test kit fills a
// `session_id` a test leaves out with an id of its own, a random one that no session here has, so `sessionStart`
// below fills it with the id the engine answers now (`w.session`) wherever a test does not name another.
let currentWorld: World | undefined

export const currentId = () => (currentWorld as World).session

export type SessionStartInput = Parameters<Engine['classic']['SessionStart']>[0]

/** A SessionStart of the main session (or a subagent's, with `agent_id`), as the engine raises it: the session's own id unless the test names one. */
export const sessionStart = ($: Engine, input: SessionStartInput) => $.classic.SessionStart({ session_id: currentId(), ...input })

/** Nobody asked to keep the session: no hold is on file, and compact-hold is not run. */
export const NOT_HELD = { exitCode: 0, stdout: JSON.stringify({ session: ID, held: false }) }

/** The engine beneath the mod: every call it makes is answered here, and counted. */
export function world(on: On, over: Partial<World> = {}, env: Record<string, string> = { HOME: '/home/someone' }) {
  const w: World = {
    tokens: 250_000,
    cacheTtl: '1h',
    usageTakes: 0,
    draft: '',
    fill: { isFilled: true },
    hold: NOT_HELD,
    compactThrows: 0,
    compactSkip: undefined,
    compactTakes: 0,
    settings: {},
    env: { ...env },
    records: new Map([[`${OWN_PID}.json`, record(OWN_PID, OWN_START)]]),
    sessionsMissing: false,
    hookEnv: { CLAUDECODE: '1', CLAUDE_CODE_SESSION_ATTENDED: '1', CLAUDE_PID: String(OWN_PID) },
    refused: [],
    procs: new Map([[OWN_PID, OWN_START]]),
    session: ID,
    noProc: false,
    afterHold: undefined,
    calls: {},
    readPaths: [],
    unreadable: new Set(),
    stale: {},
    wiped: new Set(),
    fork: 'warm',
    forkTakes: 0,
    forks: [],
    order: [],
    files: new Map(),
    failWrite: () => false,
    notices: [],
    submitWaits: undefined,
    insideCompact: undefined,
    registered: [],
    kinds: new Map([[PROGRESS, 'file']]),
    instructions: [],
    submit: 'sent',
    submits: [],
    settingsContext: undefined,
    batchContext: undefined,
    inTurn: false,
    refuseInTurn: true,
    agents: [],
    stopContext: undefined,
    written: {},
    model: 'claude-haiku-5-5',
    tasks: [],
    crons: [],
    transcript: transcriptOf(tline(T0 - MIN)), // one reply
    otherTranscript: transcriptOf(tline(T0 - MIN)),
    project: `${env.CLAUDE_CONFIG_DIR || `${env.HOME}/.claude`}/projects/-work`,
    namedTranscript: undefined,
    ddReads: [],
    ddFiles: [],
    ddFails: false,
    hang: new Set(),
    recordTakes: 0,
    stateTakes: 0,
    insideRecordWrite: undefined,
    onCompact: undefined,
    runs: [],
    getFails: undefined,
    registerTakes: 0,
    registerThrows: undefined,
    idThrows: 0,
    readTakes: 0,
    stepTakes: 0,
    ...extDefaults(),
    ...over,
  }
  currentWorld = w
  const count = (name: string) => {
    w.calls[name] = (w.calls[name] ?? 0) + 1
  }
  /** The text of the transcript file at `path` as things stand: ID's and OTHER_SESSION's lie in `w.project`, and no other path holds one. */
  const transcriptAt = (path: string) =>
    path === `${w.project}/${ID}.jsonl` ? w.transcript : path === `${w.project}/${OTHER_SESSION}.jsonl` ? w.otherTranscript : undefined
  let later = 0 // how far the reads have moved the clock on (readTakes)
  const ticking = ((name: string, ...rest: unknown[]) => {
    if (name === 'clock.now') {
      const read = rest[rest.length - 1] as (...a: unknown[]) => unknown
      rest[rest.length - 1] = async (...a: unknown[]) => ({ value: ((await read(...a)) as { value: number }).value + (later += w.readTakes) })
    }
    return (on as unknown as (...a: unknown[]) => unknown)(name, ...rest)
  }) as unknown as On
  const clock = mock.clock(ticking, { now: T0 })
  on('env.get', (_, e) => ({ value: w.env[e.name] })) // mock.env answers from a copy that can't change
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.end', (_, e) => ({ sessionId: e.sessionId })) // the engine's end step: it answers the event; the test's endConversation empties $.state after it
  on('session.id', () => {
    if (w.idThrows > 0) {
      w.idThrows -= 1
      throw new Error('the engine could not answer the id') // the test kit hands the mod its own words in place of these
    }
    return { value: w.session }
  })
  on('session.model', () => ({ value: w.model }))
  on('session.info', () => {
    count('info')
    return { value: { transcriptPath: w.namedTranscript ?? `${w.project}/${w.session}.jsonl` } }
  })
  on('session.usage', async () => {
    count('usage')
    if (w.usageTakes > 0) await clock.sleep(w.usageTakes)
    if (w.tokens === -1) throw new Error('no usage') // a read that fails
    const promptCache = w.cacheTtl === undefined ? {} : { promptCache: { isWarm: true, ttl: w.cacheTtl } }
    return { value: { startedAt: T0, context: { tokens: w.tokens, window: 1_000_000 }, rateLimits: [], ...promptCache } }
  })
  on('prompt.read', () => {
    count('draft')
    return { value: { text: w.draft as string, cursor: (w.draft ?? '').length } } // as string: the types never let a box lack its text
  })
  on('prompt.fill', () => {
    count('fill')
    return w.fill
  })
  // compact-hold where the mod runs it: its plugin folder beside the mod's, under the config dir this world's environment names, and the folder of its holds (core.ts, holdOf)
  const holdPath = `${env.CLAUDE_CONFIG_DIR || `${env.HOME}/.claude`}/skills/compact-hold/bin/compact-hold`
  const holds = `${env.CLAUDE_CONFIG_DIR || `${env.HOME}/.claude`}/compact-holds/`
  const ran = (exitCode: number, stdout = '', stderr = '') => ({ value: { exitCode, stdout, stderr, isStdoutTruncated: false, isStderrTruncated: false } })
  on('process.run', async (_, e) => {
    const [command, ...args] = e.argv
    w.runs.push({ program: String(command).split('/').pop() as string, cwd: e.init?.cwd })
    // The session's folder is gone in every test's world, as a git worktree the session removed itself (seen 2026-12-22): a
    // program starts in that folder unless the call names one, and '/' is the only one here, so any other fails to start.
    if (e.init?.cwd !== '/') throw new Error(`ENOENT: no such file or directory, posix_spawn '${command}'`)
    if (w.hang.has(command as string)) {
      // The engine's own answer past the timeout (2.1.327): the call throws (the test kit hands the mod its own words in its place).
      const timeoutMs = e.init?.timeoutMs
      expect(typeof timeoutMs).toBe('number') // a call that gave none would pass for a timeout
      count(`hung ${command}`)
      await clock.sleep(timeoutMs as number)
      throw new Error(`aborted: still running after ${timeoutMs} ms`)
    }
    if (command === holdPath) {
      count('hold')
      // The id holdOf asks about: the one it is given (the ask's own at an asked turn end; the tick's in the idle decision), or the engine's,
      // which it reads first, before its try. Only ID's hold is ever on file here (`w.hold`; the fs.exists fake below).
      expect(e.argv).toEqual([holdPath, 'status', '--json', ID])
      if (w.hold === 'throw') throw new Error('spawn failed')
      const answer = { value: { ...w.hold, stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
      w.afterHold?.(w.calls.hold as number)
      return answer
    }
    if (command === 'dd') {
      count('dd')
      // dd if=PATH iflag=skip_bytes,count_bytes skip=S count=N status=none: those bytes, as text (lossy, as the engine reads it)
      expect([args[1], args[4]]).toEqual(['iflag=skip_bytes,count_bytes', 'status=none'])
      expect(args[0]).toMatch(/^if=\/.*\/[0-9a-f-]{36}\.jsonl$/)
      const file = (args[0] as string).slice('if='.length)
      const [skip, n] = [Number((args[2] as string).slice('skip='.length)), Number((args[3] as string).slice('count='.length))]
      w.ddReads.push({ skip, count: n })
      w.ddFiles.push(file)
      if (w.ddFails) return ran(1, '', 'dd: an I/O error')
      const text = transcriptAt(file)
      if (text === undefined) return ran(1, '', `dd: failed to open '${file}': No such file or directory`)
      const bytes = new TextEncoder().encode(text)
      return ran(0, new TextDecoder().decode(bytes.slice(skip, skip + n)))
    }
    const answered = await extRun(w, e, { count, clock, ran })
    if (answered !== undefined) return answered
    throw new Error(`the world runs no ${command}`)
  })
  on('session.compact', async (_, e) => {
    count('compact')
    w.order.push('compact')
    w.instructions.push(e.instructions)
    if (w.onCompact !== undefined) {
      const inside = w.onCompact
      w.onCompact = undefined
      await inside()
    }
    if (w.refuseInTurn && w.inTurn) throw new Error('a turn is running (t1)') // the test kit hands the mod its own words in place of these
    if (w.compactTakes > 0) await clock.sleep(w.compactTakes)
    if (w.compactThrows > 0) {
      w.compactThrows -= 1
      throw new Error('the engine refused it') // the test kit hands the mod its own words in place of these (see 'the ask: the turn end')
    }
    if (w.compactSkip !== undefined) return { skip: w.compactSkip }
    await w.insideCompact?.()
    if (engine !== undefined) await sessionStart(engine, { source: 'compact' }) // as the engine raises it after the boundary, whoever compacted
    w.tokens = undefined // no figure until the next response
    return {
      messages: SUMMARY,
      tokensBefore: 250_000,
      tokensAfter: 21_000,
      usage: { input_tokens: 9, output_tokens: 3000, cache_read_input_tokens: 249_000, cache_creation_input_tokens: 0 },
    }
  })
  on('model.fork', async (_, e) => {
    count('fork')
    w.order.push('fork')
    w.forks.push({ ...e })
    if (w.forkTakes > 0) await clock.sleep(w.forkTakes)
    if (w.fork === 'throw') throw new Error('the fork broke')
    // A fork is a forked agent run, and its end raises SubagentStop with the session's in-flight backgrounded tasks (seen on
    // 2.1.326: the mod's own hook sees it).
    await engine?.classic.SubagentStop({ stop_hook_active: false, agent_id: 'fork', agent_type: 'fork', agent_transcript_path: '/t/fork.jsonl', background_tasks: w.tasks, session_crons: w.crons } as never)
    if (w.fork === 'warm') return { value: { isAnswered: true, text: '.', usage: warmFor(w.tokens ?? 0) } }
    return { value: w.fork }
  })
  // The heartbeat's ticks are what read most values of state: four per tick (the idle part's lastStep, decidedStep and keep,
  // and askTick's turn; `background` is read only by a decision's checks), so a count of these reads counts ticks.
  on('state.get', (_, e, next) => {
    count('stateGet')
    const answer = () => {
      if (w.getFails === e.key) return { deny: 'the store could not be read' } as never // a hook that throws is skipped by the test kit, a denial is not
      if (w.wiped.has(e.key)) return { value: { value: null, version: 0 } } as never // as the engine answered at a /clear (live, 2026-11-20): none
      if (e.key in w.stale) return { value: { value: w.stale[e.key], version: 1 } } as never
      return next(e)
    }
    return w.stateTakes > 0 ? clock.sleep(w.stateTakes).then(answer) : answer() // a read that takes time on the mocked clock; synchronous when it takes none
  })
  on('state.set', (_, e, next) => {
    w.wiped.delete(e.key)
    delete w.stale[e.key]
    w.written[e.key] = e.value
    if (e.key === 'decidedStep') w.order.push(`decided ${e.value}`)
    if (e.key === 'keep') w.order.push(`keep ${JSON.stringify(e.value)}`)
    if (e.key === 'ask') w.order.push(`ask ${JSON.stringify(e.value)}`)
    return next(e)
  })
  const sessions = `${env.CLAUDE_CONFIG_DIR || `${env.HOME}/.claude`}/sessions`
  on('fs.exists', (_, e) => {
    count('exists')
    if (e.path === '/proc/stat') return { value: !w.noProc }
    if (e.path.startsWith(holds)) {
      // A switch can land between the id's read and this one (the gate describe of register-switch.test.ts lands one in each gate's read and in each act's call), so
      // the other session's hold is asked about too: it has none. A hold on file is counted, and `afterHold` run, at compact-hold's own run (above).
      const id = e.path.slice(holds.length)
      expect([ID, OTHER_SESSION]).toContain(id)
      if (id === ID && w.hold !== NOT_HELD) return { value: true }
      count('hold')
      w.afterHold?.(w.calls.hold as number)
      return { value: false }
    }
    if (transcriptAt(e.path) !== undefined) return { value: true }
    const pid = /^\/proc\/(\d+)\/stat$/.exec(e.path)?.[1]
    const known = extExists(w, e.path, count)
    if (known !== undefined) return known
    return { value: pid !== undefined ? w.procs.has(Number(pid)) : w.files.has(e.path) }
  })
  on('fs.list', (_, e) => {
    count('sessions')
    if (e.path !== sessions || w.sessionsMissing) throw new Error('ENOENT')
    const entry = (name: string) => ({ name, kind: 'file' as const, size: 1, mtimeMs: 0, isLink: false })
    return { value: [...[...w.records.keys()].map(entry), entry('notes.txt')] } // other files sit beside the records
  })
  on('settings.read', () => {
    count('settings')
    return { value: w.settings }
  })
  on('ui.log', (_, e) => {
    if (e.to === 'transcript') w.notices.push(e.text)
    return { value: undefined }
  })
  on('process.hookEnv', () => {
    count('hookEnv')
    if (w.hookEnv === 'throw') throw new Error('a program start was refused')
    return { value: w.hookEnv }
  })
  // 2.1.334 refuses a $.fs read of a /proc path that names its own process (/proc/self, /proc/thread-self, its own pid; code
  // UNHELD), as seen live on 2026-12-02; another process's /proc/<pid>/stat still reads.
  const ownProc = new RegExp(`^/proc/(self|thread-self|${OWN_PID})/`)
  on('fs.read', async (_, e) => {
    if (ownProc.test(e.path)) {
      w.refused.push(e.path)
      throw Object.assign(new Error('it names this process'), { code: 'UNHELD' })
    }
    const pid = /^\/proc\/(\d+)\/stat$/.exec(e.path)?.[1]
    if (pid !== undefined) {
      const start = w.procs.get(Number(pid))
      if (start === undefined) throw new Error('ENOENT')
      return { value: start === '!' ? 'not a stat line' : statOf(Number(pid), start) }
    }
    if (e.path.startsWith(`${sessions}/`)) {
      const name = e.path.slice(sessions.length + 1)
      w.readPaths.push(name)
      const text = w.unreadable.has(name) ? undefined : w.records.get(name)
      if (text === undefined) throw new Error('EACCES')
      return { value: text }
    }
    const read = await extRead(w, e.path, count, clock) // world-ext.ts's own files, if it has any
    if (read !== undefined) return read
    if (e.path.endsWith('.ask.json') && w.recordTakes > 0) await clock.sleep(w.recordTakes)
    if (w.unreadable.has(e.path)) throw new Error('EACCES')
    return { value: w.files.get(e.path) ?? '' }
  })
  on('fs.write', async (_, e) => {
    if (e.path.endsWith('.ask.json') && w.insideRecordWrite !== undefined) {
      const inside = w.insideRecordWrite
      w.insideRecordWrite = undefined
      await inside()
    }
    extWrite(w, e.path, count)
    if (w.failWrite(e.text)) throw new Error('ENOSPC')
    w.files.set(e.path, e.text)
    return { value: undefined }
  })
  on('turn.step', async function* (_, e) {
    if (e.agentId === undefined) w.inTurn = true
    if (w.stepTakes > 0) await clock.sleep(w.stepTakes)
    return { turnId: e.turnId, index: e.index, answer: '', toolUses: [], stopReason: 'end_turn', usage: null }
  })
  on('tool.register', async (_, e) => {
    count('register')
    w.registered.push({ ...e })
    if (w.registerTakes > 0) await clock.sleep(w.registerTakes)
    if (w.registerThrows !== undefined) throw new Error(w.registerThrows)
    return { value: { tool: `mcp__idle-compact__${e.name}` } }
  })
  on('fs.stat', (_, e) => {
    const transcript = transcriptAt(e.path)
    if (transcript !== undefined) return { value: { kind: 'file', size: new TextEncoder().encode(transcript).length, mtimeMs: 0, isLink: false } }
    if (w.files.has(e.path)) return { value: { kind: 'file', size: (w.files.get(e.path) ?? '').length, mtimeMs: 0, isLink: false } }
    const kind = w.kinds.get(e.path)
    if (kind === undefined) throw new Error('ENOENT')
    return { value: { kind, size: 1, mtimeMs: 0, isLink: false } }
  })
  on('prompt.submit', async (_, e) => {
    count('submit')
    w.order.push('submit')
    await w.submitWaits
    w.submits.push({ text: e.text, origin: e.origin, notices: w.notices.length, logged: w.files.get(LOG) ?? '' })
    if (w.submit === 'throw') throw new Error('the queue broke')
    return w.submit === 'sent' ? { text: e.text, origin: e.origin } : w.submit
  })
  on('turn.complete', (_, e) => {
    if (e.agentId === undefined) w.inTurn = false
    return { text: e.answer }
  })
  on('classic.SessionStart', () => (w.settingsContext === undefined ? {} : { additionalContext: w.settingsContext }))
  on('classic.StopFailure', () => ({}))
  on('classic.PostToolBatch', () => (w.batchContext === undefined ? {} : { additionalContext: w.batchContext }))
  on('classic.Stop', (_, e) => {
    w.tasks = Array.isArray(e.background_tasks) ? e.background_tasks : [] // what a Stop reports is what the registry holds
    w.crons = Array.isArray(e.session_crons) ? e.session_crons : []
    return w.stopContext === undefined ? {} : { additionalContext: w.stopContext }
  })
  on('classic.SubagentStop', (_, e) => {
    if (Array.isArray(e.background_tasks)) w.tasks = e.background_tasks // what any agent's stop reports is what the registry holds
    if (Array.isArray(e.session_crons)) w.crons = e.session_crons
    return w.stopContext === undefined ? {} : { additionalContext: w.stopContext }
  })
  on('turn.start', (_, e) => ({ turnId: e.turnId }))
  on('agent.list', () => {
    count('agents')
    if (w.agents === 'throw') throw new Error('the list broke')
    return { value: w.agents }
  })
  const lines = () => (w.files.get(LOG) ?? '').split('\n').filter(Boolean).map(line => JSON.parse(line))
  return { w, clock, lines }
}

/** The test's engine, which the fake's compaction raises SessionStart on (set by start: every test that compacts has started its session). */
export let engine: Engine | undefined

/** Makes `$` the engine the fake's compaction and fork raise their events on. `start` does it; a test that raises a hook before session.start has returned does it itself (`engine` is read-only to a test file). */
export function useEngine($: Engine) {
  engine = $
}

export async function start($: Engine, isInteractive = true) {
  engine = $
  const w = currentWorld as World
  if (!isInteractive && w.hookEnv !== 'throw') w.hookEnv = { ...w.hookEnv, CLAUDE_CODE_SESSION_ATTENDED: '0' } // as Claude Code sets it in a `-p` run
  await $.session.start({ cwd: '/work', surface: isInteractive ? 'terminal' : null, isInteractive })
}

export async function request($: Engine, agentId?: string) {
  const input = { turnId: 't1', index: 0, model: 'haiku', messageCount: 4, ...(agentId ? { agentId } : {}) }
  const stream = $.turn.step(input)
  for await (const _ of stream) {
    // the response's pieces
  }
  await stream.result
}

/** Every key the mod keeps in $.state (types/index.d.ts): a /clear empties them all. */
export const STATE_KEYS = ['lastStep', 'decidedStep', 'keep', 'ask', 'turn', 'background']

/**
 * A /clear as Claude Code runs it (seen live, 2.1.330): the session has a new id and its $.state
 * starts empty (a SessionStart of source `clear` read none of the old id's values), while the worker, its heartbeat and its
 * module state go on and `session.start` is not raised again. The new id is `to`.
 */
export async function clearSession($: Engine, w: World, to = OTHER_SESSION) {
  await endConversation($, w, 'clear')
  w.session = to
  await sessionStart($, { source: 'clear', session_id: to })
}

/**
 * The end of the conversation a /clear or an in-process /resume leaves, as the engine does it (seen live on 2.1.333, 2026-12-01):
 * `session.end` is raised with the reason and the ending session's id, then the engine empties $.state, and the SessionStart of the new conversation follows 2 to 58 ms after the `session.end` (that is the whole gap, not the emptying alone). A test that wants a tick inside that gap stops after this. `ending` is the id the event names: the
 * engine's own answer (`w.session`), unless the test is inside the lag after an in-process /resume, where the conversation that ends is the
 * resumed one while `$.session.id()` still answers the old id.
 */
export async function endConversation($: Engine, w: World, reason: 'clear' | 'resume', ending = w.session) {
  await $.session.end({ reason, sessionId: ending, resume: { id: ending } })
  for (const key of STATE_KEYS) {
    w.wiped.add(key)
    delete w.stale[key]
    delete w.written[key]
  }
}

/**
 * An in-process /resume of another conversation `to`: `session.end`, the store emptied, then the SessionStart (source `resume`) whose id is
 * the new one. `$.session.id()` (`w.session`) goes on answering the old id for a moment after the hook (14 to 249 ms on 2.1.333, up to 6.5
 * s on 2.1.332: live runs, upper bounds; a /clear, and a /resume of the open conversation, had the engine answering the hook's own id at
 * the hook): a test that means the lag leaves it, and sets `w.session = to` when the engine catches up (`resumeAndCatchUp` does both).
 */
export const resumeSession = async ($: Engine, w: World, to: string) => {
  await endConversation($, w, 'resume')
  await sessionStart($, { source: 'resume', session_id: to })
}

/** An in-process /resume with the engine's id caught up at once. */
export const resumeAndCatchUp = async ($: Engine, w: World, to: string) => {
  await resumeSession($, w, to)
  w.session = to
}

// The ask: the tool an agent calls at a milestone, the compaction at its turn's end, the wake-up, and the reminder.
export const TOOL = 'mcp__idle-compact__compact_when_done'

export const ASK_OUTCOMES = ['ask-refused', 'ask-compacted', 'ask-skipped']

export const asks = <T extends { outcome?: unknown }>(lines: T[]) => lines.filter(line => ASK_OUTCOMES.includes(line.outcome as string))

export const HELD = { hold: { exitCode: 0, stdout: JSON.stringify({ session: ID, held: true }) } } satisfies Partial<World>

/** The ask's record: <config dir>/idle-compact/<session id>.ask.json. */
export const ASK_RECORD = `/home/someone/.claude/idle-compact/${ID}.ask.json`

/** A call of the tool, as the model makes it; the answer's text. */
export async function call($: Engine, input: Record<string, unknown> = { progress: PROGRESS }): Promise<string> {
  const answer = await $.tool.call({ tool: TOOL, ...input } as never)
  return (answer as { result?: unknown }).result as string
}

/** The end of a turn, then whatever its hook left running, as far as it goes without the clock moving. */
export async function turnEnd($: Engine, clock: { settle(): Promise<void> }, reason: 'answer' | 'aborted' | 'error' = 'answer', agentId?: string) {
  await $.turn.complete({ answer: 'done', durationMs: 1, isAborted: reason === 'aborted', turnId: 't1', reason, ...(agentId ? { agentId } : {}) })
  await clock.settle()
}

/** A batch of the main loop's tool calls (`calls` of them, run in parallel), or a subagent's; what the hooks answered. */
export async function batch($: Engine, agentId?: string, calls = 1) {
  const tool_calls = Array.from({ length: calls }, (_, i) => ({ tool_name: 'Bash', tool_input: { command: 'ls' }, tool_use_id: `toolu_${i}`, tool_response: 'ok' }))
  return $.classic.PostToolBatch({ session_id: currentId(), tool_calls, ...(agentId ? { agent_id: agentId, agent_type: 'general-purpose' } : {}) })
}

/** The snapshot of background work as the mod writes it: how many of the tasks are the session's own work. */
export const snapshot = (tasks: number) => ({ tasks })

/** A turn's start, the main loop's or a subagent's. */
export async function turnStart($: Engine, turnId = 't1', agentId?: string) {
  await $.turn.start({ text: 'go on', turnId, ...(agentId ? { agentId } : {}) })
}

/** A shell in the Stop's background_tasks, as seen on 2.1.326. */
export const shellTask = (i: number) => ({ id: `b${i}`, type: 'shell', status: 'running', description: `sleep 4000 (${i})`, command: 'sleep 4000' })

export const cronTask = (i: number) => ({ id: `c${i}`, schedule: '*/5 * * * *', recurring: true, prompt: 'check the build' })

/** The main loop's Stop (or a subagent's), with this many background tasks and session crons; what the hooks answered. */
export async function stopHook($: Engine, tasks: number, crons = 0, agentId?: string) {
  return $.classic.Stop({
    session_id: currentId(),
    stop_hook_active: false,
    background_tasks: Array.from({ length: tasks }, (_, i) => shellTask(i)),
    session_crons: Array.from({ length: crons }, (_, i) => cronTask(i)),
    ...(agentId ? { agent_id: agentId, agent_type: 'general-purpose' } : {}),
  })
}

/** A SubagentStop (any agent's: a subagent's, or the mod's own fork's) with these background tasks and crons; undefined: the arrays are not in the input. */
export const subagentStop = ($: Engine, tasks?: unknown[], crons?: unknown[], agentId = 'a1') =>
  $.classic.SubagentStop({
    stop_hook_active: false,
    agent_id: agentId,
    agent_type: 'general-purpose',
    agent_transcript_path: `/t/${agentId}.jsonl`,
    ...(tasks === undefined ? {} : { background_tasks: tasks }),
    ...(crons === undefined ? {} : { session_crons: crons }),
  } as never)

/**
 * A subagent as $.agent.list() lists it: the fields the mod reads. 2.1.326 adds more (kind, taskStatus, label, startTime,
 * cwd, tokenCount, ...), which the mod doesn't read, so the cast keeps the test to one build's shape.
 */
export const agent = (status: AgentInfo['status'], id = 'a1') => ({ id, description: 'build the thing', type: 'general-purpose', status }) as AgentInfo

export const transcriptOf = (...lines: string[]) => lines.join('\n') + '\n'

/** A `queue-operation` line of the transcript (enqueue with its content, dequeue with none). */
export const queueLine = (operation: string, content?: string) => JSON.stringify({ type: 'queue-operation', operation, timestamp: new Date(T0).toISOString(), sessionId: ID, ...(content === undefined ? {} : { content }) })

export const recordIn = (w: World) => JSON.parse(w.files.get(ASK_RECORD) ?? 'null') as Record<string, unknown> | null

export const OTHER_WOKEN =
  `The session was compacted, but not by the compact_when_done you asked for: the person or Claude Code compacted first, so that ask ` +
  `was dropped. ${GO_ON}`

export const notRunWoken = (why: string) =>
  `The compaction you asked for (compact_when_done) did not run: ${why}. The context is as it was. Go on with the next step, ${UNLESS}. ` +
  'Do not ask again before your next milestone.'

/** The ask, accepted, then its turn's end: the compaction, and what follows it. */
export async function askAndEnd($: Engine, clock: { settle(): Promise<void> }) {
  await start($)
  await call($)
  await turnEnd($, clock)
}

/** An open record of an ask, as the mod writes it just before the compaction (or a sender's decision): at `at` (ms). */
export const openAsk = (at: number, over: Record<string, unknown> = {}) => JSON.stringify({ progress: PROGRESS, session: ID, at, why: 'compacted', wake: WOKEN, ...over })

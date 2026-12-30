// idle-compact: what the mod's parts share: the log and its error lines, the reads of the session's facts (the off switches, compact-hold,
// whether another process has the session open or has gone on with it, its own work, the turn in flight, the transcript's newest main line), and the gate
// (inConversation), the one place an act that shows in or changes the conversation that runs is made. register.ts wires the events, makes
// the idle decision, the keep-alive and the ask; it reaches machine.ts, an empty seam (its header says what for), only through its
// functions.
import type { EngineInterface } from 'claude-code'

import { minTokens, newestMainLine } from './decide'
import type { Fact, Facts, MainLine } from './decide'

// The folder every program of the mod is started in. $.process.run starts a program in the session's folder unless the call names one, and nothing
// starts in a folder that is gone (ENOENT, whatever the program): a session that has removed the git worktree it stood in could not ask compact-hold
// or read its transcript: a held one would not be kept warm, and an owed wake-up not sent. '/' is always there, and no program the mod runs reads the folder it
// is in: each is given its paths whole.
export const RUN_CWD = '/'

// compact-hold reads the whole transcript for compaction boundaries: 0.54 s cold for 700 MB, the size of the largest
// seen (measured on the author's machine, 2026-11-12). 10 s leaves room for a loaded host; past it the decision
// skips.
const HOLD_TIMEOUT_MS = 10_000
// A message from Claude Code kept in the log, cut to this: the first line of a refusal says what it is.
export const DETAIL_CHARS = 300
// The transcript's tail, read from its end with dd (lineRead). The first read covers what follows the newest
// main-thread assistant line in 99% of transcripts (measured on the author's machine, 2026-11-17: p50 2.3 KB, p95 62
// KB, the largest 404 KB). A miss costs one more read: those are 4 MiB, the most $.process.run hands back of a
// command's output (its stdout cap), so every tail measured fits in the second. A 4 MiB dd (well under a second)
// gets 10 s, which means hung.
const FIRST_READ = 64 * 1024
const MORE_READ = 4 * 1024 * 1024
const TAIL_TIMEOUT_MS = 10_000
// Own work: the main loop's turn in flight (its id from its turn.start to its turn.complete), and the background work the last
// Stop or SubagentStop listed. The turn is read by the hold on Claude Code's own idle compaction (heldOff) and the ask's part
// of a tick (askTick), the background work by the idle decision and heldOff: own work runs while a subagent (the live list)
// or a background shell, workflow, Monitor-tool or MCP monitor (this snapshot) does (ownWorkOf).
const TURN = { plugin: 'idle-compact', key: 'turn' } as const
const BACKGROUND = { plugin: 'idle-compact', key: 'background' } as const
const errorsSeen = new Set<string>() // an error is logged once per worker

// The conversation as this worker knows it: `sessionHeard`, the id of the main session's conversation as its last SessionStart hook gave
// it (noteSession), and nothing else: it is never read from `$.session.id()` at a load (a load has no SessionStart, and what the engine
// answers then is not an event of the conversation). A /clear and an in-process `/resume` give the session a new id and an empty $.state
// while this worker goes on; after an in-process `/resume` to ANOTHER conversation `$.session.id()` still answers the OLD id for a moment
// after the hook, whose `session_id` is already the new one: 14 to 249 ms on 2.1.333, up to 6.5 s on 2.1.332 (live runs; upper bounds). A
// /clear, and a /resume of the conversation already open, had the engine answering the hook's own id at the hook. A tick in that gap would
// act on the old conversation as if it were this one: the tick waits while the two differ (conversationNow).
export let sessionHeard: string | undefined

/** Sets `sessionHeard` for register.ts, which assigns it and may not assign an import (an import is read-only where it is imported). */
export function setSessionHeard(value: string | undefined): void {
  sessionHeard = value
}

// The id of the conversation the engine's `session.end` ended (a /clear or an in-process /resume), from that event to the SessionStart
// that follows it (noteSession clears it; any main SessionStart of this worker does while it is set, a compaction's too), or, when none
// follows, to the next main turn's start (releaseEnded). The ids this mod keeps to tell what a switch was come from the events that changed
// it, never from reading the engine's answer or a remembered id at a later time: the engine's id is asked to be checked against
// them (conversationNow), by the gate before an act and by the early exits; the reads that take it as it stands (the hold's, the log's file
// name) decide nothing alone: what they feed is acted on only through the gate, which asks again, and a log line goes to the file of the
// id the engine answers when it is written (evidence, not state). In between, the engine has emptied $.state while `$.session.id()` and `sessionHeard` still name the old
// conversation, so a tick there would read an empty store as a session whose last Stop listed nothing (5 to 38 ms
// in live runs of 2.1.333). The tick waits (conversationNow).
export let switchEnded: string | undefined

/** Sets `switchEnded` for register.ts, which assigns it and may not assign an import (an import is read-only where it is imported). */
export function setSwitchEnded(value: string | undefined): void {
  switchEnded = value
}

export function messageOf(error: unknown): string {
  const text = error instanceof Error ? error.message : String(error)
  return text.slice(0, DETAIL_CHARS)
}

/**
 * Claude Code's config directory: CLAUDE_CONFIG_DIR, else ~/.claude. Throws with neither variable set: a path built without them is relative
 * (`undefined/.claude`), and what the mod writes there would lie in the folder of the session's project.
 */
export async function configDirOf($: EngineInterface): Promise<string> {
  const [configDir, home] = await Promise.all([$.env.get('CLAUDE_CONFIG_DIR'), $.env.get('HOME')])
  if (configDir) return configDir
  if (!home) throw new Error('neither CLAUDE_CONFIG_DIR nor HOME is set')
  return `${home}/.claude`
}

// The log's writes go one after another: a write reads the whole file and writes it back (below), so two that overlap lose a
// line. Overlap is real: the tick and the hooks run side by side, so a decision's line can meet a hook's. One chain per worker (a reload starts it over, like the other
// worker-level values below).
let reportChain: Promise<unknown> = Promise.resolve()

/** Appends one JSON line to this session's log: <config dir>/idle-compact/<session id>.jsonl, after every line asked for before it. */
export function report($: EngineInterface, line: Record<string, unknown>): Promise<void> {
  const write = async () => {
    const [id, now, dir] = await Promise.all([$.session.id(), $.clock.now(), configDirOf($)])
    const path = `${dir}/idle-compact/${id}.jsonl`
    // $.fs.write has no append (the test kit's fs has exists, read, write, list and stat), so the whole file is written back, which
    // is what the chain above is for. $.fs.exists is a stat that answers false for any error, not only for "not there", so a
    // file that can't be stat'ed would be started over. Accepted: the file is in the person's own config folder, and a line is
    // written only at a decision, a keep-alive's fork or stop, a step of an ask, a held-off compaction or an error. A read
    // that throws (the id's for the file's name, an exists or a read) costs its line: noteError and record catch the rejection (skip's
    // `skipped` line goes through record, so the decision acts on its skip whatever the line); compact's compacted line, stop, fork and
    // idleTick's own line get it after they have written their state, so it costs no act.
    const before = (await $.fs.exists(path)) ? await $.fs.read(path) : ''
    await $.fs.write(path, before + JSON.stringify({ at: new Date(now).toISOString(), session: id, ...line }) + '\n')
  }
  // A failed write answers its own caller and does not stop the chain.
  const done = reportChain.then(write, write)
  reportChain = done.catch(() => undefined)
  return done
}

/**
 * One `error` line per worker for each place and message. The message is marked said before the line is written, so a line whose write fails (the
 * log's file is named by the engine's id, and a read of it that fails loses the line: report) is not tried again in this worker: while the id read
 * keeps failing, no error line is written at all.
 */
export async function noteError($: EngineInterface, where: string, error: unknown): Promise<void> {
  const message = messageOf(error)
  if (errorsSeen.has(`${where}: ${message}`)) return
  errorsSeen.add(`${where}: ${message}`)
  try {
    await report($, { outcome: 'error', where, message })
  } catch {
    // nowhere left to say it
  }
}

/**
 * Whether the person asked to keep the context of the conversation `known`, else of the one the engine answers. A hold is a file, <config dir>/compact-holds/<session id>
 * (compact-hold's README): with no file nothing is held, whether compact-hold is installed or not, and nothing is run. With one, compact-hold is asked, as the transcript can
 * show that a compaction has ended the hold since: run from its plugin folder beside this one, <config dir>/skills/compact-hold/bin/compact-hold, where the folder install puts
 * it (no plugin's bin/ is on the mod's PATH). 'unknown' when it couldn't be asked or didn't answer in its own form. The engine's id is read BEFORE the try: a read that
 * fails throws to the caller, whose own handling names the true cause (the ask's accept fails the tool call, as answerAsk's own read does). Read
 * inside the try, a failed id read would answer 'unknown': the agent refused or woken with "compact-hold didn't answer", though compact-hold never
 * ran. The ask's turn end passes the ask's own conversation, and the idle decision the one its tick read (`here`), so neither reads the id here; the id read that
 * tells a switch is the early exit's or the gate's.
 */
export async function holdOf($: EngineInterface, known?: string): Promise<'yes' | 'no' | 'unknown'> {
  const id = known ?? (await $.session.id())
  let tool = 'compact-hold'
  try {
    const dir = await configDirOf($)
    if (!(await $.fs.exists(`${dir}/compact-holds/${id.toLowerCase()}`))) return 'no'
    tool = `${dir}/skills/compact-hold/bin/compact-hold`
    const ran = await $.process.run([tool, 'status', '--json', id], { cwd: RUN_CWD, timeoutMs: HOLD_TIMEOUT_MS })
    if (ran.exitCode !== 0) return 'unknown'
    const { held } = JSON.parse(ran.stdout) as { held?: unknown } // null throws, other primitives have no `held`: unknown either way
    return held === true ? 'yes' : held === false ? 'no' : 'unknown'
  } catch (error) {
    // One line per worker and message: a program that is not there or lost its exec bit (the engine's words say ENOENT or EACCES, and the path), one that
    // ran past its time, or an answer in another form; the skip or the refusal that follows says `hold-unknown`.
    await noteError($, 'compact-hold', new Error(`${tool}: ${messageOf(error)}`))
    return 'unknown'
  }
}

// What the engine's /proc/<pid>/stat says about a process's start: field 22, the time it started in clock ticks since boot,
// which is the `procStart` of its session record. The process's name is field 2, in brackets and free to hold spaces and
// brackets itself, so count from the last ')': the text after it starts at field 3, and index 19 is field 22.
const startOf = (stat: string) => stat.slice(stat.lastIndexOf(')') + 2).split(' ')[19]

/**
 * This process's pid, the `<pid>` of its session record: `CLAUDE_PID` of `$.process.hookEnv()`, which the engine sets to its
 * own process id for the programs it starts (Claude Code's docs; seen live on 2.1.336). Null when that isn't a whole number;
 * a call that rejects rejects here too. Whoever asks answers 'unknown' either way, as for anything it can't tell.
 *
 * Not /proc/self/stat: 2.1.334 refuses a $.fs read of any /proc path that names the engine's own process (/proc/self,
 * /proc/thread-self, /proc/<own pid>; code UNHELD, "it names this process"; thread-self and self/status probed too), and every
 * open check answered 'unknown'. Probed live on 2.1.334 (2026-12-02): CLAUDE_PID, a child's parent pid (`sh -c 'echo $PPID'`)
 * and the realPath of $.fs.stat('/proc/self', { resolve: true }) all named the process whose sessions/<pid>.json it was.
 * CLAUDE_PID is the one the engine hands every program it starts (it is in hookEnv()'s key list); a child's parent pid holds only while
 * the engine starts each child itself, and costs a process; the realPath holds only while the refusal leaves a bare
 * /proc/self out. Read at every call: one call, and nothing kept between them.
 */
async function ownPidOf($: EngineInterface): Promise<number | null> {
  const { CLAUDE_PID: pid } = await $.process.hookEnv()
  return pid !== undefined && /^\d+$/.test(pid) ? Number(pid) : null
}

/**
 * Whether another live process has this session (`session`, else the engine's own id) open, the test Claude Code's own idle
 * compaction makes ($.session.compact has no such check). Claude Code keeps one record per process, <config
 * dir>/sessions/<pid>.json, with its start time (`procStart`) and the session id it has open. Another process holds this
 * session when its record carries our id, no `parkedJobId`, a pid that isn't ours and is running, and a `procStart` that is
 * the start time /proc/<pid>/stat gives (a pid can be reused). Compacting then would write a compact_boundary, from this
 * process's stale copy, into a transcript the other one extends. The records' form and the engine's rules below are not
 * documented; check them after an update.
 *
 * Read as the engine reads them, which is what makes a stray file harmless:
 * - only names that are `<pid>.json` count (/^\d+\.json$/, and no leading zero: the engine deletes those and moves on);
 *   the pid is the one in the name, not a field of the record;
 * - a pid that isn't running is skipped before its record is read, so a stray or torn file of a dead pid is ignored;
 * - a record's fields count only as the engine coerces them: a `sessionId` or `procStart` that isn't a string, or a
 *   record that isn't an object, is the same as none.
 *
 * 'unknown' when it couldn't look: no /proc (macOS: no process could be told to run), the engine's id not answered (when no `session` is given), our own pid not given (hookEnv refused, or no whole-number `CLAUDE_PID`), the folder unlistable, a running pid whose record can't be
 * read or parsed, one of ours with no `procStart` to check, or a stat line we can't read. (The engine's probe counts a
 * failed listing, other than a missing folder, as held too, and a start time that is unreadable or missing, but ignores any unreadable record. Ours
 * is stricter in two cases: a live pid's torn record, because the other process may be mid-write, and a missing
 * `sessions/` folder, where the engine finds no records and compacts while we skip. A skipped try costs one log line;
 * a compaction into a shared transcript costs a turn's context.)
 * Not mirrored: the engine also counts a record from another pid domain (a container that shares the folder) as open.
 */
export async function openOf($: EngineInterface, session?: string): Promise<'yes' | 'no' | 'unknown'> {
  try {
    const [id, dir, self] = await Promise.all([session ?? $.session.id(), configDirOf($), ownPidOf($)])
    if (self === null || !(await $.fs.exists('/proc/stat'))) return 'unknown'
    const folder = `${dir}/sessions`
    let unknown = false
    for (const { name } of await $.fs.list(folder)) {
      if (!/^\d+\.json$/.test(name)) continue
      const pid = parseInt(name, 10)
      if (String(pid) !== name.slice(0, -'.json'.length) || pid <= 1 || pid === self) continue
      const stat = `/proc/${pid}/stat`
      if (!(await $.fs.exists(stat))) continue // not running: a stale record
      try {
        const record: unknown = JSON.parse(await $.fs.read(`${folder}/${name}`))
        const { sessionId, procStart, parkedJobId } = (record ?? {}) as Record<string, unknown>
        if (sessionId !== id || typeof parkedJobId === 'string') continue // another session's, or a parked job's
        if (typeof procStart !== 'string') {
          unknown = true
          continue
        }
        const started = startOf(await $.fs.read(stat))
        if (started === undefined) unknown = true // a stat line in a form we don't know
        else if (started === procStart) return 'yes'
      } catch {
        unknown = true // a running pid's record or stat line that can't be read: it may be mid-write
      }
    }
    return unknown ? 'unknown' : 'no'
  } catch {
    return 'unknown'
  }
}

// The off switches of Claude Code's own idle compaction (its docs), which this mod stands down for too: `"idleCompaction":
// false` and `"autoCompactEnabled": false` in settings, and DISABLE_COMPACT or DISABLE_AUTO_COMPACT in the environment. Read
// at the decision, so a stretch started after an edit sees it. What this doesn't read: an `autoCompactEnabled` that only an
// older Claude Code left in ~/.claude.json, which the engine falls back to and $.settings doesn't; /config writes the setting
// to settings.json, so a person who turns auto-compact off there is seen. `idleCompaction: false` is the switch of idle compaction
// itself, ours and Claude Code's; it also turns off Claude Code's automatic summary on resume (its docs).
// The variables are on at 1, true, yes or on, trimmed, in any case, as the engine takes them (its docs name the 1 only; check
// it after an update). Under DISABLE_COMPACT $.session.compact throws, which would cost one refused call and a skipped line.
const isTruthy = (value: string | undefined) => value !== undefined && /^(1|true|yes|on)$/i.test(value.trim())

export async function isOff($: EngineInterface): Promise<boolean> {
  const [idleCompaction, autoCompactEnabled, disableCompact, disableAutoCompact] = await Promise.all([
    $.settings.read({ key: 'idleCompaction' }),
    $.settings.read({ key: 'autoCompactEnabled' }),
    $.env.get('DISABLE_COMPACT'),
    $.env.get('DISABLE_AUTO_COMPACT'),
  ])
  return idleCompaction === false || autoCompactEnabled === false || isTruthy(disableCompact) || isTruthy(disableAutoCompact)
}

/**
 * The context's size, and whether the main conversation's prompt cache lives 5 minutes (`promptCache.ttl`, the engine's own figure:
 * seen live on 2.1.357 and 2.1.358 as `5m` on an API key with no setting, and `1h` with `promptCacheTtl` at 1h). An engine that gives none counts as the hour.
 */
async function contextOf($: EngineInterface): Promise<Pick<Facts, 'context' | 'fiveMinutes'>> {
  const { context, promptCache } = await $.session.usage()
  return { context: context.tokens ?? null, fiveMinutes: promptCache?.ttl === '5m' }
}

/**
 * One fact, read as the idle decision and the keep-alive read it (the ask's accept reads some of them too). `here`: the conversation the tick read
 * (the idle decision's and the keep-alive's), so the hold, the open check and the older-copy check ask about it and read no id of their own (the tick's id is read once,
 * and a hold read cannot fail on an id read the tick already made).
 */
export async function read($: EngineInterface, fact: Fact, here?: string): Promise<Partial<Facts>> {
  switch (fact) {
    case 'off':
      return { off: await isOff($) }
    case 'ownWork':
      return { ownWork: (await ownWorkOf($)).work }
    case 'context':
      return await contextOf($)
    case 'minTokens':
      return { minTokens: minTokens(await $.env.get('CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS')) }
    case 'draft':
      return { draft: (await $.prompt.read()).text }
    case 'open':
      return { open: await openOf($, here) }
    case 'dialog': {
      // On an empty draft this fills nothing; the engine refuses it, saying 'dialog', while a dialog holds the keys.
      const probe = await $.prompt.fill({ text: '', mode: 'append' })
      return { dialog: probe.isFilled ? 'none' : probe.refusal === 'dialog' ? 'open' : 'unknown' }
    }
    case 'held':
      return { held: await holdOf($, here) }
    case 'newestRequest':
      return { newestRequest: await newestRequestOf($, here ?? (await $.session.id())) }
  }
}

/**
 * The conversation this worker is in, when it is in one: the engine's id, or `undefined` while a switch is under way. The mod's one answer
 * to "is a switch under way, and which conversation is this": the gate (inConversation) asks it and makes the act
 * in the same step, and the early exits ask it to stop a read across a switch. The decision's reads and the ask's compaction
 * take seconds, in which a /clear or an in-process /resume lands, and what was read for one conversation would be acted on in the
 * next (the idle decision's compaction, an ask's wake-up). A caller asks it with the id it was decided for (the
 * tick's, the ask's). The gate gives way to an answer that is another id (a switch has completed: one completed since is no longer under way,
 * and only the id says so) or none (one is under way, or the engine could not answer); the ask's early exits void the ask on
 * another id, whether or not an event named it, or on a switch the mod's own events saw, and go on only when the engine's read failed
 * (inAskSession). The facts are the engine's two events and its answer: a conversation has
 * ended and its successor's SessionStart has not come (`switchEnded`), or the engine and the last SessionStart disagree on which conversation
 * this is (`sessionHeard` against `$.session.id()`, which still answers the old id for a moment after an in-process /resume). While it is so,
 * what was read (the old conversation's record, an empty snapshot) would be acted on in the new one, so nothing is done; the next
 * tick looks again, and the wait is said once per pair of ids and once for `switchEnded` (an `error` line: a disagreement that does not
 * end, an engine that changed, would be seen). `switchEnded` ends at the SessionStart that follows its `session.end`, or at the next main
 * turn's start (releaseEnded); the id disagreement ends when the engine catches up, or at the next SessionStart (a resume that fails after
 * its SessionStart hook and before the engine switches ids keeps the ids apart, and the mod waits: fails safe). Not asked of the handlers
 * that tell the switch (noteSession, releaseEnded, the session.end handler): they act on it by design.
 *
 * `engine`, when given, is filled with the engine's own answer (left unset only when the read failed), so a caller can tell "another id" from
 * "no answer" where this answers none for both: the ask's early exits void the ask on another id, and on no answer keep it unless the mod's
 * own events say a switch (switchSeen), which voids it too (inAskSession). The gate gives none. Nothing after the engine's answer awaits on the way out (the one `await` is `$.session.id()`; the `noteError` lines are in the branches
 * that answer none, a failed read's too): the gate relies on it. Pinned by the test kit: each path's base test in tests/register-switch.test.ts counts every engine call
 * the fake answers (`clock.now` and `clock.sleep` included) and asserts that the call right before each act is this `session.id` read, so an await of an engine call
 * the test kit's world answers, put here or between this answer and an act, fails it. A call of a kind the world does not answer throws in the test kit, and one
 * wrapped in a try/catch is not seen there; the form scan (tests/test_idle_compact.py) fails it, as it fails every call on `$` it does not list. Not pinned: an await
 * on something that is not an engine call (a timer, a bare promise): neither the base tests nor the scan sees one.
 */
export async function conversationNow($: EngineInterface, engine?: { id?: string }): Promise<string | undefined> {
  let id: string
  try {
    id = await $.session.id()
  } catch (error) {
    // The engine could not say which conversation this is: none is answered, so every gate gives way and nothing is done on a guess. The throw
    // is noted once per distinct message (an `error` line, filed by the engine's id like every line: while the id read keeps failing that line is lost too, and its
    // message is not tried again in this worker). It is caught here, not thrown to the gate's caller: there the asked compaction's catch would read it as
    // Claude Code's refusal (the agent woken with "Claude Code refused it (<the read's error>)" though none was called), and the wake-up's as the wake's
    // own outcome (the record settled with nothing submitted).
    await noteError($, 'conversation', error)
    return undefined
  }
  if (engine !== undefined) engine.id = id
  if (switchEnded !== undefined) {
    await noteError($, 'conversation', new Error('waiting: a conversation ended and its successor has not started'))
    return undefined
  }
  if (sessionHeard !== undefined && id !== sessionHeard) {
    await noteError($, 'conversation', new Error(`waiting: the engine answers session ${id}, its last SessionStart gave ${sessionHeard}`))
    return undefined
  }
  return id
}

/** What the gate answers when the conversation is not the one the act was decided for, or a switch is under way: the act was not made. */
export const GAVE_WAY = Symbol('gave way')
/**
 * What a give-way's line says when no event of the mod's says a switch (switchSeen false): the engine's id read failed (the `conversation`
 * error line says so), or the engine answered an id no event has named. A give-way at a switch the events saw says nothing more.
 */
export const UNCONFIRMED = 'the conversation could not be confirmed'

/**
 * Whether the mod's own events say the conversation `id` is not the one that runs: a `session.end` whose SessionStart has not come, or a SessionStart of
 * another conversation. No await, no read of the engine. Where the gate gave way and this says no, no event says a switch: the engine answered no id
 * (conversationNow's failed read), or an id no event has named yet. Then what is owed stays owed: the record a give-way would settle at a switch stays open
 * (askedTurnEnd: also for an id no event named, which the gate cannot tell from no answer), and a give-way's line does not claim a switch (UNCONFIRMED).
 * The ask's early exits tell the two apart (inAskSession): they go on only when the read failed, and void the ask on another id.
 */
export const switchSeen = (id: string) => switchEnded !== undefined || (sessionHeard !== undefined && sessionHeard !== id)

/**
 * The gate: the ONE place an act that shows in, or changes, the conversation that runs is made: the idle decision's and the ask's
 * compaction, the keep-alive's re-send, the wake-up and the dim lines. Asks which conversation runs and makes the act in
 * the same step: `act` is an arrow whose body is the engine call itself, and nothing is awaited between the answer and the call, so there is
 * no later await for a switch to land in. What is left is a switch that begins after the answer, during the act's own call (no engine act
 * takes a conversation id: docs/limitations.md, "a /clear during an agent's own compaction lets its wake-up reach the new session", which covers
 * every act); the test kit lands one in each act's own call and in each gate's read (tests/register-switch.test.ts)
 * and pins both. Gives way (GAVE_WAY, the act not made) for any other conversation than `id`, while a switch is under way, and when the id cannot be read. The form is
 * pinned by the form scan of the mod's tree but tests/ (tests/test_idle_compact.py; its header states the rules in full, and what the scan cannot see):
 * every call on `$` is the one call of an arrow passed here, one of the four acts, or on the scan's short list of
 * reads (it also holds the writes of the mod's own state and files, `$.process.run` and `$.prompt.fill` each in one form only), and this helper's two lines stay as written.
 */
export async function inConversation<T>($: EngineInterface, id: string, act: () => T | Promise<T>): Promise<T | typeof GAVE_WAY> {
  if ((await conversationNow($)) !== id) return GAVE_WAY
  return act()
}

/**
 * A dim line in conversation `id`, through the gate. False only when the gate gave way (nothing was said: the caller's own state, such as
 * `said`, stays as it was, so the line is still due: also when the engine could not say which conversation runs, conversationNow, which the gate
 * answers as a give-way); a line that can't be shown (`$.ui.log` itself throwing) costs nothing else and counts as said (true).
 */
export async function say($: EngineInterface, id: string, text: string): Promise<boolean> {
  try {
    return (await inConversation($, id, () => $.ui.log(text))) !== GAVE_WAY
  } catch {
    return true // a line that can't be shown costs nothing else
  }
}

/** Appends a line to the log; a line that can't be written costs only itself. */
export async function record($: EngineInterface, line: Record<string, unknown>): Promise<void> {
  try {
    await report($, line)
  } catch (error) {
    await noteError($, 'log', error)
  }
}

// The closing clause of every wake-up: a prompt of the person's can have run in between (queued in the asking turn, or typed
// during the compaction) and changed the plan, and a turn that ended on a question was waiting for its answer, not for this:
// then the agent keeps waiting, and does not answer its own question.
export const UNLESS = "unless the person's latest message says otherwise or you were waiting for their answer: then keep waiting"

/** The ask's line for a sender (ask-compacted, ask-skipped), given the wake's outcome: `sent`, or the engine's words. */
export type AskLine = (wake: string) => Record<string, unknown>

/**
 * A file's text, or '' when it says nothing: not there (no ask record yet), or
 * there and unreadable. An absence counts as "no verdict" only when the file was asked and answered, so a file the stat finds and the read
 * then fails on is logged, once per worker (noteError), and the log says why what it feeds stopped. The stat
 * comes first because the read's error tells "not there" from "can't read" only in words, which the mod doesn't match; a stat
 * that fails ($.fs.exists answers false for any error) is as silent as a missing file.
 */
export async function textOr($: EngineInterface, path: string, where: string): Promise<string> {
  if (!(await $.fs.exists(path))) return ''
  try {
    return await $.fs.read(path)
  } catch (error) {
    await noteError($, where, error)
    return ''
  }
}

// The states of a subagent whose work isn't done (AgentStatus): waiting to start, running, or waiting on something. Not
// `idle` (a teammate waiting for a message: nothing of its own runs), nor the ends (completed, failed, killed).
const WORKING: readonly string[] = ['pending', 'running', 'waiting']

/**
 * What of the session's own runs while its main loop is idle (it is kept warm while its own work runs): `work` when a
 * subagent isn't done ($.agent.list(), live: subagents are counted from there only) or the snapshot has own background work
 * (`background`, written at each Stop of the main loop and each SubagentStop that carries a `background_tasks` list: a shell, a workflow,
 * a Monitor-tool or MCP monitor; a scheduled job is not work in flight, so it keeps nothing warm). It never throws: an agent list that fails counts as no agent, and a snapshot that can't be read as none, each with one error line
 * per worker (the decision then goes on as it would with no own-work check: a session kept warm or compacted wrongly costs a cache write, and
 * no work).
 */
export async function ownWorkOf($: EngineInterface): Promise<{ work: boolean }> {
  let agents = false
  try {
    agents = (await $.agent.list()).some(agent => WORKING.includes(agent.status))
  } catch (error) {
    await noteError($, 'agent.list', error)
  }
  let background: { tasks: number } | null = null
  try {
    background = (await $.state.get(BACKGROUND)).value ?? null
  } catch (error) {
    await noteError($, 'own-work', error)
  }
  return { work: agents || (background?.tasks ?? 0) > 0 }
}

/** Whether the main loop's turn is in flight (`turn`): from its turn.start to its turn.complete. */
export async function turnInFlight($: EngineInterface): Promise<boolean> {
  return (await $.state.get(TURN)).value != null
}

/**
 * The transcript of conversation `id`, at the path the engine names for the session that runs ($.session.info()). Asked at each use: the file moves (a session
 * that enters a git worktree takes it to that folder's project). Null when no file is there: the session saves none, or has written none yet, or the file
 * has moved since. Throws when the path is another conversation's: the engine has gone on by now.
 */
export async function transcriptOf($: EngineInterface, id: string): Promise<string | null> {
  const { transcriptPath: path } = await $.session.info()
  if (path === '') return null
  if (!path.endsWith(`/${id}.jsonl`)) throw new Error('the engine names the transcript of another conversation')
  return (await $.fs.exists(path)) ? path : null
}

/** A transcript from some point to its end, as read: `atStart` when that point is the file's start, else the first line of `text` is cut. */
export type Tail = { text: string; atStart: boolean }

/** The newest main-thread assistant line (null: none in the file), and the file from the read that found it on to its end. */
export type LineRead = { line: MainLine | null; tail: Tail }

/**
 * The newest main-thread assistant line of the transcript in `file` (decide.ts, newestMainLine), read back from its end through dd:
 * FIRST_READ, then MORE_READ at a time, until a line is found or the file's start is read. A read from the middle cuts its
 * first line: that piece is carried into the next read back and joined to it, so a line split across two reads is read whole,
 * and one longer than a read grows until its start is found. The whole lines after each read's cut first line are kept (`later`),
 * so the `tail` that comes with a line runs from that read to the file's end. The mod itself reads the line alone; the
 * tail goes to the seam (machine.ts, onTickAtLimit). Throws when the file can't be read. Not $.fs.read: transcripts run to hundreds of MB.
 */
export async function newestIn($: EngineInterface, file: string): Promise<LineRead> {
  let end = (await $.fs.stat(file)).size
  let carry = '' // the first line's piece of the last read, carried into the next one back
  let endsLine = false // whether a newline follows the carried piece in the file (not the file's torn end)
  let later = '' // the whole lines after the reads' cut first lines, from the earlier read on to the file's end (its torn last piece too)
  for (let size = FIRST_READ; end > 0; size = MORE_READ) {
    const start = Math.max(0, end - size)
    const ran = await $.process.run(['dd', `if=${file}`, 'iflag=skip_bytes,count_bytes', `skip=${start}`, `count=${end - start}`, 'status=none'], {
      cwd: RUN_CWD,
      timeoutMs: TAIL_TIMEOUT_MS,
    })
    if (ran.exitCode !== 0) throw new Error(`dd exit ${ran.exitCode}: ${ran.stderr.trim().slice(0, DETAIL_CHARS)}`)
    const text: string = ran.stdout + carry + (endsLine ? '\n' : '')
    const line = newestMainLine(text, start === 0)
    if (line !== null) return { line, tail: { text: text + later, atStart: start === 0 } }
    const cut = text.indexOf('\n')
    carry = cut === -1 ? text : text.slice(0, cut)
    later = (cut === -1 ? '' : text.slice(cut + 1)) + later
    endsLine = endsLine || cut !== -1
    end = start
  }
  return { line: null, tail: { text: '', atStart: true } }
}

/**
 * The newest main line of conversation `session`'s transcript (newestIn): the record's, not whichever one the engine answers by the
 * time of the read. Null when it could not be read (no transcript, another conversation's path, a failed dd), with one error line.
 */
export async function lineRead($: EngineInterface, session: string): Promise<LineRead | null> {
  try {
    const file = await transcriptOf($, session)
    if (file === null) throw new Error("the session's transcript was not found")
    return await newestIn($, file)
  } catch (error) {
    await noteError($, 'transcript', error)
    return null
  }
}

// The note of a request: <config dir>/idle-compact/<session id>.request holds the time, in ms, of the newest model request of the conversation's main
// loop, whichever process sent it (a window, a `-p` run, an SDK host). A time later than this window's own last request says that another process
// has gone on with the session since, so this copy is the older one (decide). A window writes it at each of its requests; a process without the
// heartbeat (a `-p` run, an SDK host) only where the file is there already, so that a one-shot run leaves none.
async function requestPath($: EngineInterface, id: string): Promise<string> {
  return `${await configDirOf($)}/idle-compact/${id}.request`
}

/**
 * Notes that a request of the main loop is sent at `at`, in a window or not (`isWindow`). The conversation is the one the last SessionStart hook
 * named, else the engine's: after an in-process /resume the engine answers the old id for a moment (sessionHeard). One that can't be written costs one
 * error line and nothing else: the request goes on, and the session is judged by what the file still says. Never throws.
 */
export async function noteRequest($: EngineInterface, at: number, isWindow: boolean): Promise<void> {
  try {
    const path = await requestPath($, sessionHeard ?? (await $.session.id()))
    if (isWindow || (await $.fs.exists(path))) await $.fs.write(path, String(at))
  } catch (error) {
    await noteError($, 'request', error)
  }
}

/** The time in that note; 0 when no request of the conversation is noted, or the note says nothing (torn, or one that can't be read: one error line, textOr). */
export async function newestRequestOf($: EngineInterface, id: string): Promise<number> {
  return Number(await textOr($, await requestPath($, id), 'request')) || 0
}

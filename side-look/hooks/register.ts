// side-look: every so often a side model reads the session and sends its agent a note; the agent records what it did with
// it; both are kept in <config dir>/side-look/ for review. README.md has the design; look.ts holds the pure parts.
//
// A look: once per 150 model requests of the main thread of an interactive session, counted across turns, the main
// conversation's last request again with our own short prompt after it ($.model.complete with `from`: the session's model, its
// prompt cache, no tool run), started from a step's hook without awaiting it. Its outcome is one line of the session's file; a
// note is then placed in $.state as the one waiting note, and goes to the agent at the first of the next main-thread tool batch
// (as context), the turn's end, or the look's return once the session is between turns (both as a submitted prompt,
// never over a draft or after an Esc). The tool answer_side_note appends the agent's answer to the same file.
//
// What lives where: the count of requests and the waiting note are in $.state, so a hot reload of the mod keeps both; the
// count is kept with the conversation too (`lasts`), so a restart that resumes it goes on. A note already taken for its
// delivery is held by this worker until its line is written or it is put back: a reload in that moment, like the process's
// end, leaves it in the file with no delivery line (inferred, not seen live): never handed over, but for one
// gap, a prompt that entered before its line (deliverByPrompt). The look running and the between-turns mark are variables of
// this worker (below), because the worker runs one hook at a time between its awaits and a reload that resets them costs
// nothing: a note then goes one turn later, and the count started over when the look did, so no second look starts beside
// it.
//
// Failing working: every call on $ is guarded. Anything that throws costs that look, line or delivery and one errors.log
// line; nothing here can break a turn.
import type { EngineInterface, ModelCompleteResult, Register } from 'claude-code'

import {
  acceptedText,
  badSettingText,
  deliveryText,
  DETAIL_CHARS,
  emptyText,
  EVERY,
  givenOf,
  ioText,
  isDue,
  isMissing,
  isNearLimit,
  lookPrompt,
  nearLimitText,
  nextId,
  notesOf,
  parseReply,
  settingOf,
  shownOf,
  subagentText,
  unknownIdText,
} from './look'

const WAITING = { plugin: 'side-look', key: 'waiting' } as const
const COUNTED = { plugin: 'side-look', key: 'counted' } as const

// The tool's full name, as the model calls it ($.tool.register answers it; this is what it answers for our name).
const TOOL = 'mcp__side-look__answer_side_note'

type Waiting = { id: string; note: string; session: string }
/** A note taken from $.state, with the version the take's set answered: a put-back writes only if nothing landed since. */
type Taken = { note: Waiting; version: number }

// This worker's own: a hot reload starts them over, and session.start (which every load runs) sets them again.
let interactive = false // set only in an interactive session that keeps a transcript: never a -p run or an SDK host
let every = EVERY
let tool: string = TOOL // the full name $.tool.register answered, for the delivery text
const errorsSeen = new Set<string>() // an error is logged once per worker per place and message
// A look's request is running. Checked and set with no await between, so two can't both start.
let looking = false
// The main loop's last turn end, null from its next turn.start: set while the session is between turns. The turn end
// sets it before it takes the waiting note and the look's return reads it after placing one, so one of the two sees the other.
let ended: { aborted: boolean } | null = null

function messageOf(error: unknown): string {
  const text = error instanceof Error ? error.message : String(error)
  return text.slice(0, DETAIL_CHARS)
}

/**
 * Claude Code's config directory: CLAUDE_CONFIG_DIR, else ~/.claude. Throws with neither variable set: a path built without them is relative
 * (`undefined/.claude`), and what the mod writes there would lie in the folder of the session's project.
 */
async function configDirOf($: EngineInterface): Promise<string> {
  const [configDir, home] = await Promise.all([$.env.get('CLAUDE_CONFIG_DIR'), $.env.get('HOME')])
  if (configDir) return configDir
  if (!home) throw new Error('neither CLAUDE_CONFIG_DIR nor HOME is set')
  return `${home}/.claude`
}

const folderOf = (dir: string) => `${dir}/side-look`
const fileOf = (dir: string, session: string) => `${folderOf(dir)}/${session}.jsonl`

/**
 * A file's text: '' when it is not there, which $.fs.stat says by our own rule (isMissing); the types promise no such
 * words for a read. Any other failure rejects (a read error on a network mount, say), so no write ever replaces a file
 * that could not be read.
 */
async function readOrEmpty($: EngineInterface, path: string): Promise<string> {
  try {
    await $.fs.stat(path)
  } catch (error) {
    if (isMissing(error)) return ''
    throw error
  }
  return $.fs.read(path)
}

/** A session's file as text: '' when it is not there. A read that fails for another reason rejects. */
async function textOf($: EngineInterface, session: string): Promise<string> {
  return readOrEmpty($, fileOf(await configDirOf($), session))
}

// Every line of this worker goes through one chain: a write reads the whole file and writes it back with the line added
// ($.fs has no append), so two writes that overlap would lose a line, and two notes counted from one read would share an
// id. Overlap is real: a batch's delivered line and the agent's answer can each meet a look's.
let chain: Promise<unknown> = Promise.resolve()

/**
 * Appends one line to a session's file, after every line asked for before it: `make` builds the line's fields from the
 * file's text as this write read it (null: no line), and `at`, `session` and `cwd` go first. Resolves the line written,
 * or null; a read or a write that fails rejects to its caller and leaves the chain going.
 */
function write($: EngineInterface, session: string, make: (text: string) => Record<string, unknown> | null): Promise<Record<string, unknown> | null> {
  const run = async () => {
    const [dir, now, cwd] = await Promise.all([configDirOf($), $.clock.now(), $.session.cwd()])
    const path = fileOf(dir, session)
    const before = await readOrEmpty($, path) // a file that can't be read is never started over: the write rejects
    const fields = make(before)
    if (fields === null) return null
    const line = { at: new Date(now).toISOString(), session, cwd, ...fields }
    // A torn last line (a process that ended mid-write) has no newline: the new line starts on a line of its own, or
    // it would be glued to the fragment and lost to every reader.
    const head = before === '' || before.endsWith('\n') ? before : `${before}\n`
    // $.fs.write makes the folder: in a fresh config folder with no side-look/, the first look's line was written
    // (probed on 2.1.336, the author's machine, 2026-12-04).
    await $.fs.write(path, head + JSON.stringify(line) + '\n')
    return line
  }
  const done = chain.then(run, run)
  chain = done.catch(() => undefined)
  return done
}

/**
 * One errors.log line, once per worker per place and message. The file is shared by every session's process and $.fs
 * rewrites a whole file, so each line is appended by a short process of its own (`cat >>`), self-contained per write.
 * It is started in '/': $.process.run starts a program in the session's folder unless told one, and nothing starts in a
 * folder that the session moved into and that was then removed.
 * The default 30 s timeout of $.process.run: an append takes milliseconds. A failed append is dropped: nowhere is left
 * to say it.
 */
async function noteError($: EngineInterface, where: string, error: unknown): Promise<void> {
  const message = messageOf(error)
  if (errorsSeen.has(`${where}: ${message}`)) return
  errorsSeen.add(`${where}: ${message}`)
  try {
    const [now, dir] = await Promise.all([$.clock.now(), configDirOf($)])
    let session: string | null = null
    try {
      session = await $.session.id()
    } catch {
      // the line goes without it
    }
    const line = JSON.stringify({ at: new Date(now).toISOString(), session, where, message })
    await $.process.run(['/bin/sh', '-c', 'mkdir -p -- "$1" && cat >> "$1/errors.log"', 'side-look', folderOf(dir)], { cwd: '/', stdin: `${line}\n` })
  } catch {
    // nowhere left to say it
  }
}

/** A line about a note (dropped, or delivered as a prompt) in its session's file; one that can't be written costs itself and one errors.log line. */
async function record($: EngineInterface, where: string, session: string, fields: Record<string, unknown>): Promise<void> {
  try {
    await write($, session, () => fields)
  } catch (error) {
    await noteError($, where, error)
  }
}

/**
 * Places a note as the one waiting: a note whose session is no longer the current one (a /clear while the look
 * ran) is dropped (`clear`); one that finds a note of the current session waiting is dropped (`busy`); else it is set
 * with the version of the one read it decided on, and a stale note of another session it replaced is dropped (`clear`).
 * A missed set means another placement or a take landed since that read: `busy`, with no second read (one read and one
 * set; the window is two calls long, and the note's line is in the file either way).
 */
async function place($: EngineInterface, note: Waiting): Promise<boolean> {
  if (note.session !== (await $.session.id())) {
    await record($, 'look', note.session, { kind: 'dropped', id: note.id, reason: 'clear' })
    return false
  }
  const { value, version } = await $.state.get(WAITING)
  if (value == null || value.session !== note.session) {
    const set = await $.state.set(WAITING, note, { ifVersion: version })
    if (set.isSet) {
      if (value != null) await record($, 'look', value.session, { kind: 'dropped', id: value.id, reason: 'clear' })
      return true
    }
  }
  await record($, 'look', note.session, { kind: 'dropped', id: note.id, reason: 'busy' })
  return false
}

/**
 * Takes the waiting note, the one door every delivery passes: read, then set null with that read's version. A miss
 * means another path took it, or placed a newer one: nothing. A note of a session that is no longer the current one (a
 * /clear since it was placed) is dropped (`clear`) here, so nothing of it reaches the new session, except through the take's
 * own window: the id is read first and compared after the take, so a /clear in those few milliseconds lets the old session's
 * note through into the new one (its `delivered` line goes to the old session's file, where the note is, and the new session's
 * agent holds a note whose id its tool refuses as unknown: harmless). The id is read first on purpose: a read that
 * fails then leaves the note waiting, where after the take it would lose it.
 */
async function claim($: EngineInterface, where: string): Promise<Taken | null> {
  const session = await $.session.id()
  const { value, version } = await $.state.get(WAITING)
  if (value == null) return null
  const set = await $.state.set(WAITING, null, { ifVersion: version })
  if (!set.isSet) return null
  if (value.session !== session) {
    await record($, where, value.session, { kind: 'dropped', id: value.id, reason: 'clear' })
    return null
  }
  return { note: value, version: set.version }
}

/**
 * A note taken for a delivery that did not happen goes back to wait, unless a newer note was placed meanwhile: then it is
 * dropped (`busy`). Its two callers: deliverByPrompt, for a submit that did not enter or threw, and the batch hook, for a
 * `delivered` line that could not be written.
 */
async function putBack($: EngineInterface, taken: Taken): Promise<void> {
  const set = await $.state.set(WAITING, taken.note, { ifVersion: taken.version })
  if (!set.isSet) await record($, 'deliver', taken.note.session, { kind: 'dropped', id: taken.note.id, reason: 'busy' })
}

/**
 * The note as a prompt of its own: taken, submitted, and `delivered` once the submit resolves: when the prompt entered
 * and its turn started, not when that turn ends (the mod API's words for `prompt.submit`; seen live on the author's
 * machine, 2026-11-17: a prompt queued behind a running turn resolved when it entered that turn, not when it was
 * queued). A submit the engine drops, or one that throws, puts the note back for the next batch or turn end. The line
 * comes after the submit, as only an entered submit is a delivery. The one gap, said here once: a prompt that entered
 * before its line (a line that can't be written, which also costs one errors.log line; or, inferred and
 * not seen live, a reload or the process's end in the few awaits between) leaves the agent a note whose answer the tool refuses as unknown
 * (docs/limitations.md, side-look's entry on the 4 MiB limit). Only ever run from detached work: a hook awaiting its
 * own submit inside its turn hangs.
 */
async function deliverByPrompt($: EngineInterface): Promise<void> {
  try {
    const taken = await claim($, 'deliver')
    if (taken === null) return
    const { note } = taken
    let entered: boolean
    try {
      entered = (await $.prompt.submit({ text: deliveryText(note.id, note.note, tool) })).drop === undefined
    } catch (error) {
      await putBack($, taken)
      return await noteError($, 'deliver', error)
    }
    if (!entered) return await putBack($, taken)
    await record($, 'deliver', note.session, { kind: 'delivered', id: note.id, how: 'prompt' })
  } catch (error) {
    await noteError($, 'deliver', error)
  }
}

/** The box as the person left it: a draft holds the note back (their own next prompt comes first). */
const isBoxEmpty = async ($: EngineInterface) => (await $.prompt.read()).text === ''

/** The main loop's turn has ended, not on an Esc: the waiting note goes as a prompt, unless a draft is in the box. */
async function atTurnEnd($: EngineInterface): Promise<void> {
  try {
    if (await isBoxEmpty($)) await deliverByPrompt($)
  } catch (error) {
    await noteError($, 'turn.complete', error)
  }
}

/**
 * A note placed at the look's return: when the session is already between turns, its last turn not ended by an Esc and
 * its box empty, it goes at once as a prompt. The turn's end writes `ended` before it takes, and this reads `ended`
 * after placing, so one of the two sees the other.
 */
async function deliverIfBetweenTurns($: EngineInterface): Promise<void> {
  if (ended === null || ended.aborted) return
  if (await isBoxEmpty($)) await deliverByPrompt($)
}

/** A look's line fields beyond the step's: its kind and what that kind adds, from the request's result or its rejection. */
function outcomeOf(result: ModelCompleteResult | { threw: unknown }): { kind: string; usage: unknown; model: unknown; rest: Record<string, unknown> } {
  if ('threw' in result) return { kind: 'failed', usage: null, model: null, rest: { reason: 'threw', detail: messageOf(result.threw) } }
  const { usage, model = null } = result
  if (result.isAnswered) {
    const reply = parseReply(result.text)
    const rest = reply.kind === 'note' ? { note: reply.note } : reply.kind === 'unreadable' ? { reply: result.text } : {}
    return { kind: reply.kind, usage, model, rest }
  }
  const detail = result.reason === 'api-error' ? `${result.status ?? 'no response'} ${result.error}` : null
  return { kind: 'failed', usage, model, rest: { reason: result.reason, detail } }
}

/**
 * One more model request of the main thread, detached from its step's hook: counted, and a look when one is due. While a note
 * of this session waits or a look runs, the look stays due and the count goes on. The count is kept with the conversation
 * (`lasts`): a resume or a fork brings it back, a rewind puts back what stood there, a compaction carries it and /clear starts
 * without it. Every set says `lasts`, as one without would stop it coming back. A plain set, with no version: the main
 * thread's requests come one after the other, seconds apart.
 */
async function count($: EngineInterface, turn: string, step: number): Promise<void> {
  try {
    const { value: counted = 0 } = await $.state.get(COUNTED)
    const requests = counted + 1
    if (isDue(requests, step, every)) {
      const session = await $.session.id()
      const { value: waiting } = await $.state.get(WAITING)
      if (waiting?.session !== session && !looking) return await look($, session, turn, step, requests)
    }
    await $.state.set(COUNTED, requests, { lasts: 'transcript' })
  } catch (error) {
    await noteError($, 'count', error)
  }
}

/**
 * One look: the count started over, the request, the line for its outcome in the file of the session it started for, and a
 * note then placed.
 */
async function look($: EngineInterface, session: string, turn: string, step: number, requests: number): Promise<void> {
  looking = true
  try {
    let result: ModelCompleteResult | { threw: unknown }
    let ms: number
    try {
      // First of all, so that a look that fails or stops below is not tried again at every request after it.
      await $.state.set(COUNTED, 0, { lasts: 'transcript' })
      const text = await textOf($, session) // a file that can't be read: no look, and the error goes to errors.log below
      // Near the mod API's 4 MiB: no look (the room left is kept for the lines of notes already placed); one errors.log
      // line per worker, the later looks stop the same way. The finally below clears the guard.
      if (isNearLimit(text)) return await noteError($, 'look', nearLimitText)
      const started = await $.clock.now()
      try {
        // Not $.model.fork, which reads the same cache but runs as an agent: it fires the person's SubagentStop hooks, and
        // its model can try a tool. Seen side by side on 2.1.358: the same request, and no hook.
        result = await $.model.complete({ from: {}, prompt: lookPrompt(givenOf(text)) })
      } catch (error) {
        result = { threw: error } // the mod API's own refusal: nothing to read yet, or after a /clear
      }
      ms = (await $.clock.now()) - started
    } finally {
      looking = false // the request has answered, or something before it threw
    }
    const { kind, usage, model, rest } = outcomeOf(result)
    let line: Record<string, unknown> | null
    try {
      // A note's id is counted from the same read its line is written on.
      line = await write($, session, before => ({
        kind,
        turn,
        step,
        requests,
        usage,
        model,
        ms,
        ...(kind === 'note' ? { id: nextId(session, notesOf(before)) } : {}),
        ...rest,
      }))
    } catch (error) {
      return await noteError($, 'write', error) // the outcome is lost, and a note is never placed
    }
    if (line === null || kind !== 'note') return
    if (await place($, { id: line.id as string, note: line.note as string, session })) await deliverIfBetweenTurns($)
  } catch (error) {
    await noteError($, 'look', error)
  }
}

// Deferred: only its name is announced, so registering it changes no session's cached prefix. No `required`: a call
// missing a field reaches the hook and gets our refusal and code, not the engine's schema error.
const TOOL_SPEC = {
  name: 'answer_side_note',
  description:
    'Records what you did with a side-look note: a note from another model, reading this session from the side, that ' +
    'reached you as "side-look note <id>". Give that id as "id" and one line on what you did with the note as "did" ' +
    '(acted on it and how, wrote it into your progress file, put it to the user, or dropped it and why). It appends ' +
    "that line to this session's side-look file, which a reviewer can read, and changes nothing else. A second " +
    "call for the same id adds another line; the newest counts. Only the session's main agent calls it.",
  inputSchema: {
    type: 'object',
    properties: {
      id: { type: 'string', description: 'The note\'s id, as the note gave it (like "a1b2c3d4-3").' },
      did: { type: 'string', description: 'One line: what you did with the note.' },
    },
  },
  isDeferred: true,
} as const

/**
 * The tool's answer: a call that carries an agentId is refused (`subagent`); `id` must be a note this session was given,
 * one with a `delivered` line in its file (trimmed, any case; a note dropped or never delivered is unknown to the agent
 * and is not listed in the refusal; the one gap: a prompt that entered before its line, deliverByPrompt), `did` a
 * string not empty once trimmed; then the answer line. The check reads the file in the same write that appends the
 * line. A file that can't be read or written is `io`: neither "unknown" (it may be there) nor a silent success is true.
 *
 * Why `subagent`: a tool served at tool.call runs ahead of the permission check that denies a fork's tools, and another
 * mod's fork of the session carries this one too, once the agent has loaded it: live (the author's machine, 2026-11-17),
 * the forks of a test copy that asked for a fixed note called it in 3 of 3 such sessions, each call carrying the fork's own
 * agentId, and wrote an answer the agent never gave. A subagent never gets a note (delivery is the main thread's), so it
 * loses nothing. A look itself runs no tool.
 */
async function answer($: EngineInterface, agentId: string | undefined, id: unknown, did: unknown): Promise<string> {
  if (agentId !== undefined) return subagentText
  let reply = ''
  try {
    const session = await $.session.id()
    await write($, session, text => {
      const notes = givenOf(text) // the notes this session was given: a dropped or never delivered one was never seen
      const wanted = typeof id === 'string' ? id.trim().toLowerCase() : undefined
      const found = notes.find(note => note.id.toLowerCase() === wanted)
      if (found === undefined) {
        reply = unknownIdText(shownOf(id), notes.map(note => note.id))
        return null
      }
      if (typeof did !== 'string' || did.trim() === '') {
        reply = emptyText(found.id)
        return null
      }
      reply = acceptedText(found.id)
      return { kind: 'answer', id: found.id, did: did.trim() }
    })
    return reply
  } catch (error) {
    await noteError($, 'answer', error)
    return ioText(messageOf(error))
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    try {
      errorsSeen.clear() // a second start in this worker (a respawn) starts over
      // No transcript, no look: its file would quote a session that the person keeps off the disk.
      interactive = e.isInteractive && !(await $.env.get('CLAUDE_CODE_SKIP_PROMPT_HISTORY'))
      every = EVERY
      if (interactive) {
        const { value, bad } = settingOf(await $.env.get('SIDE_LOOK_EVERY'), EVERY)
        if (bad !== null) await noteError($, 'setting', badSettingText('SIDE_LOOK_EVERY', bad, EVERY))
        every = value
        // Awaited here, it is listed from the first prompt; a reload registers it again.
        tool = (await $.tool.register(TOOL_SPEC)).tool
      }
    } catch (error) {
      await noteError($, 'session.start', error)
    }
    return next(e)
  })

  // Served here, ahead of the permission check: it only appends a line to the session's own file.
  on('tool.call', { tool: TOOL }, async ($, e) => ({ result: await answer($, e.agentId, e.id, e.did) }))

  // Between turns from the main loop's turn end (unless the next has started) to its next start.
  on('turn.start', (_, e, next) => {
    if (interactive && e.agentId === undefined) ended = null
    return next(e)
  })

  // The turn's end is marked first, so a look that returns after it sees a session between turns. The delivery is
  // detached: its submit resolves when the prompt entered and its turn started (seen live on the author's machine,
  // 2026-11-17: not when it was queued behind a running turn).
  on('turn.complete', ($, e, next) => {
    if (interactive && e.agentId === undefined) {
      ended = { aborted: e.isAborted }
      if (!e.isAborted) void atTurnEnd($)
    }
    return next(e)
  })

  // Inside a turn: the waiting note goes with the next batch of the main thread's tool calls, as context after the
  // person's own, its delivered line written first: when that line can't be written, the note is put back and the batch
  // gets nothing, so a note never reaches the agent here without its line. PostToolBatch runs once per batch, after
  // every call in it resolved and before the next request. A subagent's batch carries agent_id: the note is the main
  // session's.
  on('classic.PostToolBatch', async ($, e, next) => {
    const result = await next(e)
    if (!interactive || e.agent_id !== undefined) return result
    // No check for an Esc here. An Esc during a tool call never reaches this hook, and one while it awaited the hooks
    // beneath it still lets the engine keep the context it adds: live (the author's machine, 2026-11-17), the model read
    // the note with the person's next request either way, so the delivered line is true, and a check could not close the
    // window (an Esc during the take, or after the line). The design's "never after an Esc" is about a note submitted as
    // a prompt (the turn's end).
    try {
      const taken = await claim($, 'batch')
      if (taken === null) return result
      const { note } = taken
      try {
        await write($, note.session, () => ({ kind: 'delivered', id: note.id, how: 'batch' }))
      } catch (error) {
        // No line, no note: the tool takes an answer only to a note with a delivered line, so a note given without
        // one would have its answer refused for good. It goes back and waits for the next batch or the turn's end.
        await putBack($, taken)
        await noteError($, 'batch', error)
        return result
      }
      return { ...result, additionalContext: [...(result.additionalContext ?? []), deliveryText(note.id, note.note, tool)] }
    } catch (error) {
      await noteError($, 'batch', error)
      return result
    }
  })

  // Counted, and a look started, without being awaited: awaited, the main request would wait for it. A subagent's step carries
  // an agentId and counts for nothing (its work comes back to the main thread, which gets the looks).
  on('turn.step', async function* ($, e, next) {
    if (interactive && e.agentId === undefined) void count($, e.turnId, e.index)
    return yield* next(e)
  })
}

// The test world's base values, kept apart from register-world.ts so that world-ext.ts, which register-world.ts imports, can use them without a
// cycle: register-world.ts re-exports these, and the tests import them from there.

export const MIN = 60_000

export const T0 = 1_800_000_000_000

export const ID = 'aaaaaaaa-1111-2222-3333-444444444444'

export const LOG = `/home/someone/.claude/idle-compact/${ID}.jsonl`

/** Claude Code's config dir in these tests (no CLAUDE_CONFIG_DIR); a session's transcript is <CONFIG>/projects/-work/<id>.jsonl (what session.info answers, and dd reads). */
export const CONFIG = '/home/someone/.claude'

/** The project's progress file, which the agent names when it asks. */
export const PROGRESS = '/work/proj/docs/progress.md'

/** The closing clause of every wake-up, word for word. */
export const UNLESS = "unless the person's latest message says otherwise or you were waiting for their answer: then keep waiting"

/** A transcript line of the main thread (or another `type`), written at `at` (ms). */
export const tline = (at: number, over: Record<string, unknown> = {}) =>
  JSON.stringify({ parentUuid: null, isSidechain: false, type: 'assistant', uuid: `u-${at}`, timestamp: new Date(at).toISOString(), message: { role: 'assistant', content: [{ type: 'text', text: 'done' }] }, ...over })

/** What a wake-up after a compaction asks of the agent, word for word. */
export const GO_ON =
  `Read ${PROGRESS} whole unless you have read it since your context was last compacted, then go on with the next step, ${UNLESS}.`

/** The wake-up after an asked compaction, word for word as the mod sends it. */
export const WOKEN = `This is the wake-up for the compaction you asked for (compact_when_done). ${GO_ON}`

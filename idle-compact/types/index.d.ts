// idle-compact's values in $.state (the session's, kept across a hot reload of the mod): two numbers for the decision,
// the kept stretch, the agent's ask, and own work's two (the main loop's turn in flight, and its last Stop's background work).
// The ask's record is a file, not a value here: it must outlive the process (<config dir>/idle-compact/<id>.ask.json).

declare module 'claude-code' {
  interface PluginState {
    'idle-compact': {
      /** When the main loop last sent a model request (turn.step), in $.clock.now() milliseconds. A new one starts a new idle stretch. */
      lastStep: number
      /**
       * The `lastStep` whose stretch has been decided (a compaction, a logged skip, or a silent one: off and small). Written
       * before anything acts; not while the stretch waits for its own work, until that wait's decision or its keep-alive's end.
       */
      decidedStep: number
      /**
       * The kept stretch (decide.ts, Keep): `step` is its `lastStep`, `last` when the cache was last read (the request,
       * then each fork's start), `n` the forks sent. No field says what it is kept for: whether the stretch waits for its own
       * work is the tick's decision, so nothing left here across a reload can claim it. While the stretch waits for its
       * own work, `last` and `n` are what the decision counts its window and its cap from. Written by the decision and before
       * each fork; null once it stopped, or when a compaction of its stretch begins. Declared inline, as validate resolves no
       * named type here.
       */
      keep: { step: number; last: number; n: number } | null
      /**
       * The agent's ask (mcp__idle-compact__compact_when_done): the progress file it named, and the id of the session it was
       * made in, from the tool's accept to the main loop's next turn end, which takes it (null) before anything acts on it.
       * Written back only when a turn that isn't the agent's had begun (seen: a prompt of the person's queued in the asking
       * turn, and a typed /compact), so the next turn end takes it again. Any SessionStart of the main
       * session (a compaction, a clear, a start, a resume) takes it too, so an ask never outlives a compaction it didn't make.
       * An ask whose session id is no longer the current one is the person's to have taken over (a /clear): nothing is done for it.
       */
      ask: { progress: string; session: string } | null
      /**
       * The main loop's turn in flight: its id, from its turn.start to its turn.complete (whatever ended it: an answer, an
       * Esc, an API error, the usage limit); null once it ended, undefined before the first. Only in a session someone is
       * at. $.state is this process's and dies with it, so a turn of an ended process is never left in flight.
       */
      turn: { id: string } | null
      /**
       * What of its own still runs in the background, as the last Stop or SubagentStop (any agent's, the mod's own keep-alive
       * fork's too) listed it: how many of its `background_tasks` are the session's own work (a `shell`, a `workflow`, or a
       * `monitor` with a `command` (the Monitor tool's own, from 2.1.333) or an MCP `server` and `tool`; not a `subagent`, which
       * is counted from the live agent list, nor Claude
       * Code's own `dream`, `auto-mode scan`, `memory import`, `memory save` or `teammate`, nor a `cloud session` or an
       * `MCP task`, which are the session's but not used here (left out, revisited if either shows up), nor its
       * artifact watchers, `monitor` entries with none of those fields; a scheduled job is no work in flight). A SubagentStop with no
       * `background_tasks` array leaves it. A main turn's start leaves it too: a turn can end with no Stop (an Esc, an API error), and a
       * task the last Stop counted may still run. Null (unwritten) until the first Stop or SubagentStop.
       */
      background: { tasks: number } | null
    }
  }
}

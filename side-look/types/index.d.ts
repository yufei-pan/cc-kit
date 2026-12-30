// side-look's values in $.state (the session's, kept across a compaction and a hot reload of the mod): the one note waiting
// for delivery, gone with the process, and the count that says when the next look is due, which is also kept with the
// conversation. Every write of the note that another path may race is a compare-and-set on a version that write's own read
// or earlier write answered (register.ts, take and place). Whether a look runs and whether the main loop is between turns
// are variables of the worker, not state: a hot reload may reset them at no cost. Declared inline, as validate resolves no
// named type here.

declare module 'claude-code' {
  interface PluginState {
    'side-look': {
      /** The note waiting for delivery, at most one: placed when its line is written, taken (null) by the path that delivers or drops it. */
      waiting: { id: string; note: string; session: string } | null
      /** The main thread's model requests since the last look began, kept with the conversation (register.ts, `lasts`). */
      counted: number
    }
  }
}

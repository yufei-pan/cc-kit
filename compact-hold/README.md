# compact-hold

Keep one Claude Code session's context past the soft compaction limit until it nears the model's limit.

## Why

Re-sending a large context is most of what a long session costs, so it pays to compact at a soft limit well below the
model's window (`autoCompactWindow` in settings.json, or `/autocompact`). Some sessions should keep their context
anyway: a long investigation, a build in its last steps. `compact-hold on` in such a session holds its automatic
compaction until it nears the model's limit; every other session compacts at the soft limit as before.

## How it decides

The plugin's PreCompact hook leaves a session alone unless it is held. For a held session, each time compaction wants to
run, the first match wins:

1. The session has compacted since the hold was set: the hold ends, and compaction runs.
2. The session is at or past 850K tokens, or its last request failed with `Prompt is too long`: compaction runs.
3. Anything the hook can't read: compaction runs.
4. Anything else: compaction waits.

`/compact` always runs, and so does a subagent's own compaction, held session or not: it frees that agent's context, not
the one the hold keeps (the hook's input names the agent, `agent_id`; seen on 2.1.358).

A hold ends at any full compaction of the session recorded in its own transcript (`/compact`, 850K, `Prompt is too
long`), because what it kept is gone; run `compact-hold on` again to keep the new context. A partial summary from
the rewind menu doesn't end it, even at 850K or after `Prompt is too long`: the hold stands, and the next turn tells the
new size (Claude Code marks such a summary with `messagesSummarized`: not documented, seen on 2.1.358). An image or a
request that is too large doesn't release a hold: each of those errors prints its own way out, often one that keeps the
context. A hold also stops Claude Code's own idle compaction (it runs only on a one-hour prompt cache, once a session has
been idle 54 minutes; seen on 2.1.358: it asks the hook, as `auto`).

Why the hook reads the transcript, and no PostCompact hook ends the hold (tried on 2.1.358): that one runs after a partial
summary too, with nothing in its input that says so; it runs before the compaction is written, which a session that is
closed at that moment then never gets; and an Esc while a SessionStart hook runs lets a compaction land without it.

From 850K tokens up a hold no longer holds: any automatic compaction runs there, Claude Code's own idle one too (not
tried with the idle one). Going back with "Restore conversation" in the rewind menu does not change that for the next
prompt (a known limitation); "Summarize from here" does.

850K: the largest one-step jump seen was 125K tokens, so a held session at 850K still has room for its next step inside
a 1M window.

## Commands

The plugin puts `compact-hold` on the Bash tool's PATH, so an agent runs it inside its session:

    compact-hold on            hold this session
    compact-hold off           compact at the soft limit again
    compact-hold [status]      say whether this session is held
    compact-hold on <session-id>    the same from another terminal (by the script's path in the plugin folder)

`on` names the marker file it wrote: a hold works only where that file has the session's id in its name and stands in
the config folder that the session runs with.

`--json` prints `{"session": "<id>", "held": true|false}` instead, for programs; exit 0 means it looked, anything else
that it didn't. A hold is an empty file in `<config dir>/compact-holds/` (`~/.claude` unless `CLAUDE_CONFIG_DIR` says
otherwise), and its time is compared with the compactions in the session's transcript.

## Settings it relies on

- A soft limit (`autoCompactWindow`) below the model's window. Set at the model's own, the window compacts a session
  only near the model's limit, but Claude Code's idle compaction still runs there, at 200K tokens and more by default
  (what a hold does to it: "How it decides"). With none saved a session is on auto (400K tokens on Opus 5.6, Sonnet 5.6
  and Haiku 5.5, 2.1.354). `/autocompact` saves a per-model entry under `modelSettings`, which beats the top-level key
  for that model and does not carry over to a newer model. The window fires about 33K tokens below its number, so near
  967K at 1M. A session reads it when it starts (not probed), so a change reaches a running session only at a restart or
  resume, and a resumed session already past the limit compacts at its first request unless it is held (not probed
  either).
- `"precomputeCompactionEnabled": false`: a summary written in the background is swapped in later without running the
  hook, which would ignore a hold set after it was written. Compactions take about a minute longer instead.
- A model with a 1M-token window, for the 850K ceiling. With a smaller window a held session reaches the model's limit
  first: one request is refused as too long, the hook then lets the compaction run, and the session goes on.

## Install, turn off

A plugin folder (the kit's README, "Install, update, remove"): `hooks/hooks.json` holds the PreCompact hook (30 s
timeout: the hook reads the session's transcript whole for its compactions, and that read took 0.54 s for 700 MB on
the author's machine (2026-11-12), while a hook that hangs would otherwise hold the compaction for Claude Code's
default of 600 s for a command hook, its docs' "Hooks", "Common fields"), `bin/compact-hold` the script. Turn it off
in `/plugin`, or with `claude plugin disable compact-hold@skills-dir` (its id as a plugin folder, the kit's install
form); an unheld session behaves as without it.

## Known limitations

In the kit's `docs/limitations.md`: one huge step can fail a request while compaction waits; a held session can stick on
a too-large error with a wording it doesn't know; "Restore conversation" past 850K doesn't keep the hold; a held session's
subagents and teammates compact at their own limit.

## Tests

`tests/test_compact_hold.py` (pytest): the gate on real-shaped transcripts, the hold's life, the command line, and the
plugin's hook line run through a shell.

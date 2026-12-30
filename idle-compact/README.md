# idle-compact

A Claude Code mod: it compacts an idle interactive session before its one-hour prompt cache expires, so the next message
reads a short summary instead of re-sending the whole context uncached; where it can't for a safe reason (a draft, an
open question or permission prompt, a hold, a refused compaction or a PreCompact hook's veto, the session's own work
still running) it keeps the cache warm instead, for up to about 13 hours, as it does for a session from 200K up to a
threshold raised above 200K ("The threshold and the off switches"); on the 5-minute cache it does neither ("The cache it
relies on"); it compacts a session at its agent's ask, at a milestone, and wakes the agent after; and after a
compaction, clear, start, resume or fork it adds one line that points the agent at its progress file. It needs Linux,
honours a hold of compact-hold's ("compact-hold beside it"), and relies on the one-hour cache ("The cache it relies
on").

Claude Code has an idle compaction of its own, for a session on the one-hour cache (its docs; the threshold's default,
200K tokens, is theirs too: this README's "The threshold and the off switches"). It compacts an interactive session
whose context has reached the threshold about 54 minutes after the main loop's last request (its changelog; its settings
reference, under `idleCompaction`, says about an hour; seen at 54, 90% of the cached hour, on 2.1.353), and skips when
the rate-limit status of the last response is anything but `allowed` (on a subscription: near a usage limit), while a
question or permission prompt is open, within a minute of a keypress, and for a session started with the alias
`--model haiku` or `--model opusplan` (a full model id is not one); it tries once per request and never again, and
doesn't say why it skipped (these skip rules are not documented; check them after an update). idle-compact makes its own
decision two minutes later; where it can't compact either, for a safe reason, it keeps the cache warm ("The
keep-alive").

Everything below runs only in an interactive session (one that reports itself interactive when the mod loads; a `-p` run
or an SDK host gets only the reminder after a compaction, and, for a session that a window has used, writes down when it
sends each request: `older-copy`, below) and only for its main session: a subagent's requests and turns are not the
mod's, and a subagent's call of the tool is refused (`subagent`).

## The idle decision

A stretch runs from one model request of the main loop to the next. The mod checks once a minute, and **the first check
from 56:00 after the request on decides the stretch, once**: it marks the stretch decided, runs every check below, and
compacts or writes why not (an off switch and a session too small are silent). Nothing is retried inside a decided
stretch; a new request starts a new one. The exceptions are the session's own work, which makes the decision wait ("Own
work", below), and a check that comes while Claude Code's own compaction still runs.

The window opens at 56:00 because Claude Code's own idle compaction starts at 54:00 and goes first, and a compaction
called while it runs is refused. On the author's machine most of its compactions are over by then (36 to 131 s, a p95 of
117 s, up to 2026-11-13; in December 2026 a p95 of 172 s, and up to 206 s in a session of a large context); while one
still runs, the check leaves the stretch to the next, still in the window, which finds it compacted, or compacts it when
Claude Code's own failed. It closes at 59:00: the cache expires at 60:00, the compaction's own request must start while
the context is still cached, and a check from the opening on comes within a minute of it, so the request starts by 57:00
(a compaction of 258K tokens took 12.5 s on the author's machine) unless Claude Code's own compaction still runs then:
the mod asks at its first check after that one, and where that one ends after 59:00 the mod neither compacts the stretch
nor keeps it warm (`no-tick-in-window`), also where Claude Code's own failed.

The checks, in this order; the first that fails ends the stretch and is the log line's reason:

- no off switch is on ("The threshold and the off switches"; silent);
- the window hasn't closed: a first check after 59:00 means none inside it got this far (the process slept, the machine
  was too loaded, or Claude Code's own compaction ran past it), the cache may be cold, and nothing is compacted
  (`no-tick-in-window`);
- nothing of the session's own runs (`own-work`: the decision waits, "Own work" below);
- the context, Claude Code's own figure from its last response, is at least the threshold (200K by default); no figure,
  as right after a compaction or a `/clear`, counts as too small (silent). Under a threshold raised above 200K, a
  context from 200K to under it is not compacted but kept warm (`under-threshold`; "The threshold and the off
  switches");
- the main conversation's cache lasts an hour, not 5 minutes (`cold`; "The cache it relies on"). Asked with the size,
  before the band: a session on the 5-minute cache is not kept warm either;
- the prompt box is empty (`draft`). It is read once, at the decision: a draft there then means no compaction that
  stretch, even if it is cleared a minute later;
- no dialog is open (`dialog`; `prompt-unknown` when the box gave no clear answer). Probed only on an empty draft, so it
  never moves a cursor; tried with `/model`, `/config`, `/help`, a question from the model and a Bash permission prompt
  (2026-11-13);
- no other live process has the session open (`open-elsewhere`): the same session resumed in another terminal, where
  compacting this process's stale copy would write a boundary into a transcript the other one extends. The mod reads
  `<config dir>/sessions/<pid>.json` as Claude Code's own idle compaction does (a record counts when its process runs
  and started when the record says, which `/proc/<pid>/stat` tells; the form is not documented: check it after an
  update), with its own pid from the `CLAUDE_PID` Claude Code hands the programs it starts (its docs). When it can't
  tell (no `/proc`, as on macOS, no whole-number `CLAUDE_PID`, the folder unreadable, a running process's record torn)
  it skips (`open-unknown`), so without `/proc`, or under a Claude Code that sets no `CLAUDE_PID`, there is no idle
  compaction at all;
- the session isn't held (`held`; `hold-unknown` when its hold couldn't be judged: "compact-hold beside it");
- this window's copy is not the older one (`older-copy`): no request of the session is noted that is later than this
  window's own last one. Every process that has the mod loaded writes down when its main loop sends a request of a turn
  ("The log"; a subagent's requests are not noted). A later time means that the session has gone on elsewhere since this
  window last asked (in another window, a `-p` run or an SDK host), and a summary of this copy could take what was done
  there out of the next resume's context. A session that was only opened elsewhere, with nothing sent to the model
  there, is compacted as any other. A window without the mod writes nothing, nor does one in which no turn ran (only a
  `/compact`, say, or a `!` command with `respondToBashCommands` off) ([docs/limitations.md](../docs/limitations.md)).

Then it calls Claude Code's compaction once, as `/compact` does. If Claude Code refuses it (a turn is running, too few
messages), the person cancels it with Esc, or a PreCompact hook says no, that is the stretch's last word (`refused` or
`blocked`, with Claude Code's or the hook's words). A compaction adds one dim line to the session, not sent to the model
and kept in the transcript, so a person who comes back an hour later sees why the context is short: `idle-compact:
compacted after 56 min idle, 349K → 12K`.

The compaction decision checks no usage or rate limit (an owed wake-up waits at a usage-limit cut-off line: "Compacting
at the agent's ask"). A compaction refused at a limit (a subscription's usage limit, say) is logged as
`refused` like any refusal and starts the keep-alive, whose first re-send is refused too and ends it (`error`).

## The keep-alive

When the decision can't compact for a safe reason (a draft, a question or permission prompt open, a hold, Claude Code
refusing the compaction, a PreCompact hook vetoing it, the session's own work, or a context from 200K to under a
threshold raised above it: `draft`, `dialog`, `held`, `refused`, `blocked`, `own-work`, `under-threshold`), the mod
keeps that stretch's cache warm instead. It re-sends the main thread's last request with one short message ("The
conversation is paused. Do not continue the task. Do not call any tools: none exist. Output only a single period."),
every tool denied, as a fork of the session. The one exception is a tool that a mod serves itself: it is answered ahead
of the permission check that denies the rest. A re-send reads the context from the cache and renews it, and changes
nothing the person sees: not the screen, the transcript, the draft or the open question (seen live on 2.1.323). The
first re-send comes at the decision itself, the next whenever the same window opens again after the one before, so about
every 57 minutes. Other skips get none: another process, an older copy, a check that couldn't tell, a read that failed,
a missed window, a switch of conversation ("The gate"), a session too small or an off switch. The checks of a stretch
run one at a time, so within one load of the mod a window gets one re-send and the cap counts each: a check that comes
while the one before is still reading, compacting or re-sending leaves the stretch to it (a reload of the mod while a
check runs can add one re-send).

It stops when:

- a new request starts a new stretch (the person sent a message or answered the question; nothing is logged);
- it has sent 13 re-sends (`cap`), about 13 hours after the request. Measured on the author's machine (2026-11-13): idle
  stretches of 200K or more, replayed through caps of 1 to 48 at 0.1 times the context for a re-send and 2.0 for a cold
  return: 13 saved the most for the stretches with a turn in flight and came within 1% of the best for all; past 13,
  re-sends cost more than the rare later returns saved. Opus and Sonnet 5.5 and 5.6 charge half of that for a re-send;
  measured again at their price (2026-12-28) on the stretches kept warm since: about 1 in 100 had reached 13, and the
  best cap, 18, would have saved at most 0.6% more;
- a re-send is not a hit: it read under half the context, or wrote half or more. `uncached` when it sent half the
  context or more uncached (the cache is warm, but every later re-send would pay that part at the full input price),
  else `cold` (the cache had lapsed or the model changed);
- a re-send fails after Claude Code's own API retries (`error`; a re-send runs its normal retries: seen with a server
  answering 529), no re-send could go inside a window (`missed-window`), or the session turns out to be open in another
  process before a re-send (`open-elsewhere`, `open-unknown`);
- the session is on the 5-minute cache (`cold`, before a re-send: a wait for own work, whose decision doesn't read the
  cache);
- the context is gone (Claude Code compacted, `/clear`) or under the lower of 200K and the threshold (not for own work),
  or an off switch is turned on (nothing is logged).

The draft, the dialog and the hold the decision judged are not judged again, and the compaction isn't retried: clearing
the draft or ending the hold leaves the stretch warm, not compacted (`/compact` compacts it). Whether this window's copy
is the older one is asked before a compaction only: a stretch kept warm for a reason above is re-sent whether or not it
is, as a re-send of an older copy changes nothing. An Esc on an open question sends no request, so it starts no new
stretch, but it ends the turn: the next re-send has nothing to fork, and the keep-alive ends (`kept-alive` with
`nothing-to-fork`, then `keep-alive-stopped` with `error`; seen on 2.1.325).

What it costs: a warm re-send reads the context from the cache and writes a period (3 to 91 output tokens on Haiku, 3 to
145 on Opus at xhigh, which thinks first, in the live runs on the author's machine), so about a twentieth of the context
at the input price per idle hour on Opus and Sonnet 5.5 and 5.6: for a 400K session about 20K input tokens' worth an
hour, against the 800K a cold re-send costs at the one-hour cache-write price. When the last reply was only a tool call
(a question with no sentence before it), a re-send can't read that request's own new part, its tool results, from the
cache, and pays it in full every time: seen on 2.1.325, after four file reads, a re-send read 139,149 of 139,151 tokens
with a sentence before the question, and 39,016 read, 445 written and 99,636 uncached with the question alone; that part
was a median of 0.5% of the context in stretches with a question open (measured on the author's machine, an upper
bound). On an API key every re-send is billed to the key, including all 13 of a session nobody comes back to
([docs/limitations.md](../docs/limitations.md), "a session kept warm that is never resumed pays every re-send").

Every re-send fires the person's `SubagentStop` hooks once (a failed one, `StopFailure`), with an agent id of its own,
an empty `agent_type` and a last message of "."; so does a compaction (seen live, 2026-11-17). `PreToolUse` would fire
only if a re-send tried a tool, which none has (on the author's machine, 31 live re-sends on Haiku 5.5 and Opus 5.5,
and 11 in a probe).

## Own work: warm while it runs

While the main loop is idle and something of the session's own still runs, a session on the one-hour cache is kept warm,
at any size, so the hand-back reads the context from the cache (on the 5-minute cache the keep-alive stops `cold` before
any re-send, and that decides the stretch: nothing is re-sent, and no later window asks again). Own work is a subagent
that isn't done in the live agent list (pending, running or waiting), or a background shell, a workflow, a Monitor
tool's monitor or an MCP monitor in the snapshot of the last Stop or SubagentStop (their `background_tasks`, of any
agent: each re-send's own SubagentStop refreshes it). Claude Code's own tasks (`dream`, `auto-mode scan`, memory imports
and saves, its artifact watchers) are not, nor is a scheduled job, which runs nothing meanwhile. A `cloud session` or an
`MCP task` the session started is left out too (revisit if either shows up): a session whose only background work is one
is decided as at any window, so it is compacted from the threshold up at 56 minutes while that work runs. A background
shell started inside a turn that ends with no Stop (an Esc, an API error) is not in the snapshot until the next Stop or
SubagentStop lists it: with nothing else running, the session is decided as at any window.

- **The decision waits.** It skips as `own-work` (one line per stretch) and leaves the stretch undecided; the keep-alive
  forks, with no size floor, and the window is measured from its last re-send, so on the one-hour cache the decision
  runs again at each window. With the work still running it waits again; with none, it decides as at any window:
  compacted from the threshold up (each re-send has read the cache, but the compaction may not: the one that came at the
  cap, on 2026-12-12, read 21K tokens from it and sent 333K uncached, cause not proven), kept warm from 200K to under a
  threshold raised above it (`under-threshold`), and cold and silent under the lower of 200K and the threshold.
- **At the cap** own work is no longer asked: work that never ends (a dev server, a hung subagent) would hold the
  session warm for 13 hours and then leave it cold, so the decision decides the stretch there as at any window. From
  200K to under a threshold raised above it that is `under-threshold`, and the keep-alive, already at its cap, stops:
  the session goes cold uncompacted there.
- **A keep-alive's end decides the stretch** (a cold or failed re-send, another process, a missed window, the cap).
- **A window that opens inside a turn** (a foreground subagent or a long foreground command still running at 56
  minutes): the decision doesn't ask whether a turn is in flight. A subagent still running, or a background shell of an
  earlier turn that the snapshot still lists, is own work, so the stretch waits and forks, at any size; with no own
  work, Claude Code refuses the compaction ("a turn is running": `skipped`, `refused`) and the keep-alive starts, as
  after any refusal.
- **The hand-back** starts a main turn, whose request ends the stretch (seen on 2.1.326 for a background shell, a
  background subagent and a monitor; a workflow's hand-back is not checked live).
- **Claude Code's own idle compaction is held off** while own work runs and the stretch is undecided: an automatic
  compaction of the main session with no turn in flight is skipped with a line of the mod's that says own work is still
  running, and one `held-off` line in the log per stretch. Where the mod can't tell whether another process has the
  session open (without `/proc`, on macOS, say) it is not held: the mod could neither keep the session warm nor compact
  it there ("The idle decision"). Seen on 2.1.353 (2026-12-19): a throwaway session on Haiku 5.5 with the kit's
  idle-compact and compact-hold installed, at the default threshold, its context 228,080 tokens (five 40 KB files of
  random base64 read) and a background `sleep 5400` as its own work: the mod logged `held-off` (`own-work`) 54 minutes
  after the last request, no PreCompact hook ran and no compaction boundary was written; at 57 minutes the decision
  skipped as `own-work` and its re-send went out.
- **What the mod keeps** for it, in the session's state (a reload of the mod keeps it; a `/clear` or an in-process
  `/resume` empties it, and it ends with the process): `turn`, the main loop's turn in flight, from its start to its end
  whatever ended it; and `background`, how much background work of its own the last Stop or SubagentStop listed, written
  at each Stop of the main loop and at each SubagentStop that carries a `background_tasks` list, and kept until the next
  (a main turn's start leaves it).

Seen on the author's machine (2.1.326, 2026-11-17, Haiku): a 395K session with a background `sleep 7000` was skipped as
`own-work` at 56.5 minutes and its re-send read 395,243 of 395,245 tokens from the cache; at 112.5 minutes the same
again; the shell's end at 116.7 minutes started a main turn whose request read 395,243 tokens and wrote 425.

## Compacting at the agent's ask: `compact_when_done`

An agent at a milestone, with more work to do, can shed its context and go on with nobody there. It brings the project's
progress file up to date, loads the deferred tool `mcp__idle-compact__compact_when_done` with ToolSearch (only its name
is listed, so loading the mod leaves a session's cached prefix alone) and calls it with `{"progress": "<the file's
absolute path>"}` (`path` works too). It answers at once: "Accepted: this session compacts when this turn ends. End your
turn now. ...", or a refusal that says what the mod checked and ends "Not compacted. Go on with the next step now.". The
refusals, in the order checked: `subagent` (it would shed its parent's context); `path` (none, a relative one, or not an
existing file); `held` (compact-hold holds the session); `hold-unknown` (compact-hold didn't answer); `small` (the
context is under the lower of 200K and the threshold, or has no figure, so a freshly woken agent can't compact in a
loop: "Refused (small): the context is 199999 tokens, under the 200000 from which this session can be compacted at its
ask. ..."). The tool's text tells the agent not to call it in a turn that ends waiting for the person.

At the main session's next turn end the mod takes the ask, then:

1. an Esc ended the turn: nothing more happens;
2. the session is no longer the one the ask was made in (a `/clear` or an in-process `/resume` has run): nothing more
   happens, whatever the hold says;
3. compact-hold, asked again at the turn end: held, or no answer, gives the did-not-run wake-up;
4. it compacts once, telling the summary to keep the progress file's path and leave its rows to the file. A turn that
   isn't the agent's and holds the conversation by then (a prompt the person sent during the asking turn, their
   `/compact`, a turn begun during the summary) goes first: the ask is put back, and compacted at that turn's end or
   settled by their compaction. An Esc during the compaction cancels it, and nothing more happens; a PreCompact hook's
   veto or any other refusal gives the did-not-run wake-up. After a compaction: one dim line (`idle-compact: compacted
   at the agent's ask, 349K → 12K`), then the wake-up. How long the compactions took on the author's machine is in the
   limitation "a /clear during an agent's own compaction lets its wake-up reach the new session".

A SessionStart of the main session settles an ask whose turn hasn't ended yet: after another compaction (the person's or
Claude Code's own) the agent gets the third wake-up below; after a clear, a start or a resume the ask is dropped without
a word. The wake-ups are prompts in the plugin's name, and each has the clause "unless the person's latest message
says otherwise or you were waiting for their answer: then keep waiting":

- "This is the wake-up for the compaction you asked for (compact_when_done). Read <file> whole unless you have read it
  since your context was last compacted, then go on with the next step, <the clause>." It claims no outcome: it is the
  text written before the compaction, and the one sent if the mod reloads, the process ends or the conversation can't be
  confirmed in between;
- "The compaction you asked for (compact_when_done) did not run: <why>. The context is as it was. Go on with the next
  step, <the clause>. Do not ask again before your next milestone." (`<why>`: the hold, compact-hold not answering, the
  PreCompact hook's reason, or Claude Code's words);
- "The session was compacted, but not by the compact_when_done you asked for: the person or Claude Code compacted first,
  so that ask was dropped. ..." and then as the first, from "Read <file>".

A wake-up queues behind a turn that a message sent during the compaction starts first (about one in nine on the author's
machine, 2026-12-24, up to 20 minutes late). In that turn the agent has read its file already, as the reminder asks
("The reminder"): hence the "unless". Where it has asked again in that turn, that ask runs at the end of the wake-up's
turn, a turn late. The wake-up says nothing of it, on purpose: told to end its turn for a later ask, an agent that took
the ask in its summary for one would be left with nothing to wake it.

An ask is stopped by a refusal, by `compact-hold on` (refused as `held`, and asked again at the turn end), and by
`DISABLE_COMPACT`, under which Claude Code refuses the compaction and the agent gets the did-not-run wake-up. The idle
switches don't stop it. An ask whose summary request the API itself refuses ends the same way: the agent gets the
did-not-run wake-up with the API's words, and goes on (seen live).

**The ask's record.** Just before the ask's compaction (and before the wake-up of the other two kinds) the mod writes
`<config dir>/idle-compact/<session id>.ask.json`: `progress`, `session`, `at` (milliseconds), `why` (`compacted`,
`other-compaction` or `did-not-run`) and `wake` (the wake-up's text), one per session, and `settled` (the time) once the
ask is answered: the wake-up's submit resolved (sent, dropped or thrown), the compaction was put back as busy or
canceled by Esc, a switch voided the ask before its compaction ("The gate"), a `/clear` gave the session a new id (the
cleared id's record is settled then), or the transcript shows a request after `at`. While a record is open and the
transcript's newest main-thread assistant line is older than it (a prompt of the person's or a hand-back answers it; a
local slash command doesn't), the session is owed its wake-up at any check with no turn in flight, at any idle age: a
mod reload during the compaction doesn't lose it (the next check sends it), and the record outlives a restart and a
resume of the conversation. Not while another process has the session open, or while that can't be told (as the idle
decision asks it): the record may be the one that process is compacting for right then, and its agent is the one to
wake. The first check that holds a wake-up back writes one `waiting` line. Without `/proc` (macOS) it can never be told,
so there no check sends an owed wake-up: the record waits for the person's next request. A record is not woken while the
transcript's newest main-thread line is a usage-limit cut-off older than the record: it waits for the person's next
request, which settles it. That line is read from the end of the file that Claude Code names as the conversation's
transcript at that moment (it moves when a session enters a git worktree), with `dd`, 64 KiB first, then 4 MiB at a
time back toward the start, until a main-thread assistant line is found, so the whole file is read only when it has none
(transcripts run to hundreds of MB); where Claude Code names another conversation's, or no file is there, the check
decides nothing and writes one `error` line. The tests run these steps against fakes of Claude Code's answer and of
`dd`. With no record open no transcript is read. The decisions after an ask run one at a time, and one queued behind
another reads its record again first (when its file can be read), so in the seconds after the compaction a check sends
no second wake-up, and an ask already answered is not woken twice.

## The gate

Every act of the mod that shows in, or changes, the conversation that runs (the idle compaction, the ask's compaction, a
re-send, a wake-up, a dim line) is made through one helper, which asks which conversation runs and makes the act in the
same step, with nothing awaited between the answer and the call. A `/clear` or an in-process `/resume` can land in the
seconds the reads before an act take (the hold's read alone took 0.54 s for a 700 MB transcript), and the act would then
reach the conversation switched to on the old one's facts. When the conversation is not the one the act was decided for,
a switch is under way, or Claude Code can't say which conversation runs, the act is not made. The idle decision's
stretch counts as decided, with a `skipped` line, reason `switch` (its `detail` "the conversation could not be
confirmed" when none of the mod's own events saw a switch), written when Claude Code can say which conversation runs, as
the log's file is named by it, and not otherwise. A re-send is not sent and a dim line is not shown. A wake-up is not
sent, and its record stays open, owed when its conversation runs again (a `/clear` settles it). A switch that stops the
asked compaction before it has returned voids the ask, as an Esc does, and its record is settled (one inside the
compaction's own call that lets it run is as one after it); where none of the mod's events saw one (Claude Code answered
no id, or one no event named), the record stays open and owed.

Claude Code raises a session end (`clear` or `resume`) a few milliseconds before the next SessionStart and empties the
session's state in between, and after an in-process `/resume` its answer to which conversation runs still names the old
one for a moment (live on 2.1.333, 2026-12-01: the end 2 to 58 ms before the start, the old id 14 to 249 ms after it,
upper bounds; on 2.1.332 up to 6.5 s). The mod tells a `/clear` by its SessionStart's own source, and an in-process
`/resume` by the session end before it. Its checks wait through both, with one `error` line (`where` `conversation`)
that says why. The wait for a session end's SessionStart ends when that comes, or, if it never does (a `/resume` that
fails or is canceled after its end: not seen live), at the next main turn's start, which releases it with one `error`
line (`where` `turn.start`); there is no time bound, as the resume can wait on a dialog with the state already emptied
(not seen live). The wait for Claude Code's answer to name the new conversation ends when it does, or at the next
SessionStart. What no placement closes is a switch that begins during the act's own call: that one act reaches the
conversation switched to (seen with the wake-up: Claude Code holds a `/resume` typed during the asked compaction until
it ends, and it began 4 to 8 ms after the wake-up was submitted in 4 runs of 4 on 2.1.333). Two tests pin the gate's
form: the form scan and the gate tests ("Tests").

## The reminder

A SessionStart hook of the mod (no settings edit) appends one line of context to the SessionStart's answer, after the
context already in it. It names no path: each project keeps its progress file somewhere else.

| SessionStart of | after a compaction | after a clear, a start, a resume or a fork |
|---|---|---|
| the main session, with someone at it | the compact line | the start line |
| the main session, headless (`claude -p`) | the compact line | nothing (every one-shot script would carry it) |
| a subagent | nothing | nothing |

A fork's SessionStart has the source `fork` (Claude Code's docs; seen live on 2.1.358 after `/branch`, and in a session
sent to the background). Whether someone is at the session is told by the `CLAUDE_CODE_SESSION_ATTENDED` that Claude
Code sets for a hook's programs (1 at an interactive start and at a `--resume`, 0 in a `-p` run: seen live on 2.1.358)
when the hook runs before the mod's own start has finished, as Claude Code raises the two events side by side.

The compact line: "A compaction just ran. Before any other work, read the progress file of the project you are working
on whole (the one the summary names, or the one your instructions or memory name), and never rebuild the list of open
work from the summary." The start line: "This session has just started, been cleared, or been resumed (<the time>): if
your instructions or memory name a progress file for the project you are working on, read it whole before continuing
that project's work." It carries the time because Claude Code drops a hook's line that the conversation already holds:
on 2.1.358 a line that never changed came once over a start and four restarts of a conversation, one with the time each
time.

## The threshold and the off switches

The threshold is Claude Code's own knob, read the same way, so one setting moves both:
`CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS`, a whole number of at least 1 (digits, a whole exponent such as `2e5`, or digits
grouped in threes), default 200000; 1 to 99999 count as 100000, and anything else (0, a negative or a non-numeric value)
as unset, so 200000 (Claude Code's docs; they don't name the exponent and the grouped form: check those after an
update). Set it in claude's environment, or the `env` block of `settings.json` or of a file given as `--settings FILE`;
it is read at each decision and each ask. A session that Claude Code compacts first never reaches the threshold, so the
mod's idle compaction never takes it, and an ask doesn't either when Claude Code compacts the session before the lower
of 200K and the threshold: Claude Code compacts about 33K tokens below its compaction window, so with
`autoCompactWindow` at 200000, or on a model whose own window is 200K, set the threshold below that point (the kit's
README, "Settings the kit relies on"). `CLAUDE_CODE_IDLE_THRESHOLD_MINUTES` and `CLAUDE_CODE_IDLE_TOKEN_THRESHOLD` only
time Claude Code's "/clear to save tokens" hint, and change neither (not documented; check it after an update).

**A threshold raised above 200K moves only where idle compaction starts.** Under the lower of 200K and the threshold a
session goes cold, and an ask is refused. From there up to the threshold (the band) an idle stretch is not compacted but
kept warm, as under a hold: a `skipped` line with reason `under-threshold`, then a re-send at each window, up to 13,
stopping as any keep-alive does ("The keep-alive"); an ask there is taken. From the threshold up it is compacted. At or
under the default threshold the band is empty. The band is kept warm because a warm re-send, one an hour, costs about a
twentieth of the context at the input price on Opus and Sonnet 5.5 and 5.6, and a cold return about twice the context
("The keep-alive"). What it costs (a known limitation, which also names an Esc:
[docs/limitations.md](../docs/limitations.md)): a band stretch is kept warm, not compacted, so when a usage limit is
reached meanwhile, the session meets it uncompacted: the next re-send is refused, and the first turn after the reset
re-sends the whole context cold, where at the default a stretch compacted at 56 minutes would read its summary. A
stretch in the band that outlasts the 13 re-sends goes cold uncompacted, and so does an own-work wait that reaches its
cap there ("Own work"). At the default the same stretch would be compacted instead, where the idle decision's other
checks allow (at 56 minutes, or at the cap for an own-work wait).

Claude Code reads the same variable, so its own idle compaction leaves the band alone too. Seen on 2.1.353 (2026-12-19,
throwaway sessions on Haiku 5.5 whose context was 40 KB files of random base64 read, no mod installed): with the
variable at 100000, set in the environment or only in a `--settings` file's `env` block, Claude Code compacted a 148K
session at 54 minutes; with 400000 in a `--settings` file it left a 227,495-token session alone (watched to 62
minutes), while a control of 227,649 tokens whose `--settings` file lacked the variable, started in the same second,
was compacted at 54 minutes. Again on 2026-12-20, with two sessions made the same way and the kit's idle-compact and
compact-hold installed in both, Claude Code compacted the control (227,545) at 54 minutes and left the other (227,687)
alone, the mod logged `skipped` `under-threshold` for it at 57 minutes, a re-send read the context from the cache, and
an ask at 228,803 tokens was accepted and compacted it to 6,165.

2.1.353 shows a notice that a session on `auto` now compacts near 400K tokens instead of 1M (seen on a throwaway Haiku
5.5 session with no `autoCompactWindow`; Claude Code's changelog for 2.1.334 says the 400K auto
window is rolling out), so a threshold of 400000 may not be reached there (not run): set the window well above the
threshold (the window fires about 33K below its number). `/autocompact 1m` is the notice's own opt-out (the kit's README,
"Settings the kit relies on").

To turn the idle compaction and the keep-alive off, any of Claude Code's own switches for its idle compaction (its
docs): `"idleCompaction": false` in `settings.json` (the switch of idle compaction itself, Claude Code's and the mod's;
it also turns off Claude Code's automatic summary on resume); `"autoCompactEnabled": false` (what `/config`'s
Auto-compact writes); `DISABLE_AUTO_COMPACT` or `DISABLE_COMPACT` set to `1` (`true`, `yes` and `on` count too) in the
environment or the settings' `env` block (`DISABLE_COMPACT` also stops `/compact` and every ask). Each is read at the
decision and before each re-send, so an edit counts from the next decision (56 minutes after a request at the earliest)
or the next window of a kept stretch; while one is on, both do nothing and log nothing. A variable removed from the
`env` block stays set in a running session (seen live, 2026-11-12): to turn the mod back on there without a restart, set
it to `"0"`. Asks have no switch of their own, and the reminder none but turning the mod off.

## compact-hold beside it

A hold (`compact-hold on`, the kit's [compact-hold](../compact-hold/README.md)) keeps one session's context, and the mod
honours it: the idle decision skips (`held`, and keeps the stretch warm) and an ask is refused (`held`). A hold is a
file, `<config dir>/compact-holds/<session id>` (`<config dir>`: `CLAUDE_CONFIG_DIR`, else `~/.claude`). Without one the
session is not held, whether compact-hold is installed or not, and the mod runs nothing.

With one, compact-hold says whether the hold still stands (a compaction since may have ended it): the mod runs `<config
dir>/skills/compact-hold/bin/compact-hold status --json <session id>`, where the kit's install puts it; each run gets 10
s (compact-hold reads the whole transcript: 0.54 s for 700 MB on the author's machine, 2026-11-12). Only a JSON object
whose `held` is true or false is an answer. Anything else, a compact-hold that is not at that path included, leaves the
context alone: the idle decision skips as `hold-unknown` (no keep-alive), and an ask is refused as `hold-unknown` (the
agent reads "compact-hold didn't answer"). One `error` line (`where` `compact-hold`) names the path and why, once per
load and message, when the program can't start (not there, or its exec bit lost), runs past its 10 s, or prints
something that is not JSON, or `null`. Any other JSON with no boolean `held`, and a run that exits non-zero, write no
line.

## The cache it relies on

The window assumes the one-hour prompt cache for the main conversation, and the keep-alive for its re-sends. Which
sessions have it, and the settings an API key or a cloud provider needs for it, are in the kit's README ("Settings the
kit relies on"). A session on the 5-minute cache is neither compacted nor kept warm when idle: by the window its cache
is 51 minutes gone, so a compaction would read the whole context at the full input price, for a person who may not come
back, and a re-send would write it all once more. The decision skips as `cold`; Claude Code's own idle compaction is for
the one-hour cache too (above). The lifetime is Claude Code's own figure, `promptCache.ttl` of the session's usage (seen
live on 2.1.357 and 2.1.358: `5m` on an API key with no setting, `1h` with `promptCacheTtl` at `"1h"`); a Claude Code
that gives none counts as the hour. An agent's ask is compacted on any cache.

## The log

One file per session, `<config dir>/idle-compact/<session id>.jsonl`, one JSON line per outcome, each with `at` and
`session`. It says what the mod did to a session, or why a big one went cold: **a decided stretch gets one line, unless
an off switch was on or the session was too small**, and a stretch a new request ended before the window gets none. A
kept stretch adds a line per re-send and at most one when the keep-alive stops; an own-work wait adds its `own-work`
line once, and the decision's own line when it ends. So a session that never compacted, was never a candidate, never
failed and never asked has no log. A line that can't be written (a full disk, say) costs only lines: what the mod does,
and the state it keeps, go on as they would with the line written.

- `compacted`: the idle compaction, with `idleMinutes`, `contextTokens`, `minTokens`, `tokensBefore`, `tokensAfter`,
  `durationMs` and the compaction request's `usage` (its `cache_read_input_tokens` is how much the cache still served).
- `skipped`: no compaction, with `idleMinutes`, `reason` and `detail`. The reasons: `cold` (the 5-minute cache),
  `draft`, `dialog`, `open-elsewhere`, `held`, `older-copy`; `prompt-unknown`, `open-unknown`, `hold-unknown` (it
  couldn't tell); `refused` (Claude Code's words, or an Esc) and `blocked` (the PreCompact hook's reason); `error` (a
  read failed: `<fact>: <message>`); `no-tick-in-window`; `switch` (the gate gave way); `own-work` (the wait: once per
  stretch, `detail` null); `under-threshold` (a context from 200K to under a threshold raised above it: once per
  stretch, `detail` null).
- `kept-alive`: one re-send, with `n` (the stretch's re-sends so far), `idleMinutes`, `contextTokens`, `usage`,
  `durationMs` and `reason`: null when it answered, else `empty-reply` (still judged by its usage), `api-error`,
  `aborted`, `nothing-to-fork` or `threw`.
- `keep-alive-stopped`: with `n`, `reason` (`cap`, `cold`, `uncached`, `error`, `missed-window`, `open-elsewhere`,
  `open-unknown`; where the decision ends an own-work wait, the decision's reason, beside its `skipped` line) and
  `detail` (for `error`: the API error's status and kind, the re-send's reason, the thrown
  message, or the read that failed; else null).
- `held-off`: Claude Code's own idle compaction skipped while own work runs, with `reason` (`own-work`) and
  `idleMinutes`; once per stretch.
- `ask-refused`: a refused call of the tool, with `code` and `detail` (`subagent`: the agent's id; `path`: what the call
  gave, as JSON, or `no "progress"`; `small`: `<context> < <floor>`, or `no figure < <floor>`, the floor being the
  lower of 200000 and the threshold; else null).
- `ask-compacted`: the ask's compaction, with `progress`, `tokensBefore`, `tokensAfter`, `seconds` and `wake` (`sent`,
  or Claude Code's words when it dropped the wake-up or the submit threw).
- `ask-skipped`: an accepted ask that didn't compact, with `progress`, `reason` (`held`, `hold-unknown`, `blocked`,
  `refused`, `other-compaction`), `detail` (the hook's reason or Claude Code's words; else null) and `wake`, as above.
- `woken`: a check sent the wake-up an open record was owed, with `wake`.
- `waiting`: a check held an owed wake-up back, with `reason` (`open-elsewhere` or `open-unknown`); one per wake-up in a
  load of the mod.
- `error`: something in the mod failed, with `where` and `message`, once per place and message per load. While Claude
  Code can't say which conversation runs, no line is written at all, as the file is named by that id.

The ask's lines: one per refused call, and one per accepted ask whose wake-up was sent or tried, written once its submit
resolved. An accept, an Esc, a put-back, a dropped pending ask and an ask whose session changed leave none. To read
them:

    cat "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"/idle-compact/*.jsonl | sort
    jq -c 'select(.outcome != "compacted")' "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"/idle-compact/*.jsonl
    jq -c 'select(.outcome == "kept-alive") | [.at, .n, .usage.cache_read_input_tokens]' "${CLAUDE_CONFIG_DIR:-$HOME/.claude}"/idle-compact/*.jsonl

Beside the logs lie the asks' records (`<session id>.ask.json`, "The ask's record") and the sessions' notes, one for
each session used in a window: `<session id>.request`, 13 bytes, the time in milliseconds of the newest request of the
session's main loop, whichever process sent it. It is written again at each such request (one small write per request):
by a window always, by a `-p` run or an SDK host only where the file is there already, so a one-shot run leaves none. A
subagent's request, a compaction and a re-send write nothing. The idle decision reads it (`older-copy`). One that is
missing, torn or unreadable counts as nobody else's request; a write or a read of it that fails costs one `error` line
(`where` `request`). Nobody removes these files, nor the logs.

`<config dir>` is `CLAUDE_CONFIG_DIR`, else `~/.claude`. With neither `CLAUDE_CONFIG_DIR` nor `HOME` set the mod can't
tell where the config folder is: it writes no file, compacts nothing and re-sends nothing.

A record or a line can quote a progress file's path and Claude Code's words: keep the folder as private as the
transcripts.

## A machine's own part

A machine can lay its own part over this folder: `hooks/machine.ts` is the place. It does nothing as shipped, and is no
stable interface: the file laid over it replaces it whole, and may change what this README says.

## Install, turn off

A plugin folder with a hooks module (the kit's README, "Install, update, remove"), on Linux. compact-hold beside it is
for those who want to hold a session ("compact-hold beside it"). It asks Claude Code where a transcript is and runs `dd`
(`iflag=skip_bytes`; coreutils' or uutils') to read its end. No options. A session that has loaded it reloads it when
its folder is replaced; an idle stretch under way keeps its clock and its decision, which live in the session's state,
and the tool is offered from the next turn on (seen on the author's machine, 2026-11-15). A session that has not loaded
it gets it at `/reload-plugins` or a restart (a restart not probed). Turn it off in `/plugin`, or with `claude plugin
disable idle-compact@skills-dir`; to stop only the idle compaction and the keep-alive, use an off switch above.

## Known limitations

In the kit's [docs/limitations.md](../docs/limitations.md): a session left on a prompt no hook closes is kept warm about
13 hours, then goes cold; a stretch in the band under a raised threshold goes cold uncompacted; a compaction during an
API overload can make a returning person wait; a session resumed elsewhere by a window without the mod can have its
older copy compacted; a `-p --resume` run that saves nothing counts as the session's newest request; a session kept warm
that nobody comes back to pays every re-send; a re-send after a bare tool call misses the newest part of the context;
every re-send fires the person's `SubagentStop` hooks; an Esc on the open question after the decision ends the
keep-alive; a re-send that fails after Claude Code's own retries ends the keep-alive; a `/clear` or `/resume` during an
agent's own compaction lets its wake-up (or any act begun in that instant) reach the conversation switched to; a local
slash command at the end of an asking turn leaves the agent waiting for the next prompt; a `/clear` or `/resume` before
an agent's own compaction has run drops its ask; a task stopped from the tasks dialog keeps a session warm one window
more; a session's own websocket Monitor does not keep it warm; and while Claude Code can't say which conversation runs,
the log gets no line.

## Tests

`claude plugin test idle-compact`, against Claude Code's own kit with a mocked clock, spending nothing: the decision as
a pure function, every rule and the window's edges (`tests/decide.test.ts`), the transcript's and the ask record's
readers (`tests/decide-transcript.test.ts`), and the wiring against the engine's own dispatcher
(`tests/register*.test.ts`: the idle decision and the keep-alive, own work, the ask and its record, the transcript's
end, and the gate: every engine call counted, the call right before each act asserted to be the gate's read, and a
switch landed in each). `tests/test_idle_compact.py` (pytest, no `claude` needed) is the form scan: it fails any call on
the engine in the mod's files that is not one act made through the gate or on a short list of reads. In the kit's
checkout, `make test` runs all three: `claude plugin validate idle-compact`, `claude plugin test` and pytest.

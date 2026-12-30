# permission-timeout

**This plugin is for auto mode. It acts in auto mode and `bypassPermissions`, and in no other:** in the modes
where you work by hand (Manual, accept edits and plan mode) you sit at the keyboard, so Claude Code asks you as it does
without the plugin, for your subagents' calls too, and waits for you as long as it takes. In `dontAsk` it has nothing to
do: Claude Code refuses there by itself and at once what is not allowed, questions too, and calls no such hook (seen on
2.1.358). One exception, a subagent or a teammate that is itself in auto mode while the session is not, is under "Which
mode counts" below.

In auto mode, a permission prompt or a question in an interactive main session (one started in a terminal: probed on
2.1.333; the Claude app's sessions were not probed; a `claude --bg` session is not one, "Only an attended session")
doesn't sit for hours. When nobody has answered it in 30 minutes, the hook answers No for the person, and the session
goes on with what doesn't depend on the answer. A foreground subagent's gets the same 30 minutes. A background
subagent's is answered No at once: the subagent does what it can without that step and names the step in the report it
hands back, and the session that started it makes the call itself, where needed. `bypassPermissions` is treated the same
way. Such a session still asks its questions (`AskUserQuestion` is never approved by itself: Claude Code's docs) and the
calls your `ask` rules name, and each of those gets the 30 minutes too.

**In auto mode you are never asked about a background subagent's call,** also while you sit there, and nearly every
subagent runs in the background. An in-process teammate's is the same (seen on 2.1.357). Without the plugin Claude Code
shows you such a prompt in the main session, naming the subagent; Claude Code hides it while a hook runs on it, so this
hook could only hide it longer. Allow by rule what your subagents need, or work in Manual mode to be asked. The No also
beats an approval hook of your own that takes longer, one that asks your phone or another model: the first decision wins
(seen on 2.1.357 in a `claude -p` run: a No at once beat an Allow 3 s later).

**In auto mode use this or Claude Code's own `permissions.denyInsteadOfPrompting`, not both.** That setting refuses at
once a call that would wait on a prompt. Claude Code asks this hook first, which then waits its 30 minutes with no
dialog on the screen: an instant refusal becomes a stall (seen on 2.1.357 with a shorter wait).

## What the session is told

- **A permission prompt**: it was answered No because nobody answered in 30 minutes; don't do the step another way
  either (it waits for the user); the user is probably away, so until they write again put off any other step expected
  to need their permission, as each such prompt would wait another 30 minutes; write this step and those into the
  progress file, if the session keeps one and can write it without a permission prompt (in a session that asks before
  its writes, that write would wait 30 minutes of its own), and in any case end the final message with them, each with
  its choices and a recommendation first; then go on with work that doesn't depend on them.
- **A question** (`AskUserQuestion`): its call was not answered in full within 30 minutes, so it was closed and every
  question in it counts as open (an answer picked in it is not passed on; if the call held several questions or a
  multi-select one, the session says in its final message that the user may have picked some); the user is probably
  away, so ask nothing more with the question tool until they write again; take the most likely reading where the
  result can be undone (and say which), leave the step where it can't be, never guess a question reserved for a person
  (a known limitation, dropped scope, a go-live, a push); write the open questions into the progress file if the
  session keeps one and can write it without a permission prompt, and in any case end the final message with them.
- **A background subagent's permission prompt**, at once: nobody could answer it (the subagent runs in the background,
  where a prompt is shown to nobody until the hook returns); don't do the step another way (it waits for whoever
  started the subagent); do everything that can be done without it, and end the report it hands back with the step:
  the exact call (the tool and its input) and why the task needs it, so whoever started it can make the call; any other
  call that needs permission is answered the same way and named there too.
- **A background subagent's question**, at once: nobody could answer it, so the call was closed and every question in it
  is open; ask nothing more with the question tool; what to do meanwhile in ask-hold's words (guess only where the
  result can be undone, never a question reserved for a person); end the report with the open questions, each with its
  choices and a recommendation first. Claude Code 2.1.337 offered a background subagent no question tool (1 of 1 run); a
  forked subagent keeps its caller's tools, the question tool included (not documented, not run; check it after an
  update).

A foreground subagent is told what a main session is told. It never approves anything and never interrupts the turn.

## How it behaves

**Which mode counts.** Claude Code names the permission mode in the hook's input, and the hook looks at it once, when
the call asks: it acts on `auto` and `bypassPermissions` alone. `default` (Manual's name there),
`acceptEdits`, `plan`, `dontAsk`, any other value and none end it at once with no answer, so a mode that a later version adds
leaves your prompts to you. For a subagent's call the input names the mode the subagent runs in (seen on 2.1.358):

- A subagent with no mode of its own (a fork aside) has the session's, and follows it when you switch: one started in
  auto mode asked in Manual after a Shift+Tab, and its dialog showed.
- A fork's call names `bubble` in a Manual session, and so does the call of a subagent that a fork starts (the hooks
  page does not list the value), so both are left to you. In an auto mode session both name `auto`, and are answered as
  any subagent's; in a `bypassPermissions` session a fork's call named that mode.
- A subagent whose file sets `permissionMode: auto` runs in auto mode in a Manual or `dontAsk` session too (both seen on
  2.1.358), so its call is answered as in auto mode: for one in the background, No at once though you sit there. Take
  that line out of its file, and a Manual session asks you.
- An in-process teammate has a mode of its own: one started in auto mode keeps it after you switch the lead to Manual,
  so its call is answered No at once (by Claude Code's agent-teams page, "Permissions"; not run). To be asked, view it
  and press Shift+Tab until it is in Manual, which it takes up with its next turn (the same page; not run).
- In an auto mode, accept edits or plan mode session Claude Code ignores the mode that a subagent's file sets (its
  sub-agents page), so such a subagent's call gets the session's answer.

A prompt keeps what it started with when you switch: one that opened in auto mode keeps its 30 minutes, and one that
opened in a manual mode keeps waiting, also after a switch to auto mode, as the hook has ended (not run). Plan mode
counts as manual even where auto mode's classifier reviews its commands, as the hook's input doesn't say so: a session
left alone in plan mode waits at its prompt, as without the plugin.

A main session's prompt, and a foreground subagent's but in the known limitation of the foreground bullet below, is on
screen and can be answered while the hook waits, and an answer given first wins: a No ends the hook; after a Yes it
waits on and its late No does nothing (probed on Claude Code 2.1.326). It is not on screen while it waits behind another
dialog (a known limitation), nor, since 2.1.339, while an unsent message stands in the box; its 30 minutes run meanwhile
(Claude Code's changelog for the second; not run). With no answer, its No closes the dialog and the turn goes on. In a
call of several questions, an answer picked before the No is not passed on either (seen in six runs, all lost); a single
single-select question's answer is given whole and wins.

**Why 30 minutes.** It ends the wait inside a one-hour prompt cache (a Claude subscription's main conversation has one
within the plan's included usage) and before Claude Code's own idle compaction (on a one-hour cache it came 54.7 to 55.6
minutes after the last turn; check it after an update), so the session goes on warm. And it lets most answers through:
measured on the author's machine in November 2026, about 90% of the answers to questions came within 30 minutes. A
shorter wait closes more: the share of answers that took longer than 5 minutes was 43.9%, than 10 minutes 27.5%, 20
minutes 14.9%, 30 minutes 9.9%, 60 minutes 4.0%. On an API key the main conversation's cache lasts 5 minutes unless
`promptCacheTtl` is `"1h"` (the kit's README, "Settings the kit relies on"); then a session resumes cold after the wait.

**Only an attended session.** Claude Code sets `CLAUDE_CODE_SESSION_ATTENDED` to 1 in the hook's environment for an
interactive session and to 0 for a `claude -p` run (seen on 2.1.326, and for this plugin's form on 2.1.335), also for
one that an interactive session starts; with any other value, or none, the hook returns at once with no answer. Nobody
sits at a `-p` run: where a program answers its prompts, this hook's No could come before that answer and win (not run),
and with no such program Claude Code denies the call at once anyway (probed). The variable is not documented: if an
update drops or renames it, the hook steps aside everywhere, silently, and prompts wait as they do without it (it never
gives a wrong No). Re-check it after a Claude Code update that touches hooks or sessions. The hook line names its script
through `CLAUDE_PLUGIN_ROOT` in the hook's environment; an update that stops setting it makes the hook fail, and prompts
wait as they do without it. A background session (`claude --bg`) got 0 too in the one run (2.1.358, nobody attached; not
documented), so the hook leaves its prompts and questions alone.

**A subagent's prompt or question** is answered by the shape its meta file names, set when the subagent was started.
The hook's input doesn't say (it carries `agent_id`, with the main session's `session_id` and `transcript_path`);
Claude Code writes it in the subagent's meta file
`<folder of transcript_path>/<session_id>/subagents/agent-<agent_id>.meta.json`, as `"requestShape": "background"` or
`"foreground"`, and the hook reads that one key (seen on 2.1.337; a subagent's own subagent has its file in the same
folder). What follows was probed on 2.1.337, where it doesn't say otherwise:

- **Background**: answered No at once. Claude Code holds a background subagent's dialog until the hooks return: while a
  hook runs on its prompt, the dialog is shown nowhere; once the hook returns it shows, and nothing ends it. A wait
  would only hide it, so the No comes at once (within 0.1 s in the checks, with no dialog), and the subagent names the
  call in its report.
- **Foreground**: the main session's 30 minutes and message. Its dialog is shown while the hook waits, and the No at the
  end closes it. A known limitation (the kit's `docs/limitations.md`): the file keeps the shape the subagent was started
  with, and in three cases Claude Code holds a foreground subagent's dialog until the hooks return, as for a background
  subagent's: one resumed by a message to it after it returned (probed with background tasks turned off, so that a
  subagent could run in the foreground: no dialog showed during the wait, while the call that sent the message waited
  for the resumed run), one started by a background subagent, and one moved to the background while it runs (these two
  not documented and not run; check them after an update). Its prompt is then hidden for the whole wait, then gets that
  No. Nothing in the file or the hook's input tells these cases apart.
- **No meta file, one that can't be read or isn't a JSON object, or no shape the hook knows**: left alone: the hook
  returns at once with no answer, and the dialog waits for the person. A file it can't read never brings a No. A
  workflow's agents keep their files in a subfolder, where the hook doesn't look (not documented; check it after an
  update).

The meta file is not documented: if an update moves it or renames the key, the hook leaves every subagent's prompt
alone; re-check after a Claude Code update that touches subagents ([docs/live-checks.md](../docs/live-checks.md)).

**Left alone:** plan approvals (`ExitPlanMode`: the request names the mode `plan` whatever mode the session started in,
seen on 2.1.358; a session in plan mode can do nothing else, so a No helps nobody). Entering plan mode asks no
permission (seen on 2.1.358) unless an `ask` rule names it, and then it gets the 30 minutes like any other call. Also
left alone are the prompts Claude Code keeps for the person alone, which no hook reaches: auto mode's fallback prompt when its classifier gave no verdict is one, and it is not the dialog after
3 blocks in a row, which the hook does reach (below). Which prompts no hook reaches is not documented; check it after an
update. Nor does the hook reach the sandbox's question about a site you haven't allowed, and no session waits on that
one: the command fails at once, the turn goes on, and Claude Code asks once the turn has ended (seen on 2.1.358).

Three more cases, probed on 2.1.326 in auto mode: an auto-mode classifier block never runs the hook (a refused call is
refused at once); after 3 blocks in a row auto mode asks with a dialog that has its own 2-minute countdown, which ends
long before this hook's wait (what that countdown answers when it ends was not checked); and when two calls in one
message both need an answer, both hooks start at once while the second dialog shows only after the first is answered
(a known limitation).

Claude Code's own `askUserQuestionTimeout` is not used: its countdown stands still while the terminal reports focus, and
a terminal multiplexer's client (zellij) gives the pane focus from the attach, so in zellij it never fires (probed
there; other terminals were not); and its longest choice is 10 minutes. ask-hold holds a question before it is shown,
but only in its hours and only once nobody has typed or answered for 20 minutes; a main session's or a foreground
subagent's question it doesn't hold is closed here 30 minutes after it was asked (a background subagent's at once).

## Install, turn off

A plugin folder (the kit's README, "Install, update, remove"). `hooks/hooks.json` holds the PermissionRequest hook, with
no matcher (a matcher that names `ExitPlanMode` makes `/plan` enter plan mode instead of opening its sidebar: Claude
Code's hooks page) and a timeout of 1900 s: the wait plus 100 s, as a hook that Claude Code ends before it answers leaves
the prompt open. Turn it off in `/plugin`, or with `claude plugin disable
permission-timeout@skills-dir`; a session that was running then keeps the hook until `/reload-plugins` in it, or a
restart (the reload probed on 2.1.336 with `claude plugin disable` from a shell; a restart not probed). No options.
`PERMISSION_TIMEOUT_WAIT_S` in claude's environment replaces the wait, for tests and live checks: whole seconds, from 0
(No at once) to under 1900 (a longer wait is ended by Claude Code at the hook's 1900 s timeout, and the prompt stays
open with no notice).

## Known limitations

In the kit's `docs/limitations.md`: a background subagent or teammate that is itself in auto mode while the session is
in Manual (for a subagent, in `dontAsk` too) is answered No at once; and, in the modes the hook acts in, a subagent's prompt or question still waits with no timeout
when its meta file can't tell how it runs; a subagent started in the foreground that Claude Code runs in the background
anyway (resumed by a message, say) has its prompt hidden for the 30 minutes, then answered No; a prompt or question
queued behind another gets its No 30 minutes after its call; a question being answered when its 30 minutes end closes
under the person.

## Tests

`tests/test_permission_timeout.py`: every outcome with the wait replaced (main and subagent, attended or not, prompt or
question, an input it can't read), every permission mode for each kind of call, a subagent's meta file in each shape
(background, foreground, missing, unreadable, malformed, a shape it doesn't know, at another path), the texts against
ask-hold's, the command line, and the plugin's hook entry.

# Known limitations and deferrals

Each tool's known limitations, and planned work that is deferred. Reviewers read this first and don't raise these again
without new evidence.

Each entry: kind (known limitation or deferred), what the operator sees, why, and revisit when. A known limitation is
approved by the maintainer; its last line gives the date, or the dates when it was widened later.

secret-scrub's are in [secret-scrub/limitations.md](../secret-scrub/limitations.md), beside the tool.

## compact-hold

### compact-hold: one huge step can fail a request while compaction waits
- Kind: known limitation.
- What the operator sees: a request fails once with `Prompt is too long`; the next prompt compacts and the session
  carries on (tested live, 1.02M tokens down to 161K).
- Why: it takes one step of more than 150K tokens from below the 850K ceiling, while the session is held. The hook
  can't see the size of pending tool results. The largest step seen was 125K tokens.
- Revisit when: a real step comes near 150K, or the hook's input gains the pending context size.
- Approved: 2026-11-04.

### compact-hold: a held session can stick on an error wording it doesn't know
- Kind: known limitation.
- What the operator sees: a held session keeps failing with a too-large error until `/compact` or `compact-hold off`.
  Sessions that aren't held recover on their own.
- Why: the hook releases a hold only on `Prompt is too long`, as worded in Claude Code 2.1.318
  (`RESCUED_BY_COMPACTION`). An image or a request that is too large stays held on purpose: each prints its own way out,
  often one that keeps the context. Releasing on every `invalid_request` error would lose holds to unrelated errors such
  as sign-in or plan problems.
- Revisit when: Claude Code rewords this error, or marks it with a field that says compaction fixes it.
- Approved: 2026-11-04, 2026-11-05.

### compact-hold: "Restore conversation" past 850K doesn't keep the hold
- Kind: known limitation.
- What the operator sees: in a held session at 850K tokens or more, or right after `Prompt is too long`, they pick
  "Restore conversation" in the rewind menu and are back at a smaller context. The next prompt compacts the session
  anyway, and the hold ends. "Summarize from here" keeps it.
- Why: the hook takes the newest turn in the transcript, and that is the one left behind. Only the new prompt's line shows
  the restore, by the line that it follows, and it is often written only after the hook has started (seen on 2.1.358): the
  hook would have to wait for it and follow the conversation line by line, two parts more for a rare case.
- Revisit when: somebody loses a held session's context this way, or the hook's input names the context's size.
- Approved: 2026-12-31.

### compact-hold: a held session's subagents compact at their own limit
- Kind: known limitation.
- What the operator sees: in a held session the context of a subagent or a teammate is still compacted at the soft limit,
  as in a session that isn't held: the hold keeps the main conversation's context alone.
- Why: an agent's compaction frees that agent's context, not the one the hold keeps. Held, a subagent on a model with a
  smaller window was refused its compaction until its request would fail as too long, and one at 850K tokens ended the
  hold.
- Revisit when: a held session is seen to lose something it needed to a subagent's compaction.
- Approved: 2026-12-25.

## side-look

### side-look: a session's file near the mod API's 4 MiB limit stops that session's looks
- Kind: known limitation.
- What the operator sees: when one session's file, `<config dir>/side-look/<session id>.jsonl`, comes within 64 KiB of 4
  MiB (4,128,768 bytes: about 10,000 look lines; a `none` line is about 400 bytes with a 98-character cwd, longer with a
  longer one), that session's looks stop: no request, and one errors.log line (`where` `look`, saying the file is near
  the limit and that looks stop in this session). Answers, `delivered` and `dropped` lines of notes already placed are
  still written: the margin leaves room for about 150 more lines (an answer line is about 440 bytes). The file never
  passes 4 MiB: a write that would take it past is refused. That refusal, and any other failed write (a full disk, a
  folder made unwritable), has the same consequences: the answer tool refuses with `Refused (io)`; a note waiting then
  is not given with a tool batch, whose `delivered` line is written first and can't be (one errors.log line), but waits:
  it goes with the same turn's next tool batch whose line can be written (a write that failed once), and otherwise as a
  prompt at the turn's end (with a draft in the box, or after an Esc, in the next turn); a prompt that entered without
  its line (the line comes after the prompt entered, and can't be written either) leaves the agent a note whose answer
  is refused as `unknown-id`, as it has no `delivered` line. Pinned by side-look's tests, with a mocked file and clock:
  the stop near the limit, `Refused (io)`, the batch whose line can't be written getting nothing and the next batch
  delivering the note with its line and taking its answer, and the prompt whose line can't be written. Not tested: that
  the mod API itself refuses a write past 4 MiB, as its types say, and leaves the file as it was.
  Nothing already in the file is lost, other sessions are unaffected, and a `/clear` or a new session starts a file of
  its own.
- Why: the mod API's `$.fs` has no append, so every line is a read of the whole file and a write back (one writer per
  file), and a read's answer or a write's text over 4 MiB is refused. Without the stop, looks would go on until a write
  fails, each then spending a request and recording nothing; the stop is one check (`isNearLimit`), and its margin keeps
  room for the lines of notes already placed. A batch's line comes before the note goes, as a note given with a batch
  and no line would be one its tool refuses for good. A prompt's line comes after the prompt entered because only an
  entered prompt is a delivery: a line written first would record a dropped prompt as delivered. No rotation: a file
  gets there only after thousands of looks, one per 150 requests, so after several hundred thousand requests in one
  session that is never cleared.
- Revisit when: any side-look file passes 1 MiB (`ls -l ~/.claude/side-look/`). That is a quarter of the limit, and
  leaves time enough to add rotation.
- Approved: 2026-11-17, 2026-12-05.

## push-guard

### push-guard: a force push run by a script, an alias, through a variable, or by config alone runs unasked
- Kind: known limitation.
- What the operator sees: a force, delete or mirror push, or one that skips the pre-push hook, runs without a question
  when the command's own words don't hold it in a spelling that push-guard knows:
  - it is in text that another shell runs: only `sh -c` and `bash -c` are read, so not `ssh host '...'`, `eval`, a
    here-document or a pipe into a shell, `zsh -c`, `su -c`, `env -S`, `watch`, `git submodule foreach` and the like;
  - something else runs it: a script or another program (`./deploy.sh`, `make push`, `python3 -c ...`), a git alias, the
    operator's own shell alias or function that holds the push (`gpf`), or no Bash or Monitor call at all (a `!` line in
    a skill or a custom command, an MCP server's shell tool);
  - a ref is changed without a git push: `git send-pack --force`, `gh api`, a forge's REST call;
  - a variable holds it: an option or a refspec (`F=-f; git push $F`, `git push "$@"`, `git push origin $X:main` with X
    empty) or a whole command (`$C`, `eval "$C"`, `bash -c "$CMD"`);
  - git's config makes it one: the repo's, the global or the system one, the environment's (`GIT_CONFIG_*`, an exported
    `GIT_DIR`) or an included file's, with `remote.<name>.mirror`, a `push` refspec with `+`, or `core.hooksPath`; or a hook
    manager's own switch skips the hook (`HUSKY=0 git push`, `LEFTHOOK=0 git push`);
  - it is spelled in an odd way: an option cut short (`--forc`, `--no-verif`); a word that bash still has to make
    (`$X--force`, `$(echo +main)`, `{+main,dev}`, `[+]main`, `$'\x2bmain'`, `p""ush`, `git [p]ush`, `git $X --force`), a
    line break in `bash -c $'...'` beside the word that asks among them; something other than a `-x` option between `-c`
    and its text (`bash -c -o pipefail '...'`, `-c +e`); a remote's mirror or push refspec given with `-c`;
    `--config-env=...`; a refspec that `xargs` puts in.
- Why: push-guard is there for accidents, and looks up the words agents write. What a script, an alias or a variable holds
  is not known without running it; asking on every push with a variable in it would ask on plain pushes in loops, which
  agents do write. Reading the repo's config, and which folder a push runs in, kept turning up new cases, for a setting
  that none of the author's repositories had (2026-11-17). And readers for much of the text another shell runs and for
  many odd spellings were once part of it: none of them ever asked about a real command, while they were three quarters
  of the program and each brought cases of its own. The hook's line starts push-guard only for a call that holds the
  letters `push`: a start for every other one cost 57 ms and held up calls for 11 to 19 s on a stalled machine.
- Revisit when: a force, delete or mirror push, or one that skips the pre-push hook, slips through in one of these forms;
  asking on every push with a variable is wanted; or a repo gets a mirror or push-refspec setting.
- Approved: 2026-11-16, 2026-11-17, 2026-12-07, 2026-12-27.

### push-guard: while its hook line can't run, every call goes unasked
- Kind: known limitation.
- What the operator sees: while `bin/push-guard` can't run as a process (the file missing or not executable, python3
  gone, a crash, a signal), the hook's own `sh -c` line asks on any call whose input text holds `push`: a folder or path
  that holds it asks on every call meanwhile. When the line can't run, or push-guard exits 0 with no answer, nothing asks
  and every call goes through: Claude Code ends the hook at its 10 s
  timeout (a stalled machine), the machine has no `sh`, or `bin/push-guard` was emptied by hand. push-guard's README,
  "The hook's command line", lists them.
- Why: a hook that fails or is ended at its timeout lets the call through, and the line can't catch its own failure; Claude
  Code's `"onFailure": "block"` would refuse every Bash call in every session until the hook is repaired, safe ones too
  (during a stall over 10 s, every call). Each case needs push-guard broken, the machine stalled, or no `sh`, at the moment
  such a push is run.
- Revisit when: push-guard is found not running (its fallback's reason, "push-guard did not run", shows in a prompt),
  or a force, delete or mirror push, or one that skips the pre-push hook, is seen going through this way.
- Approved: 2026-11-17, 2026-12-05, 2026-12-07.

## ask-hold

### ask-hold: a question already on screen stays open all night
- Kind: known limitation.
- What the operator sees: a question asked before the hold begins (before the hours, or in the 20 minutes after the last
  prompt or answer) is shown as usual and stays open. In auto mode and `bypassPermissions`, in an interactive main
  session started in a terminal (probed on 2.1.333; the Claude app's sessions were not probed; a `claude --bg` session
  is not one), permission-timeout closes it 30 minutes after it was asked; in any other mode it leaves the question
  open. A headless agent's question (a `claude -p` run whose questions its program shows elsewhere, such as on a web
  page) stays open until it is answered or the agent's process ends, and that agent waits on it instead of working; so
  does a subagent's question when permission-timeout can't tell how the subagent runs (its entry below). Such a question
  can stay open for hours.
- Why: ask-hold is a PreToolUse hook, which runs before a question is shown and can't take one back. permission-timeout
  does not close a `claude -p` run's question: its No would win the race with the program's own answer and void it (not
  documented, not probed). A shorter idle time shrinks the gap but hides more questions from someone who is reading.
- Revisit when: a morning shows a session that sat all night on such a question.
- Approved: 2026-11-13, 2026-11-28, 2026-12-27.

### ask-hold: a prompt that waits for its session, a built-in command from the phone and a channel's message don't count
- Kind: known limitation.
- What the operator sees: inside the hours a question can be held though you have just written, in four cases. A prompt
  sent to a session that is busy, from the phone, the app or the terminal, counts only once the session takes it, and a
  Yes to a permission prompt only once its call has ended. A built-in command (`/context`, `/cost`) sent from the phone or
  the app doesn't count, nor does a message through a channel plugin (Telegram, Discord, iMessage). In a session with
  `CLAUDE_CODE_SKIP_PROMPT_HISTORY=1` nothing counts (Claude Code's docs; not run). The held questions stand at the end
  of the agent's message, and the agent may ask again when your message reaches it.
- Why: before the session takes a prompt, Claude Code's line for it doesn't say who sent it, and agents' messages and
  notices look the same: counting every such line would let nearly every question through at night. A built-in command
  and a channel's message carry no mark of a person, or another one, and a session with that variable writes neither the
  prompt history nor a transcript. On the author's machine 13% of the prompts sent to a busy session waited over a minute
  and 2% over five; 1.4% of the questions came while one waited, and none of them would have been held by it.
- Revisit when: a question was held that way, or Claude Code marks who sent a waiting line.
- Approved: 2026-12-22, 2026-12-25.

### ask-hold: what you answer or write inside a subagent doesn't count
- Kind: known limitation.
- What the operator sees: inside the hours a question can be held though you have just answered or written inside a
  subagent: a Yes, a No or an Esc in its permission prompt, an answer to its question, a message sent to it from the
  Claude app or a phone.
- Why: ask-hold reads the sessions' own transcripts, not their subagents'. Those are nearly all of what is written, and
  reading them took the hook up to its 10 s timeout on a loaded machine, past which a question that should be held is
  shown. Of the Yes and the answered questions seen there on the author's machine, about 6 in 7 had another sign of the
  person within the 3 minutes before, the rest one within a minute after, and none ever decided a question.
- Revisit when: a question is held that way, or Claude Code writes what you answer a subagent into its session's own
  transcript.
- Approved: 2026-12-25.

## permission-timeout

The hook acts only in auto mode and `bypassPermissions`: in every other mode, Manual, accept edits and plan
mode among them, a prompt or question waits for the person as without it, but for the first entry below. The others are
about the modes it acts in, in practice auto mode.

### permission-timeout: a subagent whose own file sets auto mode is answered No at once in a Manual or `dontAsk` session
- Kind: known limitation.
- What the operator sees: in a session in Manual mode or `dontAsk`, the permission prompt or question of a background
  subagent whose file sets `permissionMode: auto` is refused at once without being shown (a prompt, seen on 2.1.358 in
  both); one run in the foreground shows its dialog and is answered No after 30 minutes (in `dontAsk` not run). An
  in-process teammate that was started in auto mode and kept it after the lead went to Manual should be the same (by
  Claude Code's agent-teams page; not run). In a session in accept edits or plan mode Claude Code ignores the mode the
  file sets (its sub-agents page), so this does not happen there.
- Why: the hook's input names the subagent's mode alone, not the session's. To find out, the hook would have to read
  more of Claude Code's files, which are not documented.
- Way out: take `permissionMode: auto` out of the subagent's file. For such a teammate: view it and press Shift+Tab
  until it is in Manual, which it takes up with its next turn (the agent-teams page; not run).
- Revisit when: the hook's input names the session's mode.
- Approved: 2026-12-28.

### permission-timeout: a subagent's permission prompt or question still waits with no timeout
- Kind: known limitation.
- What the operator sees: a subagent's permission prompt or question whose meta file can't tell how the subagent runs
  waits for the person as without the hook; a foreground subagent's wait also holds its parent's turn. That is a
  subagent whose file is missing where the hook looks (`<folder of transcript_path>/<session_id>/subagents/
  agent-<agent_id>.meta.json`; a workflow's agents keep theirs in a subfolder there: not documented, check it after an
  update), can't be read, is no JSON object, or names no `requestShape` of `background` or `foreground`; or one whose
  hook input lacks a part of that path. In an attended auto mode session every other subagent's is answered: a
  background subagent's No at once, so the person is never asked about it, a foreground subagent's after 30 minutes
  while its dialog shows, as an interactive main session's. A subagent started in the foreground that Claude Code runs
  in the background anyway is the next entry's.
- Why: with no shape to go on, a wait could hide a background subagent's prompt for 30 minutes and then refuse it
  (while a PermissionRequest hook runs on it, its dialog is shown nowhere: probed on 2.1.337), and a No at once could
  refuse a foreground subagent's prompt that someone was there to answer. Returning at once leaves the dialog to the
  person, as without the hook. The file and its key are not documented (seen on 2.1.337; check them after an update).
- Revisit when: Claude Code documents how a subagent runs, or puts it in the hook's input; or a subagent's prompt is
  seen waiting this way.
- Approved: 2026-11-16, 2026-12-02, 2026-12-07.

### permission-timeout: a subagent started in the foreground but run in the background anyway is answered No unseen
- Kind: known limitation.
- What the operator sees: the permission prompt or question of a subagent started in the foreground that Claude Code
  runs in the background anyway is shown to nobody for the 30 minutes and then answered No with the main session's
  text, where without the hook its dialog shows at once and waits for the person. That is one resumed by a message to it
  after it returned (probed on 2.1.337: no dialog for the whole wait, the caller's message call waiting meanwhile), and
  one started by a background subagent or moved to the background while it runs (these two not documented and not run;
  check them after an update).
- Why: the meta file keeps the shape the subagent was started with, Claude Code holds such a prompt's dialog until the
  hooks return, and nothing in the file or the hook's input tells these cases apart. It is very rare, and it ends in a No,
  never a Yes. Leaving every foreground subagent's prompt alone would take the 30 minutes from all of them; following a
  subagent's parents up the meta files would close only the case of one started by a background subagent.
- Revisit when: a prompt hidden this way is seen, or Claude Code marks a resumed or moved subagent (in its meta file or
  the hook's input).
- Approved: 2026-12-07.

### permission-timeout: a prompt or question queued behind another gets its No 30 minutes after its call
- Kind: known limitation.
- What the operator sees: when one turn makes two calls that both need permission, the second dialog shows only after
  the first is answered, but its 30 minutes started at the call: answered at minute 25 on the first, the second is
  answered No about 5 minutes after it shows. The same holds for a question queued behind a prompt (the same cause; not
  probed); a call queued behind a question no longer runs once the question is answered (Claude Code's changelog,
  2.1.345). And since 2.1.339 a prompt or a question waits while an unsent message stands in the box: its 30 minutes run
  meanwhile (the changelog and this hook's code; not run).
- Why: both hooks start when the calls are made (probed: 0.2 s apart for two prompts), and the hook can't see when its
  dialog shows; tracking the session's other open prompts through the transcript would be more parts and a guess. It
  fails to No (never approves), the person has just been at the keyboard, and the session writes the step down.
- Revisit when: an approval or an answer is lost this way.
- Approved: 2026-11-16, 2026-12-25.

### permission-timeout: a question the user is answering when its 30 minutes end closes under them
- Kind: known limitation.
- What the operator sees: a question the person is reading or answering when its 30 minutes end is closed by the hook's
  No, under them (the screen says `Denied by PermissionRequest hook`: seen on 2.1.326, and again on 2.1.333). In a call
  of several questions, the picks they had already made are lost: the model gets only the hook's message (seen in 6 of
  6 runs, 5 Haiku and 1 Opus). The session is told to say so in its last message (the Opus run did; one Haiku run did
  not), and the person answers again.
- Why: the hook can't see keys or the dialog's state, and Claude Code's own timer, which counts from the last key, never
  fires on a focused zellij pane (probed there; other terminals were not). A question that closes under a reader is rare:
  0.3% of the answers measured came in the 30 seconds after 30:00 (an answer that came later, after the person had been
  reading at 30:00, is not in that). Calls of several questions take longer: 10.6% of the answered ones took more than
  30 minutes, and a pick made in such a call before then is lost. The other option, a wait of 45 minutes for calls of two
  or more questions, would close 6.5% of those calls against 10.6% (a question can still close under a reader), still
  inside the one-hour prompt cache a Claude subscription has within its plan's included usage; it changes how long an
  unattended dialog waits.
- Revisit when: an answer is lost this way, or Claude Code's own timer stops pausing on focus.
- Approved: 2026-11-16.

## statusline

### statusline: turning it off in `/plugin` leaves the line on
- Kind: known limitation.
- What the operator sees: `/plugin` shows statusline off, `agents` leaves the Bash tool's PATH, and the status line still
  shows. The line is run by the `statusLine` settings key, which names the script by its path; removing the key turns the
  line off (running sessions drop it within about a second, seen on 2.1.339).
- Why: Claude Code drops a plugin's own `statusLine` setting (probed on 2.1.339), so each machine sets the key once and the
  key is the line's switch. Making `/plugin` turn it off would mean the line reading `enabledPlugins` from every settings
  layer at each run, for a switch the key already is.
- Revisit when: Claude Code lets a plugin supply `statusLine`.
- Approved: 2026-12-08.

### statusline: agents tells a running subagent by a 15-minute silence
- Kind: known limitation.
- What the operator sees: a subagent that writes nothing for 15 minutes (one long tool call) drops out of the line's ⧉
  part, and `agents` lists it as stale, until it writes again. A subagent that stopped without a finished mark (its session
  was killed, or it ran under a Claude Code before 2.1.309, which did not always write the mark) is not shown done: running
  for up to 15 minutes after its last line, then stale.
- Why: Claude Code's files say that a subagent finished (its meta file's mark) but not that one is still working, so `agents`
  takes a transcript changed in the last 15 minutes as running. On the author's machine 0.010% of the gaps between a
  subagent's lines were over 15 minutes (2026-12-08). Counting a last unanswered tool call as running would show a
  killed subagent as running for good, or need a limit of its own.
- Revisit when: a running subagent is seen missing from the line, or a finished one shown running, or Claude Code records
  a subagent's state in its files.
- Approved: 2026-12-08, 2026-12-25.

## idle-compact

An idle compaction that an entry of this section says the mod makes is one of a session at or above the idle threshold
(200K by default). Under a threshold raised above 200K, a session from 200K up to the threshold (the band) is kept warm
instead, and an ask is taken from 200K up: see "a stretch in the band under a raised threshold goes cold uncompacted",
below.

### idle-compact: a session waiting on a question is kept warm for about 13 hours, then goes cold
- Kind: known limitation.
- What the operator sees: a session left on a prompt that no hook closes isn't compacted. The keep-alive re-sends its
  last request every 56–57 minutes, up to 13 times, which keeps the cache warm for about 13 hours after the last
  message. A message sent later than that re-sends the whole context uncached, as before. On the author's machine
  (2026-11-13, before questions had a timeout), 87% of the question pauses of 200K+ came back within 12 hours and 98%
  within 16. In auto mode and `bypassPermissions` the kit's permission-timeout closes an interactive main
  session's permission prompt or question after 30 minutes, so this entry is about what that hook leaves alone: every
  prompt and question in any other mode, a subagent's that it leaves alone (its entries above), a plan approval, a
  prompt no hook reaches.
- Why: a question waiting for an answer is a turn in flight. `$.session.compact()` throws while a turn runs, Claude
  Code's own idle compaction refuses it as `busy` and never retries, and the other routes probed (typing `/compact`, the
  peer socket) either answer the question or can't run a command. Each re-send costs about a twentieth of the context at
  the input price on Opus and Sonnet 5.5 and 5.6, and they stop at 13: in a replay of the author's idle stretches that
  priced a re-send at twice that, the re-sends past 13 cost more than the rare later returns saved (idle-compact's
  README, "The keep-alive").
- Revisit when: Claude Code can compact while a turn is parked on user input, or keeps the cache warm while it waits
  (asked upstream on anthropics/claude-code#103244 and #95728, both closed as not planned, 2026-12-13 and 12-07), or
  pauses get longer, or Claude Code begins to clear old tool results when a person returns after a long idle: that would
  change the prefix the re-sends kept warm, so a return would read little from the cache.
- Approved: 2026-11-12, 2026-11-13, 2026-12-27.

### idle-compact: a stretch in the band under a raised threshold goes cold uncompacted
- Kind: known limitation.
- What the operator sees: under a threshold raised above 200K, a stretch in the band (idle-compact's README, "The
  threshold and the off switches") is kept warm, not compacted, so when a usage limit is reached meanwhile, the session
  meets it uncompacted: the next re-send is refused (`keep-alive-stopped` `error`), and the first turn after the reset
  re-sends the whole context cold, where at the default a stretch compacted at 56 minutes would read its summary. A band
  stretch that outlasts the keep-alive's 13 re-sends (about 13 hours after the last message), or an own-work wait there
  that reaches the same cap, goes cold and is never compacted: the log's `keep-alive-stopped` line with reason `cap` is
  its trace, and the next message re-sends the whole context cold, with no summary to shorten it. One case comes earlier.
  Where an Esc ended a band stretch's turn before the stretch's decision, the keep-alive ends at its first re-send,
  which has nothing to fork (`kept-alive` `nothing-to-fork`, then `keep-alive-stopped` `error`; not seen live), and the
  stretch goes cold uncompacted, where at the default it would be compacted.
- Why: the cap bounds what a forgotten session costs: in the replay that set it, the re-sends past 13 cost more than the
  rare later returns saved (the entry above), so the band keeps the same cap; an own-work wait that reaches it is
  decided like any other stretch, so it goes cold uncompacted too. An Esc before the decision is rare (someone who
  pressed Esc was there: the entry on an Esc after the decision, below).
- Revisit when: such a stretch is seen often (the `keep-alive-stopped` lines with reason `cap` after `under-threshold`
  in the logs of a session with a raised threshold, or `nothing-to-fork`, `cold` or `uncached` stops after
  `under-threshold`), or a session with a raised threshold is found cold and large after a long pause.
- Approved: 2026-12-20.

### idle-compact: a compaction during an API overload can make a returning person wait
- Kind: known limitation.
- What the operator sees: they come back while idle-compact is compacting during an API overload; "Compacting
  conversation…" runs for minutes, and a message they send waits behind it. Esc cancels it.
- Why: `$.session.compact` runs with Claude Code's normal API retries and takes only summary instructions, so the mod
  can't ask for one attempt.
- Revisit when: Claude Code adds an attempts (or timeout) option to `$.session.compact`.
- Approved: 2026-11-12.

### idle-compact: a session resumed elsewhere by a window without the mod can have its older copy compacted
- Kind: known limitation.
- What the operator sees: a session sits idle in window 1, is resumed in window 2, used there and closed again, all
  within 56 minutes of window 1's last request. Window 1 then compacts its older copy, and the next resume starts from
  that summary: what was done in window 2 stands in the transcript file, but not in the context. It happens where window
  2 writes down no request. It does not load the mod: it was started with `--safe-mode` or `--bare`, with
  `--setting-sources` without `user`, with hooks turned off (`disableAllHooks`) or with the mod turned off. Or it was
  started with neither `CLAUDE_CONFIG_DIR` nor `HOME` set, has a version of the mod that notes no requests, or runs
  under another config folder whose `projects` is the same folder. Or no turn ran in it: only a `/compact`, say, or a
  `!` command with `respondToBashCommands` off. The same comes of two requests that overlap: window 1 sends one of its
  own (a background task hands back) while window 2's last reply is still arriving, and window 2 sends nothing after it.
- Why: a process writes down the requests it sends: one without the mod writes nothing, and a window that has sent none
  has nothing to write. What it writes is when a request went out, not when its reply ended.
- Revisit when: it happens once.
- Approved: 2026-11-13.

### idle-compact: a `-p --resume` run that saves nothing counts as the session's newest request
- Kind: known limitation.
- What the operator sees: a window sits idle on a session, and within 56 minutes of its last request a script asks that
  session something with `claude -p --resume ID --no-session-persistence`. The window is then neither compacted nor kept
  warm (`skipped` `older-copy`), so its next message after the hour re-sends the whole context uncached. No turn is
  lost.
- Why: the run sends its request as any other, and the mod does not tell it from one that is saved: one more thing to
  read, for a rare case that costs money only.
- Revisit when: the logs show `older-copy` for a session that only such a script had touched.
- Approved: 2026-12-28.

### idle-compact: a session kept warm that is never resumed pays every re-send
- Kind: known limitation.
- What the operator sees: a session the keep-alive took on (a question, a draft, a hold, a refusal) that nobody comes
  back to, while its process keeps running, gets all 13 re-sends: in cache reads at most about two thirds of its context
  at the input price on Opus and Sonnet 5.5 and 5.6, about a third of one cold re-send; after a bare tool call each one
  also pays the newest part in full (the next entry). Closing the session stops it. On the author's
  machine (2026-11-13) all question pauses of 200K+ came back, as did 98% of the pauses with a turn in flight and 87% of
  all.
- Why: the mod can't tell a pause that ends tomorrow from one that never ends, and the cap bounds the cost.
- Revisit when: the logs show many `keep-alive-stopped` lines with reason `cap` and no return after them.
- Approved: 2026-11-13.

### idle-compact: a re-send after a bare tool call misses the newest part of the context
- Kind: known limitation.
- What the operator sees: when the last reply before the pause was only a tool call (a question or permission prompt
  with no sentence before it), each keep-alive re-send reads the context from the cache except the last request's own
  new part, its tool results. That part is billed at the full input price on every re-send and written again on return.
  It happens in any permission mode. With a sentence before the tool call, a re-send reads everything. The median was
  0.5% of the context or less for question pauses (the author's machine, 2026-11-13; an upper bound, since it counted
  every stretch as missing that part), and with it counted the replay that set the cap still found 13 best. A last part
  over half the context ends the keep-alive after one re-send (`uncached`); at 200K+ that needs a last part of 100K or
  more.
- Why: `$.model.fork` drops the trailing tool call, so its prompt joins the tool-result message, and `skipCacheWrite`
  then puts the cache marker before those tool results (seen in the request shape, live, 2026-11-13). The mod API can
  change neither.
- Revisit when: the share grows (the log's `usage` shows it), or Claude Code changes how a fork places its cache marker.
- Approved: 2026-11-13.

### idle-compact: every re-send fires the person's SubagentStop hooks
- Kind: known limitation.
- What the operator sees: each keep-alive re-send fires the person's `SubagentStop` hooks once (about every 57 minutes
  while it keeps a session warm), with an `agent_id` of its own, an empty `agent_type` and `last_assistant_message` ".".
  A re-send that fails fires `StopFailure`. A compaction fires a `SubagentStop` too (seen live on 2026-11-17, between
  its PreCompact and PostCompact: an `agent_id` of its own and an empty `agent_type`), so the hooks run once more for
  each compaction. If the model in a re-send tries a tool, the tool is denied, except one that another mod serves
  itself, but the person's `PreToolUse` hooks run on that call first. `SubagentStart`, `Stop`, `PostToolUse` and
  `Notification` don't fire (stub hooks, live on 2.1.325), so a hook on those that notifies the person stays quiet. A
  hook that ignores an agent id it has no record of changes nothing; the cost is one short process per re-send. The
  fixed "output only a single period" prompt has made no re-send try a tool: 31 live re-sends on Haiku 5.5 and Opus 5.5,
  and 11 in a probe. A tool attempt would also cost a second request.
- Why: `$.model.fork` runs as an agent with its own id, whose query ends in the stop-hook stage, and it denies tools in
  its permission check, which runs after the `PreToolUse` hooks. The mod API has no option to skip hooks.
- Revisit when: a hook on these events starts doing work per call (a notification, say), or a `kept-alive` line's
  `usage` shows two requests (a cache read of about twice the context).
- Approved: 2026-11-13.

### idle-compact: an Esc on the open question after the decision ends the keep-alive
- Kind: known limitation.
- What the operator sees: a question that stays open past the stretch's decision (56 minutes or more into the pause) is
  dismissed with Esc. In auto mode and `bypassPermissions` the kit's permission-timeout closes an
  interactive main session's question at 30 minutes, so this is about what that hook leaves alone: every question in any
  other mode, a subagent's that it leaves alone (its entries above), a plan approval. The Esc sends no model request
  but ends the turn, so the next re-send has nothing to fork: the log shows `kept-alive` with `nothing-to-fork`, then
  `keep-alive-stopped` `error`. The stretch isn't compacted either, so its cache goes cold within the hour, and the next
  message re-sends the context. An Esc before the decision leaves an idle session, which the decision compacts at or
  above the threshold (not checked live).
- Why: compacting then would be a second try in the stretch, which one decision per idle stretch leaves out. Someone who
  pressed Esc was there, so walking away right after is rare.
- Revisit when: the logs show `nothing-to-fork` stops often.
- Approved: 2026-11-13, 2026-12-27.

### idle-compact: a re-send that fails after Claude Code's own retries ends the keep-alive
- Kind: known limitation.
- What the operator sees: during an API outage, a keep-alive re-send that still fails after Claude Code's own retries
  (up to 10 by default, with backoff) ends the keep-alive. The log shows `keep-alive-stopped` `error` with the status
  (`api-error 529 server_error`, say), and the session goes cold as it would without the keep-alive.
- Why: a re-send runs Claude Code's normal API retries (seen with a server answering 529: 4 attempts with
  `CLAUDE_CODE_MAX_RETRIES=3`), so one more try inside the 3-minute window adds little.
- Revisit when: the logs show this stop from an outage (a stop at a usage limit is not one).
- Approved: 2026-11-13.

### idle-compact: a /clear during an agent's own compaction lets its wake-up reach the new session
- Kind: known limitation.
- What the operator sees: an agent asked to compact itself (`compact_when_done`), and while that compaction runs they
  type `/clear` (or resume or fork). The wake-up lands in the fresh session, and the agent there reads the progress file
  and goes on with the next step, although they cleared. Esc stops it. The compaction took 14 to 31 seconds in the
  runs, at 128K to 269K of context; a larger session takes longer. Seen live twice on the author's machine
  (2026-11-14). A `/clear` typed just as the asking turn ends is normally stopped by the mod's session check and nothing
  reaches the new session (seen in the same runs; that ask is dropped: the entry "a /clear or /resume before an agent's
  own compaction has run drops its ask"). Inferred from the same mechanism and not run: the same can happen when an ask
  is still pending and they type `/clear` during their own `/compact`, or during one of Claude Code's automatic
  compactions.
  Seen live again with a `/resume` (2.1.333, 2026-12-01, four runs on the author's machine): Claude Code held the
  `/resume` typed during the compaction until it was over, and it began 4 to 8 ms after the wake-up's submit in all
  four, so the wake-up reached the conversation switched to. That conversation was an existing one, not a
  fresh session: its agent was told to read the asking agent's progress file and go on. And the asking agent was not
  woken when the pane went back to its conversation (a `/resume` back, two ticks: nothing), because the wake-up that
  went astray had settled its record; it waits for the person's next prompt, and its progress file should be current
  (nothing checks it).
  The same window is there for every other act the mod makes in the conversation that runs: a `/clear` or `/resume`
  that begins in the instant after the mod's check, during the act's own call, lets that one act reach the conversation
  switched to: the ask's own compaction or the idle compaction of it, a keep-alive re-send in it (cost only), or a dim
  line of the other conversation shown in it; and, after a compaction that slipped through, its dim line and wake-up if
  that compaction's SessionStart carries the ask's id (seen only with the tests' fake Claude Code; which id Claude Code
  sends then is not known). These are argued from the same window, not seen (a live probe on 2.1.333, 2026-12-01: 0 of
  16 acts came after a switch's end had already been raised, and 8 of 16 trials had an act in the 10 ms before one).
- Why: the wake-up is a prompt the mod queues right after the compaction, Claude Code runs the queued `/clear` and the
  wake-up within tens of milliseconds of each other (the wake-up first in all four `/resume` runs; the other order was
  not seen, and "either order" is inferred), the mod can't see Claude Code's queue, and a submitted prompt can't be
  withdrawn. The mod's session check stops a wake-up only when the clear has already run, or, for a /clear or an
  in-process /resume, when its `session.end` has come (checked at the wake-up's own gate, which asks and sends in one
  step, so also in Claude Code's lag after a /resume); a switch that begins after the gate's answer, in the call itself,
  is not stopped. Every other act goes through the same gate, so what is left for each is its own call: no call an act
  makes into Claude Code takes a conversation id, and a switch that is queued gives no event before it begins (the mod
  API's `session.load` comes, by its types, as the switch begins, not while it waits). The mod's tests land a switch in
  each act's own call and in each gate's read and assert that no act follows
  (`idle-compact/tests/register-switch.test.ts`).
- Revisit when: the mod API gains a way to read or cancel a queued prompt, or its acts take a conversation id, or an act
  other than the wake-up is seen reaching another conversation, or this is a bother in practice.
- Approved: 2026-11-14, 2026-12-02.

### idle-compact: a local slash command at the end of an agent's asking turn leaves it waiting
- Kind: known limitation.
- What the operator sees: an agent asked to compact itself (`compact_when_done`), and in the last seconds of that turn
  they type a local slash command that starts no model turn (seen with `/context`). The agent's compaction is put off
  and nothing picks it up: the agent waits. Their next prompt of any kind ends it: after that turn the session compacts
  and the agent goes on. Failing that, the next idle compaction settles the ask and wakes the agent (not run live). A
  `!` shell command does not cause this, because a model turn follows it. Seen in 2 of 3 tries with `/context` on the
  author's machine (2026-11-14).
- Why: the command holds the conversation when the mod's compaction call arrives, so the call is refused as busy and the
  ask is put back for the next turn end, and a local command ends without one. The put-back is what lets a prompt typed
  at the end of the asking turn run first and the compaction still happen after it, which is worth more. A retry from
  the mod's heartbeat would add a second path that acts on the ask.
- Revisit when: this is a bother in practice.
- Approved: 2026-11-14.

### idle-compact: a /clear or /resume before an agent's own compaction has run drops its ask
- Kind: known limitation.
- What the operator sees: an agent asked to compact itself (`compact_when_done`), and in that turn they type `/resume`
  or `/clear` in its pane (queued behind the turn, so it begins as the turn ends, before the compaction), or Claude Code
  refuses the compaction as busy because the switch has begun (live trials on 2.1.333, 2026-12-01: 12 of 12, 7 ended by
  the mod's check before the compaction, 5 busy refusals). Nothing is compacted, and the agent is not woken, also not
  when that conversation runs again (a `/resume` back, run live). The person's next prompt in that conversation wakes
  it, and its progress file should be current (the agent asks after bringing it up to date: the tool's text says so,
  nothing checks it). This accepts a case the ask is otherwise built to avoid: an agent left asleep because the
  compaction didn't happen. Only a switch drops the ask, never a failed read: one the mod knows of (Claude Code
  answering another conversation's id at the turn end's check, or at the check made when another compaction settles the
  ask, whether or not an event has named that id; or the mod's own events: Claude Code's end event for the conversation,
  or a SessionStart of another conversation), or one that makes Claude Code refuse the compaction as busy (its record is
  settled with no check, and the ask put back reaches at most the conversation switched to, which drops it). A read of
  the conversation that fails is no switch: at the turn end's check the ask goes on, and its compaction is called
  through the mod's check of the conversation, made at the call itself. When that check's own read fails, nothing is
  compacted, the record stays owed, the first tick that can read the id, in the ask's conversation, wakes the agent with
  the wake-up text, which claims no outcome ("This is the wake-up for the compaction you asked for ..."), the compaction
  is not tried again, and the log has at most one `conversation` error line per distinct message in each load of the mod
  (one the failing id read loses is not written later); the agent can ask again at its next milestone (run under Claude
  Code's test kit; no failed id read has been seen live). When that check's read instead answers an id no event of the
  mod's has named yet (Claude Code already names another conversation, and neither its end hook nor its SessionStart has
  run: a switch in the milliseconds between the turn end's check and the compaction's call, which the check can't tell
  from a failed read), the same follows, nothing compacted and the record owed, but the agent is woken with that text
  only when its own conversation runs again (a `/resume` back) and waits idle until then, its progress file current; a
  `/clear`'s SessionStart, when it comes, settles the record instead, and the agent is not woken, as in this entry's
  first case. No other conversation is woken (pinned by tests whose fake engine answers the new id first; which real
  switch changes Claude Code's id before its hooks run is not known; not seen live). Once the compaction has returned,
  this entry no longer applies: the wake-up stays owed across a `/resume` and is dropped by a `/clear` (and one typed
  during the compaction runs only after it: the entry above); that part is run under the test kit, and was reached live
  once, by a `/resume` run that did not settle it (2.1.333, 2026-12-01; one run, the timing inferred from the record);
  the `/clear` part, and a boot while the wake-up is owed, were not run live.
- Why: before the compaction has run, the mod has nothing to report, and owing the wake-up there would need a take of
  the ask at the switch's end event, a did-not-run record for a `/resume`, the switch's kind for the path in flight and
  a check in the busy branch: at least four parts, and two more facts about Claude Code to probe. The entry "a local
  slash command at the end of an agent's asking turn leaves it waiting" is its precedent: an agent left waiting for the
  person's next prompt, with its work on file.
- Revisit when: an agent is found asleep after a `/resume` or `/clear` in its pane in day-to-day use (the live trials
  made it on purpose), or the mod API gains an event while a switch is still queued (its `session.load` comes only as
  the switch begins); for the unnamed id, also when a switch is seen whose new id Claude Code answers before its hooks
  run.
- Approved: 2026-12-02, 2026-12-05.

### idle-compact: a task stopped from the tasks dialog keeps a session warm for one window more
- Kind: known limitation.
- What the operator sees: a background shell, workflow or monitor that the person stops from Claude Code's tasks
  dialog, with no main turn after it, still counts as the session's own work until the next fork: the decision at the
  first window (56 minutes after the request) waits and forks once more, and the decision at the next window (about 57
  minutes later) finds the work gone and compacts the session (the threshold or more: 200K by default) or lets it go
  cold. One extra fork, about an hour of warmth, that the person's "it is done" did not ask for. (That holds outside the
  band: in the band the session forks at every window anyway.) A subagent killed the same way costs nothing: subagents
  are counted from the live agent list. The same one window holds for a shell, workflow or monitor that ends during
  a main turn that itself ends with no Stop (an Esc, an API error): the last Stop's snapshot still lists it until the
  next fork's SubagentStop.
- Why: when a task is stopped there, no turn starts and no Stop hook fires (seen on 2.1.326), and the mod's task
  snapshot is written only by a Stop or a SubagentStop; the mod API has no live list of shells or monitors. The mod's
  own fork raises a SubagentStop that carries the registry as it is, which is what ends the wait one window late (seen
  live on the author's machine on 2026-11-17: the fork at 56.9 minutes, the compaction at 113.9). A fix would need a
  live task view the mod API lacks; the cost is one fork, which reads the context from the cache at about a twentieth of
  the input price on Opus and Sonnet 5.5 and 5.6, for a person who stopped a task and walked away. The mod's rule is
  that a session with something left to do is kept warm, and one that is done lets its cache expire; this case runs warm
  one window longer instead.
- Revisit when: the mod API gains a live task list, or a person reports a session kept warm after they stopped a task.
- Approved: 2026-11-17, 2026-12-08.

### idle-compact: a session's own websocket Monitor does not keep it warm
- Kind: known limitation.
- What the operator sees: a session whose only own work is a Monitor on a websocket is handled as done: Claude Code's
  idle compaction at 54 minutes is not held, and the mod compacts the session at 56 minutes (the threshold or more: 200K
  by default) or lets it go cold, instead of keeping it warm while the Monitor runs. (That holds outside the band: in the
  band the session is kept warm anyway.) MCP monitors, shell commands, the Monitor tool's own command monitors,
  subagents and workflows still keep it warm (a command Monitor was labelled `shell` in 2.1.326; from 2.1.333 it is a
  `monitor` with a `command`, which the mod counts).
- Why: Claude Code starts Artifact watchers of its own, which never end, and the Stop payload lists them as the same
  `monitor` entry a websocket Monitor of the session's own gets: a description, no `command`, no `server`, no `tool`,
  and nothing that says whose it is (not documented; check it after an update). Counted, they would keep every session
  that publishes or watches an Artifact warm for about 13 hours in every idle stretch. Telling them apart by their
  description would let text that a model or a later Claude Code can change decide, so a `monitor` counts only with a
  string `command` or an MCP `server` and `tool`. A Monitor on a websocket has not been seen in use on the author's
  machine.
- Revisit when: the payload says which of these tasks are Claude Code's own, or a Monitor call on a websocket shows up
  in a session's transcript (the transcripts under `~/.claude/projects` hold every Monitor call).
- Approved: 2026-11-17.

### idle-compact: while the engine can't say which conversation runs, the mod's log gets no line at all
- Kind: known limitation.
- What the operator sees: while Claude Code's answer to which conversation runs (`$.session.id()`) keeps failing, the
  mod writes no line to the session's log, `error` lines included, as every line goes to `<config
  dir>/idle-compact/<session-id>.jsonl`, named by that id. So the log shows nothing of that time: neither the failed
  reads nor what they cost (a tick makes no decision and no act while the read fails, so a stretch whose window passes
  then is neither compacted nor kept warm, and an act decided on before gives way at the gate, as idle-compact's README,
  "The gate", says). Each `error` message is marked said before its write, once per worker, so the same error is not
  logged later either, after the read works again. Not seen live: the read fails only when another mod's hook throws or
  the environment is not loaded (not documented; check it after an update).
- Why: the log is one file per conversation, named by its id. Filing such lines by the last id the mod heard (its last
  SessionStart) would be a design change: a second way to name the file, which can name another conversation's.
- Revisit when: a failed id read is seen live, or a session is found to have done something its log does not show.
- Approved: 2026-12-05.

## tell

### tell: whether a Claude Code session took a message is not known
- Kind: known limitation.
- What the operator sees: `tell` says "handed to", and the session never answers. It can hold the message for the operator's
  approval and drop it after five minutes, or drop it when 50 messages wait already.
- Why: Claude Code sends no answer on a session's inbox socket.
- Way out: ask for one line back where it matters; open work stands in a file, not in messages.
- Revisit when: Claude Code confirms a message, or one is lost so.
- Approved: 2026-12-23.

### tell: a session in pi goes on by itself after an Esc
- Kind: known limitation.
- What the operator sees: they stop the session with Esc, and the next waiting message starts a turn within a second.
- Why: messages come in whenever pi is idle, and an Esc leaves it idle.
- Way out: quit pi to stop it for longer; messages wait in the folder until its next start.
- Revisit when: it gets in the way.
- Approved: 2026-12-23.

### tell: a message that came while the model was away can stay unanswered
- Kind: known limitation.
- What the operator sees: the model of a session in pi is away for longer than pi retries (about 1.6 hours with the README's
  settings), fails with an error that pi does not retry, or an Esc ends the retries. The message is in the session, and is
  answered only at the next message or prompt.
- Why: offering it again could do the work twice.
- Way out: type any prompt in the session's window.
- Revisit when: a question is left lying so.
- Approved: 2026-12-23.

## command-cap

### command-cap: in a storm an honest big command can end before the runaway
- Kind: known limitation.
- What the operator sees: all commands together reach the total (or the machine runs out) while one of them starts processes
  without end, and another session's big build or test run is ended first. The sessions live.
- Why: the kernel takes the largest process among the commands, and a storm's processes are never the largest. Which command is the
  runaway would have to be judged.
- Way out: a lower share for one command (`COMMAND_CAP_ONE`), so that a runaway ends before the total is reached.
- Revisit when: it hits an honest job for real.
- Approved: 2026-12-23.

### command-cap: no cap where the user's own systemd does not answer
- Kind: known limitation.
- What the operator sees: in a container, as root, in a system service, with a systemd older than 252 (it takes no
  `OOMPolicy` for a scope), without the account's D-Bus (a minimal Debian without `dbus-user-session`), in Claude Code's
  sandbox, or when systemd did not answer for 60 s, a command runs without a cap. The session says so once at its start,
  but for the last two cases and for a `claude -p` with text output; there only `cat /proc/self/cgroup` shows it (no
  `claude.slice/command-` in the path).
- Why: the cap is systemd's; refusing to run commands without it would stop work that is safe.
- Way out: that check, in each kind of session you use.
- Revisit when: somebody runs sessions there for real work.
- Approved: 2026-12-23, 2026-12-25.

## The kit

### A file the leak check's secret scan can't read blocks every later push
- Kind: known limitation.
- What the operator sees: the maintainer's own pushes pass a leak check that is not part of this repository, whose
  secret scan reads the whole history the push sends. A binary file, or a text file named with a binary file's extension (`.png`, `.pdf`, `.db`
  and the like), anywhere in that history cannot be read by the scan, so every later push is blocked until a history
  rewrite takes the file out of every commit that holds it; removing the file in a later commit does not clear it. A
  commit or tag holding a NUL byte blocks the same way. The repository holds no such file today; plugin icons would be
  the first.
- Why: the scan fails closed (a file it cannot read is not called clean), and letting a file pass unread because a person
  looked at it would leave that file with no secret check.
- Revisit when: the first binary file is needed in the repository.
- Approved: 2026-12-07.

# ask-hold

Hold Claude Code's questions in the hours you sleep, so sessions keep working instead of stopping on a question
nobody will answer before morning.

## What it does

A question (`AskUserQuestion`) is held when both are true: the local time is inside the hours you set, and for 20
minutes no person has written a prompt in any session of this config folder, at the terminal or from elsewhere (the
Claude app, or a phone through Remote Control), or answered a question or permission prompt there ("How it decides" has
how it tells a person from a program, and "What it can't do" who is not seen). A held question is never shown: the tool
call is denied with a reason that tells the agent what to do instead: keep working, take the most likely reading where
the result can be undone (and say which it took), leave what can't be undone, and never guess a question reserved for a
person (a known limitation, dropped scope, a go-live, a push). The reason ends: "If you keep a progress file and can
write it without a permission prompt, write the held questions into it; either way, end your final message with them,
each with its choices and your recommendation first." Writing a prompt in any session of this config folder, or
answering a question or permission prompt, ends the hold at once (not one inside a subagent; a prompt written while the
agent works: once the session takes it; a Yes to a permission prompt: once its call has ended), and so does the end of
the hours.

The 20 minutes are there because the clock alone can't tell who is still up: someone still at the keyboard after the
hours begin would have their questions hidden. 20 minutes is long enough that pauses between prompts while awake are not
taken for sleep, and short enough that few questions are left on screen after the last prompt (measured on the author's
machine).

## Options

Set with `/plugin` in a session, or from a shell with `claude plugin configure ask-hold@skills-dir
--values-stdin` and a JSON object of strings on stdin, such as `{"hours": "00-07"}`; options left out of the object keep
their values, and `""` empties one (`claude plugin configure ask-hold@skills-dir` shows them):

| Option | What | Unset |
|---|---|---|
| `hours` | The hours questions are held in, by the clock and time zone of the machine Claude Code runs on (on a server in another zone, not yours), as `HH-HH`: `00-07` holds from 00:00 to 06:59; `22-06` holds across midnight. `0-7`, `00:00-07:00`, `0 to 7`, `0000-0700` and an en or em dash or a minus sign for the dash read the same. | **No default: nothing is held.** A value that doesn't read holds nothing either; `ask-hold` says why, and the hook puts it in a system message (whether Claude Code shows that: see below). |
| `answers_db` | An absolute path (a leading `~` is expanded; blanks around it are dropped) of the answers store: a SQLite store that another tool writes when you answer its agent's question there (a web page, a phone push), read in [housekeepd](https://github.com/yufei-pan/housekeepd)'s schema (the code reads that schema only: a table `agent_prompts` whose `who` is `page` or `push` for a person's answer and whose `answered` is the time, in seconds since 1970). housekeepd (a fleet watcher whose agent asks through a web page and phone pushes) is the one such tool today, and its store is `history.sqlite`. Opened read-only, so an answer you give there counts as you being awake. A relative path is not read, as it would name a file of the folder a session is in, which a checkout can bring along: it is said as a store that can't be read. A store set but not readable is said by `ask-hold` at any hour, and by the hook whenever the clock and the prompt history would hold a question, in a system message, and in the reason the agent reads when it holds one (see below). | Not read; blanks are unset too. |

A session keeps the options it started with: a changed option reaches a running session only after `/reload-plugins` in
it, or a restart, and every new session at its start (probed on 2.1.336: a value saved from a shell, and an option
changed, deleted and written anew in settings.json itself, reached a running session's hook only after
`/reload-plugins`; a restart was not probed, and `claude plugin configure` itself asks for one).

## How it decides

`<config dir>` is Claude Code's configuration folder: `$CLAUDE_CONFIG_DIR`, or `~/.claude` when that is not set. What
these rules know of the files in it is mostly not documented (last probed on 2.1.355): check it after an update. To
repeat the probe: in a throwaway config folder, answer a question and a permission prompt (Yes, No, Esc; with and
without an ask rule) and type a prompt while the agent works, then read the lines of the session's transcript; do the same
in a `claude -p` run (with a program that answers its prompts and questions) and, for a prompt sent from elsewhere, from
an SDK host against a local stand-in for the API. Read `history.jsonl` after each, too.

- **The last prompt typed at the terminal** is the mtime of `<config dir>/history.jsonl`. Claude Code appends to it for
  a prompt or a command typed in an interactive session, or given on its command line, and for nothing else; a prompt
  typed while the agent works gets its line when the session takes it. When the file can't be read, the clock and the
  next points decide. When the clock and this file would hold a question, ask-hold reads the sessions' own transcripts
  (`<config dir>/projects/*/*.jsonl`) written to in the last 20 minutes, from the end. Not their subagents': those are
  nearly all of what is written, and with them the hook took up to its 10 s on a loaded machine.
- **A prompt a person wrote.** Claude Code marks the message itself: its transcript line, written when the session takes
  it, has an `origin` of the kind `human` (in the line's `attachment` for one the agent takes inside its turn). So a
  prompt from the Claude app, or from a phone through Remote Control, counts, though it leaves no line in
  `history.jsonl`. What a program sends (another session or agent, a notice, a schedule, a plugin, a `claude -p` run, an
  SDK host) has another kind or no `origin`, whatever the entrypoint, unless an SDK host says that a person wrote it:
  then it is believed. `turnOrigin` is not read: it also marks Claude Code's own messages in a turn a person began. Not
  probed: the app, Remote Control and VS Code's panel (the app's prompts were seen to have the mark; VS Code's were not
  looked at).
- **Answers.** An answer to a question or permission prompt writes nothing in the history. It is on the tool result's
  line in the session's transcript: an answered question or a Yes carries a top-level `permissionDecision` whose source
  is `user_temporary`; a No or an Esc carries no decision but a top-level `toolDenialKind` of `user-rejected` (up to
  2.1.326 a `user_reject` decision too). It counts, in a session whose `entrypoint` is not one a program drives or as
  the next point says, when its line carries a decision whose source starts with `user`, or none and a `user-rejected`
  denial without `interruptedByShutdown` true (a call a shutdown cut off). A program drives `sdk-cli`, `sdk-ts`,
  `sdk-py`, `mcp`, `bench`, `claude-code-github-action`, `remote_trigger` and `remote_cowork_trigger`: there the program
  answers, and rules passed on its command line give `user` sources too. Every other entrypoint counts, a new, missing
  or non-string one too: a mistake then shows a question. A hook's, a rule's or auto mode's answer has another source or
  kind and doesn't count. An answer given through Remote Control was not probed.
- **An answer in a session whose entrypoint is a program's** counts when its line carries a top-level `session_id`: it
  does in an interactive terminal session, where a person answers, and not in a `claude -p` run, where the program
  answers (probed on 2.1.353 and 2.1.354). A setting in the environment can give an interactive session one of these
  entrypoints, so the exception is needed.
- **Where the read stops.** At a person's prompt or answer of the last 20 minutes, or at an older line with a decision
  or a `user-rejected` denial. No other old line ends it: those two kinds are in time order but for gaps of seconds (so
  a question asked just under 20 minutes after an answer can be held up to 10 s early), while a prompt taken inside the
  agent's turn is stamped when it was sent and written later.
- **The answers store**, when `answers_db` is set, read in housekeepd's schema: the newest `agent_prompts.answered`
  whose `who` is `page` (you on housekeepd's page) or `push` (a button on a phone push; not yet seen in use). `hk`
  doesn't count (any agent with the CLI token can run it), nor does an empty `who` (a prompt voided, not answered).

A transcript or a store that can't be read counts as one with nobody in it, so a held question's reason says that nobody
wrote or answered "in a transcript it could read". A store that is set and can't be read is also said: by `ask-hold` at
any hour (when the hours read), and by the hook whenever the clock and the history would hold a question, in its
`systemMessage` (Claude Code's channel for a hook's warning to you) and, when it holds, in the reason the agent reads;
hours that don't read are said by `ask-hold` and the system message. On 2.1.336 that message was seen on screen for a
question held or answered, not for one dismissed, so run `ask-hold` after setting an option.

## The command

`ask-hold` (or `ask-hold status`) says whether a question would be held right now, and why; it reads the saved settings
and Claude Code's listing of the plugin, and does not run the hook:

    $ ask-hold
    not held: it is 14:31, outside 00:00-07:00
    (from the saved settings: a session that was running when they changed keeps its old ones until /reload-plugins in it, or a restart; a restart not probed)

Claude Code exports plugin options to hook processes only, not to the Bash tool, so the command asks Claude Code for
the saved ones (`claude plugin configure ask-hold@skills-dir --json`) and whether the plugin is turned on (`claude
plugin list --json`); turned off, it says `not held: ask-hold is turned off ...`. After that verdict and every other
but the one below, its second line is the rule above: a session started before the settings last changed decides by
the old ones until it reloads (or restarts: not probed).

When Claude Code lists the plugin with errors, the command takes it that ask-hold's hook did not load: a `plugin.json`
that doesn't parse leaves the plugin unloaded, a `hooks/hooks.json` that doesn't parse leaves it loaded without its hook
(both probed on 2.1.336), and the errors that leave a plugin's hooks loaded come from parts ask-hold doesn't ship (not
documented: check it after an update; a test pins that its folder holds no component but its hook). Not known: whether
the policy error (`marketplace-blocked-by-policy`) and the autoupdate ones (`autoupdate-...`), which don't unload a
plugin, leave ask-hold's hook loaded, and whether a plugin folder under skills/ can carry them. The command then says
`not held: ask-hold's hook did not load (<the first error>), so nothing is held`, as a new session holds nothing then,
and its second line says that a session started before the folder changed may still run the hook it loaded, until
`/reload-plugins` in it or a restart (a restart not probed).

It exits 1, saying why, when it can't run `claude`, when `claude` fails or answers with something it can't read, or
when the listing doesn't name ask-hold exactly once or gives no on-or-off state for it. The plugin puts the command on
the Bash tool's PATH.

## What it can't do

A hook runs before a question is shown and can't take one back: a question asked outside the hours, or in the 20 minutes
after the last prompt or answer, is shown and stays. In auto mode and `bypassPermissions`, in an interactive main
session started in a terminal (probed on 2.1.333; the Claude app's sessions were not probed; a `claude --bg` session is
not one), permission-timeout closes it 30 minutes after it was asked, and a subagent's too, at once for one in the background (its README). In any
other mode (the asker's: a subagent can have its own) it leaves the question open. A `claude -p` run's question
(answered by its program) is not closed (see the kit's
`docs/limitations.md`). A question typed as plain text at the end of a turn is a finished turn to Claude Code, and a
permission prompt is not a question: neither is touched. A hook that fails lets the question through, as if it were not
installed.

What you answer or write inside a subagent doesn't count: a Yes, a No or an Esc in its permission prompt, an answer to
its question, a message sent to it from the Claude app or a phone. Of the Yes and the answered questions seen in
subagents on the author's machine, about 6 in 7 had another sign of the person within the 3 minutes before, the rest one
within a minute after, and none ever decided a question. A Yes in a session counts from the end of the call it allowed, not from when you gave it: give one to a
command of half an hour and leave, and questions are shown for 20 minutes after its end.

Four ways of writing are not seen, or not at once, so a question can be held although you have just written:

- **While the agent works,** a prompt, typed at the terminal or sent from elsewhere, counts only once the session takes
  it. Written while the model is writing a question, it is taken after the hook ran, so that question can be held (the
  agent may then ask again); so can a question that another session or a subagent asks before the session takes it. A
  prompt written while a Bash command runs is taken soon: Claude Code moves the command to the background for it (seen
  on 2.1.355). One sent from elsewhere that the agent takes inside its turn counts from when it was sent, so taken more
  than 20 minutes later it never counts.
- **A built-in command** (`/context`, `/cost`) sent from the Claude app or a phone has no mark (probed with an SDK host
  in their place). Typed at the terminal it counts, by the history.
- **A message you send through a channel plugin** (Telegram, Discord, iMessage) doesn't count.
- **In a session with `CLAUDE_CODE_SKIP_PROMPT_HISTORY=1`** nothing counts: it writes neither the prompt history nor a
  transcript (Claude Code's docs; not run).

## Install, turn off

A plugin folder (the kit's README, "Install, update, remove"); `hooks/hooks.json` holds the PreToolUse hook for
`AskUserQuestion` with a 10 s timeout. It does nothing until `hours` is set. Turn it off in `/plugin`, or with `claude
plugin disable ask-hold@skills-dir`; a session that was running then keeps the hook until `/reload-plugins` in it, or a
restart (the reload probed on 2.1.336 with `claude plugin disable` from a shell; a restart not probed). The whole hook
takes some 30 ms when the history alone decides, and about a tenth of a second more when the transcripts are read (0.06
to 0.09 s of CPU on the author's real files, 0.1 to 1.2 s at a load of 166; the listing grows with the number of
sessions), and a store's lock is waited on for at most 1 s: 10 s leaves room for a slow disk and a loaded machine, and
stops a hook that hangs, which would otherwise hold the question back for Claude Code's default of 600 s (Claude Code's
docs, "Hooks", "Common fields": 600 s for a command hook).

## Tests

`tests/test_ask_hold.py`: every outcome forced (the clock from `ASK_HOLD_NOW`, a temp config folder, a temp store with
the columns of housekeepd's that are read, a zone with summer time), a session of each kind, a prompt from each
`promptSource` seen with and without a person's mark, every other kind of `origin`, a mark of another type, inside a
text or on a line cut short, each program's entrypoint with the answer line's `session_id` too, every answer line a
probe saw on 2.1.336 and 2.1.337 (a question answered or dismissed with Esc, a permission prompt's Yes and No with and
without an ask rule, and its Esc under one: an Esc with no rule was not probed), a shutdown's denial (not documented;
check it after an update), that no subagent's transcript is read, the options (no hours, hours across midnight, the
forms they read in, hours that don't read, the store only when set, blanks, a store path with blanks around it, a
leading `~` or relative, the store's problem in the held reason, the system message when one doesn't work), the
command's one source of settings (a stub `claude`: turned on, off, or listed with load errors), the plugin's hook line,
and its folder holding no component but its hook.

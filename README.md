# cc-kit

Eleven small tools for [Claude Code](https://code.claude.com/docs) on Linux, for people who leave its sessions to work for
hours. They keep a session going while nobody is at the keyboard, keep a long pause from getting expensive, hide your keys
and passwords from Claude, and stop a runaway command before it takes every session with it. Each tool is a folder that
works alone: take one or several. This is one person's project, not Anthropic's.

## The tools

| Tool | What it does for you | Kind | Good to know |
|---|---|---|---|
| [secret-scrub](secret-scrub/README.md) | Masks access tokens and passwords in what tools print and in files named with `@` before Claude reads them and, once you turn that on, every hour in the stored sessions. `claude-scrub check` says whether a file holds one. | hook, mod, command, hourly run | It reads your key files to know them. What you type yourself is not masked. |
| [push-guard](push-guard/README.md) | Asks you before a `git push` that forces, deletes, mirrors or skips the pre-push hook. Every other push runs. | hook | For accidents: it does not see a push inside a script. |
| [permission-timeout](permission-timeout/README.md) | Answers No to a permission prompt or a question that nobody has answered in 30 minutes, so the session goes on with the rest. | hook | Acts in auto mode and `bypassPermissions` only. There a background subagent's prompt gets its No at once, also while you sit there. |
| [ask-hold](ask-hold/README.md) | In the hours you set, turns Claude's questions back once nobody has typed or answered for 20 minutes. The agent works on and ends with the open questions. | hook, command | Does nothing until you set the hours. |
| [idle-compact](idle-compact/README.md) | Compacts a large idle session before its one-hour prompt cache expires, or keeps the cache warm where it can't. An agent can also ask for a compaction at a milestone, and is woken after it. | mod | **Spends tokens**, see below. |
| [compact-hold](compact-hold/README.md) | `compact-hold on` keeps one session from compacting until it nears the model's limit. | hook, command | For models with a 1M-token window. |
| [side-look](side-look/README.md) | Once per 150 model requests, a side model reads the session and sends its agent a note on what it very likely missed. | mod | **Spends tokens**, see below. Takes the place of Claude Code's own side agent. |
| [agent-handover](agent-handover/README.md) | Writes the task and the work of a subagent that the safety classifier stopped into one file, so that a fresh agent does only what is left. | command | Works together with one setting of Claude Code. |
| [statusline](statusline/README.md) | One line under the prompt: folder and branch, model and effort, context, plan use, the prompt cache's minutes left, running subagents. And `agents`, which lists a session's subagents. | status line, command | You set one key in settings.json by hand. |
| [command-cap](command-cap/README.md) | Gives each command that a session runs a memory cap of its own, so that a runaway ends alone and the sessions go on. | hook | In use on one machine so far. Needs a systemd of your account's own. |
| [tell](tell/README.md) | `tell NAME 'TEXT'` sends a message to another session on the same machine. With it comes the set-up of a session in [pi](https://github.com/earendil-works/pi) that supervises the others. | command, extension for pi | In use on one machine so far. |

A *hook* is a program that Claude Code runs at a given moment, before a command, say. A *mod* is code that Claude Code runs
inside the session. A *command* is a program that Claude's Bash tool finds on its PATH.

Each tool's README says how it decides, what it was tried on and how to turn it off. What the tools can't do is in
[docs/limitations.md](docs/limitations.md), and for secret-scrub in [a file of its own](secret-scrub/limitations.md).

## What it costs

Two tools make model requests of their own. They count on your plan, or on your bill with an API key. The other nine make
none. The prices are those of Opus 5.6 and Opus 5.5 on the API (read 2026-12-28; per million tokens: $4 input, $0.20 cache
read, $20 output); Sonnet 5.6 costs half.

| What | When | Price of one |
|---|---|---|
| side-look: a look | once per 150 requests of a session's main thread; none in a session with fewer | about $0.18 |
| side-look: a note | after 7 looks in 10 | $0.02 for each 100,000 tokens of context, for each request that the session's agent takes to check the note and to answer it, plus what it writes: at 200,000 tokens $0.04 a request |
| idle-compact: a compaction | when a session of 200,000 tokens or more has been idle for 56 minutes, and when its agent asks for one | about $0.24 at 250,000 tokens |
| idle-compact: a re-send that keeps the cache warm | about every 57 minutes, 13 times at most, while something keeps an idle session from compacting: an open question, a draft, a hold, a subagent still at work | $0.02 for each 100,000 tokens of context, so $0.08 at 400,000 |

**Your own day:** at most one look for each 150 of your requests. This counts the requests of the last 24 hours, without the
subagents' (it needs `jq`):

```sh
find "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects" -maxdepth 2 -name '*.jsonl' -mtime -1 -exec grep -h '"type":"assistant"' {} + |
  jq -rR 'fromjson? | select(.type == "assistant" and .timestamp > (now - 86400 | todate)) | .message.id' | sort -u | wc -l
```

Then count the large sessions that you leave idle for an hour or more. An example: 300 requests are 2 looks, $0.36, and the few
requests that their notes take. Two sessions left idle are 2 compactions, $0.48. One more with 300,000 tokens, left at an open
question for ten hours, is 10 re-sends, $0.60.

Is the $0.48 extra? Mostly not: Claude Code has an idle compaction of its own, two minutes earlier and at the same price. Where
that one ran, idle-compact does nothing; it steps in where that one did not run. The re-sends are its own. They are there to
save more than they cost: a session of 400,000 tokens whose cache has expired costs $3.20 at your next message, as all of it is
written to the cache again ($8 per million tokens).

Two others spend nothing themselves but can make a session spend more: one that compact-hold holds stays large, and each of
its requests reads the whole context; and a message sent with `tell` starts a turn. The supervising session that you can set up
with tell runs in pi, on an API key of its own: [what that costs](tell/README.md#3-the-models).

## What it needs

- **Linux, and Claude Code in a terminal.** Tested on the version in
  [tested-claude-code-version](tested-claude-code-version). With a newer one, go on: `make self-test` says whether the tools'
  tests pass on yours. What tests can't show is a change that only a live session shows, so try the tool once after you
  install it. There is no need to hold Claude Code at the tested version, as you would miss its fixes, security fixes among
  them ([how to, if you must](#claude-code-versions-and-stable)).
- **`git`, `bash`, `python3` 3.11 or newer, and GNU's tools** (`make`, `find`, `date`, `dd`, `env`, `timeout`). Where a system
  has uutils' `date`, `dd`, `env` and `timeout` in their place, as Ubuntu 26.04 does, those do too. BusyBox's, as on Alpine, are
  not enough.
- **For one tool alone:**

  | Tool | Needs |
  |---|---|
  | push-guard | `shfmt` 3.6 or newer (Debian 12's is new enough, Ubuntu 22.04's is not) |
  | statusline | `bash` 5 or newer, `jq` 1.6 or newer |
  | secret-scrub | Python 3.11 or newer at `/usr/bin/python3`, whatever else is on your PATH; for the hourly run, systemd 251 or newer |
  | command-cap | a systemd of your account's own that answers on its D-Bus (`busctl --user status`), 252 or newer; a [minimal Debian](command-cap/README.md#install) lacks the D-Bus |
  | tell, its side in pi | pi 0.87 or newer. The supervising session needs pi 1.11.0 or newer, `npm`, an API key for Claude and a local model behind an OpenAI-compatible address |

- **For the self-test:** `pytest`, `dash`, `shfmt` and `jq`, whichever tool you take.

On Debian and Ubuntu (their `dash` is there already), then on Fedora:

```sh
sudo apt update && sudo apt install git make python3-pytest shfmt jq
```

```sh
sudo dnf install git make python3-pytest shfmt jq dash
```

**Tried:** the installation, the self-test (at a terminal) and the removal below in containers of Debian 12 and 13, Ubuntu 24.04
and 26.04, and Fedora 44 (2026-12-28, Claude Code 2.1.358). What each tool was tried on is in its README.

**Not tried:** macOS, Windows, the desktop app, the web app, Cowork, Amazon Bedrock and Google Vertex AI. The web app takes no
plugin that has a `bin/` folder, which most of these have.

## Install, update, remove

### Install

**1. Get the kit,** into your Claude folder. `stable` is the branch for use.

```sh
git clone -b stable https://github.com/yufei-pan/cc-kit "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/cc-kit"
cd "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/cc-kit"
```

The tools run from this clone, so it stays where it is. Without it they are off, and a new session does not say so. If you keep
your Claude folder in git, name `cc-kit` in its `.gitignore` and clone the kit on each machine.

**2. Look.** These programs run as you, and some of them at every command. Read the whole folder of each tool that you take:
not every program is in `bin/` or `hooks/` (command-cap's `cap.sh`, which runs before every command, is not).

**3. Test:**

```sh
make self-test
```

On a quiet machine this takes one to six minutes, and says whether the tools' tests pass with your Claude Code and your programs
([more](#self-test)). A busy or slow machine can fail it with nothing wrong in the tools: a test file says `it did not finish`
(Claude Code ends one after 600 s), or a test `timed out after 5000 ms`. Then run it again when the machine is quiet.

**4. Link the tools you want** into Claude Code's `skills` folder, which is beside the clone:

```sh
cd "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/cc-kit" && mkdir -p ../skills &&
  ln -sr push-guard permission-timeout ../skills/
```

A skill, a folder or a link of your own that has a tool's name stays as it is: `ln` says that the name is taken, and links the
others.

If you take secret-scrub and have a folder `~/keys`, look into it first: every line in there of 8 characters or more is taken
for a secret, and masked wherever it shows, in your old sessions too.

**5. See that Claude Code has it.** `claude plugin list` names it as `push-guard@skills-dir`, with `✔ loaded` (and `Version:
unknown`, which is right: [the version is the commit](#update)). Every new session has it. In a session that is running, type
`/reload-plugins` (for command-cap then `/clear` too).

**6. Some tools need one thing more:**

| Tool | What to do |
|---|---|
| ask-hold | Set your hours, by this machine's clock: `printf '{"hours": "00-07"}' \| claude plugin configure ask-hold@skills-dir --values-stdin`. A running session takes a changed option at `/reload-plugins`. |
| secret-scrub | Make its list of key files, and turn on the hourly run if you want it: [its README, "Install"](secret-scrub/README.md#install) |
| statusline | Set the `statusLine` key: [its README, "The settings key"](statusline/README.md#the-settings-key) |
| side-look | Turn off Claude Code's own side agent, or both look: `claude plugin disable cc-plugin-you-should-know@builtin` |
| idle-compact | Nothing with a Claude subscription. With an API key, [the one-hour cache](#settings-the-kit-relies-on) |
| compact-hold | `"precomputeCompactionEnabled": false` in settings.json, or a compaction prepared in the background can get past a hold: [its README, "Settings it relies on"](compact-hold/README.md#settings-it-relies-on) |
| agent-handover | [`"switchModelsOnFlag": false`](#settings-the-kit-relies-on), and the lines for your CLAUDE.md in [its README](agent-handover/README.md) |
| tell | The permission rule `Bash(tell:*)`, if it is to run unasked: [its README, "In Claude Code"](tell/README.md#in-claude-code) |

The others work as they are. The kit is no plugin marketplace.

#### Self-test

`make self-test` runs, for every tool, Claude Code's check of its manifest (`claude plugin validate`) and the tool's own
tests, in temporary folders. It makes no model request, needs no network and reads none of your keys. A program that is
missing makes it fail, and the end of its output names the tests that did not run.

To test one tool alone, run its own tests: the first line for a mod (side-look, idle-compact, secret-scrub), the second for
every tool but side-look.

```sh
claude plugin test ./side-look
python3 -m pytest -q push-guard/tests
```

#### Settings the kit relies on

All of them go into `settings.json` in your Claude folder, `~/.claude` unless `CLAUDE_CONFIG_DIR` names another.

**A prompt cache of one hour**, for idle-compact and permission-timeout. With a Claude subscription, within the plan's included
usage, you have it. With an API key or a cloud provider the cache lasts 5 minutes, unless you set both of these:

```json
{"promptCacheTtl": "1h", "subagentPromptCacheTtl": "1h"}
```

The second is needed too, because idle-compact's re-sends count as subagent requests. One-hour cache writes cost 2 times the
input price, 5-minute ones 1.25 times. Without the hour idle-compact leaves idle sessions alone, and a session that
permission-timeout let wait for 30 minutes goes on with a cold cache: its next request pays for the whole context anew.

**idle-compact, if your sessions compact early.** It takes sessions of 200,000 tokens or more. Claude Code compacts a session
about 33,000 tokens below its window. So with `autoCompactWindow` at 200000, or on a model with a window of 200K, no session
gets that far, and you set the threshold lower:

```json
{"env": {"CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS": "100000"}}
```

A session with no window set compacts near 400K tokens on Opus 5.6, Sonnet 5.6 and Haiku 5.5 (seen on 2.1.354). To raise the
threshold instead, raise that window first: `/autocompact 1m`, and `/autocompact auto` to go back ([idle-compact's
README](idle-compact/README.md#the-threshold-and-the-off-switches)).

**`"switchModelsOnFlag": false`**, for agent-handover. When the safety classifier flags a request, Claude Code goes on with an
older model unless you say otherwise. With this key it stops instead (Claude Code's docs, "Ask before switching"; seen on
2.1.354 and 2.1.355 against a stand-in for the API, not with a real flag):

- A subagent ends with an error, and the agent that started it is told. Then `agent-handover` has something to do. Without the
  key the subagent goes on as the older model, and nobody is told.
- Your own session pauses at a dialog: switch, or edit the prompt. It waits until somebody answers, and neither ask-hold nor
  permission-timeout sees that dialog. If your sessions run alone for hours, weigh that. Without the key it says so and goes
  on as the older model until you type `/model`; or it asks, the first time, whether to switch from then on, and saves your
  answer as this key.
- A `claude -p` run ends with the error.

Running sessions take the key at once. To undo it, take it out.

#### Turn a tool off

```sh
claude plugin disable push-guard@skills-dir
claude plugin enable push-guard@skills-dir
```

Or in `/plugin`. A running session follows at `/reload-plugins`. Three parts are not Claude Code's to turn off: the status line
(its key), secret-scrub's hourly run, and a pi that was started with tell's extension.

### Update

There is no version number: the version is the commit, and `git log -1` in the clone names it for every tool that you linked.

To update, look first at what is new, in the clone:

```sh
git fetch
git log --oneline HEAD..origin/stable
git diff HEAD origin/stable
```

Then test it in a folder of its own, and take it if it passes:

```sh
git worktree add --detach ../cc-kit-new origin/stable &&
  make -C ../cc-kit-new self-test && git merge --ff-only origin/stable
git worktree remove --force ../cc-kit-new
```

The merge is the update, for all linked tools at once. If you changed a file of the clone that the update changes too, git says
so and changes nothing. To go back, `git checkout COMMIT` with a commit that worked. Try nothing else out in this clone: what is
checked out in it is what runs. To work on the kit, make another.

**What you trust when you follow `stable`:** one GitHub login. Whoever holds it can put any code there, and the commits are not
signed. `make self-test` already runs the new code, before anybody has read it, and secret-scrub's hook reads all your key
files. So read the diff before you merge it, or stay on a commit that you have read.

You can have a timer do it all every day. That means that whatever reaches `stable` runs on your machine the same day, as you
and unread. The kit does not advise it.

**What a running session gets:**

- a changed program in `bin/` or `hooks/`, and the status line: at its next run;
- a changed mod, so side-look, idle-compact and secret-scrub's `hooks/register.ts`: within seconds, by itself (seen with the
  first two);
- a new tool, or a changed `hooks/hooks.json`: at `/reload-plugins`, or in the next session;
- tell's extension: when pi starts again; secret-scrub's hourly run: at its next hour (after a change in `systemd/`, run
  `systemctl --user daemon-reload`).

### Remove

End your sessions first. A running one loses a tool as soon as its link is gone, mostly without a word: secret-scrub no longer
masks in it, push-guard no longer asks, and its next commands run without command-cap's cap. idle-compact and side-look can
write again into the folder that you have just deleted. In a session that goes on all the same, type `/reload-plugins`, or it
may show an error about the missing file.

For each tool, first what stands below for it, then its link:

```sh
rm "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/push-guard"
```

Without `-r`, `rm` takes a link, and never a folder or what the link leads to: a folder of your own with that name stays. Claude
Code may have made an empty folder for the tool, `plugins/data/push-guard-skills-dir` in your Claude folder: `rmdir` takes it.

Some tools have a key in settings.json. Paste this small function once, which takes one out (it needs `jq`):

```sh
dropkey() {
  s=$(readlink -f "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json")
  t=$(jq "del($1)" "$s") && [ -n "$t" ] && cp -p "$s" "$s.new" && printf '%s\n' "$t" > "$s.new" && mv -f "$s.new" "$s"
}
```

- If you linked its command into a folder on your PATH, delete that link too.
- In a second Claude folder a tool has a link, files and settings of its own: run its lines once more with `CLAUDE_CONFIG_DIR`
  set to that folder.
- If you had turned the tool off, its name stays in settings.json: `dropkey '.enabledPlugins["push-guard@skills-dir"]'`.
- `dropkey` does nothing for a key that is not there. Don't run it in the moment in which a session saves a setting (`/config`,
  `/model`), or that change is lost.

**push-guard** leaves nothing else behind.

**permission-timeout** and **idle-compact.** The one-hour cache, if you set it for these two. It keeps a session warm over a
longer break without them too, at the higher price for each cache write, so leave it on if you want that:

```sh
dropkey .promptCacheTtl
dropkey .subagentPromptCacheTtl
```

**idle-compact.** Its logs name your progress files (in which an agent keeps its open work) and can quote Claude Code's messages.
The second line is for the lower threshold, if you set one; Claude Code's own idle compaction follows it too:

```sh
rm -rf "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/idle-compact"
dropkey .env.CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS
```

If you typed `/autocompact 1m` for it, `/autocompact auto` goes back. If you turned it off by one of Claude Code's own switches
(`idleCompaction` or another that its README names), that switch goes on holding for Claude Code's own compaction: take it out
if you want that back.

**compact-hold.** A session that it holds past its compaction window is compacted at its next request once the tool is gone, also
when you end it and resume it later: finish there first. The tool leaves an empty file for each session that is still held.
Delete them: idle-compact leaves such a session alone for good when it can't ask compact-hold about it. The second line lets
Claude Code prepare compactions in the background again:

```sh
rm -rf "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/compact-holds"
dropkey .precomputeCompactionEnabled
```

If you set a lower compaction window for it, `/autocompact auto` goes back to Claude Code's own.

**side-look.** Its files quote your sessions, and nothing else ever deletes them. The second line turns Claude Code's own side
agent on again:

```sh
rm -rf "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/side-look"
claude plugin enable cc-plugin-you-should-know@builtin
```

`SIDE_LOOK_EVERY`, if you set it, goes from where you set it.

**ask-hold.** Its hours, and its other option:

```sh
dropkey '.pluginConfigs["ask-hold@skills-dir"]'
```

**agent-handover.** The files it wrote lie beside the subagents' transcripts and hold what those hold. The other lines bring back
the switch to an older model, and take out the permission rule, if you made it:

```sh
find "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects" -name 'agent-*.handover.md' -delete
dropkey .switchModelsOnFlag
dropkey '.permissions.allow[]? | select(. == "Bash(agent-handover:*)")'
```

In your CLAUDE.md, take out the lines that tell Claude to run `agent-handover`.

**statusline.** Its key, which turns the line off (`/plugin` can't). A status line of another program under that key stays:

```sh
dropkey '.statusLine | select((.command? // "") | contains("skills/statusline/statusline.sh"))'
```

Then `rm ~/bin/agents`, if you made that link.

**tell.** Messages that no session has taken yet, and the permission rule:

```sh
rm -rf ~/.local/state/tell
dropkey '.permissions.allow[]? | select(. == "Bash(tell:*)")'
```

If you made the supervising session in pi:

- End it, and take the line `To reach pilot: ...` out of your CLAUDE.md.
- `rm -r ~/.pi/pilot` deletes its settings, its guard and its sessions. Of what you linked in there only the links go.
- Its own folder, `~/pilot`, holds its notes and its git history: keep it or delete it. The file with its API key is yours, too.

**command-cap.** What a running session starts from then on has no cap and doesn't count in the total for all commands. That
limit stays set until the machine restarts, for the commands that still run under it.

- `dropkey .env.COMMAND_CAP_ONE` and `dropkey .env.COMMAND_CAP_FREE`, if you set these numbers.
- In pi, take out the line `shellCommandPrefix` in its settings.json.
- `rm ~/.config/systemd/user/UNIT.d/oom.conf` and `systemctl --user daemon-reload`, if you made that file by its README.
- `loginctl disable-linger`, if you turned lingering on for this alone. secret-scrub's hourly run needs it.

**secret-scrub.** End your sessions first: one that goes on running masks nothing once the link is gone. If its hourly run is
on, turn it off before the link goes: the first two lines, which also end a run that is under way. The others delete what
stays: your list of key files, a state file with salted hashes of your keys, and the timer's empty time stamp.

```sh
systemctl --user stop claude-scrub.timer claude-scrub.service
systemctl --user disable claude-scrub.timer claude-scrub.service
rm -rf ~/.config/claude-scrub ~/.local/state/claude-scrub
rm -f ~/.local/share/systemd/timers/stamp-claude-scrub.timer
```

- If that ended a run, systemd lists it as failed: `systemctl --user reset-failed claude-scrub.service` clears that.
- `loginctl disable-linger`, if you turned lingering on for the hourly run alone. command-cap's commands and other services of
  yours may need it.
- A git repository with the `pre-push` hook of secret-scrub's README **refuses every push** once the program is gone. In each
  one delete `.git/hooks/pre-push`; beside a hook of your own, delete `pre-push-secrets` and the two lines that call it.
- In pi, take its line out of `extensions` in `~/.pi/agent/settings.json`, and in the settings of each pi with a folder of its
  own. In opencode, `rm ~/.config/opencode/plugins/claude-scrub`.
- What it has masked in your stored sessions stays masked.

**The clone** goes last, when no tool is linked any more: delete its folder, `cc-kit` in your Claude folder.

## How the tools go together

Each tool works without the others. Where two meet:

- **idle-compact and compact-hold.** A session held with `compact-hold on` is not compacted when idle either; idle-compact keeps
  its cache warm instead. For that it asks the compact-hold in the same `skills` folder.
- **ask-hold and permission-timeout.** ask-hold turns a question back before it is shown, in your hours only.
  permission-timeout closes one that is already on the screen, after 30 minutes and at any hour, in the modes in which it
  acts. Don't set Claude Code's `permissions.denyInsteadOfPrompting` beside it: each instant refusal would become a wait of 30
  minutes.
- **side-look and Claude Code's own side agent** do the same job. Turn the built-in one off.
- **side-look and secret-scrub.** The hourly run masks side-look's files as well.
- **agent-handover and `switchModelsOnFlag`.** Without that setting there is seldom a stopped agent to hand over.

**A second Claude folder.** Sessions with `CLAUDE_CONFIG_DIR` set take their tools from the `skills` folder in there, and none from
`~/.claude`. Link the tools into that one too, from the same clone, and an update reaches both. With the variable set to the second
folder, your tools' names in place of `push-guard`, and your clone's place in the first line if it is another:

```sh
cd ~/.claude/cc-kit && mkdir -p "${CLAUDE_CONFIG_DIR:?}/skills" &&
  ln -sr push-guard "$CLAUDE_CONFIG_DIR/skills/"
```

## Support, security, license

One person keeps this kit. [Issues](https://github.com/yufei-pan/cc-kit/issues) are open and answered when there is time, with
no promise. The same goes for pull requests: for more than a small fix, open an issue first, so that you don't work for
nothing.

A security hole goes through GitHub's private report, not into an issue: [SECURITY.md](SECURITY.md).

The license is the GNU GPL, version 3 or later ([LICENSE](LICENSE)). Eight rules in `tell/pi/automode.json` come from
[pi-automode](https://github.com/czottmann/pi-automode) and are under the MIT license, whose text is
[beside them](tell/pi/automode.LICENSE.md).

## For whoever changes the kit

### Layout

- `tools.txt` lists the tools, one a line, and `make` reads it. A folder that is not in it is not released.
- A tool's folder holds `.claude-plugin/plugin.json`, its hooks in `hooks/`, its programs in `bin/`, `README.md` and `tests/`.
  A tool takes no code from outside its folder but Python's standard library, so that the folder is the whole tool.
  The programs it needs stand under "What it needs".
- A tool's command line in `hooks/hooks.json` and its script stay compatible across updates: a running session keeps the old
  line and runs the new script.
- [docs/limitations.md](docs/limitations.md) says what the tools can't do, and why. Read it before you report or fix something.
- [docs/lessons.md](docs/lessons.md) says why interfaces had to change. Read it before you change one: a command, an option, a
  file format.
- [docs/deps.md](docs/deps.md) says what each outside program is used for.
- No binary file in the repository: the check for secrets that the author runs before every push can't read one, and then
  stops every later push.

### Tests

- `make test` before every commit. It runs what the self-test runs, lets a test skip when a program is missing, and adds the
  long tests, `tests/long.py` of secret-scrub (about 5 minutes on the author's machine) and of tell. Those also use
  `openssl`, `ssh-keygen`, `puttygen`, `bat` and `node` 22.19 or newer. One that is missing is named, and what needs it does
  not run.
- `make self-test` counts a skipped test as a failure.
- To run the Python tests elsewhere, in a container say: `make test PYTEST='COMMAND python3 -m pytest -q'`, and for the long
  ones `LONG='COMMAND python3 -B'`. COMMAND gets the arguments that follow and has to pass them on.
- A run that hangs is stopped. The limits, and what they are based on, are in the [Makefile](Makefile).

### Claude Code versions and `stable`

[tested-claude-code-version](tested-claude-code-version) names the newest Claude Code on which all tools passed `make test`,
`make self-test` and their [live checks](docs/live-checks.md), and on which sessions have run for 24 hours. That long, because a
change in Claude Code once showed only after eleven hours of idle sessions.

Work goes to `master`. `stable` moves only to a commit of it that passed all of this.

To hold Claude Code at the tested version, at the price named under "What it needs": install it with the first line, or from
npm with the second, and set `DISABLE_AUTOUPDATER` to `1` in the `env` block of settings.json. Take that out again to go on with
the updates.

```sh
claude install "$(cat tested-claude-code-version)"
```

```sh
npm install -g @anthropic-ai/claude-code@"$(cat tested-claude-code-version)"
```

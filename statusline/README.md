# statusline

A status line for Claude Code, and `agents`, which lists a session's subagents and what they ran on.

## What the line shows

`statusline.sh` reads Claude Code's status line JSON on stdin and prints one line, then exits 0, whatever the input:

    folder (branch) │ model effort ⚡ │ ctx N%/size │ account 5h N% · 7d N% │ cache Nm │ ⧉ subagents

- **folder (branch)**: `workspace.current_dir`, else `cwd`, else the folder it runs in; `~` for your home folder, and a
  path of more than four parts cut to its first and its last two (`~/…/d/e`). The branch when the folder is in a git
  work tree, or the short hash of a detached HEAD (git with `--no-optional-locks`: no lock, no network).
- **model effort ⚡**: `model.display_name`, then `effort.level`, then ⚡ when `fast_mode` is true; the effort and ⚡
  go with the model, so with no model the part is left out.
- **ctx N%/size**: `context_window.used_percentage`, rounded, and `context_window_size` as `/1M` or `/200K`; `ctx --`
  when the percentage is not handed (before a session's first reply).
- **account**: a label you hand the line in `STATUSLINE_ACCOUNT`, for whoever has several logins, `work` and `private`
  say, and wants to see which one a session runs on; alone in this place while no plan figures are handed, left out when
  the variable is unset or empty. "The account's label", below.
- **5h N% · 7d N%**: `rate_limits.five_hour` and `.seven_day` `used_percentage`, each left out when not handed; from
  80% a window adds its reset time, `(resets 13:20)` for 5h and `(resets Tue 13:20)` for 7d, in the machine's time
  zone. Claude Code hands `rate_limits` only to a Claude Pro, Max or Ultra subscriber, or behind a Claude apps
  gateway with a spend limit, and only after the session's first reply, and it drops a window once its `resets_at`
  passes (its status line docs).
- **cache Nm**: the minutes until `prompt_cache.expires_at`, `<1m` in the last minute, `cache cold` once it has passed;
  left out when the expiry is not handed (before the first reply, or when the last reply reported no cache tokens).
- **⧉ subagents**: this session's running subagents, as `bin/agents --brief <transcript_path>` counts them, e.g.
  `⧉ sonnet/high ×2 · opus/xhigh`; left out when none run, when no `transcript_path` is handed, or when the plugin's
  `bin/agents` is not there. The line runs the `agents` in its own folder's `bin/`, found from its own path, as the
  status line's PATH does not hold the plugin's `bin/`.

Colours: the context, 5h and 7d figures turn yellow from 70% and red from 90%.

It takes no arguments, no options and no setting of its own. Of the environment the script reads `STATUSLINE_ACCOUNT`
(the account's label), HOME (for `~`) and PWD (the folder it runs in, when none is handed), and PATH, as the programs
it runs do, to find every program; those read their own too: `date` reads TZ and the locale (the reset times are in
the machine's time zone); `git` its `GIT_` variables and HOME's `.gitconfig`, whose `safe.directory` decides whether a
repository another user owns shows its branch (without it, git refuses such a repository and the branch is left out);
its `agents` call reads `CLAUDE_CONFIG_DIR`, or HOME without it. `cost.total_cost_usd` is handed and not shown.

## The account's label

Claude Code does not tell a status line which login a session runs on (its status line docs name no such field), so the
line shows the label it is handed, in `STATUSLINE_ACCOUNT`, and works nothing out itself. Where each login has a config
folder of its own (`CLAUDE_CONFIG_DIR`), the command in that folder's `statusLine` key ("The settings key", below) can
start with it:

    STATUSLINE_ACCOUNT=work bash "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/statusline/statusline.sh"

    ~/proj (main) │ Opus high │ ctx 12%/1M │ work 5h 30% · 7d 53% │ cache 10m

Or start Claude Code with it, `STATUSLINE_ACCOUNT=work claude`: Claude Code passes the variable on to the status line
command (seen on 2.1.358, in a session not logged in). A label set in either of these two ways stays as set: it does not
follow a `/login`. Where logins share one config folder, the `statusLine` key can name a command of your own that sets
the label and runs the line, passing its stdin on.

The line shows the label's printable characters only, as a control character could break the row, and no more than 16 of
them: it is a label, not a text.

## The settings key

A plugin can't bring a status line of its own, so you set one key in settings.json, once, after the folder is installed:

    {"statusLine": {"type": "command", "command": "bash \"${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/statusline/statusline.sh\"", "refreshInterval": 60}}

By hand, or with the lines below, one by one. They need a settings.json to be there: if yours is missing or empty, put `{}`
into it first. This shows what the key holds now (`null` when there is none). Note it if you may want it back, as the next
line replaces it:

    d=${CLAUDE_CONFIG_DIR:-$HOME/.claude}; jq '.statusLine' "$d/settings.json"

This sets it and prints the new key. Running sessions show the line within about a second. It does nothing when the folder is
not installed:

    d=${CLAUDE_CONFIG_DIR:-$HOME/.claude}; f=$d/settings.json; [ -f "$d/skills/statusline/statusline.sh" ] && s=$(jq --arg c 'bash "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/statusline/statusline.sh"' '.statusLine = {type: "command", command: $c, refreshInterval: 60}' "$f") && [ -n "$s" ] && cp -p "$f" "$f.new" && printf '%s\n' "$s" > "$f.new" && mv -f "$f.new" "$f" && jq '.statusLine' "$f"

This takes the key out again, which turns the line off (`/plugin` can't), and prints `null`:

    f=${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json; s=$(jq 'del(.statusLine)' "$f") && [ -n "$s" ] && cp -p "$f" "$f.new" && printf '%s\n' "$s" > "$f.new" && mv -f "$f.new" "$f" && jq '.statusLine' "$f"

Both write a new file in the place of settings.json. If yours is a link, edit the file that it points to instead. And don't
run them in the moment in which a session saves a setting (`/config`, `/model`), or that change is lost.

For `agents` in your own terminal as well, link it into `~/bin` (when a `~/bin/agents` is there already, the line says so
and changes nothing):

    d=${CLAUDE_CONFIG_DIR:-$HOME/.claude}; [ -f "$d/skills/statusline/bin/agents" ] && mkdir -p ~/bin && ln -sT "$d/skills/statusline/bin/agents" ~/bin/agents

Claude Code's status line docs name the `statusLine` key of the user's or a project's settings (that a plugin cannot
supply one: below, "How it was probed"). The same docs say that where managed settings set `allowManagedHooksOnly`, or
`disableAllHooks` is set outside managed settings, only a `statusLine` from managed settings runs: the user's key, and
this line with it, is then not run.

`bash` because the line needs bash (Claude Code runs the command with `/bin/sh -c`, which on Debian and Ubuntu is
dash); the `${...}` form finds the skills folder with `CLAUDE_CONFIG_DIR` set or not; `refreshInterval` 60 s because
the cache countdown is in minutes, and the refresh runs while a session is idle too: without it an idle session runs
the line on its own only when a warm cache or a plan window it last handed ends, so for a session waiting on its
background subagents the ⧉ part would stand still (its status line docs). To turn the line off, remove the key:
turning statusline off in `/plugin` leaves the line on (a known limitation, docs/limitations.md).

## On an API key

Every part but `5h · 7d`: Claude Code hands no plan figures there. `ctx --` until the first reply. The cache part
counts down from 5 minutes, the cache's lifetime there, unless the 1-hour lifetime is set (the kit's README, "Settings
the kit relies on").

## agents

    agents                 subagents of this session (inside Claude Code), else of the latest active one
    agents <id-prefix>     subagents of the session whose id starts with <id-prefix>
    agents -a [HOURS]      subagents active in the last HOURS (default 24), grouped by session
    agents --brief <session.jsonl>
                           one line of running subagents ("sonnet/high ×2 · opus/xhigh"), for the status line

It reads `${CLAUDE_CONFIG_DIR:-$HOME/.claude}/projects`: each subagent's `agent-<id>.meta.json` for what it asked for,
and its transcript's newest reply (`message.model`, `perTurnEffort`) for what it ran on. A subagent is done when its
meta file says `finished`. Claude Code writes that at each end, also when a usage limit or the safety classifier stopped
the subagent (before 2.1.309 it did not always). Otherwise it is running when its transcript changed in the last 15
minutes, else stale (stopped mid-work, usually with its session). 15 minutes: of the gaps between two lines of a
subagent's transcript 0.010% were over 15 minutes and 0.024% over 10 (the author's machine, 2026-12-08), so a live
subagent is rarely shown stale. A subagent silent longer (one long tool call) is shown stale, and left out of the line's
⧉ part, until it writes again; one stopped without a finished mark is shown running for 15 minutes after its last line,
then stale (a known limitation, docs/limitations.md). A control character in a title, a folder, a type or a description
is shown as a blank, and in the line's folder name as `?`.
`--brief` counts the running ones by model family and effort, `?` for what it can't tell, in the order `find` lists
them.

The plugin puts `agents` on the Bash tool's PATH, after the PATH Claude Code has (seen on 2.1.339, below): an `agents`
earlier on PATH (a copy in `~/bin`) comes first. A session that was running when the folder was first installed gets it
after `/reload-plugins` in it, or a restart, as a first-installed mod does (not probed for this plugin).

## Requirements

bash 5 or newer (`EPOCHSECONDS`), `jq` 1.6 or newer, GNU `find` (`-mmin`, `-printf`), and `date -d @`, coreutils' or uutils'; `git` for the branch only (without it the line leaves the branch out). The tests skip without bash 5, `jq`, `git` or
GNU `find`, and the self-test fails on a skip.

## Install, turn off

A plugin folder (the kit's README, "Install, update, remove"): `statusline.sh` at the folder's root, which nothing
types, so only `bin/agents` goes on the Bash tool's PATH. A changed `statusline.sh` shows at the line's next run. Then
the `statusLine` key, once ("The settings key", above). To turn the line off, remove the key. No options.

## How it was probed

On Claude Code 2.1.339, 2026-12-08. Each session ran in a tmux server of its own, started with `env -i` and its own
HOME, `CLAUDE_CONFIG_DIR`, `XDG_CACHE_HOME` and temporary folder in a scratch folder, removed after; the sessions were
not logged in (a status line runs in a session that is not logged in), so no model request was made. The status line
command was a recorder: it saved its stdin, its environment (values that looked secret masked), its folder and its
parent processes, and printed a tag.

- **A plugin's own `statusLine` is not run.** With no `statusLine` in the user's settings, a plugin in the skills folder
  whose `settings.json` held one was listed as on in `/plugin`, and its command never ran, nor after
  `/reload-plugins`. With `--debug`, a plugin `settings.json` holding `statusLine` and `subagentStatusLine` logged
  `Cached plugin settings with keys: subagentStatusLine`: the `statusLine` was dropped. With the user's key and the
  plugin's both set, only the user's ran (not documented; check it after an update).
- **The command's environment.** Claude Code ran it as `/bin/sh -c <command>` (dash there), then bash: `claude -> sh ->
  bash`, in the session's folder, with the session's PATH, which did not hold the plugin's `bin/`, and no
  `CLAUDE_PLUGIN_ROOT`; it had `CLAUDE_CONFIG_DIR` (when set), `CLAUDE_PROJECT_DIR`, `CLAUDE_CODE_SESSION_ID`,
  `CLAUDE_PID` and `HOME`, among others.
- **A changed key in a running session.** A new command ran 1.0 s after settings.json was written, with no restart and
  no `/reload-plugins`; `refreshInterval` changed from 5 to 2 took effect 3.3 s after the write (then every 2.0 s); the
  key removed: no run after it, and the row was gone.
- **The command form.** `bash "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/..."` found the file with `CLAUDE_CONFIG_DIR` set,
  and with it unset and the config at `$HOME/.claude`.
- **A plugin with no hooks, skills or commands is loaded, with its `bin/`.** The probed folder held
  `.claude-plugin/plugin.json`, a line script and `bin/agents`. In bash mode (`!`) `command -v agents` named
  `<config>/skills/statusline/bin/agents`, and `agents` listed the session's subagents. `claude plugin validate` passed
  with warnings (no author, and that Claude's web app refuses a plugin with files in its `bin/` folder, as for the
  kit's other tools).
- **A swapped folder in a running session.** The folder swapped, by two
  renames, for one whose line ended in a marker: the marker showed at the next refresh, within 6 s at a refresh of 5.
- **What a session hands at its start, not logged in.** No `rate_limits`, no `prompt_cache`; `cost.total_cost_usd`,
  `effort.level`, `model.display_name` and `context_window.context_window_size` present, `used_percentage` null, so the
  line shows `ctx --`.
- **Cost** (timed again 2026-12-08, after these probes, by a harness, not in Claude Code: 30 runs each, one at a time,
  each by `/bin/sh -c` as Claude Code runs the command, but started with `env -i` and a scratch HOME; medians, on a
  busy machine). On an input with every part the line shows but the ⚡ and the 7d reset time (the folder a git work tree
  on a branch, 5h at 85% with its reset time, and a `transcript_path` whose session has three running made-up
  subagents), the line took 20.5 ms a run, most of it its `agents` call. The same input without `transcript_path`, so
  with no `agents` call: 5.8 ms.
- Not checked: a real API key's input after a reply (`rate_limits`, `prompt_cache`), from the docs only; macOS.

More live checks, on Claude Code 2.1.339, 2026-12-08, by the same method:

- **The kit's folder, with commands that set and remove the key** (not word for word those under "The settings key",
  which `tests/test_statusline.py` runs). The folder copied into a throwaway config's `skills/`; the check of the key
  printed `null`, the set command printed the new key. A session started then, in a folder `proj` of a git
  repository on a branch of its own, not logged in, showed `<top folder>/…/<run>/proj (<branch>) │ Haiku 5.5 medium │
  ctx --`. The undo, run while that session ran, took the row away within 4 s; the set command, run again, brought it
  back within 4 s.
- **`agents` in bash mode.** `!type -a agents` named only `<config>/skills/statusline/bin/agents` (the scratch HOME has
  no `bin/`), and `${PATH##*:}` was that plugin's `bin`: the plugin's `bin/` comes last on the PATH.
- **The model's Bash tool finds `agents`.** One `claude -p` run, on Haiku, with the folder in a throwaway config's
  `skills/`, its tools limited to Bash and that one command allowed: the session listed `statusline@skills-dir`, and the
  model's `type -a agents` printed an `agents` the user's own PATH holds first (`~/bin`), then
  `<config>/skills/statusline/bin/agents`: the plugin's `bin/` is on the Bash tool's PATH, after the PATH the session
  was started with. Not run: a session that was running when the folder was first installed, then `/reload-plugins` in
  it.

## Tests

`tests/test_statusline.py`: the line on made-up input with its clock pinned (each part, each part left out, the
colours at 69, 70, 89 and 90, the account's label with a control character or too long, input that is not JSON), the
line run as this README's key runs it, and its commands for the key run in a temporary HOME (check, set, undo,
the `agents` link). `tests/test_agents.py`: `agents` on sessions built in a temporary config folder from the structure
Claude Code writes, every id made up (`--brief`'s counting and what it skips, a session by its id's prefix, the
session it runs in, `-a`, `--help`, the errors).

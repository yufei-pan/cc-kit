# push-guard

Claude Code asks before a `git push` that forces, deletes, mirrors or skips the pre-push hook (`--no-verify`, `-c
core.hooksPath`); every other push runs, however it is chained with other commands. A command that mentions push and
that bash itself can't read (a quote never closed) is refused, with a word to fix it.

It is there for accidents: it knows the spellings that agents use, and passes odd ones and a push in text that another
shell runs ("What it doesn't see").

## Why

Permission rules match a command's text: `Bash(git push -f*)` misses `git -C dir push --force`, and a rule's `*` matches
past `;` and `&&`, so a plain push followed by `cut -f4` or `git branch -d` asks. Where push-guard replaced such rules,
every prompt they had given for a git push was a false match of that kind (one waited six hours for an answer), while a
force push spelled `git -C <dir> push --force-with-lease=...` met none of them and went through.

## How it reads a command

It reads the command of every Bash call and every Monitor call that holds the letters `push` somewhere (the hook's line
passes every other one at once, below). A background monitor runs a shell command too; a monitor of a WebSocket has no
command, and passes. Other shell tools are not read: the PowerShell tool (a preview; as of 2.1.336 off on Linux and
macOS unless `CLAUDE_CODE_USE_POWERSHELL_TOOL` turns it on) is outside it.

`shfmt` (see the kit's `docs/deps.md`) parses the command as bash does, so every simple command in it is read, after
`;`, `&&` or `|`, in subshells, functions, loops, `$(...)` and backquotes, each word after quote removal; and a commit
message, a comment or a here-document that only speaks of a force push is not.

In each simple command, the words behind a word `push` are looked up, whatever program stands before it: `git` with any
of its own options (`git -C dir push`, `git --git-dir dir push`), a variable that holds a git (`G="git -C dir"; $G
push`), a function of the command's that runs git (`g() { git "$@"; }; g push -f`). It asks when a word behind `push`

- forces: `-f`, `--force`, `--force-with-lease`, or a word that starts with `+`;
- deletes: `-d`, `--delete`, `--prune`, or a word that starts with `:` (a lone `:` is a matching push, and passes);
- mirrors: `--mirror`;
- skips the pre-push hook, so a check there (a leak check, say) does not run: `--no-verify`;

and when a `core.hooksPath=...` stands before that `push` (`git -c core.hooksPath=... push`), whatever its value: git
then takes the push's hooks from that folder. Short options may be bunched (`-uf`). The text that a `sh -c '...'` or
`bash -c '...'` in the command runs is read the same way, however the shell's flags stand around `-c` (`-ec`, `-ce`,
`-c -x`, `-c --`).

When shfmt can't parse a command that holds `push`, push-guard has bash read it too (`bash -n`, which runs nothing).
When bash can't read it either (an unclosed quote, say), the call is refused, and the agent is told to write it so that
bash can read it (often a quote is at fault): a person could only say no to it, and such questions had waited 30 to 97
minutes for one. (In a session whose shell is zsh, that is also what a push in zsh syntax that bash can't read gets.)
When bash can read it, push-guard asks, and so it does for the text of a `sh -c` that shfmt can't parse.

It also asks when it fails itself: shfmt isn't installed, or takes over 5 s (half the hook's 10 s timeout), or the
hook's input is not what it knows. The reason names the fault.

It asks on a few commands that force nothing, one prompt being the cost: another program's `push` with such a word (any
bare word `push` counts, a search pattern or a file's name too: `git stash push -f`, `docker compose push -d`,
`find . -name push -delete`), a word that git takes as `-o`'s value or, after `--`, as a refspec, `--no-verify` before a
later `--verify`, and a `core.hooksPath` that names the usual folder.

On the author's machine push-guard asks about once for every 230 commands that run a git push, and refuses fewer. The
answer comes from Claude Code's own permission dialog, which shows push-guard's reason; it appears in auto mode too (seen
on 2.1.336) and over an allow rule such as `Bash(git push *)` (probed on 2.1.326).

## The hook's command line

`hooks/hooks.json` runs not the bare script but one `sh -c` line around it, with a 10 s timeout: twice push-guard's own
5 s limit for its parse, so a slow parse reaches that limit (and asks) before Claude Code ends the hook (which lets the
call through), while a call took a median of 33 ms and at most 210 ms in a sample run at a load of 145, and the slowest
parse of a real command took 856 ms at a load of 218 (below); Claude Code's default, 600 s for a command hook (its docs,
"Hooks", "Common fields"), would hold a hung call that long.

    sh -c 'inp=$(cat); case $inp in *push*) ;; *) exit 0;; esac; if ans=$(printf %s "$inp" | "$2"/bin/push-guard hook); then printf %s "$ans"; else printf %s "$1"; fi' push-guard '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"ask","permissionDecisionReason":"push-guard did not run, so a command that mentions push is not checked: it waits for your OK."}}' "${CLAUDE_PLUGIN_ROOT}"

An input that does not hold the letters `push` passes at once, before Python and shfmt start: on the author's machine
fewer than 2 in 100 Bash calls hold them. For the others a call went from a median of 57 ms to 2 ms (at a load of 116),
and on a stalled machine they no longer wait: the hook had held up calls without a push for 11 to 19 s. What it gives up
is a push not spelled in one piece ("What it doesn't see", below); none of the real commands tried without `push` had asked.

The plugin's folder is the line's last argument, `"${CLAUDE_PLUGIN_ROOT}"`, outside the quoted script, which reads it
as `$2`. Claude Code 2.1.336 passes the line to the shell unchanged and the folder as the exported variable
`CLAUDE_PLUGIN_ROOT`, so any path works. Its docs say the variable may also be put into the line as text; read that
way, a single quote or a space in the path stays inside its own double quotes, but a `"` or a trailing `\` in the path
makes the line a syntax error, and every Bash call is then refused until the folder moves, while a `$` or a backquote
makes the line look for the script in another folder, so only the fallback below runs and asks on any call whose text
mentions push. Claude Code runs the line with the machine's `sh`, and the line's own `sh -c` is the machine's `sh` too
(dash on Debian and Ubuntu, bash on many others).

When push-guard exits 0, its answer (its output, or none) is the answer. When it fails as a process (the file missing
or not executable, python3 gone, a non-zero exit, a signal), whatever it wrote is dropped, and the line asks, with a
reason that says push-guard did not run; its exit status is never passed on (an exit 2 would block the call). Why: a hook
that fails lets the call through as if it were not installed, so with push-guard unable to run, a force push would run
with no check at all. The line reads the input's literal text, so a folder or path holding `push` asks too while the
script can't run. It can't catch its own failure: `sh` missing, or Claude Code ending the whole line at its timeout, lets the
call through unasked; and a `bin/push-guard` emptied by hand exits 0 with no answer, so every call passes. `"onFailure":
"block"` would refuse every Bash call in every session until the hook is repaired, so it is not used. These are a known
limitation (the kit's `docs/limitations.md`).

Removing the tool turns it off in running sessions too, at once: with its folder or link gone, Claude Code runs no line at all,
and a force push goes through unasked (seen on 2.1.358).

A call takes a median of 33 ms (at most 210 ms) when the script runs directly and 41 ms (at most 130 ms) through the
line: 200 calls each, one at a time, on real commands, on the author's machine on 2026-11-17 at a 1-minute load of 145.
The slowest parse of a real command, 32 parsed at a time at a load of 218, took 856 ms (`BUDGET_S` in `bin/push-guard`).

## What it doesn't see

It looks words up as they are written. So these pass (the kit's `docs/limitations.md` has the entry):

- **A push in text that another shell runs**: `ssh host 'git push -f'` in quotes (without them it asks), `eval '...'`,
  a here-document or a pipe into a shell, `zsh -c '...'`, `$SHELL -c`, `su -c`, `env -S`, `flock -c`, `watch`, `git
  submodule foreach '...'`.
- **What the command's own words don't hold**: a push run by a script, another program or a git alias, an option or a
  refspec in a variable (`F=-f; git push $F`) or made by a `$(...)`, a whole command in a variable (`eval "$C"`), a
  mirror or force push that git's config alone makes, a pre-push hook turned off by config or by a hook manager's
  switch (`HUSKY=0 git push`).

Odd spellings pass too, a push not spelled in one piece among them: the entry's last point lists them.

push-guard once had readers for much of this. They were three quarters of its code, and none of them ever asked about a
real command.

## Install, turn off

A plugin folder (the kit's README, "Install, update, remove"); it needs `shfmt` 3.6 or newer (with an older one, such as
Ubuntu 22.04's 3.4.3, which has no `--to-json`, every command that mentions push asks). Turn it off in `/plugin`, or with
`claude plugin disable push-guard@skills-dir`. No options.

## Tests

`tests/test_push_guard.py`: what asks, what is refused and what passes; forms run in real bash with a stub `git` that
logs what bash made of them; what skips the pre-push hook, run by real git as a dry run, from a throwaway repo whose
hook logs whether it ran; the hook's input and output, a Monitor call's too; the command line; and the hook line from
hooks.json, run by sh, bash and dash with the script made to fail in eight ways, under a folder whose path holds a quote
and spaces. They need shfmt, bash and git, and sh and dash for the line (a missing shell is a skip, and a skip fails the
self-test).

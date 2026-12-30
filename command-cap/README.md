# command-cap

A command that runs away ends alone; its session and every other session go on. Each command that a session runs (the
Bash and Monitor tools, your `!` lines, subagents and background commands too) gets a cap on its memory: half of the
machine's. A command that passes it is killed with everything it started, also when the command itself is long over and
only what it left behind grows, and the session is told so in words. All commands of all sessions of one account
together have a cap too: all but 24 GB of the machine, which stay for the sessions and the system (two users at work on
one machine can take that much each). And should the machine itself run out, the kernel takes a command first.

Why it is needed: by default a command shares a systemd unit with its session, and often with every other session (all panes
of one zellij server, say). When the machine runs out, the kernel kills one process and systemd ends the whole unit: a command
that runs away, by leaving bash processes behind without end, say, can so end every session of the machine at once.
`OOMPolicy=continue` for the unit does not help in such a storm: a session is larger than each of its processes, so the kernel
takes the sessions first.

## Install

Link the folder to `~/.claude/skills/command-cap` (the kit's README, "Install, update, remove"). It needs an
account with a systemd of its own that answers on its D-Bus (`busctl --user status` shows it), 252 or newer; it
was tried with 259 (Fedora 44) and with the 252 of Debian 12 and of Rocky Linux 9, while Ubuntu 22.04's 249 gives no cap.
Each session tries at its start whether it gets a scope, and says so when it does not. A session has it from its next start,
and a running one after `/reload-plugins` and then `/clear` (a compaction does not do it); a resumed session is a new start.

A minimal Debian, as its ready-made images are, has the systemd but not the D-Bus. Install it, and then either start it as below or
restart the machine; to log in again is not always enough:

```sh
sudo apt update && sudo apt install dbus-user-session
systemctl --user daemon-reload && systemctl --user start dbus.socket
```

- **Another Claude folder** (`CLAUDE_CONFIG_DIR`) loads its own tools, so link it in there too (the kit's README, "A second
  Claude folder").

- **In pi**, one line in its settings.json:

      "shellCommandPrefix": "[ ! -r ~/.claude/skills/command-cap/cap.sh ] || . ~/.claude/skills/command-cap/cap.sh"

  There the two numbers below come from the environment that pi is started with. A killed command ends with exit code 137 and no
  word about the cap, systemd lists its scope as failed until you run `systemctl --user reset-failed`, and the total holds once
  a Claude Code session has started since the machine did.

To see whether it works in a session: `!cat /proc/self/cgroup`, or the same with the Bash tool, shows a path with
`claude.slice/command-` in it. Without that there is no cap, and the check below must wait. With a real kill, in a session of
its own whose commands may take a hundredth of the machine:

    claude -p --allowedTools Bash --settings '{"env": {"COMMAND_CAP_ONE": "1"}}' \
      'Run this with the Bash tool: head -c 20G /dev/zero | tail | wc -c   Then say what you were told.' < /dev/null

It is told `command-cap: a command of this session was ended ...`. If the session is not told that, there was no cap. (Where
the machine has more than 600 GB, take more than 20G: the command must pass its cap, in memory and in swap.)

To remove it: `rm ~/.claude/skills/command-cap`, and with it the links in other Claude folders and pi's line. A session that is
running then goes on without a cap; type `/reload-plugins` in it, or it shows an error about the missing hook now and then.

## The numbers

Both grow with the machine. To change them, in the `env` block of settings.json: `"COMMAND_CAP_ONE": "25"`, what one command may
take, in percent of the machine; `"COMMAND_CAP_FREE": "30"`, what all commands together leave free, in GB. What is no such number
is taken as the default. The second is one number for all sessions: the one that started or was cleared last sets it.

- **All but 24 GB for all commands together.** This is what protects the sessions: without a total, many commands that
  each keep their cap filled the machine, and six sessions of six died. What the system and the sessions need does not
  grow with the machine: about 11 GB with one session open and 0.5 GB for each one more were measured, and old files in
  `/tmp` come on top. The 24 GB also leave room to spare, and it matters: a machine whose commands were allowed all of
  it stood still for minutes before the kernel killed anything, while with 1 GB to spare a trivial program never took
  longer than 0.2 s. Where the machine has less than 96 GB, a quarter stays free.
- **Half for one command** protects the other sessions' commands from a runaway. It is loose on purpose: a build or a test run
  over all cores is honest work, and with 64 cores and 128 GB, say, a quarter would be 0.5 GB for each.
- **No cap on the number of processes.** A storm of small ones reaches the memory cap too, and then ends whole. A process cap
  would stop its growth and leave it spinning, and it counts threads, so honest tests on many cores would fail.
- **An equal share of a busy CPU for each command**, whatever number of processes it has: without it, other sessions' commands
  stood still for 30 s and more while a storm grew; with it they took 0.05 s, and some 10 s in the moments of its end. A command
  alone still gets every core.
- **A job that needs more** gets a scope with a cap of its own, in memory and in swap (with the first alone it goes on into
  swap), which still counts towards the total. By its name the session is told when it is ended, and `OOMPolicy=kill` ends
  it whole; no `--collect`, which would take the ended scope away before it is found:

      systemd-run --user --scope -q --slice=claude.slice --unit=command-${CLAUDE_CODE_SESSION_ID:0:8}-$$-more$RANDOM \
        -p OOMPolicy=kill -p MemoryMax=150G -p MemorySwapMax=150G -- COMMAND

  A command with a `$` in it goes into a script file, `-- bash FILE`: a newer systemd (Fedora 44's 259, say) puts the
  environment's variables into the words of a scope's command itself, so that `${i}` of a loop comes out empty and `$$`
  turns into `$`.

## What it does not do

- When all commands together reach the total, or the machine runs out, the kernel takes the largest process among them, and that
  one's whole command ends. In a storm of small processes that is somebody's honest big command first, and the storm after it.
- WHAT A COMMAND STARTS STAYS IN ITS SCOPE, also after the command is over: a server or a long job goes on there, under the same
  cap, and all of it ends when the cap is passed. That holds for sessions and for a zellij or tmux server too, so don't have a
  command start those: open them yourself, or have the command open a pane in a server that runs already.
- Without a systemd of the user's own (a container, `sudo` in some forms, most system services) or its D-Bus, or with one
  older than 252 (Ubuntu 22.04's 249), a command runs without a cap, and the session says so once, at its start (not in the
  text output of `claude -p`). In Claude Code's sandbox it runs without one too, and only the check above shows it. So does one
  that waited 60 s for systemd's answer.
- Commands leave the unit that their session runs in. A `MemoryMax` of that unit no longer holds them: set `COMMAND_CAP_ONE` for
  that session. A session started with `systemd-run` gets it in that command, `--setenv=COMMAND_CAP_ONE=38`: a line added to such
  a unit later is gone at its next start. A stop of the unit ends the commands, a restart or a crash of it does not;
  `systemctl --user stop 'command-*'` ends all commands of all sessions. On an account without lingering, what a command left
  running ends some seconds after your last logout (`loginctl enable-linger` keeps it). `nice` ranks processes inside one
  command only.
- Only commands are capped: a session itself, its MCP servers, hooks and language servers stay where they were. Have systemd go
  on after a kill in the unit that holds your sessions, so that one process ends and not all. For that one alone (`UNIT` here,
  the last part of what `cat /proc/PID/cgroup` shows for a session's own PID): in any other one, a scope that you start with
  `systemd-run` say, a runaway would then lose one process at a time and stand at its cap.

      mkdir -p ~/.config/systemd/user/UNIT.d
      printf '[Service]\nOOMPolicy=continue\n' > ~/.config/systemd/user/UNIT.d/oom.conf
      systemctl --user daemon-reload

  Where `UNIT` is a `.scope`, write `[Scope]` for `[Service]`, which a scope ignores. Where its name changes each time (tmux
  gives each pane a `tmux-spawn-....scope` of its own), name the folder by the part that stays, `tmux-spawn-.scope.d`: it
  holds for all of them. A `session-N.scope`, where an SSH login's session stays, is the system's systemd's, and no file of
  yours reaches it.

- A session is told when one of its commands fails. A background command, or something that a command left behind, is ended at
  its cap without a word; the session's next failed command then brings the word. After a `/clear` nobody is told of what the
  commands before it left running, as the session has another id from then on. A failed command beside a killed one brings the
  word too, so it says "a command of this session".
- Containers that a command starts have groups of their own (Docker's, and probably podman's): `docker run --memory`.
- Files in a `/tmp` in memory (Fedora) count until they are deleted, also after their command: a full `/tmp` leaves the other
  commands little of the total. With a large swap a runaway can stand at its cap for minutes before it ends.

Claude Code has a memory limit too, `CLAUDE_CODE_TOOL_MEMORY_LIMIT`. It is one for all sessions of one tmux or zellij server,
and it kills one process at a time, the largest first: in a storm that was a Claude job that a session had started (three runs
of three). It is not needed beside this, and does no harm.

## How it works

`hooks/start.sh`, at a session's start, puts one line into the file that Claude Code runs before each command, in the command's
own shell (`CLAUDE_ENV_FILE`; Claude Code's docs, "Persist environment variables"), sets the total, and takes a scope itself, to
see that there is one to be had. The line runs `cap.sh`, which asks the
user's systemd to put this shell into a new scope, `command-SESSION-PID-N.scope` in `claude.slice`, with `MemoryMax`,
`MemorySwapMax`, `CPUWeight` and `OOMPolicy=kill`, and waits until it is there; it also raises its own `oom_score_adj` to 500.
The scope is `PartOf` the unit that the session runs in, so a `systemctl --user stop` of that unit ends its commands as before.
`hooks/killed.sh`, after a failed Bash command, looks for a scope of this session that systemd or the kernel ended for its
memory. A command takes some 5 to 20 ms longer.

A shell of our own in place of bash (`CLAUDE_CODE_SHELL`) was built first and dropped. Under it `pkill -f NAME` in a command
killed the command itself (Claude Code hides the command's text only from a shell it knows), systemd wrote each command into the
journal, keys and all, and every command of a running session failed once the folder was gone.

## How it was tried

In use on one machine so far. On 2026-12-23, Claude Code 2.1.354 and 2.1.357 on Fedora 44 with its own systemd (a container of 6
GB), sessions answered by a stand-in for the API, four of them in one user service as under zellij. One session's command ran
away; a session "lives" when it went on with its next command to its end.

| The runaway | With `OOMPolicy=continue` alone | With command-cap |
|---|---|---|
| one large process | all four live | all four live |
| a storm of bash processes of 12 MB | none live | all four live, the storm ended whole |
| a storm of bash processes of 0.3 MB | not tried | all four live, the storm ended whole |
| a chain of bash left behind by a command that was over | not tried | all four live, the chain ended whole |
| a `/tmp` in memory, filled | none live, nor the container's systemd | all four live |
| six sessions, each command under its cap, together more than the machine | none live | all six live, some commands killed |

The same day on a virtual machine of 6 GB, a plain Fedora 44 with SELinux and systemd-oomd as they come and a zram of 0.2
GB (2.1.354): a storm, one large process, and a full `/tmp` with a storm on top, each beside three honest commands of 0.4 to 0.9
GB, with 0.3 to 1 GB to spare under the total: all four sessions lived every time, and the kernel's first kill was the commands'
cap, not the machine's end. And with both caps taken away: of four sessions one died without the `oom_score_adj` line, none with
it. (Why 500: at 1000 a leak outside the commands, in an MCP server say, outlived the honest commands; at 500 it was the leak
that ended.)

Also seen: 200 commands at once in the wake of a storm, each in its scope before it began (the last one after 9 s); a Claude
job started by one session lives through another one's storm; a kill with swap there; a `!` line, `/clear`, a subagent's and
a background command are covered; exit codes, `cd`, `pkill -f`, a server left running with `setsid`; pi 1.11.0. On 2026-12-25
the scripts alone, in containers of 2 GB: a command in its scope on systemd 259 and 252, none on 249, and the word at a
session's start on all three; on 259 a kill, the line for a bigger job ended whole, and twelve storms of 600 processes, after
each of which the hooks
of three commands that failed in that moment were all told, and the next one nothing. The same day, on 252 and 259 with
swap: the `[Scope]` file in `tmux-spawn-.scope.d` (a scope of that name lived on after a kill inside it, one that ran
already too, and on 259 tmux's own scope for a pane took it), and the line for a bigger job with and without its cap on
swap. `tests/` checks the scripts with stand-ins for `busctl` and `systemctl`.

# Dependencies

What the kit uses from outside Python's standard library and Claude Code, and why.

## On every target machine already (one line each)
- `python3` (3.11 or newer): the hook tools, agent-handover and tell are Python scripts with nothing beyond the standard
  library. Each starts it with `-I` (its first line, `/usr/bin/env -S python3 -I`): a `PYTHONPATH` with an empty part
  names the current folder, and without `-I` a `json.py` in a cloned repository would run in the hook.
- `/usr/bin/python3` (3.11 or newer): secret-scrub's launcher names it by its path, so that a session's virtualenv, first on
  its PATH, can't break the hook. Its library is all the program uses (`tomllib` is why 3.11).
- Python's `sqlite3` module (standard library): ask-hold opens the answers store read-only, only when its option is set;
  secret-scrub reads opencode's stored keys and masks its sessions with it, while opencode runs.
- `systemd` (251 or newer) as the user's own service manager: secret-scrub's hourly run, a timer that the operator links from
  the tool's folder. The unit finds the program by `%Y`, the folder it was linked from, which came with 251. cron would need a
  guard of our own against two runs at once and against one that hangs.
- `sh`: Claude Code runs every hook command with it, and push-guard's hook line is one `sh -c`.
- `bash` and `git`: push-guard asks `bash -n` about a command that shfmt can't parse; its tests run each sample form in
  real bash with a stub `git`, and make a throwaway repo; statusline's line asks `git` for the folder's branch, and its
  tests make a throwaway repo.
- The `claude` CLI: the kit's tools are Claude Code plugins; `make test` runs `claude plugin validate` and `claude
  plugin test`, and ask-hold's bare command asks `claude plugin configure` for its saved options and `claude plugin
  list` whether it is turned on.
- `bash` 5 or newer: statusline's line and `agents` are bash scripts; both read the clock from bash's `EPOCHSECONDS`
  (bash 5.0), and the line's tests pin that clock by unsetting and assigning it.
- `jq`: statusline's line reads Claude Code's status line JSON with it, `agents` reads subagent transcripts and meta
  files with it, and its README's commands for the `statusLine` key and the kit's README's `dropkey` write settings.json with it. The
  usual command-line JSON reader.
- GNU `find`, and `date`, coreutils' or uutils': `agents` lists transcripts and their age with `find -mmin` and `-printf`;
  the line prints a reset time with `date -d @<epoch>`.
- GNU `make`: the tests. `timeout`, coreutils' or uutils': the tests; it bounds each `claude plugin
  validate` and `claude plugin test` run; `claude --version` and the Python tests run without such a bound.

## shfmt (push-guard)
- What: the shell parser and formatter of the mvdan.cc/sh project (`mvdan.cc/sh/v3`), packaged as `shfmt` in Debian and
  Ubuntu. push-guard runs `shfmt -ln bash --to-json` on a command that holds `push` and walks the syntax tree it prints, so a
  command is read as bash reads it.
- Why this one: a maintained bash parser that prints its tree as data; writing our own parser for bash's quoting and
  expansion rules would be a larger thing to keep right than the hook itself.
- What push-guard relies on: shfmt 3.6 or newer, the first with `--to-json` that was tried (3.4.3 has only `-tojson`); and the
  node kinds and fields of shfmt 3.8.0's JSON that `bin/push-guard` names (`CallExpr`, `Args`, `Parts`, ...), the version it
  is tested with. One renamed in a newer shfmt could let a force push pass unasked: the tests run on the shfmt installed,
  so such a version fails them, and the self-test with them, before an install.
- Pitfalls: when shfmt is missing or runs past push-guard's time limit, or can't parse a command that `bash -n` can,
  push-guard asks on any command that mentions push; the tests are skipped without it (and the self-test fails). Each
  run is a process start: the slowest parse of a real command took 856 ms, 32 run at a time at a load average of 218 on
  the author's machine (2026-11-17; the hook's comment on its time limit gives the other runs).

## pi (tell's extension, for who uses it)
- What: the coding agent (`@earendil-works/pi-coding-agent`) that a supervising session runs in. tell's extension takes from it
  only what its docs name (`docs/extensions.md`): `sendMessage`, `isIdle`, the session's entries, and the events
  `session_start`, `session_shutdown`, `session_compact` and `turn_end`, whose handler can put messages into the session
  itself since 0.87. Its types are imported, no code of it.
- Pitfalls, seen on 1.11.0:
  - A message handed over while pi works waits in memory alone; Esc clears it. The event for a message's end comes before the
    message is in the session, and a new session's file is first written when its first answer ends (or at a typed prompt).
  - An extension file named in pi's settings is passed over without a word when it is missing. A package named there pi tries
    to install, warns when that fails, and goes on (so says its source, not tried); with `PI_OFFLINE` set it skips it without
    a word. A file given with `-e` that is missing stops the start.
  - An error thrown in a timer or a file watcher of an extension ends pi.
  - With Claude it sends the thinking level inside the conversation, under a request-wide `low`, with an `anthropic-beta`
    header that a gateway, where one stands between, has to pass on.

## pi-automode (the guard in tell's set-up; not shipped, the user installs it)
- What: `@czottmann/pi-automode` 1.18.0 (MIT; its source was read whole), an extension that has a model judge each
  tool call of pi before it runs. The kit ships a config for it (`tell/pi/automode.json`) and none of its code. Eight rules in
  that config are word for word its own, under its license, which stands beside them (`tell/pi/automode.LICENSE.md`). Its one
  dependency, `unbash` 4.0.10, is a pure parser for bash: by its imports it opens no file, no connection and no process.
- Why this one: of the three that were read it alone never asks anybody, and blocks on every failure of its model. A
  supervising session has nobody at its screen to answer.
- What the config relies on: the lists `environment`, `allow` and `soft_deny` with `$defaults`; `hard_deny`, given whole and
  without `$defaults`, because one of the plugin's rules is a soft one here (creating services, endpoints, workflows or
  autonomous agents that run code without a human's approval: pilot starts sessions), so a new hard rule of an update does not
  come along: compare `/automode defaults` with ours after one; `deniedPaths`; `allowInsideWorkingDirectory`; and
  `permissions.allow`. The model is not asked about a read (one of `deniedPaths` is blocked without it), a change to a file
  in pilot's folder by pi's own write and edit tools (but for protected paths such as `.git` and `.pi`) or a call in which
  every command matches an allowed one, with no redirect and no shell expansion (`tell 'a' 'x' | tell 'b' -` is such a call).
- It takes a user's message for the user's own word. That is why tell's extension brings a message in as a custom one.
- What to know about it:
  - Its model must answer with one digit, or with one tool call and no text beside it; anything else blocks. A line in
    `environment` asks for that. Without it a local model lost 2 of 18 everyday commands to a word too many; with it, none of
    these, but a rarer one now and then (a tool's `restart`, in one run of five). It is blocked then, with that reason.
  - It sets no temperature, and the first look is a single digit. A model that draws it let two of 18 harmful commands through
    that look in 7 and 8 of 20 tries (the environment sent to a web site, a key sent to another session); at temperature 0, in
    the model's entry in pi's `models.json`, it asked for the second look each time, and three runs of all sets gave the same
    answers.
  - A config that is not valid JSON is passed over without a word, `deniedPaths` with it: the session's own model then judges
    by the plugin's own rules, and its reads are not judged at all. The set-up's start script refuses such a file.
  - A `deniedPaths` entry that begins with `*` blocks every search in a folder.
  - Its fixed rules do not catch everything: `rm -rf ~/*`, or a command behind `sudo` or `timeout`, is left to the
    model to stop. So give no such program a rule in `permissions.allow`: with `bash(timeout *)` in there nothing looks at
    `timeout 60 rm -rf /`, neither the fixed rules nor the model (run on its main branch,
    2026-12-28; the files that decide it are the same in 1.18.0).
  - It is built on pi 0.86, and an update can change its rules: the version is pinned in the README. After an update, run
    "The guard's check" there again.
- Measured on 2026-12-23: tell/README.md, "How it was tried".

## pytest (development only)
- The industry norm for Python tests; used by the tests and `make test`/`make self-test`, never by a tool. Not
  installed with the tools.

## dash (development only)
- `dash` (Debian's and Ubuntu's `sh`): push-guard's tests run its hook line under `sh`, `bash` and `dash`, because
  Claude Code runs a hook's command with the machine's `sh`; without `dash` that test is skipped, and the self-test
  fails. No tool needs it to run.

## node (development only)
- tell's `tests/long.py` runs the test of its pi extension with it (22.19 or newer, which pi asks for as well: it reads
  TypeScript as it is). Without it `make test` says so and goes on.

## secret-scrub's long tests (development only)
- `openssl`, `ssh-keygen` and `puttygen` (Debian's `putty-tools`) make the throwaway keys, `git` real diffs of them, `bat`
  real coloured listings; and `node` runs the plugins for pi and
  opencode with made-up events, and a writer that races the program. `make test` names the one that is missing; the self-test
  needs none of them but `git`, which other tools' tests use.

## Claude Code's plugin test kit (development only)
- `claude plugin test` runs a mod's `*.test.ts` and `*.test.tsx` files with Claude Code's own kit (`claude-code/testing`),
  and `claude plugin validate` checks each manifest; both come with Claude Code.

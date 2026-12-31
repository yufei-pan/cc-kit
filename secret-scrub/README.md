# secret-scrub

Keeps access tokens and passwords out of what a coding agent reads and out of the sessions it stores. Three parts, one
program, `claude-scrub` (Claude Code keeps plugin names that start with `claude-` for itself, so the plugin has another):

- **The hook** masks the result of a tool call (Bash, Read, an MCP server's, a subagent's too) before Claude sees it. A
  secret becomes `[REDACTED:<rule>]`, or `[REDACTED:known:<folder>/<file>]` for one of your own stored keys; one of many
  lines leaves empty lines behind it, so that the line numbers after it stay right. It also refuses an edit that would write
  such a marker into a file, over the real key. A small mod beside it (`hooks/register.ts`) masks what a hook can't: the
  output of a call that fails, a file or an MCP server's resource named with `@`, a file that changed on disk, a selection in
  an IDE, what your own hooks tell Claude, a Monitor's or a background agent's message, and the
  output of a command you type with `!`. What you type yourself, in a prompt or as the answer to a question, stays as you
  typed it.
- **The run**, once an hour, masks what is stored already: the sessions, logs and histories of Claude Code, opencode and pi.
- **`claude-scrub check PATH...`** says whether a file holds a secret, for a look before you publish.

It is built against accidents, such as a `cat .env`. It is no wall: an agent that wants a key can read it another way, and
some shapes show ("What still shows", below). What reached the model unmasked is masked in the stored copy only, so change a
key that got out. Nothing leaves your machine, and no output of the program holds a secret that it knows.

## Install

Needs Linux, Python 3.11 or later at `/usr/bin/python3` (see `/usr/bin/python3 --version`: with an older one the hook
passes everything through and tells the model nothing) and, for the hourly run, systemd 251 or later. No root: it reads your
keys and cleans your sessions. Where your Claude folder is another (`CLAUDE_CONFIG_DIR`), put it in place of `~/.claude` in
the paths you type, and see "Another Claude folder".

1. **The hook:** if you have a folder `~/keys`, look into it first. The hook reads it from its first call on, and takes each line
   of 8 or more characters in it for a secret, and in a comment the word behind `key:` or `password:`. So keep nothing else
   there, no copy of a script or a config: its words would be masked everywhere, in your old sessions too. Then link the folder
   to `~/.claude/skills/secret-scrub` (the kit's README, "Install, update, remove"). New sessions have it; in one that is
   running, type `/reload-plugins`. To see it work, put a made-up `ghp_` and 36 letters and digits into a file and have the
   agent run `cat FILE`, then `cat FILE; false`. Then put the same into a second file that the agent has not read, and name that
   one with `@` (for a file that it has read, Claude Code sends nothing again). It gets a mask each time. The last two are the
   mod's; look again after an update of Claude Code, as one that no longer loads the mod says so in its debug log alone.
2. **The list of your own key files.** It has to be there, with a comment in it when there is nothing to name; a list that
   holds something is left as it is:

       f=~/.config/claude-scrub/sources; mkdir -p "${f%/*}"
       [ -s "$f" ] || (umask 077; echo '# my key files, one a line' > "$f")

   Then name your files in it: "Your own files", below.
3. **A look first.** This writes nothing, names each secret source it read with the number of values found in it, and shows
   what it would mask:

       ~/.claude/skills/secret-scrub/bin/claude-scrub --dry-run

   It reads all that is stored: about 2.5 minutes of CPU a GB on the author's machine, on every core.
4. **The hourly run**, by your own systemd. The links point into the folder, so an updated folder is what runs. The last line
   keeps it running while you are logged out:

       s=~/.claude/skills/secret-scrub/systemd
       systemctl --user link "$s/claude-scrub.service"
       systemctl --user enable --now "$s/claude-scrub.timer"
       loginctl enable-linger

   `systemctl --user start claude-scrub.service` runs it now, and `journalctl --user-unit claude-scrub.service` shows what
   each run did. Where that shows nothing (no journal on disk and an account that may not read the system's), run
   `claude-scrub` in a terminal.
5. **pi and opencode**, if you use them: below.

To type `claude-scrub` in a terminal, link `bin/claude-scrub` into a folder on your PATH; Claude's Bash tool finds it already.

**To remove it:** end your sessions first: one that goes on running masks nothing once the tool's link is gone. Turn the hourly
run off before the link goes too (the first two lines; the first also ends a run that is under way). The others delete what
stays: your list of key files, a state file with salted hashes of your keys, and the timer's empty time stamp. Then
`rm ~/.claude/skills/secret-scrub`. What you linked or added elsewhere stays behind (a link on your PATH or in another Claude
folder, the `pre-push` hook below, which refuses every push once the program is gone, pi's line and opencode's link): the kit's
README, "Remove", says how to take those out.

```sh
systemctl --user stop claude-scrub.timer claude-scrub.service
systemctl --user disable claude-scrub.timer claude-scrub.service
rm -rf ~/.config/claude-scrub ~/.local/state/claude-scrub
rm -f ~/.local/share/systemd/timers/stamp-claude-scrub.timer
```

If that ended a run, systemd lists it as failed: `systemctl --user reset-failed claude-scrub.service` clears that.

Turning the plugin off in `/plugin` stops the hook and the mod, not the hourly run. After an update that changed the unit,
`systemctl --user daemon-reload`.

## Your own files

A file you keep keys in that "What it finds" does not name goes in `~/.config/claude-scrub/sources`, one a line:

```
# a comment
secret-file /path/one-secret-per-line
config-file ~/my-server/compose.yml
```

- `secret-file` holds one secret a line, as the files in `~/keys` do. `config-file` is a config whose secret-named keys hold
  secrets (`.env`, compose, YAML, TOML, JSON).
- The path starts with `/` or `~/` and runs to the line's end, spaces and all. It may be a pattern: `*` stays inside one folder
  and passes over names that start with a dot, and `dir/**`, at the end only, is every file under a folder.
- Name your own files, not a pattern over folders that you clone repositories into (`~/*/.env`): whoever wrote such a file
  would say what is masked in your sessions.
- A line only adds. The file it names is never cleaned, so a pattern that also matches a folder of stored sessions stops the
  cleaning there.
- A value under 8 characters is not kept, as it would mask that word everywhere. In a config, neither is a plain word under 16
  letters or a number.
- Each hook call reads every named file, so don't name a big tree: a call that takes over 30 seconds passes its result through.

After a change, run `claude-scrub --dry-run`. Each file is named with its count; `0` is most often a one-key file under
`config-file`. A binary key file (a keystore; one with a NUL byte in its first 64 KB) gives no keys: one that you name by its own
path is said to be not read (`binary`); one that a pattern or `dir/**` finds, or that lies in `~/keys`, counts `0`. The next
run looks for the new keys in the old sessions too.

When something is wrong with the list, the hook goes on with what it can read, and it does not say so. A run and `check` do:

| What is wrong | What they say |
|---|---|
| The list is missing, empty or unreadable | `secrets from claude-scrub/sources: no such file: make it, ...`, or why |
| A line is none of the forms above | `secrets from claude-scrub/sources line 4: not ...`: its number, never its text |
| A line finds no file | `secrets from claude-scrub/sources line 4: no such file: put it right or take the line out` |

`check` then exits 3, and a `--paths` run writes nothing until the list is right again.

## What it finds

1. **Your stored secrets, by value**, also where a program escaped or URL-encoded them and, from 16 characters on, in base64
   (but not where a line ends inside the key, nor in base64 of base64). A key of 16 or more characters with 12 letters and
   digits in a row (some of each) is masked too where only its first or last 8 or more are printed, as when it is split over
   two lines. They are read, at each call, from:
   - every file in `~/keys` (one secret a line, or `name: value`; a line that starts with `# ` is a comment, but a
     `name: value` in it is read);
   - Claude Code's login and the MCP servers and `env` in its settings; opencode's and pi's logins, keys, models and MCP
     configs; cursor's and Grok Build's login and MCP files;
   - `~/.git-credentials`, the logins of `gh`, Docker and Ansible Galaxy, your own and the system's service units,
     trmnl-token-meter's login, [housekeepd](https://github.com/yufei-pan/housekeepd)'s config;
   - your list. (All of them: `SOURCES` in `bin/claude_scrub.py`.)

   Not read by themselves are `~/.aws/credentials`, `~/.npmrc`, `~/.pypirc`, `~/.kube/config` and `~/.netrc`: a known format
   or the name before a value gives their keys away in the file itself (not what stands there in base64, as npm's old `_auth=`
   does and the private key in a kubeconfig's `client-key-data`), but not a key that is printed alone. Give your list a
   `config-file` line for each of the first four that you have, and put a password of `~/.netrc` into a file in `~/keys`, on a
   line of its own.

   A public key, a certificate or a `known_hosts` line in them is no secret. In your home, a run and `check` name a key file
   that your account may not read, one they can't look for because it may not enter the folder (`~/.docker` once root owns
   it, say), and a folder in `~/keys` it may not list or enter; one that it looks for by a pattern (your service units,
   cursor's MCP logins) can be passed over without a word ([limitations.md](limitations.md)). A key file outside your home
   that the program looks for by itself (a unit in `/etc/systemd/system`) is passed over without a word; `sudo` or `systemctl
   show` can still print it: put such a key into `~/keys` too, in a file your account can read.
2. **Known formats:** the tokens of Anthropic, OpenAI, OpenRouter, GitHub, GitLab, Google, AWS (key ids), Slack, Hugging Face,
   Jina, Groq, xAI, Replicate, Tailscale, npm, PyPI, Docker, Stripe, Telegram, Firebase, Azure, SendGrid and X; JWTs; private
   keys, also inside logs, quotes and diffs; password hashes.
3. **What looks like a password:** a value of 8 or more characters with letters and digits after `password=`, `TOKEN:`,
   `--password` and the like, or under such a name in JSON; a URL's password; after `sshpass -p`, `mysql -p`, `curl -u`; 16 or more after `Bearer`.

## What it never touches

- A file it reads secrets from (Claude Code's settings and logins; the logins, models and MCP files of opencode, pi,
  cursor and Grok Build; your key files), under any of its names, even inside a folder given with `--paths`. Other
  settings, such as pi's `settings.json`, are not among them.
- What is there to be run or written back, where a mask would take the key's place. Claude Code's copies for `/rewind`
  (`file-history`): no run cleans them, and `--paths` passes over every folder of that name. And under `~/.claude` a background
  session's scratch folder (`jobs/*/tmp`), `shell-snapshots`, `session-env` and the stores of plugins, but for the side agent's
  notes: the timer's run leaves them, while `--paths` overwrites what you name of them, and `--paths ~/.claude` all of them.
- Signatures, encrypted reasoning and image data in a session, which a change would break. `check` reads those too.
- Binary files (of a command's stored output, one named `.output`, `.txt` or `.log` is read though it holds NUL bytes, when
  its first 64 KB are UTF-8, as `env -0` writes them; a picture or an archive under such a name is passed over, and so is
  output with no such ending, as opencode's tool outputs are), symlinks in a folder, files in `/tmp` that belong to another
  account or lie in a folder of its, and a file that took another's place while the run went on (the next run reads it).
- A file that a program holds open: it waits for the next run. Masks go in while the kernel holds other programs off, for
  milliseconds, and leave size, other bytes and, in the agents' own folders (below), times as they were. opencode's
  database is the exception: its rows are rewritten, and the file compacted, while opencode runs.

## The run

```
claude-scrub              # what changed since the last run (the timer runs this)
claude-scrub --dry-run    # write nothing, show what would be masked, with samples that hide the value
claude-scrub --full       # every file again
claude-scrub --paths DIR  # other files or folders, read whole
claude-scrub --paths DIR --state FILE  # the same, but only what changed since the last run with that FILE
```

It cleans what `TARGETS` in the program names:

- under `~/.claude`: `projects` (transcripts, tool results, memory), `history.jsonl`, `paste-cache`, `sessions`, `tasks`,
  `feedback`, `downloads`, the records of background sessions in `jobs`, `daemon.log`, `security/log.txt`, the side agent's notes
  and the side-look mod's logs; the outputs of background commands in `/tmp/claude-<uid>`;
- pi's sessions and missions, and its files in `/tmp`; opencode's database, logs, shell and tool outputs and history.

Where `TMPDIR` or `CLAUDE_CODE_TMPDIR` is set, those outputs and files lie in another folder, which it does not clean.

After a key was stored or changed it searches the old text for that key alone. After an update that changed the program it
reads everything once more.

**`--paths` overwrites every secret in the files you name**, a live config's too, unless the program or your list names that
file. A name that is there is taken as it is, any other as a pattern. Don't run it as root over a folder in which another
account can write. A file that is masked in the agents' own folders (`~/.claude`, `~/.pi/agent`, opencode's in
`~/.local`, and Claude Code's and pi's in `/tmp`) keeps its times, with `--paths` or without it. One anywhere else keeps the
time of that write, so that a backup tool sees the change; a session masked so, in another Claude folder, is
then the newest of its project, the one that `claude -c` goes on with.

A folder of sessions that is a link (moved to another disk) is cleaned where it lies; a link inside one is not followed. A
link that you name is followed, and `--paths DIR/*` names each one in `DIR`.

A mask in a stored file has the length of what it covers, padded with `-`; under 12 bytes it is stars. Exit 1 when a
stored file or folder could not be read or written, or a name given with `--paths` finds nothing (each is named), else 0. Two
things are passed over in silence: a folder under `jobs` or among the task outputs that may not be entered, and a name given
with `--paths` that is neither a file nor a folder (a FIFO). Where a folder of sessions can't be read for good (root's, after a
`sudo`), every hourly run ends so: `sudo chown -R` it back to your account. A file that is neither JSONL nor
opencode's database is read whole: a run names one of over 1 GB before it reads it ([limitations.md](limitations.md)).

### Another Claude folder

A session with `CLAUDE_CONFIG_DIR` set to another folder (`DIR` below) loads its tools from `DIR/skills`, and none from
`~/.claude`: without a link there nothing masks what it reads (seen on 2.1.354, in `claude -p`). A link brings the hook and
the mod, and each later update with them: the kit's README, "A second Claude folder", has the lines. `claude plugin list`, with
the variable set, then names `secret-scrub@skills-dir`.

No key is read from such a folder, its login and MCP keys included (known formats are still masked), and the timer does not
clean it. Put a line in your list for each of these files that is there:

```
config-file DIR/.credentials.json
config-file DIR/.claude.json
config-file DIR/settings.json
```

The hook then masks those keys. A key in another file there needs a line too. To clean its sessions, when you like:

```
(cd DIR && claude-scrub --paths projects history.jsonl paste-cache 'sessions/*.json' tasks 'jobs/*/*.json*' daemon.log \
    feedback downloads side-look 'plugins/store/cc-plugin-you-should-know_*' 'security/log.txt*')
```

It names each of them that is not there, and then exits 1.

## The check

`claude-scrub check PATH...` reads files, and every file under a folder, with the same rules, and writes nothing. Of a git
repository it reads the files, not the history, where a key that a later commit took out still is: the git hook below reads
what a push sends. Git's index and its objects are binary, so a repository's own folder gives 3 even when it is clean. Base64
is not decoded: a file with a key in it, as a Kubernetes secret or a kubeconfig has, is called clean unless the key is a stored
one of 16 characters or more that stands there whole and as written, unbroken by a line end, in base64 encoded once. It names
the file, the lines and the rules, never the value:

```
notes.txt: 2 hits on lines 2, 3 (github-token 1, known:keys/service 1)
```

| Exit | Meaning |
|---|---|
| 0 | every file was read, and none holds a secret |
| 1 | a file holds one |
| 3 | none does, but something was not read (a binary file, a link out of the folder, a key file or a line of your list), or the check could not finish: not clean |
| 2 | wrong usage |

As a git hook, `.git/hooks/pre-push` (executable), which stops a push that would send a secret, whichever commit holds it:

```sh
#!/bin/sh
tmp=$(mktemp -d) || exit 1
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/sent"
while read -r _ new _ old; do
    case $new in *[!0]*) git cat-file -e "$old" 2>/dev/null || old=
        git rev-list --objects "$new" ${old:+"^$old"} || exit 1 ;; esac
done > "$tmp/list" || exit 1
while read -r id path; do
    type=$(git cat-file -t "$id") || exit 1
    [ "$type" = tree ] && continue
    mkdir -p "$tmp/sent/$id" && git cat-file "$type" "$id" > "$tmp/sent/$id/$(basename -- "${path:-$type}")" || exit 1
done < "$tmp/list"
~/.claude/skills/secret-scrub/bin/claude-scrub check "$tmp/sent"
```

It leaves out only what the remote says it has on that branch, so a new branch is read with its whole history, which takes
minutes in a big repository (3,000 objects took 14 s). It stops at a 3 as well, so at a new image. To let those pass, end
the last line with `|| [ $? -eq 3 ]`; then a push goes out, too, when a key file or a file of the push could not be read,
or the check could not finish.

**In a repository that has a `pre-push` hook already** (`git lfs install` makes one), don't join the two: Git hands a hook the
list of what it pushes once, on its standard input, so the second to read it gets nothing, and a secret goes out without a
word. Save the hook above beside the other as `pre-push-secrets`, executable too. If the other is a shell script, put these two
lines at its top, before any command (under its `#!` line, if it has one):

```sh
refs=$(mktemp) && cat > "$refs" && exec 3< "$refs" < "$refs" && rm "$refs" || exit 1
"$(dirname "$0")/pre-push-secrets" "$@" <&3 || exit 1
```

## pi and opencode

Both plugins mask every tool result, a failed command's too, but not your answer to opencode's `question` tool nor the output
of a command you type with `!`, and refuse the same edits. They run the program beside them, else `claude-scrub` on the PATH;
`CLAUDE_SCRUB_BIN` names another. With none of these they mask nothing, without a word, so check each as in step 1.

- **pi:** in `~/.pi/agent/settings.json`, `"extensions": ["~/.claude/skills/secret-scrub/pi/index.js"]`. A pi with a folder of
  its own (`PI_CODING_AGENT_DIR`) needs the line in that folder's settings.json.
- **opencode 2:**

      mkdir -p ~/.config/opencode/plugins
      ln -sT ~/.claude/skills/secret-scrub/opencode ~/.config/opencode/plugins/claude-scrub

## What still shows

1. What you type or paste, an answer to a question too, and what stands in a CLAUDE.md file; the output of a `!` line inside a
   custom command or a skill, a message from another session; in pi and opencode, the output of a command you type with `!`
   and a file named with `@`. The run masks the stored copy.
2. A password under 8 characters, also from `~/keys`; one without a digit that stands in no key file; one that starts with `$`,
   `{` or `<` and stands behind a name (`password: $...`), in `~/keys` too: give it a line of its own there.
3. A key that no file above holds, of no known format.
4. A piece from the middle of a key, any cut of a password with punctuation, a hex dump, a key as numbers or raw bytes, and a
   key in base64 (`kubectl get secret -o yaml`, Docker's `auths`), unless it is a stored one of 16 characters or more that
   stands there whole and as written, unbroken by a line end, in base64 encoded once.
5. A result too big for 30 seconds: about 20 MB of text on a busy machine, less with colour codes in it.
6. A file that a program keeps open, until it is closed; and always on FUSE, NFS, SMB or overlayfs (a container's own disk).
7. A key written over by an agent's Bash command: only the edit tools are guarded.
8. The length of a secret, in a stored file.
9. Your other copies: a backup or a synced folder keeps what it took before.
10. Everything, where a setting turns the hook off: `disableAllHooks`, in a project's own settings too, or an organization's
    `allowManagedHooksOnly`.
11. Now and then a result that comes in the very moment of an update (some milliseconds). The run masks the stored copy.

[limitations.md](limitations.md) says more of each, and what a mask can hide by mistake.

## What other programs may read

These keep their form: a key may be added, none is renamed or dropped.

- **The list**, `~/.config/claude-scrub/sources`: a form of a line that is read once stays read.
- **The last line of a run**, in the journal: `claude-scrub pass: ` and a JSON object of file names and counts, no value:
  `started` (ns), `full`, `why`, `paths` (a `--paths` run), `read`, `rules`, `stored` (hits of a key that a person keeps: a
  key that got out), `rotating` (of a login that renews itself) and `unread`.
- **The state**, `~/.local/state/claude-scrub/state.json` (0600): `started`, `program`, `retry`, `points`, and `known` and
  `fingerprint`, salted slow hashes of your keys. A random key can't be read back from those; a common password can be
  guessed, so change it if that file got out. It holds `retry` alone where a first run began to mask opencode's database
  and did not end: the next run finishes that clean-up.

Tests: the kit's README, "Self-test"; their keys are made up.

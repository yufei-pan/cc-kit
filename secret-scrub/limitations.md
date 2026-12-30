# secret-scrub: known limitations

Each entry was weighed when it was found, and kept: a fix would take one more part, hide ordinary text, or break a call.
The rule behind them all: claude-scrub is built against accidental leaks of the common shapes, with simple rules. It does not
cover every way a secret can be written, and a part that does more harm than good goes.

Reviewers read this first and don't raise these again without new evidence. A shape listed here that is seen in a real leak
gets fixed.

## What reaches the model

### What you write yourself reaches the model as you wrote it
- What you see: a key that you type or paste into a prompt, at a permission prompt or as the answer to a question that the
  agent asks you (Claude Code's AskUserQuestion, opencode's `question`), or that stands in a command typed with `!` or in a
  CLAUDE.md file, reaches the model. The next run masks the stored copy. pi has no such tool of its own: an answer that an
  extension's tool hands over is masked there, unless the tool is named `question` too, so give a key in a prompt.
- Why: a key that is given on purpose has to arrive, or the task fails.
- Revisit when: a key gets out so by accident.

### Some other text reaches the model unmasked
- What you see: a key reaches the model in the output of a `!` line inside a custom command or a skill, in a message from
  another session, as a token that is the name
  of a field in an MCP server's structured answer (`{"ghp_…": "alice"}`) and, in pi and opencode, in the output of a command
  you type with `!` and in a file named with `@` (that one not tested in opencode). The next run masks the stored copy, but for
  a field's name in opencode's database; `check` finds it in a file.
- Why: each would be one more case, and they are rare (for a field's name the hook would have to build the answer anew). The
  text of a custom command or a skill also holds what you typed after its name, which has to arrive.
- Revisit when: a key is seen to get out so.

### The mod can stop without a word
- What you see: what the mod masks (the README's first list names it) reaches the model unmasked with a Claude
  Code that no longer loads the mod (its debug log says so, nothing on screen), and where the program fails or takes over 30
  seconds. With an organization's managed settings, or a Team or Enterprise login, Claude Code by its docs keeps a user's mod
  off what it attaches to a prompt, a file named with `@` among it. The hook goes on masking the result of every call that
  worked, but where a setting turns the hooks off (`disableAllHooks`, in a project's own settings too, or an organization's
  `allowManagedHooksOnly`), and the next run masks the stored copy.
- Why: neither the hook nor the mod holds anything back, so that a broken program can't stop the agent.
- Way out: after an update of Claude Code, the look in the README's "Install", step 1.
- Revisit when: that look finds the mod not loaded, or a key gets out so.

### A result that takes longer than 30 seconds passes as it is
- What you see: a very large result (about 20 MB of text on a busy machine, half of that in one line or with colour codes, less
  with many hundreds of stored keys, and about 150 KB of an odd shape, such as a private key's first letters again and again
  with a colour code) reaches the model unmasked, or the part of it that the agent keeps does. The next run masks the stored
  copy.
- Why: the hook and the plugins never hold a result back, so that a slow or broken program can't stop the agent.
- Revisit when: such a result with a secret in it is seen.

### A result that comes in the moment of an update can pass as it is
- What you see: the installed tool is a link to the clone, so the `git merge` that updates it changes the program while your
  sessions run. For some milliseconds a call of the hook can meet the program half changed and fail, and a key in that one
  result reaches the model. (With eight threads calling the hook without a pause, 68 of 2,704 calls failed over 200 updates.)
  The next run masks the stored copy.
- Why: a link can't be taken for a folder of your own, by an install or by a removal, and an installer that copies had faults in
  just that. Copies make the gap smaller, not none: 1 of 4,150 calls in the same test.
- Way out: update while no session is working.
- Revisit when: an update is seen to let a key through.

### The hook never says that your list is broken
- What you see: with a list that is missing or has a wrong line, the keys of the files that were not read show in tool results
  (known formats are still masked). The next run and `claude-scrub check` name the line.
- Why: a hook's words go into every tool result, and it must never fail a call. A wrong line costs only its own file, and what
  the program knows by itself never depends on the list.
- Revisit when: keys showed for longer than it takes to read a run's lines.

### An agent's Bash command can write a marker over a real key
- What you see: Write and Edit are refused when they would put a marker into a file; `sed -i` or a heredoc is not, and the key
  in that file is then gone.
- Why: a simple rule for Bash would also refuse commands that only name a marker, and telling the two apart means reading shell.
- Revisit when: a key is lost so.

## What is not known as a secret

### A key file outside your home that your account may not read
- What you see: where the account is not root, a file that the program looks for by itself outside your home folder (a unit
  in `/etc/systemd/system`, say) and may not read is passed over without a word, by `check` too. Its key is not masked,
  while `sudo` or `systemctl show` can still print it.
- Why: the program can't read it, so it does not know the key; named, one such file made every `check` stop a push.
- Way out: put the key into `~/keys` too, in a file your account can read.
- Revisit when: a key of such a file is seen in a transcript.

### Short passwords, and passwords without a digit
- What you see: `DB_PASSWORD=correcthorsebattery` shows, as the patterns want letters and digits both. In `~/keys`, or in a file
  your list names as a `secret-file`, a line of 8 characters or more is masked wherever it shows, whatever it looks like (but
  a run of one character, such as a line of `=`). A value under 8 characters is stored from nowhere; the patterns catch a
  short one only in a URL and behind a few commands (`sshpass -p`, `mysql -p`, `curl -u`). From a config, a word under 16
  letters or a number is not stored either.
- Why: without these rules `max_tokens=128000`, a product's name or any short word would be masked everywhere.
- Revisit when: such a password is found in a session.

### Some ways to write a key in a config are not read
- What you see: the key is masked only where a known format gives it away. Not stored are: a password that looks like a
  variable's name (`MY_SECRET_PASS`), like a path (`/abc/...`, and one that starts so, has a second `/` and no key's shape;
  one of systemd's, `%h/...`) or that starts with `$`, `{` or `<`; a bare argument of an MCP
  server; a flag's value after a space on a line of a file that is read by its lines (`command: server --api-key KEY`;
  `--api-key=KEY` is read); a key in a URL under a name that is no secret's (`WEBHOOK_URL=`); an unquoted value after its first
  space; a quoted list in brackets, a spaced one past its first key, and a later part of a list that looks like no key; a URL's
  password in a JSON key.
  In a key file this holds for the value of a `name: value` or `name=value` line too, where it starts with `$`, `{` or `<` or
  looks like a path (one like `%h/...` is stored there): the value alone shows.
- Why: each needs a rule that would also store names, words and paths, and then mask those everywhere.
- Way out: the key alone on a line of a file in `~/keys`.

### Project configs of opencode, pi and cursor are not read
- What you see: a key that stands only in a project's `opencode.json`, `.pi/mcp.json` or `.cursor/mcp.json` is not known. Only
  the global ones are read (`~/.config/opencode/`, `~/.pi/agent/`, `~/.cursor/mcp.json`).
- Why: finding them would mean a search of the whole disk at each call.
- Way out: a line in your list.

### Claude Code's configs in a project are not read
- What you see: a key that stands only in a project's `.mcp.json`, `.claude/settings.json` (its `env`) or
  `.claude/settings.local.json` is not known by value, and is masked only where a known format or a pattern gives it away.
- Why: a project can be somebody else's: whoever wrote its files would say what is masked in your sessions.
- Way out: a `config-file` line in your list for that file.

### Another Claude folder is neither read nor cleaned
- What you see: with `CLAUDE_CONFIG_DIR` set to another folder, a session has the hook and the mod only once they are linked into
  it (the README's line), no key is read from it (its login and MCP keys show in tool
  results; known formats are masked), and the timer's run does not clean its sessions.
- Why: the program knows Claude Code's folder as `~/.claude`.
- Way out: a `config-file` line for its `.credentials.json`, `.claude.json` and `settings.json`, those that are there, and
  `claude-scrub --paths` on its folders of stored sessions, as the README's line names them.
- Revisit when: somebody who uses such a folder wants it cleaned by the timer.

### A key given to cursor-agent or Grok Build is not looked for in old sessions
- What you see: either keeps a key it is given in its login file. From then on the key is masked, but a session that held
  it before keeps it until every file is read again.
- Why: that file renews itself, and each renewal would start a search.
- Way out: the key as a line of a file in `~/keys`, or `claude-scrub --full`.

### A pattern passes over what it can't look into
- What you see: a link that may not be followed, and a folder that may not be listed in a pattern's folder part
  (`dir/*/key`), are passed over without a word, so `check` can call a file clean whose key lies there. A pattern of your
  list or of `--secret-file` does so when it finds some other file (one that finds none is named), and the program's own
  (your service units, cursor's MCP logins) can too. Under `dir/**`, and so in `~/keys`, both are named. A name that holds
  `[`, `*` or `?` is read as a pattern. A run finds some of its stores by a pattern too: a folder in `~/.claude/jobs` or among
  the task outputs in `/tmp` that your account may not enter is passed over without a word, and a key in it stays.
- Why: a path that finds nothing at all is named, which covers the slip that happens.
- Way out: the key as a line of a file in `~/keys`; a store's folder, your account's own again (`sudo chown -R`).
- Revisit when: a key is missed so.

## What shows in text

### A key in an unusual form, or cut in the middle
- What you see: these are not masked, whole or in part:
  - a piece from the middle of a stored key (`cut -c3-30`), also the middle lines of one split over three lines or more;
  - a cut with more text glued on; any cut of a password with punctuation, of a random key without 12 letters and digits in a
    row, or of a value under 16 characters or without a digit, unless a token format matches it;
  - hex and other dumps (`xxd`, `od`), base32, a Python bytes literal with escapes;
  - a value in two encodings at once (HTML, then URL), and many formats right after a URL's `%3D` or `%20`;
  - a token of a short header (`ghp_`, `AIza`) glued onto image data or a long signature;
  - a mysql password that starts like one of find's options (`-prune`, `-print`).
- Why: a rule for each was measured, and would have been one more part or would have masked ordinary text.
- Revisit when: one is seen in a real leak.

### A key in base64 that is not among your stored ones
- What you see: a key that is written nowhere but in base64 shows: in `kubectl get secret -o yaml`, in Docker's `auths`, in a
  kubeconfig's `client-key-data`. `claude-scrub check` calls a file with such a key clean, so a look before a push does not stop
  it. A key of yours that is stored is masked and named there too, but for one under 16 characters, one that a line ends inside
  (base64 is often broken at 76 columns), one cut short and base64 of base64. It shows too where it stands escaped inside the
  base64 (JSON's `\"` or `\u00e9`) or as UTF-16 text (PowerShell's `-EncodedCommand`), and it can show where a `/` or a `+` of
  the base64 is written escaped (`\/`, `%2F`), which only a key with `>`, `?`, `~` or a character outside ASCII can have.
  `Authorization: Basic ...` has a rule of its own, and base64 after a secret's name (`password: ...`) is masked as any value
  there.
- Why: reading what base64 holds took a third of the time of every run, found next to nothing, and was where past changes
  went wrong. A stored key is looked for as the text that base64 makes of it, with nothing decoded.
- Revisit when: a key is seen to get out in base64.
- Approved: 2026-12-25.

### A private key without its marks, as raw bytes or as numbers
- What you see: a private key is found by its BEGIN or END line, or by its first line. It shows where all of those are gone
  (a pasted middle, a plain `diff` of two keys), cut under 48 columns behind a log's prefix, with other records between its
  lines, double-spaced and narrow, and as a PuTTY file or in the old SSH2 form. The lines of a key in `~/keys` are stored
  values, and masked as those are. As raw bytes (`cat key.der`) and as numbers (`openssl pkey -text`) a key shows, one in
  `~/keys` too.
- Also: the last two lines of a stored OpenSSH key, shown alone, are masked, but `check` and a run don't name the key they are
  from, as two keys can end alike.
- Why: nothing in such text tells a key from other base64.
- Revisit when: one is seen in a real leak.

## What is masked by mistake

### Words and ids that look like a stored secret
- What you see: ordinary text is masked where it is, or starts or ends like, a value that was stored:
  - a stored password that starts with a word (`Password` and random characters) hides that word elsewhere;
  - a build label, or a host name under a long private suffix, that stands in a key file or under a secret's name in a config
    hides text that names its start or end;
  - a value under a secret's name that is none (`access_mode: read-write`, a dummy key, a workspace's id in an MCP server's URL,
    the names under a compose file's `secrets:`, the word after `key:` in a key file's comment) is masked wherever it shows,
    and `check` reports it;
  - a certificate bundle (PKCS#7) in `~/keys` is masked as a key is;
  - text between a long base64 run and a sentence that names a private key's END line is masked as a key.
  And a path that holds a digit is masked where it stands under a secret's name (in quotes after `"token":`, or on a unit's
  `LoadCredential=` line), though nothing stored it.
- Why: a leak costs more than a masked word. A cut of a key and such a word can't be told apart. Sparing such paths would show
  about 1 in 300 to 800 random passwords in quotes.
- Way out: take the value out of the config it comes from, and a file that holds no secret out of `~/keys`. A whole plain
  line of a key file can be made a comment (`# ` first); a `name: value` line under a secret's name stays stored even so.
- Revisit when: somebody loses time over a masked path, or over a word out of a comment.

## Stored sessions

### A session of pi whose thinking held a secret may not resume
- What you see: such a session can fail with a signature error when it is resumed. A new session works. (Claude Code takes an
  old signature out and tries again.)
- Why: the thinking is signed as it was. Left alone, the secret would stay on disk.
- Revisit when: it is seen to fail.

### A mask shows how long the secret is
- What you see: a mask in a stored file is as long as what it covers. A secret under 12 bytes becomes stars, which the hook
  can't tell from other stars, so an edit could write them over a short password.
- Why: another length means writing the file anew, and a session that writes to it meanwhile would lose lines.
- Revisit when: a secret's length matters.

### A file that is held open, or on some filesystems, keeps its secret
- What you see: `busy` in a run's lines. A file that a program keeps open (a long command's output, a log) is masked once it is
  closed. A file on FUSE, NFS, SMB or overlayfs is never masked; a container's own disk is overlayfs. The hook works there.
- Why: the program writes only while the kernel holds other writers off the file, which it can't do for a file held open, or on
  those filesystems.
- Revisit when: a secret stays on disk past its writer's end.

### A program that opens a file while it is masked waits
- What you see: nothing, most likely: some milliseconds, and only for a file with a new secret in it. A program that asks not to
  wait gets `EAGAIN`.
- Why: it is what keeps a line from being cut while a mask goes in.
- Revisit when: a line is missing from a session.

### A very large stored file can end every run
- What you see: a stored file that is neither JSONL nor opencode's database is read whole, in memory about 3 times its size as
  plain text and about 6 coloured. One of several GB can take more than the machine, or a memory cap set on the unit, allows: the
  run ends with no state saved, and each hour starts over with it. A run names a file of over 1 GB before it reads it.
- Why: reading it in pieces would be a second way to read.
- Way out: delete the file.
- Revisit when: a run ends so.

### Some old text waits until every file is read again
- What you see: a secret stays in: an old folder moved into the sessions, but for its JSONL files, or one moved back over its own
  names; a file that was a key file and no longer is; a file written after the clock was set back; for a key stored later, a
  rare form (a colour code right after a backslash in the key); and, for a key added while a folder of
  sessions could not be listed or entered, its old files but for JSONL transcripts, where the folder alone was opened again (a
  `chmod` of it; `sudo chown -R` changes each file, so the next run reads them). A login's token that no run
  read before its program made a new one stays for good: no run knows the old one, and only a known format masks it.
- Why: a run reads what changed, by the files' times.
- Way out, but for such a token: `claude-scrub --paths` on the folder or file, or `claude-scrub --full`.
- Revisit when: one is seen.

### A run that is ended in the middle tells you nothing of what it masked
- What you see: nothing. A secret of yours that a run had found and masked before it was ended (a restart, an update of this tool,
  a time or memory limit) is gone from the session, but the run printed no pass record, and no later run finds it: nobody tells
  you to change it.
- Why: a run reports once, at its end. A line for each mask as it goes in would be a second kind of record for all that read them.
  The secret is masked all the same.
- Revisit when: a run that had masked a secret of yours is seen ended so.

# Lessons: full entries

Why this project's APIs, formats and agreed behaviours had to change. `lessons.md` has one line per entry: read that
first, and look an entry up here by its date and name. This file begins with the repository; the lines of `lessons.md`
that are older than its first entry have no story here. New entries go last, in the same commit as the change:

```markdown
## YYYY-MM-DD <short name>
- Changed: ...
- Why we had to change: ...
- Original design was wrong because: ...
- Lesson: ...
```

## 2026-12-28 permission-timeout: it stands aside in the manual modes
- Changed: the hook acts only where its input names the permission mode `auto` or `bypassPermissions`. Any other value
  (`dontAsk`, where Claude Code refuses by itself and calls no such hook, included), or none, ends it at once with no
  answer, for a main session's prompt or question and for every subagent's: `default` (Manual), `acceptEdits`, `plan`, a
  fork's `bubble`. It answered in every mode: No after 30 minutes, and No at once for a background subagent's.
- Why we had to change: nearly every subagent runs in the background, so a person who had chosen Manual mode, where Claude
  Code asks before most steps, was never asked about a subagent's step while they sat there. The 30 minutes, too, could end
  under someone who was at the keyboard by their own choice.
- Original design was wrong because: it took every interactive session for one that may be left alone. The mode was in the
  hook's input all along and was not read. Naming the three manual modes was not enough either: a fork's call in a Manual
  session names `bubble`, which Claude Code's hooks page does not list, so it was still answered No unseen.
- What stays: the input names the mode of the subagent that asks, not the session's. One whose file sets
  `permissionMode: auto` is still answered No at once in a Manual or `dontAsk` session.
- The live checks, on 2026-12-28, on 2.1.358 with Haiku 5.5: interactive sessions, each in a throwaway config folder with the
  plugin in its skills folder, a logging hook that kept the input's keys and mode, and the screen captured every second. A
  background subagent ran `touch a.marker`. Every run but the first had an ask rule for `touch`, without which auto mode and
  accept edits mode would run it unasked.
  - Manual mode: the hook ended with no output, the dialog showed in the main session, and a Yes 20 s later made the file.
  - Auto mode: No at once, no dialog, and the report named the call.
  - Which mode the call named: `auto` for a subagent with `permissionMode: auto` in a Manual session (No at once), `acceptEdits`
    for one with that mode there (dialog), `auto` for one with `permissionMode: default` in an auto mode session (No at
    once), and `default` for one started in auto mode after a Shift+Tab to Manual (dialog).
  - Against a stand-in for the API, with no model: in a Manual session a fork's call, and the call of a subagent that a fork
    started, named `bubble` (dialog); in an auto mode session both named `auto` (the fork's: No at once).
- Lesson: the line in `lessons.md`.

## 2026-12-28 secret-scrub: a hit counts once for each source and kind
- Changed: in a run's last line (`claude-scrub pass: ...`), a mask that covers both a key that a person keeps and a login's token
  of the same file is now counted under `stored` and under `rotating`, once each. Before, it was counted under one of the two. Masks,
  markers and `rules` are as they were.
- Why we had to change: with the base64 of a whole `auth.json` in one hit (`token=<base64>`, as a CI secret holds it), the login's token could be
  the one that counted. The text was masked, but the record said "a login that renews itself" alone, and nobody was told to change the
  key that had got out.
- Original design was wrong because: values were folded to one for each source, so that a key of many lines counts once. A login file
  holds two kinds of values, and which of them stood for the source was left to their order in the file.
- Lesson: where finds are folded to one for each source, fold by everything that the reader tells apart.

## 2026-12-28 secret-scrub: a private key's gap reads past another scrubber's marker
- Changed: a line that another program wrote where it hid a value (`[redacted ...` in lower case) no longer ends the reach of
  the private-key rule, forwards or read back from an END line. The lines of a key after or before such a line are masked.
- Why we had to change: in a key cut short of its END line, after `[redacted 1]` in the place of one line, the rest of its
  body lines stayed as they were.
- Original design was wrong because: the refusal was there so that this program's copy of the rule and another program's
  copy gave the same answers. No test compares the two any more, and on its own it only kept key lines in the text.
- The cost, measured on 2026-12-28 on 1 MiB texts: a text of lone heads among such markers takes what the same text takes
  with any other word there (redaction 0.27 s of CPU in place of 0.13 s), and it grows with the text's size. The chains of
  the widest gaps in the tests take what they took.
- Lesson: the line in `lessons.md`.

## 2026-12-28 tell: a session that is recorded and not seen is named so
- Changed: `tell NAME` for a session that has a record in Claude Code's `sessions` folder, but whose process is not seen, now says
  "the session 'NAME' has a record, but its process ended or can't be seen from here" in place of "no session is named 'NAME'". The exit
  code (1) and the list of names that can be told are as they were.
- Why we had to change: inside a container or a sandbox with a process list of its own, `tell` sees no session at all, and "no session is
  named ..." sent whoever asked to look for a typo in a right name.
- Original design was wrong because: the record of a crashed session and that of one that can't be seen were both dropped where the
  records are read, so the answer could not tell them from a name that nobody has.
- Lesson: when a lookup drops an entry for a second reason, its answer gives that reason.

## 2026-12-28 idle-compact: the seam is named by where it is called
- Changed: the file that a machine's own part replaces is `hooks/machine.ts`, and its functions are named after the point of
  `register.ts`'s flow that calls them.
- Why we had to change: a name did not say where in the mod's flow its function is called, which is what a part laid over the
  file has to know.
- Original design was wrong because: the seam was cut along features and not along the mod's flow.
- Lesson: cut a seam at the points of the host's flow, name each call after its point and hand it the raw input: what a part
  does there, and the code that only it needs, stay in the part.

## 2026-12-28 The manifests carry no version
- Changed: the eleven `.claude-plugin/plugin.json` have no `version` line any more; they gain `author` and `license`. `claude
  plugin list` shows `Version: unknown` for each tool (`"version": "unknown"` with `--json`), and `claude plugin validate`
  passes with a warning (both seen on 2.1.358). A folder in `skills/` loads as before.
- Why we had to change: every tool had said 1.0.0 through every change of its behaviour. Whoever
  compared two installs by it read "the same".
- Original design was wrong because: the line was written as a manifest's usual field, with no rule for who moves it and when.
  The tools are installed from a branch, so the commit already names what is installed.
- Lesson: a number that nobody moves tells whoever reads it that nothing changed: name a release by what moves by itself (a
  commit), or have no number at all.

## 2026-12-28 The old list of tools goes
- Changed: `.claude-plugin/marketplace.json` is gone, with the test that held it to `tools.txt`. `tools.txt` is the one list,
  and a test still holds it to the tools' folders. `claude plugin marketplace add` no longer takes the kit.
- Why we had to change: nothing in the kit read the file any more. To whoever found it, it offered a second way to install that was
  not tried, took the tools from another branch and never updated them.
- Original design was wrong because: the list was first kept in a file whose name Claude Code itself looks for, so our own list
  was also an offer to install.
- Lesson: a file kept only for an old reader is offered to every new one too: write down with it what ends it, and take it out
  when that has come.

## 2026-12-28 The tools are linked from the clone, not copied
- Changed: the clone stands in the Claude folder (`~/.claude/cc-kit`), and a tool is installed by a link to its folder in there
  (`ln -sr`), removed by `rm` of that link, and updated by `git merge` in the clone, after the new version's self-test has passed
  in a worktree. Before, a tool's folder was copied into `skills/`, by lines to paste and then by a program that `make` ran.
- Why we had to change: review after review found faults in the copying. The lines to paste deleted a skill of the reader's own
  that had a tool's name; the program took another plugin of that name for the kit's; and called in one wrong way, it
  removed a tool that it was told to install.
- Original design was wrong because: a copied folder looks like any other, so every command first had to decide whose it was.
  Each answer (a name, an author, a second folder beside the place, a lock) was one more state that could be wrong. `ln` refuses
  a name that is taken and `rm` without `-r` refuses a folder, so with links nothing has to be decided.
- What it costs: the clone has to stay where it is, all linked tools have one version, and for some milliseconds of an update a
  hook can meet half of it (68 of 2,704 calls failed when eight threads called one without a pause over 200 updates).
- Lesson: when an installer has to ask whether what stands in its place is its own, put something there that can't be taken for
  anything else, and the question goes.

## 2026-12-28 idle-compact: an older copy is not compacted
- Changed: every process on a session writes the time of each model request of its main conversation into
  `<config dir>/idle-compact/<session id>.request` (a `-p` run or an SDK host only where the file is there, so a one-shot
  run leaves none). The idle decision has one more check, its last: a time there later than this window's own last request
  means that this copy is the older one, and nothing is compacted (`skipped`, with the new reason `older-copy`). The
  keep-alive does not ask: a re-send of an older copy changes nothing.
- Why we had to change: a session left idle in one window, resumed in a second, used there and closed again within the 56
  minutes had its older copy compacted by the first. The next resume started from that summary, and the second window's
  turns were out of its context.
- Original design was wrong because: it asked only whether another process has the session open now, not whether one had it
  open and left.
- What was tried first: asking Claude Code whether this window's conversation holds the newest reply in the transcript.
  Three rounds of review found faults in that one part: the file moves with a git worktree or `/cd`, a session may save
  none, a rewind leaves a reply behind that the conversation no longer holds, and a prompt that got no reply is not a
  reply. Then a note that each process wrote when it resumed the session: one round found that two windows can take turns,
  so a window that sends one request of its own after the other has resumed (a background task handing back) passes for
  the newer one, whatever the other does next.
- What it costs: a 13-byte write at each main request, and a file for each session used in a window. A window that does
  not load the mod writes nothing, nor does one in which no turn ran (docs/limitations.md).
- Lesson: to know who touched a shared thing last, have each one write down when it did, at each touch and not only when it
  takes the thing up.

## 2026-12-28 idle-compact: the transcript's path is asked of the engine
- Changed: `transcriptOf` (hooks/core.ts, which a machine's own part can call) answers the path Claude Code names for
  the conversation that runs (`$.session.info`), asked at each use. It was found once per session with `find` under the
  config folder's `projects` and kept in the worker. It now throws where Claude Code names another conversation's.
- Why we had to change: a session that enters a git worktree takes its transcript to that folder's project, so the kept
  path led nowhere: an open ask was not woken again in that load. A `projects` folder that is a link was not followed,
  which read as no transcript.
- Original design was wrong because: it rebuilt, from the folder's layout, a path the engine holds and gives, and kept
  it, as if the file could not move.
- Lesson: ask the host where its file is, at each use: don't find it by its layout and don't remember it, as it can
  move, and a folder on the way can be a link.

## 2026-12-31 compact-hold: a summary newer than every turn keeps the hold
- Changed: when a summary's line in the transcript is newer than the newest model turn (a partial one, or a full one from
  before the hold was set), the hook no longer takes that turn's size, or a refusal beside it, for the context's: the hold
  stands, and the next turn tells the new size. Before, a held session at 850K tokens or more, or one that had been
  refused as too long, was compacted whole at the next prompt after a partial summary from the rewind menu, and the hold
  ended.
- Why only now: how such a summary stands in a transcript was not known, so the known limitation waited for one to turn up,
  and none did in two months. A test session made one in minutes (Claude Code 2.1.358), and the limitation turned out to be
  real: seen live with the old version, gone with the new one.
- Tried with it and left: (1) the size that the summary's line itself names (`postTokens`, not documented): it leaves out
  the system prompt and the tools, and one request later the true size is there. (2) A PostCompact hook that ends the hold
  in place of the transcript's read: it runs for a partial summary too, with the same input; before the compaction is
  written; and not at all when Esc is pressed while a SessionStart hook runs, though the compaction lands. (3) Following the
  conversation by each line's parent, for the menu's "Restore conversation": the new prompt's line, the only one that shows
  the restore, is often written only after the hook has started, so the hook would have to wait for it too.
- Lesson: when a limitation waits to see something that the host can be made to do, make it do that, on the day the
  limitation is written.

## 2026-12-31 claude-scrub: a database's clean-up is noted before its rows are masked
- Changed: before it writes into opencode's database, a run saves the last run's state with that database added to
  `retry`. A database in `retry` gets its clean-up (the rebuild and the emptied write-ahead log) in a full pass too. In
  a first run the note is a state with `retry` alone, which counts as no state.
- Why we had to change: three kinds of run forgot the clean-up: one that ended between the masks and the saving of its
  state (a kill, a reboot), a key search that lost a worker while a reader held the database, and a full pass that came
  after a held one. The rows were masked, so later runs found nothing to do, while the old text stayed in freed pages or
  in the write-ahead log.
- Original design was wrong because: that a step was still to do was written down only at a run's end, with the rest of
  its state, after the step that made it owed; and a full pass dropped it along with what it reads anew.
- Lesson: when a first step removes all that would show that a second is needed, write the second down before the first,
  in a record that a cut-off run leaves behind.

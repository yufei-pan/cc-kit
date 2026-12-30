# side-look

A Claude Code mod: once per 150 model requests, a side model reads the session and, when it sees one thing the session's
agent has very likely missed, sends the agent a short note. The agent checks it, does what it judges right, and records in one
line what it did. Notes and answers are kept in a file per session for whoever reviews the work.

It replaces Claude Code's built-in side agent (`cc-plugin-you-should-know`), which puts its notes on the session's tab
for the person and stops looking while one is open. side-look sends its notes to the agent instead, so they are acted on
while the person is away, and it looks less often. Turn the built-in off in `/plugin` when you install side-look, or
both look.

## When it looks

Once per 150 model requests of the main thread of an interactive session, counted across its turns: at the 150th request
since the last look began, or at the next one that can take it. A conversation of fewer than 150 requests gets no look.
Never in a subagent (its requests are not counted) or a `claude -p` run, nor in a session with
`CLAUDE_CODE_SKIP_PROMPT_HISTORY` set (it keeps no transcript, and a file of side-look's would quote it all the same).

- **Why 150, and across turns.** A look at a turn's 21st request and every 40 after it gives none to a turn of under 21
  requests: on the author's machine (2026-12) 4 of 5 requests stood in such turns, most of them started by a subagent's
  report. Whether a look had paid (58% led to a change in the work, by what the sessions wrote) hardly depended on what the
  session had just done, a push or an install included, so what counts is that no part of the work is left out. Simulated on
  the requests recorded there, one look per 150 requests is 5% more looks than that rule gives, and 67% of the requests
  have a look within the next 100, where 46% had under it. Not known yet: whether a look in a short turn pays as often.
- **Never at a turn's first request, nor between turns.** A look re-sends the request before the one it is taken at. At a
  turn's first that is the last turn's, so it could not see what started this turn. A look still due when a turn ends waits
  for the next request that is not a turn's first. Why no later than the second: a look finds in the prompt cache what the
  request before it had found there, and pays the full price for what that one had to write (so in every look checked).
  At a turn's second request that is over 50,000 tokens in 4.4% of the turns, most of them after a compaction, against 1.0%
  at the third and 0.6% at the sixth; but on average that is about a cent a look more, and simulated a look came to $0.18
  whichever of these it waited for.
- **One at a time.** While a look runs or a note of the session waits, the next one stays due and the count goes on. A look
  that fails has had its turn: the next comes 150 requests after it.
- **Where the count lives.** In the mod's `$.state`, kept with the conversation (`lasts: "transcript"`): a compaction, a
  reload of the mod and a fork go on with it; a resume (so a restart of claude that resumes too) goes on with it as it stood
  when the last turn ended; a rewind puts back what stood there; a new session and a `/clear` start at 0 (all seen on
  2.1.358, 2026-12-27). For this Claude Code adds a row of its own to the transcript once per turn, about 600 bytes and with
  no text; in that check it was among no request's messages and was not shown on the screen.

`SIDE_LOOK_EVERY` is the number of requests from one look to the next, a whole number of 1 or more written in digits (`+3`,
`0x10` and `1e2` are refused). Blank or unset keeps 150 silently; anything else keeps 150 and writes one errors.log line. Set
it in the environment claude starts with; it is read once per claude process, when a session starts.

A look is one request: the main conversation's last one again (the session's own model and effort, reading its prompt
cache) with a short prompt of ours after it (`$.model.complete` with `from`), which asks for one thing the agent very
likely missed that has a consequence, or nothing. It runs no tool and fires none of the person's hooks (seen on
2.1.358). The reply is `none` (`note: none` too), or `note: ` and the note, from the first line that starts with `note:`
(a sentence before it is left out); anything else is kept as `unreadable` and goes to nobody. The prompt lists the last
20 notes the session was given and says not to repeat them (an older one may come again), and that the session may be
mid-turn and is seen one step behind: work the turn has plainly not reached yet is no note, except a step the session
announced and has not taken that would break a rule in its instructions, be hard to undo or lose data.

## Delivery

A note goes to the agent at the first of: the next tool batch of the main thread (as context after the batch's results,
no extra request), the turn's end, or the look's return when the turn has already ended (both as a prompt from the
side-look plugin, a message in the session's own transcript). Never as a prompt over a draft in the box or after an Esc:
then it waits for the next turn. A note added to a tool batch is not guarded against an Esc: Claude Code runs no batch
hook for an Esc during a tool call and keeps the context the hook adds when the Esc comes while it runs, so the model
reads the note with the person's next request either way (seen live on the author's machine, 2026-11-17).

A note's `delivered` line is written before it goes with a tool batch: when that line can't be written, the batch gets
nothing and the note waits for the next batch or the turn's end, so the agent never holds a note there that its tool
would refuse an answer to. A note sent as a prompt gets its line once the prompt has entered (only then is it
delivered); a line that can't be written then leaves the agent a note whose answer is refused (`unknown-id`), with one
errors.log line. So a `delivered` line says that the note was handed over (at a batch: the line was written, and the
note then went out with the hook's answer), not that the agent read it: no later hook confirms the hand-over.

One note waits at a time: a second one is written, then `dropped` (`busy`); a `/clear` drops a waiting note (`clear`) at
the next delivery attempt or the next note placed. A note waiting when the process ends stays in the file with no
delivery line. The text says the note is another model's word, not the user's and not an order, may be wrong, and asks
the agent to check it, do what it judges right (act on it, write it into its progress file if it keeps one and can
write it without a permission prompt, put it to the user, or drop it), and record what it did. A note sent as a prompt
starts a turn after the agent's last message, so the text also asks it to end with what it had left for the person
again.

The side model reads all that the session has read, so a web page or a file in it can steer what a note says. The note
stands in the text as one JSON string, so that it can't end its own quotation and go on as somebody else.

A note is advice delivered at the earliest point the mod API gives, the next tool batch: a step the agent announces and
runs in its very next message runs before the note reaches it. Stopping a call is the permission rules' job, and the
built-in side agent has the same timing.

## The answer

`mcp__side-look__answer_side_note({id, did})`, deferred (loaded with ToolSearch), served ahead of the permission check, so
it asks nothing in auto and manual permission modes. It appends an `answer` line; a second call for the same id adds
another, and the newest counts. Refusals, each with nothing written: `unknown-id` (no note with a `delivered` line in
this session's file: not a note this session was given, but for the prompt case above), `empty` (no `did`, or a blank
one), `io` (the file could not be read or written), `subagent` (a call that carries an agent id: a subagent's, or that
of another mod's fork of the session, which can call a tool that a mod serves; seen on 2026-11-17, when looks were forks
too).

## The files

`<config dir>/side-look/<session id>.jsonl` (`CLAUDE_CONFIG_DIR`, else `~/.claude`), with one writer, the session's own
process; the first line written makes the folder (probed on 2.1.336 with a fresh config folder). With neither
`CLAUDE_CONFIG_DIR` nor `HOME` set side-look can't tell where the config folder is: no look is taken. Every line starts with
`at`, `session`, `cwd` and `kind`:

| kind | adds |
| -- | -- |
| `none`, `note`, `unreadable`, `failed` (a look) | `turn`, `step` (the place in that turn of the request it was taken at, from 0), `requests` (how many were counted since the last look began, that one included), `usage` (the look's tokens: it is in no transcript), `model`, `ms`; a note `id` (`a1b2c3d4-3`) and `note`; unreadable `reply`; failed `reason` (`api-error`, `empty-reply`, `aborted`, `threw`: the mod API refused the request) and `detail` (`429 rate_limit`) |
| `delivered` | `id`, `how` (`batch` or `prompt`) |
| `dropped` | `id`, `reason` (`clear`, `busy`) |
| `answer` | `id`, `did` |

Errors go to `<config dir>/side-look/errors.log`, one JSON line each (`at`, `session`, `where`, `message`), once per
process per place and message. To read them: `awk 1 ~/.claude/side-look/*.jsonl | jq -cR 'fromjson? // empty'` (a torn
last line, which a process that ended mid-write can leave, would stop a plain `jq -c .`; `awk 1` ends it and `jq -R`
skips it) and `cat ~/.claude/side-look/errors.log`. A note or an unreadable reply can quote the session: keep the folder
as private as the transcripts. Nothing removes these files: Claude Code's docs name the folder neither in its clean-up
of old transcripts (30 days by default) nor in `claude purge`, so what they quote outlives the transcripts until you
delete it.

## Cost

About $0.18 a look, so $0.12 for every 100 requests of the main thread, at Opus 5.5's API prices as of December 2026 ($4
input, $0.20 cache read, $20 output per million tokens): the simulation above, with each look's context at the cache-read
price and $0.09 for the rest (its new input and its answer, as measured in 2026-12 with the last 20 notes in the prompt). By
the simulation that is a fifth more than that rule ("Why 150", above) would cost. Looks measured up to 2026-12-24 came to
$0.173 on average, with a median of 2,515 output tokens. A look right after a big tool batch pays that batch at full input
(27,541 tokens after a 60 KB Read, 2026-11-17).

7 looks in 10 gave a note, and a note costs the session more on top: the agent checks it and calls the answer tool, each
a request that reads the context again. A note that comes after its turn has ended goes as a prompt and starts a turn of
its own: a quarter of the notes did under that rule, and about twice as many are to be expected with one look per 150
requests, as more looks fall in short turns (in the simulation 45% of the looks are answered after the last request of
their turn began, where 24% were under it). By what the sessions wrote, such a note led to a change as often as any other
(81% of either). On an API key every look bills the key. The `usage` and `model` fields of every look line measure it.

## Install, turn off

A plugin folder with a hooks module (the kit's README, "Install, update, remove"). A running session that has loaded
side-look from the skills folder takes an update by itself: with the folder swapped by two renames, one reloaded within a
second and went on with the count that the old copy had left (2.1.358, 2026-12-27); a session with a link there reloaded
after a merge in the clone (2.1.358, 2026-12-28). A probe mod installed from a local-path marketplace did not reload
by itself and took `/reload-plugins` (2.1.335). A session that has not loaded it (one started before the first install,
with or without the skills folder there) gets it at `/reload-plugins` or a restart (a restart not probed). Turn it off
in `/plugin`, or with `claude plugin disable side-look@skills-dir`. To see it work: with `SIDE_LOOK_EVERY=1` in claude's
environment, a turn of one tool call and its answer leaves a `none` or `note` line in that session's file, once the look
answers (seen on 2.1.358, 2026-12-27: within a second, on Haiku). That is a setting for this check only: unset it after,
as it starts a look, and pays for one, at nearly every request.

## Known limitations

In the kit's `docs/limitations.md`: a session's file near the mod API's 4 MiB limit stops that session's looks.

## Tests

`claude plugin test side-look` (the pure parts in `tests/look.test.ts` and the wiring in `tests/register.test.ts`,
against Claude Code's own kit, spending nothing) and `claude plugin validate side-look`; `make test` runs both.

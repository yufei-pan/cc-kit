# agent-handover

For a subagent that the safety classifier stopped: the command writes its task and work into one file, and a fresh agent
is told to do only what is left. With `"switchModelsOnFlag": false` (the kit's README, "Settings the kit relies on") a
flagged subagent stops instead of going on as an older model without a word, and its parent has the error and none of
its work (a background agent's notice also holds its last remark). An agent cut off by a plan limit, an API error or its
turn limit is resumed instead, with `SendMessage`; the command is for it only when it can't be resumed.

    agent-handover AGENT [OUT.md]    AGENT: an agent's id (the <task-id> of its notice), the description of its Agent
                                     call (this session's newest with it; case and spacing don't matter), or the path
                                     of its transcript, with a slash in it (./FILE) and no agent's description

A foreground agent's error names neither the agent nor its transcript, so its parent gives the description of its own
Agent call. A background agent's notice gives its id.

- A description is looked up among the agents of the session the command runs in. The newest with it is taken, however
  it ended, and the others' ids are then printed.
- An id is found in any session, so also after a `/clear`.
- A path (a notice's `<output-file>` is one) has a slash in it, and stands for the agent whose transcript it is, from
  anywhere, outside a session too. A copy kept elsewhere is read by itself. A file is never taken for a description that
  an agent of this session has, slash or no slash, and without a slash it is never read: a cloned repository could hold
  one named like a description, and its text would become the fresh agent's task.
- An agent with transcripts in two sessions (it ran during a `/clear`, or `/branch` copied them) has them read as one,
  and a line in both counts once.
- A transcript may lie on another disk, with a link in its old place and its `.meta.json` left beside the link: it is read
  as before, and the file is written beside the link.

It prints:

    /home/me/.claude/projects/-home-me-app/<session>/subagents/agent-<id>.handover.md
    Agent <id> (Review the parser, claude-opus-5-6) was stopped by the safety classifier. 14 tool calls.
    Part of its work is left out; the file marks where.

The first line is always the file's path, to put into the next agent's brief: "Read <path> whole, then do only what is
left of the task in it." The second tells which agent that is and how it ended. Further lines say that something was
left out, that lines of the transcript could not be read, and which other agents have that description. A line for your
CLAUDE.md:

    When the safety classifier stops an agent (its error says "Safeguards stopped this agent"), run
    `agent-handover "<the description of your Agent call>"` (a background agent: `agent-handover <task-id>`) and start
    a fresh agent on the same model and effort, with no worktree of its own, whose brief is to read the file it names
    whole and do only what is left. Do that once: when that agent is stopped too, tell me. An agent cut off by a plan
    limit, an API error or its turn limit: send it a message (SendMessage) once the limit has reset or the error is
    over; use `agent-handover` for it only when it can't be resumed.

The parent's Bash call needs a permission like any other: `Bash(agent-handover:*)` allows it, and with it a second argument:
`OUT.md` replaces any file of that name that you may write, unasked. The next agent's `Read` of
the file asked for none, in manual mode and with no rule for `Read` (seen on 2.1.354 against the stand-in).

## What the file holds

- The task, unchanged, and in the first lines how the agent ended (an error's own text in quotes).
- The folder it worked in: the last one its transcript names, so a worktree agent's worktree.
- Its work, in order: every remark; every tool call with the start of its result; each message that came to it later (a
  resume, a `SendMessage`), whole; the notices about its background work; a report it had handed back, whole. A
  background command still running when the agent stopped has no notice of its end.
- The path of its transcript, or of each one. Of a call's input, a result or a notice only the first 1,000 characters
  are shown; the file then says how many more there are and, for a call or a result, under which id the transcript has
  them.
- For an agent whose context was compacted on the way: the messages to it and the left-out marks, its own summary (which
  says how many tool calls it stands for), the lines kept word for word, then what came after.
- For a fork: its own task and work, and one line that its parent's conversation, which it had, is not in the file.

Left out:

- **An answer the classifier refused, all of it**: also the text and calls that had reached the transcript before the
  refusal, and Claude Code's note on it. What the agent did after a retry that passed is in.
- **Whatever another model wrote after a switch**, and a summary it wrote. The agent's own model is the first it asked
  for, so a gateway that answers under another name changes nothing.
- One line stands in the place of each: "Left out here: what the classifier withheld. A tool call in it may have run and
  changed files.", or "what claude-opus-4-8 wrote after a switch" in the same words. After a switch the file's first
  lines also say that this part is to be done again.
- What Claude Code adds for the agent itself (its reminders and hook notes, the text of a skill it loaded), and the
  agent's thinking.

The task, each remark, call input, result, message, notice, report and summary stands in a fence longer than any in it,
so no text in them passes for a part of the file.

## How big it gets

Measured on the author's machine (2026-12-22): half the agents give a file of 73,000 characters or less, 99 in 100 at
most 300,000, and the largest 931,000. A first reading takes one `Read` call for each 25,000 tokens.

## Exit codes, and where the file goes

- **0**: the whole file is written, however the agent ended: one that finished, or that still runs, gets its file too,
  and the second line says "handed back its report", "ended its turn" or "has no end in its transcript: it was killed,
  its session ended, or it still runs". One that was on another model at its end is told only as "was switched to
  <model>, whose part is left out".
- **1**: no file was written, stdout is empty and stderr says why in one line: no AGENT given (the usage), no such
  agent, no task in the transcript, a folder that can't be written.

The file is written under another name and renamed when it is whole, so a half-written one never has its name. Without
`OUT.md` it goes beside the transcript (the newest, when there are two), as `agent-<id>.handover.md`: Claude Code lets
the session's agents read there, and it stays as long as the transcript does. A second run replaces it. Only its owner
can read it; it holds what the transcript holds, a secret in a command's output too. Where that folder can't be written
(a sandboxed Bash), give a path as the second argument: a file that is there already is replaced, whatever it holds.

## Install, turn off

A plugin folder (the kit's README, "Install, update, remove") with one command in `bin/`, on the Bash tool's PATH; no
hook, no options. A session running at the first install finds it after `/reload-plugins` or a restart (as statusline's
`agents` does; not probed for this plugin). Off: `/plugin`, or `claude plugin disable agent-handover@skills-dir`.

## How it was probed

On Claude Code 2.1.354, 2026-12-22, against a local stand-in for the API that served made-up answers and refusals; no
probe's request reached a real model. Probed: a background agent running during a `/clear`, a worktree agent, two
foreground agents stopped together, forks (started by the main session, by an agent, and by hand with `/subtask`), an
agent ended by TaskStop, and a branched session. Not seen: a real refusal's transcript with `switchModelsOnFlag: false`
(real ones were seen only without that key), a sandboxed Bash, and a gateway that answers under another model name.
Tried once with a real model, without that key: a fresh agent took over from such a file and ran the checks that were
left, and again those whose worktree was gone. The classifier flagged it too, near the end: hence the "once" in the line
for CLAUDE.md.

## Tests

`tests/test_agent_handover.py`, on transcripts with the lines 2.1.354 wrote against the same stand-in (cut to what the
command reads, every id and text made up) and on made-up lines: what is in and out for each way an agent can go, the
ways to name one, the ends, odd and torn lines, the exit codes and a file that can only be written in part.

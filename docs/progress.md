# Progress

The open work, one row for each part. Planned work that waits for something stands in [limitations.md](limitations.md)
as "deferred", with what it waits for; why the past changes were made is in [lessons.md](lessons.md).

## The goal
General enhancements for Claude Code, each one a folder that installs alone. Nothing in them is specific to one machine.

## Open
| Part | State | What comes next |
|---|---|---|
| tell and command-cap in daily use | in use on one machine so far | |
| compact-hold: a hook ends the hold | idea, not started | Claude Code's PostCompact hook runs after a compaction that landed, not after one that failed or was cancelled, and a subagent's carries `agent_id` (seen on 2.1.358). With it a hold is "the marker exists", and the reading of the whole transcript goes. To find out first: Esc during a `/compact`, and the rewind menu's partial summary |
| Each newer Claude Code | at each version | README, "Claude Code versions and `stable`": the tests, the self-test, each tool's live check |

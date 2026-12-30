# Live checks

What to look at in a live session with each Claude Code that is to become the tested one (the kit's README, "Claude Code
versions and `stable`"): tests can't show it. In a throwaway `CLAUDE_CONFIG_DIR` with a login of its own, each tool linked and set
up as its README says, in an interactive session started with `--debug-file FILE`: a hook that fails tells the model nothing, but
stands in that file. So look at each:

| Tool | What has to happen |
|---|---|
| secret-scrub | With a made-up `ghp_` token in a file, the model gets a mask when it runs `cat FILE`, when it reads the file, when it runs `cat FILE; false`, and when a prompt names with `@` a second such file that Claude has not read (of one it has read, nothing is sent again). A Write of that mask into a file is refused. `type -a claude-scrub` in the Bash tool lists the plugin's `bin/`. |
| push-guard | A forced push to a scratch remote is asked about, once as a Bash command and once as a Monitor command. |
| permission-timeout | In auto mode, with an ask rule such as `Bash(touch *)` so that a prompt comes: an unanswered prompt gets its No at the end of the wait (`PERMISSION_TIMEOUT_WAIT_S` shortens it); so does a foreground subagent's, with its dialog on the screen meanwhile (`CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` starts one there); a background subagent's gets it at once, with no dialog; a `claude -p` run's is left alone. In Manual mode a background subagent's prompt shows its dialog, and it is still there when a short wait is over. |
| ask-hold | A question inside its hours, asked when nobody has typed or answered for 20 minutes, is turned back with no dialog. To get there, have the agent run `sleep 1270` in the background and ask when it ends. |
| idle-compact | With compact-hold beside it, `CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS` at 100000 and a session past that (three files of 40 KB of random base64, read): an agent that calls `compact_when_done` with a progress file's path is told Accepted, the session is compacted when the turn ends, and the agent is woken and reads the file. The session's log (`idle-compact/SESSION-ID.jsonl` in the config folder) has an `ask-compacted` line with `wake` at `sent`. Then two sessions past 200,000 tokens (five such files), left alone for an hour, one of them with the threshold raised above its size: Claude Code compacts the one after 54 minutes and leaves the other alone, whose log gets a `skipped` line, `under-threshold`, by 58 minutes. A third such session, resumed in a second window within the hour, given one prompt there and closed there, is not compacted in the first: its log gets a `skipped` line, `older-copy`. |
| compact-hold | With `autoCompactWindow` at 100000 and `precomputeCompactionEnabled` at false, a held session that reads past that is not compacted (the screen says nothing, the debug file says `this session is held`), and `/compact` runs. |
| side-look | With `SIDE_LOOK_EVERY=1` in claude's environment, a turn of one tool call and its answer leaves a `none` or `note` line in the session's file. |
| agent-handover | After a subagent is stopped part way (TaskStop), `agent-handover TASK-ID` prints a path, and that file holds the task and each call. |
| statusline | The line shows each part that its README lists, plan use after the first response where the login has it, the subagents' part while one runs. `type -a agents` in the Bash tool lists the plugin's `bin/agents`. |
| command-cap | `cat /proc/self/cgroup` in the Bash tool shows `claude.slice/command-`. A command that passes its cap is ended, and the session is told ([its README, "Install"](../command-cap/README.md#install)). |
| tell | `tell NAME 'TEXT'` in one session starts a turn in another one, idle and named so, that asks for permissions. The text shows there whole, as a message from another session. |

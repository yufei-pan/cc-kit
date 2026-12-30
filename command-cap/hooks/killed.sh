#!/bin/bash
# PostToolUseFailure: was it the cap? systemd keeps a scope that ran out of memory as failed; its name says which session's it was.
[[ $(cat) =~ \"session_id\":\ *\"([0-9a-f]{8}) ]] || exit 0
mine="command-${BASH_REMATCH[1]}-*"
slice=/sys/fs/cgroup$(systemctl --user show claude.slice -P ControlGroup 2> /dev/null)
killed=
for _ in {1..150}; do
    # Killed by the kernel and not yet gone? Read before systemd's list: a scope that ends in between would be in neither.
    dying=$(grep -ls 'oom_group_kill [1-9]' "$slice"/$mine/memory.events)
    failed=$(systemctl --user list-units --state=failed --plain --no-legend "$mine" 2> /dev/null | cut -d' ' -f1)
    for unit in $failed; do    # one can fail for another reason, such as a command that was over before systemd had moved it
        [ "$(systemctl --user show "$unit" -P Result 2> /dev/null)" != oom-kill ] || killed=1
    done
    # so that each is told once; a second later, for the hooks of commands that failed in the same moment, which look for it too
    [ -z "$failed" ] || { sleep 1; systemctl --user reset-failed $failed > /dev/null 2>&1; }
    [ -n "$dying" ] || break
    killed=1    # sure by now: another command that failed beside it may be the one that finds and resets its scope
    sleep 0.1    # 10,000 small processes took 10 s to end (2026-12-23)
done
[ -n "$killed" ] || exit 0    # it was not the cap
echo '{"hookSpecificOutput": {"hookEventName": "PostToolUseFailure", "additionalContext": "command-cap: a command of this session was ended with everything it started, for its memory: this one, one beside it, or one that an earlier command left running. It took more than one command may, or all commands together left none. Do not just run it again: find what grew, or use fewer workers. For a job known to need more: systemd-run --user --scope -q --slice=claude.slice --unit=command-${CLAUDE_CODE_SESSION_ID:0:8}-$$-more$RANDOM -p OOMPolicy=kill -p MemoryMax=SIZE -p MemorySwapMax=SIZE -- COMMAND (a command with a $ in it goes into a script file: -- bash FILE)"}}'

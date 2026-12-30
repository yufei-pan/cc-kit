# Sourced by the shell of each command (bash or zsh) before the command: moves this shell, and so all it starts, into a systemd scope
# of its own that caps its memory. Where the user's own systemd does not answer, the command runs all the same, with no cap.

# Puts the group that this shell is in into $at. The line `0::` is systemd's: an old net_cls hierarchy, which some VPN programs
# mount, stands before it. False where there is no such line (or no /proc).
command_cap_at() {
    local line
    at=
    { while read -r line; do case $line in 0::*) at=${line#0::} ;; esac; done < /proc/$$/cgroup; } 2> /dev/null
    [ -n "$at" ]
}

command_cap() {
    local n=0 at from end one=${COMMAND_CAP_ONE:-50} scope="command-${CLAUDE_CODE_SESSION_ID:0:8}-$$-$RANDOM.scope"
    one=${one%\%}
    case $one in [1-9] | [1-9][0-9] | 100) ;; *) one=50 ;; esac
    # When the machine itself runs out, the kernel takes a command before a session: 500 counts as half of the machine's memory on top of
    # its own (sessions have 0 to 200). Not 1000: a big leak that is no command, an MCP server's say, would outlive every command.
    echo 500 2> /dev/null >| /proc/$$/oom_score_adj
    # PartOf: a `systemctl --user stop` of the unit that the session runs in ends its commands too, as without this scope. A shell in a
    # group that is no unit (Claude Code's own memory limit makes one) names a unit that does no harm: systemd takes no other name.
    command_cap_at
    from=${at##*/}
    case $from in *.service | *.scope) ;; *) from=claude.slice ;; esac
    # MemoryMaxScale: a share of the machine's memory, 4294967295 for all of it. OOMPolicy=kill: what passes the cap ends whole.
    # CPUWeight: an equal share of a busy CPU for each command, whatever number of processes it has.
    busctl --user --timeout=60 call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.systemd1.Manager \
        StartTransientUnit 'ssa(sv)a(sa(sv))' "$scope" fail 7 PIDs au 1 $$ Slice s claude.slice OOMPolicy s kill CPUWeight t 100 \
        MemoryMaxScale u $((42949672 * one)) MemorySwapMaxScale u $((42949672 * one)) PartOf as 1 "$from" \
        0 > /dev/null 2>&1 || return 0
    # systemd has said yes; the move comes a moment later, and what the command started before it would stay outside. Both took up to
    # 11 s beside a storm (2026-12-23), so the 60 s are only against a hang. A sleep after some 10 ms leaves the CPU to systemd.
    end=$((SECONDS + 60))
    while (( SECONDS < end )) && command_cap_at && [ "${at##*/}" != "$scope" ]; do
        [ $((n += 1)) -lt 1000 ] || command sleep 0.02
    done
}
command_cap
unset -f command_cap command_cap_at

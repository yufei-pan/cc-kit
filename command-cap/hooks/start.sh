#!/bin/bash
# SessionStart: from now on each command of this session runs cap.sh first, in its own shell (Claude Code's docs, "Persist environment
# variables"). And the total for all commands of all sessions of this account together: until the next restart of the machine, as each
# session sets it. Last, this script takes a scope as a command does, to say so where there is none to be had.
[ -n "$CLAUDE_ENV_FILE" ] || exit 0
printf -v line '[ ! -r %q ] || . %q' "$CLAUDE_PLUGIN_ROOT/cap.sh" "$CLAUDE_PLUGIN_ROOT/cap.sh"
# once: a session starts again at /clear, after a compaction and at a resume, and its file can then have another number, beside the first
grep -qsxF -- "$line" "${CLAUDE_ENV_FILE%/*}"/* || printf '%s\n' "$line" >> "$CLAUDE_ENV_FILE"
# The total is all but 24 GB, as what the system and the sessions themselves need does not grow with the machine (measured: about 11 GB
# with one session open and 0.5 GB for each one more; old files in /tmp come on top), and room to spare: a machine that had none stood
# still for minutes before the kernel acted (2026-12-23). With less than 96 GB of memory the total is all but a quarter.
read -r _ machine _ < /proc/meminfo    # MemTotal, in KB
free=${COMMAND_CAP_FREE%%[ gG]*}
if [[ $free =~ ^[1-9][0-9]{0,3}$ ]] && [ $((free << 20)) -lt $machine ]; then
    free=$((free << 20))
else
    free=$((24 << 20))
    [ $free -le $((machine / 4)) ] || free=$((machine / 4))
fi
systemctl --user set-property --runtime claude.slice MemoryMax=$((machine - free))K > /dev/null 2>&1 &&
    . "$CLAUDE_PLUGIN_ROOT/cap.sh" && grep -qs '^0::.*/claude\.slice/command-' /proc/$$/cgroup ||
    echo '{"systemMessage": "command-cap: the commands of this session have NO memory cap: no systemd of this account answers on its D-Bus here (on a minimal Debian, install dbus-user-session and restart the machine), or it is older than 252."}'
exit 0

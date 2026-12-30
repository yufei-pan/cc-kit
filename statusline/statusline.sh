#!/usr/bin/env bash
# Claude Code status line: cwd (branch) │ model effort ⚡ │ ctx N%/size │ account 5h N% · 7d N% │ cache Nm │ ⧉ agents
# Run by the statusLine setting (README.md), with Claude Code's status line JSON on stdin; it prints one line and exits
# 0 whatever the input. No arguments, no options. Of the environment it reads STATUSLINE_ACCOUNT (the account's label,
# below), HOME and PWD, and PATH, as the programs it runs do, for every lookup; those read their own too: date TZ and
# the locale; git its GIT_ variables and HOME's .gitconfig, whose safe.directory decides whether a repository another
# user owns shows its branch; agents CLAUDE_CONFIG_DIR, or HOME without it. The setting re-runs it every 60 s
# (refreshInterval), idle or not: the cache countdown is in minutes, and without that timer an idle session runs it on
# its own only when a warm cache or a plan window it last handed ends, so one waiting on its background subagents would
# not show them change (its status line docs).
input=$(cat)

# One jq pass; fields are split on \x1f (not whitespace) so empty ones keep their position. A control character shows as `?`: a
# folder's name can hold a newline, that \x1f, or a code that the terminal obeys.
IFS=$'\x1f' read -r cwd model effort fast ctx ctx_size five five_reset seven seven_reset cache_exp transcript < <(
  printf '%s' "$input" | jq -r '
    def pct: if type == "number" then (. + 0.5 | floor | tostring) else "" end;
    def str: if . == null then "" else tostring | gsub("\\p{Cc}"; "?") end;
    [ (.workspace.current_dir // .cwd // "" | str),
      (.model.display_name | str),
      (.effort.level | str),
      (if .fast_mode == true then "1" else "" end),
      (.context_window.used_percentage | pct),
      (.context_window.context_window_size | str),
      (.rate_limits.five_hour.used_percentage | pct),
      (.rate_limits.five_hour.resets_at | str),
      (.rate_limits.seven_day.used_percentage | pct),
      (.rate_limits.seven_day.resets_at | str),
      (.prompt_cache.expires_at | str),
      (.transcript_path | str)
    ] | join("\u001f")' 2>/dev/null)
[ -z "$cwd" ] && cwd=$PWD

# The plugin's own agents (its bin/), by this script's path: the status line's PATH does not hold the plugin's bin/
case ${BASH_SOURCE[0]} in */*) agents=${BASH_SOURCE[0]%/*}/bin/agents ;; *) agents=bin/agents ;; esac
rst=$'\033[0m'; dim=$'\033[2m'
sep=" ${dim}│${rst} "
# Color for a percentage: red from 90, yellow from 70, otherwise the given default.
level() { if [ "$1" -ge 90 ]; then printf '\033[31m'; elif [ "$1" -ge 70 ]; then printf '\033[33m'; else printf '%s' "$2"; fi; }

# Path: ~ for home, and long paths keep the first and last two parts
p=$cwd
case $p in "$HOME") p='~' ;; "$HOME"/*) p="~${p#"$HOME"}" ;; esac
IFS=/ read -ra parts <<<"$p"
lead=""
[ "${#parts[@]}" -gt 0 ] && [ -z "${parts[0]}" ] && { lead=/; parts=("${parts[@]:1}"); }
[ "${#parts[@]}" -gt 4 ] && p="${lead}${parts[0]}/…/${parts[-2]}/${parts[-1]}"
line=$'\033[34m'"$p$rst"

# Git branch only inside a work tree (no optional locks, no network)
if [ -d "$cwd" ] && git -C "$cwd" --no-optional-locks rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  branch=$(git -C "$cwd" --no-optional-locks symbolic-ref --short -q HEAD 2>/dev/null \
    || git -C "$cwd" --no-optional-locks rev-parse --short HEAD 2>/dev/null)
  [ -n "$branch" ] && line+=$' \033[33m('"$branch)$rst"
fi

if [ -n "$model" ]; then
  line+="$sep"$'\033[36m'"$model$rst"
  [ -n "$effort" ] && line+=" $dim$effort$rst"
  [ -n "$fast" ] && line+=" ⚡"
fi

if [ -n "$ctx" ]; then
  size=""
  if [[ $ctx_size =~ ^[0-9]+$ ]]; then
    if [ "$ctx_size" -ge 1000000 ]; then size="/$((ctx_size / 1000000))M"; else size="/$((ctx_size / 1000))K"; fi
  fi
  line+="$sep$(level "$ctx" $'\033[35m')ctx $ctx%$size$rst"
else
  line+="$sep${dim}ctx --$rst"
fi

# Plan usage; reset time appears once a window is at 80% or more. (Claude Code drops a window once its resets_at
# passes, its status line docs say, so a passed reset never reaches this.)
# usage <label> <pct> <resets_at> <date format>
usage() {
  local s
  s="$(level "$2" "")$1 $2%"
  [ "$2" -ge 80 ] && [[ $3 =~ ^[0-9]+$ ]] && s+=" (resets $(date -d "@$3" "$4"))"
  printf '%s' "$s$rst"
}
# The account's label goes before the figures, or stands alone without them, when STATUSLINE_ACCOUNT hands one: its
# printable characters only, as a control character could break the row, and 16 of them at most: a label, not a text.
account=${STATUSLINE_ACCOUNT//[^[:print:]]}
account=${account:0:16}
limits=()
[ -n "$five" ] && limits+=("$(usage 5h "$five" "$five_reset" +%H:%M)")
[ -n "$seven" ] && limits+=("$(usage 7d "$seven" "$seven_reset" '+%a %H:%M')")
plan=${limits[0]}
[ "${#limits[@]}" -gt 1 ] && plan+=" $dim·$rst ${limits[1]}"
[ -n "$account" ] && plan="$account${plan:+ $plan}"
[ -n "$plan" ] && line+="$sep$plan"

# Prompt cache: minutes until it expires, or cold once it has
if [[ $cache_exp =~ ^[0-9]+$ ]]; then
  left=$(( (cache_exp - EPOCHSECONDS) / 60 ))
  if [ "$cache_exp" -gt "$EPOCHSECONDS" ]; then
    [ "$left" -lt 1 ] && left="<1"
    line+="$sep${dim}cache ${left}m$rst"
  else
    line+="$sep${dim}cache cold$rst"
  fi
fi

# This session's running subagents and what they run on, e.g. "⧉ sonnet/high ×2 · opus/xhigh"
if [ -n "$transcript" ] && [ -x "$agents" ]; then
  running=$("$agents" --brief "$transcript" 2>/dev/null)
  [ -n "$running" ] && line+="$sep"$'\033[36m'"⧉ $running$rst"
fi

printf '%s\n' "$line"

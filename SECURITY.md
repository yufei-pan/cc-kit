# Security

Report a hole through GitHub's private vulnerability report, not in an issue: the repository's Security tab, "Report a
vulnerability" (<https://github.com/yufei-pan/cc-kit/security/advisories/new>). Say which tool and commit, which version of
Claude Code, and what to do to see it. Never put a real key into a report: a made-up one of the same form shows it as well.

Reports are answered as best effort, with no promise of a time. Only the newest `stable` gets fixes, so look first whether
the hole is still there.

What counts most here:

- **secret-scrub lets a key through**, to the model or in a stored session, or `claude-scrub check` calls a file with a key in
  it clean.
- **A wrong answer by push-guard or permission-timeout**: a push that push-guard says it asks about runs unasked, or
  permission-timeout lets a call through that nobody allowed.
- **A tool runs, loads or trusts what a cloned repository holds**, only because a session was started in it.

push-guard and secret-scrub are there for accidents, not against an agent that wants to get past them. What each tool is
known not to cover is in [docs/limitations.md](docs/limitations.md) and
[secret-scrub/limitations.md](secret-scrub/limitations.md); a report that one of these does more harm than it says is welcome.

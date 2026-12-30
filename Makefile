# cc-kit. README.md, "Self-test", says what each target checks.
#   make test       validate every listed tool, then run every tool's tests
#   make self-test  the same less the long tests, after a look at Claude Code's version, and a skipped test fails it
.PHONY: help test self-test version-check tools validate mod-tests py-tests long-tests

PYTHON = python3
# The Python tests' runner; override it to run them elsewhere, e.g. in a container:
#   make test PYTEST='docker run ... python3 -m pytest -q'
# It is given pytest's arguments (the test folders, and --kit-skip-fails in the self-test) and must pass them on.
PYTEST = $(PYTHON) -m pytest -q
# What runs a tool's tests/long.py; overridden the same way. It is given that file's path and must pass on its exit code.
LONG = $(PYTHON) -B
CLAUDE = claude
# The timeouts only stop a hang (a test that loops), one value for every mod, sized for the
# slower mod, idle-compact, whose tests run hours of mocked clock: 44 s at a load of 13 to 19 and 176 s at 90 to 151 (the author's
# machine, 2.1.339, 2026-12-08). 900 s is about five times the slower run. validate took 1.5 to 1.9 s (2.1.336, 2026-12-04, loads of 22 to
# 29), and 30 s is 16 times that.
KIT_TIMEOUT_S = 900
VALIDATE_TIMEOUT_S = 30

# The released tools: the plugin folders tools.txt lists, one a line, in its order.
LISTED := $(shell cat tools.txt)
# A mod's tests are *.test.ts and *.test.tsx files run by Claude Code's kit; the other tools' (the hook tools' and
# statusline's) are test_*.py files run by pytest, with the kit's own tests (tests/: these checks and the skip rule)
# whenever that folder is there.
MODS := $(foreach t,$(LISTED),$(if $(wildcard $(t)/tests/*.test.ts $(t)/tests/*.test.tsx),$(t)))
PY_TOOLS := $(foreach t,$(LISTED),$(if $(wildcard $(t)/tests/test_*.py),$(t)))
PY_DIRS := $(strip $(addsuffix /tests,$(PY_TOOLS)) $(wildcard tests))
UNTESTED := $(filter-out $(MODS) $(PY_TOOLS),$(LISTED))
# A tool's tests that take minutes, or need programs that a machine which only installs the kit may lack, are started by its
# tests/long.py, in `make test` alone: the self-test runs before every install.
LONG_TESTS := $(wildcard $(addsuffix /tests/long.py,$(LISTED)))

help:
	@echo "make test       validate every listed tool, then run every tool's tests"
	@echo "make self-test  say whether Claude Code is the tested version, then make test less the long tests, with a skipped test counting as a failure"

test: tools validate mod-tests py-tests long-tests

# SKIP_FAILS as this target's own variable, which its prerequisites inherit, and no sub-make: a variable given to a
# sub-make on its command line travels in MAKEFLAGS to every make the tests start.
self-test: SKIP_FAILS = 1
self-test: version-check tools validate mod-tests py-tests

version-check:
	@want=$$(cat tested-claude-code-version) || exit 1; \
	command -v $(CLAUDE) >/dev/null || { echo "self-test: claude not found; the kit is tested on Claude Code $$want" >&2; exit 1; }; \
	have=$$($(CLAUDE) --version) || { echo "self-test: claude --version failed" >&2; exit 1; }; have=$${have%% *}; \
	if [ "$$have" = "$$want" ]; then echo "== Claude Code $$have, the tested version"; \
	else echo "== Claude Code here is $$have; the kit is tested on $$want. The tests go on: they say whether it works with yours, but for what only a session shows"; fi

# Nothing tested is no pass: no tool listed, or a listed tool with no tests, fails.
tools:
	@[ -n "$(strip $(LISTED))" ] || { echo "make: no tool listed: tools.txt names none, or is not there" >&2; exit 1; }
	@[ -z "$(strip $(UNTESTED))" ] || { echo "make: listed with no tests (tests/*.test.ts, tests/*.test.tsx or tests/test_*.py): $(strip $(UNTESTED))" >&2; exit 1; }

# One bounded run each; its output is shown only when it fails or runs past the timeout.
# Both calls of Claude Code must work at a person's terminal. `timeout` alone puts what it runs into a background process group,
# and there the system stops a program that sets the terminal's modes, as Claude Code does: the self-test hung, or failed at its
# limit. --foreground leaves it in make's own group (GNU's `timeout` and uutils' both). At the limit only Claude Code itself then
# gets the signal, and it ends what it started (seen on 2.1.358). And < /dev/null: with the terminal to read, Claude Code takes it
# into raw mode while it validates, so that Ctrl-C is then a byte that it reads, not a signal, and the run goes on.
validate:
	@echo "== claude plugin validate: $(LISTED)"
	@for p in $(addprefix ./,$(LISTED)); do \
		out=$$(timeout --foreground $(VALIDATE_TIMEOUT_S) $(CLAUDE) plugin validate "$$p" 2>&1 < /dev/null) || { printf '%s\n' "$$out"; \
		echo "make: claude plugin validate $$p failed, or ran past $(VALIDATE_TIMEOUT_S) s" >&2; exit 1; }; done

mod-tests:
	@for t in $(MODS); do echo "== $$t: claude plugin test"; \
		timeout --foreground $(KIT_TIMEOUT_S) $(CLAUDE) plugin test "./$$t" < /dev/null || { \
		echo "make: claude plugin test ./$$t failed, or ran past $(KIT_TIMEOUT_S) s" >&2; exit 1; }; done

# SKIP_FAILS=1 (the self-test) gives pytest --kit-skip-fails: a skipped test fails the run (conftest.py).
py-tests:
	@echo "== pytest: $(or $(PY_DIRS),nothing to run: no tool with Python tests listed and no tests/ folder)"
	@$(if $(PY_DIRS),$(PYTEST) $(if $(SKIP_FAILS),--kit-skip-fails) $(PY_DIRS),true)

long-tests:
	@for t in $(LONG_TESTS); do echo "== $$t"; $(LONG) $$t || { echo "make: $$t failed" >&2; exit 1; }; done

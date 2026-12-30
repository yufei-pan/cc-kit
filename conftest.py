"""The self-test's rule: with pytest's --kit-skip-fails, a skipped test, or a test file skipped as a whole, fails the run.

push-guard's, statusline's and the kit's own tests (tests/) skip, when a program they need is missing (push-guard's:
shfmt, or one of the shells its hook line is run by; statusline's: bash 5, jq, git or GNU find; the kit's own: jq, for
the tests of the README's `dropkey`), and a skip is not a pass: a missing shfmt is missing for push-guard too, a missing
shell leaves the hook line untested under a `sh` it may run under, and a program statusline's tests miss is one its line
or `agents` runs. A missing GNU `date` is not looked for: statusline's tests that need it fail (no skip covers it).
`make self-test` passes the option to pytest (through any runner given as PYTEST, which must pass pytest's arguments
on); `make test` doesn't, so a developer can run the rest without one program. An option and not an environment variable, because a runner that
starts pytest elsewhere (in a container, say) passes on its arguments but not the caller's environment.
"""

_skipped = []


def pytest_addoption(parser):
    parser.addoption('--kit-skip-fails', action='store_true',
                     help="a skipped test or test file fails the run (the kit's self-test sets it)")


def pytest_runtest_logreport(report):
    if report.skipped:
        _skipped.append(report.nodeid)


def pytest_collectreport(report):
    # a whole module skipped while it is collected (push-guard's tests without shfmt) never reaches a test report
    if report.skipped:
        _skipped.append(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    if _skipped and session.config.getoption('kit_skip_fails') and session.exitstatus == 0:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    if _skipped and config.getoption('kit_skip_fails'):
        terminalreporter.write_line(f'self-test: {len(_skipped)} skipped (a test or a whole test file), and a skip is not a pass:', red=True)
        for nodeid in _skipped:
            terminalreporter.write_line(f'  {nodeid}')

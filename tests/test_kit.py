"""Tests for the kit's own skeleton: the Makefile's checks, conftest.py's skip rule, and the README's lines that link a tool,
take a link away and take a key out of settings.json. Each runs in a temporary copy (the Makefile, conftest.py and the
tested-version file, with a made-up tools.txt, a stub `claude` and, where a test records what pytest is given, a stub runner;
for the README's lines a made-up Claude folder), so the tests write only in their temporary folders and no real Claude Code is
run. They need make and coreutils' timeout, as `make test` does, and jq."""
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

KIT = Path(__file__).resolve().parents[1]


class Kit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for name in ('Makefile', 'conftest.py', 'tested-claude-code-version'):
            (self.dir / name).write_bytes((KIT / name).read_bytes())
        self.version = (KIT / 'tested-claude-code-version').read_text().strip()

    def listed(self, tools, tested=(), mods=None):
        """A tools.txt with these tools; the ones in `tested` get a Python test file, and the ones in `mods` (a dict:
        tool -> file name) that mod test file."""
        (self.dir / 'tools.txt').write_text(''.join(f'{t}\n' for t in tools))
        for tool in tools:
            (self.dir / tool / 'tests').mkdir(parents=True, exist_ok=True)
            if tool in tested:
                (self.dir / tool / 'tests' / f'test_{tool}.py').write_text('def test_ok():\n    pass\n')
            if mods and tool in mods:
                (self.dir / tool / 'tests' / mods[tool]).write_text('// a mod test\n')

    def kit_tests(self):
        """The copy's own tests/ folder, as the kit has one."""
        (self.dir / 'tests').mkdir(exist_ok=True)
        (self.dir / 'tests' / 'test_kit.py').write_text('def test_ok():\n    pass\n')

    def script(self, name, body):
        path = self.dir / 'bin' / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'#!/bin/sh\n{body}\n')
        path.chmod(0o755)
        return str(path)

    def claude(self, validate='exit 0', test='exit 0', version=None):
        """A stub `claude`: --version prints `version` (the tested one by default), plugin validate runs `validate`,
        plugin test runs `test`."""
        return self.script('claude', f'case "$1 $2" in\n'
                                     f'  "--version "*) echo "{version or self.version} (Claude Code)";;\n'
                                     f'  "plugin validate") {validate};;\n'
                                     f'  "plugin test") {test};;\n'
                                     f'  *) exit 0;;\nesac')

    def make(self, *args, timeout=60):
        return subprocess.run(['make', '--no-print-directory', '-C', str(self.dir), *args], capture_output=True,
                              text=True, timeout=timeout)

    def test_nothing_listed_fails(self):
        self.listed([])
        done = self.make('test', f'CLAUDE={self.claude()}')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('make: no tool listed', done.stderr)
        (self.dir / 'tools.txt').unlink()
        done = self.make('tools')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('make: no tool listed', done.stderr)

    def test_the_kits_own_list_names_every_plugin_folder(self):
        folders = {path.parents[1].name for path in KIT.glob('*/.claude-plugin/plugin.json')}
        self.assertEqual(sorted((KIT / 'tools.txt').read_text().split('\n')[:-1]), sorted(folders))

    def test_every_manifest_names_its_folder(self):
        # A tool's id is its manifest's name, NAME@skills-dir; the README's lines have the folder's.
        names = {path.parents[1].name: json.loads(path.read_text())['name'] for path in KIT.glob('*/.claude-plugin/plugin.json')}
        self.assertEqual(names, {folder: folder for folder in names})

    def test_a_listed_tool_with_no_tests_fails(self):
        self.listed(['a', 'b'], tested=['a'])
        done = self.make('test', f'CLAUDE={self.claude()}')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('make: listed with no tests (tests/*.test.ts, tests/*.test.tsx or tests/test_*.py): b',
                      done.stderr)
        self.listed(['a', 'b'], tested=['a', 'b'])
        self.assertEqual(self.make('tools').returncode, 0)

    def test_a_mod_whose_tests_are_all_tsx_counts_as_tested(self):
        self.listed(['m'], mods={'m': 'view.test.tsx'})
        done = self.make('tools')
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_version_check_says_when_claude_is_not_found(self):
        done = self.make('version-check', 'CLAUDE=/nonexistent/claude')
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(f'self-test: claude not found; the kit is tested on Claude Code {self.version}', done.stderr)
        self.assertEqual(self.make('version-check', f'CLAUDE={self.claude()}').returncode, 0)

    def test_on_another_version_the_self_test_names_both_and_goes_on(self):
        self.listed(['a'], tested=['a'])
        record = self.dir / 'pytest-args'
        pytest = self.script('pytest', f'echo "$@" >> {record}')
        done = self.make('self-test', f'CLAUDE={self.claude(version="0.0.1")}', f'PYTEST={pytest}')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(f'== Claude Code here is 0.0.1; the kit is tested on {self.version}.', done.stdout)
        self.assertEqual(record.read_text(), '--kit-skip-fails a/tests\n')

    # The hanging stubs below print their line as they start, then sleep 60 s, and are stopped at 5 s: such a stub, run
    # through `timeout` as make runs it, printed its line within 3.1 ms in each of 200 runs (median 0.56 ms; in the
    # container these tests run in, on the author's machine, 2026-12-04, a 1-minute load average of 16), so 5 s is over
    # 1,600 times the slowest start measured, and the run still ends far inside the 30 s asserted.
    HANG_TIMEOUT_S = 5

    def test_a_validate_that_hangs_is_stopped_at_its_timeout_and_shown(self):
        self.listed(['a'], tested=['a'])
        started = time.monotonic()
        done = self.make('validate', f'CLAUDE={self.claude("echo half a report; exec sleep 60")}',
                         f'VALIDATE_TIMEOUT_S={self.HANG_TIMEOUT_S}')
        self.assertLess(time.monotonic() - started, 30)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('half a report', done.stdout)  # its output so far, shown once
        self.assertIn(f'make: claude plugin validate ./a failed, or ran past {self.HANG_TIMEOUT_S} s', done.stderr)

    def test_a_mod_test_that_hangs_is_stopped_at_its_timeout_and_named(self):
        self.listed(['m'], mods={'m': 'm.test.ts'})
        started = time.monotonic()
        done = self.make('mod-tests', f'CLAUDE={self.claude(test="echo half a run; exec sleep 60")}',
                         f'KIT_TIMEOUT_S={self.HANG_TIMEOUT_S}')
        self.assertLess(time.monotonic() - started, 30)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn('half a run', done.stdout)
        self.assertIn(f'make: claude plugin test ./m failed, or ran past {self.HANG_TIMEOUT_S} s', done.stderr)

    def terminal_claude(self, hangs=None):
        """A stand-in `claude` that does with a person's terminal what the real one does: it sets the modes of each of its
        standard streams that is the terminal (the system stops a program that does that from a background process group),
        and takes one that it reads into raw mode (Ctrl-C is then a byte to it, no signal). With `hangs` ('validate' or
        'test'), that call makes a file `hanging` and does not end for a minute."""
        path = self.dir / 'bin' / 'claude'
        path.parent.mkdir(exist_ok=True)
        path.write_text(f'''#!{sys.executable}
import os, sys, termios, time, tty
if sys.argv[1] == '--version':
    print('{self.version} (Claude Code)')
    sys.exit()
for fd in (0, 1, 2):
    if os.isatty(fd):
        termios.tcsetattr(fd, termios.TCSADRAIN, termios.tcgetattr(fd))
        if fd == 0:
            tty.setraw(fd)
if sys.argv[2] == {hangs!r}:
    open({str(self.dir / 'hanging')!r}, 'w').close()
    time.sleep(60)
''')
        path.chmod(0o755)
        return str(path)

    # The wait for a run at a terminal, which ends in about a second when all is well. Without the Makefile's care it ends at
    # HANG_TIMEOUT_S, or never (uutils' timeout is itself stopped with the program), and then this ends it.
    TERMINAL_WAIT_S = 30

    def at_a_terminal(self, *args, ctrl_c_at=None):
        """`make ARGS` as somebody types it at a prompt: in a new session whose controlling terminal is a new pseudo-terminal,
        with that terminal as its standard streams, make's process group the foreground one. With `ctrl_c_at`, Ctrl-C is typed
        once that file is there. Returns make's exit status (None: it was still running after TERMINAL_WAIT_S) and what showed."""
        pid, terminal = pty.fork()
        if pid == 0:
            try:
                # as at a prompt: a runner that was started in the background ignores some of these, and passes that on
                for number in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTSTP, signal.SIGTTIN, signal.SIGTTOU):
                    signal.signal(number, signal.SIG_DFL)
                os.execvp('make', ['make', '--no-print-directory', '-C', str(self.dir), *args])
            finally:
                os._exit(127)
        shown, status, end = b'', None, time.monotonic() + self.TERMINAL_WAIT_S
        try:
            while time.monotonic() < end:
                if ctrl_c_at and ctrl_c_at.exists():
                    os.write(terminal, b'\x03')
                    ctrl_c_at = None
                if select.select([terminal], [], [], 0.05)[0]:
                    try:
                        more = os.read(terminal, 65536)
                    except OSError:    # nothing holds the terminal any more, and all of it is read
                        more = b''
                    if more:
                        shown += more
                        continue
                    time.sleep(0.05)
                if status is not None:
                    break
                done, value = os.waitpid(pid, os.WNOHANG)
                if done:
                    status = os.waitstatus_to_exitcode(value)
        finally:
            for stat in Path('/proc').glob('[0-9]*/stat'):    # what is left of that session, a stopped program too
                try:
                    # bytes: the system cuts a program's name at 15 of them, in the middle of a letter too
                    if int(stat.read_bytes().rsplit(b')', 1)[1].split()[3]) == pid:
                        os.kill(int(stat.parent.name), signal.SIGKILL)
                except OSError:
                    pass
            if status is None:
                os.waitpid(pid, 0)
            os.close(terminal)
        return status, shown.decode(errors='replace')

    def test_at_a_terminal_the_self_test_is_not_stopped(self):
        self.listed(['m'], mods={'m': 'm.test.ts'})
        status, shown = self.at_a_terminal('self-test', f'CLAUDE={self.terminal_claude()}', 'PYTEST=true',
                                           f'VALIDATE_TIMEOUT_S={self.HANG_TIMEOUT_S}', f'KIT_TIMEOUT_S={self.HANG_TIMEOUT_S}')
        self.assertEqual(status, 0, shown)
        self.assertIn('== m: claude plugin test', shown)

    def test_at_a_terminal_ctrl_c_ends_the_self_test(self):
        self.listed(['m'], mods={'m': 'm.test.ts'})
        for call, after in (('validate', '== m: claude plugin test'), ('test', '== pytest')):
            with self.subTest(call):
                (self.dir / 'hanging').unlink(missing_ok=True)
                status, shown = self.at_a_terminal('self-test', f'CLAUDE={self.terminal_claude(hangs=call)}', 'PYTEST=true',
                                                   ctrl_c_at=self.dir / 'hanging')
                self.assertTrue((self.dir / 'hanging').exists(), shown)
                self.assertIsNotNone(status, shown)    # Ctrl-C ended it, long before the minute that the stand-in takes
                self.assertNotEqual(status, 0, shown)
                self.assertNotIn(after, shown)    # and the run with it, not the one call alone

    def test_a_failing_mod_test_fails_both_targets_and_is_named(self):
        self.listed(['m'], mods={'m': 'm.test.ts'})
        claude = self.claude(test='exit 1')
        for target in ('test', 'self-test'):
            with self.subTest(target=target):
                done = self.make(target, f'CLAUDE={claude}', 'PYTEST=true')
                self.assertNotEqual(done.returncode, 0)
                self.assertRegex(done.stderr, r'make: claude plugin test \./m failed, or ran past \d+ s')  # the Makefile's KIT_TIMEOUT_S

    def test_a_failing_python_run_fails_both_targets(self):
        self.listed(['a'], tested=['a'])
        pytest = self.script('pytest', 'exit 1')
        for target in ('test', 'self-test'):
            with self.subTest(target=target):
                done = self.make(target, f'CLAUDE={self.claude()}', f'PYTEST={pytest}')
                self.assertNotEqual(done.returncode, 0)
                self.assertIn('py-tests', done.stderr)  # make names the step that failed

    def test_the_kits_own_tests_are_run_with_the_tools_and_with_mods_alone(self):
        self.kit_tests()
        record = self.dir / 'pytest-args'
        pytest = self.script('pytest', f'echo "$@" >> {record}')
        self.listed(['a', 'm'], tested=['a'], mods={'m': 'm.test.ts'})
        self.assertEqual(self.make('test', f'CLAUDE={self.claude()}', f'PYTEST={pytest}').returncode, 0)
        self.listed(['m'], mods={'m': 'm.test.ts'})  # no hook tool listed: the kit's own tests still run
        self.assertEqual(self.make('test', f'CLAUDE={self.claude()}', f'PYTEST={pytest}').returncode, 0)
        self.assertEqual(record.read_text().splitlines(), ['a/tests tests', 'tests'])

    def test_the_self_test_gives_pytest_the_skip_option_and_make_test_does_not(self):
        self.listed(['a'], tested=['a'])
        record = self.dir / 'pytest-args'
        pytest = self.script('pytest', f'echo "$@" >> {record}')
        claude = self.claude()
        self.assertEqual(self.make('test', f'CLAUDE={claude}', f'PYTEST={pytest}').returncode, 0)
        self.assertEqual(self.make('self-test', f'CLAUDE={claude}', f'PYTEST={pytest}').returncode, 0)
        self.assertEqual(record.read_text().splitlines(), ['a/tests', '--kit-skip-fails a/tests'])

    def test_a_tools_long_tests_run_in_make_test_alone_and_fail_it(self):
        self.listed(['a', 'b'], tested=['a', 'b'])
        (self.dir / 'a' / 'tests' / 'long.py').write_text('')
        record, claude = self.dir / 'long-args', self.claude()
        for code, target, ran in ((0, 'test', True), (1, 'test', True), (1, 'self-test', False)):
            with self.subTest(code=code, target=target):
                record.write_text('')
                long = self.script('long', f'echo "$@" >> {record}; exit {code}')
                done = self.make(target, f'CLAUDE={claude}', 'PYTEST=true', f'LONG={long}')
                self.assertEqual(record.read_text().split(), ['a/tests/long.py'] if ran else [])
                self.assertEqual(done.returncode == 0, not (code and ran), done.stderr)
                self.assertEqual('make: a/tests/long.py failed' in done.stderr, bool(code and ran))

    def test_the_self_test_hands_the_runner_no_make_variable_of_its_own(self):
        # A variable given to a sub-make on its command line travels in MAKEFLAGS to every make the tests start, so the
        # test above, run by `make self-test` with a runner that keeps the environment, would see the self-test's own.
        self.listed(['a'], tested=['a'])
        record = self.dir / 'pytest-makeflags'
        pytest = self.script('pytest', f'echo "[$MAKEFLAGS]" >> {record}')
        self.assertEqual(self.make('self-test', f'CLAUDE={self.claude()}', f'PYTEST={pytest}').returncode, 0)
        self.assertNotIn('SKIP_FAILS', record.read_text())

    def pytest(self, *args):
        (self.dir / 'pytest.ini').write_text('[pytest]\naddopts = -p no:cacheprovider\n')
        (self.dir / 'test_skips.py').write_text('import unittest\n\n\ndef test_ok():\n    pass\n\n\n'
                                                'def test_skipped():\n    raise unittest.SkipTest("no program")\n')
        return subprocess.run([sys.executable, '-m', 'pytest', '-q', *args, str(self.dir)], capture_output=True,
                              text=True, timeout=60, cwd=self.dir, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))

    def test_a_skip_fails_the_run_only_with_the_option(self):
        self.assertEqual(self.pytest().returncode, 0)
        done = self.pytest('--kit-skip-fails')
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('self-test: 1 skipped (a test or a whole test file), and a skip is not a pass:', done.stdout)
        self.assertIn('test_skips.py::test_skipped', done.stdout)

    def test_a_test_file_skipped_as_a_whole_fails_it_too(self):
        (self.dir / 'pytest.ini').write_text('[pytest]\naddopts = -p no:cacheprovider\n')
        (self.dir / 'test_module.py').write_text('import unittest\nraise unittest.SkipTest("no shfmt")\n')
        (self.dir / 'test_other.py').write_text('def test_ok():\n    pass\n')
        done = subprocess.run([sys.executable, '-m', 'pytest', '-q', '--kit-skip-fails', str(self.dir)],
                              capture_output=True, text=True, timeout=60, cwd=self.dir)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('test_module.py', done.stdout)


def blocks():
    return re.findall(r'(?ms)^```sh\n(.*?)^```', (KIT / 'README.md').read_text())


class TheReadmesLinks(unittest.TestCase):
    """The README's lines that link the tools and take a link away, run as they stand there, with a space in every path."""

    def test_they_link_two_tools_take_one_away_and_leave_what_is_somebodys_own(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / 'a folder'
            clone, skills = config / 'cc-kit', config / 'skills'
            for tool in ('push-guard', 'permission-timeout'):
                (clone / tool).mkdir(parents=True)
                (clone / tool / 'README.md').write_text(tool)
            link, = (b for b in blocks() if 'mkdir -p ../skills' in b)
            remove, = (b for b in blocks() if b.startswith('rm "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/'))

            def sh(lines):
                return subprocess.run(['sh', '-c', lines], cwd=tmp, capture_output=True, text=True, timeout=60,
                                      env={'PATH': os.environ['PATH'], 'HOME': '/nonexistent', 'CLAUDE_CONFIG_DIR': str(config)}).returncode
            self.assertEqual(sh(link), 0)
            self.assertEqual({p.name: os.readlink(p) for p in skills.iterdir()}, {t: f'../cc-kit/{t}' for t in ('push-guard', 'permission-timeout')})  # relative: the Claude folder may move
            self.assertNotEqual(sh(link), 0)  # the names are taken now
            self.assertEqual(sh(remove), 0)
            self.assertEqual(sorted(os.listdir(skills)), ['permission-timeout'])
            (skills / 'permission-timeout').unlink()
            (skills / 'push-guard').mkdir()
            (skills / 'push-guard' / 'SKILL.md').write_text('mine')
            self.assertNotEqual(sh(link), 0)  # the other one is linked all the same
            self.assertNotEqual(sh(remove), 0)
            self.assertEqual(os.listdir(skills / 'push-guard'), ['SKILL.md'])
            self.assertTrue((skills / 'permission-timeout').is_symlink())
            self.assertEqual([os.listdir(clone / t) for t in ('push-guard', 'permission-timeout')], [['README.md']] * 2)

    def test_a_second_folder_gets_its_link_and_where_no_clone_is_nothing_is_made(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, second = Path(tmp) / 'a home', Path(tmp) / 'a second folder'
            home.mkdir()
            first, = (b for b in blocks() if 'mkdir -p ../skills' in b)
            other, = (b for b in blocks() if '"${CLAUDE_CONFIG_DIR:?}/skills"' in b)

            def sh(lines, **env):
                return subprocess.run(['sh', '-c', lines], cwd=home, capture_output=True, text=True, timeout=60,
                                      env={'PATH': os.environ['PATH'], 'HOME': str(home), **env}).returncode
            for lines, env in ((first, {}), (other, {'CLAUDE_CONFIG_DIR': str(second)})):
                self.assertNotEqual(sh(lines, **env), 0)
                self.assertEqual((os.listdir(tmp), os.listdir(home)), (['a home'], []))
            clone = home / '.claude' / 'cc-kit'
            (clone / 'push-guard').mkdir(parents=True)
            self.assertNotEqual(sh(other), 0)  # the variable is not set
            self.assertEqual(sh(other, CLAUDE_CONFIG_DIR=str(second)), 0)
            self.assertTrue(os.path.samefile(second / 'skills' / 'push-guard', clone / 'push-guard'))


@unittest.skipUnless(shutil.which('jq'), 'needs jq')
class TheReadmesRemoval(unittest.TestCase):
    """The README's `dropkey`, pasted into sh with a Claude folder that has a space in its path."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / 'a folder'
        self.config.mkdir()
        self.settings = self.config / 'settings.json'
        self.function, = (b for b in blocks() if b.startswith('dropkey() {'))
        self.keys = [line for b in blocks() for line in b.splitlines() if line.startswith('dropkey ')]

    def sh(self, line):
        return subprocess.run(['sh', '-c', self.function + line], capture_output=True, text=True, timeout=60,
                              env={'PATH': os.environ['PATH'], 'HOME': '/nonexistent', 'CLAUDE_CONFIG_DIR': str(self.config)})

    def test_each_dropkey_line_takes_its_key_alone(self):
        ours = {'promptCacheTtl': '1h', 'subagentPromptCacheTtl': '1h', 'precomputeCompactionEnabled': False, 'switchModelsOnFlag': False,
                'env': {'CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS': '100000', 'MINE': '1'}, 'pluginConfigs': {'ask-hold@skills-dir': {'options': {}}},
                'permissions': {'allow': ['Bash(ls)', 'Bash(tell:*)', 'Bash(agent-handover:*)']},
                'statusLine': {'type': 'command', 'command': 'bash "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/statusline/statusline.sh"'}}
        left = {'env': {'MINE': '1'}, 'pluginConfigs': {}, 'permissions': {'allow': ['Bash(ls)']}}
        mine = {'statusLine': {'type': 'command', 'command': 'mine.sh'}, 'model': 'opus'}
        for before, after in ((ours, left), (mine, mine), ({}, {})):
            self.settings.write_text(json.dumps(before))
            done = self.sh('\n'.join(self.keys))
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(json.loads(self.settings.read_text()), after)

    def test_dropkey_keeps_the_mode_a_link_and_a_file_that_it_cannot_read(self):
        target = self.config / 'mine.json'
        target.write_text('{"model": "opus", "x": 1}')
        target.chmod(0o640)
        self.settings.symlink_to(target)
        self.assertEqual(self.sh('dropkey .x').returncode, 0)
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual((json.loads(target.read_text()), target.stat().st_mode & 0o777), ({'model': 'opus'}, 0o640))
        for text in ('', '{"x": 1,'):
            target.write_text(text)
            self.assertNotEqual(self.sh('dropkey .x').returncode, 0)
            self.assertEqual(target.read_text(), text)
        self.assertEqual(sorted(os.listdir(self.config)), ['mine.json', 'settings.json'])  # no .new left


if __name__ == '__main__':
    unittest.main()

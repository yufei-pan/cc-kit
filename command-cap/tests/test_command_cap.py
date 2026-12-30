"""Tests for command-cap: what a session's start leaves for its commands, how a command's own shell asks systemd for a capped scope and
then runs the command unchanged, and what a failed command is told.

busctl and systemctl are stand-ins that write down their arguments, and a file stands in for /proc/PID/cgroup, into which the busctl
that says yes writes the scope, as the kernel does after the move. That a real scope ends a runaway alone was tried on a real systemd
with real kills (README.md, "How it was tried")."""
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

FOLDER = Path(__file__).resolve().parents[1]
SESSION = 'a1b2c3d4-1111-2222-3333-444455556666'
# As beside a VPN program that mounts an old hierarchy: the kernel lists that one first.
GROUP = '1:net_cls:/\n0::/user.slice/user-1.slice/user@1.service/app.slice/zellij.service\n'
MOVE = '''for a; do case $a in command-*.scope) printf '1:net_cls:/\\n0::/user.slice/claude.slice/%s\\n' "$a" > "HOME/cgroup" ;; esac; done'''


class CommandCap(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix='cap '))    # a space in the path, as a home folder may have
        self.addCleanup(shutil.rmtree, self.home)
        (self.home / 'bin').mkdir()
        self.folder = self.home / 'command-cap'
        shutil.copytree(FOLDER, self.folder, ignore=shutil.ignore_patterns('tests'))
        for name in ('cap.sh', 'hooks/start.sh'):
            script = self.folder / name
            text = script.read_text()
            self.assertIn('/proc/$$/cgroup', text)
            script.write_text(text.replace('/proc/$$/cgroup', f'"{self.home}/cgroup"'))
        self.env_files = self.home / 'session env' / 'a1b2c3d4'
        self.env_files.mkdir(parents=True)
        self.stand_in('busctl', MOVE)
        self.stand_in('systemctl', 'exit 0')

    def stand_in(self, name, body):
        path = self.home / 'bin' / name
        path.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" >> "{self.home}/{name}.args"\n{body.replace("HOME", str(self.home))}\n')
        path.chmod(0o755)

    def args(self, name):
        path = self.home / f'{name}.args'
        return path.read_text().split('\n')[:-1] if path.exists() else []

    def run_it(self, *argv, stdin='', group=GROUP, **env):
        if group is not None:
            (self.home / 'cgroup').write_text(group)
        return subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=60, env={
            'PATH': f"{self.home / 'bin'}:{os.environ['PATH']}", 'HOME': str(self.home), 'CLAUDE_CODE_SESSION_ID': SESSION, **env})

    def start(self, number=0, **env):
        return self.run_it(self.folder / 'hooks' / 'start.sh', stdin='{}', CLAUDE_PLUGIN_ROOT=str(self.folder),
                           CLAUDE_ENV_FILE=str(self.env_files / f'sessionstart-hook-{number}.sh'), **env)

    def command(self, text, *args, **env):
        (self.home / 'busctl.args').unlink(missing_ok=True)    # what the starts asked for
        # as Claude Code does: every file of the session's folder, then the command
        return self.run_it('/bin/bash', '-c', f'for f in "$ENV_FILES"/*; do . "$f"; done\n{text}', 'name', *args, stdin='from stdin',
                           ENV_FILES=str(self.env_files), **env)

    def test_a_command_asks_for_its_scope_once_and_then_runs_unchanged(self):
        # A session starts again at /clear, after each compaction and at a resume. Its file is numbered by the hook's place among those
        # that run at such a start, so that a hook of another plugin that leaves one out changes the number.
        for number in (1, 1, 0, 2):
            done = self.start(number)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        done = self.command('printf "%s|" "$1" "$0" "$$" "$(type -t command_cap)"; cat; exit 7', 'a  b')
        shell = done.stdout.split('|')[2]
        self.assertEqual((done.returncode, done.stdout, done.stderr), (7, f'a  b|name|{shell}||from stdin', ''))
        args = self.args('busctl')
        self.assertEqual(args.count('StartTransientUnit'), 1)
        self.assertIn('--user', args)
        i = args.index('PIDs')
        self.assertEqual(args[i:i + 4], ['PIDs', 'au', '1', shell])
        self.assertRegex(args[i - 3], rf'^command-a1b2c3d4-{shell}-\d+\.scope$')
        for words in (['Slice', 's', 'claude.slice'], ['OOMPolicy', 's', 'kill'], ['CPUWeight', 't', '100'],
                      ['MemoryMaxScale', 'u', '2147483600'], ['MemorySwapMaxScale', 'u', '2147483600'], ['PartOf', 'as', '1']):
            i = args.index(words[0])
            self.assertEqual(args[i:i + len(words)], words)
        self.assertEqual(args[args.index('PartOf') + 3], 'zellij.service')
        # systemd takes a unit's name alone, and the group a session is in may be none
        self.command('true', group='0::/user.slice/a-group-of-claude-code\n')
        self.assertEqual(self.args('busctl')[self.args('busctl').index('PartOf') + 3], 'claude.slice')

    def test_the_command_waits_until_it_is_in_its_scope_and_no_longer(self):
        self.start()
        self.stand_in('busctl', f'(sleep 0.5; {MOVE}) > /dev/null 2>&1 &')    # systemd's yes comes before the move
        began = time.monotonic()
        done = self.command('cat "$HOME/cgroup"')
        self.assertRegex(done.stdout, r'0::/user.slice/claude.slice/command-a1b2c3d4-\d+-\d+\.scope\n$')
        self.assertLess(time.monotonic() - began, 20)    # and not the 60 s against a hang
        for group in ('1:name=systemd:/user.slice\n', None):    # only the old hierarchies, or no /proc: no scope can be seen to wait for
            with self.subTest(group=group):
                (self.home / 'cgroup').unlink(missing_ok=True)
                self.stand_in('busctl', 'exit 0')
                began = time.monotonic()
                done = self.command('echo ran', group=group)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, 'ran\n', ''))
                self.assertLess(time.monotonic() - began, 20)

    def test_one_commands_share(self):
        # with a percent sign or without; what is no share of 1 to 100 is the default
        self.start()
        for given, scale in ((None, '2147483600'), ('60', '2576980320'), ('60%', '2576980320'), ('100', '4294967200'),
                             ('100G', '2147483600'), ('120', '2147483600'), ('08', '2147483600'), ('0', '2147483600'), ('', '2147483600')):
            with self.subTest(given):
                done = self.command('echo ran; cat /proc/$$/oom_score_adj', **({} if given is None else {'COMMAND_CAP_ONE': given}))
                self.assertEqual((done.stdout, done.stderr), ('ran\n500\n', ''))    # and taken by the kernel before a session
                self.assertIn(scale, self.args('busctl'))

    def test_what_all_commands_leave_free(self):
        machine = int(Path('/proc/meminfo').read_text().split()[1])
        half = (machine >> 20) // 2 or 1    # a number the user gives is taken, also one over the default's quarter
        default = min(24 << 20, machine // 4)
        for given, free in ((None, default), (f'{half}', half << 20), (f'{half}G', half << 20), (f'{half} GB', half << 20),
                            ('0', default), ('none', default), ('9999', default)):
            with self.subTest(given):
                (self.home / 'systemctl.args').unlink(missing_ok=True)
                self.start(**({} if given is None else {'COMMAND_CAP_FREE': given}))
                self.assertIn(f'MemoryMax={machine - free}K', self.args('systemctl'))

    def test_a_session_whose_commands_get_no_cap_says_so(self):
        self.assertEqual(self.start().stdout, '')
        # A systemd older than 252 sets the total, and refuses a command's scope (it knows no OOMPolicy there); one that says yes and
        # moves nothing gives no cap either; and with no systemd there is neither.
        for busctl, systemctl, group in (('exit 1', 'exit 0', GROUP), ('exit 0', 'exit 0', '1:name=systemd:/\n'), (MOVE, 'exit 1', GROUP)):
            with self.subTest(busctl=busctl, systemctl=systemctl):
                self.stand_in('busctl', busctl)
                self.stand_in('systemctl', systemctl)
                done = self.start(group=group)
                told = json.loads(done.stdout)['systemMessage']
                self.assertIn('NO memory cap', told)
                # a minimal Debian has a systemd that answers `systemctl --user`, and no D-Bus for it: the package is named
                self.assertIn('dbus-user-session', told)
                self.assertEqual((done.returncode, done.stderr), (0, ''))

    def test_the_command_runs_where_no_systemd_answers_and_where_the_folder_is_gone(self):
        self.start()
        self.stand_in('busctl', 'echo no bus; echo no bus >&2; exit 1')
        done = self.command('echo ran')
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, 'ran\n', ''))
        shutil.rmtree(self.folder)
        done = self.command('echo ran')
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, 'ran\n', ''))

    def test_a_start_with_no_env_file_does_nothing(self):
        done = self.run_it(self.folder / 'hooks' / 'start.sh', stdin='{}', CLAUDE_PLUGIN_ROOT=str(self.folder))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))

    def killed(self):
        return self.run_it(self.folder / 'hooks' / 'killed.sh', stdin=json.dumps(
            {'session_id': SESSION, 'hook_event_name': 'PostToolUseFailure', 'tool_name': 'Bash', 'error': 'Exit code 1'}))

    def test_a_failed_command_is_told_of_the_cap_only_when_it_was_the_cap(self):
        done = self.killed()
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        units = '''case " $* " in
            *" list-units "*) printf 'command-a1b2c3d4-%s.scope loaded failed failed x\\n' 77-5 88-6 ;;
            *" command-a1b2c3d4-77-5.scope "*) echo resources ;;
            *" command-a1b2c3d4-88-6.scope "*) echo WHY ;;
        esac'''
        self.stand_in('systemctl', units.replace('WHY', 'resources'))    # over before systemd had moved it, say
        self.assertEqual(self.killed().stdout, '')
        self.stand_in('systemctl', units.replace('WHY', 'oom-kill'))
        told = json.loads(self.killed().stdout)['hookSpecificOutput']
        self.assertEqual(told['hookEventName'], 'PostToolUseFailure')
        self.assertIn('command-cap:', told['additionalContext'])
        for words in ('a command of this session', '--unit=command-${CLAUDE_CODE_SESSION_ID:0:8}-', '-p OOMPolicy=kill'):
            self.assertIn(words, told['additionalContext'])    # and a job that is given more is told of in the same way
        args = self.args('systemctl')
        self.assertIn('command-a1b2c3d4-*', args)    # this session's alone
        self.assertEqual(args[len(args) - args[::-1].index('reset-failed'):], ['command-a1b2c3d4-77-5.scope', 'command-a1b2c3d4-88-6.scope'])    # so it is told once

    def test_a_hook_that_saw_a_scope_dying_tells_though_another_one_was_first(self):
        # A command that failed beside the killed one has its hook too. The first of the two to find the ended scope resets it, and the
        # other one then finds nothing more.
        scope = self.home / 'slice' / 'command-a1b2c3d4-77-5.scope'
        scope.mkdir(parents=True)
        (scope / 'memory.events').write_text('oom 1\noom_group_kill 1\n')
        self.stand_in('systemctl', '''case " $* " in
            *" show claude.slice "*) echo "/../../..HOME/slice" ;;
            *" list-units "*) rm -rf "HOME/slice/command-a1b2c3d4-77-5.scope" ;;
        esac''')
        self.assertIn('command-cap:', json.loads(self.killed().stdout)['hookSpecificOutput']['additionalContext'])
        self.assertEqual(self.killed().stdout, '')    # and nothing at the next failure

    def test_the_hook_of_a_command_that_failed_in_the_same_moment_is_told_too(self):
        # both begin after the killed scope has ended, the second one a little later
        self.stand_in('systemctl', '''case " $* " in
            *" list-units "*) [ -e "HOME/reset" ] || echo 'command-a1b2c3d4-77-5.scope loaded failed failed x' ;;
            *" command-a1b2c3d4-77-5.scope -P Result "*) echo oom-kill ;;
            *" reset-failed "*) touch "HOME/reset" ;;
        esac''')
        with concurrent.futures.ThreadPoolExecutor() as pool:
            first = pool.submit(self.killed)
            time.sleep(0.3)
            second = pool.submit(self.killed)
        for hook in first, second:
            self.assertIn('command-cap:', hook.result().stdout)
        self.assertEqual(self.killed().stdout, '')

    def test_the_line_for_a_bigger_job_is_the_same_in_the_readme(self):
        line = 'systemd-run --user --scope -q --slice=claude.slice --unit=command-${CLAUDE_CODE_SESSION_ID:0:8}-$$-more$RANDOM -p OOMPolicy=kill'
        told = (FOLDER / 'hooks' / 'killed.sh').read_text()
        readme = ' '.join((FOLDER / 'README.md').read_text().replace('\\\n', '').split())
        for text, size in ((told, 'SIZE'), (readme, '150G')):
            # a cap in memory alone lets the job go on into swap
            self.assertIn(f'{line} -p MemoryMax={size} -p MemorySwapMax={size} -- COMMAND', text)
            # a newer systemd-run puts variables into a scope's command words itself, and an older one knows no option against it
            self.assertIn('script file', text)
            self.assertIn('-- bash FILE', text)
            self.assertNotIn('--expand-environment', text)


if __name__ == '__main__':
    unittest.main()

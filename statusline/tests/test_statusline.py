"""Tests for statusline/statusline.sh, the status line: each part from fixed input, each part left out when its field is
missing, the colours at their thresholds, input that is not JSON, and the line run as the README's settings key runs it.

Most tests run the line with its clock pinned: a harness bash unsets EPOCHSECONDS (which takes away its special
meaning), assigns it, then sources the script, so the cache part counts from a fixed time (an EPOCHSECONDS given in the
environment, or assigned without the unset, is ignored, and a child bash reads its own clock). The pinned time is in
2025, so a pin that did not take shows `cache cold` and the cache tests fail. Each run has a temporary HOME, no
CLAUDE_CONFIG_DIR, TZ=UTC (one test sets another zone) and LC_ALL=C (the week's reset shows its day by name), and a
copy of the plugin folder in a temporary folder, where a test puts a stub bin/agents that says what it was asked. The
JSON is made up: no real status line input is a fixture here.

They need bash 5 (EPOCHSECONDS), jq and git: without one the module is skipped, and a skip is not a pass (the self-test
fails on it). Nothing here writes outside its temporary folders."""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

FOLDER = Path(__file__).resolve().parents[1]
LINE = FOLDER / 'statusline.sh'
README = FOLDER / 'README.md'


def missing_programs():
    """The programs the line needs that are not here (bash 5, jq, git)."""
    out = [name for name in ('jq', 'git') if not shutil.which(name)]
    try:
        major = subprocess.run(['bash', '-c', 'echo "${BASH_VERSINFO[0]}"'], capture_output=True, text=True,
                               timeout=30).stdout.strip()
    except OSError:
        major = ''
    if not major.isdigit() or int(major) < 5:
        out.append('bash 5')
    return out


if missing_programs():
    raise unittest.SkipTest(f'not here: {", ".join(missing_programs())} (the status line needs them); a skip is not a '
                            'pass')

NOW = 1736240400            # the pinned clock: Tue 2025-01-07 09:00 UTC
RESET_5H = 1736256000       # Tue 2025-01-07 13:20 UTC
RESET_7D = 1736409600       # Thu 2025-01-09 08:00 UTC: another day and time than the 5h reset's
# Pinned: EPOCHSECONDS unset (it loses its special meaning), assigned, then the line sourced, so $0 stays bash's and
# BASH_SOURCE names the copy's statusline.sh
PINNED = 'unset EPOCHSECONDS; EPOCHSECONDS=$1; source "$2"'
COLOUR = re.compile(r'\x1b\[[0-9;]*m')
SEP = ' \x1b[2m│\x1b[0m '
RED, YELLOW, MAGENTA, RESET = '\x1b[31m', '\x1b[33m', '\x1b[35m', '\x1b[0m'
AGENTS_SAYS = 'sonnet/high ×2 · opus/xhigh'
GIT_ENV = {'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1'}


def plain(text):
    return COLOUR.sub('', text)


class Line(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.home = self.d / 'home'
        self.home.mkdir()
        self.cwd = self.home / 'cwd'   # the process's own folder, where the line falls back to with no folder given
        self.cwd.mkdir()
        self.copy = self.d / 'statusline'
        self.copy.mkdir()
        shutil.copy(LINE, self.copy / 'statusline.sh')
        self.transcript = self.d / 'session.jsonl'
        self.agents_log = self.d / 'agents.log'

    def stub_agents(self, says=AGENTS_SAYS, mode=0o755):
        """A stub bin/agents in the copy: logs its arguments, prints `says`."""
        (self.copy / 'bin').mkdir(exist_ok=True)
        stub = self.copy / 'bin' / 'agents'
        stub.write_text(f'#!/bin/sh\nprintf "%s|" "$@" >> {self.agents_log}\necho >> {self.agents_log}\n'
                        f'printf "%s" {shlex.quote(says)}\n[ -z {shlex.quote(says)} ] || echo\n')
        stub.chmod(mode)

    def env(self, tz='UTC', account=None):
        return {'PATH': os.environ['PATH'], 'HOME': str(self.home), 'TZ': tz, 'LC_ALL': 'C', **GIT_ENV,
                **({} if account is None else {'STATUSLINE_ACCOUNT': account})}

    def run_line(self, data=None, raw=None, now=NOW, tz='UTC', account=None):
        """The line, pinned to `now`, on `data` as JSON (or `raw` as it is), in the time zone `tz`, with `account` in
        STATUSLINE_ACCOUNT (None: unset): its one output line, colours kept."""
        text = raw if raw is not None else json.dumps(data)
        done = subprocess.run(['bash', '-c', PINNED, 'bash', str(now), str(self.copy / 'statusline.sh')], input=text,
                              capture_output=True, text=True, cwd=self.cwd, env=self.env(tz, account), timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertTrue(done.stdout.endswith('\n') and done.stdout.count('\n') == 1, repr(done.stdout))
        return done.stdout[:-1]

    def show(self, data=None, **kw):
        return plain(self.run_line(data, **kw))

    def full(self, **change):
        """Input with every part the line shows, the folder ~/proj (no git repository), then `change` applied (a value
        of None takes the key out)."""
        data = {'session_id': 'made-up-session', 'cwd': str(self.home / 'proj'),
                'workspace': {'current_dir': str(self.home / 'proj')},
                'model': {'display_name': 'Opus'}, 'effort': {'level': 'high'}, 'fast_mode': True,
                'context_window': {'used_percentage': 12.4, 'context_window_size': 1000000},
                'rate_limits': {'five_hour': {'used_percentage': 30, 'resets_at': RESET_5H},
                                'seven_day': {'used_percentage': 53, 'resets_at': RESET_7D}},
                'prompt_cache': {'expires_at': NOW + 600},
                'transcript_path': str(self.transcript)}
        for key, value in change.items():
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
        return data

    # -- the whole line

    def test_the_whole_line(self):
        self.stub_agents()
        self.assertEqual(self.show(self.full()),
                         '~/proj │ Opus high ⚡ │ ctx 12%/1M │ 5h 30% · 7d 53% │ cache 10m │ ⧉ ' + AGENTS_SAYS)
        # the agents part asks the plugin's own bin/agents, by the script's path, about this session's transcript
        self.assertEqual(self.agents_log.read_text(), f'--brief|{self.transcript}|\n')

    def test_the_least_input_shows_the_folder_and_no_context(self):
        self.assertEqual(self.show({}), f'~/cwd │ ctx --')

    def test_input_that_is_not_json_still_prints_a_line(self):
        for raw in ('', 'not json', '{"model": ', '[1, 2]', '\x01\x02', 'null'):
            with self.subTest(raw=raw):
                self.assertEqual(self.show(raw=raw), f'~/cwd │ ctx --')

    # -- the folder and branch

    def test_the_folder(self):
        cases = ((str(self.home), '~'), (str(self.home / 'a'), '~/a'),
                 (str(self.home / 'a' / 'b' / 'c'), '~/a/b/c'),                  # ~ and three: four parts, whole
                 (str(self.home / 'a' / 'b' / 'c' / 'd' / 'e'), '~/…/d/e'),      # deeper: the first and last two
                 ('/nonexistent/b/c/d', '/nonexistent/b/c/d'),
                 ('/nonexistent/b/c/d/e', '/nonexistent/…/d/e'))
        for folder, shown in cases:
            with self.subTest(folder=folder):
                self.assertEqual(self.show({'workspace': {'current_dir': folder}}).split(' │ ')[0], shown)
        # a folder beside HOME whose name starts with HOME's is not ~
        self.assertFalse(self.show({'workspace': {'current_dir': str(self.home) + 'x'}}).startswith('~'))

    def test_the_folder_comes_from_the_workspace_then_cwd_then_the_process(self):
        a, b = '/nonexistent/a', '/nonexistent/b'
        self.assertEqual(self.show({'workspace': {'current_dir': a}, 'cwd': b}).split(' │ ')[0], a)
        self.assertEqual(self.show({'cwd': b}).split(' │ ')[0], b)
        self.assertEqual(self.show({'workspace': {}, 'cwd': None}).split(' │ ')[0], '~/cwd')

    def git(self, repo, *args):
        # without the caller's GIT_*: a git hook that runs these tests has a GIT_DIR, and its repository would get the commits
        env = {name: value for name, value in os.environ.items() if not name.startswith('GIT_')}
        return subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
                              check=True, capture_output=True, text=True, env={**env, **GIT_ENV}).stdout.strip()

    def test_the_tests_own_git_leaves_the_callers_repository_alone(self):
        for name in ('callers', 'made-up'):
            (self.d / name).mkdir()
            self.git(self.d / name, 'init', '-q')
        with mock.patch.dict(os.environ, GIT_DIR=str(self.d / 'callers' / '.git'), GIT_INDEX_FILE='x'):
            self.git(self.d / 'made-up', 'commit', '-q', '--allow-empty', '-m', 'one')
        self.assertEqual(self.git(self.d / 'made-up', 'rev-list', '--count', '--all'), '1')
        self.assertEqual(self.git(self.d / 'callers', 'rev-list', '--count', '--all'), '0')

    def test_control_characters_show_as_a_question_mark(self):
        # in a folder's name a newline ended the line there, \x1f moved the figures, and an escape code reached the terminal
        folder = '/made-up\nup\x1f99\x1b[2J\x9b'
        shown = self.run_line(self.full(workspace={'current_dir': folder}, model={'display_name': 'Op\x07us'}))
        self.assertTrue(plain(shown).startswith('/made-up?up?99?[2J? │ Op?us high ⚡ │ ctx 12%/1M │ 5h 30%'), shown)
        self.assertNotRegex(COLOUR.sub('', shown), r'[\x00-\x1f\x7f-\x9f]')

    def test_the_branch_and_a_detached_heads_short_hash(self):
        repo = self.home / 'repo'
        repo.mkdir()
        self.git(repo, 'init', '-q', '-b', 'work-branch')
        self.git(repo, 'commit', '-q', '--allow-empty', '-m', 'one')
        self.assertEqual(self.show({'workspace': {'current_dir': str(repo)}}).split(' │ ')[0], '~/repo (work-branch)')
        line = self.run_line({'workspace': {'current_dir': str(repo)}})
        self.assertTrue(line.startswith(f'\x1b[34m~/repo{RESET} {YELLOW}(work-branch){RESET}'), repr(line))
        self.git(repo, 'checkout', '-q', '--detach')
        short = self.git(repo, 'rev-parse', '--short', 'HEAD')
        self.assertEqual(self.show({'workspace': {'current_dir': str(repo)}}).split(' │ ')[0], f'~/repo ({short})')

    def test_the_branch_in_a_subfolder_and_in_a_folder_whose_name_has_a_space(self):
        for repo, folder in (('repo', 'repo/sub'), ('a repo', 'a repo')):
            with self.subTest(folder=folder):
                (self.home / folder).mkdir(parents=True)
                self.git(self.home / repo, 'init', '-q', '-b', 'work-branch')
                self.git(self.home / repo, 'commit', '-q', '--allow-empty', '-m', 'one')
                self.assertEqual(self.show({'workspace': {'current_dir': str(self.home / folder)}}).split(' │ ')[0],
                                 f'~/{folder} (work-branch)')

    # -- the model

    def test_the_model_with_its_effort_and_fast_mode(self):
        cases = (({'model': {'display_name': 'Opus'}}, 'Opus'),
                 ({'model': {'display_name': 'Opus'}, 'effort': {'level': 'xhigh'}}, 'Opus xhigh'),
                 ({'model': {'display_name': 'Opus'}, 'fast_mode': True}, 'Opus ⚡'),
                 ({'model': {'display_name': 'Opus'}, 'effort': {'level': 'low'}, 'fast_mode': True}, 'Opus low ⚡'),
                 ({'model': {'display_name': 'Opus'}, 'fast_mode': 'yes'}, 'Opus'))   # only true is fast
        for data, shown in cases:
            with self.subTest(data=data):
                self.assertEqual(self.show(data), f'~/cwd │ {shown} │ ctx --')

    def test_no_model_leaves_the_model_part_out_with_its_effort(self):
        self.assertEqual(self.show({'effort': {'level': 'high'}, 'fast_mode': True}), f'~/cwd │ ctx --')
        self.assertEqual(self.show({'model': {}, 'effort': {'level': 'high'}}), f'~/cwd │ ctx --')

    # -- the context

    def test_the_context(self):
        cases = (({'used_percentage': 12, 'context_window_size': 1000000}, 'ctx 12%/1M'),
                 ({'used_percentage': 12.5, 'context_window_size': 200000}, 'ctx 13%/200K'),   # rounded half up
                 ({'used_percentage': 0.4, 'context_window_size': 200000}, 'ctx 0%/200K'),
                 ({'used_percentage': 40}, 'ctx 40%'),                                      # no size: no size shown
                 ({'used_percentage': 40, 'context_window_size': 'big'}, 'ctx 40%'),
                 ({'used_percentage': None, 'context_window_size': 200000}, 'ctx --'),       # before the first reply
                 ({'used_percentage': '40', 'context_window_size': 200000}, 'ctx --'))       # not a number
        for window, shown in cases:
            with self.subTest(window=window):
                self.assertEqual(self.show({'context_window': window}), f'~/cwd │ {shown}')

    def test_no_context_window_shows_ctx_dashes(self):
        self.assertEqual(self.show(self.full(context_window=None)).split(' │ ')[2], 'ctx --')
        self.assertIn(f'{SEP}\x1b[2mctx --{RESET}', self.run_line(self.full(context_window=None)))

    def test_the_contexts_colour_at_69_70_89_90(self):
        for pct, colour in ((69, MAGENTA), (70, YELLOW), (89, YELLOW), (90, RED), (100, RED)):
            with self.subTest(pct=pct):
                line = self.run_line({'context_window': {'used_percentage': pct, 'context_window_size': 1000000}})
                self.assertIn(f'{SEP}{colour}ctx {pct}%/1M{RESET}', line)

    # -- the plan use

    def test_the_status_line_still_prints_the_plan_use(self):
        line = self.show(self.full())
        self.assertIn('5h 30%', line)
        self.assertIn('7d 53%', line)

    def test_one_window_or_both(self):
        five = {'used_percentage': 30, 'resets_at': RESET_5H}
        seven = {'used_percentage': 53, 'resets_at': RESET_7D}
        cases = (({'five_hour': five, 'seven_day': seven}, ' │ 5h 30% · 7d 53%'),
                 ({'five_hour': five}, ' │ 5h 30%'),
                 ({'seven_day': seven}, ' │ 7d 53%'),
                 ({}, ''),
                 ({'five_hour': {'used_percentage': None, 'resets_at': RESET_5H}, 'seven_day': seven}, ' │ 7d 53%'))
        for limits, shown in cases:
            with self.subTest(limits=limits):
                self.assertEqual(self.show({'rate_limits': limits}), f'~/cwd │ ctx --{shown}')
        self.assertEqual(self.show(self.full(rate_limits=None)).split(' │ ')[3], 'cache 10m')
        self.assertIn(f'53%{RESET} \x1b[2m·{RESET} ', self.run_line({'rate_limits': {'five_hour': seven,
                                                                                    'seven_day': five}}))

    def test_the_reset_time_shows_from_80_percent(self):
        def limits(five, seven):
            return {'rate_limits': {'five_hour': {'used_percentage': five, 'resets_at': RESET_5H},
                                    'seven_day': {'used_percentage': seven, 'resets_at': RESET_7D}}}
        self.assertEqual(self.show(limits(80, 79)), f'~/cwd │ ctx -- │ 5h 80% (resets 13:20) · 7d 79%')
        self.assertEqual(self.show(limits(79, 85)), f'~/cwd │ ctx -- │ 5h 79% · 7d 85% (resets Thu 08:00)')
        self.assertEqual(self.show(limits(85, 85)),
                         f'~/cwd │ ctx -- │ 5h 85% (resets 13:20) · 7d 85% (resets Thu 08:00)')
        self.assertEqual(self.show(limits(90, 100)),
                         f'~/cwd │ ctx -- │ 5h 90% (resets 13:20) · 7d 100% (resets Thu 08:00)')
        self.assertEqual(self.show(limits(100, 90)),
                         f'~/cwd │ ctx -- │ 5h 100% (resets 13:20) · 7d 90% (resets Thu 08:00)')
        self.assertEqual(self.show(limits(79.4, 79.4)), f'~/cwd │ ctx -- │ 5h 79% · 7d 79%')   # rounded first
        # a reset that is not a whole number of seconds shows no time
        self.assertEqual(self.show({'rate_limits': {'five_hour': {'used_percentage': 90, 'resets_at': 'soon'}}}),
                         f'~/cwd │ ctx -- │ 5h 90%')

    def test_the_reset_times_are_in_the_machines_time_zone(self):
        # XYZ+3, a made-up zone, is 3 hours behind UTC: 13:20 UTC is 10:20 there, and Thursday 08:00 UTC is Thursday 05:00
        data = {'rate_limits': {'five_hour': {'used_percentage': 85, 'resets_at': RESET_5H},
                                'seven_day': {'used_percentage': 85, 'resets_at': RESET_7D}}}
        self.assertEqual(plain(self.run_line(data, tz='XYZ+3')),
                         '~/cwd │ ctx -- │ 5h 85% (resets 10:20) · 7d 85% (resets Thu 05:00)')

    def test_the_plan_uses_colours_at_69_70_89_90(self):
        for pct, colour in ((69, ''), (70, YELLOW), (89, YELLOW), (90, RED)):
            for window, label in (('five_hour', '5h'), ('seven_day', '7d')):
                with self.subTest(pct=pct, window=window):
                    line = self.run_line({'rate_limits': {window: {'used_percentage': pct}}})
                    self.assertTrue(line.endswith(f'{SEP}{colour}{label} {pct}%{RESET}'), repr(line))

    # -- the account's label

    def test_the_accounts_label_stands_before_the_plan_use(self):
        five = {'used_percentage': 90}
        seven = {'used_percentage': 53}
        cases = (({'five_hour': five, 'seven_day': seven}, f'a {RED}5h 90%{RESET} \x1b[2m·{RESET} 7d 53%{RESET}'),
                 ({'five_hour': five}, f'a {RED}5h 90%{RESET}'),       # the label takes no colour from the figures
                 ({'seven_day': seven}, f'a 7d 53%{RESET}'))
        for limits, shown in cases:
            with self.subTest(limits=limits):
                line = self.run_line({'rate_limits': limits}, account='a')
                self.assertTrue(line.endswith(SEP + shown), repr(line))
        self.assertEqual(self.show(self.full(), account='work'),
                         '~/proj │ Opus high ⚡ │ ctx 12%/1M │ work 5h 30% · 7d 53% │ cache 10m')

    def test_the_accounts_label_stands_alone_without_plan_figures(self):
        self.assertEqual(self.show({}, account='a'), '~/cwd │ ctx -- │ a')
        self.assertEqual(self.show(self.full(rate_limits=None), account='a'),
                         '~/proj │ Opus high ⚡ │ ctx 12%/1M │ a │ cache 10m')

    def test_an_empty_label_and_one_of_control_characters_are_as_none(self):
        for data in ({}, self.full(), self.full(rate_limits=None)):
            for account in ('', '\n', '\x1b\x07\t\x7f'):
                with self.subTest(data=data, account=account):
                    self.assertEqual(self.run_line(data, account=account), self.run_line(data))

    def test_the_label_keeps_its_printable_characters_16_at_most(self):
        for account, shown in (('a\x1b[31mb\nc\td\r\x7f', 'a[31mbcd'), ('my team', 'my team'), ('* %s \\n', '* %s \\n'),
                               ('0123456789abcdef', '0123456789abcdef'), ('0123456789abcdefg', '0123456789abcdef'),
                               ('\x1b' * 20 + 'a', 'a')):          # the cut counts what is shown
            with self.subTest(account=account):
                self.assertEqual(self.run_line({}, account=account), f'{self.run_line({})}{SEP}{shown}')

    # -- the prompt cache

    def test_the_cache_countdown(self):
        cases = ((NOW + 600, 'cache 10m'), (NOW + 659, 'cache 10m'), (NOW + 61, 'cache 1m'), (NOW + 60, 'cache 1m'),
                 (NOW + 59, 'cache <1m'), (NOW + 1, 'cache <1m'), (NOW, 'cache cold'), (NOW - 3600, 'cache cold'))
        for expires, shown in cases:
            with self.subTest(expires=expires - NOW):
                self.assertEqual(self.show({'prompt_cache': {'expires_at': expires}}),
                                 f'~/cwd │ ctx -- │ {shown}')
        self.assertTrue(self.run_line({'prompt_cache': {'expires_at': NOW + 600}}).endswith(
            f'{SEP}\x1b[2mcache 10m{RESET}'))

    def test_no_cache_part_without_a_whole_expiry(self):
        for cache in (None, {}, {'expires_at': None}, {'expires_at': 'soon'}, {'expires_at': 1.5}):
            with self.subTest(cache=cache):
                data = {} if cache is None else {'prompt_cache': cache}
                self.assertEqual(self.show(data), f'~/cwd │ ctx --')

    # -- the running subagents

    def test_the_agents_part_is_left_out_when_it_has_nothing_to_ask_or_say(self):
        self.stub_agents()
        self.assertNotIn('⧉', self.show(self.full(transcript_path=None)))
        self.assertNotIn('⧉', self.show(self.full(transcript_path='')))
        self.assertFalse(self.agents_log.exists())                  # not asked without a transcript
        self.stub_agents(says='')
        self.assertEqual(self.show(self.full()), '~/proj │ Opus high ⚡ │ ctx 12%/1M │ 5h 30% · 7d 53% │ cache 10m')

    def test_no_agents_part_without_the_plugins_bin_agents(self):
        self.assertEqual(self.show(self.full()), '~/proj │ Opus high ⚡ │ ctx 12%/1M │ 5h 30% · 7d 53% │ cache 10m')
        self.stub_agents(mode=0o644)                                 # there, but not executable
        self.assertNotIn('⧉', self.show(self.full()))
        self.assertFalse(self.agents_log.exists())

    def test_the_agents_part_is_cyan(self):
        self.stub_agents()
        self.assertTrue(self.run_line(self.full()).endswith(f'{SEP}\x1b[36m⧉ {AGENTS_SAYS}{RESET}'))

    def test_an_agents_on_path_or_in_home_bin_is_not_asked(self):
        # only the plugin's own copy, found by the script's path: not one on PATH, not ~/bin/agents
        for folder in (self.d / 'path-bin', self.home / 'bin'):
            folder.mkdir()
            (folder / 'agents').write_text(f'#!/bin/sh\necho elsewhere >> {self.agents_log}\necho elsewhere\n')
            (folder / 'agents').chmod(0o755)
        env_path = f"{self.d / 'path-bin'}:{os.environ['PATH']}"
        done = subprocess.run(['bash', '-c', PINNED, 'bash', str(NOW), str(self.copy / 'statusline.sh')],
                              input=json.dumps(self.full()), capture_output=True, text=True, cwd=self.cwd,
                              env={**self.env(), 'PATH': env_path}, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn('elsewhere', done.stdout)
        self.assertFalse(self.agents_log.exists())

    # -- run as Claude Code runs it

    def test_the_readmes_settings_command_runs_the_installed_line(self):
        # The settings key's command from the README, run as Claude Code runs it (/bin/sh -c), with the folder
        # installed in HOME's skills folder (no CLAUDE_CONFIG_DIR) and in a config folder elsewhere (CLAUDE_CONFIG_DIR
        # set); the real clock, so the cache part within a minute; bin/agents a stub, found by the script's own path.
        command = settings_key()['command']
        for config in (self.home / '.claude', self.d / 'config'):
            with self.subTest(config=config):
                installed = config / 'skills' / 'statusline'
                shutil.copytree(self.copy, installed)
                (installed / 'bin').mkdir()
                (installed / 'bin' / 'agents').write_text('#!/bin/sh\necho "from $0"\n')
                (installed / 'bin' / 'agents').chmod(0o755)
                env = self.env()
                if config != self.home / '.claude':
                    env['CLAUDE_CONFIG_DIR'] = str(config)
                now = int(time.time())
                data = self.full(prompt_cache={'expires_at': now + 600})
                done = subprocess.run(['/bin/sh', '-c', command], input=json.dumps(data), capture_output=True,
                                      text=True, cwd=self.cwd, env=env, timeout=60)
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                line = plain(done.stdout)
                self.assertRegex(line, r'^~/proj │ Opus high ⚡ │ ctx 12%/1M │ 5h 30% · 7d 53% │ cache (9|10)m │ ⧉ from '
                                 + re.escape(str(installed / 'bin' / 'agents')) + '\n$')


def settings_key():
    """The statusLine key the README shows: the one JSON object on a line of its own that holds "statusLine"."""
    found = re.findall(r'(?m)^ +(\{"statusLine": .*\})$', README.read_text())
    if len(found) != 1:
        raise AssertionError(f'the README shows {len(found)} statusLine keys on a line of their own, not one')
    return json.loads(found[0])['statusLine']


class TheSettingsKey(unittest.TestCase):
    def test_the_readme_shows_the_key_the_line_is_built_for(self):
        self.assertEqual(settings_key(), {
            'type': 'command', 'command': 'bash "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/skills/statusline/statusline.sh"',
            'refreshInterval': 60})


def readme_commands():
    """The README's four commands for the key, each an indented line of its own: {check, set, undo, link}."""
    found = re.findall(r'(?m)^ {4,}((?:d|f)=\$\{CLAUDE_CONFIG_DIR:-\$HOME/\.claude\}.*)$', README.read_text())
    kinds = {'check': [c for c in found if c.endswith("""jq '.statusLine' "$d/settings.json\"""")],
             'set': [c for c in found if "'.statusLine = {" in c],
             'undo': [c for c in found if "'del(.statusLine)'" in c],
             'link': [c for c in found if 'ln -s' in c]}
    if len(found) != 4 or any(len(v) != 1 for v in kinds.values()):
        raise AssertionError(f'the README has {len(found)} command lines for the key, not one of each kind: {found}')
    return {k: v[0] for k, v in kinds.items()}


class TheReadmesCommands(unittest.TestCase):
    """The README's commands, run as an operator runs them (by sh, the machine's shell for `sh -c`) in a temporary HOME,
    with the config folder at HOME/.claude or named by CLAUDE_CONFIG_DIR."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.home = self.d / 'home'
        (self.home / '.claude').mkdir(parents=True)
        self.commands = readme_commands()
        self.old = {'model': 'opus', 'statusLine': {'type': 'command', 'command': 'bash /made-up/old-line.sh'},
                    'hooks': {'Stop': [{'hooks': [{'type': 'command', 'command': 'true'}]}]}}

    def sh(self, command, config=None, path_first=None):
        """The command by sh, with `path_first` before PATH when given, under umask 022, the usual one: under it a
        plain cp makes a copy of a 0664 file 0644, so the mode tests tell cp -p from cp."""
        env = {'PATH': os.environ['PATH'] if path_first is None else f'{path_first}:{os.environ["PATH"]}',
               'HOME': str(self.home)}
        if config is not None:
            env['CLAUDE_CONFIG_DIR'] = str(config)
        return subprocess.run(['/bin/sh', '-c', command], capture_output=True, text=True, cwd=self.d, env=env,
                              timeout=60, umask=0o022)

    def configure(self, config, settings=True, folder=True, mode=0o600):
        """settings.json (self.old, mode `mode`) and the installed folder in a config folder."""
        config.mkdir(parents=True, exist_ok=True)
        path = config / 'settings.json'
        if settings:
            path.write_text(json.dumps(self.old, indent=2) + '\n')
            path.chmod(mode)
        if folder:
            shutil.copytree(FOLDER, config / 'skills' / 'statusline', ignore=shutil.ignore_patterns('tests'))
        return path

    def test_check_set_and_undo(self):
        without_key = {k: v for k, v in self.old.items() if k != 'statusLine'}
        for name, config, named, mode in (('HOME/.claude', self.home / '.claude', None, 0o600),
                                          ('CLAUDE_CONFIG_DIR', self.d / 'config', self.d / 'config', 0o664)):
            with self.subTest(name):
                path = self.configure(config, mode=mode)
                checked = self.sh(self.commands['check'], named)
                self.assertEqual((checked.returncode, json.loads(checked.stdout)), (0, self.old['statusLine']))
                done = self.sh(self.commands['set'], named)
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertEqual(json.loads(done.stdout), settings_key())             # it prints the new key
                after = json.loads(path.read_text())
                self.assertEqual(after, {**self.old, 'statusLine': settings_key()})  # the rest kept, the key literal
                self.assertEqual(os.stat(path).st_mode & 0o777, mode)              # its mode kept
                self.assertEqual(sorted(os.listdir(config)), ['settings.json', 'skills'])   # no copy, no .new left
                # the key it wrote runs the installed line, as Claude Code runs it
                line_input = json.dumps({'workspace': {'current_dir': str(self.home)}, 'model': {'display_name': 'M'}})
                line = subprocess.run(['/bin/sh', '-c', after['statusLine']['command']], input=line_input,
                                      capture_output=True, text=True, cwd=self.d, timeout=60,
                                      env={'PATH': os.environ['PATH'], 'HOME': str(self.home),
                                           **({} if named is None else {'CLAUDE_CONFIG_DIR': str(named)})})
                self.assertEqual((line.returncode, plain(line.stdout)), (0, '~ │ M │ ctx --\n'))
                undone = self.sh(self.commands['undo'], named)
                self.assertEqual((undone.returncode, undone.stdout, undone.stderr), (0, 'null\n', ''))
                self.assertEqual(json.loads(path.read_text()), without_key)          # the key gone, the rest kept
                self.assertEqual(os.stat(path).st_mode & 0o777, mode)
                self.assertEqual(sorted(os.listdir(config)), ['settings.json', 'skills'])

    def test_a_second_set_keeps_a_change_made_by_hand_and_the_undo_removes_the_key(self):
        path = self.configure(self.home / '.claude')
        for again in (False, True):
            if again:   # a change by hand between the two sets is kept by the second
                path.write_text(json.dumps({**json.loads(path.read_text()), 'theme': 'dark'}))
            done = self.sh(self.commands['set'])
            self.assertEqual((done.returncode, done.stderr), (0, ''))
            self.assertEqual(json.loads(done.stdout), settings_key())
        self.assertEqual(json.loads(path.read_text()), {**self.old, 'statusLine': settings_key(), 'theme': 'dark'})
        undone = self.sh(self.commands['undo'])
        self.assertEqual((undone.returncode, undone.stdout), (0, 'null\n'), undone.stderr)
        # no earlier key comes back (the commands keep no copy), and the change by hand stays
        self.assertEqual(json.loads(path.read_text()),
                         {**{k: v for k, v in self.old.items() if k != 'statusLine'}, 'theme': 'dark'})
        self.assertEqual(sorted(os.listdir(self.home / '.claude')), ['settings.json', 'skills'])

    def test_set_and_undo_change_nothing_when_jq_fails_on_settings_json(self):
        for name, text in (('not JSON', '{"model": "opus",\n'), ('a JSON array', '[{"model": "opus"}]\n')):
            for kind in ('set', 'undo'):
                with self.subTest(name, kind=kind):
                    config = self.d / f'{kind}-{name.replace(" ", "-")}'
                    path = self.configure(config)
                    path.write_text(text)
                    path.chmod(0o640)
                    done = self.sh(self.commands[kind], config)
                    self.assertNotEqual(done.returncode, 0)
                    self.assertEqual(done.stdout, '')
                    # jq says why: jq 1.7 as `jq: ...`, jq 1.6 (Debian 12) as `parse error: ...` for text that is no JSON
                    self.assertTrue(done.stderr.startswith(('jq: ', 'parse error: ')), done.stderr)
                    self.assertEqual(path.read_text(), text)
                    self.assertEqual(os.stat(path).st_mode & 0o777, 0o640)
                    self.assertEqual(sorted(os.listdir(config)), ['settings.json', 'skills'])   # no .new left

    def test_set_and_undo_leave_an_empty_settings_json_alone(self):
        # jq prints nothing for a file with no JSON in it and exits 0: without `[ -n "$s" ]` the commands wrote one
        # newline over it; now they stop there, and say nothing (the README says to put {} in it first)
        for name, text in (('empty', ''), ('only blanks', ' \n\t\n')):
            for kind in ('set', 'undo'):
                with self.subTest(name, kind=kind):
                    config = self.d / f'{kind}-{name.replace(" ", "-")}'
                    path = self.configure(config)
                    path.write_text(text)
                    done = self.sh(self.commands[kind], config)
                    self.assertNotEqual(done.returncode, 0)
                    self.assertEqual((done.stdout, done.stderr), ('', ''))
                    self.assertEqual(path.read_text(), text)
                    self.assertEqual(sorted(os.listdir(config)), ['settings.json', 'skills'])   # no .new left

    def test_set_and_undo_replace_settings_json_where_mv_asks_first(self):
        # `alias mv='mv -i'` as an agent's shell meets it (a root shell's profile often sets it): mv asks before it
        # replaces a file, reads no answer and keeps the file. A stub mv first on PATH runs the real one so (-i first,
        # stdin empty); the commands' -f comes after the -i, and the last of the two wins.
        real = shutil.which('mv')
        stub = self.d / 'asking'
        stub.mkdir()
        (stub / 'mv').write_text(f'#!/bin/sh\nexec {shlex.quote(real)} -i "$@" < /dev/null\n')
        (stub / 'mv').chmod(0o755)
        (self.d / 'a').write_text('a')      # the stub does ask: a plain mv through it keeps the file it would replace
        (self.d / 'b').write_text('b')
        subprocess.run([str(stub / 'mv'), str(self.d / 'a'), str(self.d / 'b')], capture_output=True, timeout=60)
        self.assertEqual((self.d / 'b').read_text(), 'b')
        path = self.configure(self.home / '.claude')
        done = self.sh(self.commands['set'], path_first=stub)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout), settings_key())
        self.assertEqual(json.loads(path.read_text()), {**self.old, 'statusLine': settings_key()})
        undone = self.sh(self.commands['undo'], path_first=stub)
        self.assertEqual((undone.returncode, undone.stdout, undone.stderr), (0, 'null\n', ''))
        self.assertEqual(json.loads(path.read_text()), {k: v for k, v in self.old.items() if k != 'statusLine'})
        self.assertEqual(sorted(os.listdir(self.home / '.claude')), ['settings.json', 'skills'])   # no .new left

    def test_a_settings_json_that_is_a_link_is_replaced_by_a_file(self):
        # as the README says: set and the undo each write a new file and rename it over the link; its target stays
        target = self.d / 'elsewhere.json'
        path = self.configure(self.home / '.claude', settings=False)
        for kind, then in (('set', {**self.old, 'statusLine': settings_key()}),
                           ('undo', {k: v for k, v in self.old.items() if k != 'statusLine'})):
            with self.subTest(kind):
                target.write_text(json.dumps(self.old) + '\n')
                target.chmod(0o600)
                path.unlink(missing_ok=True)
                path.symlink_to(target)
                done = self.sh(self.commands[kind])
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertFalse(path.is_symlink())
                self.assertEqual(json.loads(path.read_text()), then)
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)          # the target's mode
                self.assertEqual(json.loads(target.read_text()), self.old)

    def test_check_prints_null_without_a_key(self):
        path = self.configure(self.home / '.claude', folder=False)
        path.write_text('{"model": "opus"}\n')
        done = self.sh(self.commands['check'])
        self.assertEqual((done.returncode, done.stdout), (0, 'null\n'))

    def test_set_writes_nothing_without_the_folder_and_neither_without_settings_json(self):
        for name, settings, folder, kind in (('no folder', True, False, 'set'),
                                             ('no settings.json', False, True, 'set'),
                                             ('no settings.json', False, True, 'undo')):
            with self.subTest(name, kind=kind):
                config = self.d / f'{kind}-{name.replace(" ", "-")}'
                path = self.configure(config, settings=settings, folder=folder)
                before = path.read_bytes() if settings else None
                done = self.sh(self.commands[kind], config)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(done.stdout, '')
                self.assertEqual(path.read_bytes() if path.exists() else None, before)
                self.assertEqual(sorted(p.name for p in config.iterdir()),
                                 sorted(['settings.json'] * settings + ['skills'] * folder))

    def test_the_undo_removes_the_key_with_the_folder_gone(self):
        # the undo is the turn-off: it looks for no folder, so it works after the folder was removed too
        path = self.configure(self.home / '.claude', folder=False)
        undone = self.sh(self.commands['undo'])
        self.assertEqual((undone.returncode, undone.stdout, undone.stderr), (0, 'null\n', ''))
        self.assertEqual(json.loads(path.read_text()), {k: v for k, v in self.old.items() if k != 'statusLine'})
        self.assertEqual(sorted(os.listdir(self.home / '.claude')), ['settings.json'])

    def test_the_link_follows_the_installed_folder(self):
        self.configure(self.home / '.claude', settings=False)
        link = self.home / 'bin' / 'agents'
        link.parent.mkdir()
        done = self.sh(self.commands['link'])
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(os.readlink(link), str(self.home / '.claude' / 'skills' / 'statusline' / 'bin' / 'agents'))
        help_text = subprocess.run([str(link), '--help'], capture_output=True, text=True, timeout=60,
                                   env={'PATH': os.environ['PATH'], 'HOME': str(self.home)}).stdout
        self.assertTrue(help_text.startswith('agents: which model and effort'), help_text)

    def test_the_link_replaces_nothing(self):
        self.configure(self.home / '.claude', settings=False)
        agents = self.home / 'bin' / 'agents'
        agents.parent.mkdir()
        for name, make_it, read in (
                ('a file', lambda: agents.write_text('mine'), agents.read_text),
                ('a link', lambda: agents.symlink_to('/nonexistent/mine'), lambda: os.readlink(agents)),
                ('a folder', agents.mkdir, lambda: os.listdir(agents))):
            with self.subTest(name):
                make_it()
                before = read()
                done = self.sh(self.commands['link'])
                self.assertNotEqual(done.returncode, 0)
                self.assertIn(str(agents), done.stderr)  # its own word for it differs: Ubuntu 26.04's ln is not GNU's
                self.assertEqual(read(), before)
                agents.rmdir() if name == 'a folder' else agents.unlink()

    def test_the_link_needs_the_installed_folder_and_makes_bin(self):
        bin_dir = self.home / 'bin'
        done = self.sh(self.commands['link'])                       # no folder, no ~/bin: nothing made
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(os.path.lexists(bin_dir))
        bin_dir.mkdir()
        (bin_dir / 'agents').write_text('#!/bin/sh\necho a copy put there by hand\n')
        done = self.sh(self.commands['link'])                       # no folder: the hand copy stays, no dangling link
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual((bin_dir / 'agents').read_text(), '#!/bin/sh\necho a copy put there by hand\n')
        shutil.rmtree(bin_dir)
        self.configure(self.home / '.claude', settings=False)
        done = self.sh(self.commands['link'])                       # the folder installed, no ~/bin: ~/bin made
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(os.readlink(bin_dir / 'agents'),
                         str(self.home / '.claude' / 'skills' / 'statusline' / 'bin' / 'agents'))


if __name__ == '__main__':
    unittest.main()

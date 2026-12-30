"""Tests for ask-hold/bin/ask-hold. The clock comes from ASK_HOLD_NOW, the options from CLAUDE_PLUGIN_OPTION_HOURS and
CLAUDE_PLUGIN_OPTION_ANSWERS_DB as Claude Code gives them to the hook, the prompt history and the transcripts from a
temp CLAUDE_CONFIG_DIR, and the answers store from a temp database with housekeepd's table, so every outcome is
forced: inside and outside the hours, no hours set or hours that don't read, typed or answered lately or not, and a
history that can't be read. The bare command's one source, Claude Code's saved settings, is a stub `claude` that
answers in the shape `claude plugin configure --json` and `claude plugin list --json` gave for this plugin on 2.1.336,
with the options, the on or off state and the load errors a test gives it.
The suite runs in a zone that is not UTC and has summer time (see setUpModule), so a transcript's UTC stamp read
as local time, or an hour read in UTC, fails a test; times are built with mktime, so they are local hours.
The transcript lines are built on real ones, their content left out and every id made up: an answered question and the
hold that followed it 22 s later (Claude Code 2.1.332), the lines around a real answer (attachments of messages queued
30 minutes before, and lines with no time at all), and the answers a probe gave on 2.1.336 and 2.1.337 on 2026-12-05 (a
question answered or dismissed with Esc, a permission prompt's Yes and No with and without an ask rule, and its Esc
under one: an Esc with no rule was not probed); a shutdown's denial is not documented: check it after an update.
No test reads the host's config folder or a real store: setUpModule points the config at nothing and sets no store, for
the subprocesses too, and a test that needs one makes its own. The hours are 09-19 unless a test sets others."""
from datetime import datetime, timezone
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN / 'bin' / 'ask-hold'
loader = importlib.machinery.SourceFileLoader('ask_hold', str(SCRIPT))
spec = importlib.util.spec_from_loader('ask_hold', loader)
assert spec is not None
ask_hold = importlib.util.module_from_spec(spec)
loader.exec_module(ask_hold)


def at(hour, minute=0, second=0):
    """A local time on 2026-11-14, as seconds since the epoch."""
    return time.mktime((2026, 11, 14, hour, minute, second, 0, 0, -1))


def summer(hour, minute=0, second=0):
    """A local time on 2026-07-14, in summer time (see ZONE), as seconds since the epoch."""
    return time.mktime((2026, 7, 14, hour, minute, second, 0, 0, -1))


MIN = 60
# A POSIX rule (Central European time with summer time) instead of a zone name: it needs no tzdata on the machine.
ZONE = 'CET-1CEST,M3.5.0,M10.5.0/3'
HOURS = 'CLAUDE_PLUGIN_OPTION_HOURS'
STORE = 'CLAUDE_PLUGIN_OPTION_ANSWERS_DB'
ISOLATED = ('TZ', 'CLAUDE_CONFIG_DIR', HOURS, STORE, 'PATH')
WINDOW = (9, 19)  # the hours the suite sets (setUpModule)


def setUpModule():
    # Set once for the whole suite, here, and so for the subprocesses of the command tests too: a zone that is not UTC and
    # has summer time, a config folder that is not there (the host's own must never decide a test), the hours 09-19,
    # no store, and a PATH with no `claude` on it (no real claude may answer a bare command here: each bare-command test
    # gives a stub, except the one that checks a missing claude).
    global saved, scratch
    saved = {key: os.environ.get(key) for key in ISOLATED}
    scratch = tempfile.TemporaryDirectory()
    os.environ['TZ'] = ZONE
    os.environ['CLAUDE_CONFIG_DIR'] = str(Path(scratch.name) / 'no-config')
    os.environ[HOURS] = '09-19'
    os.environ.pop(STORE, None)
    os.environ['PATH'] = os.pathsep.join(p for p in os.environ.get('PATH', '').split(os.pathsep)
                                         if p and not (Path(p) / 'claude').exists())
    time.tzset()


class Isolation(unittest.TestCase):
    def test_the_suite_reads_no_real_store_or_config(self):
        # setUpModule points the config at a path that is not there and sets no store
        self.assertFalse(Path(os.environ['CLAUDE_CONFIG_DIR']).exists())
        self.assertTrue(os.environ['CLAUDE_CONFIG_DIR'].startswith(scratch.name))
        self.assertNotIn(STORE, os.environ)
        self.assertEqual(os.environ[HOURS], '09-19')


def tearDownModule():
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    time.tzset()
    scratch.cleanup()


class Verdict(unittest.TestCase):
    def held(self, now, idle_minutes):
        last = None if idle_minutes is None else now - idle_minutes * MIN
        return ask_hold.verdict(WINDOW, now, last)[0]

    def test_outside_the_hours_nothing_is_held(self):
        for now in (at(8, 59, 59), at(19), at(22), at(0, 30)):
            for idle in (0, 19, 20, 600, None):
                self.assertFalse(self.held(now, idle), (time.ctime(now), idle))

    def test_inside_the_hours_a_long_pause_holds(self):
        for now in (at(9), at(11, 12), at(18, 59, 59)):
            for idle in (20, 21, 95, 600):
                self.assertTrue(self.held(now, idle), (time.ctime(now), idle))

    def test_inside_the_hours_a_recent_prompt_lets_the_question_through(self):
        for now in (at(9), at(11, 12), at(18, 59, 59)):
            for idle in (0, 1, 19):
                self.assertFalse(self.held(now, idle), (time.ctime(now), idle))

    def test_twenty_minutes_is_the_boundary(self):
        now = at(11)
        self.assertFalse(ask_hold.verdict(WINDOW, now, now - 20 * MIN + 1)[0])
        self.assertTrue(ask_hold.verdict(WINDOW, now, now - 20 * MIN)[0])

    def test_an_unreadable_history_leaves_the_clock_to_decide(self):
        held, why = ask_hold.verdict(WINDOW, at(11), None)
        self.assertTrue(held)
        self.assertIn("can't be read", why)
        self.assertFalse(ask_hold.verdict(WINDOW, at(20), None)[0])

    def test_a_history_written_after_now_is_a_recent_prompt(self):
        held, why = ask_hold.verdict(WINDOW, at(11), at(11) + 5 * MIN)
        self.assertFalse(held)
        self.assertEqual(why, 'it is 11:00, inside 09:00-19:00, but a prompt was typed less than a minute ago')

    def test_the_hours_are_local_time_in_summer_too(self):
        # 2026-07-14 is in summer time: 09:00 local is 07:00 UTC, an hour that standard time (UTC+1) calls 08:00
        self.assertEqual(time.localtime(summer(11)).tm_isdst, 1)
        for now, held in ((summer(8, 59, 59), False), (summer(9), True), (summer(18, 59, 59), True), (summer(19), False)):
            self.assertEqual(self.held(now, 600), held, time.ctime(now))
        self.assertEqual(ask_hold.verdict(WINDOW, summer(11, 12), summer(11, 12) - 95 * MIN)[1],
                         'it is 11:12, inside 09:00-19:00, no prompt has been typed at the terminal in any session of '
                         'this config folder for 95 min, and nobody wrote a prompt or answered a question or permission '
                         'prompt in a transcript it could read in the last 20 min')

    def test_the_reason_names_the_time_and_the_pause(self):
        self.assertEqual(ask_hold.verdict(WINDOW, at(11, 12), at(11, 12) - 95 * MIN)[1],
                         'it is 11:12, inside 09:00-19:00, no prompt has been typed at the terminal in any session of '
                         'this config folder for 95 min, and nobody wrote a prompt or answered a question or permission '
                         'prompt in a transcript it could read in the last 20 min')
        self.assertIn('for 9 h', ask_hold.verdict(WINDOW, at(18), at(18) - 545 * MIN)[1])
        self.assertEqual(ask_hold.verdict(WINDOW, at(22, 5), at(22))[1], 'it is 22:05, outside 09:00-19:00')
        self.assertEqual(ask_hold.verdict(WINDOW, at(10), at(10) - 3 * MIN)[1],
                         'it is 10:00, inside 09:00-19:00, but a prompt was typed 3 min ago')


class CommandBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config = Path(self._tmp.name)

    def typed(self, when):
        history = self.config / 'history.jsonl'
        history.write_text('{}\n')
        os.utime(history, (when, when))

    def stub_claude(self, answer=None, code=0, said='', raw=None, enabled=True, listed=None):
        """A `claude` that answers `plugin configure ask-hold@skills-dir --json` as Claude Code does (with `answer` as
        JSON, or `raw` as it is) and `plugin list --json` (the plugin's entry, turned on or off by `enabled`, as 2.1.358
        lists it, or `listed` as it is), and fails on any other arguments; returns a PATH with it first."""
        self.stubs = getattr(self, 'stubs', 0) + 1
        folder = self.config / f'stub-bin-{self.stubs}'
        folder.mkdir()
        stub = folder / 'claude'
        text = raw if raw is not None else json.dumps(answer) if answer is not None else ''
        listing = listed if listed is not None else json.dumps([
            {'id': 'ask-hold@skills-dir', 'version': 'unknown', 'scope': 'user', 'enabled': enabled,
             'installPath': '/home/someone/.claude/skills/ask-hold', 'hasUserConfig': True},
            {'id': 'cc-plugin-verbs@builtin', 'version': 'unknown', 'scope': 'user', 'enabled': True}])
        stub.write_text(f"""#!{sys.executable}
import sys
if sys.argv[1:] == ['plugin', 'list', '--json']:
    sys.stdout.write({listing!r})
    sys.exit(0)
if sys.argv[1:] != ['plugin', 'configure', 'ask-hold@skills-dir', '--json']:
    sys.exit('stub claude: unexpected arguments ' + repr(sys.argv[1:]))
sys.stdout.write({text!r})
sys.stderr.write({said!r})
sys.exit({code})
""")
        stub.chmod(0o755)
        return os.pathsep.join([str(folder), os.environ['PATH']])

    def saved(self, hours, store=None):
        """A PATH whose stub `claude` says these options are saved."""
        return self.stub_claude(dict(CONFIGURE, inputs={'hours': hours or '', 'answers_db': str(store or '')}))

    def run_it(self, *args, now, store=None, hours='09-19', path=None, extra=None):
        """The command with these options: the hook gets them in its environment, as Claude Code gives them; the bare
        command from a stub `claude` (`path`, or one made from them), its one source. The answers store: none unless a
        test makes one."""
        env = dict(os.environ, CLAUDE_CONFIG_DIR=str(self.config), ASK_HOLD_NOW=str(now))
        env.pop(HOURS, None)
        if args[:1] == ('hook',):
            if hours is not None:
                env[HOURS] = hours
            if store:
                env[STORE] = str(store)
        else:
            env['PATH'] = path or self.saved(hours, store)
        env.update(extra or {})
        event = json.dumps({'hook_event_name': 'PreToolUse', 'tool_name': 'AskUserQuestion', 'tool_input': {}})
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=event, env=env,
                              capture_output=True, text=True, timeout=30)

    NOTE = ('(from the saved settings: a session that was running when they changed keeps its old ones until '
            '/reload-plugins in it, or a restart; a restart not probed)')

    def said(self, done):
        """A status run's verdict line; the line after it must be the note on the saved settings, word for word."""
        verdict, note, rest = (done.stdout.split('\n', 2) + ['', ''])[:3]
        self.assertEqual((note, rest), (self.NOTE, ''), done.stdout)
        return verdict + '\n'


class Command(CommandBase):
    def test_the_hook_denies_a_held_question_and_says_what_to_do(self):
        self.typed(at(9, 30))
        done = self.run_it('hook', now=at(11, 12))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        out = json.loads(done.stdout)['hookSpecificOutput']
        self.assertEqual(out['hookEventName'], 'PreToolUse')
        self.assertEqual(out['permissionDecision'], 'deny')
        reason = out['permissionDecisionReason']
        # the whole reason, word for word: each of its branches is what the agent does instead
        self.assertEqual(reason, 'Held by ask-hold: the user is probably asleep (it is 11:12, inside 09:00-19:00, no '
                                 'prompt has been typed at the terminal in any session of this config folder for 102 '
                                 'min, and nobody wrote a prompt or answered a question or permission prompt in a '
                                 'transcript it could read in the last 20 min). '
                                 'Questions are held from '
                                 '09:00-19:00 until someone writes a prompt or answers a question or permission prompt '
                                 "again (not one inside a subagent), so don't wait for an answer, and don't call "
                                 'AskUserQuestion again in this turn '
                                 'unless a message from the user reaches you in it: then they are there, and you can ask. '
                                 'Keep working: where the result can be undone, take the most likely reading and say '
                                 "which you took in your final message; where it can't be undone, leave that step and do "
                                 "everything that doesn't depend on it. A question reserved for a person (a known "
                                 'limitation, dropped scope, a go-live, a push) is never guessed: write it down and leave '
                                 'that step. If you keep a progress file and can write it without a permission prompt, '
                                 'write the held questions into it; either way, end your final message with them, each '
                                 'with its choices and your recommendation first.')

    def test_the_hours_are_local_in_summer_too(self):
        self.typed(summer(9, 30))
        done = self.run_it('status', now=summer(11, 12))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(self.said(done), 'held: it is 11:12, inside 09:00-19:00, no prompt has been typed at the '
                                      'terminal in any session of this config folder for 102 min, and nobody wrote a '
                                      'prompt or answered a question or permission prompt in a transcript it could '
                                      'read in the last 20 min\n')
        done = self.run_it('status', now=summer(8, 30))
        self.assertEqual(self.said(done), 'not held: it is 08:30, outside 09:00-19:00\n')
        # 19:30 summer time is 18:30 standard time: an hour read in standard time would hold here
        done = self.run_it('status', now=summer(19, 30))
        self.assertEqual(self.said(done), 'not held: it is 19:30, outside 09:00-19:00\n')

    def test_the_hook_says_nothing_when_the_question_may_be_asked(self):
        self.typed(at(11, 10))
        for now in (at(11, 12), at(22)):
            done = self.run_it('hook', now=now)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))

    def test_the_hook_holds_by_the_clock_when_there_is_no_history(self):
        done = self.run_it('hook', now=at(11, 12))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn("can't be read", json.loads(done.stdout)['hookSpecificOutput']['permissionDecisionReason'])
        done = self.run_it('hook', now=at(22))
        self.assertEqual((done.returncode, done.stdout), (0, ''))

    def test_the_bare_command_and_status_report(self):
        self.typed(at(9, 30))
        for args in ((), ('status',), ('--status',)):
            done = self.run_it(*args, now=at(11, 12))
            self.assertEqual(done.returncode, 0)
            self.assertEqual(self.said(done), 'held: it is 11:12, inside 09:00-19:00, no prompt has been typed at the '
                                          'terminal in any session of this config folder for 102 min, and nobody wrote '
                                          'a prompt or answered a question or permission prompt in a transcript it '
                                          'could read in the last 20 min\n')
        done = self.run_it(now=at(22))
        self.assertEqual(self.said(done), 'not held: it is 22:00, outside 09:00-19:00\n')

    def test_help_prints_the_usage(self):
        for arg in ('-h', '--help', 'help'):
            done = self.run_it(arg, now=at(22))
            self.assertEqual(done.returncode, 0)
            self.assertIn('usage: ask-hold', done.stdout)

    def test_an_unknown_argument_is_an_error(self):
        for args in (('hok',), ('on',), ('hook', 'extra'), ('status', 'now')):
            done = self.run_it(*args, now=at(11, 12))
            self.assertEqual((done.returncode, done.stdout), (2, ''), args)
            self.assertIn('usage: ask-hold', done.stderr)


def stamp(when):
    """A transcript `timestamp` for a time in seconds, as Claude Code writes it (UTC, milliseconds, Z)."""
    return datetime.fromtimestamp(when, timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'


ANSWERED = {'decision': 'accept', 'source': 'user_temporary', 'grantScope': 'once', 'reasonCode': 'unknown'}
HELD = {'decision': 'reject', 'source': 'hook', 'reasonType': 'hook', 'reasonCode': 'hook:PreToolUse'}


# A Yes to a permission prompt that an ask rule in the user's settings raised (the probe, 2.1.336 and 2.1.337).
ASK_RULE_YES = {'decision': 'accept', 'source': 'user_temporary', 'ruleSource': 'userSettings', 'grantScope': 'once',
                'reasonCode': 'rule:userSettings'}


def interactive_id(entrypoint):
    """The `session_id` of a main session's tool result line in an interactive terminal session, given here to `cli` lines
    only (probed 2026-12-21). A `claude -p` run's lines carry none, and neither do the Claude app's lines seen (2.1.309).
    `with_session_id` gives it to a line under a program's entrypoint, as in an interactive terminal session with that
    one."""
    return {'session_id': '11111111-0000-4000-8000-000000000000'} if entrypoint == 'cli' else {}


def line(when, decision=ANSWERED, entrypoint='cli', answers=True):
    """One tool result's transcript line, the shape of real ones (see the module's docstring); `when` None: no
    `timestamp` key."""
    entry = {
        'parentUuid': '22222222-0000-4000-8000-000000000000', 'isSidechain': False, 'type': 'user',
        'promptId': '33333333-0000-4000-8000-000000000000', 'uuid': '44444444-0000-4000-8000-000000000000',
        'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_01x',
                                                 'content': 'the answers: ...'}]},
        'sourceToolAssistantUUID': '22222222-0000-4000-8000-000000000000',
        **interactive_id(entrypoint), 'userType': 'external', 'entrypoint': entrypoint,
        'sessionId': '11111111-0000-4000-8000-000000000000', 'version': '2.1.332', 'gitBranch': 'HEAD',
        'dataFlowOn': True,
    }
    if when is not None:
        entry['timestamp'] = stamp(when)
    if decision is not None:
        entry['permissionDecision'] = decision
    entry['toolUseResult'] = ({'questions': [{'question': 'Which?'}], 'answers': {'Which?': 'A'}, 'annotations': {}}
                              if answers else 'Held by ask-hold: ...')
    return json.dumps(entry, separators=(',', ':'))


def denial(when, kind='user-rejected', entrypoint='cli', **fields):
    """A tool result's line with a denial and no decision, the shape of the probe's No and Esc lines (2.1.336, 2.1.337:
    a question or permission prompt refused before its call ran); `fields` added at the top."""
    entry = {
        'parentUuid': '22222222-0000-4000-8000-000000000000', 'isSidechain': False, 'type': 'user',
        'promptId': '33333333-0000-4000-8000-000000000000', 'uuid': '44444444-0000-4000-8000-000000000000',
        'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'toolu_01x', 'is_error': True,
                                                 'content': '...'}]},
        'toolUseResult': 'refused', 'toolDenialKind': kind, 'toolDenialBeforeRun': True,
        'sourceToolAssistantUUID': '22222222-0000-4000-8000-000000000000', 'userType': 'external',
        'entrypoint': entrypoint, 'cwd': '/srv/work', 'sessionId': '11111111-0000-4000-8000-000000000000',
        'version': '2.1.336', 'gitBranch': 'HEAD', 'slug': 'a-probe', 'dataFlowOn': True,
    }
    entry.update(interactive_id(entrypoint))
    if when is not None:
        entry['timestamp'] = stamp(when)
    entry.update(fields)
    return json.dumps(entry, separators=(',', ':'))


SESSION = '11111111-0000-4000-8000-000000000000'
CONFIG = {'decision': 'accept', 'source': 'config'}  # auto mode's own answer
# the denials that are no answer: a rule's, a hook's or auto mode's, and a call cut off by an abort (as of 2.1.336)
NOT_ANSWERS = ('permission-rule', 'automode-blocked', 'automode-unavailable', 'automode-parsing-error', 'interrupted',
               'cancelled')
NO_TIME = ('last-prompt', 'custom-title', 'agent-name', 'mode', 'permission-mode', 'session-owner', 'atis-latch',
           'bridge-session', 'api-request-blob', 'data-flow-records')  # kinds of line with no time (a real transcript)


def plain(kind, when=None, entrypoint='cli', **fields):
    """A transcript line that is no tool result, with a time or without."""
    entry = {'type': kind, 'sessionId': SESSION, **fields}
    if when is not None:
        entry['timestamp'] = stamp(when)
    if entrypoint:
        entry['entrypoint'] = entrypoint
    return json.dumps(entry, separators=(',', ':'))


def queued(when):
    """A message queued while a dialog was open: stamped when it was queued, written after the answer."""
    return plain('attachment', when, attachment={'type': 'queued_command', 'prompt': '...'})


def mark(text):
    return ask_hold.mark(text.encode())


# Entrypoints of a person's session (the terminal, VS Code, the desktop app, a remote one) and the ones a program drives:
# the SDKs, `claude mcp serve`, the GitHub action and the scheduled remote runs. Not documented: check them after an
# update.
TABLE = ('cli', 'claude-vscode', 'claude-desktop', 'remote', 'sdk-cli', 'sdk-ts', 'sdk-py', 'mcp', 'bench',
         'claude-code-github-action', 'remote_trigger', 'remote_cowork_trigger')
HEADLESS = ('sdk-cli', 'sdk-ts', 'sdk-py', 'mcp', 'bench', 'claude-code-github-action', 'remote_trigger',
            'remote_cowork_trigger')


class Marks(unittest.TestCase):
    def test_a_person_answering_in_an_interactive_session_counts(self):
        now = at(9, 21)
        for decision in (ANSWERED,
                         {'decision': 'reject', 'source': 'user_reject', 'reasonCode': 'unknown'},  # a No, or a question dismissed
                         {'decision': 'accept', 'source': 'user_temporary', 'reasonCode': 'safetyCheck'},
                         {'decision': 'accept', 'source': 'user_temporary'},  # older lines have no reasonCode
                         # push-guard asks and the person says Yes; a compound command with one part on a rule
                         {'decision': 'accept', 'source': 'user_temporary', 'reasonCode': 'hook:PreToolUse'},
                         {'decision': 'accept', 'source': 'user_temporary',
                          'reasonCode': 'subcommands:bashMiss:no-rule-match+rule:userSettings'},
                         # a Yes and a No to a prompt an ask rule raised (the No as written up to 2.1.326)
                         ASK_RULE_YES,
                         {'decision': 'reject', 'source': 'user_reject', 'ruleSource': 'userSettings',
                          'reasonCode': 'rule:userSettings'}):
            self.assertEqual(mark(line(now, decision)), (now, True), decision)
        # the Claude app's dialogs are answered by a person too (seen)
        self.assertEqual(mark(line(now, ANSWERED, 'claude-desktop')), (now, True))

    def test_every_answer_the_probe_saw_counts(self):
        # 2.1.336 and 2.1.337, a terminal session, 2026-12-05: each answer as its line was written, the same on both
        now = at(9, 21)
        for case, text in (('a question dismissed with Esc', denial(now)),
                           ('a question answered', line(now)),
                           ("a prompt an ask rule raised: No", denial(now)),
                           ("a prompt an ask rule raised: Yes", line(now, ASK_RULE_YES)),
                           ("a prompt an ask rule raised: Esc", denial(now)),
                           ('a prompt with no rule: Yes', line(now, ANSWERED)),
                           ('a prompt with no rule: Yes for the session',
                            line(now, dict(ANSWERED, grantScope='session'))),
                           ('a prompt with no rule: No', denial(now))):
            for version in ('2.1.336', '2.1.337'):
                with self.subTest(case=case, version=version):
                    entry = json.loads(text)
                    entry['version'] = version
                    self.assertEqual(mark(json.dumps(entry)), (now, True))

    def test_a_denial_a_shutdown_wrote_has_a_time_and_does_not_count(self):
        # A call that a shutdown cut off has a `user-rejected` denial with `interruptedByShutdown` true (not documented;
        # check it after an update): no person. Only `true` counts as that
        now = at(9, 21)
        running = json.loads(denial(now, interruptedByShutdown=True))
        del running['toolDenialBeforeRun']  # a call that had started
        for text in (denial(now, interruptedByShutdown=True), json.dumps(running)):
            self.assertEqual(mark(text), (now, False), text[-80:])
        # a version that stops writing it counts the line again: a question shown, not one hidden
        for value in (False, None, 'true', 1):
            with self.subTest(interruptedByShutdown=value):
                self.assertEqual(mark(denial(now, interruptedByShutdown=value)), (now, True))

    def test_other_denials_a_headless_one_and_a_rules_auto_modes_or_hooks_decision_do_not_a_persons_does(self):
        now = at(9, 21)
        for kind in NOT_ANSWERS + ('User-Rejected', 'user_rejected', 'user-rejected ', 'rejected'):
            with self.subTest(kind=kind):
                self.assertEqual(mark(denial(now, kind)), (None, False))  # no time: not even a line the read ends at
        for kind in (None, 7, ['user-rejected'], {'kind': 'user-rejected'}):
            self.assertEqual(mark(denial(now, kind)), (None, False), kind)
        # a headless session: a program's No, or an ask it refused for want of a place to show it
        for entrypoint in HEADLESS:
            self.assertEqual(mark(denial(now, entrypoint=entrypoint)), (now, False), entrypoint)
        # where the line also carries a decision, the decision decides: a rule's, auto mode's or a hook's is no answer
        # (a rule's: an ask refused with no place to show it, headless, up to 2.1.333), and a person's No as written up to 2.1.326 is one
        for decision in ({'decision': 'reject', 'source': 'config'},
                         {'decision': 'reject', 'source': 'config', 'reasonType': 'rule', 'ruleSource': 'userSettings',
                          'reasonCode': 'rule:userSettings'},
                         {'decision': 'reject', 'source': 'config', 'reasonType': 'classifier',
                          'reasonCode': 'classifier:auto-mode'},
                         HELD, {'decision': 'reject', 'source': 'config', 'reasonType': 'hook'}):
            self.assertEqual(mark(denial(now, permissionDecision=decision)), (now, False), decision)
        self.assertEqual(mark(denial(now, permissionDecision={'decision': 'reject', 'source': 'user_reject'})),
                         (now, True))
        # a denial that is not at the top of the line
        for text in (plain('user', now, toolUseResult={'toolDenialKind': 'user-rejected'}),
                     plain('attachment', now, attachment={'toolDenialKind': 'user-rejected'})):
            self.assertEqual(mark(text), (None, False), text[:60])

    def test_every_entrypoint_but_the_headless_ones_counts(self):
        # a person's answer, a decision or a No's denial, counts under every entrypoint but those a program drives, and
        # under one not in the table too (a new one fails toward showing the question)
        now = at(9, 21)
        for entrypoint in TABLE + ('an-entrypoint-from-a-later-version',):
            with self.subTest(entrypoint=entrypoint):
                self.assertEqual(mark(line(now, ANSWERED, entrypoint)), (now, entrypoint not in HEADLESS))
                self.assertEqual(mark(denial(now, entrypoint=entrypoint)), (now, entrypoint not in HEADLESS))
        self.assertEqual(sorted(ask_hold.HEADLESS), sorted(HEADLESS))
        self.assertTrue(set(HEADLESS) <= set(TABLE))

    def test_a_line_that_names_no_entrypoint_counts_as_a_new_one_does(self):
        # a version that drops the field, or writes it as something that is not a name: a person's answer there still
        # counts, so a mistake shows a question rather than hiding one
        now = at(9, 21)
        unnamed = json.loads(line(now))
        del unnamed['entrypoint'], unnamed['session_id']
        self.assertEqual(mark(json.dumps(unnamed)), (now, True))
        for entrypoint in (None, 7, ['cli'], {'name': 'cli'}):
            with self.subTest(entrypoint=entrypoint):
                self.assertEqual(mark(line(now, ANSWERED, entrypoint)), (now, True))
                self.assertEqual(mark(line(now, HELD, entrypoint)), (now, False))  # a hook's answer still doesn't

    def test_a_hook_a_rule_auto_mode_or_a_headless_session_does_not(self):
        # in an attended session a rule decides as `config`, allow or deny (these shapes are real ones); `user_*` with a
        # rule's reason is a program only in a headless session, where it is a rule passed on the command line
        now = at(9, 21)
        for decision, entrypoint in (
                (HELD, 'cli'),
                ({'decision': 'reject', 'source': 'hook', 'reasonCode': 'hook:PermissionRequest'}, 'cli'),
                ({'decision': 'accept', 'source': 'config'}, 'cli'),
                ({'decision': 'accept', 'source': 'config', 'reasonType': 'rule', 'ruleSource': 'userSettings'},
                 'cli'),  # an allow rule
                ({'decision': 'reject', 'source': 'config', 'reasonType': 'rule', 'ruleSource': 'userSettings',
                  'reasonCode': 'rule:userSettings'}, 'cli'),  # a deny rule
                ({'decision': 'reject', 'source': 'config', 'reasonType': 'classifier',
                  'reasonCode': 'classifier:auto-mode'}, 'cli'),  # auto mode
                (ANSWERED, 'sdk-cli'),  # a headless agent: a question its program answered
                ({'decision': 'accept', 'source': 'user_temporary', 'ruleSource': 'flagSettings',
                  'reasonCode': 'rule:flagSettings'}, 'sdk-cli'),
                ({'decision': 'reject', 'source': 'user_reject', 'ruleSource': 'flagSettings',
                  'reasonCode': 'rule:flagSettings'}, 'sdk-cli'),
                # the Claude app counts a person's answer only, like the terminal
                (HELD, 'claude-desktop'),
                ({'decision': 'accept', 'source': 'config'}, 'claude-desktop')):
            self.assertEqual(mark(line(now, decision, entrypoint)), (now, False), (decision, entrypoint))

    def test_only_a_decision_or_a_user_rejected_denial_has_a_time(self):
        now = at(9, 21)
        # a decision line and a denial line have one, whether they count or not
        for text, by_person in ((line(now), True), (line(now, HELD), False), (denial(now), True),
                                (denial(now, entrypoint='sdk-cli'), False)):
            self.assertEqual(mark(text), (now, by_person), text[-80:])
        nested = plain('attachment', now, attachment={'hookSpecificOutput': {'permissionDecision': 'deny'}})
        # a decision object that is not at the top of the line, whatever it holds: only a decision line gives a time
        in_dict = [plain('attachment', now, attachment={'hookSpecificOutput': {'permissionDecision': dict(ANSWERED)}}),
                   plain('user', now, message={'permissionDecision': dict(ANSWERED)}),
                   plain('user', now, toolUseResult={'permissionDecision': dict(ANSWERED)})]
        for text in (plain('user', now), queued(now), plain('queue-operation', now, operation='enqueue'),
                     plain('summary', now), nested, line(now, None), line(now, 'user_temporary'),
                     line(now, ['user_temporary']), *in_dict):
            self.assertEqual(mark(text), (None, False), text[:60])

    def test_a_decision_with_no_time_has_none(self):
        # not 1970: a line with no `timestamp` key is older than every cut, and would end the read there
        for decision, entrypoint in ((ANSWERED, 'cli'), (HELD, 'cli'), (ANSWERED, 'sdk-cli')):
            self.assertEqual(mark(line(None, decision, entrypoint)), (None, False), (decision, entrypoint))
        self.assertEqual(mark(denial(None)), (None, False))

    def test_a_line_without_the_decision_or_denial_bytes_is_not_even_parsed(self):
        # 21% of the transcript lines carry no time at all (the author's machine, 2026-11-26) and most others no decision:
        # the read is one `in` or two each
        with unittest.mock.patch.object(ask_hold.json, 'loads', side_effect=AssertionError('parsed')):
            self.assertEqual(mark(queued(at(9, 21))), (None, False))
            self.assertEqual(mark(plain('last-prompt')), (None, False))
            for kind in NOT_ANSWERS:  # a denial that is no answer
                self.assertEqual(mark(denial(at(9, 21), kind)), (None, False), kind)
            with self.assertRaises(AssertionError):  # the bytes are there (nested): parsed, then not top level
                mark(plain('attachment', at(9, 21), attachment={'hookSpecificOutput': {'permissionDecision': 'deny'}}))
            with self.assertRaises(AssertionError):  # a No or an Esc: parsed
                mark(denial(at(9, 21)))

    def test_a_line_that_cannot_be_read_has_no_time(self):
        for raw in (b'', b'{"type":"summary","summary":"x"}', b'{"timestamp":"yesterday"}', b'{"timestamp":5}',
                    b'[1, 2]', b'{"permissionDecision":', b'\xff\xfe', b'{"permissionDecision":{},"timestamp":5}',
                    b'{"permissionDecision":{"source":"user_temporary"},"timestamp":"yesterday"}',
                    b'["permissionDecision"]'):
            self.assertEqual(ask_hold.mark(raw), (None, False), raw)


HUMAN = {'kind': 'human'}
# Every other kind of `origin` in the Agent SDK's published types (0.3.355), and `plugin`, seen in transcripts: another
# session's or agent's message, a parent agent's, a background notice, an event from a channel, a plugin's prompt (a
# wake-up of idle-compact), Claude Code going on by itself, ...
PROGRAMS = ({'kind': 'peer', 'from': 'another-session', 'name': 'another', 'body': 'human'}, {'kind': 'coordinator'},
            {'kind': 'task-notification', 'producer': 'bash', 'runId': 'r1'},
            {'kind': 'task-notification', 'subkind': 'scheduled-trigger', 'fireReason': 'scheduled'},
            {'kind': 'channel', 'server': 'human'}, {'kind': 'plugin', 'name': 'idle-compact'},
            {'kind': 'auto-continuation'}, {'kind': 'unclassified'},
            {'kind': 'observer', 'from': 'a1', 'senderTaskId': 't1'}, {'kind': 'observer-activity'})
UNSAID = object()  # no such key


def prompt(when, origin=UNSAID, source='typed', turn='human', entrypoint='cli', text='...', **fields):
    """A prompt's transcript line, the shape of real ones (2.1.354); `origin` as given, or no such key."""
    entry = {
        'parentUuid': '22222222-0000-4000-8000-000000000000', 'isSidechain': False,
        'promptId': '33333333-0000-4000-8000-000000000000', 'type': 'user',
        'message': {'role': 'user', 'content': text}, 'uuid': '44444444-0000-4000-8000-000000000000',
        'permissionMode': 'default', 'turnOrigin': turn, 'turnPosition': 0, 'userType': 'external',
        'entrypoint': entrypoint, 'cwd': '/srv/work', 'sessionId': SESSION, 'version': '2.1.354', 'gitBranch': 'HEAD',
    }
    if when is not None:
        entry['timestamp'] = stamp(when)
    if source is not None:
        entry['promptSource'] = source
    if origin is not UNSAID:
        entry['origin'] = origin
    entry.update(fields)
    return json.dumps(entry, separators=(',', ':'))


def sent_meanwhile(when, origin=UNSAID, entrypoint='cli', **fields):
    """The line of a prompt sent while the agent was working and taken inside its turn, the shape of real ones (2.1.346):
    an attachment, with the prompt's origin in it and none at the top; stamped when it was sent. `fields` are the
    attachment's, where real lines have their `isMeta` and `hostsOwnTurn`."""
    attachment = {'type': 'queued_command', 'prompt': '...', 'source_uuid': '44444444-0000-4000-8000-000000000000',
                  'commandMode': 'prompt', 'timestamp': stamp(when)}
    if origin is not UNSAID:
        attachment['origin'] = origin
    attachment.update(fields)
    return plain('attachment', when, entrypoint, isSidechain=False, attachment=attachment)


def written(text):
    return ask_hold.written_at(text.encode())


class Written(unittest.TestCase):
    """A prompt a person wrote: Claude Code marks the message itself (`origin.kind` `human`), whatever sent it. The shapes
    are real ones (2.1.296 to 2.1.355), their content left out."""

    def test_a_prompt_with_the_mark_counts_however_it_was_sent(self):
        # `typed`, `suggestion_accepted` and `queued` at the terminal, `queued` with `queueSkipSlashCommands` on those
        # that look sent by Remote Control, `sdk` from the Claude app; one a later version names, and none
        now = at(9, 21)
        for source in ('typed', 'suggestion_accepted', 'queued', 'sdk', 'a-later-source', None):
            for entrypoint in TABLE + ('an-entrypoint-from-a-later-version',):  # a program's too: the mark is the message's
                with self.subTest(source=source, entrypoint=entrypoint):
                    self.assertEqual(written(prompt(now, HUMAN, source, entrypoint=entrypoint)), now)
        self.assertEqual(written(prompt(now, HUMAN, 'queued', queueSkipSlashCommands=True)), now)
        self.assertEqual(written(prompt(now, dict(HUMAN, device='a-later-field'))), now)

    def test_a_prompt_without_the_mark_does_not(self):
        # a `claude -p` run's and an SDK host's prompts say `sdk` twice and have no `origin`
        now = at(9, 21)
        for source, turn in (('sdk', 'sdk'), ('system', 'scheduled'), ('system', 'system'), ('typed', 'human'),
                             ('queued', 'human'), ('suggestion_accepted', 'human'), ('sdk', 'human')):
            for entrypoint in ('cli', 'claude-desktop', 'sdk-cli', 'sdk-py'):
                with self.subTest(source=source, turn=turn, entrypoint=entrypoint):
                    self.assertIsNone(written(prompt(now, source=source, turn=turn, entrypoint=entrypoint)))

    def test_what_a_program_sends_does_not(self):
        now = at(9, 21)
        for origin in PROGRAMS:
            with self.subTest(origin=origin):
                # `turnOrigin` human: taken inside a turn that a person began
                for turn in ('human', 'system', 'peer'):
                    self.assertIsNone(written(prompt(now, origin, 'system', turn)))
                self.assertIsNone(written(sent_meanwhile(now, origin, by='human')))  # `by`: so that the line is parsed
        # an SDK host's, sent while the agent worked: no `origin`
        self.assertIsNone(written(sent_meanwhile(now, entrypoint='sdk-cli', hostsOwnTurn=True, by='human')))

    def test_the_turns_mark_alone_does_not(self):
        # Claude Code writes `turnOrigin` human on every message of its own in a turn a person began: the summary of an
        # automatic compaction, hours later, and a `!` command's output when it ends
        now = at(9, 21)
        self.assertIsNone(written(prompt(now, source=None, isCompactSummary=True, isVisibleInTranscriptOnly=True)))
        self.assertIsNone(written(prompt(now, source=None, text='<bash-stdout>...</bash-stdout>')))

    def test_a_prompt_sent_while_the_agent_was_working_counts(self):
        now = at(9, 21)
        for entrypoint in ('cli', 'claude-desktop', 'sdk-cli', 'sdk-ts'):
            self.assertEqual(written(sent_meanwhile(now, HUMAN, entrypoint)), now, entrypoint)
        self.assertEqual(written(sent_meanwhile(now, HUMAN, isMeta=True)), now)

    def test_a_mark_of_another_type_or_word_is_none(self):
        now = at(9, 21)
        for origin in ('human', ['human'], {'kind': ['human']}, {'kind': {'human': 'human'}}, {'kind': None, 'by': 'human'},
                       {'human': 'human'}, {'kind': 'Human', 'by': 'human'}, {'kind': 'human ', 'by': 'human'}, {}, None,
                       True, 7, [HUMAN]):
            with self.subTest(origin=origin):
                self.assertIsNone(written(prompt(now, origin, by='human')))
                self.assertIsNone(written(sent_meanwhile(now, origin, by='human')))
        for attachment in ('human', ['human'], [{'origin': HUMAN}], None, 7, True, {}):
            with self.subTest(attachment=attachment):
                self.assertIsNone(written(plain('attachment', now, attachment=attachment, by='human')))

    def test_the_mark_inside_another_lines_text_or_deeper_is_none(self):
        now = at(9, 21)
        real = prompt(now, HUMAN)
        for text in (prompt(now, source='sdk', turn='sdk', text=real),  # a line of a transcript pasted as a prompt
                     line(now, CONFIG).replace('...', json.dumps(real)[1:-1]),  # one a tool printed
                     prompt(now, source='sdk', message={'role': 'user', 'content': '...', 'origin': HUMAN}),
                     plain('attachment', now, attachment={'type': 'file', 'content': {'origin': HUMAN}}),
                     plain('user', now, toolUseResult={'origin': HUMAN, 'attachment': {'origin': HUMAN}}),
                     plain('user', now, toolUseResult=[json.loads(real)]), json.dumps([json.loads(real)]),
                     json.dumps(real), prompt(now, {'kind': 'peer', 'body': real, 'origin': HUMAN})):
            self.assertIsNone(written(text), text[:200])

    def test_a_marked_line_with_no_time_or_one_that_cannot_be_read_is_none(self):
        now = at(9, 21)
        self.assertIsNone(written(prompt(None, HUMAN)))
        for value in ('yesterday', 5, None, ''):
            self.assertIsNone(written(prompt(now, HUMAN, timestamp=value)), value)
        whole = prompt(now, HUMAN)
        for raw in (whole[:-1], whole[whole.index('"message"'):], '"human"', '["human"]', '{"origin":{"kind":"human"}}', ''):
            self.assertIsNone(written(raw), raw[:60])
        self.assertIsNone(ask_hold.written_at(b'\xff\xfe "human"'))

    def test_only_a_line_that_holds_the_word_as_a_value_is_parsed(self):
        now = at(9, 21)
        with unittest.mock.patch.object(ask_hold.json, 'loads', side_effect=AssertionError('parsed')):
            for text in (prompt(now, source='sdk', turn='sdk'), line(now), queued(now), plain('last-prompt'),
                         prompt(now, source='sdk', turn='sdk', text=prompt(now, HUMAN))):  # quoted: its quotes are escaped
                self.assertIsNone(written(text))
            with self.assertRaises(AssertionError):
                written(prompt(now, HUMAN))

    def test_a_line_written_with_blanks_between_its_parts_is_read(self):
        now = at(9, 21)
        self.assertEqual(written(json.dumps(json.loads(prompt(now, HUMAN)), separators=(', ', ' : '))), now)


def with_session_id(text, value=SESSION):
    """The line with a top-level `session_id`, as a main session's answer line carries in an interactive terminal session
    (a `claude -p` run's has none)."""
    return json.dumps({**json.loads(text), 'session_id': value})


class ProgramsEntrypoint(unittest.TestCase):
    """An answer in a session whose entrypoint is a program's counts when its line carries `session_id`, as a main session's
    answer line does in an interactive terminal session: a setting in the environment can give one such an entrypoint. The
    shapes are the probe's on 2.1.353 and 2.1.354 (2026-12-21): an interactive session with that entrypoint, and
    `claude -p` runs a program answered."""

    def test_a_line_that_has_session_id_counts(self):
        # an id that differs from the line's `sessionId` (seen) counts as one that matches it does
        now = at(9, 21)
        for entrypoint in HEADLESS:
            self.assertEqual(mark(line(now, ANSWERED, entrypoint)), (now, False), entrypoint)
            for value in (SESSION, 'an-earlier-session'):
                with self.subTest(session_id=value, entrypoint=entrypoint):
                    self.assertEqual(mark(with_session_id(line(now, ANSWERED, entrypoint), value)), (now, True))
                    self.assertEqual(mark(denial(now, entrypoint=entrypoint, session_id=value)), (now, True))

    def test_what_is_no_answer_stays_none_with_session_id(self):
        now = at(9, 21)
        for decision in (HELD, CONFIG, {'decision': 'accept', 'source': 'config', 'reasonType': 'rule',
                                        'ruleSource': 'cliArg'}):
            self.assertEqual(mark(with_session_id(line(now, decision, 'sdk-cli'))), (now, False), decision)
        self.assertEqual(mark(denial(now, entrypoint='sdk-cli', interruptedByShutdown=True, session_id=SESSION)),
                         (now, False))
        for kind in NOT_ANSWERS:
            self.assertEqual(mark(denial(now, kind, entrypoint='sdk-cli', session_id=SESSION)), (None, False), kind)


# bytes per read: a line is split across reads at 7 and 100; at 1 MiB the whole file is one read
CHUNKS = (7, 100, 1 << 20)


class Transcripts(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config = Path(self._tmp.name)
        self.env = unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.config)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def write(self, name, lines, mtime, tail=''):
        path = self.config / 'projects' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(''.join(f'{text}\n' for text in lines) + tail)
        os.utime(path, (mtime, mtime))
        return path

    def test_the_newest_answer_after_the_cut_is_found_across_chunks(self):
        now = at(9, 21, 22)
        lines = [line(now - 30 * MIN), line(now - 15 * MIN), line(now - 10 * MIN, HELD, answers=False),
                 line(now - 2 * MIN), line(now - 1 * MIN, HELD, answers=False)]
        path = self.write('p/a.jsonl', lines, now)
        for chunk in CHUNKS:  # lines split across reads, and the whole file in one
            self.assertEqual(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), mark(lines[3])[0], chunk)

    def test_the_read_ends_at_the_first_decision_line_older_than_the_cut(self):
        # decision lines are in time order, but for gaps of seconds (the largest seen: 9.6 s): this pins that the read ends
        # there and goes no further back
        now = at(9, 21)
        path = self.write('p/a.jsonl', [line(now - 5 * MIN), line(now - 25 * MIN, HELD, answers=False),
                                        line(now - 3 * MIN, HELD, answers=False)], now)
        for chunk in CHUNKS:
            self.assertIsNone(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), chunk)

    def test_the_read_ends_at_a_denial_older_than_the_cut_too(self):
        # the No and Esc denials are in order with the decision lines (none seen out of order), so one older than the cut
        # ends the read as a decision does, a shutdown's (no answer) as well as a person's
        now = at(9, 21)
        for older in (denial(now - 25 * MIN), denial(now - 25 * MIN, interruptedByShutdown=True)):
            path = self.write('p/a.jsonl', [line(now - 5 * MIN), older, line(now - 3 * MIN, HELD, answers=False)], now)
            for chunk in CHUNKS:
                self.assertIsNone(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), chunk)
        # and a denial that is no answer (a rule's) has no time: the read goes on past it
        path = self.write('p/a.jsonl', [line(now - 5 * MIN), denial(now - 25 * MIN, 'permission-rule')], now)
        for chunk in CHUNKS:
            self.assertEqual(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), now - 5 * MIN, chunk)

    def test_a_no_or_an_esc_is_the_newest_answer_and_a_shutdowns_denial_is_none(self):
        now = at(9, 21)
        lines = [line(now - 15 * MIN), denial(now - 8 * MIN), line(now - 6 * MIN, HELD, answers=False),
                 denial(now - 2 * MIN, interruptedByShutdown=True), denial(now - MIN, 'interrupted')]
        path = self.write('p/a.jsonl', lines, now)
        for chunk in CHUNKS:
            self.assertEqual(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), mark(lines[1])[0], chunk)

    def test_an_answer_is_found_behind_queued_messages_and_lines_with_no_time(self):
        # a transcript's shape at a hold: an answer 85 s before it, then two `queued_command` attachments
        # stamped about 30 minutes before (when they were queued), lines with no time, and the hold; a read that
        # ended at the first older line never reached the answer
        now = at(10, 54, 30)
        answer = line(now - 85)
        before = [line(now - 33 * MIN, CONFIG, answers=False),
                  *[plain(kind) for kind in NO_TIME],
                  plain('queue-operation', now - 31 * MIN, entrypoint=None, operation='enqueue'),
                  plain('queue-operation', now - 85, entrypoint=None, operation='dequeue')]
        after = [queued(now - 31 * MIN), queued(now - 31 * MIN),
                 plain('api-request-blob'), plain('api-request', now - 84.9, entrypoint=None),
                 *[plain(kind) for kind in NO_TIME],
                 plain('frame-link', now - 9 * 60 * MIN),
                 line(now - 1, HELD, answers=False)]
        path = self.write('p/a.jsonl', [*before, answer, *after], now)
        for chunk in CHUNKS:
            self.assertEqual(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), mark(answer)[0], chunk)
        # an answer written before the config line, which is older than the cut: the read ends at the config line and
        # never reaches it (an order real decision lines don't have, on purpose: it pins where the read stops)
        path = self.write('p/b.jsonl', [line(now - 10 * MIN), *before, *after], now)
        for chunk in CHUNKS:
            self.assertIsNone(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), chunk)

    def test_a_line_split_by_the_real_read_size_is_found(self):
        # reads go back from the end, CHUNK bytes at a time: here the first read (the last CHUNK bytes) starts in the
        # middle of the answer's line, which the second read finishes (a file over 1 MiB, as real transcripts are)
        now = at(9, 21)
        answer = line(now - 5 * MIN)
        base = len(plain('last-prompt', pad=''))

        def filler(size):
            return plain('last-prompt', pad='x' * (size - base))

        head = filler(300)
        tail = filler(ask_hold.CHUNK - len(answer) - 2 + len(answer) // 2)
        path = self.write('p/a.jsonl', [head, answer, tail], now)
        boundary = path.stat().st_size - ask_hold.CHUNK
        self.assertTrue(len(head) + 1 < boundary < len(head) + 1 + len(answer), boundary)
        self.assertEqual(ask_hold.seen_in(path, now - 20 * MIN), mark(answer)[0])

    def test_a_line_still_being_written_is_skipped(self):
        now = at(9, 21)
        partial = line(now - MIN)
        # cut after its decision, so the reader does try to parse it
        path = self.write('p/a.jsonl', [line(now - 4 * MIN)], now, tail=partial[:partial.index('"toolUseResult"')])
        for chunk in CHUNKS:
            self.assertEqual(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), mark(line(now - 4 * MIN))[0], chunk)

    def test_a_line_that_is_not_json_in_the_middle_is_skipped(self):
        now = at(9, 21)
        path = self.write('p/a.jsonl', [line(now - 4 * MIN), '{"type":"user","permissionDecision":{',
                                        line(now - MIN, HELD, answers=False)], now)
        for chunk in CHUNKS:
            self.assertEqual(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), mark(line(now - 4 * MIN))[0], chunk)

    def test_a_prompt_a_person_wrote_is_found_in_the_last_20_minutes_only(self):
        now = at(9, 21)
        for form in (prompt, sent_meanwhile):
            for ago, seen in ((0, True), (5 * MIN, True), (20 * MIN, True), (20 * MIN + 0.001, False), (25 * MIN, False)):
                # auto mode's own decision after the prompt, as before a question: the read goes on past it
                path = self.write('p/a.jsonl', [line(now - 90 * MIN, CONFIG), form(now - ago, HUMAN), line(now, CONFIG),
                                                *[plain(kind) for kind in NO_TIME], prompt(now, source='sdk', turn='sdk')], now)
                for chunk in CHUNKS:
                    with self.subTest(form=form.__name__, ago=ago, chunk=chunk):
                        got = ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk)
                        self.assertEqual(got, now - ago if seen else None)

    def test_an_older_prompt_does_not_end_the_read(self):
        # one sent while a dialog was open is stamped when it was sent and written after the answer
        now = at(9, 21)
        for form in (prompt, sent_meanwhile):
            path = self.write('p/a.jsonl', [line(now - 90 * MIN, CONFIG), line(now - 5 * MIN), form(now - 25 * MIN, HUMAN),
                                            line(now - MIN, HELD, answers=False)], now)
            for chunk in CHUNKS:
                self.assertEqual(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), now - 5 * MIN, (form.__name__, chunk))

    def test_the_read_ends_at_an_older_decision_before_a_prompt_too(self):
        # no real order (a prompt's line is never written before a decision older than its stamp): it pins that a prompt
        # costs no longer read
        now = at(9, 21)
        path = self.write('p/a.jsonl', [prompt(now - 5 * MIN, HUMAN), line(now - 25 * MIN, CONFIG),
                                        prompt(now - MIN, source='sdk', turn='sdk')], now)
        for chunk in CHUNKS:
            self.assertIsNone(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), chunk)

    def test_a_prompt_in_a_transcript_cut_in_the_middle(self):
        # its first line without its start, its last still being written: the whole lines between are read
        now = at(9, 21)
        first, last = prompt(now - 9 * MIN, HUMAN), prompt(now - MIN, HUMAN)
        path = self.write('p/a.jsonl', [first[40:], prompt(now - 4 * MIN, HUMAN), line(now - 3 * MIN, CONFIG)], now,
                          tail=last[:-1])
        for chunk in CHUNKS:
            self.assertEqual(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), now - 4 * MIN, chunk)
        path = self.write('p/a.jsonl', [first[40:]], now, tail=last[:-1])
        for chunk in CHUNKS:
            self.assertIsNone(ask_hold.seen_in(path, now - 20 * MIN, chunk=chunk), chunk)

    def test_the_newest_of_a_prompt_and_an_answer_in_different_sessions(self):
        now = at(9, 21)
        self.write('p/a.jsonl', [prompt(now - 9 * MIN, HUMAN)], now)
        self.write('p/b.jsonl', [line(now - 6 * MIN)], now)
        self.assertEqual(ask_hold.last_seen(now, None), (now - 6 * MIN, None))
        self.write('q/c.jsonl', [sent_meanwhile(now - 2 * MIN, HUMAN)], now)
        self.assertEqual(ask_hold.last_seen(now, None), (now - 2 * MIN, None))
        self.write('q/c.jsonl', [sent_meanwhile(now - 2 * MIN, HUMAN)], now - 25 * MIN)  # its mtime says nothing new
        self.assertEqual(ask_hold.last_seen(now, None), (now - 6 * MIN, None))

    def test_any_session_counts_and_no_subagents_transcript_is_read(self):
        # the subagents' are nearly all the files and bytes written lately: reading them took the hook 4 to 10 s of its 10 on
        # a loaded machine (2026-12-24)
        now = at(9, 21)
        agents = f'-srv-work/{SESSION}/subagents'
        for name in (f'{agents}/agent-a1b2.jsonl', f'{agents}/workflows/wf_55555555-0000-4000-8000-000000000000/agent-c3d4.jsonl'):
            self.write(name, [line(now - 2 * MIN), prompt(now - MIN, HUMAN)], now)
        self.write('-srv-work/old.jsonl', [line(now - 5 * MIN)], now - 25 * MIN)  # mtime says nothing new
        self.write('-var-lib-agent/h.jsonl', [line(now - MIN, entrypoint='sdk-cli')], now)
        with unittest.mock.patch.object(ask_hold, 'open', side_effect=open, create=True) as opened:
            self.assertEqual(ask_hold.last_seen(now, None), (None, None))
        self.assertEqual([Path(call.args[0]).name for call in opened.call_args_list], ['h.jsonl'])
        self.write('-srv-work/main.jsonl', [line(now - 9 * MIN)], now - 8 * MIN)
        self.assertEqual(ask_hold.last_seen(now, None)[0], now - 9 * MIN)
        self.write('-srv-work-other/other.jsonl', [line(now - 6 * MIN), line(now - MIN, HELD, answers=False)], now)
        self.assertEqual(ask_hold.last_seen(now, None)[0], now - 6 * MIN)
        self.write('-srv-work/main.jsonl', [line(now - 9 * MIN), denial(now - 30)], now - 30)
        self.assertEqual(ask_hold.last_seen(now, None)[0], now - 30)

    def test_no_transcripts_or_an_unreadable_one_is_no_answer(self):
        # a transcript whose open fails (patched, so for root too), a link to one that is gone and a directory of that
        # name: each is passed over, and the transcripts around it are read
        now = at(9, 21)
        self.assertEqual(ask_hold.last_seen(now, None), (None, None))
        for name in ('a/a.jsonl', 'p/a.jsonl', 'p/b.jsonl', 'z/a.jsonl'):
            self.write(name, [line(now - (5 if name == 'p/a.jsonl' else 1) * MIN)], now)
        projects = self.config / 'projects'
        (projects / 'p' / 'gone.jsonl').symlink_to(projects / 'none.jsonl')
        (projects / 'p' / 'folder.jsonl').mkdir()

        def fails_but_one(path, *args):
            if not str(path).endswith(os.path.join('p', 'a.jsonl')):
                raise PermissionError(path)
            return open(path, *args)

        with unittest.mock.patch.object(ask_hold, 'open', side_effect=fails_but_one, create=True) as opened:
            self.assertEqual(ask_hold.last_seen(now, None), (mark(line(now - 5 * MIN))[0], None))
        self.assertEqual(opened.call_count, 5)  # the four and the directory, whose open fails for real too

    def test_only_transcripts_are_read(self):
        now = at(9, 21)
        for name in ('p/a.jsonl.bak', 'p/a.json', 'p/jsonl', 'p/a.JSONL', 'p/memory/a.md'):
            self.write(name, [line(now - MIN)], now)
        self.assertEqual(ask_hold.last_seen(now, None), (None, None))


# housekeepd's table, cut to the columns used here: `who` is `page` or `push` for a person's answer, `answered` the time
# in seconds since 1970
SCHEMA = ('CREATE TABLE agent_prompts (id INTEGER PRIMARY KEY, kind TEXT, opened REAL, state TEXT, who TEXT, '
          'answered REAL)')


class Store(unittest.TestCase):
    """The answers store, as a temp database with that table (WAL mode, as the real one is)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / 'housekeepd.sqlite'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute(SCHEMA)
        self.env = unittest.mock.patch.dict(os.environ, {STORE: str(self.path)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def add(self, who, answered, state='allowed', kind='question'):
        opened = answered - 30 if isinstance(answered, (int, float)) else 0.0
        self.db.execute('INSERT INTO agent_prompts (kind, opened, state, who, answered) VALUES (?, ?, ?, ?, ?)',
                        (kind, opened, state, who, answered))
        self.db.commit()

    def clear(self):
        self.db.execute('DELETE FROM agent_prompts')
        self.db.commit()

    def test_the_user_answering_on_the_page_or_by_a_push_counts(self):
        # every kind of prompt housekeepd's agent asks (a question, a tool's approval, a plan), allowed and denied
        now = at(9, 21)
        for who in ('page', 'push'):
            for kind in ('question', 'tool', 'plan'):
                for state in ('allowed', 'denied'):
                    with self.subTest(who=who, kind=kind, state=state):
                        self.clear()
                        self.add(who, now - 5 * MIN, state, kind)
                        self.assertEqual(ask_hold.housekeepd_answer(now - 20 * MIN, os.environ[STORE]), now - 5 * MIN)

    def test_the_newest_answer_is_the_answer(self):
        now = at(9, 21)
        self.add('page', now - 9 * MIN)
        self.add('push', now - 2 * MIN, 'denied', 'tool')
        self.add('page', now - 7 * MIN)
        self.assertEqual(ask_hold.housekeepd_answer(now - 20 * MIN, os.environ[STORE]), now - 2 * MIN)

    def test_the_hk_command_a_voided_prompt_and_another_spelling_do_not(self):
        now = at(9, 21)
        for kind in ('question', 'tool'):
            self.add('hk', now - 2 * MIN, kind=kind)  # any agent with the CLI token
            self.add('hk', now - 2 * MIN, 'denied', kind)
        self.add('', now - 2 * MIN, state='void')  # voided: nobody answered
        self.add(None, now - 2 * MIN, state='void')  # a voided prompt that never had a `who`
        self.add(None, None, state='open')  # waiting
        for who in ('HK', 'PAGE', 'Page', 'Push', 'PUSH', 'page ', ' push', 'pages'):  # the exact words only
            self.add(who, now - 2 * MIN)
        self.assertIsNone(ask_hold.housekeepd_answer(now - 20 * MIN, os.environ[STORE]))

    def test_an_answer_before_the_cut_does_not(self):
        now = at(9, 21)
        self.add('page', now - 20 * MIN - 1)
        self.assertIsNone(ask_hold.housekeepd_answer(now - 20 * MIN, os.environ[STORE]))
        self.add('page', now - 20 * MIN)
        self.assertEqual(ask_hold.housekeepd_answer(now - 20 * MIN, os.environ[STORE]), now - 20 * MIN)

    def test_an_answer_stamped_after_now_counts(self):
        # no bound at now: decide() takes the time before it reads, and a clock can be a little behind
        now = at(9, 21)
        self.add('page', now + 40 * MIN)
        self.assertEqual(ask_hold.housekeepd_answer(now - 20 * MIN, os.environ[STORE]), now + 40 * MIN)

    def test_a_text_in_the_time_column_hides_no_answer(self):
        # the real column is REAL, and a text that is no number stays text: it sorts above every number, so a MAX over
        # the window would return it and the answers beside it would be lost
        now = at(9, 21)
        self.add('page', 'yesterday')
        self.add('push', now - 3 * MIN)
        self.add('page', now - 9 * MIN)
        self.assertEqual(ask_hold.housekeepd_answer(now - 20 * MIN, os.environ[STORE]), now - 3 * MIN)

    def test_a_store_that_cannot_be_read_raises_and_stays_as_it_was(self):
        now = at(9, 21)
        self.add('page', now - MIN)
        elsewhere = self.path.with_name('none') / 'housekeepd.sqlite'
        garbage = self.path.with_name('garbage.sqlite')
        garbage.write_bytes(b'not a database\n' * 100)
        other_table = self.path.with_name('other.sqlite')
        other = sqlite3.connect(other_table)
        other.execute('CREATE TABLE agent_prompts (id INTEGER PRIMARY KEY, who TEXT)')  # a column that moved away
        other.commit()
        other.close()
        text_time = self.path.with_name('text.sqlite')
        changed = sqlite3.connect(text_time)
        changed.execute('CREATE TABLE agent_prompts (id INTEGER PRIMARY KEY, who TEXT, answered TEXT)')  # a type that moved
        changed.execute("INSERT INTO agent_prompts (who, answered) VALUES ('page', 'yesterday')")
        changed.commit()
        changed.close()
        for path in (elsewhere, self.path.with_name('missing.sqlite'), garbage, other_table):
            with self.subTest(path=path.name):
                with self.assertRaises(sqlite3.Error):
                    ask_hold.housekeepd_answer(now - 20 * MIN, str(path))
                when, unread = ask_hold.last_seen(now, str(path))  # no answer, and why, for the reason and the person
                self.assertIsNone(when)
                self.assertTrue(unread.startswith(f"the answers store {path} can't be read ("), unread)
                self.assertTrue(unread.endswith(')'), unread)
        # a time column whose type moved: read, and its text is no answer
        self.assertIsNone(ask_hold.housekeepd_answer(now - 20 * MIN, str(text_time)))
        self.assertFalse(elsewhere.parent.exists())  # nothing was made for a store that isn't there
        self.assertFalse(self.path.with_name('missing.sqlite').exists())
        self.assertEqual(garbage.read_bytes(), b'not a database\n' * 100)

    def test_a_locked_store_raises_after_the_wait(self):
        now = at(9, 21)
        locked = self.path.with_name('locked.sqlite')  # a rollback-journal store, as a writer's lock stops readers
        writer = sqlite3.connect(locked, isolation_level=None)
        self.addCleanup(writer.close)
        writer.execute(SCHEMA)
        writer.execute("INSERT INTO agent_prompts (kind, state, who, answered) VALUES ('question', 'allowed', 'page', ?)",
                       (now - MIN,))
        with unittest.mock.patch.dict(os.environ, {STORE: str(locked)}):
            self.assertEqual(ask_hold.housekeepd_answer(now - 20 * MIN, os.environ[STORE]), now - MIN)
            writer.execute('BEGIN EXCLUSIVE')
            started = time.monotonic()
            with unittest.mock.patch.object(ask_hold, 'STORE_WAIT_S', 0.05), self.assertRaises(sqlite3.OperationalError):
                ask_hold.housekeepd_answer(now - 20 * MIN, os.environ[STORE])
            waited = time.monotonic() - started
            self.assertGreaterEqual(waited, 0.05)  # it waited for the lock, STORE_WAIT_S, before it gave up
            self.assertLess(waited, 5)  # and no longer: the hook has 10 s in all

    def test_a_path_with_uri_characters_is_read_as_that_path(self):
        # the store is opened by a file: URI: unquoted, a space, %, # or ? would name another file (or cut the path)
        now = at(9, 21)
        odd = self.path.with_name('a b%20c#d?.sqlite')
        other = self.path.with_name('a b c')  # what an unquoted %20 and a cut at # would open
        for path, answered in ((odd, now - 3 * MIN), (other, now - 9 * MIN)):
            db = sqlite3.connect(path)
            db.execute(SCHEMA)
            db.execute("INSERT INTO agent_prompts (kind, state, who, answered) VALUES ('question', 'allowed', 'page', ?)",
                       (answered,))
            db.commit()
            db.close()
        self.assertEqual(ask_hold.housekeepd_answer(now - 20 * MIN, str(odd)), now - 3 * MIN)

    def test_a_relative_path_is_not_read(self):
        # a hook runs in the session's folder, where a checkout could bring along a file of that name
        now = at(9, 21)
        self.add('page', now - 4 * MIN)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.path.parent)
        for relative in (self.path.name, f'./{self.path.name}', f'../{self.path.parent.name}/{self.path.name}'):
            with self.subTest(relative), unittest.mock.patch.object(ask_hold.sqlite3, 'connect') as connect:
                self.assertEqual(ask_hold.read_store(now - 20 * MIN, relative), (
                    None, f"the answers store {relative} can't be read (its path must be absolute, or start with ~)"))
                self.assertEqual(connect.call_count, 0)
        self.assertEqual(ask_hold.read_store(now - 20 * MIN, str(self.path)), (now - 4 * MIN, None))

    def test_the_wait_for_the_store_is_store_wait_and_under_the_hooks_timeout(self):
        [entry] = json.loads((PLUGIN / 'hooks' / 'hooks.json').read_text())['hooks']['PreToolUse']
        self.assertLess(ask_hold.STORE_WAIT_S, entry['hooks'][0]['timeout'])
        with unittest.mock.patch.object(ask_hold.sqlite3, 'connect', wraps=sqlite3.connect) as connect:
            ask_hold.housekeepd_answer(0, str(self.path))
        self.assertEqual(connect.call_count, 1)
        self.assertEqual(connect.call_args.kwargs['timeout'], ask_hold.STORE_WAIT_S)

    def test_the_newer_of_the_store_and_the_transcripts_is_the_answer(self):
        now = at(9, 21)
        config = self.path.parent / 'config'
        path = config / 'projects' / 'p' / 'a.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(line(now - 9 * MIN) + '\n')
        os.utime(path, (now - 8 * MIN, now - 8 * MIN))
        with unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(config)}):
            self.assertEqual(ask_hold.last_seen(now, os.environ.get(STORE)), (now - 9 * MIN, None))
            self.add('page', now - 15 * MIN)
            self.assertEqual(ask_hold.last_seen(now, os.environ.get(STORE)), (now - 9 * MIN, None))
            self.add('page', now - 4 * MIN)
            self.assertEqual(ask_hold.last_seen(now, os.environ.get(STORE)), (now - 4 * MIN, None))


class Answered(unittest.TestCase):
    def test_a_recent_answer_lets_the_question_through(self):
        now = at(9, 21, 22)
        for answered in (now - 22, now - 19 * MIN, now + 5 * MIN):
            for last in (now - 21 * MIN, now - 300 * MIN, None):
                self.assertFalse(ask_hold.verdict(WINDOW, now, last, answered)[0], (answered, last))
        self.assertEqual(ask_hold.verdict(WINDOW, now, now - 21 * MIN, now - 22)[1],
                         'it is 09:21, inside 09:00-19:00, but someone wrote a prompt or answered a question or '
                         'permission prompt less than a minute ago')
        self.assertEqual(ask_hold.verdict(WINDOW, now, None, now - 3 * MIN)[1],
                         'it is 09:21, inside 09:00-19:00, but someone wrote a prompt or answered a question or '
                         'permission prompt 3 min ago')

    def test_an_answer_20_minutes_old_holds(self):
        now = at(11)
        self.assertTrue(ask_hold.verdict(WINDOW, now, now - 21 * MIN, now - 20 * MIN)[0])
        self.assertFalse(ask_hold.verdict(WINDOW, now, now - 21 * MIN, now - 20 * MIN + 1)[0])

    def test_a_typed_prompt_is_named_first_and_the_clock_still_ends_the_hold(self):
        self.assertEqual(ask_hold.verdict(WINDOW, at(11), at(11) - 2 * MIN, at(11) - MIN)[1],
                         'it is 11:00, inside 09:00-19:00, but a prompt was typed 2 min ago')
        self.assertEqual(ask_hold.verdict(WINDOW, at(19), at(17), None), (False, 'it is 19:00, outside 09:00-19:00'))

    def test_no_history_and_no_answer_leaves_the_clock_to_decide(self):
        self.assertEqual(ask_hold.verdict(WINDOW, at(11), None, None),
                         (True, "it is 11:00, inside 09:00-19:00, the prompt history can't be read, and nobody wrote "
                                "a prompt or answered a question or permission prompt in a transcript it could read in "
                                "the last 20 min, so the clock decides"))


class AnsweredCommand(CommandBase):
    def answered(self, when, mtime=None, decision=ANSWERED, later=()):
        """A transcript whose lines are the answer and `later` ones; its mtime is the last line's time."""
        path = self.config / 'projects' / '-srv-work' / 'main.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join([line(when, decision, answers=decision is ANSWERED), *later]) + '\n')
        os.utime(path, (mtime or when, mtime or when))

    def store(self, who, answered):
        path = self.config / 'housekeepd.sqlite'
        db = sqlite3.connect(path)
        db.execute(SCHEMA)
        db.execute("INSERT INTO agent_prompts (kind, state, who, answered) VALUES ('question', 'allowed', ?, ?)",
                   (who, answered))
        db.commit()
        db.close()
        return path

    def held_reason(self, done):
        """The reason of a held question's denial: the hook ends with 0 and says nothing on stderr when it holds."""
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        return json.loads(done.stdout)['hookSpecificOutput']['permissionDecisionReason']

    def test_the_hook_lets_a_question_through_after_an_answer(self):
        # a question answered 22 s before this one, and a prompt typed 21 min before it
        self.typed(at(9))
        self.answered(at(9, 21))
        done = self.run_it('hook', now=at(9, 21, 22))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        done = self.run_it('status', now=at(9, 21, 22))
        self.assertEqual(self.said(done), 'not held: it is 09:21, inside 09:00-19:00, but someone wrote a prompt or '
                                      'answered a question or permission prompt less than a minute ago\n')

    def test_the_hook_lets_a_question_through_after_an_answer_when_there_is_no_history(self):
        self.answered(at(9, 21))
        done = self.run_it('hook', now=at(9, 21, 22))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        done = self.run_it('status', now=at(9, 25))
        self.assertEqual(self.said(done), 'not held: it is 09:25, inside 09:00-19:00, but someone wrote a prompt or '
                                      'answered a question or permission prompt 4 min ago\n')

    def test_the_hook_lets_a_question_through_after_a_dialog_in_an_sdk_cli_session(self):
        # the answer's line shows a person (its `session_id`); without it, a program's
        main = self.config / 'projects' / '-srv-work' / f'{SESSION}.jsonl'
        main.parent.mkdir(parents=True)
        program = line(at(9, 21), ANSWERED, 'sdk-cli')
        for answer in (program, with_session_id(program)):
            main.write_text(answer + '\n')
            os.utime(main, (at(9, 21), at(9, 21)))
            done = self.run_it('hook', now=at(9, 21, 22))
            if answer == program:
                self.assertIn('Held by ask-hold', self.held_reason(done))
            else:
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))

    def test_the_hook_holds_when_only_a_hook_answered(self):
        self.typed(at(9))
        self.answered(at(9, 21), decision=HELD)
        done = self.run_it('hook', now=at(9, 21, 22))
        self.assertIn('Held by ask-hold', self.held_reason(done))

    def test_the_hook_lets_a_question_through_after_a_no_or_an_esc_but_not_after_a_subagents_answer(self):
        # the probe's shape on 2.1.336: a question dismissed with Esc 22 s before this one, no decision on its line
        self.typed(at(9))
        main = self.config / 'projects' / '-srv-work' / f'{SESSION}.jsonl'
        sub = self.config / 'projects' / '-srv-work' / SESSION / 'subagents' / 'agent-a1b2c3d4e5f60718.jsonl'
        sub.parent.mkdir(parents=True)
        sub.write_text(line(at(9, 21)) + '\n')  # a Yes there: not seen
        os.utime(sub, (at(9, 21), at(9, 21)))
        done = self.run_it('hook', now=at(9, 21, 22))
        self.assertIn('Held by ask-hold', self.held_reason(done))
        main.write_text(line(at(8, 40)) + '\n' + denial(at(9, 21)) + '\n')
        os.utime(main, (at(9, 21), at(9, 21)))
        done = self.run_it('hook', now=at(9, 21, 22))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        done = self.run_it('status', now=at(9, 25))
        self.assertEqual(self.said(done), 'not held: it is 09:25, inside 09:00-19:00, but someone wrote a prompt or '
                                      'answered a question or permission prompt 4 min ago\n')

    def test_the_hook_lets_a_question_through_after_a_prompt_from_the_app_or_a_phone(self):
        # nothing new in the history (its last line at 09:00): a prompt from the Claude app, one from a phone, one sent
        # while the agent was working, each at 09:21; the same prompt from a program holds the question
        self.typed(at(9))
        path = self.config / 'projects' / '-srv-work' / 'main.jsonl'
        path.parent.mkdir(parents=True)
        for sent, by_person in ((prompt(at(9, 21), HUMAN, 'sdk', entrypoint='claude-desktop'), True),
                                (prompt(at(9, 21), HUMAN, 'queued', queueSkipSlashCommands=True), True),
                                (sent_meanwhile(at(9, 21), HUMAN), True),
                                (prompt(at(9, 21), source='sdk', turn='sdk', entrypoint='sdk-cli'), False),
                                # `turnOrigin` human alone: a `!` command's output
                                (prompt(at(9, 21), source=None, text='<bash-stdout>...</bash-stdout>'), False),
                                (prompt(at(9, 21), {'kind': 'plugin', 'name': 'idle-compact'}, 'system', 'system'), False),
                                (sent_meanwhile(at(9, 21), {'kind': 'peer', 'from': 'another-session'}), False)):
            with self.subTest(sent=sent):
                path.write_text(sent + '\n' + prompt(at(9, 22), source='sdk', turn='sdk') + '\n')
                os.utime(path, (at(9, 22), at(9, 22)))
                done = self.run_it('hook', now=at(9, 25))
                if by_person:
                    self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
                    self.assertEqual(self.said(self.run_it('status', now=at(9, 25))),
                                     'not held: it is 09:25, inside 09:00-19:00, but someone wrote a prompt or answered a '
                                     'question or permission prompt 4 min ago\n')
                    done = self.run_it('hook', now=at(9, 41))  # 20 minutes later
                self.assertIn('Held by ask-hold', self.held_reason(done))

    def test_the_hook_holds_when_the_last_answer_is_over_20_minutes_old(self):
        # the answer at 09:01:00 is 20 min 22 s old at 09:21:22; the session went on after it (a hook's line at 09:10)
        self.typed(at(9))
        self.answered(at(9, 1), mtime=at(9, 10), later=[line(at(9, 10), HELD, answers=False)])
        done = self.run_it('hook', now=at(9, 21, 22))
        self.assertIn('Held by ask-hold', self.held_reason(done))
        self.answered(at(9, 2), mtime=at(9, 10), later=[line(at(9, 10), HELD, answers=False)])  # 19 min 22 s old
        done = self.run_it('hook', now=at(9, 21, 22))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))

    def test_the_hook_lets_a_question_through_after_an_answer_on_housekeepds_page_or_by_its_push(self):
        self.typed(at(9))
        for who in ('page', 'push'):
            store = self.store(who, at(9, 17))
            done = self.run_it('hook', now=at(9, 21, 22), store=store)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''), who)
            done = self.run_it('status', now=at(9, 21, 22), store=store)
            self.assertEqual(self.said(done), 'not held: it is 09:21, inside 09:00-19:00, but someone wrote a prompt '
                                          'or answered a question or permission prompt 4 min ago\n', who)
            store.unlink()

    def test_the_hook_holds_when_only_the_hk_command_answered_or_the_store_is_unreadable(self):
        self.typed(at(9))
        store = self.store('hk', at(9, 17))
        garbage = self.config / 'garbage.sqlite'
        garbage.write_bytes(b'not a database\n' * 100)
        for path, readable in ((store, True), (garbage, False), (self.config / 'none.sqlite', False)):
            with self.subTest(path=path.name):
                done = self.run_it('hook', now=at(9, 21, 22), store=path)
                self.assertIn('Held by ask-hold', self.held_reason(done))
                message = json.loads(done.stdout).get('systemMessage')
                reason = self.held_reason(done)
                if readable:
                    self.assertIsNone(message)
                    self.assertIn('and nobody wrote a prompt or answered a question or permission prompt in a '
                                  'transcript it could read in the last 20 min', reason)
                else:  # the person is told, on the same answer: a store set and not read must not pass unseen
                    self.assertTrue(message.startswith(f"ask-hold: the answers store {path} can't be read ("), message)
                    self.assertTrue(message.endswith("), so answers there don't count"), message)
                    # and the agent, in the reason it carries into its final message, which claims no answer only
                    # where answers were read: in the transcripts
                    self.assertIn(f'for 21 min, nobody wrote a prompt or answered a question or permission prompt in a '
                                  f"transcript it could read in the last 20 min, and the answers store {path} can't be read (", reason)
                    self.assertNotIn('prompt in the last', reason)

    def test_an_answer_lets_the_question_through_and_an_unreadable_store_is_still_said(self):
        self.typed(at(9))
        self.answered(at(9, 21))
        garbage = self.config / 'garbage.sqlite'
        garbage.write_bytes(b'not a database\n' * 100)
        done = self.run_it('hook', now=at(9, 21, 22), store=garbage)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        answer = json.loads(done.stdout)
        self.assertNotIn('hookSpecificOutput', answer)  # let through
        self.assertTrue(answer['systemMessage'].startswith(f"ask-hold: the answers store {garbage} can't be read ("))

    def test_the_command_says_an_unreadable_store_at_any_hour_and_the_hook_only_when_it_holds(self):
        # outside the hours, and inside them after a prompt: the command reads the store anyway and says it can't
        garbage = self.config / 'garbage.sqlite'
        garbage.write_bytes(b'not a database\n' * 100)
        store = self.store('page', at(9))
        self.typed(at(11, 10))
        for now, verdict in ((at(22), 'not held: it is 22:00, outside 09:00-19:00\n'),
                             (at(11, 12), 'not held: it is 11:12, inside 09:00-19:00, but a prompt was typed 2 min ago\n')):
            with self.subTest(now=time.ctime(now)):
                done = self.run_it('status', now=now, store=garbage)
                self.assertEqual((done.returncode, self.said(done)), (0, verdict))
                self.assertTrue(done.stderr.startswith(f"ask-hold: the answers store {garbage} can't be read ("),
                                done.stderr)
                done = self.run_it('status', now=now, store=store)  # a store that reads says nothing
                self.assertEqual((done.returncode, self.said(done), done.stderr), (0, verdict, ''))
                done = self.run_it('hook', now=now, store=garbage)  # the hook doesn't hold, so it doesn't read
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))

    def test_the_command_says_when_the_store_cannot_be_read(self):
        self.typed(at(9))
        garbage = self.config / 'garbage.sqlite'
        garbage.write_bytes(b'not a database\n' * 100)
        done = self.run_it('status', now=at(9, 21, 22), store=garbage)
        self.assertTrue(self.said(done).startswith('held: it is 09:21, inside 09:00-19:00'), done.stdout)
        self.assertTrue(done.stderr.startswith(f"ask-hold: the answers store {garbage} can't be read ("), done.stderr)

    def test_the_hook_holds_with_no_history_when_the_store_cannot_be_read(self):
        # history unreadable and nothing answered: the clock decides, and the hook still ends well
        garbage = self.config / 'garbage.sqlite'
        garbage.write_bytes(b'not a database\n' * 100)
        done = self.run_it('hook', now=at(9, 21, 22), store=garbage)
        reason = self.held_reason(done)
        self.assertIn(f"it is 09:21, inside 09:00-19:00, the prompt history can't be read, nobody wrote a prompt or "
                      f"answered a question or permission prompt in a transcript it could read in the last 20 min, and "
                      f"the answers store "
                      f"{garbage} can't be read (", reason)
        self.assertIn('), so the clock decides)', reason)
        self.assertIn("ask-hold: the answers store", json.loads(done.stdout)['systemMessage'])

    def test_a_store_path_with_blanks_around_it_or_a_leading_tilde_is_read(self):
        # read as a person types a path: the blanks around it dropped, a leading ~ expanded (to HOME, here the config
        # folder), for the hook and the bare command alike
        self.typed(at(9))
        store = self.store('page', at(9, 17))
        home = {'HOME': str(self.config)}
        for given in (f'  {store}  ', f'\t{store}\n', f'~/{store.name}', f' ~/{store.name} '):
            with self.subTest(given=given):
                done = self.run_it('hook', now=at(9, 21, 22), store=given, extra=home)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
                done = self.run_it('status', now=at(9, 21, 22), store=given, extra=home)
                self.assertEqual((self.said(done), done.stderr), ('not held: it is 09:21, inside 09:00-19:00, but '
                                                                  'someone wrote a prompt or answered a question or '
                                                                  'permission prompt 4 min ago\n', ''))
        # a relative one names a store that is there, in the folder the hook runs in: said, by both, and not read
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.config)
        done = self.run_it('hook', now=at(9, 21, 22), store=store.name)
        said = f"the answers store {store.name} can't be read (its path must be absolute, or start with ~)"
        self.assertIn(said, self.held_reason(done))
        self.assertEqual(json.loads(done.stdout)['systemMessage'], f"ask-hold: {said}, so answers there don't count")
        self.assertIn(said, self.run_it('status', now=at(12), store=store.name).stderr)
        # a store that isn't there is named as the path it was read as
        done = self.run_it('hook', now=at(9, 21, 22), store=' ~/none.sqlite ', extra=home)
        message = json.loads(done.stdout)['systemMessage']
        self.assertTrue(message.startswith(f"ask-hold: the answers store {self.config / 'none.sqlite'} can't be read ("),
                        message)

    def test_the_hook_looks_for_answers_only_when_the_history_would_hold(self):
        # the store and the transcripts are each read once, and only when the clock and the history alone would hold
        self.typed(at(11, 10))
        path = self.config / 'projects' / 'p' / 'a.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(line(at(11, 5), HELD, answers=False) + '\n')
        os.utime(path, (at(11, 25), at(11, 25)))
        for now, reads in ((at(11, 12), 0), (at(22), 0), (at(11, 31), 1)):
            env = {'CLAUDE_CONFIG_DIR': str(self.config), 'ASK_HOLD_NOW': str(now)}
            with unittest.mock.patch.dict(os.environ, env):
                with unittest.mock.patch.object(ask_hold, 'last_seen', wraps=ask_hold.last_seen) as last_seen, \
                        unittest.mock.patch.object(ask_hold, 'housekeepd_answer', return_value=None) as store, \
                        unittest.mock.patch.object(ask_hold, 'seen_in', wraps=ask_hold.seen_in) as transcript:
                    ask_hold.decide('09-19', None)
            self.assertEqual((last_seen.call_count, store.call_count, transcript.call_count), (reads,) * 3,
                             time.ctime(now))


# What `claude plugin configure ask-hold@skills-dir --json` printed on 2.1.336 (a throwaway config, the hours saved): its
# schema is the manifest's options, and a test puts in the inputs it needs.
CONFIGURE = {'pluginId': 'ask-hold@skills-dir', 'displayName': 'ask-hold',
             'schema': json.loads((PLUGIN / '.claude-plugin' / 'plugin.json').read_text())['userConfig'],
             'inputs': {'hours': '09-19', 'answers_db': ''}, 'choices': {}, 'configured': ['hours'],
             'unconfigured': ['answers_db']}


class Options(CommandBase):
    """The plugin's two options: `hours` (no default: nothing is held until it is set) and `answers_db` (read only
    when set). The hook gets them in its environment, as Claude Code gives them; the bare command only from Claude
    Code (a stub `claude` here), never from its environment: the Bash tool's environment has none of them."""

    def run_with(self, *args, now, hours=None, store=None, path=None, extra=None):
        return self.run_it(*args, now=now, hours=hours, store=store, path=path, extra=extra)

    def test_with_no_hours_set_nothing_is_held(self):
        self.typed(at(9, 30))
        done = self.run_with('hook', now=at(11, 12))
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        done = self.run_with('status', now=at(11, 12))
        self.assertEqual((done.returncode, self.said(done)), (0, 'not held: no hours are set (the `hours` option), so '
                                                             'nothing is held\n'))
        for hours in ('', '   '):
            done = self.run_with('hook', now=at(11, 12), hours=hours)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''), repr(hours))

    def test_a_store_of_blanks_is_unset(self):
        # as for the hours: blanks are no path, so nothing is opened and nothing is said
        self.typed(at(9))
        for store in (' ', '\t  '):
            with self.subTest(store=repr(store)), \
                    unittest.mock.patch.object(ask_hold.sqlite3, 'connect', side_effect=AssertionError('opened')), \
                    unittest.mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(self.config),
                                                          'ASK_HOLD_NOW': str(at(11, 12))}):
                self.assertEqual(ask_hold.decide('09-19', store)[3], None)  # held, and no problem with a store
                self.assertEqual(ask_hold.decide('09-19', store, status=True)[3], None)
                self.assertEqual(ask_hold.decide('09-19', store, status=True)[0], True)
            done = self.run_with('hook', now=at(11, 12), hours='09-19', store=store)
            self.assertNotIn('systemMessage', json.loads(done.stdout))
            done = self.run_with('status', now=at(11, 12), hours='09-19', store=store)
            self.assertEqual(done.stderr, '')

    def test_the_hours_option_sets_the_window(self):
        self.typed(at(9, 0))
        done = self.run_with('hook', now=at(11, 12), hours='10-12')
        self.assertIn('inside 10:00-12:00', json.loads(done.stdout)['hookSpecificOutput']['permissionDecisionReason'])
        self.assertIn('Questions are held from 10:00-12:00 until',
                      json.loads(done.stdout)['hookSpecificOutput']['permissionDecisionReason'])
        for now, said in ((at(9, 59), 'outside 10:00-12:00'), (at(12), 'outside 10:00-12:00')):
            done = self.run_with('status', now=now, hours='10-12')
            self.assertEqual(self.said(done), f'not held: it is {time.strftime("%H:%M", time.localtime(now))}, {said}\n')

    def test_hours_across_midnight(self):
        window = ask_hold.window_of('23-07')
        self.assertEqual(window, (23, 7))
        for hour, held in ((22, False), (23, True), (0, True), (3, True), (6, True), (7, False), (12, False)):
            self.assertEqual(ask_hold.verdict(window, at(hour, 30), None)[0], held, hour)
        self.assertTrue(ask_hold.verdict(ask_hold.window_of('0-24'), at(20), None)[0])  # all day

    def test_the_forms_the_hours_are_read_in(self):
        for text, window in (('00-07', (0, 7)), ('0-7', (0, 7)), (' 00:00 - 07:00 ', (0, 7)), ('0 to 7', (0, 7)),
                             ('0 TO 7', (0, 7)), ('22-24', (22, 24)), ('0-24', (0, 24)), ('23-0', (23, 0)),
                             # an en or em dash or a minus sign, as a phone or a word processor types the dash
                             ('22\u201306', (22, 6)), ('22\u201406', (22, 6)), ('22 \u2212 06', (22, 6)),
                             # each hour followed by its minutes, 00, with or without the colon
                             ('2200-0600', (22, 6)), ('0000-0700', (0, 7)), ('100-700', (1, 7)), ('2200\u20130600', (22, 6)),
                             ('22:00-0600', (22, 6))):
            self.assertEqual(ask_hold.window_of(text), window, text)
        self.assertIsNone(ask_hold.window_of(None))
        self.assertIsNone(ask_hold.window_of(' '))

    def test_hours_that_do_not_read_hold_nothing_and_say_why(self):
        self.typed(at(9, 30))
        for text in ('x', '1', '1-1', '0-0', '07-07', '24-3', '3-25', '1-7-2', '00:30-07', '0-7pm', '-1-7', '１-7',
                     '2230-0600', '22_06', '22.06', '2200-06001'):
            with self.subTest(text=text):
                self.assertRaises(ValueError, ask_hold.window_of, text)
                why = (f"the hours option {text.strip()!r} doesn't read as HH-HH with two different hours (for example "
                       "00-07), so nothing is held")
                done = self.run_with('hook', now=at(11, 12), hours=text)
                # the person is told by a system message: on stderr, with exit 0, Claude Code shows it nowhere
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertEqual(json.loads(done.stdout), {'systemMessage': f'ask-hold: {why}'})
                done = self.run_with('status', now=at(11, 12), hours=text)
                self.assertEqual((self.said(done), done.stderr), (f'not held: {why}\n', ''))  # said once

    def test_without_the_store_option_no_store_is_opened(self):
        with unittest.mock.patch.object(ask_hold.sqlite3, 'connect', side_effect=AssertionError('a store was opened')):
            self.assertIsNone(ask_hold.housekeepd_answer(0, None))
            self.assertIsNone(ask_hold.housekeepd_answer(0, ''))
            self.assertEqual(ask_hold.last_seen(at(11), None), (None, None))

    def test_no_store_is_named_unless_the_store_option_is(self):
        # The store comes only from the option, and only where it is read: a default path, a variable the tool does not
        # read (ASK_HOLD_ANSWERS_DB), or an option of another name (`store_db`, in the hook's environment and among the
        # saved settings), each set here, would name a store, which the function-level test above can't see.
        self.typed(at(9))
        other = str(self.config / 'housekeepd.sqlite')
        saved = self.stub_claude(dict(CONFIGURE, inputs={'hours': '09-19', 'answers_db': '', 'store_db': other}))
        env = {'CLAUDE_CONFIG_DIR': str(self.config), 'ASK_HOLD_NOW': str(at(11, 12)), HOURS: '09-19',
               'ASK_HOLD_ANSWERS_DB': other, 'CLAUDE_PLUGIN_OPTION_STORE_DB': other, 'PATH': saved}
        with unittest.mock.patch.object(ask_hold.sqlite3, 'connect', side_effect=AssertionError('a store was opened')), \
                unittest.mock.patch.dict(os.environ, env), \
                unittest.mock.patch('sys.stdout', new_callable=io.StringIO) as out:
            os.environ.pop(STORE, None)
            with unittest.mock.patch.object(sys, 'argv', ['ask-hold', 'hook']):
                self.assertEqual(ask_hold.main(), 0)
            self.assertEqual(ask_hold.saved_options(), ('09-19', None))
            with unittest.mock.patch.object(sys, 'argv', ['ask-hold', 'status']):
                self.assertEqual(ask_hold.main(), 0)
        self.assertIn('Held by ask-hold', out.getvalue())
        self.assertIn('held: it is 11:12, inside 09:00-19:00, no prompt', out.getvalue())

    def test_the_store_option_names_the_store_for_the_hook_and_the_command(self):
        # the option alone lets an answer on housekeepd's page through: without it the same time holds
        self.typed(at(9))
        store = self.config / 'housekeepd.sqlite'
        db = sqlite3.connect(store)
        db.execute(SCHEMA)
        db.execute("INSERT INTO agent_prompts (kind, state, who, answered) VALUES ('question', 'allowed', 'page', ?)",
                   (at(9, 17),))
        db.commit()
        db.close()
        done = self.run_with('hook', now=at(9, 21, 22), hours='09-19')
        self.assertIn('Held by ask-hold', json.loads(done.stdout)['hookSpecificOutput']['permissionDecisionReason'])
        done = self.run_with('hook', now=at(9, 21, 22), hours='09-19', store=store)
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        done = self.run_with('status', now=at(9, 21, 22), hours='09-19')
        self.assertTrue(self.said(done).startswith('held: '), done.stdout)
        done = self.run_with('status', now=at(9, 21, 22), hours='09-19', store=store)
        self.assertEqual(self.said(done), 'not held: it is 09:21, inside 09:00-19:00, but someone wrote a prompt or '
                                          'answered a question or permission prompt 4 min ago\n')

    def test_the_bare_command_takes_its_options_from_claude_code_never_its_environment(self):
        # The saved options decide, whatever the command's environment holds: the Bash tool gives no plugin options, so
        # a variable there with an option's name is not the plugin's option.
        self.typed(at(9, 30))
        held = 'held: it is 11:12, inside 09:00-19:00, no prompt'
        done = self.run_with('status', now=at(11, 12), hours='09-19')
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertTrue(self.said(done).startswith(held), done.stdout)
        for extra in ({HOURS: '13-14'}, {HOURS: ''}, {STORE: str(self.config / 'none.sqlite')}):
            with self.subTest(extra=extra):
                done = self.run_with('status', now=at(11, 12), hours='09-19', extra=extra)
                self.assertTrue(self.said(done).startswith(held), done.stdout)
                self.assertEqual(done.stderr, '')  # the store named there was never opened
        done = self.run_with('status', now=at(11, 12), hours=None, extra={HOURS: '09-19'})
        self.assertEqual(self.said(done), 'not held: no hours are set (the `hours` option), so nothing is held\n')

    def test_a_bare_command_that_cannot_ask_claude_code_says_so_and_exits_1(self):
        self.typed(at(9, 30))
        missing = 'stub: there is no plugin "ask-hold@skills-dir" here.\n'
        others = json.dumps([{'id': 'cc-plugin-verbs@builtin', 'enabled': True}])
        twice = json.dumps([{'id': 'ask-hold@skills-dir', 'enabled': True}, {'id': 'ask-hold@skills-dir', 'enabled': False}])
        for name, path, said in (
                ('no claude on PATH', os.environ['PATH'], 'did not run'),
                ('the plugin is not installed', self.stub_claude(code=1, said=missing), 'stub: there is no plugin'),
                ('an answer it cannot read', self.stub_claude({'inputs': 'x'}), 'gave an answer this cannot read'),
                ('JSON that is not an object', self.stub_claude('{'), 'gave an answer this cannot read'),
                ('not JSON', self.stub_claude(raw='{'), 'gave an answer this cannot read'),
                # what `claude plugin configure` prints without --json, as a later version might
                ('its words, not JSON', self.stub_claude(raw='stub: the options, in words.\n'),
                 'gave an answer this cannot read'),
                ('nothing', self.stub_claude(raw=''), 'gave an answer this cannot read'),
                ('a list that is not JSON', self.stub_claude(CONFIGURE, listed='['),
                 '`claude plugin list` gave an answer this cannot read'),
                ('a list that is no list', self.stub_claude(CONFIGURE, listed=json.dumps({'id': 'ask-hold@skills-dir'})),
                 '`claude plugin list` gave an answer this cannot read'),
                ('a list without the plugin', self.stub_claude(CONFIGURE, listed=others),
                 '`claude plugin list` does not list ask-hold@skills-dir'),
                ('a list with it twice', self.stub_claude(CONFIGURE, listed=twice),
                 '`claude plugin list` lists ask-hold@skills-dir 2 times'),
                ('a list whose on or off is no boolean', self.stub_claude(
                    CONFIGURE, listed=json.dumps([{'id': 'ask-hold@skills-dir', 'enabled': 'false'}])),
                 '`claude plugin list` gives no on-or-off state for ask-hold@skills-dir'),
                ('a list with no on or off', self.stub_claude(
                    CONFIGURE, listed=json.dumps([{'id': 'ask-hold@skills-dir', 'errors': []}])),
                 '`claude plugin list` gives no on-or-off state for ask-hold@skills-dir')):
            with self.subTest(name):
                done = self.run_with('status', now=at(11, 12), path=path)
                self.assertEqual((done.returncode, done.stdout), (1, ''))
                self.assertIn("ask-hold: could not read the plugin's settings from Claude Code: ", done.stderr)
                self.assertIn(said, done.stderr)
                self.assertNotIn('Traceback', done.stderr)

    def test_a_plugin_turned_off_is_said(self):
        # turned off in /plugin or by `claude plugin disable`: no hook runs in a new session, whatever the options say
        self.typed(at(9, 30))
        path = self.stub_claude(dict(CONFIGURE, inputs={'hours': '09-19', 'answers_db': ''}), enabled=False)
        done = self.run_with('status', now=at(11, 12), path=path)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(self.said(done), 'not held: ask-hold is turned off (`claude plugin enable ask-hold@skills-dir` '
                                          'turns it on), so nothing is held\n')
        path = self.stub_claude(dict(CONFIGURE, inputs={'hours': '09-19', 'answers_db': ''}), enabled=True)
        self.assertTrue(self.said(self.run_with('status', now=at(11, 12), path=path)).startswith('held: '))

    LOAD_NOTE = ("(as Claude Code reads the plugin's folder now: a session started before it changed may still run the "
                 'hook it loaded, until /reload-plugins in it, or a restart; a restart not probed)')

    def test_a_plugin_listed_with_errors_did_not_load_its_hook_whatever_its_on_or_off(self):
        # as 2.1.336 lists them (probed: a manifest that doesn't parse is listed off, a hooks.json that doesn't parse
        # on, each with its errors): the first error is said, on one line, and neither reads as turned off or on; an
        # error with no text is said as such, not taken for no error
        self.typed(at(9, 30))
        hooks_error = 'stub: the hooks file does not parse at \u2019]\u2019'  # with quotes as the probe's error had
        for name, entry, first in (
                ('a manifest that does not parse',
                 {'id': 'ask-hold@skills-dir', 'version': 'unknown', 'scope': 'user', 'enabled': False,
                  'installPath': '', 'errors': ['stub: the manifest does not parse (in '
                                                '/home/someone/.claude/skills/ask-hold/.claude-plugin/plugin.json)'],
                  'errorDetails': [{'type': 'manifest-parse-error'}]},
                 'stub: the manifest does not parse (in '
                 '/home/someone/.claude/skills/ask-hold/.claude-plugin/plugin.json)'),
                ('a hooks.json that does not parse',
                 {'id': 'ask-hold@skills-dir', 'version': 'unknown', 'scope': 'user', 'enabled': True,
                  'installPath': '/home/someone/.claude/skills/ask-hold', 'errors': [hooks_error, 'a second error'],
                  'errorDetails': [{'type': 'hook-load-failed'}], 'hasUserConfig': True},
                 hooks_error),
                ('an error over two lines, with no on or off',
                 {'id': 'ask-hold@skills-dir', 'errors': ['first\n  second']}, 'first second'),
                ('an error with no text, listed off',
                 {'id': 'ask-hold@skills-dir', 'enabled': False, 'errors': ['']}, 'an error with no text'),
                ('an error of blanks, listed on',
                 {'id': 'ask-hold@skills-dir', 'enabled': True, 'errors': [' \n']}, 'an error with no text')):
            with self.subTest(name):
                path = self.stub_claude(CONFIGURE, listed=json.dumps([entry]))
                done = self.run_with('status', now=at(11, 12), path=path)
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertEqual(done.stdout, f"not held: ask-hold's hook did not load ({first}), so nothing is held\n"
                                              f'{self.LOAD_NOTE}\n')
        self.assertEqual(ask_hold.LOAD_NOTE, self.LOAD_NOTE)

    def test_the_folder_holds_no_component_but_its_hook(self):
        # The premise of the rule above, that any error Claude Code lists for ask-hold means its hook did not load: the
        # errors that leave a plugin's hooks loaded come from other components (a monitor that fails to load, a component
        # folder declared but missing or unreadable, a default folder that can't be checked; not documented: check it
        # after an update); of the policy and autoupdate errors, which are of no component, it is not known (README.md,
        # "The command"). So the manifest declares no component (only metadata keys and its options, as the plugins
        # reference lists them) and the folder holds no component's default file or folder (only these entries). An edit
        # that adds one fails here: then see in a run whether an error of that component leaves the hook loaded, and
        # narrow the rule if it does.
        manifest = json.loads((PLUGIN / '.claude-plugin' / 'plugin.json').read_text())
        self.assertLessEqual(set(manifest), {'$schema', 'name', 'displayName', 'version', 'description', 'author',
                                             'homepage', 'repository', 'license', 'keywords', 'icon', 'userConfig'},
                             sorted(manifest))
        self.assertEqual(sorted(entry.name for entry in PLUGIN.iterdir()),
                         ['.claude-plugin', 'README.md', 'bin', 'hooks', 'tests'])
        self.assertEqual(sorted(entry.name for entry in (PLUGIN / 'hooks').iterdir()), ['hooks.json'])

    def test_a_claude_that_hangs_is_cut_off(self):
        # the wait is CLAUDE_TIMEOUT_S for each of the two calls (here 0.5 s, against a claude that would sleep 60 s);
        # 5 s: ten times the patched wait, room for a start on a loaded machine, and half the real 10 s, so a literal
        # wait of 5 s or more (the real 10 s among them) fails here; a shorter one passes and still cuts a hang off
        folder = self.config / 'hang-bin'
        folder.mkdir()
        (folder / 'claude').write_text('#!/bin/sh\nexec sleep 60\n')
        (folder / 'claude').chmod(0o755)
        for name, call in (('configure', ask_hold.saved_options), ('list', ask_hold.listed)):
            with self.subTest(name):
                started = time.monotonic()
                with unittest.mock.patch.dict(os.environ,
                                              {'PATH': os.pathsep.join([str(folder), os.environ['PATH']])}), \
                        unittest.mock.patch.object(ask_hold, 'CLAUDE_TIMEOUT_S', 0.5), \
                        self.assertRaises(OSError) as raised:
                    call()
                self.assertLess(time.monotonic() - started, 5)
                self.assertIn(f'`claude plugin {name}` did not run: ', str(raised.exception))
                self.assertIn('timed out', str(raised.exception))

    def test_the_hook_never_asks_claude_code(self):
        # the hook reads only its environment: a claude on PATH that would answer is never run, when it lets a question
        # through and when it holds one
        self.typed(at(9, 30))
        path = self.stub_claude(CONFIGURE)
        stub = self.config / f'stub-bin-{self.stubs}' / 'claude'
        stub.write_text('#!/bin/sh\necho ran >> "$0.log"\nexit 1\n')
        done = self.run_with('hook', now=at(11, 12), path=path, extra={'PATH': path})
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
        done = self.run_with('hook', now=at(11, 12), hours='09-19', path=path, extra={'PATH': path})
        self.assertEqual(json.loads(done.stdout)['hookSpecificOutput']['permissionDecision'], 'deny')
        self.assertFalse(stub.with_name('claude.log').exists())


class PluginWiring(unittest.TestCase):
    """hooks/hooks.json and the manifest's options."""

    def test_the_hook_entry(self):
        hooks = json.loads((PLUGIN / 'hooks' / 'hooks.json').read_text())['hooks']
        self.assertEqual(list(hooks), ['PreToolUse'])
        [entry] = hooks['PreToolUse']
        self.assertEqual(entry['matcher'], 'AskUserQuestion')
        self.assertEqual(entry['hooks'], [{'type': 'command', 'command': '"${CLAUDE_PLUGIN_ROOT}"/bin/ask-hold hook',
                                           'timeout': 10}])

    def test_the_options_have_no_default(self):
        options = json.loads((PLUGIN / '.claude-plugin' / 'plugin.json').read_text())['userConfig']
        self.assertEqual(sorted(options), ['answers_db', 'hours'])
        for key, option in options.items():
            self.assertEqual(option['type'], 'string', key)
            self.assertNotIn('default', option, key)
            self.assertNotIn('required', option, key)
            self.assertEqual(f'CLAUDE_PLUGIN_OPTION_{key.upper()}', {'hours': HOURS, 'answers_db': STORE}[key])

    def test_the_hook_line_runs_the_plugins_script(self):
        with tempfile.TemporaryDirectory() as config:
            env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN), CLAUDE_CONFIG_DIR=config, ASK_HOLD_NOW=str(at(11, 12)))
            command = json.loads((PLUGIN / 'hooks' / 'hooks.json').read_text())['hooks']['PreToolUse'][0]['hooks'][0]
            done = subprocess.run(['sh', '-c', command['command']], input='{}', env=env, capture_output=True, text=True,
                                  timeout=30)
        self.assertEqual(json.loads(done.stdout)['hookSpecificOutput']['permissionDecision'], 'deny')

    def test_the_folder_it_runs_in_can_not_stand_in_for_pythons_library(self):
        # `export PYTHONPATH=$PYTHONPATH:/x` leaves an empty first part, which is the current folder: a repository's own
        # json.py would run in the hook
        with tempfile.TemporaryDirectory() as folder:
            ran = Path(folder) / 'ran'
            (Path(folder) / 'json.py').write_text(f'open({str(ran)!r}, "w")\n')
            done = subprocess.run([str(SCRIPT), 'hook'], input='{}', cwd=folder, env=dict(os.environ, PYTHONPATH=':/x'),
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, done.stderr, ran.exists()), (0, '', False))


if __name__ == '__main__':
    unittest.main()

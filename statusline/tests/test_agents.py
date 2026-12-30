"""Tests for statusline/bin/agents: which subagents of a session count as running and how --brief sums them for the
status line, the table of one session (by its id's prefix, or the session it runs in), the sessions of the last hours
(-a), its help, and the errors of its command line.

The sessions are built in a temporary config folder from the structure Claude Code 2.1.339 writes:
`projects/<project>/<session>.jsonl`, and beside it `<session>/subagents/agent-<id>.jsonl` with its
`agent-<id>.meta.json` (`agentType`, `model`, `effort`, `description`, `finished`); transcript lines carry `type`,
`message.model`, `message.stop_reason`, `perTurnEffort`, `timestamp`, and the session's `custom-title` and `ai-title`
lines their titles; Claude Code's own error replies carry model `<synthetic>` and stop_reason `stop_sequence`. Every id
is made up and holds a `g`, which no id Claude Code writes (hex digits) can hold. Ages are set with os.utime. The order
of --brief's items follows the order `find` lists the files in, so the tests compare the items, not their order.

They need bash 5, jq and GNU find: without one the module is skipped, and a skip is not a pass (the self-test fails on
it).
Nothing here writes outside its temporary folders."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

AGENTS = Path(__file__).resolve().parents[1] / 'bin' / 'agents'


def missing_programs():
    """The programs agents needs that are not here (bash 5, jq, GNU find)."""
    out = [] if shutil.which('jq') else ['jq']
    try:
        major = subprocess.run(['bash', '-c', 'echo "${BASH_VERSINFO[0]}"'], capture_output=True, text=True,
                               timeout=30).stdout.strip()
    except OSError:
        major = ''
    if not major.isdigit() or int(major) < 5:
        out.append('bash 5')
    try:
        find = subprocess.run(['find', '--version'], capture_output=True, text=True, timeout=30).stdout
    except OSError:
        find = ''
    if 'GNU findutils' not in find:
        out.append('GNU find')
    return out


if missing_programs():
    raise unittest.SkipTest(f'not here: {", ".join(missing_programs())} (agents needs them); a skip is not a pass')

SESSION = '5e551011-0000-4000-8000-0000000gka01'
OTHER = '5e551011-0000-4000-8000-0000000gkb02'     # sorts after SESSION
PROJECT = '-made-up-project'
H = 3600
# agents --help: the comment lines among lines 2 to 13 of the script, as `sed -n '2,15s/^# \{0,1\}//p'` prints them
# (lines 14 and 15 are code)
HELP = '''agents: which model and effort Claude Code subagents asked for, and what they actually ran with.

  agents                 subagents of this session (inside Claude Code), else of the latest active one
  agents <id-prefix>     subagents of the session whose id starts with <id-prefix>
  agents -a [HOURS]      subagents active in the last HOURS (default 24), grouped by session
  agents --brief <session.jsonl>
                         one line of running subagents ("sonnet/high ×2 · opus/xhigh"), for the status line

Requested model/effort come from subagents/agent-*.meta.json; "default" means the Agent call didn't
pass one. What ran comes from the transcript: message.model and perTurnEffort of the newest reply.
An agent is done when meta.json says finished. Otherwise it counts as running if its transcript changed
in the last RUNNING_MIN minutes, and as "stale" if not (its session was closed or killed, usually).
'''
HALF_LINE = '{"type":"assistant","message":{"model":"claude-haiku'     # a line cut short mid-write


def line(**fields):
    """One transcript line as Claude Code writes it: compact JSON (agents finds lines by `"type":"assistant"`)."""
    return json.dumps(fields, separators=(',', ':'), ensure_ascii=False)


def reply(model, effort=None, stop='tool_use'):
    fields = {'type': 'assistant', 'message': {'model': model, 'stop_reason': stop, 'content': []},
              'timestamp': '2026-12-08T09:00:00.000Z'}
    if effort is not None:
        fields['perTurnEffort'] = effort
    return line(**fields)


def api_error():
    """The reply Claude Code writes itself when a request fails (an API error, a plan limit reached), in the shape real
    transcripts hold it: model <synthetic>, stop_reason stop_sequence, and the turn's perTurnEffort (most carry one; some
    have null there, or no such field)."""
    return line(type='assistant', message={'model': '<synthetic>', 'stop_reason': 'stop_sequence', 'stop_sequence': '',
                                           'content': [{'type': 'text', 'text': 'API Error: made up'}]},
                isApiErrorMessage=True, perTurnEffort='medium', timestamp='2026-12-08T09:00:00.000Z')


def asked():
    return line(type='user', message={'role': 'user', 'content': 'x'}, timestamp='2026-12-08T09:00:00.000Z')


def attachment():
    """A line that is not a message (Claude Code writes such lines after a reply too)."""
    return line(type='attachment', attachment={'type': 'prompt_snapshot'}, timestamp='2026-12-08T09:00:00.000Z')


class Agents(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.config = self.d / 'config'
        self.home = self.d / 'home'
        self.home.mkdir()
        self.project = self.config / 'projects' / PROJECT
        self.project.mkdir(parents=True)

    def session(self, sid=SESSION, title=None, ai_title=None, cwd='/made-up/folder', age=None):
        """A session transcript (`title` one custom title or a list of them, oldest first); returns its path. With
        `age`, its mtime is that many seconds ago."""
        lines = [line(type='user', cwd=cwd, sessionId=sid, message={'role': 'user', 'content': 'x'})]
        if ai_title:
            lines.append(line(type='ai-title', aiTitle=ai_title, sessionId=sid))
        for each in ([title] if isinstance(title, str) else title or []):
            lines.append(line(type='custom-title', customTitle=each, sessionId=sid))
        path = self.project / f'{sid}.jsonl'
        path.write_text('\n'.join(lines) + '\n')
        if age is not None:
            when = time.time() - age
            os.utime(path, (when, when))
        return path

    def subagent(self, aid, lines, sid=SESSION, age=60, tail='', **meta):
        """A subagent of the session: its transcript (the given lines, then `tail` as it is), its meta file (the given
        fields), and the transcript's mtime `age` seconds ago."""
        folder = self.project / sid / 'subagents'
        folder.mkdir(parents=True, exist_ok=True)
        transcript = folder / f'agent-{aid}.jsonl'
        transcript.write_text(''.join(x + '\n' for x in lines) + tail)
        (folder / f'agent-{aid}.meta.json').write_text(json.dumps(meta))
        when = time.time() - age
        os.utime(transcript, (when, when))
        return transcript

    def run_agents(self, *args, config=True, env=None):
        full = {'PATH': os.environ['PATH'], 'HOME': str(self.home), 'TZ': 'UTC', 'LC_ALL': 'C.UTF-8'}
        if config:
            full['CLAUDE_CONFIG_DIR'] = str(self.config)
        full.update(env or {})
        return subprocess.run([str(AGENTS), *args], capture_output=True, text=True, env=full, timeout=60)

    def brief(self, sid=SESSION):
        done = self.run_agents('--brief', str(self.project / f'{sid}.jsonl'))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        return done.stdout

    def items(self, sid=SESSION):
        out = self.brief(sid)
        self.assertTrue(out.endswith('\n') and out.count('\n') == 1, repr(out))
        return sorted(out[:-1].split(' · '))

    # -- --brief, the status line's part

    def test_brief_counts_running_agents_by_family_and_effort(self):
        self.session()
        self.subagent('gka1', [asked(), reply('claude-sonnet-5-5', 'high')], model='sonnet', effort='high')
        self.subagent('gka2', [asked(), reply('claude-sonnet-5-5', 'high')], model='sonnet', effort='high')
        self.subagent('gka3', [asked(), reply('claude-opus-5-5', 'xhigh')], model='opus', effort='xhigh')
        self.assertEqual(self.items(), ['opus/xhigh', 'sonnet/high ×2'])

    def test_brief_takes_what_ran_over_what_was_asked(self):
        # asked for haiku/low, ran opus at max: the newest real reply decides
        self.session()
        self.subagent('gka1', [asked(), reply('claude-haiku-5-5', 'low'), asked(), reply('claude-opus-5-5', 'max')],
                      model='haiku', effort='low')
        self.assertEqual(self.items(), ['opus/max'])

    def test_brief_takes_what_was_asked_before_any_reply(self):
        self.session()
        self.subagent('gka1', [asked()], model='sonnet', effort='low')
        self.subagent('gka2', [asked()], model='claude-opus-5-5')   # a full model name, no effort asked
        self.assertEqual(self.items(), ['opus/?', 'sonnet/low'])

    def test_brief_shows_a_question_mark_for_what_it_cannot_tell(self):
        self.session()
        self.subagent('gka1', [asked()])                                       # nothing asked, nothing ran
        self.subagent('gka2', [asked(), reply('claude-sonnet-5-5')], model='sonnet', effort='high')  # no effort ran
        self.assertEqual(self.items(), ['?/?', 'sonnet/?'])

    def test_brief_skips_finished_and_stale_agents(self):
        self.session()
        self.subagent('gka1', [asked(), reply('claude-opus-5-5', 'xhigh')], model='opus', effort='xhigh')
        self.subagent('gka2', [asked(), reply('claude-sonnet-5-5', 'high')], model='sonnet', effort='high',
                      finished=True)                                           # its meta says finished
        self.subagent('gka3', [asked(), reply('claude-sonnet-5-5', 'high'), api_error()], model='sonnet', effort='high',
                      finished=True)                                           # a plan limit ended it, say
        self.subagent('gka4', [asked(), reply('claude-haiku-5-5', 'max')], model='haiku', effort='max',
                      age=16 * 60)                                             # silent past 15 minutes: stale
        self.assertEqual(self.items(), ['opus/xhigh'])

    def test_brief_leaves_a_finished_agents_transcript_unread(self):
        # a session can hold dozens of finished subagents, and a status line that is slow is cancelled by its next run
        self.session()
        self.subagent('gka1', [asked(), reply('claude-opus-5-5', 'xhigh')])
        done = self.subagent('gka2', [asked(), reply('claude-sonnet-5-5', 'high')])
        done.with_name('agent-gka2.meta.json').write_text('{"agentType":"Explore","finished":true}')  # compact, as Claude Code writes it
        stubs, seen = self.d / 'stubs', self.d / 'tail.args'
        stubs.mkdir()
        (stubs / 'tail').write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{seen}"\nexec {shutil.which("tail")} "$@"\n')
        (stubs / 'tail').chmod(0o755)
        ran = self.run_agents('--brief', str(self.project / f'{SESSION}.jsonl'), env={'PATH': f'{stubs}:{os.environ["PATH"]}'})
        self.assertEqual((ran.stdout, ran.stderr), ('opus/xhigh\n', ''))
        self.assertIn('agent-gka1.jsonl', seen.read_text())
        self.assertNotIn('agent-gka2.jsonl', seen.read_text())

    def test_brief_takes_the_newest_real_reply_past_claude_codes_error_reply(self):
        # an error reply, then the agent asked again: what it ran on is its newest real reply, not the <synthetic> one
        self.session()
        self.subagent('gka1', [asked(), reply('claude-opus-5-5', 'xhigh'), api_error(), asked()], model='haiku',
                      effort='low')
        self.assertEqual(self.items(), ['opus/xhigh'])

    def test_brief_reads_past_a_half_written_last_line(self):
        # the meta asks for something else, so a reply lost to the half line would show as sonnet/high
        self.session()
        self.subagent('gka1', [asked(), reply('claude-opus-5-5', 'xhigh')], tail=HALF_LINE, model='sonnet',
                      effort='high')
        self.assertEqual(self.items(), ['opus/xhigh'])

    def test_the_newest_reply_is_found_behind_many_other_lines(self):
        self.session()
        self.subagent('gka1', [asked(), reply('claude-opus-5-5', 'xhigh'), *[attachment()] * 60, *[asked()] * 30], model='haiku',
                      effort='low')
        self.assertEqual(self.items(), ['opus/xhigh'])

    def test_brief_counts_an_agent_up_to_15_minutes_silent(self):
        self.session()
        self.subagent('gka1', [asked(), reply('claude-opus-5-5', 'xhigh')], model='opus', effort='xhigh',
                      age=14 * 60 + 30)                                        # 14 min 30 s: running
        self.subagent('gka2', [asked(), reply('claude-sonnet-5-5', 'high')], model='sonnet', effort='high',
                      age=15 * 60 + 30)                                        # 15 min 30 s: stale
        self.assertEqual(self.items(), ['opus/xhigh'])

    def test_brief_prints_nothing_without_running_agents_or_a_subagents_folder(self):
        self.session()
        self.assertEqual(self.brief(), '')                                    # no subagents folder
        self.subagent('gka1', [asked(), reply('claude-opus-5-5', 'xhigh')], finished=True)
        self.assertEqual(self.brief(), '')
        self.assertEqual(self.brief(OTHER), '')                               # no such session

    def test_an_agent_whose_files_are_torn_or_odd_is_shown_all_the_same(self):
        self.session()
        folder = self.subagent('gka1', [asked(), '5', '[1]', '"x"', reply('claude-opus-5-5', 'xhigh'), 'null']).parent
        for text in ('', '{"finished": tr', '[true]', None):
            with self.subTest(text=text):
                meta = folder / 'agent-gka1.meta.json'
                meta.unlink(missing_ok=True)
                if text is not None:
                    meta.write_text(text)
                self.assertEqual(self.items(), ['opus/xhigh'])
                _, [row] = self.table(self.run_agents(SESSION).stdout)
                self.assertEqual([row.split()[0], *row.split()[2:]], ['running', '?', 'default/default', 'opus-5-5/xhigh'])

    def test_brief_needs_a_path(self):
        done = self.run_agents('--brief')
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stderr, 'agents: --brief needs a session transcript path\n')

    # -- one session's table

    def table(self, out):
        """The header line and the rows of one session's table, in their order."""
        lines = out.splitlines()
        self.assertTrue(lines[1].startswith('STATUS'), out)
        return lines[0], lines[2:]

    def table_rows(self, out):
        header, rows = self.table(out)
        return {row.split()[0]: row for row in rows}, header

    def test_a_session_by_its_ids_prefix(self):
        self.session(title='my title', ai_title='an ai title')
        self.session(OTHER)
        self.subagent('gka1', [asked(), reply('claude-sonnet-5-5', 'high')], agentType='general-purpose',
                      model='sonnet', effort='high', description='a made-up task')
        self.subagent('gka2', [asked(), reply('claude-opus-5-5', 'xhigh', stop='end_turn')], agentType='Explore',
                      model='opus', description='another', finished=True)
        self.subagent('gka3', [asked()], agentType='Plan', age=3 * H, description='old')
        self.subagent('gkb1', [asked()], sid=OTHER, description='not this one')
        done = self.run_agents(SESSION[:34])                                   # ...0000000gka
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        rows, header = self.table_rows(done.stdout)
        self.assertEqual(header, f'{SESSION}  my title  (/made-up/folder)')     # the custom title wins
        self.assertEqual(sorted(rows), ['done', 'running', 'stale'])
        self.assertEqual(rows['running'].split()[2:6], ['general-purpose', 'sonnet/high', 'sonnet-5-5/high', 'a'])
        self.assertEqual(rows['done'].split()[2:5], ['Explore', 'opus/default', 'opus-5-5/xhigh'])
        self.assertEqual(rows['stale'].split()[1:5], ['3h', 'Plan', 'default/default', '/-'])
        self.assertTrue(rows['running'].endswith('a made-up task'))
        self.assertNotIn('not this one', done.stdout)
        self.assertNotIn('\x1b[', done.stdout)                                  # no colours off a terminal

    def test_the_tables_done_comes_from_the_meta(self):
        self.session()
        self.subagent('gka1', [asked(), reply('claude-opus-5-5', 'xhigh')], finished=True, description='meta says')
        self.subagent('gka2', [asked(), reply('claude-opus-5-5', 'xhigh', stop='end_turn')], description='no mark yet')
        self.subagent('gka3', [asked(), reply('claude-opus-5-5', 'xhigh', stop='end_turn')], description='killed', age=H)
        _, rows = self.table(self.run_agents(SESSION).stdout)
        state = {row.split('  ')[-1].strip(): row.split()[0] for row in rows}
        self.assertEqual(state, {'meta says': 'done', 'no mark yet': 'running', 'killed': 'stale'})

    def test_no_control_character_of_a_file_reaches_the_terminal(self):
        code = '\x1b]52;c;cm0=\x07\x9b2J\x7f'
        for title in ({'title': f'a{code}title'}, {'ai_title': f'a{code}title'}):
            self.session(cwd=f'/made-up/a{code}folder', **title)
            self.subagent('gka1', [asked(), reply(f'claude-opus{code}-5-5', f'x{code}high')], agentType=f'gen{code}eral', model=f'op{code}us',
                          effort=f'hi{code}gh', description=f'a{code}task')
            for out in (self.run_agents(SESSION).stdout, self.brief()):
                self.assertIn('52;c;cm0=', out)
                self.assertNotRegex(out.replace('\n', ''), r'[\x00-\x1f\x7f-\x9f]')

    def test_the_table_shows_an_agent_running_up_to_15_minutes_silent_then_stale(self):
        self.session()
        self.subagent('gka1', [asked(), reply('claude-opus-5-5', 'xhigh')], age=14 * 60 + 30, description='14m30s')
        self.subagent('gka2', [asked(), reply('claude-opus-5-5', 'xhigh')], age=15 * 60 + 30, description='15m30s')
        _, rows = self.table(self.run_agents(SESSION).stdout)
        state = {row.split('  ')[-1].strip(): row.split()[0] for row in rows}
        self.assertEqual(state, {'14m30s': 'running', '15m30s': 'stale'})

    def test_the_table_lists_oldest_first_with_its_age_in_days_hours_or_minutes(self):
        self.session()
        for aid, age in (('gka1', 5 * 60 + 10), ('gka2', 2 * 86400 + 60), ('gka3', 2 * 60 + 10), ('gka4', 3 * H + 60)):
            self.subagent(aid, [asked()], age=age, description=aid)
        _, rows = self.table(self.run_agents(SESSION).stdout)
        self.assertEqual([(row.split()[1], row.split()[-1]) for row in rows],
                         [('2d', 'gka2'), ('3h', 'gka4'), ('5m', 'gka1'), ('2m', 'gka3')])

    def test_a_description_with_tabs_and_line_breaks_stays_on_its_row(self):
        self.session()
        self.subagent('gka1', [asked()], description='a\tmade-up\ntask')
        _, rows = self.table(self.run_agents(SESSION).stdout)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].endswith(' a made-up task'), rows)

    def test_the_header_takes_the_newest_custom_title_then_the_ai_title_then_untitled(self):
        self.session(title=['an old title', 'the new title'], ai_title='an ai title')
        self.subagent('gka1', [asked()])
        self.assertEqual(self.run_agents(SESSION).stdout.splitlines()[0],
                         f'{SESSION}  the new title  (/made-up/folder)')
        self.session(ai_title='an ai title')
        self.assertEqual(self.run_agents(SESSION).stdout.splitlines()[0],
                         f'{SESSION}  an ai title  (/made-up/folder)')
        self.session()
        self.assertEqual(self.run_agents(SESSION).stdout.splitlines()[0], f'{SESSION}  (untitled)  (/made-up/folder)')

    def test_a_prefix_that_matches_no_session_or_several(self):
        for sid in (SESSION, OTHER):
            self.session(sid)
            (self.project / sid).mkdir()
        for piece in ('5e551011-0000-4000-8000-0000000gkz', '4000-8000', 'gka01'):   # the middle or end: no prefix
            with self.subTest(piece=piece):
                done = self.run_agents(piece)
                self.assertEqual((done.returncode, done.stdout), (1, ''))
                self.assertEqual(done.stderr, f"agents: 0 sessions match '{piece}'\n")
        done = self.run_agents('5e551011')
        self.assertEqual((done.returncode, done.stdout), (1, ''))
        self.assertTrue(done.stderr.startswith("agents: 2 sessions match '5e551011': "), done.stderr)
        self.assertEqual(sorted(done.stderr.strip().split(': ', 2)[2].split()), sorted([SESSION, OTHER]))

    def test_a_session_with_no_subagents(self):
        self.session()
        (self.project / SESSION).mkdir()
        done = self.run_agents(SESSION)
        self.assertEqual((done.returncode, done.stdout), (0, f'No subagents in session {SESSION}.\n'))

    def test_inside_a_session_it_lists_that_sessions_agents(self):
        self.session()
        self.session(OTHER)
        self.subagent('gka1', [asked(), reply('claude-sonnet-5-5', 'high')], description='mine')
        self.subagent('gkb1', [asked(), reply('claude-opus-5-5', 'xhigh')], sid=OTHER, description='newer, not mine',
                      age=1)
        done = self.run_agents(env={'CLAUDE_CODE_SESSION_ID': SESSION})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('mine', done.stdout)
        self.assertNotIn('newer, not mine', done.stdout)
        done = self.run_agents(env={'CLAUDE_CODE_SESSION_ID': '5e551011-0000-4000-8000-0000000gkc03'})
        self.assertEqual((done.returncode, done.stdout), (0, 'No subagents in this session yet.\n'))

    def test_outside_a_session_it_lists_the_session_whose_subagents_were_active_last(self):
        # the latest by its subagents' activity: SESSION, made first, with the smaller id, and its own transcript the
        # older, so a pick by id, by the order the files were made or by the session's own transcript takes OTHER
        self.session(age=H)
        self.subagent('gka1', [asked()], description='the latest task', age=5)
        self.session(OTHER)
        self.subagent('gkb1', [asked()], sid=OTHER, description='the earlier task', age=600)
        done = self.run_agents()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(done.stdout.startswith(SESSION), done.stdout)
        self.assertIn('the latest task', done.stdout)
        self.assertNotIn('the earlier task', done.stdout)

    def test_no_subagents_anywhere(self):
        self.assertEqual(self.run_agents().stdout, 'No subagents found.\n')

    def test_the_config_folder_is_home_claude_without_claude_config_dir(self):
        self.config = self.home / '.claude'
        self.project = self.config / 'projects' / PROJECT
        self.project.mkdir(parents=True)
        self.session()
        self.subagent('gka1', [asked()], description='in home')
        done = self.run_agents(SESSION, config=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('in home', done.stdout)

    # -- -a, the last hours

    def test_all_sessions_of_the_last_hours(self):
        # SESSION was active last: listed last, though its id sorts first
        self.session(title='first')
        self.session(OTHER, title='second')
        self.subagent('gka1', [asked()], description='just now', age=5)
        self.subagent('gkb1', [asked()], sid=OTHER, description='23 and a half hours ago', age=23 * H + 1800)
        self.subagent('gkb2', [asked()], sid=OTHER, description='24 and a half hours ago', age=24 * H + 1800)
        done = self.run_agents('-a')
        self.assertEqual(done.returncode, 0, done.stderr)
        out = done.stdout
        self.assertLess(out.index(f'{OTHER}  second'), out.index(f'{SESSION}  first'))   # the latest session last
        self.assertIn('just now', out)
        self.assertIn('23 and a half hours ago', out)                          # inside the default 24 hours
        self.assertNotIn('24 and a half hours ago', out)                       # past them
        done = self.run_agents('--all', '1')
        self.assertNotIn(f'{OTHER}  second', done.stdout)
        self.assertIn('just now', done.stdout)
        self.assertEqual(self.run_agents('-a', '25').stdout.count('24 and a half hours ago'), 1)

    def test_all_with_nothing_in_the_hours_and_with_hours_that_do_not_read(self):
        self.session()
        self.subagent('gka1', [asked()], age=3 * H)
        self.assertEqual(self.run_agents('-a', '1').stdout, 'No subagent activity in the last 1 h.\n')
        for hours in ('x', '1.5', '-1'):
            with self.subTest(hours=hours):
                done = self.run_agents('-a', hours)
                self.assertEqual((done.returncode, done.stderr), (1, 'agents: HOURS must be a whole number\n'))

    # -- help and errors

    def test_help(self):
        for option in ('--help', '-h'):
            with self.subTest(option=option):
                done = self.run_agents(option)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, HELP, ''))

    def test_an_unknown_option(self):
        done = self.run_agents('--brieff')
        self.assertEqual((done.returncode, done.stdout), (1, ''))
        self.assertEqual(done.stderr, 'agents: unknown option --brieff (see agents --help)\n')


if __name__ == '__main__':
    unittest.main()

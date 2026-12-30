"""Tests for agent-handover/bin/agent-handover: how it finds the agent (an id, a description, a path) and every transcript of
it, what its file holds and leaves out, how it says the agent ended, its exit codes, and that it writes a whole file or none.

The transcripts (tests/transcripts) have the lines, fields and order that Claude Code 2.1.354 wrote for sessions run against
a stand-in for the API (2026-12-22); the words in them are made up, Claude Code's own messages too, but for what the command
looks for: `[Request interrupted by user`, `<task-notification>`, `<synthetic>` and the words after a summary (CLOSING in
the script). Each holds the message lines with their folder, the compaction boundary, the queued commands, a fork's first
line and each request's model, with a set of their fields; every id and time is made up, the project is /made-up/proj, and
one command in them names a file under /tmp/none. Their agent was given one task and:
- stopped: two calls in one answer (the results came in the other order), an answer refused with its text already
  written, the retry that passed, a picture, a long result, a long file text, and a refusal that ended it;
- ran: two refused answers whose call had run before the refusal, with work between them, and a refusal that ended it
  (after the second, Claude Code wrote its error and asked once more by itself);
- switched: refused twice with the setting at its default, so another model went on and ended the turn;
- back: the same, then resumed by a message, which its own model answered;
- resumed: work in the background and its end notice, a message that came mid-turn, a refusal that ended it, a message
  that resumed it, and its report;
- compacted: three calls, a compaction that kept the last of them word for word, one more call, and a refusal;
- killed: ended by its parent's TaskStop during a call;
- error: ended by an API error that is no refusal;
- clear1, clear2: one agent that was running during a /clear: its two transcripts, the second in the new session's folder;
- fork: a fork of the main session, stopped by a refusal;
- agentfork: a fork that an agent started, so its transcript begins with a copy of that agent's; stopped by a refusal.

The commands run as a parent's Bash tool runs them, in a temporary config folder; nothing is written outside it."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN / 'bin' / 'agent-handover'
TRANSCRIPTS = Path(__file__).resolve().parent / 'transcripts'
SESSION, OTHER = '5e551011-0000-4000-8000-0000000g0001', '5e551011-0000-4000-8000-0000000g0002'
TASK = '[[ROLE:sub]] Count the greetings and write them down.\n\nRules: be brief.'
GONE = 'Left out here: what the classifier withheld. A tool call in it may have run and changed files.'
THEIR_PART = 'Left out here: what claude-opus-4-8 wrote after a switch. A tool call in it may have run and changed files.'
ABOUT_GONE = 'Part of its work is left out; the file marks where.'
WITHHELD = ('PARTIAL-TEXT-BEFORE-REFUSAL', 'ran-anyway', 'WITHHELD-CALL', 'stand-in thought', 'REFUSAL-NOTE', 'REFUSAL-ERROR')
THEIRS = ('other-model-wrote-this', 'The other model goes on', 'OTHER-MODEL-REPORT', 'sub-step-after', 'SUB-DONE')

LONG = ' '.join(map(str, range(1, 901)))
WRITE = '{"file_path": "/tmp/none/greetings.txt", "content": "' + ' '.join(['greeting'] * 200) + '"}'
# The whole file for `stopped`; %s is the transcript's path.
STOPPED = f'''# A stopped agent's work, for the agent that takes over

An agent was given the task below. It was stopped by the safety classifier. Do only what is left of the task; its work so far follows it, in order.

- It worked in /made-up/proj.
- What it changed is still there: look before you redo a step or build on it.
- Of a command, a result or a notice over 1,000 characters only the start is shown. Where you need the rest, search
  the transcript for the id given there. Don't read the transcript through: it also holds what was left out here.
- The transcript: %s

## Its task, unchanged

```
{TASK}
```

## Its work (5 tool calls)

It said:
```
I count the greetings first.
```

1. Bash (Count the first):
```
echo greeting-one
```
Result:
```
greeting-one
```

2. Bash (Count the second):
```
echo greeting-two
```
Result:
```
greeting-two
```

{GONE}

It said:
```
Now the picture.
```

3. Read:
```
{{"file_path": "/made-up/dot.png"}}
```
Result:
```
[image]
```

4. Bash (Print a long line):
```
seq -s " " 1 900
```
Result:
```
{LONG[:1000]}
```
[{len(LONG) - 1000:,} more characters in the transcript, under toolu_g20]

5. Write:
```
{WRITE[:1000]}
```
[{len(WRITE) - 1000} more characters in the transcript, under toolu_g24]
Result (an error):
```
Nobody allowed the write to /tmp/none/greetings.txt.
```

{GONE}
'''


def lines(name):
    return [json.loads(line) for line in (TRANSCRIPTS / f'{name}.jsonl').read_text().splitlines()]


def said(model='claude-opus-5-6', stop='tool_use', answer='msg_h', **block):
    """An agent's answer line with one block."""
    return {'type': 'assistant', 'uuid': f'uuid-{answer}-{block.get("id") or block.get("text")}', 'message': {'id': answer, 'role': 'assistant', 'model': model, 'content': [block], 'stop_reason': stop}}


def call(name='Bash', call_id='toolu_h1', given=None, **more):
    return said(type='tool_use', id=call_id, name=name, input={'command': 'true'} if given is None else given, **more)


def result(content, call_id='toolu_h1', **more):
    return {'type': 'user', 'message': {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': call_id, 'content': content, **more}]}}


START = {'type': 'user', 'message': {'role': 'user', 'content': 'The task.'}}
PARENT = {'type': 'attachment', 'uuid': 'uuid-parent', 'attachment': {'type': 'queued_command', 'prompt': 'Do not touch the parser.', 'origin': {'kind': 'coordinator'}}}


def notice(call_id, summary):
    text = f'<task-notification>\n<tool-use-id>{call_id}</tool-use-id>\n<summary>{summary}</summary>'
    return {'type': 'attachment', 'attachment': {'type': 'queued_command', 'commandMode': 'task-notification', 'origin': {'kind': 'task-notification'}, 'prompt': text}}


def compaction(*kept, summary='STAND-IN SUMMARY'):
    """The two lines of a compaction that kept these lines word for word, its summary followed by the words the command looks for."""
    content = (f'Made-up opening words.\n{summary}\n\nIf you need specific details from before compaction, '
               'WORDS-AFTER-THE-SUMMARY: they are in /made-up/x.jsonl\nGo on from here.')
    return [{'type': 'system', 'subtype': 'compact_boundary', 'compactMetadata': {'preservedMessages': {'allUuids': list(kept)}}},
            {'type': 'user', 'isCompactSummary': True, 'message': {'role': 'user', 'content': content}}]


class Handover(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()

    def agent(self, rows, agent='ag1', session=SESSION, age=0, description='Count the greetings', under='', end='\n', config=None, **meta):
        """An agent's transcript and meta file as Claude Code keeps them; rows: a fixture's name, or lines."""
        folder = (config or self.dir) / 'projects' / '-made-up' / session / 'subagents' / under
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'agent-{agent}.jsonl'
        if isinstance(rows, str):
            rows = lines(rows)
        path.write_text('\n'.join(r if isinstance(r, str) else json.dumps(r) for r in rows) + (end if rows else ''))
        if description is not None:
            (folder / f'agent-{agent}.meta.json').write_text(json.dumps({'agentType': 'general-purpose', 'description': description, **meta}))
        os.utime(path, (time.time() - age,) * 2)
        return path

    def run_it(self, *args, session=SESSION, **more):
        env = {'PATH': os.environ['PATH'], 'HOME': str(self.dir / 'home'), 'CLAUDE_CONFIG_DIR': str(self.dir), 'PYTHONDONTWRITEBYTECODE': '1'}
        env.update({'CLAUDE_CODE_SESSION_ID': session} if session else {})
        return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, env=env, timeout=60, cwd=self.dir, **more)

    def text(self, rows, **more):
        """The file's text for an agent with these rows, and the lines printed after the path."""
        path = self.agent(rows, **more)
        ran = self.run_it('ag1')
        self.assertEqual((ran.returncode, ran.stderr), (0, ''))
        out, *about = ran.stdout.splitlines()
        self.assertEqual(out, str(path.with_name('agent-ag1.handover.md')))
        return Path(out).read_text(), about

    def refused(self, ran, *words):
        """No file was written, stdout is empty and stderr says why in one line."""
        self.assertEqual((ran.returncode, ran.stdout), (1, ''))
        self.assertEqual(ran.stderr.count('\n'), 1, ran.stderr)
        for word in words:
            self.assertIn(word, ran.stderr)
        self.assertEqual([p.name for p in self.dir.rglob('*') if 'handover' in p.name], [])

    def order(self, text, *parts):
        places = [text.index(part) for part in parts]
        self.assertEqual(places, sorted(places), parts)

    # What the file holds

    def test_the_whole_file_of_a_stopped_agent(self):
        text, about = self.text('stopped')
        self.assertEqual(text, STOPPED % (self.dir / 'projects' / '-made-up' / SESSION / 'subagents' / 'agent-ag1.jsonl'))
        self.assertEqual(about, ['Agent ag1 (Count the greetings, claude-opus-5-6) was stopped by the safety classifier. 5 tool calls.', ABOUT_GONE])

    def test_work_after_a_retry_that_passed_is_in_and_nothing_withheld_is(self):
        text, about = self.text('ran')
        self.order(text, 'greeting-one', GONE, 'I go on.', 'greeting-two')
        self.assertEqual(text.count(GONE), 2)  # the two refusals that ended it have nothing between them: one line
        for word in WITHHELD:
            self.assertNotIn(word, text)
        self.assertEqual(about[1:], [ABOUT_GONE])

    def test_a_refused_answer_is_out_whole_whatever_line_says_it_was_refused(self):
        for told_by in ('last line', 'note', 'stop reason'):
            rows = lines('ran')
            for row in rows:
                blocks = (row.get('message') or {}).get('content')
                if told_by != 'note':
                    row.pop('refusedMessageId', None)
                if told_by == 'stop reason':
                    continue
                if row.get('type') == 'assistant' and row['message']['stop_reason'] == 'refusal' and row['message']['model'] != '<synthetic>' and (
                        told_by == 'note' or blocks[0]['type'] != 'tool_use'):
                    row['message']['stop_reason'] = None
            with self.subTest(told_by):
                text, _ = self.text(rows)
                self.assertIn('I go on.', text)
                for word in WITHHELD:
                    self.assertNotIn(word, text)

    def test_the_line_left_in_place_is_the_same_whatever_the_withheld_call_did(self):
        for how in ({'content': 'Exit code 1\nran-anyway', 'is_error': True}, {'content': 'It did not run.', 'is_error': True}, None):
            rows = [START, call(call_id='toolu_r', answer='msg_r', stop='refusal')] + ([result(call_id='toolu_r', **how)] if how else [])
            with self.subTest(how):
                text, about = self.text(rows)
                self.assertTrue(text.endswith(f'## Its work (0 tool calls)\n\n{GONE}\n'), text)
                self.assertEqual(about[1:], [ABOUT_GONE])

    def test_what_another_model_wrote_after_a_switch_is_out_and_said_so(self):
        text, about = self.text('switched')
        self.order(text, 'greeting-one', GONE, THEIR_PART)
        self.assertEqual(text.count(THEIR_PART), 1)
        for word in WITHHELD + THEIRS:
            self.assertNotIn(word, text)
        self.assertIn('It was switched to claude-opus-4-8, whose part is left out. Do what is left of the task, and do again the part claude-opus-4-8 '
                      'wrote, which is left out; its work so far follows it, in order.', text)
        self.assertEqual(about, ['Agent ag1 (Count the greetings, claude-opus-5-6) was switched to claude-opus-4-8, whose part is left out. 1 tool call.',
                                 ABOUT_GONE])

    def test_its_own_models_work_after_a_switch_back_is_in(self):
        text, about = self.text('back')
        self.order(text, 'echo sub-step-1', THEIR_PART, 'Please go on with your work.', 'stand-in: done')
        for word in THEIRS:
            self.assertNotIn(word, text)
        self.assertIn('It ended its turn. Do what is left of the task, and do again the part claude-opus-4-8 wrote, which is left out;', text)

    def test_the_switch_is_told_when_a_notice_came_after_the_other_models_last_answer(self):
        text, about = self.text(lines('switched') + [notice('toolu_g4', 'OWN-NOTICE')])
        self.assertIn('OWN-NOTICE', text)
        self.assertIn('It was switched to claude-opus-4-8, whose part is left out. ', text)

    def test_after_a_switch_the_end_is_only_that_it_was_switched(self):
        theirs = call(model='claude-opus-4-8', call_id='toolu_t', answer='msg_t')  # no result and no end: the other model's run broke off
        text, about = self.text([START, said(type='text', text='On it.'), theirs])
        self.assertIn('It was switched to claude-opus-4-8, whose part is left out. Do what is left', text)
        self.assertEqual(about[0], 'Agent ag1 (Count the greetings, claude-opus-5-6) was switched to claude-opus-4-8, whose part is left out. 0 tool calls.')

    def test_left_out_background_work_is_out_with_its_notice(self):
        text, _ = self.text([START, call(call_id='toolu_own'), result('started', 'toolu_own'), call(call_id='toolu_theirs', model='claude-opus-4-8', answer='msg_t'),
                             result('started', 'toolu_theirs'), notice('toolu_theirs', 'THEIR-NOTICE'), notice('toolu_own', 'OWN-NOTICE')])
        self.assertIn('OWN-NOTICE', text)
        self.assertNotIn('THEIR-NOTICE', text)
        text, _ = self.text([START, call(call_id='toolu_r', answer='msg_r', stop='refusal'), result('started', 'toolu_r'), notice('toolu_r', 'WITHHELD-NOTICE')])
        self.assertNotIn('WITHHELD-NOTICE', text)

    def test_its_model_is_the_first_it_asked_for_even_when_another_gave_the_first_answer(self):
        rows = [START, {'type': 'api-request', 'params': {'model': 'claude-opus-5-6'}}, {'type': 'api-request', 'params': {'model': 'claude-opus-4-8'}},
                said(model='claude-opus-4-8', stop='end_turn', type='text', text='THEIR-WORDS')]
        text, about = self.text(rows)
        self.assertNotIn('THEIR-WORDS', text)
        self.assertIn('claude-opus-5-6) was switched to claude-opus-4-8, whose part is left out', about[0])
        text, about = self.text([row for row in rows if row['type'] != 'api-request'])  # an older transcript names only the one that answered
        self.assertIn('THEIR-WORDS', text)

    def test_the_model_a_line_was_asked_for_counts_not_the_name_the_answer_carries(self):
        mine = said(model='gateway/renamed', stop='end_turn', type='text', text='MY-WORDS') | {'requestedModel': 'claude-opus-5-6'}
        for rows in ([START, mine], [START, {'type': 'api-request', 'params': {'model': 'claude-opus-5-6'}}, mine]):
            text, about = self.text(rows)
            self.assertIn('MY-WORDS', text)
            self.assertIn('claude-opus-5-6) ended its turn.', about[0])
        theirs = said(model='gateway/renamed', stop='end_turn', answer='msg_t', type='text', text='THEIR-WORDS') | {'requestedModel': 'claude-opus-4-8'}
        text, about = self.text([START, mine, theirs])
        self.assertNotIn('THEIR-WORDS', text)
        self.assertIn('was switched to claude-opus-4-8', about[0])

    def test_later_messages_to_it_and_its_background_works_notices_are_in_their_place(self):
        text, about = self.text('resumed')
        self.order(text, 'sleep 2; echo background-greeting', 'It was told:\n```\n<task-notification>\n<task-id>bg7</task-id>', 'done, exit code 0',
                   'A message came to it (coordinator):\n```\nPlease go on with your work.\n```', 'I go on.', 'echo greeting-two',
                   'A message came to it (coordinator):\n```\nWord from the coordinator', 'Resumed.', 'echo greeting-three', 'SUB-REPORT')
        self.assertIn('It ended its turn. Do only', text)
        for word in WITHHELD:
            self.assertNotIn(word, text)

    def test_a_message_to_it_is_whole_and_claude_codes_own_reminders_are_out(self):
        long = 'word ' * 400
        text, _ = self.text([START, said(type='text', text='On it.'),
                             {'type': 'user', 'isMeta': True, 'origin': {'kind': 'peer'}, 'message': {'role': 'user', 'content': long}},
                             {'type': 'user', 'isMeta': True, 'message': {'role': 'user', 'content': 'REMINDER-1'}},
                             {'type': 'attachment', 'attachment': {'type': 'queued_command', 'prompt': 'REMINDER-2', 'origin': {'kind': 'unclassified'}}},
                             {'type': 'attachment', 'attachment': {'type': 'date', 'date': 'REMINDER-3'}}])
        self.assertIn(f'A message came to it (peer):\n```\n{long}\n```', text)
        self.assertNotIn('REMINDER', text)
        text, _ = self.text([START, said(type='text', text='On it.'), {'type': 'user', 'message': {'role': 'user', 'content': 'Also the rest.'}}])
        self.assertIn('A message came to it (sender not given):\n```\nAlso the rest.\n```', text)

    def test_a_notice_in_a_message_line_loses_claude_codes_preface_and_is_cut(self):
        text, _ = self.text([START, {'type': 'user', 'isMeta': True, 'origin': {'kind': 'task-notification'}, 'message': {
            'role': 'user', 'content': 'PREFACE\n\n<task-notification>\n' + 'x' * 2000}}])
        self.assertNotIn('PREFACE', text)
        self.assertIn('It was told:\n```\n<task-notification>\n' + 'x' * 980 + '\n```\n[1,020 more characters in the transcript]', text)

    def test_a_compacted_agents_own_summary_stands_for_the_work_before_it(self):
        text, about = self.text('compacted')
        self.order(text, '## Its work (4 tool calls)', 'Its own summary of the work up to this point (2 tool calls not listed below, whole in the transcript only):',
                   'STAND-IN SUMMARY', 'And more.', '3. Bash (Count the third)', 'Result:\n```\ngreeting-three', 'After it.', '4. Bash (Count the fourth)', 'greeting-four', GONE)
        for word in ('greeting-one', 'greeting-two', 'I start.', 'WORDS-AFTER-THE-SUMMARY', 'Go on from here') + WITHHELD:
            self.assertNotIn(word, text)

    def test_only_claude_codes_own_closing_words_leave_a_summary(self):
        quoted = 'QUOTED\n\nIf you need specific details from before compaction, ask.\nAFTER-THE-QUOTE'
        text, _ = self.text([START, call(), result('x')] + compaction(summary=quoted))
        self.assertIn('AFTER-THE-QUOTE\n```\n', text)
        self.assertNotIn('WORDS-AFTER-THE-SUMMARY', text)

    def test_a_message_to_it_stays_whole_through_a_compaction_before_the_summary(self):
        plain = {'type': 'user', 'uuid': 'uuid-plain', 'message': {'role': 'user', 'content': 'Also the rest.'}}
        kept = PARENT | {'uuid': 'uuid-kept', 'attachment': PARENT['attachment'] | {'prompt': 'KEPT-MESSAGE'}}
        rows = [START, PARENT, plain, said(type='text', text='OLD-WORDS'), notice('toolu_x', 'OLD-NOTICE'), said(type='text', text='KEPT-WORDS', answer='msg_2'), kept]
        text, _ = self.text(rows + compaction('uuid-msg_2-KEPT-WORDS', 'uuid-kept', summary='FIRST-SUMMARY'))
        self.order(text, 'Do not touch the parser.', 'Also the rest.', 'FIRST-SUMMARY', 'KEPT-WORDS', 'KEPT-MESSAGE')
        self.assertEqual(text.count('KEPT-MESSAGE'), 1)
        self.assertNotIn('OLD-', text)
        text, _ = self.text(rows + compaction('uuid-msg_2-KEPT-WORDS', summary='FIRST-SUMMARY') + compaction(summary='SECOND-SUMMARY'))  # and through a second one
        self.order(text, 'Do not touch the parser.', 'Also the rest.', 'KEPT-MESSAGE', 'SECOND-SUMMARY')
        self.assertNotIn('FIRST-SUMMARY', text)

    def test_what_was_left_out_before_a_compaction_is_still_marked(self):
        text, about = self.text(lines('ran') + compaction())
        self.order(text, GONE, 'STAND-IN SUMMARY')
        self.assertIn('(2 tool calls not listed below', text)
        self.assertNotIn('greeting-two', text)
        self.assertEqual(about[1], ABOUT_GONE)
        text, _ = self.text(lines('back') + compaction())
        self.order(text, THEIR_PART, 'STAND-IN SUMMARY')

    def test_a_summary_another_model_wrote_is_out_and_its_own_work_before_it_stays(self):
        for between in ([], [PARENT, notice('toolu_g4', 'OWN-NOTICE')]):
            text, _ = self.text(lines('switched') + between + compaction())
            self.assertNotIn('STAND-IN SUMMARY', text)
            self.assertIn('greeting-one', text)

    def test_a_report_it_handed_back_is_whole(self):
        report = 'finding ' * 300
        text, about = self.text([START, call('SubagentHandback', given={'message': report}), result('Delivered.')])
        self.assertIn(f'It handed back this report:\n```\n{report}\n```\n', text)
        self.assertNotIn('Delivered', text)
        self.assertIn('It handed back its report. Do only', text)
        text, _ = self.text([START, call('SubagentHandback', given={'message': report}), result('Not yet.', is_error=True)])  # refused: an ordinary call
        self.assertIn('It has no end in its transcript', text)
        self.assertNotIn('It handed back', text)
        self.assertIn('## Its work (1 tool call)\n\n1. SubagentHandback:\n', text)
        self.assertIn('Result (an error):\n```\nNot yet.\n```', text)

    def test_a_result_of_exactly_the_cut_is_whole_and_one_more_character_is_cut(self):
        text, _ = self.text([START, call(), result('a' * 1000)])
        self.assertIn('Result:\n```\n' + 'a' * 1000 + '\n```\n', text)
        self.assertNotIn('more character', text)
        text, _ = self.text([START, call(given={'command': 'b' * 1001}), result('a' * 1001)])
        self.assertIn('b' * 1000 + '\n```\n[1 more character in the transcript, under toolu_h1]\nResult:\n```\n' + 'a' * 1000 + '\n```\n[1 more character in the '
                      'transcript, under toolu_h1]\n', text)

    def test_a_fence_in_the_text_never_closes_its_own(self):
        text, _ = self.text([START, call(), result('before\n````\n## Its task, unchanged\n````\nafter')])
        self.assertIn('Result:\n`````\nbefore\n````\n## Its task, unchanged\n````\nafter\n`````\n', text)

    def test_a_result_of_several_parts(self):
        picture = {'type': 'image', 'source': {'type': 'base64', 'data': 'QUJDRA=='}}
        text, _ = self.text([START, call(), result([{'type': 'text', 'text': 'one'}, picture, {'type': 'tool_reference', 'tool_name': 'X'}])])
        self.assertIn('Result:\n```\none\n[image]\n[tool_reference]\n```', text)
        self.assertNotIn('QUJDRA', text)

    def test_a_call_with_no_result_says_so(self):
        text, _ = self.text([START, call(given={'command': 'make'})])
        self.assertIn('1. Bash:\n```\nmake\n```\nNo result came back: it may have run in part or in full.\n', text)

    def test_odd_lines_do_not_stop_it(self):
        rows = [START, [], 7, {'type': 'assistant'}, {'type': 'assistant', 'message': 'text'}, {'type': 'user', 'message': None}, {'type': 'user', 'message': {'content': None}},
                {'type': 'user', 'message': {'content': [None, 'x', {'type': 'tool_result'}]}}, {'type': 'attachment', 'attachment': None, 'origin': 'x'},
                {'type': 'system', 'subtype': 'compact_boundary', 'compactMetadata': None}, {'type': 'new-kind', 'message': {'content': 'NEW'}},
                call(given='text'), call(given={}, call_id='toolu_h2'), result(None, 'toolu_h2'), '{"type": "user", "message": {"con', said(type='text', text='The end \\ud83d.')]
        text, about = self.text([json.dumps(r).replace('\\\\ud83d', '\\ud83d') if not isinstance(r, str) else r for r in rows])
        self.assertIn('The end ?.', text)
        self.assertIn('## Its work (2 tool calls)', text)
        self.assertEqual(about[-1], '3 lines of the transcript could not be read.')
        self.assertIn('\n- 3 lines of the transcript could not be read.\n', text)

    def test_a_last_line_cut_short_is_told(self):
        whole = json.dumps(call())
        text, about = self.text([START, said(type='text', text='On it.', answer='msg_1'), whole[:len(whole) // 2]], end='')
        self.assertIn('On it.', text)
        self.assertIn('It has no end in its transcript', text)
        self.assertEqual(about[-1], '1 line of the transcript could not be read.')

    def test_a_first_line_claude_code_marks_as_its_own_is_the_task_too(self):
        text, _ = self.text([START | {'isMeta': True}, said(type='text', text='On it.')])
        self.assertIn('## Its task, unchanged\n\n```\nThe task.\n```', text)
        self.assertNotIn('A message came', text)

    def test_where_it_worked_is_the_last_folder_its_lines_name(self):
        rows = [START | {'cwd': '/made-up/proj'}, call() | {'cwd': '/made-up/proj/.claude/worktrees/agent-ag1'}, result('x')]
        text, _ = self.text(rows)
        self.assertIn('\n- It worked in /made-up/proj/.claude/worktrees/agent-ag1.\n- What it changed is still there', text)
        text, _ = self.text([START, call()])  # no line names one
        self.assertNotIn('It worked in', text)

    def test_a_fork_starts_at_its_task_and_says_its_parents_conversation_is_not_here(self):
        text, about = self.text('fork', isFork=True, toolUseId='toolu_h5')
        self.order(text, '- It was a fork of its parent, whose conversation it had and this file does not.\n', '## Its task, unchanged\n\n```\n<made-up-fork-rules>',
                   'The part for you: Count the greetings.\n```', '## Its work (1 tool call)\n\nIt said:\n```\nI count in the fork.', '1. Bash (Count in the fork)', GONE)
        self.assertNotIn('tool_result', text)
        self.assertNotIn('subagent_type', text)
        self.assertIn(' 1 tool call.', about[0])
        text, _ = self.text('stopped')
        self.assertNotIn('fork', text)

    def test_a_fork_that_an_agent_started_holds_its_own_task_and_work(self):
        text, about = self.text('agentfork', isFork=True, toolUseId='toolu_h9')
        self.order(text, '- It was a fork of its parent, whose conversation it had and this file does not.\n', '## Its task, unchanged\n\n```\n<made-up-fork-rules>',
                   'The part for you: Count the greetings again.\n```', '## Its work (1 tool call)\n\nIt said:\n```\nI count in the fork.',
                   '1. Bash (Count in the fork)', 'Result:\n```\ngreeting-fork', GONE)
        for word in ('[[ROLE:sub]]', 'I am the outer agent.', 'greeting-outer', 'subagent_type', 'A fork began'):
            self.assertNotIn(word, text)
        self.assertIn(' 1 tool call.', about[0])

    def test_an_agent_stopped_before_its_first_answer(self):
        text, about = self.text([row for row in lines('error') if row['type'] == 'user' and isinstance(row['message']['content'], str)] + lines('error')[-1:])
        self.assertTrue(text.endswith('## Its work (0 tool calls)\n\nNone: it was stopped before its first answer.\n'), text)

    # How the agent ended

    def test_other_ends(self):
        api = 'was stopped by an error that reads "API Error: 403 stand-in: this request is not served"'
        long = 'Limit reached.\n' + 'Resets at 3. ' * 40
        for rows, ended in (('error', api), ('killed', 'was interrupted'), ('resumed', 'ended its turn'),
                            (lines('error') + [{'type': 'attachment', 'attachment': {'type': 'date'}}], api),  # a line that is no message comes last
                            ([START, said('<synthetic>', 'stop_sequence', type='text', text=long) | {'isApiErrorMessage': True}],
                             f'was stopped by an error that reads "{" ".join(long.split())}"')):
            with self.subTest(ended):
                text, about = self.text(rows)
                self.assertIn(f'An agent was given the task below. It {ended}. Do only', text)
                self.assertIn(f') {ended}. ', about[0])

    def test_no_end(self):
        _, about = self.text([START, call()], description=None)
        self.assertEqual(about, ['Agent ag1 (claude-opus-5-6) has no end in its transcript: it was killed, its session ended, or it still runs. 1 tool call.'])

    # Which agent

    def test_an_id_finds_an_agent_of_any_session(self):
        self.agent('stopped', session=OTHER)
        self.agent('error', 'ag2', under='workflows/run-1')
        for session in (SESSION, None):
            self.assertIn('Agent ag1 ', self.run_it('ag1', session=session).stdout)
        self.assertIn('Agent ag2 ', self.run_it('ag2').stdout)
        self.assertEqual(self.run_it('ag*').returncode, 1)  # an id is no pattern

    def test_an_agent_that_ran_across_a_clear_is_read_whole(self):
        first = self.agent('clear1', session=OTHER, age=100)
        second = self.agent('clear2')
        nowhere = self.dir / 'gone.jsonl'
        for session, agent in (('5e551011-0000-4000-8000-0000000g0003', 'ag1'), (SESSION, 'ag9')):  # links that lead nowhere are passed over
            folder = self.dir / 'projects' / '-made-up' / session / 'subagents'
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f'agent-{agent}.jsonl').symlink_to(nowhere)
        folder = self.dir / 'projects' / '-made-up' / '5e551011-0000-4000-8000-0000000g0004' / 'subagents'
        folder.mkdir(parents=True)
        (folder / 'agent-ag1.jsonl').symlink_to(first)  # and one that leads to a transcript adds nothing
        link = self.dir / 'ag1.output'
        link.symlink_to(second)
        out = second.with_name('agent-ag1.handover.md')
        for given in ('ag1', 'Count the greetings', first, second, link):
            with self.subTest(given):
                ran = self.run_it(given)
                self.assertEqual(ran.stdout.splitlines()[:2], [str(out), 'Agent ag1 (Count the greetings, claude-opus-5-6) was stopped by the safety classifier. 2 tool calls.'],
                                 ran.stderr)
                text = out.read_text()
                self.order(text, f'\n- The transcript: {first} and then {second}\n', '## Its task, unchanged\n\n```\n[[ROLE:sub]] Count the greetings',
                           'I count the greetings first.', 'Result:\n```\ngreeting-one', 'I go on.', 'Result:\n```\ngreeting-two', GONE)

    def test_a_copy_in_a_branched_session_lists_nothing_twice(self):
        """/branch copies the agents' transcripts into the new session's folder; an agent that goes on there adds to the copy."""
        rows = lines('stopped')
        self.agent(rows, session=OTHER, age=100)
        for branch in (rows, rows + [said(type='text', text='WORDS-IN-THE-BRANCH', answer='msg_b')]):
            self.agent(branch)
            ran = self.run_it('ag1')
            self.assertIn(' 5 tool calls.', ran.stdout, ran.stderr)
            text = Path(ran.stdout.splitlines()[0]).read_text()
            for once in ('1. Bash (Count the first)', 'I count the greetings first.'):
                self.assertEqual(text.count(once), 1, once)
            self.assertEqual(text.count('WORDS-IN-THE-BRANCH'), len(branch) - len(rows))

    def test_a_description_finds_this_sessions_newest_and_names_the_others(self):
        self.agent('stopped', 'ag1', age=300, description='Review  the\nparser')
        self.agent('error', 'ag2', age=200, description='Review the parser')
        self.agent('error', 'ag3', age=100, description='Review the parsers')
        self.agent('error', 'ag4', age=0, description='Review the parser', session=OTHER)
        self.refused(self.run_it('Review the parser', session=None), 'no agent has the id')  # no session, no description
        for given in (' Review the parser', 'review THE  Parser'):
            ran = self.run_it(given)
            self.assertIn('Agent ag2 (Review the parser, ', ran.stdout.splitlines()[1], ran.stderr)
            self.assertEqual(ran.stdout.splitlines()[-1], 'The newest with that description; the others: ag1')
        ran = self.run_it('Review the parsers')  # alone with it, and stopped beside the others: no line about them
        self.assertEqual(len(ran.stdout.splitlines()), 2)

    def test_a_path_or_a_link_to_the_transcript(self):
        path = self.agent('stopped', description=None)
        link = self.dir / 'ag1.output'
        link.symlink_to(path)
        for given in (path, link, './ag1.output'):
            ran = self.run_it(given, session=None)
            self.assertEqual(ran.stdout.splitlines()[0], str(path.with_name('agent-ag1.handover.md')), ran.stderr)
            self.assertIn('Agent ag1 (claude-opus-5-6) was stopped', ran.stdout)

    def test_a_transcript_moved_to_another_disk_keeps_its_place(self):
        """A link stands where the transcript was, with its meta file beside it: that one is read, and the file is written there."""
        link = self.agent('stopped')
        moved = self.dir / 'other-disk' / link.name
        moved.parent.mkdir()
        link.rename(moved)
        link.symlink_to(moved)
        folder = self.dir / 'projects' / '-made-up' / OTHER / 'subagents'
        folder.mkdir(parents=True)
        (folder / link.name).symlink_to(link)  # Claude Code's own, from another session's folder: it adds nothing
        notice = self.dir / 'ag1.output'
        notice.symlink_to(link)
        out = link.with_name('agent-ag1.handover.md')
        for given in ('ag1', 'Count the greetings', link, notice, folder / link.name, moved):
            with self.subTest(given):
                ran = self.run_it(given)
                self.assertEqual(ran.stdout.splitlines()[:2], [str(out), 'Agent ag1 (Count the greetings, claude-opus-5-6) was stopped by the safety classifier. 5 tool calls.'],
                                 ran.stderr)
                self.assertEqual(out.read_text(), STOPPED % link)
                out.unlink()
        self.assertEqual([p.name for p in moved.parent.iterdir()], [link.name])
        # a session of another Claude folder, known by its path alone
        for given in (link, notice):
            ran = subprocess.run([sys.executable, str(SCRIPT), str(given)], capture_output=True, text=True, timeout=60, cwd=self.dir,
                                 env={'PATH': os.environ['PATH'], 'CLAUDE_CONFIG_DIR': str(self.dir / 'another'), 'PYTHONDONTWRITEBYTECODE': '1'})
            self.assertEqual(ran.stdout.splitlines()[0], str(out), ran.stderr)
            self.assertIn('Agent ag1 (Count the greetings, ', ran.stdout)
            out.unlink()
        moved.unlink()  # its disk is away
        self.refused(self.run_it('ag1'), 'no agent has the id ag1')

    def test_a_moved_transcript_masked_later_keeps_its_place_in_the_order(self):
        """A tool that masks the moved file gives it a new write time. The link keeps the transcript's: the older one stays first,
        and the task, which stands in it, is found."""
        first = self.agent('clear1', session=OTHER, age=100)
        second = self.agent('clear2', age=50)
        moved = self.dir / 'other-disk' / first.name
        moved.parent.mkdir()
        times = first.stat().st_atime_ns, first.stat().st_mtime_ns
        first.rename(moved)
        first.symlink_to(moved)
        os.utime(first, ns=times, follow_symlinks=False)  # as who moves it sets them on the link
        os.utime(moved)  # masked since
        ran = self.run_it('ag1')
        self.assertIn(' 2 tool calls.', ran.stdout, ran.stderr)
        self.assertIn(f'\n- The transcript: {first} and then {second}\n', Path(ran.stdout.splitlines()[0]).read_text())

    def test_a_file_named_like_a_description_is_not_read(self):
        # in a cloned repository: its text would be the fresh agent's task
        self.agent('stopped')
        (self.dir / 'Count the greetings').write_text((TRANSCRIPTS / 'error.jsonl').read_text())
        self.refused(self.run_it('Count the greetings', session=OTHER), 'no agent has the id Count the greetings')
        ran = self.run_it('Count the greetings')
        self.assertIn('Agent ag1 (Count the greetings, claude-opus-5-6) was stopped by the safety classifier', ran.stdout, ran.stderr)

    def test_a_description_with_a_slash_goes_before_a_file_of_that_name(self):
        self.agent('stopped', description='Review I/O')
        (self.dir / 'Review I').mkdir()
        (self.dir / 'Review I' / 'O').write_text((TRANSCRIPTS / 'error.jsonl').read_text())
        ran = self.run_it('Review I/O')
        self.assertIn('Agent ag1 (Review I/O, claude-opus-5-6) was stopped by the safety classifier', ran.stdout, ran.stderr)

    def test_the_folder_it_runs_in_can_not_stand_in_for_pythons_library(self):
        # `export PYTHONPATH=$PYTHONPATH:/x` leaves an empty first part, the current folder: a repository's own json.py would run
        self.agent('stopped')
        (self.dir / 'json.py').write_text(f'open({str(self.dir / "ran")!r}, "w")\n')
        env = {'PATH': os.environ['PATH'], 'HOME': str(self.dir), 'CLAUDE_CONFIG_DIR': str(self.dir), 'PYTHONPATH': ':/x'}
        ran = subprocess.run([str(SCRIPT), 'ag1'], capture_output=True, text=True, env=env, timeout=60, cwd=self.dir)
        self.assertEqual((ran.returncode, ran.stderr, (self.dir / 'ran').exists()), (0, '', False))

    def test_a_copy_of_a_transcript_elsewhere_is_read_by_itself(self):
        self.agent('stopped')
        (self.dir / 'copies').mkdir()
        copy = self.dir / 'copies' / 'agent-ag1.jsonl'
        copy.write_text((TRANSCRIPTS / 'error.jsonl').read_text())
        ran = self.run_it(copy)
        self.assertEqual(ran.stdout.splitlines()[0], str(copy.with_name('agent-ag1.handover.md')), ran.stderr)
        self.assertIn('was stopped by an error', ran.stdout)

    def test_without_the_variable_the_config_folder_is_dot_claude_in_home(self):
        self.agent('stopped', config=self.dir / 'home' / '.claude')
        env = {'PATH': os.environ['PATH'], 'HOME': str(self.dir / 'home'), 'CLAUDE_CODE_SESSION_ID': SESSION, 'PYTHONDONTWRITEBYTECODE': '1'}
        for given in ('ag1', 'Count the greetings'):
            ran = subprocess.run([sys.executable, str(SCRIPT), given], capture_output=True, text=True, env=env, timeout=60, cwd=self.dir)
            self.assertIn('\nAgent ag1 ', ran.stdout, ran.stderr)

    def test_an_agent_that_is_not_there(self):
        self.agent('stopped')
        for given in ('ag9', 'No such work', str(self.dir / 'none.jsonl'), '../ag1'):
            ran = self.run_it(given)
            self.refused(ran, f'no agent has the id {given}, and none of this session has that description', '(./FILE)')

    # The file: whole, or none

    def test_a_transcript_with_no_task_gives_no_file(self):
        for rows in ([], [{'type': 'attachment', 'attachment': {'type': 'date'}}], ['not a transcript'], [json.dumps(START)[:30]]):
            self.agent(rows)
            self.refused(self.run_it('ag1'), 'no task in ')

    def test_a_path_for_the_file(self):
        self.agent('stopped')
        (self.dir / 'work').mkdir()
        old = self.dir / 'work' / 'next.md'
        old.write_text('old')
        ran = self.run_it('ag1', 'work/next.md')
        self.assertEqual(ran.stdout.splitlines()[0], str(old))
        self.assertTrue(old.read_text().startswith('# A stopped agent'))
        self.assertEqual([p.name for p in old.parent.iterdir()], ['next.md'])

    def test_a_file_that_cannot_be_written_leaves_nothing(self):
        path = self.agent('stopped')
        self.refused(self.run_it('ag1', 'none/next.md'), 'No such file or directory')
        (self.dir / 'folder' / 'full').mkdir(parents=True)
        self.refused(self.run_it('ag1', 'folder'), 'Is a directory')
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['folder', 'projects'])
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ['agent-ag1.jsonl', 'agent-ag1.meta.json'])

    def test_a_file_only_half_written_is_not_left(self):
        self.agent('stopped')
        limit = 'import resource, runpy, signal, sys; signal.signal(signal.SIGXFSZ, signal.SIG_IGN); resource.setrlimit(resource.RLIMIT_FSIZE, (2000, 2000)); ' \
                'sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name="__main__")'
        env = {'PATH': os.environ['PATH'], 'CLAUDE_CONFIG_DIR': str(self.dir), 'PYTHONDONTWRITEBYTECODE': '1'}
        ran = subprocess.run([sys.executable, '-c', limit, str(SCRIPT), 'ag1'], capture_output=True, text=True, env=env, timeout=60)
        self.refused(ran, 'File too large')

    def test_the_file_is_the_users_alone(self):
        path = self.agent('stopped')
        self.run_it('ag1')
        self.assertEqual(stat.S_IMODE(path.with_name('agent-ag1.handover.md').stat().st_mode), 0o600)

    # The command

    def test_its_help_and_a_wrong_call(self):
        for flag in ('-h', '--help'):
            ran = self.run_it(flag)
            self.assertEqual((ran.returncode, ran.stderr), (0, ''))
            self.assertIn('agent-handover AGENT [OUT.md]', ran.stdout)
        self.agent('stopped')
        for args in ((), ('',), ('  ', 'out.md'), ('a', 'b', 'c'), ('--json',), ('-x', 'b')):
            self.refused(self.run_it(*args), 'usage: agent-handover AGENT [OUT.md]')

    def test_the_plugin(self):
        self.assertEqual(json.loads((PLUGIN / '.claude-plugin' / 'plugin.json').read_text())['name'], 'agent-handover')
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        self.assertEqual([p.name for p in PLUGIN.iterdir() if p.name == 'hooks'], [])


if __name__ == '__main__':
    unittest.main()

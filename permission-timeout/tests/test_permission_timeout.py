"""Tests for permission-timeout/bin/permission-timeout. The wait comes from PERMISSION_TIMEOUT_WAIT_S (or a fake sleep),
so every outcome runs at once: an attended main session's prompt answered No at the end of the wait, a question
closed with its own message, a `claude -p` run's prompt left alone, a subagent's answered by the shape its meta file
names (a background one's No at once, a foreground one's at the end of the wait, one the file can't tell left alone),
every prompt left alone in any permission mode but auto and bypassPermissions, an input it can't read, the
command line, and the plugin's hook entry (no matcher, its timeout against the wait, and its command run through a
shell)."""
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN / 'bin' / 'permission-timeout'
loader = importlib.machinery.SourceFileLoader('permission_timeout', str(SCRIPT))
spec = importlib.util.spec_from_loader('permission_timeout', loader)
assert spec is not None
permission_timeout = importlib.util.module_from_spec(spec)
loader.exec_module(permission_timeout)

# ask-hold, the kit's other tool that tells a session what to do when nobody is there: the two texts are compared.
ASK_HOLD = PLUGIN.parent / 'ask-hold' / 'bin' / 'ask-hold'
ask_hold_loader = importlib.machinery.SourceFileLoader('ask_hold', str(ASK_HOLD))
ask_hold_spec = importlib.util.spec_from_loader('ask_hold', ask_hold_loader)
assert ask_hold_spec is not None
ask_hold = importlib.util.module_from_spec(ask_hold_spec)
ask_hold_loader.exec_module(ask_hold)
ASK_HOLD_TEXT = ask_hold.instead('00:00-07:00')

# A main session's input, in the shape a probe logged on 2.1.326 (no agent_id key at all).
MAIN = {'session_id': 's1', 'transcript_path': '/tmp/t.jsonl', 'cwd': '/tmp', 'permission_mode': 'auto',
        'hook_event_name': 'PermissionRequest', 'tool_name': 'Bash', 'tool_input': {'command': 'git push -f'}}
# A question's input, in the shape of Claude Code's AskUserQuestion tool call. The hook never reads its tool_input; the
# probe logged just the tool name, so the rest is the tool's documented input.
QUESTION = dict(MAIN, tool_name='AskUserQuestion',
                tool_input={'questions': [{'question': 'Which colour?', 'header': 'Colour', 'multiSelect': False,
                                           'options': [{'label': 'Red', 'description': 'r'},
                                                       {'label': 'Blue', 'description': 'b'}]}]})
# What Claude Code puts in the hook's environment: 1 in an interactive session, 0 in a `claude -p` run (measured on
# 2.1.326, and for a plugin hook on 2.1.335); the hook acts on exactly 1.
ATTENDED = {'CLAUDE_CODE_SESSION_ATTENDED': '1'}
MESSAGE = ("No answer from the user in 30 minutes, so this permission prompt was answered No for them. Don't do this "
           "step another way either: it waits for the user. The user is probably away: until they write to you again, "
           "put off any other step you expect to need their permission, as each such prompt would wait another 30 "
           "minutes. If you keep a progress file and can write it without a permission prompt, write this step and any "
           "you put off into it; either way, end your final message with them, each with its choices and your "
           "recommendation first. Then go on with work that doesn't depend on them.")
QUESTION_MESSAGE = ("This question call was not answered in full within 30 minutes, so it was closed, and every "
                    "question in it counts as open: an answer picked in it was not passed on to you. "
                    "The user is probably away: don't ask them anything "
                    "more with the question tool until they write to you again. Keep working: where the result can be "
                    "undone, take the most likely reading and say which you took in your final message; where it can't "
                    "be undone, leave that step and do everything that doesn't depend on it. A question reserved for a "
                    "person (a known limitation, dropped scope, a go-live, a push) is never guessed: write it down and "
                    "leave that step. If you keep a progress file and can write it without a permission prompt, write "
                    "the open questions into it; either way, end your final message with them, each with its choices "
                    "and your recommendation first. In that final message, if the call held several questions or a "
                    "multi-select one, say that the user may have answered some of them (their pick did not reach "
                    "you).")
# The span ask-hold's text and the question's message share: what to do while nobody is there, up to the sentence on
# where the open steps or questions are written down (RECORD), which ask-hold's text and both messages word the same
# way but for what they write.
SHARED = r'Keep working: .*?(?= If you keep)'
RECORD = (r'If you keep a progress file and can write it without a permission prompt, write (?P<what>[^.;]+) into it; '
          r'either way, end your final message with them, each with its choices and your recommendation first\.')
# A background subagent's No, given at once: nobody could see the prompt or the question while the hook ran.
BACKGROUND_MESSAGE = ("Nobody could answer this permission prompt, so it was answered No at once: you run in the "
                      "background, where a prompt is shown to nobody until this hook returns. Don't do this step "
                      "another way: it waits for whoever started you. Do everything you can without it, and end your "
                      "final message, the report you hand back, with this step: the exact call (the tool and its "
                      "input) and why your task needs it, so whoever started you can make it. Any other call of yours "
                      "that needs permission is answered the same way: name each one there too.")
BACKGROUND_QUESTION_MESSAGE = (
    "Nobody could answer this question call, so it was closed at once, and every question in it counts as open: you "
    "run in the background, where a question is shown to nobody until this hook returns. Don't ask anything more with "
    "the question tool: each such call is closed the same way. Keep working: where the result can be undone, take the "
    "most likely reading and say which you took in your final message; where it can't be undone, leave that step and "
    "do everything that doesn't depend on it. A question reserved for a person (a known limitation, dropped scope, a "
    "go-live, a push) is never guessed: write it down and leave that step. End your final message, the report you hand "
    "back, with the open questions, each with its choices and your recommendation first, so whoever started you can "
    "ask them.")
# A subagent's meta file in the shapes a probe logged on 2.1.337 (its description, name and ids left out), for a
# subagent started in the background and one started in the foreground. The hook reads requestShape only.
BACKGROUND_META = {'agentType': 'general-purpose', 'isBuiltIn': True, 'launchedWithDefaults': True, 'spawnDepth': 1,
                   'requestShape': 'background', 'requestNonInteractive': True}
FOREGROUND_META = {'agentType': 'general-purpose', 'isBuiltIn': True, 'spawnDepth': 1, 'requestShape': 'foreground',
                   'requestNonInteractive': False}


def sleep_into(slept, out):
    """A fake wait: it records its length, and fails when an answer was already written as the wait starts (an answer
    given before the wait would close the prompt at once)."""
    def sleep(seconds):
        slept.append(seconds)
        assert out.getvalue() == '', 'an answer was written before the wait ended'
    return sleep


def run(data, wait='0', args=('hook',), attended='1'):
    env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_CODE_SESSION_ATTENDED'}
    env['PERMISSION_TIMEOUT_WAIT_S'] = wait
    if attended is not None:
        env['CLAUDE_CODE_SESSION_ATTENDED'] = attended
    text = data if isinstance(data, str) else json.dumps(data)
    return subprocess.run([sys.executable, str(SCRIPT), *args], input=text, capture_output=True, text=True, env=env,
                          timeout=30)


def outcome(data, environ=ATTENDED):
    """The hook run on data with a fake wait: (the waits it slept, its decision or None when it wrote nothing)."""
    slept = []
    out = io.StringIO()
    code = permission_timeout.hook(io.StringIO(json.dumps(data)), out, sleep_into(slept, out), environ)
    assert code == 0, code
    if not out.getvalue():
        return slept, None
    answer = json.loads(out.getvalue())['hookSpecificOutput']
    assert answer['hookEventName'] == 'PermissionRequest', answer
    return slept, answer['decision']


class Session:
    """A temporary folder laid out as Claude Code lays out a session's files (2.1.337): the main session's transcript in
    its project folder, and beside it a folder named for the session whose subagents/ holds each subagent's meta file.
    The session and agent ids are made up."""
    SESSION, AGENT = 's7e2', 'a9f3'

    def __init__(self, test):
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.project = Path(folder.name) / 'projects' / '-w-proj'
        self.project.mkdir(parents=True)
        self.transcript = self.project / f'{self.SESSION}.jsonl'
        self.transcript.write_text('')
        self.subagents = self.project / self.SESSION / 'subagents'

    def input(self, tool='Bash', agent=AGENT):
        """A subagent's hook input: the main session's session_id and transcript_path, and the subagent's agent_id."""
        return dict(QUESTION if tool == 'AskUserQuestion' else MAIN, tool_name=tool, session_id=self.SESSION,
                    transcript_path=str(self.transcript), agent_id=agent, agent_type='general-purpose')

    def meta(self, meta=None, text=None, agent=AGENT, folder=None):
        """Writes a meta file (a dict as JSON, or text or bytes as given) where Claude Code keeps it, or in folder."""
        path = (folder or self.subagents) / f'agent-{agent}.meta.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(meta) if text is None else text
        (path.write_bytes if isinstance(data, bytes) else path.write_text)(data)
        return path


class Hook(unittest.TestCase):
    def test_main_prompt_is_answered_no_at_the_end_of_the_wait(self):
        slept = []
        out = io.StringIO()
        code = permission_timeout.hook(io.StringIO(json.dumps(MAIN)), out, sleep_into(slept, out), ATTENDED)
        self.assertEqual(code, 0)
        self.assertEqual(slept, [permission_timeout.WAIT_S])
        answer = json.loads(out.getvalue())
        self.assertEqual(answer['hookSpecificOutput']['hookEventName'], 'PermissionRequest')
        decision = answer['hookSpecificOutput']['decision']
        self.assertEqual(decision['behavior'], 'deny')  # never allow
        self.assertNotIn('interrupt', decision)  # the turn goes on (probed: a deny without it lets the model go on)
        self.assertEqual(decision['message'], MESSAGE)

    def test_a_question_is_closed_with_its_own_message_at_the_end_of_the_wait(self):
        slept = []
        out = io.StringIO()
        self.assertEqual(permission_timeout.hook(io.StringIO(json.dumps(QUESTION)), out, sleep_into(slept, out),
                                                 ATTENDED), 0)
        self.assertEqual(slept, [permission_timeout.WAIT_S])
        decision = json.loads(out.getvalue())['hookSpecificOutput']['decision']
        self.assertEqual(decision['behavior'], 'deny')  # the probe: a deny closes the dialog and the turn goes on
        self.assertNotIn('interrupt', decision)
        self.assertEqual(decision['message'], QUESTION_MESSAGE)

    def test_the_question_message_holds_ask_holds_span_on_what_to_do(self):
        # Both say what to do when the user is not there; the two paths must not drift apart.
        instead = re.search(SHARED, ASK_HOLD_TEXT).group(0)
        self.assertIn(instead, QUESTION_MESSAGE)
        self.assertIn(instead, permission_timeout.message(1800, 'AskUserQuestion'))

    def test_both_texts_say_a_question_reserved_for_a_person_is_never_guessed(self):
        # Guess only where it can be undone, never on a question reserved for a person: after the sentence on steps
        # that can be undone, in the question's message and in ask-hold's text, the same sentence; and it sits inside
        # the span the test above holds equal.
        sentence = ('A question reserved for a person (a known limitation, dropped scope, a go-live, a push) is never '
                    'guessed: write it down and leave that step.')
        self.assertIn(sentence, ASK_HOLD_TEXT)
        self.assertIn(sentence, permission_timeout.message(1800, 'AskUserQuestion'))
        self.assertNotIn('never guessed', permission_timeout.message(1800, 'Bash'))  # a permission prompt has no guess
        instead = re.search(SHARED, ASK_HOLD_TEXT).group(0)
        self.assertTrue(instead.endswith(sentence), instead)  # the shared span ends with it, after the undo sentence
        self.assertLess(instead.index("leave that step and do everything that doesn't depend on it."),
                        instead.index(sentence))
        self.assertIn(instead, QUESTION_MESSAGE)

    def test_every_text_says_the_user_is_probably_not_there_and_asks_nothing_more_of_them(self):
        # A No at 30 minutes most likely means nobody is there: each further question or prompt would wait its own 30
        # minutes, so both messages say so, as ask-hold's held question does (a guess, said as one: "probably")
        question, prompt = permission_timeout.message(1800, 'AskUserQuestion'), permission_timeout.message(1800, 'Bash')
        self.assertIn("The user is probably away: don't ask them anything more with the question tool until they write "
                      'to you again.', question)
        self.assertIn('The user is probably away: until they write to you again, put off any other step you expect to '
                      'need their permission, as each such prompt would wait another 30 minutes.', prompt)
        self.assertIn('Held by ask-hold: the user is probably asleep (', ASK_HOLD.read_text())
        for text in (question, prompt):
            self.assertNotIn('The user is away', text)

    def test_every_text_writes_to_the_progress_file_only_without_a_prompt_and_always_ends_with_them(self):
        # A session with a progress file must not leave the open steps or questions out of its reply (its reply may be
        # what reaches the user), and a session without one has only the reply. The file only when writing it asks
        # nothing: in a session that asks before its own writes, that write would be a permission prompt of its own,
        # and another 30-minute wait. ask-hold's held question says it in the same sentence, so the texts can't drift.
        texts = {'Bash': permission_timeout.message(1800, 'Bash'),
                 'AskUserQuestion': permission_timeout.message(1800, 'AskUserQuestion'), 'ask-hold': ASK_HOLD_TEXT}
        what = {'Bash': 'this step and any you put off', 'AskUserQuestion': 'the open questions',
                'ask-hold': 'the held questions'}
        for name, text in texts.items():
            with self.subTest(text=name):
                found = re.findall(RECORD, text)
                self.assertEqual(found, [what[name]], text)
                self.assertNotIn('if you keep one', text)
                # and no second sentence about the progress file: an unconditional one would still pass RECORD, which
                # matches only the conditional sentence
                self.assertEqual(text.count('progress file'), 1, text)

    def test_the_question_message_does_not_say_the_call_was_answered_no_or_unanswered(self):
        # A call of several questions can be partly answered (more than half of the calls measured held 2 to 4), and
        # the user's absence is a guess (ask-hold says "probably asleep"). "No answer from the user" would be false for
        # a call whose first question was answered (a Haiku run said that nobody had answered one with a pick made).
        message = permission_timeout.message(1800, 'AskUserQuestion')
        self.assertNotIn('unanswered', message)
        self.assertNotIn('answered No', message)
        self.assertNotIn('No answer from the user', message)
        self.assertTrue(message.startswith('This question call was not answered in full within 30 minutes'), message)
        self.assertIn('every question in it counts as open', message)
        self.assertIn('an answer picked in it was not passed on to you', message)  # probed: the pick is lost
        self.assertIn('probably away', message)
        self.assertNotIn('The user is away', message)

    def test_the_question_message_tells_the_session_to_say_in_its_final_message_that_a_pick_was_lost(self):
        # A call of several questions can be half answered, and the pick is lost (probed):
        # the session must tell the user, in the message the user reads, that they may have to answer again.
        message = permission_timeout.message(1800, 'AskUserQuestion')
        self.assertIn('In that final message, if the call held several questions or a multi-select one, say that the '
                      'user may have answered some of them (their pick did not reach you).', message)
        self.assertLess(message.index('end your final message with them'), message.index('In that final message'))
        self.assertNotIn('may have answered', permission_timeout.message(1800, 'Bash'))  # a prompt has no picks

    def test_the_lost_pick_sentence_is_worded_as_a_condition(self):
        # Every lost pick so far (six runs) was in a two-question call, and a single single-select question's answer is
        # given whole and wins (probed), so after one such question that nobody answered, the session must not tell
        # the user "you may have answered some of them". The hook doesn't read the call's shape, so the condition is in
        # the sentence, which the model reads against its own call: it is no unconditional order.
        message = permission_timeout.message(1800, 'AskUserQuestion')
        sentence = message[message.index('In that final message'):]
        self.assertTrue(sentence.startswith('In that final message, if the call held several questions or a '
                                            'multi-select one, say that'), sentence)
        self.assertNotIn('In that final message, say that', message)
        # the message's lead is the same for every call (it says no pick was passed on, not that one was made)
        self.assertIn('an answer picked in it was not passed on to you', message)
        # and the hook does not read the call's shape: the input's tool_input is never looked at
        self.assertNotIn('tool_input', re.sub(r'(?m)^\s*#.*$', '', SCRIPT.read_text().split('"""', 2)[2]))

    def test_only_the_question_tool_gets_the_question_message(self):
        for tool in ('Bash', 'AskUserQuestionX', 'askuserquestion', None):
            with self.subTest(tool=tool):
                self.assertEqual(permission_timeout.message(1800, tool), MESSAGE)

    def test_an_unattended_question_is_left_alone_too(self):
        slept = []
        out = io.StringIO()
        self.assertEqual(permission_timeout.hook(io.StringIO(json.dumps(QUESTION)), out, sleep_into(slept, out),
                                                 {'CLAUDE_CODE_SESSION_ATTENDED': '0'}), 0)
        self.assertEqual((slept, out.getvalue()), ([], ''))

    def test_the_wait_is_thirty_minutes(self):
        self.assertEqual(permission_timeout.WAIT_S, 1800)

    def test_the_wait_override_reaches_the_sleep_and_the_message(self):
        slept = []
        out = io.StringIO()
        permission_timeout.hook(io.StringIO(json.dumps(MAIN)), out, sleep_into(slept, out),
                                dict(ATTENDED, PERMISSION_TIMEOUT_WAIT_S='60'))
        self.assertEqual(slept, [60])
        message = json.loads(out.getvalue())['hookSpecificOutput']['decision']['message']
        self.assertTrue(message.startswith('No answer from the user in 1 minutes, so '), message)

    def test_only_an_attended_session_gets_the_wait(self):
        # 0 is a `claude -p` run (a headless agent); the rest is a variable that is missing or not the 1 it sends.
        for env in ({'CLAUDE_CODE_SESSION_ATTENDED': '0'}, {}, {'CLAUDE_CODE_SESSION_ATTENDED': ''},
                    {'CLAUDE_CODE_SESSION_ATTENDED': 'true'}, {'CLAUDE_CODE_SESSION_ATTENDED': '1 '},
                    {'CLAUDE_CODE_SESSION_ATTENDED': '01'}):
            with self.subTest(env=env):
                slept = []
                out = io.StringIO()
                self.assertEqual(permission_timeout.hook(io.StringIO(json.dumps(MAIN)), out, sleep_into(slept, out),
                                                         env), 0)
                self.assertEqual((slept, out.getvalue()), ([], ''))

    def test_a_null_or_empty_agent_id_counts_as_the_main_session(self):
        for agent_id in (None, ''):
            with self.subTest(agent_id=agent_id):
                slept = []
                out = io.StringIO()
                permission_timeout.hook(io.StringIO(json.dumps(dict(MAIN, agent_id=agent_id))), out,
                                        sleep_into(slept, out), ATTENDED)
                self.assertEqual(slept, [permission_timeout.WAIT_S])
                self.assertIn('"deny"', out.getvalue())

    def test_an_unreadable_input_is_left_to_the_person(self):
        for text in ('', 'not json', '[1, 2]', '"text"'):
            with self.subTest(text=text):
                slept = []
                out = io.StringIO()
                self.assertEqual(permission_timeout.hook(io.StringIO(text), out, sleep_into(slept, out), ATTENDED), 0)
                self.assertEqual((slept, out.getvalue()), ([], ''))



class Subagents(unittest.TestCase):
    """A subagent's prompt or question, answered by the shape its meta file names: a background one's No at once (its
    dialog is shown to nobody while the hook runs), a foreground one's the main session's (its dialog is shown while the
    hook waits, but in a known limitation: docs/limitations.md), and one whose file can't tell left alone,
    as without the hook."""

    def test_a_background_subagents_prompt_is_answered_no_at_once(self):
        session = Session(self)
        session.meta(BACKGROUND_META)
        slept, decision = outcome(session.input())
        self.assertEqual(slept, [])  # no wait: it would only hide the prompt
        self.assertEqual(decision['behavior'], 'deny')  # never allow
        self.assertNotIn('interrupt', decision)  # the subagent goes on (probed: it got the message and went on)
        self.assertEqual(decision['message'], BACKGROUND_MESSAGE)

    def test_a_background_subagents_question_is_closed_at_once_with_its_own_message(self):
        session = Session(self)
        session.meta(BACKGROUND_META)
        slept, decision = outcome(session.input('AskUserQuestion'))
        self.assertEqual(slept, [])
        self.assertEqual(decision['behavior'], 'deny')
        self.assertNotIn('interrupt', decision)
        self.assertEqual(decision['message'], BACKGROUND_QUESTION_MESSAGE)

    def test_a_foreground_subagents_prompt_or_question_gets_the_main_sessions_wait_and_message(self):
        for tool, message in (('Bash', MESSAGE), ('AskUserQuestion', QUESTION_MESSAGE)):
            with self.subTest(tool=tool):
                session = Session(self)
                session.meta(FOREGROUND_META)
                slept, decision = outcome(session.input(tool))
                self.assertEqual(slept, [permission_timeout.WAIT_S])
                self.assertEqual(decision['behavior'], 'deny')
                self.assertNotIn('interrupt', decision)
                self.assertEqual(decision['message'], message)

    def test_a_subagent_whose_meta_file_is_missing_or_cant_be_opened_is_left_alone(self):
        # The limitations entry rests on this: with no file to tell, the hook returns at once with no answer, a
        # question's too, and the dialog waits for the person as without the hook.
        def no_folder(session):
            pass

        def no_file(session):
            session.subagents.mkdir(parents=True)

        def another_agents_file(session):
            session.meta(BACKGROUND_META, agent='a9f4')

        def a_folder_there(session):
            (session.subagents / f'agent-{Session.AGENT}.meta.json').mkdir(parents=True)

        def a_dangling_link(session):
            session.subagents.mkdir(parents=True)
            (session.subagents / f'agent-{Session.AGENT}.meta.json').symlink_to(session.subagents / 'gone.json')

        def a_link_loop(session):
            session.subagents.mkdir(parents=True)
            path = session.subagents / f'agent-{Session.AGENT}.meta.json'
            path.symlink_to(path)

        for make in (no_folder, no_file, another_agents_file, a_folder_there, a_dangling_link, a_link_loop):
            for tool in ('Bash', 'AskUserQuestion'):
                with self.subTest(case=make.__name__, tool=tool):
                    session = Session(self)
                    make(session)
                    self.assertEqual(outcome(session.input(tool)), ([], None))

    def test_a_meta_file_that_names_no_shape_it_knows_is_left_alone(self):
        texts = ('', 'not json', '{"requestShape": "background"', '[1, 2]', '"background"', 'null', '{}',
                 '{"requestShape": null}', '{"requestShape": "Background"}', '{"requestShape": " background"}',
                 '{"requestShape": "inline"}', '{"requestShape": ["background"]}', '{"requestShape": true}',
                 b'\xff\xfe{"requestShape": "background"}',  # not UTF-8
                 b'{"requestShape": "background", "description": "a\xffb"}')  # a byte not UTF-8 inside a string
        for text in texts:
            for tool in ('Bash', 'AskUserQuestion'):
                with self.subTest(text=text, tool=tool):
                    session = Session(self)
                    session.meta(text=text)
                    self.assertEqual(outcome(session.input(tool)), ([], None))

    def test_the_meta_file_is_read_by_its_key_not_by_its_text(self):
        session = Session(self)
        session.meta(dict(FOREGROUND_META, description='requestShape background', name='background'))
        self.assertEqual(outcome(session.input())[0], [permission_timeout.WAIT_S])
        session = Session(self)
        session.meta({'description': '"requestShape": "background"', 'agentType': 'general-purpose'})
        self.assertEqual(outcome(session.input()), ([], None))

    def test_the_shape_follows_request_shape_when_request_non_interactive_disagrees(self):
        # Claude Code writes requestNonInteractive beside requestShape, and in the probes' files the two agreed (true
        # for every background subagent, false for every foreground one); the hook reads requestShape alone, so a file
        # where they disagree goes by requestShape, both ways
        for meta, wait, message in ((dict(FOREGROUND_META, requestNonInteractive=True), [permission_timeout.WAIT_S],
                                     MESSAGE),
                                    (dict(BACKGROUND_META, requestNonInteractive=False), [], BACKGROUND_MESSAGE)):
            with self.subTest(meta=meta):
                session = Session(self)
                session.meta(meta)
                slept, decision = outcome(session.input())
                self.assertEqual((slept, decision['message']), (wait, message))

    def test_the_meta_path_is_built_from_the_input(self):
        # <folder of transcript_path>/<session_id>/subagents/agent-<agent_id>.meta.json, as 2.1.337 writes it (a probe
        # found the file there in 3 of 3 runs, the transcript_path and session_id being the main session's)
        session = Session(self)
        self.assertEqual(permission_timeout.meta_path(session.input()),
                         str(session.project / 's7e2' / 'subagents' / 'agent-a9f3.meta.json'))
        # a background file anywhere else is not read: another session's, another agent's, a folder up or down (a
        # workflow's agents have theirs in a subfolder)
        for folder in (session.project / 's7e3' / 'subagents', session.project / 's7e2', session.project / 'subagents',
                       session.project, session.subagents / 'workflows' / 'w1'):
            session.meta(BACKGROUND_META, folder=folder)
        session.meta(BACKGROUND_META, agent='a9f4')
        self.assertEqual(outcome(session.input()), ([], None))
        session.meta(BACKGROUND_META)
        self.assertEqual(outcome(session.input())[1]['message'], BACKGROUND_MESSAGE)
        # the session's folder is named by session_id, not by the transcript's file name (Claude Code names the
        # transcript for the session, so they agree in practice): with a transcript named otherwise, the hook still
        # reads the file in the session's folder, and not a foreground decoy where the transcript's name would lead
        renamed = dict(session.input(), transcript_path=str(session.project / 'renamed.jsonl'))
        session.meta(FOREGROUND_META, folder=session.project / 'renamed' / 'subagents')
        self.assertEqual(permission_timeout.meta_path(renamed),
                         str(session.project / 's7e2' / 'subagents' / 'agent-a9f3.meta.json'))
        self.assertEqual(outcome(renamed), ([], {'behavior': 'deny', 'message': BACKGROUND_MESSAGE}))

    def test_an_input_that_lacks_a_part_of_the_path_is_left_alone(self):
        session = Session(self)
        session.meta(BACKGROUND_META)
        # what a path with an empty part, or a part that is no text taken as text, would name: a file there must not be
        # read either. An empty session_id names the project folder's subagents/; a session_id or agent_id of 7 or
        # ['a9f3'] would name a folder or a file of that text; a transcript_path that is empty or no text has no folder,
        # so the path would be relative, read from the working directory, which the test moves to a folder of its own
        session.meta(BACKGROUND_META, folder=session.project / 'subagents')
        for session_id in ('7', 'None'):
            session.meta(BACKGROUND_META, folder=session.project / session_id / 'subagents')
        for agent in ('7', "['a9f3']"):
            session.meta(BACKGROUND_META, agent=agent)
        workdir = session.project.parent / 'workdir'
        session.meta(BACKGROUND_META, folder=workdir / Session.SESSION / 'subagents')
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(workdir)
        for key, value in (('transcript_path', None), ('transcript_path', ''), ('transcript_path', 5),
                           ('session_id', None), ('session_id', ''), ('session_id', 7), ('agent_id', 7),
                           ('agent_id', ['a9f3'])):
            for remove in (False, True) if value is None else (False,):
                with self.subTest(key=key, value=value, removed=remove):
                    data = session.input()
                    if remove:
                        del data[key]
                    else:
                        data[key] = value
                    self.assertEqual(outcome(data), ([], None))

    def test_the_unattended_gate_comes_before_the_meta_file(self):
        # a `claude -p` run, or a variable that is missing: its subagents' prompts are left alone like its own
        for environ in ({'CLAUDE_CODE_SESSION_ATTENDED': '0'}, {}):
            for meta in (BACKGROUND_META, FOREGROUND_META):
                with self.subTest(environ=environ, shape=meta['requestShape']):
                    session = Session(self)
                    session.meta(meta)
                    self.assertEqual(outcome(session.input(), environ), ([], None))

    def test_the_background_texts_send_the_step_back_to_whoever_started_the_subagent(self):
        prompt, question = (permission_timeout.background_message(tool) for tool in ('Bash', 'AskUserQuestion'))
        self.assertEqual((prompt, question), (BACKGROUND_MESSAGE, BACKGROUND_QUESTION_MESSAGE))
        for tool in ('AskUserQuestionX', 'askuserquestion', None):
            self.assertEqual(permission_timeout.background_message(tool), BACKGROUND_MESSAGE)
        for text in (prompt, question):
            with self.subTest(text=text[:40]):
                self.assertTrue(text.startswith('Nobody could answer this '), text)
                self.assertIn('you run in the background, where a ', text)
                self.assertIn(' is shown to nobody until this hook returns.', text)
                self.assertIn('end your final message, the report you hand back, with ', text.replace('End', 'end'))
                self.assertIn('so whoever started you can ', text)
                # no wait was given and nobody is said to be away: the person may well be there, and never saw it
                for words in ('minutes', 'the user', 'away', 'progress file'):
                    self.assertNotIn(words, text)
        self.assertIn('the exact call (the tool and its input) and why your task needs it', prompt)
        self.assertIn("Don't do this step another way", prompt)
        # a question: what to do meanwhile in ask-hold's words, and its questions named with choices and a
        # recommendation
        self.assertIn(re.search(SHARED, ASK_HOLD_TEXT).group(0), question)
        self.assertIn(permission_timeout.KEEP_WORKING, question)
        self.assertIn('the open questions, each with its choices and your recommendation first', question)
        self.assertIn('every question in it counts as open', question)

    def test_background_and_foreground_from_the_command_line(self):
        session = Session(self)
        session.meta(BACKGROUND_META)
        done = run(session.input(), wait='600')  # would time the test out if it waited
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout)['hookSpecificOutput']['decision'],
                         {'behavior': 'deny', 'message': BACKGROUND_MESSAGE})
        session = Session(self)
        session.meta(FOREGROUND_META)
        done = run(session.input())
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertIn('in 0 minutes', json.loads(done.stdout)['hookSpecificOutput']['decision']['message'])
        session = Session(self)
        done = run(session.input(), wait='600')  # no meta file: left alone, at once
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))


class PermissionModes(unittest.TestCase):
    """The input's permission_mode, for each kind of call: the hook answers in auto and bypassPermissions
    alone. Any other value, none, or one that is no text leaves the prompt or question to the person, at once."""
    ANSWERING = ('auto', 'bypassPermissions')
    # the three manual modes (Claude Code's Manual arrives as `default`); `bubble`, which a fork's call names in a
    # Manual session (seen on 2.1.358); `dontAsk`, where Claude Code refuses by itself; a missing one (...); names that
    # are none of these, a later version's among them; and wrong types, lists and an object that hold a mode's name included
    OTHER = ('default', 'acceptEdits', 'plan', 'bubble', 'dontAsk', ..., 'manual', 'Default', 'Auto', ' auto', 'auto ', 'bypass',
             'a-mode-of-a-later-version', '', None, 0, 7, True, [], ['default'], ['auto'], {'default': 1}, {'auto': 1})

    def check(self, data, answered):
        """data with each mode in turn: answered (its waits, its message) in an answering one, no wait and no answer in
        any other."""
        for mode in self.ANSWERING + self.OTHER:
            with self.subTest(tool=data['tool_name'], mode=mode):
                given = {key: value for key, value in data.items() if key != 'permission_mode'}
                if mode is not ...:
                    given['permission_mode'] = mode
                slept, decision = outcome(given)
                if mode in self.ANSWERING:
                    self.assertEqual((slept, decision), (answered[0], {'behavior': 'deny', 'message': answered[1]}))
                else:
                    self.assertEqual((slept, decision), ([], None))

    def test_a_main_sessions_call(self):
        self.check(MAIN, ([permission_timeout.WAIT_S], MESSAGE))
        self.check(QUESTION, ([permission_timeout.WAIT_S], QUESTION_MESSAGE))

    def test_a_background_subagents_call(self):
        session = Session(self)
        session.meta(BACKGROUND_META)
        self.check(session.input(), ([], BACKGROUND_MESSAGE))
        self.check(session.input('AskUserQuestion'), ([], BACKGROUND_QUESTION_MESSAGE))

    def test_a_foreground_subagents_call(self):
        session = Session(self)
        session.meta(FOREGROUND_META)
        self.check(session.input(), ([permission_timeout.WAIT_S], MESSAGE))
        self.check(session.input('AskUserQuestion'), ([permission_timeout.WAIT_S], QUESTION_MESSAGE))

    def test_a_mode_left_to_the_person_from_the_command_line(self):
        unnamed = {key: value for key, value in MAIN.items() if key != 'permission_mode'}
        for data in (*(dict(MAIN, permission_mode=mode) for mode in ('default', 'acceptEdits', 'plan', 'bubble', 'dontAsk')),
                     unnamed):
            with self.subTest(mode=data.get('permission_mode')):
                done = run(data, wait='600')  # would time the test out if it waited
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))


class CommandLine(unittest.TestCase):
    def test_hook_from_the_command_line(self):
        done = run(MAIN)
        self.assertEqual(done.returncode, 0, done.stderr)
        decision = json.loads(done.stdout)['hookSpecificOutput']['decision']
        self.assertEqual(decision['behavior'], 'deny')
        self.assertIn('in 0 minutes', decision['message'])  # the override reaches the message too
        self.assertEqual(done.stderr, '')

    def test_unattended_from_the_command_line(self):
        for attended in ('0', None):  # a `claude -p` run; a variable that is missing
            with self.subTest(attended=attended):
                done = run(MAIN, wait='600', attended=attended)  # would time the test out if it waited
                self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))

    def test_anything_else_prints_usage(self):
        for args in ((), ('status',), ('hook', 'extra')):
            with self.subTest(args=args):
                done = run(MAIN, args=args)
                self.assertEqual(done.returncode, 2)
                self.assertIn('usage: permission-timeout hook', done.stderr)
                self.assertEqual(done.stdout, '')


class PluginWiring(unittest.TestCase):
    """hooks/hooks.json: one PermissionRequest entry for every tool, whose timeout is longer than
    the wait (a hook Claude Code ends at its timeout leaves the prompt open, as if it were not installed), and whose
    command runs the plugin's script."""

    def entry(self):
        hooks = json.loads((PLUGIN / 'hooks' / 'hooks.json').read_text())['hooks']
        self.assertEqual(list(hooks), ['PermissionRequest'])
        [entry] = hooks['PermissionRequest']
        return entry

    def test_the_entry_names_no_tool_and_a_plan_approval_is_left_to_the_person_by_its_mode(self):
        # A plan approval's request names the mode `plan`, whatever mode the session started in (seen on 2.1.358), and
        # entering plan mode asks no permission unless an `ask` rule names it, and then it gets the 30 minutes like any
        # other call: no tool needs to be left out. And a hooks.json that names ExitPlanMode in a matcher makes `/plan` enter plan mode instead of opening its sidebar (Claude
        # Code's hooks page).
        self.assertNotIn('matcher', self.entry())
        self.assertEqual(outcome(dict(MAIN, tool_name='ExitPlanMode', permission_mode='plan')), ([], None))

    def test_the_timeout_is_longer_than_the_wait(self):
        # The wait plus 100 s: the hook prints its answer milliseconds after the wait, so the 100 s cover only a slow
        # start under load.
        [hook] = self.entry()['hooks']
        self.assertEqual(hook['timeout'], permission_timeout.WAIT_S + 100)

    def test_the_command_runs_the_plugins_script(self):
        [hook] = self.entry()['hooks']
        self.assertEqual((hook['type'], hook['command']),
                         ('command', '"${CLAUDE_PLUGIN_ROOT}"/bin/permission-timeout hook'))
        env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN), CLAUDE_CODE_SESSION_ATTENDED='1',
                   PERMISSION_TIMEOUT_WAIT_S='0')
        done = subprocess.run(['sh', '-c', hook['command']], input=json.dumps(MAIN), env=env, capture_output=True,
                              text=True, timeout=30)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout)['hookSpecificOutput']['decision']['message'],
                         MESSAGE.replace('in 30 minutes', 'in 0 minutes').replace('another 30 minutes',
                                                                                 'another 0 minutes'))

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

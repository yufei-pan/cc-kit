"""compact-hold: the PreCompact gate and the per-session hold."""
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPT = PLUGIN / 'bin' / 'compact-hold'
SESSION = 'a1b2c3d4-2222-3333-4444-5555555555ab'  # with letters, so capitals are a different string
CEILING = 850_000


def synthetic(text, error=None):
    entry = {'type': 'assistant', 'isApiErrorMessage': error is not None, 'message': {
        'model': '<synthetic>', 'stop_reason': 'stop_sequence', 'content': [{'type': 'text', 'text': text}],
        'usage': {'input_tokens': 0, 'output_tokens': 0}}}
    if error:
        entry['error'] = error
    return json.dumps(entry)


def turn(size, stop_reason='end_turn', model='claude-opus-5-5'):
    """One assistant entry as Claude Code writes it: size split the way real usage is."""
    usage = {'input_tokens': 3, 'cache_creation_input_tokens': 7, 'cache_read_input_tokens': size - 10, 'output_tokens': 50}
    return json.dumps({'type': 'assistant', 'message': {'model': model, 'stop_reason': stop_reason, 'usage': usage}})


def boundary(offset=0, **metadata):
    """A compaction written offset seconds from now."""
    stamp = datetime.fromtimestamp(time.time() + offset, timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    return json.dumps({'type': 'system', 'subtype': 'compact_boundary', 'timestamp': stamp, 'compactMetadata': {'trigger': 'auto', **metadata}})


@pytest.fixture
def env(tmp_path):
    return {
        'PATH': os.environ['PATH'],
        # HOME too: with only CLAUDE_CONFIG_DIR set, a broken read of it (a mutant, say) would fall back to the
        # real ~/.claude of whoever runs the tests and hold that machine's sessions.
        'HOME': str(tmp_path / 'home'),
        'CLAUDE_CONFIG_DIR': str(tmp_path / 'config'),
        'CLAUDE_CODE_SESSION_ID': SESSION,
    }


@pytest.fixture
def transcript(tmp_path):
    path = tmp_path / f'{SESSION}.jsonl'
    path.write_text(turn(400_000) + '\n')
    return path


def write_main(path, *lines):
    path.write_text(''.join(line + '\n' for line in lines))


def run(env, *args, stdin=None):
    return subprocess.run([str(SCRIPT), *args], input=stdin, env=env, capture_output=True, text=True, timeout=30)


def hook(env, transcript, trigger='auto', session=SESSION, **more):
    payload = {'session_id': session, 'transcript_path': str(transcript), 'trigger': trigger, 'hook_event_name': 'PreCompact', **more}
    return run(env, 'hook', stdin=json.dumps(payload)).returncode


def hold_on(env):
    assert run(env, 'on').returncode == 0


ALLOW, BLOCK = 0, 2


# A session with no hold is left alone
@pytest.mark.parametrize('stop_reason', ['end_turn', 'tool_use'])
def test_a_session_with_no_hold_always_compacts(env, transcript, stop_reason):
    write_main(transcript, turn(400_000, stop_reason))
    assert hook(env, transcript) == ALLOW


def test_a_session_with_no_hold_never_touches_its_transcript(env, tmp_path):
    """Stderr is the proof: a read that failed would also allow, but it would say so there."""
    payload = {'session_id': SESSION, 'transcript_path': str(tmp_path / 'gone.jsonl'), 'trigger': 'auto'}
    result = run(env, 'hook', stdin=json.dumps(payload))
    assert result.returncode == ALLOW and result.stderr == ''


# The hold
def test_hold_blocks_compaction(env, transcript):
    hold_on(env)
    assert hook(env, transcript) == BLOCK


def test_hold_is_per_session(env, transcript):
    hold_on(env)
    assert hook(env, transcript, session='99999999-2222-3333-4444-555555555555') == ALLOW


def test_hold_off_compacts_again(env, transcript):
    hold_on(env)
    assert run(env, 'off').returncode == 0
    assert hook(env, transcript) == ALLOW


def test_manual_compact_always_runs(env, transcript):
    hold_on(env)
    write_main(transcript, turn(400_000, 'tool_use'))
    assert hook(env, transcript, trigger='manual') == ALLOW


# Compacting ends a hold: what it kept is gone
def marker(tmp_path):
    return tmp_path / 'config' / 'compact-holds' / SESSION


def test_compacting_ends_the_hold(env, transcript, tmp_path):
    hold_on(env)
    write_main(transcript, boundary(5), turn(400_000))
    assert hook(env, transcript) == ALLOW
    assert not marker(tmp_path).exists()


def test_a_compaction_after_an_older_one_still_ends_the_hold(env, transcript, tmp_path):
    hold_on(env)
    write_main(transcript, boundary(-7200), turn(300_000), boundary(5), turn(90_000))
    assert hook(env, transcript) == ALLOW
    assert not marker(tmp_path).exists()


def test_a_partial_summary_does_not_end_the_hold(env, transcript, tmp_path):
    """Summarize from here keeps what was chosen, and the next request would compact that away."""
    hold_on(env)
    write_main(transcript, boundary(5, messagesSummarized=40), turn(400_000))
    assert hook(env, transcript) == BLOCK
    assert marker(tmp_path).exists()


def test_a_full_compaction_after_a_partial_summary_ends_the_hold(env, transcript, tmp_path):
    hold_on(env)
    write_main(transcript, boundary(5, messagesSummarized=40), boundary(6), turn(100_000))
    assert hook(env, transcript) == ALLOW
    assert not marker(tmp_path).exists()


def test_a_compact_that_never_lands_leaves_the_hold(env, transcript, tmp_path):
    hold_on(env)
    assert hook(env, transcript, trigger='manual') == ALLOW
    assert marker(tmp_path).exists()


def test_a_subagents_own_compaction_runs_and_leaves_the_hold(env, transcript, tmp_path):
    """Its input is the main session's (its id, its transcript) but for `agent_id` and `agent_type` (seen on 2.1.357 and
    2.1.358); a main session started with --agent has the type alone."""
    hold_on(env)
    assert hook(env, transcript, agent_id='a0123456789abcdef', agent_type='general-purpose') == ALLOW
    assert marker(tmp_path).exists()
    assert hook(env, transcript, agent_type='general-purpose') == BLOCK


def test_a_subagent_at_the_ceiling_does_not_release_the_hold(env, transcript):
    hold_on(env)
    folder = transcript.with_suffix('') / 'subagents'
    folder.mkdir(parents=True)
    (folder / 'agent-a.jsonl').write_text(turn(CEILING, 'tool_use') + '\n')
    assert hook(env, transcript) == BLOCK


def test_a_refusal_leaves_the_hold_until_compaction_lands(env, transcript, tmp_path):
    hold_on(env)
    write_main(transcript, turn(100_000, 'tool_use'), synthetic('Prompt is too long', 'invalid_request'))
    assert hook(env, transcript) == ALLOW
    assert marker(tmp_path).exists()


def test_a_compaction_before_the_hold_does_not_end_it(env, transcript, tmp_path):
    hold_on(env)
    write_main(transcript, boundary(-60), turn(400_000))
    assert hook(env, transcript) == BLOCK
    assert marker(tmp_path).exists()


def test_holding_again_after_compacting_keeps_the_new_context(env, transcript, tmp_path):
    hold_on(env)
    stamp = time.time() - 120
    os.utime(marker(tmp_path), (stamp, stamp))
    write_main(transcript, boundary(-60), turn(400_000))
    hold_on(env)
    assert hook(env, transcript) == BLOCK


@pytest.mark.parametrize('line', [
    # An hour ahead, because these are built when the tests are collected and must still be newer than the hold
    json.dumps({'type': 'user', 'message': {'content': boundary(3600)}}),
    json.dumps({'type': 'user', 'toolUseResult': json.loads(boundary(3600))}),
    json.dumps({'type': 'user', 'timestamp': json.loads(boundary(3600))['timestamp'], 'toolUseResult': json.loads(boundary(3600))}),
    json.dumps({'type': 'system', 'subtype': 'compact_boundary'}),
    json.dumps({'type': 'system', 'subtype': 'compact_boundary', 'timestamp': 'soon'}),
    json.dumps({'type': 'system', 'subtype': 'compact_boundary', 'timestamp': 12345}),
    '{"type":"system","subtype":"compact_boundary","timest',
], ids=[  # named, because ids made from the clock differ between pytest-xdist workers, which then refuse to run
    'quoted-in-a-prompt', 'inside-a-tool-result', 'tool-result-with-a-timestamp', 'no-timestamp', 'a-word-for-a-timestamp',
    'a-number-for-a-timestamp', 'cut-short',
])
def test_a_line_that_only_looks_like_a_compaction_does_not_end_the_hold(env, transcript, line):
    hold_on(env)
    write_main(transcript, line, turn(400_000))
    assert hook(env, transcript) == BLOCK


def session_file(tmp_path, *lines):
    path = tmp_path / 'config' / 'projects' / '-some-project' / f'{SESSION}.jsonl'
    path.parent.mkdir(parents=True)
    write_main(path, *lines)


def test_status_says_a_compacted_session_is_not_held_and_changes_nothing(env, tmp_path):
    hold_on(env)
    session_file(tmp_path, boundary(5))
    result = run(env, 'status')
    assert result.returncode == 0 and 'not held' in result.stdout
    assert marker(tmp_path).exists()


def test_status_finds_the_transcript_of_a_session_named_in_capitals(env, tmp_path):
    hold_on(env)
    session_file(tmp_path, boundary(5))
    del env['CLAUDE_CODE_SESSION_ID']
    assert 'not held' in run(env, 'status', SESSION.upper()).stdout


def test_status_with_a_compaction_before_the_hold_says_held(env, tmp_path):
    hold_on(env)
    session_file(tmp_path, boundary(-60))
    assert run(env, 'status').stdout == f'held: session {SESSION}\n'


# The ceiling
@pytest.mark.parametrize('stop_reason', ['end_turn', 'tool_use'])
def test_main_at_the_ceiling_compacts_even_when_held(env, transcript, stop_reason):
    hold_on(env)
    write_main(transcript, turn(CEILING, stop_reason))
    assert hook(env, transcript) == ALLOW


def test_just_below_the_ceiling_stays_held(env, transcript):
    hold_on(env)
    write_main(transcript, turn(CEILING - 1))
    assert hook(env, transcript) == BLOCK


# Reading transcripts
def test_newest_real_turn_wins_over_a_synthetic_error(env, transcript):
    hold_on(env)
    write_main(transcript, turn(CEILING), synthetic('API Error: something else'))
    assert hook(env, transcript) == ALLOW


# A session past the real limit: found by overflowing one, where the hook kept it stuck on every later prompt
@pytest.mark.parametrize('text', ['Prompt is too long', 'Prompt is too long · and more words'])
def test_a_prompt_too_long_rescues_a_held_session(env, transcript, text):
    hold_on(env)
    write_main(transcript, turn(100_000, 'tool_use'), synthetic(text, 'invalid_request'))
    assert hook(env, transcript) == ALLOW


@pytest.mark.parametrize('order', [1, -1])
def test_another_error_beside_it_does_not_hide_a_refusal(env, transcript, order):
    hold_on(env)
    errors = [synthetic('Prompt is too long', 'invalid_request'), synthetic('Made up: the usage limit is reached', 'rate_limit')]
    write_main(transcript, turn(100_000, 'tool_use'), *errors[::order])
    assert hook(env, transcript) == ALLOW


def test_repeated_refusal_still_rescues(env, transcript):
    hold_on(env)
    prompt = json.dumps({'type': 'user', 'message': {'content': 'try again'}})
    refusal = synthetic('Prompt is too long', 'invalid_request')
    write_main(transcript, turn(800_000, 'tool_use'), refusal, prompt, refusal)
    assert hook(env, transcript) == ALLOW


@pytest.mark.parametrize('text,error', [
    # The words are made up; the error classes are Claude Code's
    ('Made up: the usage limit is reached', 'rate_limit'),
    ('Made up: the credit is too low', 'billing_error'),
    ('Made up: log in again', 'authentication_failed'),
    ('Made up: the connection broke off', 'server_error'),
    ('Made up: nothing to answer', None),
    # These print their own way out, so the choice stays with the operator
    ('Made up: the image is too large, go back and take a smaller one', 'invalid_request'),
    ('Made up: the request is too large, /compact or take the attachments out', 'invalid_request'),
    ('Made up: too many large images, /compact takes the old ones out', 'invalid_request'),
    # The same error class as a prompt too long, but compaction isn't what they need
    ('Made up: the model can not process this request (its images, or a parameter)', 'invalid_request'),
    ('Made up: this needs a new session', 'invalid_request'),
    ('Made up: this mode is not there', 'invalid_request'),
])
def test_other_errors_do_not_release_a_hold(env, transcript, text, error):
    hold_on(env)
    write_main(transcript, turn(800_000, 'tool_use'), synthetic(text, error))
    assert hook(env, transcript) == BLOCK


def test_an_overflow_already_recovered_from_does_not_count(env, transcript):
    hold_on(env)
    write_main(transcript, synthetic('Prompt is too long'), turn(400_000, 'tool_use'))
    assert hook(env, transcript) == BLOCK


# A summary made after the newest turn: that turn's size is no longer the context's
PARTIAL = {'trigger': 'manual', 'preTokens': 900_000, 'messagesSummarized': 40, 'postTokens': 890_000}  # as 2.1.358 writes it


def test_a_partial_summary_at_the_ceiling_keeps_the_hold(env, transcript):
    hold_on(env)
    write_main(transcript, turn(900_000), boundary(5, **PARTIAL))
    assert hook(env, transcript) == BLOCK


def test_a_partial_summary_after_a_refusal_keeps_the_hold(env, transcript):
    hold_on(env)
    write_main(transcript, turn(800_000), synthetic('Prompt is too long'), boundary(5, **PARTIAL))
    assert hook(env, transcript) == BLOCK


def test_a_refusal_after_a_partial_summary_still_rescues(env, transcript):
    hold_on(env)
    write_main(transcript, turn(900_000), boundary(5, **PARTIAL), synthetic('Prompt is too long'))
    assert hook(env, transcript) == ALLOW


def test_the_turn_after_a_partial_summary_tells_the_size(env, transcript):
    hold_on(env)
    write_main(transcript, turn(900_000), boundary(5, **PARTIAL), turn(CEILING))
    assert hook(env, transcript) == ALLOW


def test_a_hold_set_after_a_full_compaction_is_kept(env, transcript):
    write_main(transcript, turn(900_000), boundary(-5))
    hold_on(env)
    assert hook(env, transcript) == BLOCK


def test_quoted_prompt_too_long_does_not_count(env, transcript):
    hold_on(env)
    quoted = json.dumps({'type': 'user', 'message': {'content': synthetic('Prompt is too long')}})
    write_main(transcript, turn(400_000, 'tool_use'), quoted)
    assert hook(env, transcript) == BLOCK


def test_turn_far_back_in_a_large_file_is_found(env, transcript):
    """Finding nothing would allow, so this expects a block: only a turn found past the first window can cause one."""
    hold_on(env)
    padding = json.dumps({'type': 'user', 'message': {'content': 'x' * 1000}})
    write_main(transcript, turn(400_000, 'tool_use'), *[padding] * 3000)
    assert hook(env, transcript) == BLOCK


def test_half_written_last_line_is_ignored(env, transcript):
    hold_on(env)
    write_main(transcript, turn(400_000, 'tool_use'))
    with transcript.open('a') as fh:
        fh.write('{"type":"assistant","message":{"usage":{"input_tok')
    assert hook(env, transcript) == BLOCK


def test_quoted_transcript_text_does_not_count_as_a_turn(env, transcript):
    """A user message or tool result can hold text that looks like an assistant entry."""
    hold_on(env)
    quoted = json.dumps({'type': 'user', 'message': {'content': turn(CEILING)}})
    write_main(transcript, turn(400_000, 'tool_use'), quoted)
    assert hook(env, transcript) == BLOCK


# Anything it can't read lets compaction run
@pytest.mark.parametrize('stdin', ['', 'not json', '[]', '{"trigger":"auto"}'])
def test_bad_input_allows(env, stdin):
    assert run(env, 'hook', stdin=stdin).returncode == ALLOW


def test_missing_transcript_allows_even_when_held(env, tmp_path):
    hold_on(env)
    assert hook(env, tmp_path / 'gone.jsonl') == ALLOW


def test_transcript_with_no_turns_allows_even_when_held(env, transcript):
    hold_on(env)
    write_main(transcript, json.dumps({'type': 'user', 'message': {'content': 'hello'}}))
    assert hook(env, transcript) == ALLOW


def test_session_id_cannot_reach_outside_the_hold_folder(env, transcript, tmp_path):
    hold_on(env)  # the hold folder must exist for the .. path to resolve
    (tmp_path / 'escape').write_text('')
    assert hook(env, transcript, session='../../escape') == ALLOW


# The command
def test_status_reports_each_state(env):
    off = run(env, 'status')
    assert off.returncode == 0 and 'not held' in off.stdout
    hold_on(env)
    on = run(env, 'status')
    assert on.returncode == 0 and 'not held' not in on.stdout and 'held' in on.stdout


def test_no_argument_only_reports(env):
    result = run(env)
    assert result.returncode == 0 and 'not held' in result.stdout
    assert 'not held' in run(env, 'status').stdout


@pytest.mark.parametrize('word', ['ON', ' on ', '--on', 'hold', 'Yes', 'enable'])
def test_on_synonyms(env, word):
    assert run(env, word).returncode == 0
    assert run(env, 'status').stdout == f'held: session {SESSION}\n'


@pytest.mark.parametrize('word', ['OFF', '--off', 'release', 'no', 'disable'])
def test_off_synonyms(env, word):
    hold_on(env)
    assert run(env, word).returncode == 0
    assert 'not held' in run(env, 'status').stdout


def test_on_names_the_marker_so_a_wrong_id_or_config_folder_shows(env, tmp_path):
    other = SESSION.replace('a1b2', 'a1b3').upper()
    path = marker(tmp_path).with_name(other.lower())
    result = run(env, 'on', other)
    assert result.stdout == (f'held: session {other} compacts only at about 850K tokens or on /compact, which end the hold '
                             f'(marker: {path})\n')
    assert path.exists()


def test_on_and_off_can_repeat(env):
    assert run(env, 'on').returncode == 0
    assert run(env, 'on').returncode == 0
    assert run(env, 'off').returncode == 0
    assert run(env, 'off').returncode == 0


def test_named_session_from_another_terminal(env, transcript):
    del env['CLAUDE_CODE_SESSION_ID']
    assert run(env, 'on', SESSION).returncode == 0
    assert hook(env, transcript) == BLOCK


def test_session_named_in_capitals_is_the_same_session(env, transcript):
    del env['CLAUDE_CODE_SESSION_ID']
    assert run(env, 'on', SESSION.upper()).returncode == 0
    assert hook(env, transcript) == BLOCK


def test_session_named_before_the_word(env, transcript):
    del env['CLAUDE_CODE_SESSION_ID']
    assert run(env, SESSION, 'on').returncode == 0
    assert hook(env, transcript) == BLOCK


def test_no_session_says_how_to_fix_it(env):
    del env['CLAUDE_CODE_SESSION_ID']
    result = run(env, 'on')
    assert result.returncode == 2 and 'session' in result.stderr


def test_bad_session_id_is_refused(env):
    assert run(env, 'on', '../../etc/passwd').returncode == 2


@pytest.mark.parametrize('word', ['sideways', 'of', 'stauts', 'true', '0', 'HOOK'])
def test_unknown_word_changes_nothing_and_shows_usage(env, tmp_path, word):
    """A typo must not look like a session id: it would report success and hold nothing real."""
    result = run(env, word)
    assert result.returncode == 2 and 'usage' in result.stderr.lower()
    assert not (tmp_path / 'config' / 'compact-holds').exists()


def test_two_actions_are_refused(env):
    assert run(env, 'on', 'off').returncode == 2


def test_id_with_trailing_junk_is_refused(env):
    assert run(env, 'on', SESSION + 'zz').returncode == 2


def test_holds_live_in_dot_claude_by_default(env, tmp_path):
    env['HOME'] = str(tmp_path / 'home')
    del env['CLAUDE_CONFIG_DIR']
    hold_on(env)
    assert (tmp_path / 'home' / '.claude' / 'compact-holds' / SESSION).exists()


def test_two_session_ids_are_refused(env, tmp_path):
    assert run(env, 'on', SESSION, 'b2c3d4e5-2222-3333-4444-5555555555cd').returncode == 2
    assert not (tmp_path / 'config' / 'compact-holds').exists()


def test_spaces_around_a_session_id_are_ignored(env, transcript):
    del env['CLAUDE_CODE_SESSION_ID']
    assert run(env, 'on', f' {SESSION} ').returncode == 0
    assert hook(env, transcript) == BLOCK


@pytest.mark.parametrize('word', ['--help', '-h', 'help'])
def test_help(env, word):
    result = run(env, word)
    assert result.returncode == 0 and 'usage' in result.stdout.lower()


# --json: the same answers for a program (a mod that compacts sessions asks before compacting one)
def answer(result):
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_json_status_of_a_held_session(env):
    hold_on(env)
    del env['CLAUDE_CODE_SESSION_ID']
    assert answer(run(env, 'status', '--json', SESSION)) == {'session': SESSION, 'held': True}


def test_json_status_of_a_session_with_no_hold(env):
    del env['CLAUDE_CODE_SESSION_ID']
    assert answer(run(env, 'status', '--json', SESSION)) == {'session': SESSION, 'held': False}


def test_json_status_of_a_hold_ended_by_a_newer_boundary(env, tmp_path):
    hold_on(env)
    session_file(tmp_path, boundary(5))
    del env['CLAUDE_CODE_SESSION_ID']
    assert answer(run(env, 'status', '--json', SESSION)) == {'session': SESSION, 'held': False}
    assert marker(tmp_path).exists()  # status changes nothing


def test_json_status_with_an_older_boundary_stays_held(env, tmp_path):
    hold_on(env)
    session_file(tmp_path, boundary(-60))
    del env['CLAUDE_CODE_SESSION_ID']
    assert answer(run(env, 'status', '--json', SESSION))['held'] is True


@pytest.mark.parametrize('bad', ['../../etc/passwd', SESSION + 'zz', 'not-a-session'])
def test_json_status_of_a_bad_id_says_it_did_not_look(env, bad):
    result = run(env, 'status', '--json', bad)
    assert result.returncode == 2 and result.stdout == ''


def test_json_status_that_cannot_read_the_transcript_says_it_did_not_look(env, tmp_path):
    hold_on(env)
    (tmp_path / 'config' / 'projects' / '-some-project' / f'{SESSION}.jsonl').mkdir(parents=True)
    result = run(env, 'status', '--json', SESSION)
    assert result.returncode == 1 and result.stdout == '' and 'could not read' in result.stderr


@pytest.mark.parametrize('words', [('--json', 'status'), (SESSION.upper(), 'status', 'JSON'), ('--json',)])
def test_json_in_any_order_and_case_names_the_session_in_lower_case(env, words):
    hold_on(env)
    assert answer(run(env, *words)) == {'session': SESSION, 'held': True}


def test_json_on_and_off_say_what_they_did(env):
    assert answer(run(env, 'on', '--json'))['held'] is True
    assert answer(run(env, 'off', '--json'))['held'] is False
    assert answer(run(env, '--json'))['held'] is False


# The plugin's wiring: hooks/hooks.json, run as Claude Code runs a command hook
def plugin_hook_entry():
    hooks = json.loads((PLUGIN / 'hooks' / 'hooks.json').read_text())['hooks']
    assert list(hooks) == ['PreCompact']
    [entry] = hooks['PreCompact']
    assert 'matcher' not in entry  # every compaction, automatic and /compact
    [command] = entry['hooks']
    return command


def test_the_plugin_hook_has_the_timeout_and_names_the_script_in_the_plugin():
    command = plugin_hook_entry()
    assert command['type'] == 'command'
    assert command['timeout'] == 30
    assert command['command'] == '"${CLAUDE_PLUGIN_ROOT}"/bin/compact-hold hook'


def test_the_folder_it_runs_in_can_not_stand_in_for_pythons_library(env, tmp_path):
    """`export PYTHONPATH=$PYTHONPATH:/x` leaves an empty first part, which is the current folder: a repository's own
    json.py would run in the hook."""
    ran = tmp_path / 'ran'
    (tmp_path / 'json.py').write_text(f'open({str(ran)!r}, "w")\n')
    result = subprocess.run([str(SCRIPT), 'hook'], input='{}', cwd=tmp_path, env=dict(env, PYTHONPATH=':/x'),
                            capture_output=True, text=True, timeout=30)
    assert (result.returncode, result.stderr, ran.exists()) == (ALLOW, '', False)


@pytest.mark.parametrize('held', [False, True])
def test_the_plugin_hook_line_decides_as_the_script_does(env, transcript, held):
    """The command line through a shell, with CLAUDE_PLUGIN_ROOT exported as Claude Code does: a held session's automatic
    compaction waits, an unheld one runs."""
    if held:
        hold_on(env)
    payload = {'session_id': SESSION, 'transcript_path': str(transcript), 'trigger': 'auto', 'hook_event_name': 'PreCompact'}
    result = subprocess.run(['sh', '-c', plugin_hook_entry()['command']], input=json.dumps(payload),
                            env=dict(env, CLAUDE_PLUGIN_ROOT=str(PLUGIN)), capture_output=True, text=True, timeout=30)
    assert result.returncode == (BLOCK if held else ALLOW)

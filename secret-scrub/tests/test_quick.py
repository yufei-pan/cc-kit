"""The short tests, which the self-test runs before every install: the hook, the write guard, `check`, a run, the list, and the
wiring. The long ones are the scripts beside this file (long.py).

Every key is made up, and every file lies in a home folder of the test's own. The program runs through isolated.py, which
gives it that home: NEVER start bin/claude-scrub here with only $HOME changed, as the program finds the account's home in the
password file and would read the real keys. It runs on /usr/bin/python3, as the launcher does: where that is missing or older
than 3.11 the hook passes every tool result through unmasked and tells the model nothing, so it has to fail here."""
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
PROGRAM = TOOL / 'bin' / 'claude_scrub.py'
PYTHON = '/usr/bin/python3'
TOKEN = 'ghp_' + 'x7Kq' * 9  # a GitHub token's shape, built here: no key's text stands in a file
KEY, OWN = 'qV3' + 'mT8z' * 6 + '1', 'hR5' + 'wB2n' * 6 + '4'  # two keys of no known format: stored values only
MARK = '[REDACTED:' + 'github-token]'


class Quick(unittest.TestCase):
    def setUp(self):
        self.account()

    def account(self, where=None):
        """A new folder of the test's own (in `where`, or in the machine's temporary folder) with a home in it."""
        tmp = tempfile.TemporaryDirectory(dir=where)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.home = self.dir / 'home'
        self.list = self.write('home/.config/claude-scrub/sources', '# nothing to name\n')
        self.write('home/keys/service', KEY + '\n')

    def write(self, name, text):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def tool(self, *args, stdin=None, cwd=None):
        """claude-scrub ARGS... with the made-up home (its lists, less every path outside that home). None of the keys may
        stand in what it prints."""
        done = subprocess.run([PYTHON, '-IS', str(HERE / 'isolated.py'), '--lists', str(PROGRAM), *map(str, args)],
                              input=stdin, capture_output=True, text=True, timeout=120, cwd=cwd,
                              env={'HOME': str(self.home), 'PATH': os.environ['PATH']})
        self.assertNotIn('Traceback', done.stderr, f'claude-scrub needs Python 3.11 or later at {PYTHON}')
        for secret in (TOKEN, KEY, OWN):
            self.assertNotIn(secret, done.stdout + done.stderr)
        return done

    def hook(self, **event):
        """The hook's answer to an event; None when it has none, which passes the result or the call through as it is."""
        done = self.tool('hook', stdin=json.dumps(event))
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        return json.loads(done.stdout)['hookSpecificOutput'] if done.stdout else None

    def run_line(self, done):
        """A run's last line, the record it writes for other programs."""
        return json.loads(done.stdout.splitlines()[-1].removeprefix('claude-scrub pass: '))

    def test_the_hook_masks_a_token_and_a_stored_key_and_keeps_the_rest(self):
        result = {'stdout': f'token: {TOKEN}\nkey={KEY};\nPORT=8080\n', 'stderr': '', 'interrupted': False}
        answer = self.hook(hook_event_name='PostToolUse', tool_name='Bash', tool_response=result)
        self.assertEqual(answer, {'hookEventName': 'PostToolUse', 'updatedToolOutput': {
            'stdout': f'token: {MARK}\nkey=[REDACTED:' 'known:keys/service];\nPORT=8080\n', 'stderr': '', 'interrupted': False}})
        clean = {'stdout': 'PORT=8080\n', 'stderr': '', 'interrupted': False}
        self.assertIsNone(self.hook(hook_event_name='PostToolUse', tool_name='Bash', tool_response=clean))

    def test_what_a_person_answers_to_a_question_stays_as_they_typed_it(self):
        result = {'questions': [{'question': 'Which key?'}], 'answers': {'Which key?': f'{TOKEN} or {KEY}'}}
        for tool in ('AskUserQuestion', 'question'):  # Claude's and opencode's
            self.assertIsNone(self.hook(hook_event_name='PostToolUse', tool_name=tool, tool_response=result))
        answer = self.hook(hook_event_name='PostToolUse', tool_name='mcp__a__question', tool_response=result)
        self.assertEqual(answer['updatedToolOutput']['answers'], {'Which key?': f'{MARK} or [REDACTED:' 'known:keys/service]'})

    def test_a_masked_key_of_many_lines_keeps_the_line_numbers_after_it(self):
        head, tail = ('-----' + w + ' PRIVATE KEY-----' for w in ('BEGIN', 'END'))
        key = '\n'.join([head, 'MIIEvQ' + 'IBADAN' + 'aB3' * 17 + 'x', *['Kd9' * 21 + 'z'] * 3, tail])
        text = f'a: 1\nkey: |\n{key}\nlast: 8\n'
        answer = self.hook(hook_event_name='PostToolUse', tool_name='Read', tool_response={'file': {'content': text}})
        shown = answer['updatedToolOutput']['file']['content']
        self.assertEqual(shown, 'a: 1\nkey: |\n[REDACTED:' 'private-key]' + '\n' * 6 + 'last: 8\n')
        self.assertEqual(shown.splitlines().index('last: 8'), text.splitlines().index('last: 8'))

    def test_a_cloned_repository_says_nothing_of_what_is_masked(self):
        self.write('home/cloned/docker-compose.yml', f'SESSION_TOKEN: {OWN}\nCSRF_TOKEN: tool_result\n')
        self.assertIsNone(self.hook(hook_event_name='PostToolUse', tool_name='Bash', tool_response={'stdout': f'{OWN} tool_result'}))

    def test_a_record_keeps_its_kind_whatever_is_stored(self):
        self.write('home/keys/word', 'tool_result\n')
        block = {'type': 'tool_result', 'role': 'tool_result', 'content': 'a tool_result here'}
        answer = self.hook(hook_event_name='PostToolUse', tool_name='Bash', tool_response=[block])
        self.assertEqual(answer['updatedToolOutput'], [{**block, 'content': 'a [REDACTED:' 'known:keys/word] here'}])

    def test_an_edit_that_would_write_a_marker_into_a_file_is_refused(self):
        def edit(path, old, new):
            return self.hook(hook_event_name='PreToolUse', tool_name='Edit', cwd=str(self.dir),
                             tool_input={'file_path': path, 'old_string': old, 'new_string': new})
        refused = edit('app/.env', 'a', f'TOKEN={MARK}')
        self.assertEqual(refused['permissionDecision'], 'deny')
        self.assertIn('marker', refused['permissionDecisionReason'])
        self.assertIsNone(edit('app/.env', f'TOKEN={MARK}', 'TOKEN=$TOKEN'))  # what is replaced may hold one
        self.assertIsNone(edit(str(TOOL / 'README.md'), 'a', MARK))  # and so may this tool's own files

    def test_check_says_by_its_exit_status_whether_a_file_holds_a_secret(self):
        clean, holds = self.write('clean.txt', 'PORT=8080\n'), self.write('holds.txt', f'a\n{KEY}\nb {TOKEN}\n')
        done = self.tool('check', clean)
        self.assertEqual(done.returncode, 0, done.stdout)
        done = self.tool('check', self.dir)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f'{holds}: 2 hits on lines 2, 3 (github-token 1, known:keys/service 1)\n', done.stdout)
        self.assertEqual(self.tool('check', clean, self.dir / 'gone.txt').returncode, 3)

    def test_a_password_under_its_name_in_json_is_found(self):
        config = {'db': {'user': 'app', 'password': 'Made9' + 'UpPw71xLw'}, 'n': [{'apiKey': 'x7' * 8}], 'token_type': 'x7' * 8, 'pass': 'words only'}
        path = self.write('conf.json', json.dumps(config, indent=2))
        done = self.tool('check', path)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f'{path}: 2 hits on lines 4, 8 (key-value 2)\n', done.stdout)
        shown = self.hook(hook_event_name='PostToolUse', tool_name='mcp__a__b', tool_response=config)['updatedToolOutput']
        mark = '[REDACTED:' 'key-value]'
        self.assertEqual(shown, {**config, 'db': {'user': 'app', 'password': mark}, 'n': [{'apiKey': mark}]})

    def test_a_stored_key_is_found_in_base64_and_named_and_a_short_one_is_not(self):
        self.account('/dev/shm')  # as the next test
        short = 'Kd7' 'mQ2x' 'R9wTb4s'  # 14 characters
        self.write('home/keys/short', short + '\n')

        def texts(key):
            b64 = lambda text: base64.b64encode(text.encode()).decode()
            return [b64('user:' + key), b64(key), b64('x' + key), b64('xy' + key), '  value: ' + b64(key + '\n'),
                    json.dumps({'auths': {'registry.example': {'auth': b64('demo:' + key)}}})]
        for i, text in enumerate(texts(KEY)):
            shown = self.hook(hook_event_name='PostToolUse', tool_name='Bash', tool_response={'stdout': text})
            before, mark, after = shown['updatedToolOutput']['stdout'].partition('[REDACTED:' 'known:keys/service]')
            self.assertTrue(mark and text.startswith(before) and text.endswith(after), text)
            self.assertGreaterEqual(len(text) - len(before + after), len(KEY) * 8 // 6 - 1)  # all but the two characters at its ends
            path = self.write(f'a/{i}.txt', text + '\n')
            done = self.tool('check', path)
            self.assertEqual((done.returncode, done.stdout.splitlines()[0]), (1, f'{path}: 1 hit on line 1 (known:keys/service 1)'))
        session = self.write('home/.claude/projects/p/s.jsonl', ''.join(json.dumps({'text': t}) + '\n' for t in texts(KEY)))
        done = self.tool()
        self.assertEqual((done.returncode, self.run_line(done)['stored']), (0, {'keys/service': {'transcripts': 6}}), done.stdout)
        for line, text in zip(session.read_text().splitlines(), texts(KEY)):
            self.assertRegex(json.loads(line)['text'], r'\[REDACTED:known:keys/service-*\]')
            self.assertEqual(len(json.loads(line)['text']), len(text))
        for text in texts(short):
            self.assertIsNone(self.hook(hook_event_name='PostToolUse', tool_name='Bash', tool_response={'stdout': text}))
        self.assertEqual(self.tool('check', self.write('b/short.txt', '\n'.join(texts(short)))).returncode, 0)

    def test_a_run_masks_stored_sessions_in_place_and_the_next_one_has_nothing_to_do(self):
        self.account('/dev/shm')  # memory: a container's /tmp is on overlayfs, where a stored file is never masked (README.md)
        lines = [{'n': 1, 'text': f'said {TOKEN} and {KEY}'}, {'n': 2, 'text': 'nothing'}]
        session = self.write('home/.claude/projects/p/s.jsonl', ''.join(json.dumps(x) + '\n' for x in lines))
        before = session.stat()
        dry = self.tool('--dry-run')
        self.assertEqual((dry.returncode, session.stat().st_ctime_ns), (0, before.st_ctime_ns), dry.stdout)
        self.assertIn('would rewrite 1, 2 redactions', dry.stdout)
        done = self.tool()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertEqual(self.run_line(done)['stored'], {'keys/service': {'transcripts': 1}})
        text, after = session.read_text(), session.stat()
        self.assertFalse(TOKEN in text or KEY in text)
        self.assertEqual(json.loads(text.splitlines()[1]), lines[1])
        self.assertEqual(re.sub(r'\[REDACTED:[^\]]*\]', lambda m: '#' * len(m[0]), json.loads(text.splitlines()[0])['text']),
                         f'said {"#" * len(TOKEN)} and {"#" * len(KEY)}')
        self.assertEqual((after.st_ino, after.st_size, after.st_mtime_ns), (before.st_ino, before.st_size, before.st_mtime_ns))
        self.assertIn(' rewrote 0, 0 redactions', self.tool().stdout)

    def test_transcripts_on_another_disk_are_masked_there_and_keep_the_new_write_time(self):
        """Each has a link in its old place, which a run passes over: `--paths` with a state of its own cleans where they lie. A
        backup tool tells a changed file by its size and its write time, so it sees the change and copies the
        masked file."""
        self.account('/dev/shm')  # as the test above
        old, files = 1_600_000_000 * 10**9, []
        for name, text in (('a', f'said {TOKEN} and {KEY}'), ('b', f'said {OWN}')):
            path = self.write(f'disk/projects/p/s/subagents/agent-{name}.jsonl', json.dumps({'text': text}) + '\n')
            os.utime(path, ns=(old, old))
            link = self.home / '.claude' / path.relative_to(self.dir / 'disk')
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(path)
            files.append(path)
        holds_two, later = files
        self.assertIn('claude-scrub: read 0 ', self.tool().stdout)

        def there(folder='disk', code=0):
            done = self.tool('--paths', self.dir / folder, '--state', self.dir / 'moved.json')
            self.assertEqual((done.returncode, done.stderr), (code, ''), done.stdout)
            return self.run_line(done)
        self.assertEqual([path.stat().st_mtime_ns for path in files], [old, old])
        run = there()
        self.assertEqual((run['read'], run['why'], run['stored']), (2, 'no state', {'keys/service': {'other': 1}}))
        self.assertFalse(TOKEN in holds_two.read_text() or KEY in holds_two.read_text())
        self.assertGreater(holds_two.stat().st_mtime_ns, old)
        self.assertEqual(later.stat().st_mtime_ns, old)  # nothing to mask in it yet
        self.assertEqual(there()['why'], '')
        self.write('home/keys/later', OWN + '\n')
        run = there()
        self.assertEqual((run['why'], run['stored']), ('keys', {'keys/later': {'other': 1}}))
        self.assertTrue(OWN not in later.read_text() and later.stat().st_mtime_ns > old)
        self.assertEqual(there('away', code=1)['unread'], [f'{self.dir.name}/away'])  # the disk is not there

    def test_the_write_time_follows_the_folder_not_the_flag(self):
        """`--paths` on a session in the agents' own folders is the way out for a key that a run left there. `claude -c` goes on
        with the session whose file was written last, so that one keeps its time; a file anywhere else gets the mask's, which
        a backup sees."""
        self.account('/dev/shm')  # as the tests above
        old, line = 1_600_000_000 * 10**9, json.dumps({'text': f'said {KEY}'}) + '\n'
        own, inside, elsewhere = files = [self.write(name, line) for name in (
            'home/.claude/projects/p/s.jsonl', 'home/.claude/projects/p/t.jsonl', 'other-folder/projects/p/s.jsonl')]
        for path in files:
            os.utime(path, ns=(old, old))
        done = self.tool('--paths', own, elsewhere)
        run = self.run_line(done)
        self.assertEqual((run['paths'], run['stored']), (True, {'keys/service': {'transcripts': 1, 'other': 1}}), done.stdout)
        self.assertEqual(own.stat().st_mtime_ns, old)
        self.assertGreater(elsewhere.stat().st_mtime_ns, old)
        done = self.tool('--paths', 't.jsonl', cwd=inside.parent)  # by a name from inside the folder
        self.assertEqual(self.run_line(done)['stored'], {'keys/service': {'transcripts': 1}}, done.stdout)
        self.assertEqual(inside.stat().st_mtime_ns, old)
        self.assertFalse([path for path in files if KEY in path.read_text()])
        self.assertFalse(self.run_line(self.tool())['paths'])  # the run over the stores

    def test_the_list_adds_a_file_and_a_line_that_finds_none_is_named(self):
        env, shown = self.write('srv/app/.env', f'API_TOKEN={OWN}\n'), {'stdout': f'it is {OWN}'}
        event = {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_response': shown}
        self.assertIsNone(self.hook(**event))
        self.list.write_text(f'config-file {env}\n')
        self.assertEqual(self.hook(**event)['updatedToolOutput'], {'stdout': 'it is [REDACTED:' 'known:app/.env]'})
        self.list.write_text(f'config-file {env}\nsecret-file {self.dir}/gone\n')
        self.assertIsNotNone(self.hook(**event))  # the other line still works
        self.assertIn('\n   secrets from claude-scrub/sources line 2: no such file: put it right or take the line out\n',
                      self.tool('--dry-run').stdout)
        self.assertEqual(self.tool('check', self.write('clean.txt', 'x\n')).returncode, 3)

    def test_a_missing_list_is_named_by_a_run_and_by_check(self):
        self.list.unlink()
        done = self.tool()
        self.assertEqual(self.run_line(done)['unread'], ['claude-scrub/sources'])
        self.assertIn('\n   secrets from claude-scrub/sources: no such file: make it, ', done.stdout)
        done = self.tool('check', self.write('clean.txt', 'x\n'))
        self.assertEqual(done.returncode, 3, done.stdout)
        self.assertIn(f'secrets from {self.list}: not read: no such file: make it, ', done.stdout)

    def test_the_hooks_and_the_unit_start_the_launcher_and_it_starts_the_program_beside_it(self):
        launcher = TOOL / 'bin' / 'claude-scrub'
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertEqual(launcher.read_text().splitlines()[0], f'#!{PYTHON} -IS')
        hooks = json.loads((TOOL / 'hooks' / 'hooks.json').read_text())['hooks']
        self.assertEqual({(event, entry['matcher'], hook['command']) for event, entries in hooks.items() for entry in entries
                          for hook in entry['hooks']},
                         {('PostToolUse', '*', '"${CLAUDE_PLUGIN_ROOT}"/bin/claude-scrub hook'),
                          ('PreToolUse', 'Write|Edit|MultiEdit|NotebookEdit', '"${CLAUDE_PLUGIN_ROOT}"/bin/claude-scrub hook')})
        self.assertIn('\nExecStart=%Y/../bin/claude-scrub\n', (TOOL / 'systemd' / 'claude-scrub.service').read_text())
        # Run with a stand-in beside it, as it takes no made-up home.
        copy = self.write('bin/claude-scrub', launcher.read_text())
        copy.chmod(0o755)
        self.write('bin/claude_scrub.py', 'def run():\n    print(__file__)\n    return 7\n')
        done = subprocess.run([str(copy), 'hook'], capture_output=True, text=True, timeout=60, cwd='/')
        self.assertEqual((done.returncode, done.stdout), (7, f'{self.dir}/bin/claude_scrub.py\n'), done.stderr)


if __name__ == '__main__':
    unittest.main()

#!/usr/bin/env python3
"""Fixture test for claude_scrub.py. Every secret here is randomly generated; the real stores are never touched."""
import atexit, json, os, random, re, shutil, signal, string, subprocess, sys, tempfile, threading, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolated

TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'bin', 'claude_scrub.py')
T = tempfile.mkdtemp(prefix='claude-scrub-test-')
# The tree (~31 MB) goes on any exit: atexit on a normal end or a failure, and SIGTERM (timeout, a scope stop, an
# agent's time limit) and SIGINT become SystemExit so atexit runs then too. The suite's threads are stopped in a
# finally, so none can hold the exit back. Only SIGKILL leaves a tree.
atexit.register(shutil.rmtree, T, True)
for _sig in (signal.SIGTERM, signal.SIGINT):
    signal.signal(_sig, lambda sig, frame: sys.exit(128 + sig))
STOP_EARLY = os.environ.get('CLAUDE_SCRUB_TEST_STOP')  # test_the_tree_goes_on_any_exit's child: 'fail' or 'term'
if STOP_EARLY:
    print(T, flush=True)
P = T + '/proj'
# The tool's folder, derived, so the suite runs from any copy of it.
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Every run of the tool goes through isolated.py: the real key folder and configs are never read.
CMD = [sys.executable, '-I', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'isolated.py'), TOOL]
os.makedirs(P + '/sess/tool-results')
rnd = random.Random(7)
alnum = string.ascii_letters + string.digits


def r(n, chars=alnum, rng=rnd):
    return ''.join(rng.choice(chars) for _ in range(n))


def mixed_value(n=12):
    return 'Zq' + r(n - 3) + '7'


def run(*args, paths=P, state=None, check=True):
    cmd = [*CMD, '--paths', paths, '--secret-file', T + '/known.txt', '--workers', '2']
    p = subprocess.run(cmd + (['--state', state] if state else []) + list(args), capture_output=True, text=True)
    if check:
        assert p.returncode == 0, p.stdout + p.stderr
    return p.stdout


def hook(event):
    p = subprocess.run([*CMD, 'hook'], input=json.dumps(event), capture_output=True, text=True)
    assert p.returncode == 0 and not p.stderr, p.stderr
    return json.loads(p.stdout) if p.stdout.strip() else None


def text(path):
    return open(path, encoding='utf-8', errors='surrogateescape').read()


ant = 'sk-ant-oat01-' + r(60)
gkey = 'AIza' + r(35)
orkey = 'sk-or-v1-' + r(64, '0123456789abcdef')
pw = mixed_value(13)
bare_pw = 'plain words ' + r(6)            # a bare secret with no key prefix
quoted_pw = 'ab"c\\d' + r(8)               # JSON-escaped on disk
quote_only = 'q"uo' + r(10)
backslash_only = 'b\\ack' + r(10)
urlpw = r(12) + '9'
pem = '-----BEGIN OPENSSH PRIVATE KEY-----\n' + '\n'.join(r(64, alnum + '+/') for _ in range(4)) + \
      '\n-----END OPENSSH PRIVATE KEY-----'
img = r(3000, alnum + '+/') + 'AIza' + r(35) + r(500, alnum + '+/')   # random base64 holding an AIza look-alike
sig = 'EqQB' + r(200, alnum + '+/') + 'AIza' + r(35) + '=='
with open(T + '/known.txt', 'w') as f:
    f.write('\n'.join([bare_pw, quoted_pw, quote_only, backslash_only]) + '\n')

lines = [
    {'type': 'user', 'message': {'role': 'user', 'content': f'export ANTHROPIC_API_KEY={ant} and pass {bare_pw}'}},
    {'type': 'assistant', 'message': {'content': [
        {'type': 'thinking', 'thinking': f'the key is {gkey}', 'signature': sig},
        {'type': 'tool_use', 'name': 'Bash',
         'input': {'command': f'curl -u admin:{urlpw} https://x/ && psql postgres://u:{urlpw}@db/x'}}],
        'usage': {'input_tokens': 123456789, 'output_tokens': 5}}},
    {'type': 'user', 'toolUseResult': {'type': 'image', 'file': {'base64': img}}, 'message': {'content': [
        {'type': 'tool_result', 'content': [
            {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': img}},
            {'type': 'text', 'text': f'DB_PASSWORD={pw}\nkey = "{orkey}"\n{pem}\nsecret said {quoted_pw}'}]}]}},
    {'type': 'user', 'message': {'content': 'max_tokens=128000 token_count: 12 password: ******** TOKEN=$(cat f) '
                                            '--token-file /x/y1'}},
    {'type': 'user', 'message': {'content': 'café ✓ \ud83d unpaired surrogate with ' + gkey}},
]
with open(P + '/sess.jsonl', 'w') as f:
    for o in lines:  # JSON.stringify escapes a lone surrogate
        f.write(json.dumps(o, ensure_ascii=False).replace('\ud83d', '\\ud83d') + '\n')
    f.write('{"truncated": "' + ant + '\n')   # an invalid last line, as after a crash
with open(P + '/sess/tool-results/out.txt', 'w') as f:
    f.write(f'token: {orkey}\nhttps://bob:{urlpw}@host\nplain text with no secrets\n')
with open(P + '/meta.json', 'w') as f:
    json.dump({'prompt': f'use password={pw}'}, f, indent=2)
with open(P + '/clean.txt', 'w') as f:
    f.write('nothing secret here\n')
os.symlink(P + '/sess.jsonl', P + '/link.jsonl')     # a link stays a link

# Each line holds one hit that JSON escaping hides from a search of the file's raw bytes.
missed = {'sk-newline': 'sk-' + r(40), 'hf-newline': 'hf_' + r(34), 'pass-newline': mixed_value(),
          'pw-tab': mixed_value(), 'password-tab': mixed_value(), 'known-quote': quote_only,
          'known-backslash': backslash_only}
with open(P + '/miss.jsonl', 'w') as f:
    for line in [f'first line\n{missed["sk-newline"]}', f'x\n{missed["hf-newline"]}',
                 f'user: admin\npass: {missed["pass-newline"]}', f'\tpw={missed["pw-tab"]}',
                 f'password:\t{missed["password-tab"]}', f'known {quote_only} end',
                 f'known {backslash_only} end']:
        f.write(json.dumps({'type': 'user', 'message': {'content': line}}) + '\n')

# Idioms that are easy to miss, and lines that must stay as they are.
caught = {'redis-empty-user': mixed_value(), 'authorization-token': r(40, '0123456789abcdef'),
          'quoted-amp': 'k9#Lm&' + r(6), 'quoted-tail': 'Ab3' + r(5) + '3&MadeUp', 'netrc': mixed_value(),
          'sql': mixed_value(), 'mysql': mixed_value(), 'docker': mixed_value(), 'redis-cli': mixed_value(),
          'mysql-path': mixed_value()}
untouched = ['--- PASS: TestFooBar2 (0.00s)', 'secret = derive_key_v2(seed)', 'mysqldump -u root -p dbname',
             'see https://example.com/path and ' + 'x' * 40, "find / -path '*/mysql' -o -path '*/redis' \\) -prune",
             'patterns: `curl -u user:…`, `https://user:…@host`, `mysql -p…`, `docker login -p …`',
             'docker login --password-stdin registry-p x1234567 <tok']
rules_lines = [f'redis://:{caught["redis-empty-user"]}@cache:6379',
               f'Authorization: token {caught["authorization-token"]}',
               f'password: "{caught["quoted-amp"]}"', f'DB_PASSWORD="{caught["quoted-tail"]}"',
               f'machine git.example login bob password {caught["netrc"]}',
               f"CREATE USER app WITH PASSWORD '{caught['sql']}';",
               f'mysql -h db -u root -p{caught["mysql"]} app', f'docker login -u bob -p {caught["docker"]} reg',
               f'redis-cli -h cache -a {caught["redis-cli"]} ping',
               f'/usr/bin/mysql -uroot -p{caught["mysql-path"]} db'] + untouched
with open(P + '/rules.txt', 'w') as f:
    f.write('\n'.join(rules_lines) + '\n')

# Long runs that made the URL scheme regex quadratic.
with open(P + '/long.jsonl', 'w') as f:
    f.write(json.dumps({'message': {'content': 'a' * 300000}}) + '\n')
with open(P + '/long.txt', 'w') as f:
    f.write('ab1.' * 100000 + '\n')
os.utime(P + '/sess.jsonl', ns=(1_600_000_000 * 10**9, 1_600_000_000 * 10**9))

# A dry run writes nothing.
before = open(P + '/sess.jsonl', 'rb').read()
out = run('--dry-run')
assert 'would rewrite 5' in out and '(dry run: nothing written)' in out, out
assert open(P + '/sess.jsonl', 'rb').read() == before

# CPU time, not wall time: a busy host's scheduler decides the wall clock, and the bound measures this code. The run is
# a child process, so its CPU is the children's rusage (user + system) before and after. A good run takes 0.4 to 1.1 s
# of CPU; 30 s is ~30x that and well under a quadratic regex's minutes.
import resource


def children_cpu():
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_utime + r.ru_stime


t0, c0 = time.time(), children_cpu()
out = run()
took, cpu_took = time.time() - t0, children_cpu() - c0
print(out)
print(f'first run took {took:.1f} s ({cpu_took:.1f} s of CPU)')
assert cpu_took < 30, f'first run took {cpu_took:.1f} s of CPU: a regex went quadratic?'
raw = text(P + '/sess.jsonl')
everything = raw + text(P + '/sess/tool-results/out.txt') + text(P + '/meta.json')
for name, secret in [('ant', ant), ('gkey', gkey), ('orkey', orkey), ('pw', pw), ('bare', bare_pw), ('urlpw', urlpw),
                     ('pem body', pem.split('\n')[2]), ('quoted', json.dumps(quoted_pw)[1:-1])]:
    assert secret not in everything, f'{name} survived'
rows = raw.splitlines()
assert len(rows) == 6, len(rows)
parsed = [json.loads(x) for x in rows[:5]]
assert parsed[1]['message']['content'][0]['signature'] == sig, 'signature touched'
assert parsed[2]['toolUseResult']['file']['base64'] == img, 'Read image touched'
assert parsed[2]['message']['content'][0]['content'][0]['source']['data'] == img, 'image data touched'
assert parsed[1]['message']['usage']['input_tokens'] == 123456789
assert parsed[3]['message']['content'] == lines[3]['message']['content'], 'false positive on line 4'
# Stored files get masks of the secret's own length: the head, a label (the secret's own, else its kind, else s),
# '-' padding and ']'. These two values are too short for their sources' names.
assert '[REDACTED:' + 'known-' in raw and '[REDACTED:' + 'anthropic-key-' in raw
assert len(raw.encode('utf-8', 'surrogateescape')) == len(before), 'the masks changed the length'
assert 'café ✓' in raw and '\\ud83d' in raw, 'unicode / surrogate handling'
assert 'plain text with no secrets' in everything
assert os.stat(P + '/sess.jsonl').st_mtime_ns >= t0 * 10**9 - 10**9, 'masked with --paths: the new write time stays'
assert json.load(open(P + '/meta.json'))['prompt'].startswith('use password=[REDACTED')
assert os.path.islink(P + '/link.jsonl') and os.readlink(P + '/link.jsonl') == P + '/sess.jsonl', 'link replaced'
miss = text(P + '/miss.jsonl')
for name, secret in missed.items():
    assert secret not in miss and json.dumps(secret)[1:-1] not in miss, f'{name} survived'
assert all(json.loads(x) for x in miss.splitlines())
rules_out = text(P + '/rules.txt')
for name, secret in caught.items():
    assert secret not in rules_out, f'{name} survived'
assert 'MadeUp' not in rules_out, 'quoted value cut at &'
for line in untouched:
    assert line in rules_out.splitlines(), f'false positive: {line}'
assert not [n for _, _, ns in os.walk(T) for n in ns if n.endswith('.scrub-tmp')]
assert 'rewrote 0' in run(), 'a second run changed files again'

# Incremental: only files whose ctime is past the last run's start (less the slack) are read.
state = T + '/state.json'
time.sleep(2.5)                          # get every fixture file out of the slack window
assert 'read 8 all files' in run(state=state)
time.sleep(2.5)
with open(P + '/sess.jsonl', 'a') as f:
    f.write(json.dumps({'type': 'user', 'message': {'content': f'new GITHUB_TOKEN=ghp_{r(36)}'}}) + '\n')
out = run(state=state)
assert 'read 1 files changed since the last run; rewrote 1' in out, out
assert 'ghp_' not in text(P + '/sess.jsonl').splitlines()[-1]
time.sleep(2.5)
out = run(state=state)                   # our own rewrite gave sess.jsonl a new ctime: read once more, found clean
assert 'read 1 files changed since the last run; rewrote 0' in out, out
time.sleep(2.5)
assert 'read 0 files changed' in run(state=state), 'nothing changed, yet files were read'
with open(T + '/known2.txt', 'w') as f:
    f.write('another-' + r(12) + '\n')
assert 'read 8 all files' in run('--secret-file', T + '/known2.txt', state=state), 'a new secret started no key search'

# A file a running command holds open (here writing at its own offset) is left alone until it is closed.
H = T + '/held'
os.makedirs(H)
held_secret = 'ghp_' + r(36)
with open(H + '/task.output', 'w') as f:
    f.write(f'step 1 GITHUB_TOKEN={held_secret}\n')
held = open(H + '/task.output', 'r+')
held.seek(0, 2)
out = run(paths=H)
assert 'busy' in out and held_secret in text(H + '/task.output'), out
held.write('step 2 done\n')
held.close()
run(paths=H)
assert held_secret not in text(H + '/task.output') and 'step 2 done' in text(H + '/task.output')

# A file a long-lived writer holds open, appending (O_APPEND), is left alone while it is held (no write without the
# lease) and masked in place by the run after it is closed: same inode, never shorter, the writer's lines intact, a
# half-written last line left as the writer finished it.
A = T + '/append'
os.makedirs(A)
ap_secrets = ['ghp_' + r(36) for _ in range(3)]
jp = 'これは試験用の長い文です。'
with open(A + '/live.log', 'w') as f:
    f.write(f'{jp} one GITHUB_TOKEN={ap_secrets[0]}\n{jp} two {ap_secrets[1]} end\n')
    f.write(f'partial {ap_secrets[2][:20]}')  # a line still being written
ino = os.stat(A + '/live.log').st_ino
writer = open(A + '/live.log', 'a', encoding='utf-8')
stop, sizes = threading.Event(), []


def keep_appending():
    i = 0
    while not stop.is_set():
        writer.write(f'appended {i}\n')
        writer.flush()
        sizes.append(os.path.getsize(A + '/live.log'))
        i += 1
        time.sleep(0.002)


wt = threading.Thread(target=keep_appending)
wt.start()
try:
    time.sleep(0.05)
    if STOP_EARLY == 'fail':
        raise AssertionError('made to fail while the appender runs')
    if STOP_EARLY == 'term':
        os.kill(os.getpid(), signal.SIGTERM)
    held_out = run(paths=A)
    held_body = open(A + '/live.log', encoding='utf-8').read()
finally:
    stop.set()
    wt.join()
writer.write(ap_secrets[2][20:] + '\n')
writer.close()
assert 'busy: ' + A + '/live.log' in held_out and ap_secrets[0] in held_body and ap_secrets[1] in held_body, held_out
out = run(paths=A)
body = open(A + '/live.log', encoding='utf-8').read()
assert 'changed=1' in out, out
assert os.stat(A + '/live.log').st_ino == ino, 'renamed'
assert sizes == sorted(sizes), 'the file shrank while the writer appended'
assert ap_secrets[0] not in body and ap_secrets[1] not in body and f'{jp} one GITHUB_TOKEN=[REDACTED' in body
assert f'{jp} two [REDACTED' in body and ' end\n' in body, 'masking moved the text around it'
appended = [int(n) for n in re.findall(r'appended (\d+)\n', body)]  # the first one joins the half-written line
assert appended and appended == list(range(len(appended))) == list(range(len(sizes))), 'appended lines damaged'
assert ('partial ' + ap_secrets[2][:20] + 'appended 0\n') in body, 'a half-written line was touched'
time.sleep(2.5)
run(paths=A)
assert ap_secrets[2] not in open(A + '/live.log', encoding='utf-8').read(), 'the completed line was not masked later'

# The dry run's sample context never shows a secret-shaped word no rule caught.
M = T + '/mask'
os.makedirs(M)
with open(M + '/m.txt', 'w') as f:
    f.write(f'run --pin Abc12345xyz password={mixed_value()}\n')
out = run('--dry-run', paths=M)
assert 'key-value' in out and 'Abc12345xyz' not in out, out

# The race (a big transcript a writer keeps appending to while it is rewritten loses no line and ends clean) is
# test_race_strict, at the end, with Node writers too.

# The hook: tool results come back redacted, with the same shape; writes of a marker are refused.
key = 'ghp_' + r(36)
bash = {'stdout': f'GITHUB_TOKEN={key}\nok', 'stderr': '', 'interrupted': False, 'isImage': False,
        'noOutputExpected': False}
got = hook({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_response': bash})
new = got['hookSpecificOutput']['updatedToolOutput']
assert got['hookSpecificOutput']['hookEventName'] == 'PostToolUse' and set(new) == set(bash)
assert key not in new['stdout'] and '[REDACTED:github-token]' in new['stdout'] and new['stdout'].endswith('\nok')
assert hook({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash',
             'tool_response': dict(bash, stdout='nothing here')}) is None
assert hook({'hook_event_name': 'PostToolUse', 'tool_name': 'Read',
             'tool_response': {'type': 'image', 'file': {'base64': img, 'type': 'image/png'}}}) is None
got = hook({'hook_event_name': 'PostToolUse', 'tool_name': 'mcp__x__y', 'tool_response': f'key {key}'})
assert key not in got['hookSpecificOutput']['updatedToolOutput']
marker = 'token = [REDACTED:known:MadeUp/config.toml]'
got = hook({'hook_event_name': 'PreToolUse', 'tool_name': 'Write',
            'tool_input': {'file_path': '/tmp/x/config.toml', 'content': marker}})
assert got['hookSpecificOutput']['permissionDecision'] == 'deny'
assert hook({'hook_event_name': 'PreToolUse', 'tool_name': 'Write',
             'tool_input': {'file_path': os.path.join(REPO_DIR, 'README.md'), 'content': marker}}) is None
assert hook({'hook_event_name': 'PreToolUse', 'tool_name': 'Edit',
             'tool_input': {'file_path': '/tmp/x/config.toml', 'old_string': marker, 'new_string': 'x'}}) is None
got = hook({'hook_event_name': 'PreToolUse', 'tool_name': 'MultiEdit', 'tool_input': {
    'file_path': '/tmp/x/c.toml', 'edits': [{'old_string': 'a', 'new_string': marker}]}})
assert got['hookSpecificOutput']['permissionDecision'] == 'deny'
assert hook({'hook_event_name': 'PreToolUse', 'tool_name': 'Bash', 'tool_input': {'command': marker}}) is None
p = subprocess.run([*CMD, 'hook'], input='not json', capture_output=True, text=True)
assert p.returncode == 0 and not p.stdout, 'a bad event must pass through'

# The module in-process, for the database and store tests. No real source is read and nothing real is written.
import importlib.util
spec = importlib.util.spec_from_file_location('claude_scrub', TOOL)
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)
cs.SOURCES, cs.TARGETS, cs.STATE = {}, [T + '/no-targets'], T + '/no-state.json'
cs.KNOWN, cs.RULES = {}, cs.compile_rules({})

# --- opencode's SQLite database: rows redacted through SQLite, logins untouched, a row rewritten meanwhile left alone
import collections, sqlite3
oc = T + '/oc'
os.makedirs(oc)
dbp = oc + '/opencode.db'
ghp1, ghp2, credval = ('ghp_' + r(36) for _ in range(3))
data_url = 'data:image/png;base64,' + r(500, alnum + '+/') + 'AIza' + r(35)
conn = sqlite3.connect(dbp)
conn.execute('PRAGMA journal_mode=WAL')
conn.execute('create table part (id text primary key, message_id text, session_id text, time_created integer, '
             'time_updated integer, data text not null)')
conn.execute('create table todo (session_id text, content text, status text, priority text, position integer, '
             'time_created integer, time_updated integer)')
conn.execute('create table credential (id text, integration_id text, label text, value text, connector_id text, '
             'method_id text, active integer, time_created integer, time_updated integer)')
conn.execute('create table session_share (session_id text, id text, secret text, url text, time_created integer, '
             'time_updated integer)')
rows = {'p1': {'type': 'tool', 'tool': 'bash', 'callID': 'c', 'state': {'status': 'completed', 'input': {'command': 'x'},
                                                                       'output': f'token {ghp1}', 'metadata': {}}},
        'p2': {'type': 'file', 'mime': 'image/png', 'url': data_url, 'filename': 'a.png'},
        'p3': {'type': 'text', 'text': 'nothing here'},
        'p4': {'type': 'text', 'text': f'later {ghp2}'}}
for k, v in rows.items():
    conn.execute('insert into part values (?, "m", "s", 1, 1, ?)', (k, json.dumps(v)))
conn.execute('insert into todo values ("s", ?, "pending", "high", 0, 1, 1)', (f'use GITHUB_TOKEN={ghp1}',))
conn.execute('insert into credential values ("c", "i", "l", ?, "x", "m", 1, 1, 1)', (json.dumps({'key': credval}),))
conn.execute('insert into session_share values ("s", "x", ?, "u", 1, 1)', (credval,))
conn.commit()
conn.close()


def dbrows():
    with sqlite3.connect(dbp) as c:
        return ({k: json.loads(v) for k, v in c.execute('select id, data from part')},
                c.execute('select content from todo').fetchone()[0],
                c.execute('select value from credential').fetchone()[0], c.execute('select secret from session_share').fetchone()[0])


before = dbrows()
out = subprocess.run([*CMD, '--paths', oc, '--dry-run', '--workers', '2'], capture_output=True,
                     text=True, check=True).stdout
assert 'part.data' in out and 'rows=2' in out and 'todo.content' in out, out
assert dbrows() == before, 'dry run wrote to the database'
changes = cs.db_scan(dbp, cs.Stats(), collections.Counter())
assert sorted((t, c) for t, c, *_ in changes) == [('part', 'data'), ('part', 'data'), ('todo', 'content')]
with sqlite3.connect(dbp) as c:  # opencode rewrites p4 between our scan and our update
    c.execute('update part set data = ? where id = "p4"', (json.dumps({'type': 'text', 'text': f'later still {ghp2}'}),))
assert cs.db_apply(dbp, changes) == (2, 1), 'the row rewritten meanwhile must be skipped, the others written'
assert cs.db_checkpoint(dbp) and os.path.getsize(dbp + '-wal') == 0, 'checkpoint did not empty the WAL'
parts, todo, cred, share = dbrows()
assert ghp1 not in json.dumps(parts['p1']) and ghp1 not in todo and '[REDACTED:github-token]' in todo
assert ghp2 in json.dumps(parts['p4']), 'a row rewritten meanwhile was overwritten'
assert parts['p2']['url'] == data_url and parts['p3'] == rows['p3'], 'image data or a clean row touched'
assert json.loads(cred)['key'] == credval and share == credval, 'credentials touched'
out = subprocess.run([*CMD, '--paths', oc, '--workers', '2'], capture_output=True, text=True,
                     check=True).stdout
assert 'rows rewritten=1' in out and ghp2 not in json.dumps(dbrows()[0]['p4']), out

# --- pi sessions: thinkingSignature, encrypted reasoning and image data are never touched
pid = T + '/pi'
os.makedirs(pid)
sigpi = r(300, alnum + '+/') + 'AIza' + r(35)
enc = 'gAAAAA' + r(200) + 'AIza' + r(35)
pi_lines = [
    {'type': 'message', 'message': {'role': 'assistant', 'content': [
        {'type': 'thinking', 'thinking': f'use {ghp1}', 'thinkingSignature': sigpi},
        {'type': 'reasoning', 'encrypted_content': enc, 'encryptedContent': enc},
        {'type': 'toolCall', 'name': 'bash', 'arguments': {'command': f'curl -H "Authorization: Bearer {ghp1}"'}}]}},
    {'type': 'message', 'message': {'role': 'toolResult', 'toolName': 'read', 'isError': False, 'content': [
        {'type': 'image', 'data': img, 'mimeType': 'image/png'}, {'type': 'text', 'text': f'GITHUB_TOKEN={ghp2}'}]}},
]
with open(pid + '/s.jsonl', 'w') as f:
    f.writelines(json.dumps(o) + '\n' for o in pi_lines)
subprocess.run([*CMD, '--paths', pid, '--workers', '2'], capture_output=True, check=True)
got = [json.loads(x) for x in open(pid + '/s.jsonl')]
blocks = got[0]['message']['content']
assert blocks[0]['thinkingSignature'] == sigpi and blocks[1]['encrypted_content'] == enc == blocks[1]['encryptedContent']
assert got[1]['message']['content'][0]['data'] == img, 'pi image data touched'
assert ghp1 not in json.dumps(got) and ghp2 not in json.dumps(got)

# --- PreToolUse is tolerant of opencode's and pi's tool and key names
M = '[REDACTED:github-token]'


def denied(tool, ti):
    ev = {'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': ti}
    return 'deny' in subprocess.run([*CMD, 'hook'], input=json.dumps(ev), capture_output=True,
                                    text=True, cwd='/').stdout  # not in the repo, whose files may hold markers



def denied_cwd(tool, ti, cwd):
    ev = {'hook_event_name': 'PreToolUse', 'tool_name': tool, 'tool_input': ti, 'cwd': cwd}
    return 'deny' in subprocess.run([*CMD, 'hook'], input=json.dumps(ev), capture_output=True,
                                    text=True, cwd='/').stdout


assert denied('edit', {'filePath': '/tmp/x', 'oldString': 'a', 'newString': M})            # opencode edit
assert not denied('edit', {'filePath': '/tmp/x', 'oldString': M, 'newString': 'b'})
assert denied('write', {'path': '/tmp/x', 'content': M})                                     # pi write
assert not denied('edit', {'path': '/tmp/x', 'edits': [{'oldText': M, 'newText': 'b'}]})     # pi edit
assert denied('edit', {'path': '/tmp/x', 'edits': [{'oldText': 'a', 'newText': M}]})
assert denied('WRITE', {'file_path': '/tmp/x', 'content': M})                                # any case
assert denied('apply_patch', {'input': '*** Begin Patch\n*** Update File: x\n+key = ' + M + '\n*** End Patch'})
assert not denied('apply_patch', {'input': '-key = ' + M + '\n+key = "$(cat f)"'})
assert not denied('patch', '--- a/x\n+++ b/' + M)                                            # a header, not text
assert not denied('bash', {'command': 'echo ' + M})                                          # not a write tool

# --- VACUUM leaves no old copy of a redacted secret anywhere in opencode.db or its WAL
rd = T + '/residue'
os.makedirs(rd)
rdb = rd + '/opencode.db'
rtok = 'ghp_' + r(36)
c = sqlite3.connect(rdb)
c.execute('PRAGMA journal_mode=WAL')
c.execute('create table part (id text primary key, message_id text, session_id text, time_created integer, '
          'time_updated integer, data text not null)')
c.execute('insert into part values ("p1","m","s",1,1,?)', (json.dumps({'type': 'tool', 'state': {'status': 'pending'}}),))
c.commit()
streamed = ''
for i in range(4):  # a tool part rewritten as its output streams in: old versions linger in freed pages
    streamed += f'line {i} GITHUB_TOKEN={rtok}\n' + 'x' * 6000 + '\n'
    c.execute('update part set data=? where id="p1"', (json.dumps({'type': 'tool', 'state': {'status': 'running',
                                                                                            'output': streamed}}),))
    c.commit()
c.execute('PRAGMA wal_checkpoint(TRUNCATE)')
c.close()
raw_copies = lambda: sum(open(os.path.join(rd, f), 'rb').read().count(rtok.encode()) for f in os.listdir(rd))
assert raw_copies() > 1, 'fixture should leave old copies in freed pages'
out = subprocess.run([*CMD, '--paths', rd, '--workers', '2'], capture_output=True, text=True,
                     check=True).stdout
assert 'VACUUM took' in out and raw_copies() == 0, (out, raw_copies())
with sqlite3.connect(rdb) as c:
    assert c.execute('pragma integrity_check').fetchone()[0] == 'ok'

# --- A checkpoint held back by an opencode reader never makes opencode's writes fail
cb = T + '/ckpt'
os.makedirs(cb)
cdb = cb + '/opencode.db'
c = sqlite3.connect(cdb, isolation_level=None)
c.execute('PRAGMA journal_mode=WAL')
c.execute('create table part (id text primary key, message_id text, session_id text, time_created integer, '
          'time_updated integer, data text not null)')
c.execute('insert into part values ("p1","m","s",1,1,?)', (json.dumps({'type': 'text', 'text': f'tok {ghp1}'}),))
c.close()
reader = sqlite3.connect(cdb, isolation_level=None, check_same_thread=False)
reader.execute('BEGIN')
reader.execute('select count(*) from part').fetchone()  # an old snapshot, as a running opencode holds one
scrubber = subprocess.Popen([*CMD, '--paths', cb, '--state', T + '/ckpt.state', '--workers', '1'],
                            stdout=subprocess.PIPE, text=True)
time.sleep(0.5)
w = sqlite3.connect(cdb, isolation_level=None)
w.execute('PRAGMA busy_timeout=5000')  # what opencode sets
waits = []
for i in range(10):  # opencode keeps writing all through our run
    t0 = time.monotonic()
    w.execute('insert into part values (?, "m", "s", 1, 1, ?)', (f'n{i}', json.dumps({'type': 'text', 'text': 'new'})))
    waits.append(time.monotonic() - t0)
    time.sleep(0.2)
out = scrubber.communicate()[0]
assert max(waits) < 2.5, f'opencode waited {max(waits):.1f} s on a write'
assert 'busy: checkpoint held' in out or 'busy: vacuum held' in out, out
reader.execute('COMMIT')
reader.close()
w.close()
time.sleep(2.5)
out = subprocess.run([*CMD, '--paths', cb, '--state', T + '/ckpt.state', '--workers', '1'],
                     capture_output=True, text=True, check=True).stdout
assert 'not done' not in out and (not os.path.exists(cdb + '-wal') or os.path.getsize(cdb + '-wal') == 0), out
assert sum(open(os.path.join(cb, f), 'rb').read().count(ghp1.encode()) for f in os.listdir(cb)) == 0

# --- Session instructions are never rewritten
assert not [t for t, _ in cs.DB_COLUMNS if t.startswith('instruction')]

# --- Only a string that is wholly a data URL is skipped
hook_tok = 'ghp_' + r(36)


def post(resp, **extra):
    ev = {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_input': {}, 'tool_response': resp, **extra}
    o = subprocess.run([*CMD, 'hook'], input=json.dumps(ev), capture_output=True, text=True).stdout
    return json.loads(o)['hookSpecificOutput']['updatedToolOutput'] if o.strip() else None


got = post({'stdout': 'data:image/png;base64,iVBORw0KGgo=\nGITHUB_TOKEN=' + hook_tok, 'stderr': ''})
assert got and hook_tok not in got['stdout'], 'a data: prefix let a token through'
assert post({'stdout': 'data:image/png;base64,' + r(400, alnum + '+/') + 'AIza' + r(35) + '==', 'stderr': ''}) is None

# --- A JSON thinkingSignature (pi's openai-responses reasoning item) is redacted inside, its
# encrypted part and an opaque signature are not
sig_item = json.dumps({'type': 'reasoning', 'id': 'rs_1', 'summary': [{'type': 'summary_text', 'text': f'use {hook_tok}'}],
                       'encrypted_content': enc}, separators=(',', ':'))
sigd = T + '/pisig'
os.makedirs(sigd)
with open(sigd + '/s.jsonl', 'w') as f:
    f.write(json.dumps({'type': 'message', 'message': {'role': 'assistant', 'content': [
        {'type': 'thinking', 'thinking': 'x', 'thinkingSignature': sig_item},
        {'type': 'thinking', 'thinking': 'y', 'thinkingSignature': sigpi}]}}) + '\n')
subprocess.run([*CMD, '--paths', sigd, '--workers', '1'], capture_output=True, check=True)
b0, b1 = json.loads(open(sigd + '/s.jsonl').read())['message']['content']
inner = json.loads(b0['thinkingSignature'])
assert hook_tok not in b0['thinkingSignature'] and inner['encrypted_content'] == enc and inner['id'] == 'rs_1'
assert b1['thinkingSignature'] == sigpi, 'an opaque signature was touched'

# --- A text repeated in one result (opencode's content and output) is redacted, both copies
big = (f'GITHUB_TOKEN={hook_tok}\n' + 'ordinary build output line\n' * 2000)
got = post({'content': big, 'output': big})
assert got and got['content'] == got['output'] and hook_tok not in got['content']

# --- A relative edit path resolves against the session's folder, so the repo exemption holds
assert not denied_cwd('edit', {'filePath': 'tests/x.txt', 'oldString': 'a', 'newString': M}, REPO_DIR)
assert denied_cwd('edit', {'filePath': 'x.txt', 'oldString': 'a', 'newString': M}, '/tmp')

# --- The new stores have names; opencode mints its server password, so it rotates
assert cs.store_of('/tmp/pi-bash-1a2b.log') == cs.store_of('/tmp/pi-subagents-0/x/tasks/t.output') == 'pi-tmp'
assert cs.store_of(cs.HOME + '/.local/state/opencode/prompt-history.jsonl') == 'opencode-state'
assert {cs.HOME + '/.config/opencode/service.json', cs.HOME + '/.local/state/opencode/service.json'} <= cs.ROTATING

# A secret store inside a scrubbed folder is never rewritten: here the --secret-file itself.
before_known = open(T + '/known.txt', 'rb').read()
cmd = [*CMD, '--paths', T, '--secret-file', T + '/known.txt', '--workers', '2']
subprocess.run(cmd, capture_output=True, text=True, check=True)
assert open(T + '/known.txt', 'rb').read() == before_known, 'a secret store was rewritten'

# housekeepd's config: a push topic and a table of tokens whose keys don't say they're secret. Harvested in-process.
import importlib.util
spec = importlib.util.spec_from_file_location('scrub_under_test', TOOL)
under_test = importlib.util.module_from_spec(spec)
spec.loader.exec_module(under_test)
under_test.SOURCES = {}  # no real source is read, whatever a test sets next
SCANNED_MAX, under_test.SCANNED_MAX = under_test.SCANNED_MAX, 0  # nothing is remembered: a test that times a scan times a scan


def find_spans(text, st):  # (start, end) of every span scan() finds
    return [(a, b) for a, b, _, _ in under_test.scan(text, st)]


def test_one_value_clears_every_source():
    # The source lists are one value: clearing it leaves no source to read, so a driver can't miss one. Checked before
    # any harvest: with another value in place a harvest would read the real sources.
    assert under_test.SOURCES == {}
    fresh = isolated.load(TOOL, '/home/me')  # loading reads no source; nothing of it is called
    assert set(fresh.SOURCES) == {'bare', 'structured', 'housekeepd', 'claude_configs', 'opencode_db', 'pi_models', 'list'}, \
        sorted(fresh.SOURCES)
    # opencode's server password files are read as configs
    assert {'/home/me/.config/opencode/service.json', '/home/me/.local/state/opencode/service.json'} <= set(fresh.SOURCES['structured'])
    seen, watching = [], [True]
    sys.addaudithook(lambda ev, a: watching[0] and ev in ('open', 'glob.glob', 'os.scandir', 'os.listdir',
                                                         'sqlite3.connect') and seen.append(ev))
    try:
        assert under_test.harvest([]) == ({}, {}, [], set())
    finally:
        watching[0] = False
    assert seen == [], seen  # nothing opened, globbed, walked or connected to


test_one_value_clears_every_source()


def test_the_rotating_and_partly_rotating_sets_hold_the_real_stores():
    # Both sets pinned whole. A store dropped from ROTATING would count as hand-kept, so each refresh of its login would
    # start a key search; one dropped from PARTLY_ROTATING too, and one moved to ROTATING would take a key stored there
    # out of the key search again. pi's and opencode's auth.json are read as configs, and only their logins' tokens
    # rotate.
    fresh = isolated.load(TOOL, '/home/me')  # loading reads no source; nothing of it is called
    assert fresh.ROTATING == {'/run/housekeepd/cli.token', '/home/me/.claude/.credentials.json',
                              '/home/me/.config/cursor/auth.json', '/home/me/.config/trmnl-token-meter/credentials.json',
                              '/home/me/.config/opencode/service.json', '/home/me/.local/state/opencode/service.json',
                              # pi's and cursor's MCP logins
                              '/home/me/.pi/agent/mcp-auth.json', '/home/me/.cursor/projects/mcp-auth.json',
                              '/home/me/.cursor/projects/*/mcp-auth.json',
                              '/home/me/.grok/auth.json', '/home/me/.grok/mcp_credentials.json',
                              '/home/me/.grok/auth-xai-subscription-token.json'}, \
        sorted(fresh.ROTATING)
    assert fresh.PARTLY_ROTATING == {'/home/me/.pi/agent/auth.json', '/home/me/.local/share/opencode/auth.json'}, \
        sorted(fresh.PARTLY_ROTATING)
    assert fresh.PARTLY_ROTATING <= set(fresh.SOURCES['structured']) and not fresh.PARTLY_ROTATING & fresh.ROTATING
    # every ROTATING store is read too (a store left out of SOURCES would never be harvested)
    assert fresh.ROTATING <= {p for paths in fresh.SOURCES.values() for p in paths}, \
        sorted(fresh.ROTATING - {p for paths in fresh.SOURCES.values() for p in paths})


test_the_rotating_and_partly_rotating_sets_hold_the_real_stores()


def test_opencodes_own_config_is_read_and_its_api_keys_are_hand_kept():
    # opencode's config holds its providers' `apiKey`s, which a person writes: read by its paths, in neither ROTATING
    # nor PARTLY_ROTATING, so a key stored there starts a key search. opencode 2.4.5 reads both `opencode.json` and
    # `opencode.jsonc` in its config folder, each JSONC, whose comments and trailing commas json refuses: such a file is
    # read as JSON once they go (its lines alone show no MCP server's command line), and by its lines as well, both
    # stored. A made-up file of a real one's shape: the literal keys are stored, an MCP server's `--api-key` and its
    # `url`'s key part too, a `{env:NAME}` reference and the rest not.
    fresh = isolated.load(TOOL, '/home/me')  # loading reads no source; nothing of it is called
    for real in ('/home/me/.config/opencode/opencode.json', '/home/me/.config/opencode/opencode.jsonc'):
        assert real in fresh.SOURCES['structured'], (real, sorted(fresh.SOURCES['structured']))
        assert not fresh.rotates(real) and real not in fresh.PARTLY_ROTATING, real
    d = T + '/opencode-config'
    os.makedirs(d)
    g = random.Random(16)  # a generator of its own: the suite's shared one keeps its sequence for the tests after
    router_key, proxy_key = ('Zq' + r(30, rng=g) + '7' for _ in range(2))
    mcp_key, url_key = ('Zq' + r(30, rng=g) + '7' for _ in range(2))
    config = d + '/opencode.jsonc'
    with open(config, 'w') as f:
        f.write('{\n  "$schema": "https://schema.example/config.json",\n  // the local model first\n'
                '  "model": "gpu1/a-model-made-up",\n  "small_model": "gpu1/a-model-made-up",\n'
                '  "instructions": ["/home/me/.config/opencode/RULES.md"],\n'
                '  "mcp": {"servers": {"context7": {"type": "remote", "url": "https://mcp.example/mcp"},\n'
                f'    "made-up-local": {{"type": "local", "command": ["npx", "-y", "made-up-mcp", "--api-key", "{mcp_key}"]}},\n'
                f'    /* a hosted one */ "made-up-hosted": {{"type": "remote", "url": "https://mcp.example/s/{url_key}/mcp",}},\n'
                '  }},\n'
                '  "provider": {\n    "router": {\n      "name": "A router",\n'
                '      "npm": "@ai-sdk/openai-compatible",\n      "options": {\n'
                '        "baseURL": "http://router.example:8080/v1",\n'
                f'        "apiKey": "{router_key}", // the router\'s key\n'
                '        "timeout": 600000,\n        "chunkTimeout": 120000,\n      },\n'
                '      "models": {"made-up-model-name-2026": {"name": "made-up model", "reasoning": true}},\n    },\n'
                '    "vendor": {"name": "Vendor", "options": {"baseURL": "https://vendor.example/v1", '
                '"apiKey": "{env:VENDOR_API_KEY}"}},\n  },\n'
                '  "providers": {\n    "made-up-proxy": {\n      "package": "@ai-sdk/anthropic",\n'
                f'      "settings": {{"baseURL": "https://proxy.example:8443/v1", "apiKey": "{proxy_key}"}},\n    }},\n'
                '    "anthropic": {"settings": {"cache": {"ttl": "1h"}}},\n  },\n'
                '  /* agents */\n  "agent": {"title": {"model": "gpu1/a-model-made-up", "top_p": 0.95}},\n'
                '  "compaction": {"auto": true},\n}\n')
    try:
        json.loads(open(config).read())
        raise AssertionError('the made-up config is plain JSON: the test needs its comments')
    except ValueError:
        pass
    under_test.SOURCES = {'structured': [config]}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    assert set(known) == {router_key, proxy_key, mcp_key, url_key} == fixed, sorted(known)
    assert [keys[v] for v in (router_key, proxy_key, mcp_key, url_key)] == ['apiKey', 'apiKey', 'api-key', 'url'], keys
    assert per_file == [(config, 4)], per_file


test_opencodes_own_config_is_read_and_its_api_keys_are_hand_kept()


def test_pis_models_json_is_read_for_its_keys_and_headers_only():
    # pi's models.json may hold a provider's key itself (`apiKey`) and keys among the `headers` of a provider, a model
    # or a model override (`modelOverrides`; pi's docs, models-configuration.md), which a person writes: read by its own
    # path, in neither rotating set, so a key stored there starts a key search. Only `apiKey` and `headers` are read,
    # wherever they sit: `compat` names request fields under secret-looking names (`maxTokensField`: `max_tokens`) and
    # `samplingParams` holds a request body's fields, both of which a config's read stores, as keep() stores a
    # lower-case name. A made-up file of a real one's shape with the forms pi documents: a literal key is stored, under
    # a secret-named header too (`Authorization`, `X-Api-Key`; `X-Title` is none), a `!command` whole (a cost: masked
    # wherever it shows); a `$NAME` or `${NAME}` reference and `ollama` (under 8 characters) are not. The file is read
    # as pi reads it (pi_json), a BOM, `//` comments and trailing commas taken and a string's own `//` kept (a URL's, a
    # key's); a file holding a block comment, which pi refuses too, is a source not read.
    fresh = isolated.load(TOOL, '/home/me')  # loading reads no source; nothing of it is called
    real = '/home/me/.pi/agent/models.json'
    assert fresh.SOURCES['pi_models'] == [real], fresh.SOURCES['pi_models']
    assert not fresh.rotates(real) and real not in fresh.PARTLY_ROTATING
    assert not [kind for kind, paths in fresh.SOURCES.items() if kind != 'pi_models' and real in paths]  # read once
    d = T + '/pi-models'
    os.makedirs(d + '/blocked')
    g = random.Random(1602)  # a generator of its own: the suite's shared one keeps its sequence for the tests after
    literal, model_key, override_key, blocked_key = ('Zq' + r(30, rng=g) + '7' for _ in range(4))
    provider_key = 'Zq' + r(14, rng=g) + '//' + r(14, rng=g) + '7'  # base64's `/`: a key may hold `//`
    model_level_key = 'Zq' + r(30, rng=g) + '7'  # pi documents `apiKey` on providers; a model's is read too
    # a key holding a quote, then `//`, `,]` and `,}`: pi's strip leaves a string's own text, escaped quotes included
    tricky_key = 'Zq' + r(10, rng=g) + '"//' + r(6, rng=g) + ',]' + r(6, rng=g) + ',}' + r(6, rng=g) + '7'
    command = '!pass show made-up/gpu1-key'
    compat = {'maxTokensField': 'max_completion_tokens', 'thinkingTokenBudgetField': 'thinking_budget_tokens',
              'supportsDeveloperRole': False, 'supportsReasoningEffort': True, 'thinkingFormat': 'qwen-chat-template'}
    sampling = {'temperature': 0.6, 'top_p': 0.95, 'top_k': 20, 'min_p': 0.0, 'presence_penalty': 1.5,
                'prompt_cache_key': 'made-up-session-cache'}  # a request body's field under a secret-looking name
    models = d + '/models.json'
    text = json.dumps({'$schema': 'https://schema.example/models.schema.json', 'providers': {
        'vm1': {'name': 'vm1', 'baseUrl': 'http://vm1.example:8080/v1', 'api': 'openai-completions',
                 'apiKey': literal, 'authHeader': True, 'headers': {'X-Api-Key': provider_key}, 'compat': compat,
                 'models': [{'id': 'made-up-model', 'name': 'made-up model', 'reasoning': True,
                             'apiKey': model_level_key, 'contextWindow': 262144, 'maxTokens': 32768,
                             'samplingParams': sampling}],
                 'modelOverrides': {'made-up-built-in': {'name': 'made-up override',
                                                         'headers': {'x-api-key': override_key}}}},
        'gpu1': {'name': 'gpu1', 'baseUrl': 'http://gpu1.example:8888/v1', 'api': 'openai-completions',
                 'apiKey': command, 'authHeader': True, 'compat': {'maxTokensField': 'max_tokens'},
                 'models': [{'id': 'made-up-model-2', 'headers': {'Authorization': f'Bearer {model_key}',
                                                                   'X-Title': 'made-up title header',
                                                                   'X-Api-Key': tricky_key}}]},
        'vendor': {'name': 'Vendor', 'baseUrl': 'https://vendor.example/v1', 'api': 'openai-completions',
                 'apiKey': '${VENDOR_API_KEY}', 'headers': {'X-Api-Key': '$VENDOR_API_KEY'},
                 'models': [{'id': 'vendor-made-up', 'input': ['text', 'image'],
                             'thinkingLevelMap': {'max': 'high', 'xhigh': 'high'}}]},
        'ollama': {'baseUrl': 'http://localhost:11434/v1', 'api': 'openai-completions', 'apiKey': 'ollama',
                   'models': [{'id': 'qwen2.5-coder:7b'}]}}}, indent=2)
    # what pi takes and json refuses: a BOM, a `//` comment on a line of its own and after a value, trailing commas
    # before `]` and `}`
    for old, new in (('\n  "providers": {', '\n  // made-up providers, the local ones first\n  "providers": {'),
                     ('"image"\n', '"image", // and text\n')):
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    assert text.endswith('\n}')
    with open(models, 'w', encoding='utf-8') as f:
        f.write('\ufeff' + text[:-2] + ',\n}\n')
    with open(d + '/blocked/models.json', 'w') as f:
        f.write('{\n  /* made up: pi refuses this file too */\n  "providers": {"made-up": {"apiKey": "' + blocked_key
                + '"}}\n}\n')
    under_test.SOURCES = {'pi_models': [models, d + '/blocked/models.json']}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    stored = (literal, model_key, override_key, provider_key, command, model_level_key, tricky_key)
    assert set(known) == fixed == set(stored), sorted(known)
    assert [keys[v] for v in stored] == \
        ['apiKey', 'Authorization', 'x-api-key', 'X-Api-Key', 'apiKey', 'apiKey', 'X-Api-Key'], keys
    assert per_file == [(models, 7), (d + '/blocked/models.json', 'error JSONDecodeError')], per_file


test_pis_models_json_is_read_for_its_keys_and_headers_only()


def test_the_mcp_configs_of_pi_and_cursor_are_read_and_their_secrets_are_hand_kept():
    # pi's and cursor's mcp.json may hold a header's value, a server's env value and an OAuth client's secret as literal
    # keys (pi's docs, mcp.md; cursor's, as of cursor-agent 2026.12.04), which a person writes: read as configs by their
    # own paths, in neither rotating set, so a key stored there starts a key search. Made-up files of the shapes the
    # tools document: the literal secrets are stored, under any secret-named header (`Authorization`, `X-Api-Key`) or
    # variable (`*_KEY`, `*_TOKEN`); a `${NAME}` reference, a URL with no key-shaped part, a command and its plain
    # arguments are not, nor a path after `--token-file` (a key in `args` or in a `url`: the command line's test,
    # below).
    fresh = isolated.load(TOOL, '/home/me')  # loading reads no source; nothing of it is called
    for real in ('/home/me/.pi/agent/mcp.json', '/home/me/.cursor/mcp.json'):
        assert real in fresh.SOURCES['structured'] and not fresh.rotates(real) and real not in fresh.PARTLY_ROTATING, \
            real
    d = T + '/mcp-configs'
    os.makedirs(d + '/pi')
    os.makedirs(d + '/cursor')
    g = random.Random(1603)
    header_key, client_secret, env_key, cursor_secret, cursor_env = ('Zq' + r(30, rng=g) + '7' for _ in range(5))
    x_api_key, env_token, cursor_x_api_key = ('Zq' + r(30, rng=g) + '7' for _ in range(3))
    pi_config, cursor_config = d + '/pi/mcp.json', d + '/cursor/mcp.json'
    with open(pi_config, 'w') as f:
        json.dump({'$schema': 'https://schema.example/mcp.schema.json', 'mcpServers': {
            'websearch': {'url': 'https://search.example/mcp', 'description': 'made-up web search',
                           'exposure': 'direct', 'headers': {'Authorization': f'Bearer {header_key}'}},
            'docs': {'url': 'https://docs.example/mcp', 'headers': {'Authorization': 'Bearer ${DOCS_TOKEN}',
                                                                    'X-Api-Key': x_api_key}},
            'example': {'url': 'https://mcp.example/mcp', 'oauth': {
                'clientId': 'made-up-client', 'clientSecret': client_secret, 'callbackPort': 8000,
                'authServerMetadataUrl': 'https://auth.example/.well-known/openid-configuration'}},
            'internal': {'url': 'https://internal.example/mcp', 'auth': {'provider': 'made-up-provider'}},
            'tools': {'command': 'made-up-tools-mcp',  # 8 characters or more, as keep() would store
                      'args': ['tools-mcp', '--token-file', '/home/me/made-up/token-file'],
                      'env': {'TOOLS_API_KEY': env_key, 'TOOLS_TOKEN': env_token, 'OTHER_TOKEN': '${OTHER_TOKEN}',
                              'LOG_LEVEL': 'debug-verbose'}}}}, f, indent=2)
    with open(cursor_config, 'w') as f:
        json.dump({'mcpServers': {
            'made-up-remote': {'url': 'https://remote.example/mcp',
                               'headers': {'Authorization': 'Bearer ${env:MADE_UP_TOKEN}',
                                           'X-Api-Key': cursor_x_api_key},
                               'auth': {'CLIENT_ID': 'made-up-cursor-client', 'CLIENT_SECRET': cursor_secret,
                                        'scopes': ['read', 'write']}},
            'made-up-local': {'command': 'npx', 'args': ['-y', 'made-up-mcp-server'],
                              'env': {'MADE_UP_API_KEY': cursor_env}}}}, f, indent=2)
    under_test.SOURCES = {'structured': [pi_config, cursor_config]}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    secrets = [header_key, x_api_key, client_secret, env_key, env_token, cursor_x_api_key, cursor_secret, cursor_env]
    assert set(known) == fixed == set(secrets), sorted(known)
    assert [keys[v] for v in secrets] == ['Authorization', 'X-Api-Key', 'clientSecret', 'TOOLS_API_KEY', 'TOOLS_TOKEN',
                                          'X-Api-Key', 'CLIENT_SECRET', 'MADE_UP_API_KEY'], keys
    assert per_file == [(pi_config, 5), (cursor_config, 3)], per_file


test_the_mcp_configs_of_pi_and_cursor_are_read_and_their_secrets_are_hand_kept()


def test_pis_mcp_logins_are_read_and_rotate():
    # pi's mcp-auth.json holds its MCP logins by server, every secret minted (pi 1.8.0's code: the tokens, a client
    # registration's answer, the server's discovery; a client configured in mcp.json is never saved there): read by its
    # own path and in ROTATING, so its values are redacted and start no key search. It does not exist before a sign-in.
    # A made-up file of the shape pi's code writes: every secret is known, none is in `fixed`. `oauthState` and
    # `codeVerifier` are not known: theirs are no secret's names, and each serves one sign-in only.
    fresh = isolated.load(TOOL, '/home/me')  # loading reads no source; nothing of it is called
    real = '/home/me/.pi/agent/mcp-auth.json'
    assert real in fresh.SOURCES['structured'] and fresh.rotates(real) and real not in fresh.PARTLY_ROTATING
    d = T + '/pi-mcp-auth'
    os.makedirs(d)
    g = random.Random(1604)
    access, refresh, client_secret, registration = ('Zq' + r(30, rng=g) + '7' for _ in range(4))
    id_token = 'eyJ' + r(30, rng=g) + '.eyJ' + r(60, rng=g) + '.' + r(43, alnum + '-_', rng=g)
    methods = ['client_secret_basic', 'client_secret_post', 'private_key_jwt', 'none']
    store = d + '/mcp-auth.json'
    with open(store, 'w') as f:
        json.dump({'websearch|https://search.example/mcp': {
            'serverUrl': 'https://search.example/mcp', 'oauthState': r(64, '0123456789abcdef', rng=g),
            'codeVerifier': r(43, alnum + '-_', rng=g),
            'clientInformation': {
                'client_id': 'made-up-' + r(16, rng=g), 'client_secret': client_secret,
                'client_id_issued_at': 1765000000, 'client_secret_expires_at': 0,
                'registration_access_token': registration,
                'registration_client_uri': 'https://auth.example/register/made-up',
                'redirect_uris': ['http://127.0.0.1:8000/callback'],
                'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'],
                'token_endpoint_auth_method': 'client_secret_post', 'client_name': 'pi'},
            'tokens': {'access_token': access, 'token_type': 'Bearer', 'expires_in': 3600, 'refresh_token': refresh,
                       'id_token': id_token, 'scope': 'search read'},
            'tokensExpireAt': 1765003600000,
            'discovery': {
                'authorizationServerUrl': 'https://auth.example/',
                'resourceMetadataUrl': 'https://search.example/.well-known/oauth-protected-resource',
                'resourceMetadata': {'resource': 'https://search.example/mcp', 'scopes_supported': ['search'],
                                     'authorization_servers': ['https://auth.example/'],
                                     'bearer_methods_supported': ['header']},
                'authorizationServerMetadata': {
                    'issuer': 'https://auth.example/', 'authorization_endpoint': 'https://auth.example/authorize',
                    'token_endpoint': 'https://auth.example/token',
                    'registration_endpoint': 'https://auth.example/register',
                    'token_endpoint_auth_methods_supported': methods, 'code_challenge_methods_supported': ['S256'],
                    'id_token_signing_alg_values_supported': ['RS256']}}}}, f, indent=2)
    rotating = under_test.ROTATING
    under_test.SOURCES, under_test.ROTATING = {'structured': [store]}, {store}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES, under_test.ROTATING = {}, rotating
    minted = {access, refresh, id_token, client_secret, registration}
    assert set(known) == minted and fixed == set(), sorted(known)  # not the OAuth words that stand under secret names
    assert per_file == [(store, len(known))], per_file


test_pis_mcp_logins_are_read_and_rotate()


def test_cursors_mcp_logins_are_read_by_two_patterns_and_rotate():
    # cursor keeps a project's MCP logins in ~/.cursor/projects/<the workspace's path as a name>/ mcp-auth.json, every
    # secret minted (as of cursor-agent 2026.12.04: the tokens, a client registration's answer, a step-up's scopes; a
    # client configured in mcp.json is never saved there). The workspace `/` gets the empty name, so its file sits in
    # `projects` itself: two patterns, read as configs and in ROTATING, which takes patterns as SOURCES does (rotates),
    # a `*` inside one folder.
    fresh = isolated.load(TOOL, '/home/me')  # loading reads no source; nothing of it is called
    top, per_project = '/home/me/.cursor/projects/mcp-auth.json', '/home/me/.cursor/projects/*/mcp-auth.json'
    assert {top, per_project} <= set(fresh.SOURCES['structured']) and {top, per_project} <= fresh.ROTATING
    assert not {top, per_project} & fresh.PARTLY_ROTATING
    for path, expected in ((top, True), ('/home/me/.cursor/projects/home-me/mcp-auth.json', True),
                           ('/home/me/.cursor/projects/mnt-made-up-work/mcp-auth.json', True),
                           ('/home/me/.cursor/projects/mnt-made-up-work/agent-tools/mcp-auth.json', False),
                           ('/home/me/.cursor/projects/mnt-made-up-work/mcp-approvals.json', False),
                           ('/home/me/.cursor/projects/made-up-mcp-auth.json', False), ('/home/me/.cursor/mcp.json', False)):
        assert fresh.rotates(path) == expected, path
    d = T + '/cursor-data'
    os.makedirs(d + '/projects/mnt-made-up-work/agent-tools')
    g = random.Random(1605)
    access, refresh, client_secret, deeper = ('Zq' + r(30, rng=g) + '7' for _ in range(4))
    root_file, project_file = d + '/projects/mcp-auth.json', d + '/projects/mnt-made-up-work/mcp-auth.json'
    step_up = {'requestedScopes': ['read'], 'signInMissing': [], 'stepUpScopes': []}
    registration = {'client_id': 'made-up-' + r(16, rng=g), 'client_secret': client_secret,
                    'client_id_issued_at': 1765000000, 'client_secret_expires_at': 0, 'client_name': 'Cursor',
                    'logo_uri': 'https://cursor.example/logo.png', 'redirect_uris': ['cursor://made-up/oauth/callback'],
                    'grant_types': ['authorization_code', 'refresh_token'], 'response_types': ['code'],
                    'scope': 'read', 'token_endpoint_auth_method': 'none'}
    for path, logins in (
            (root_file, {'made-up-docs': {'clientInfo': {'client_id': 'https://cursor.example/oauth/client.json'},
                                          'scopeStepUp': step_up}}),
            (project_file, {'made-up-memory': {'tokens': {'access_token': access, 'token_type': 'Bearer',
                                                          'expires_in': 3600, 'refresh_token': refresh,
                                                          'scope': 'read'},
                                               'clientInfo': registration, 'scopeStepUp': step_up}}),
            (d + '/projects/mnt-made-up-work/agent-tools/mcp-auth.json',  # no file cursor writes: not read
             {'made-up': {'tokens': {'access_token': deeper}}})):
        with open(path, 'w') as f:
            json.dump(logins, f, indent=2)
    patterns = [d + '/projects/mcp-auth.json', d + '/projects/*/mcp-auth.json']
    rotating = under_test.ROTATING
    under_test.SOURCES, under_test.ROTATING = {'structured': patterns}, set(patterns)
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES, under_test.ROTATING = {}, rotating
    assert set(known) == {access, refresh, client_secret} and fixed == set(), sorted(known)
    assert per_file == [(root_file, 0), (project_file, 3)], per_file


test_cursors_mcp_logins_are_read_by_two_patterns_and_rotate()


def test_grok_builds_logins_are_read():
    # Files of the shapes that Grok Build has as of 2.0.25: every token is known, and nothing else in them is
    g, d = random.Random(1412), T + '/grok'
    os.makedirs(d)
    tokens = ['Zq' + r(40, rng=g) + '7' for _ in range(5)]
    for name, doc in (('auth.json', {'https://auth.example::made-up': {
                          'key': tokens[0], 'auth_mode': 'web_login', 'create_time': '2026-12-01T00:00:00Z', 'user_id': 'user-made-up-1',
                          'email': 'me@mail.example', 'refresh_token': tokens[1], 'expires_at': '2026-12-02T00:00:00Z',
                          'oidc_issuer': 'https://auth.example', 'oidc_client_id': 'client-made-up'}}),
                      ('mcp_credentials.json', {'linear': {'client_id': 'client-made-up', 'token_response': {
                          'access_token': tokens[2], 'token_type': 'bearer', 'expires_in': 3600, 'refresh_token': tokens[3],
                          'scope': 'read write'}, 'granted_scopes': ['read'], 'token_received_at': 1765000000,
                          'issuer': 'https://auth.example'}}),
                      ('auth-xai-subscription-token.json', {'binding': {'cursorUser': 'user-made-up-1'}, 'accessToken': tokens[4],
                                                            'expiresAt': 1765000000000})):
        with open(f'{d}/{name}', 'w') as f:
            json.dump(doc, f)
    under_test.SOURCES = {'structured': [f'{d}/*.json']}
    try:
        known = under_test.harvest([])[0]
    finally:
        under_test.SOURCES = {}
    assert set(known) == set(tokens), sorted(known)


test_grok_builds_logins_are_read()


def test_a_url_password_in_any_json_string_is_stored_and_a_bom_json_config_is_read_as_json():
    # A password in a URL's user info was stored from a config line (harvest_lines) but not from a parsed config, where
    # only secret-named keys were read: a provider's `baseURL` (opencode) or `baseUrl` (pi's models.json, read for its
    # keys and headers only), a database URL in a server's env. Every reader of a parsed config now takes it from any
    # string holding `://` in what it reads: a JSON or TOML config, Claude Code's config (in its mcpServers and env
    # only, as before: a URL's password elsewhere in it, under `oauthAccount`, is not stored), pi's models.json and
    # opencode's database (a JSON cell's strings, and a plain cell), under any name (a `MONGO_URI`, a cell's `proxy`,
    # not only a url-named key). A TOML config's `url` gives its key-shaped parts, as a JSON config's does (by the TOML
    # parse: the line reader takes no part of a URL). And a leading BOM, which json refuses, is no part of a source's
    # text: a BOM'd JSON config is read as JSON (its list under a secret name, over several lines, is stored; read by
    # its lines it gave nothing), and a BOM'd key file's first line is stored without it.
    d = T + '/url-passwords'
    os.makedirs(d + '/keys')
    g = random.Random(1801)
    pw_json, pw_toml, pw_models, pw_claude, pw_db, list_a, list_b, api, first = (
        'Zq' + r(14, rng=g) + '7' for _ in range(9))
    pw_cell = 'Zq' + r(14, rng=g) + '7'
    pw_mongo, pw_proxy, toml_url_key = ('Zq' + r(30, rng=g) + '7' for _ in range(3))
    with open(d + '/app.json', 'w', encoding='utf-8') as f:
        f.write('\ufeff' + json.dumps({'providers': {'made-up': {
            'baseURL': f'https://made-up-user:{pw_json}@proxy.example/v1', 'api_keys': [list_a, list_b]}}}, indent=2))
    with open(d + '/app.toml', 'w') as f:
        f.write(f'[database]\nurl = "postgresql://made-up-user:{pw_toml}@db.example:5432/app"\npool = 4\n'
                f'[mcp]\nurl = "https://mcp.example/s/{toml_url_key}/mcp"\n')
    with open(d + '/models.json', 'w') as f:
        json.dump({'providers': {'made-up': {'baseUrl': f'http://made-up-user:{pw_models}@vm1.example:8080/v1',
                                             'apiKey': api, 'compat': {'maxTokensField': 'max_completion_tokens'}}}}, f)
    with open(d + '/.claude.json', 'w') as f:
        json.dump({'mcpServers': {'db': {'command': 'made-up-db-mcp', 'env': {
            'DATABASE_URL': f'postgresql://made-up-user:{pw_claude}@db.example/app',
            'MONGO_URI': f'mongodb://made-up-user:{pw_mongo}@mongo.example/app'}}},
            'oauthAccount': {'homepage': 'https://made-up-user:' + 'NotReadHere1' + '@example.com/'}}, f)
    c = sqlite3.connect(d + '/opencode.db')
    c.execute('create table credential (value text)')
    c.execute('insert into credential values (?)', (json.dumps({'type': 'api', 'key': api,
                                                                'baseURL': f'https://u:{pw_db}@gateway.example/v1',
                                                                'proxy': f'http://u:{pw_proxy}@proxy.example:8080'}),))
    c.execute('create table account (access_token text, refresh_token text)')  # plain cells, no JSON
    c.execute('insert into account values (?, null)', (f'https://u:{pw_cell}@gateway.example/v1',))
    c.commit()
    c.close()
    with open(d + '/keys/token', 'w', encoding='utf-8') as f:
        f.write('\ufeff' + first + '\n')
    under_test.SOURCES = {'structured': [d + '/app.json', d + '/app.toml'], 'pi_models': [d + '/models.json'],
                          'claude_configs': [d + '/.claude.json'], 'opencode_db': [d + '/opencode.db'],
                          'bare': [d + '/keys/**']}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    stored = [pw_json, list_a, list_b, pw_toml, toml_url_key, pw_models, api, pw_claude, pw_mongo, pw_db, pw_proxy,
              pw_cell, first]
    assert set(known) == set(stored), sorted(known)  # not max_completion_tokens, nor what Claude's config holds elsewhere
    assert [keys[v] for v in stored] == ['url-password', 'api_keys', 'api_keys', 'url-password', 'url', 'url-password',
                                         'apiKey', 'url-password', 'url-password', 'url-password', 'url-password',
                                         'url-password', 'line'], keys
    assert per_file == [(d + '/keys/token', 1), (d + '/app.json', 3), (d + '/app.toml', 2), (d + '/models.json', 2),
                        (d + '/.claude.json', 2), ('opencode/credential', 4)], per_file


test_a_url_password_in_any_json_string_is_stored_and_a_bom_json_config_is_read_as_json()


def test_a_column_opencodes_database_lacks_gives_no_value():
    # SQLite reads a double-quoted name it can't find as a string literal, so `SELECT "refresh_token" FROM
    # "control_account"` on a table without that column gave the text `refresh_token` in every row, which was then
    # stored and masked wherever the word shows. Names in brackets make a missing column an error, as a missing table
    # is.
    d = T + '/missing-column'
    os.makedirs(d)
    token = 'Zq' + r(14, rng=random.Random(1802)) + '7'
    c = sqlite3.connect(d + '/opencode.db')
    c.execute('create table control_account (access_token text)')  # no refresh_token column
    c.execute('insert into control_account values (?)', (token,))
    c.commit()
    c.close()
    under_test.SOURCES = {'opencode_db': [d + '/opencode.db']}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    assert set(known) == {token}, sorted(known)
    assert per_file == [('opencode/credential', 1)], per_file


test_a_column_opencodes_database_lacks_gives_no_value()


def test_a_config_that_allows_comments_is_read_by_its_parse_and_by_its_lines():
    # A JSON config with comments (JSONC, opencode's) read by jsonc's parse alone would lose what only its lines give: a
    # key in a commented-out line (`//` or `/* */`, a URL's password too), the first of a duplicated key (the parse
    # keeps the last), a `NAME=value` or a `?key=` query inside a string. So a format that allows comments (JSONC, TOML)
    # is read by its parse and by its lines, both stored, so a TOML config's commented-out key is stored too. Plain
    # JSON, which holds no comment, is read by its parse alone: a `name=value` inside one of its strings is not stored.
    # A JSONC file that opens with a comment, `//` or `/*`, is parsed too (its command line's flag is read). Both JSON
    # parses keep every pair of a duplicated key (Obj), so plain JSON's first `apiKey` is stored, and a JSONC file's
    # first `mcp` block's command line, which no line holds as `name=value`, is read; and a TOML config that opens with
    # `[` (a table, as JSON's array opens) is read by the TOML parse: a list over several lines and a multi-line string,
    # which the line reader can't read.
    d = T + '/comments'
    os.makedirs(d)
    g = random.Random(1803)
    (c_line, c_comma, c_block, c_url_pw, sh_val, dup_first, dup_last, desc, toml_c, toml_v, plain_v, plain_note,
     open_line, open_block) = ('Zq' + r(30, rng=g) + '7' for _ in range(14))
    plain_first, dup_mcp, toml_k1, toml_k2, toml_multi = ('Zq' + r(30, rng=g) + '7' for _ in range(5))
    query, base_query = 'correct-horse-battery-made-up', 'made-up-staple-words'  # no key shape: no url part
    jsonc = d + '/opencode.jsonc'
    with open(jsonc, 'w') as f:  # a trailing comma: json refuses it, jsonc reads it
        f.write('{\n'
                f'  // "apiKey": "{c_line}",\n'
                f'  // , "apiKey": "{c_comma}"\n'
                f'  /* "token": "{c_block}" */\n'
                f'  // "url": "postgresql://made-up-user:{c_url_pw}@db.example/app",\n'
                f'  "mcp": {{"first": {{"type": "local",\n'
                f'    "command": ["npx", "made-up-mcp", "--api-key", "{dup_mcp}"]}}}},\n'
                f'  "mcp": {{"s": {{"type": "local", "command": ["sh", "-c", "API_TOKEN={sh_val} node s.js"],\n'
                f'    "url": "https://mcp.example/mcp?api_key={query}"}}}},\n'
                f'  "provider": {{"p": {{"options": {{"baseURL": "https://gw.example/v1?key={base_query}"}}}}}},\n'
                f'  "apiKey": "{dup_first}",\n'
                f'  "description": "run it with MY_SECRET={desc} set",\n'
                f'  "apiKey": "{dup_last}",\n'
                '}\n')
    toml = d + '/app.toml'
    with open(toml, 'w') as f:
        f.write(f'# token = "{toml_c}"\n[db]\npassword = "{toml_v}"\n')
    toml_table = d + '/providers.toml'
    with open(toml_table, 'w') as f:
        f.write(f'[providers]\napi_keys = [\n  "{toml_k1}",\n  "{toml_k2}",\n]\nsecret = """\n{toml_multi}"""\n')
    plain = d + '/plain.json'
    with open(plain, 'w') as f:  # a duplicated key: json's dict keeps the last
        f.write(json.dumps({'note': f'the old api_key={plain_note} went', 'apiKey': plain_first})[:-1]
                + f', "apiKey": "{plain_v}"}}')
    opens_line, opens_block = d + '/line-first.jsonc', d + '/block-first.jsonc'
    for path, opening, key in ((opens_line, '// made up', open_line), (opens_block, '/* made up */', open_block)):
        with open(path, 'w') as f:
            f.write(opening + '\n{"mcp": {"s": {"command": ["npx", "-y", "made-up-mcp", "--api-key", "' + key + '"]}}}\n')
    under_test.SOURCES = {'structured': [jsonc, toml, toml_table, plain, opens_line, opens_block]}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    stored = [c_line, c_comma, c_block, c_url_pw, dup_mcp, sh_val, f'{sh_val} node s.js', query, base_query, dup_first,
              dup_last, desc, toml_c, toml_v, toml_k1, toml_k2, toml_multi, plain_first, plain_v, open_line, open_block]
    assert set(known) == set(stored) == fixed, sorted(set(known) ^ set(stored))
    assert [keys[v] for v in stored] == ['apiKey', 'apiKey', 'token', 'url-password', 'api-key', 'API_TOKEN', 'API_TOKEN',
                                         'api_key', 'key', 'apiKey', 'apiKey', 'MY_SECRET', 'token', 'password',
                                         'api_keys', 'api_keys', 'secret', 'apiKey', 'apiKey', 'api-key', 'api-key'], keys
    assert per_file == [(jsonc, 12), (toml, 2), (toml_table, 3), (plain, 2), (opens_line, 1), (opens_block, 1)], \
        per_file


test_a_config_that_allows_comments_is_read_by_its_parse_and_by_its_lines()


def test_an_mcp_servers_key_in_its_url_or_command_line_is_stored():
    # An MCP server's key given in its `url` (a path part, the query: Zapier's and Tavily's hosted servers take it in
    # the query, by their docs) or on its command line (`args`; opencode's `command` list) sits under no secret name.
    # Each MCP reader (pi's and cursor's mcp.json, opencode's config, Claude Code's config) stores: a URL's key-shaped
    # parts (url_parts) under `url`, `args` and `command`, so a URL argument (mcp-remote's, in `args` or in opencode's
    # `command` list) too, a URL's user-info password anywhere (a list's item, two URLs in one string), and in a command
    # line the value of a secret-named flag, apart (`--api-key KEY`; a key that starts with one `-` too) or joined
    # (`--token=KEY`), an item `NAME=KEY` (docker's -e) and a header `Authorization: Bearer KEY` (mcp-remote's
    # --header). A shell line's `API_TOKEN=KEY node s.js` gives `KEY` alone too; a `command` given as one string is read
    # split at whitespace, as cursor-agent splits it; a JSON object inside a string is read as one (Notion's
    # `OPENAPI_MCP_HEADERS`). Any string under `command` or `args` holding whitespace (a one-string command, tabs too,
    # and a line `sh -c` runs) is read as its words, split at whitespace and, where that differs, as a shell reads it
    # (shlex: cursor-agent takes quotes off too), so a quoted URL or flag value, and a backslash in a key
    # (shlex drops it) or an unclosed quote (shlex refuses it) are read; a flag's value is also taken less one pair of
    # quotes around it; a URL's password is read from a whole string first, so one in a JSON object's key is stored. Not
    # stored: a URL's plain parts (a profile of words, the host), a URL under another key (a homepage's key-shaped id),
    # the item after a flag that is a long flag itself (`--no-auth --log-level=debug`), a path or a reference after one,
    # plain arguments, an item whose name is no secret's (`--model=...`, `NODE_ENV=...`, `Content-Type: ...`), and a
    # list that is no command line (`tags`).
    d = T + '/mcp'
    os.makedirs(d)
    g = random.Random(1802)
    (user_pw, path_key, query_key, arg_url_key, apart, joined, env_item, header, oc_apart, oc_path, claude_path,
     claude_apart, homepage_id, tag_value) = ('Zq' + r(30, rng=g) + '7' for _ in range(14))
    (dash_key, list_pw, shell_key, notion_key, pw_a, pw_b, one_string, one_string_url, oc_arg_url) = (
        'Zq' + r(30, rng=g) + '7' for _ in range(9))
    dash_key = '-' + dash_key  # 1 in 64 of random base64url keys starts so
    (key_url_pw, quoted_url, q_joined, q_apart, sh_line, sh_flag, sh_url, tab_key, bs_a, bs_b, unclosed, q_item,
     sh_quoted) = ('Zq' + r(30, rng=g) + '7' for _ in range(13))
    mcp = d + '/mcp.json'
    with open(mcp, 'w') as f:
        json.dump({'mcpServers': {
            'hosted': {'url': f'https://made-up-user:{user_pw}@mcp.example/s/{path_key}/mcp?api_key={query_key}'
                              '&profile=quick-made-up-otter',
                       'homepage': f'https://docs.example/servers/{homepage_id}', 'tags': ['--token', tag_value]},
            'remote': {'command': 'npx', 'args': ['-y', 'mcp-remote', f'https://mcp.example/mcp?apiKey={arg_url_key}']},
            'local': {'command': 'docker', 'args': [
                'run', '-i', '--rm', '-e', 'MADE_UP_TOKEN=' + env_item, '-e', 'OTHER_TOKEN', 'registry.example/made-up/mcp-server',
                '--api-key', apart, '--token=' + joined, '--header', 'Authorization: Bearer ' + header,
                '--no-auth', '--log-level=debug', '--token-file', '/home/me/made-up/token-file',
                '--api-key', '${MADE_UP_API_KEY}', '--port', '3000', '--model=made-up-model-2026',
                '--region=eu-made-up-west-1', '--header', 'Content-Type: application/json-made-up', '-e',
                'NODE_ENV=production-made-up', f'postgresql://made-up-user:{list_pw}@db.example/app', '--token', dash_key]},
            'shell': {'command': 'sh', 'args': ['-c', f'API_TOKEN={shell_key} node made-up-server.js']},
            'notion': {'command': 'npx', 'args': ['-y', 'made-up-notion-mcp'], 'env': {'OPENAPI_MCP_HEADERS': json.dumps(
                {'Authorization': f'Bearer {notion_key}', 'Notion-Version': '2022-06-28'})}},
            'replicas': {'command': 'made-up-db-mcp', 'env': {
                'REPLICA_URLS': f'postgresql://u:{pw_a}@db1.example/a postgresql://u:{pw_b}@db2.example/b'}},
            'one-string': {'command': f'npx -y made-up-mcp --api-key {one_string}'},
            'one-string-url': {'command': f'npx -y mcp-remote https://mcp.example/mcp/?madeUpApiKey={one_string_url}'},
            'json-key-url': {'command': 'made-up-db-mcp', 'env': {'MADE_UP_ROUTES': json.dumps(
                {f'postgresql://made-up-user:{key_url_pw}@db.example/app': 'primary'})}},
            'quoted-url': {'command': f"npx -y mcp-remote 'https://mcp.example/mcp/?tavilyApiKey={quoted_url}'"},
            'quoted-flags': {'command': f'npx -y made-up-mcp --token=\'{q_joined}\' --api-key "{q_apart}"'},
            'sh-line': {'command': f'sh -c "API_TOKEN={sh_line} node made-up-server.js"'},
            'sh-args-flag': {'command': 'sh', 'args': ['-c', f'npx -y made-up-mcp --api-key {sh_flag}']},
            'sh-args-url': {'command': 'sh', 'args': [
                '-c', f'npx -y mcp-remote https://mcp.example/mcp?apiKey={sh_url}']},
            'sh-args-quoted': {'command': 'sh', 'args': ['-c', f"API_TOKEN='{sh_quoted}' node made-up-server.js"]},
            'tabs': {'command': f'npx\t-y\tmade-up-mcp\t--api-key\t{tab_key}'},
            'backslash': {'command': f'npx -y made-up-mcp --api-key {bs_a}\\{bs_b}'},
            'unclosed': {'command': f'npx -y made-up-mcp --api-key {unclosed} --note "made up'},
            'quoted-item': {'command': 'made-up-mcp', 'args': [f"--token='{q_item}'"]}}},
            f, indent=2)
    opencode = d + '/opencode.json'
    with open(opencode, 'w') as f:
        json.dump({'$schema': 'https://schema.example/config.json', 'mcp': {
            'local': {'type': 'local', 'command': ['npx', '-y', 'made-up-mcp', '--api-key', oc_apart]},
            'remote': {'type': 'remote', 'url': f'https://mcp.example/{oc_path}/sse'},
            'remote-arg': {'type': 'local', 'command': ['npx', '-y', 'mcp-remote',
                                                       f'https://mcp.example/mcp?apiKey={oc_arg_url}']}}}, f, indent=2)
    claude = d + '/.claude.json'
    with open(claude, 'w') as f:
        json.dump({'mcpServers': {'hosted': {'type': 'http', 'url': f'https://mcp.example/u/{claude_path}/mcp'}},
                   'projects': {'/made/up': {'mcpServers': {'local': {'command': 'npx', 'args': [
                       '-y', 'made-up-mcp', '--api-key', claude_apart]}}}}}, f, indent=2)
    under_test.SOURCES = {'structured': [mcp, opencode], 'claude_configs': [claude]}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    stored = [user_pw, path_key, query_key, arg_url_key, env_item, apart, joined, header, list_pw, dash_key, shell_key,
              f'{shell_key} node made-up-server.js', notion_key, pw_a, pw_b, one_string, one_string_url, oc_apart, oc_path,
              oc_arg_url, claude_path, claude_apart]
    stored += [key_url_pw, quoted_url, q_joined, f"'{q_joined}'", q_apart, f'"{q_apart}"', sh_line,
               f'{sh_line} node made-up-server.js', sh_flag, sh_url, sh_quoted, f"'{sh_quoted}'",
               f"'{sh_quoted}' node made-up-server.js", tab_key, f'{bs_a}\\{bs_b}', bs_a + bs_b, unclosed, q_item,
               f"'{q_item}'"]  # a quoted form, and the key less its backslash (shlex's reading), are stored too
    assert set(known) == set(stored) == fixed, sorted(set(known) ^ set(stored))
    assert [keys[v] for v in stored] == ['url-password', 'url', 'url', 'args', 'MADE_UP_TOKEN', 'api-key', 'token',
                                         'Authorization', 'url-password', 'token', 'API_TOKEN', 'API_TOKEN',
                                         'Authorization', 'url-password', 'url-password', 'api-key', 'command', 'api-key',
                                         'url', 'command', 'url', 'api-key',
                                         'url-password', 'command', 'token', 'token', 'api-key', 'api-key', 'API_TOKEN',
                                         'API_TOKEN', 'api-key', 'args', 'API_TOKEN', 'API_TOKEN', 'API_TOKEN', 'api-key',
                                         'api-key', 'api-key', 'api-key', 'token', 'token'], keys
    assert per_file == [(mcp, 36), (opencode, 3), (claude, 2)], per_file


test_an_mcp_servers_key_in_its_url_or_command_line_is_stored()


def test_a_config_line_is_searched_for_every_word_a_secret_name_holds():
    # is_secret_name decides by WEAK_PARTS and STRONG_ENDS, but a file read by its name=value lines (harvest_lines: an
    # .env, a compose file, a JSON file json can't read, a key file's lines) was searched only for KV_WORDS, which
    # lacked `pw`, `access` and `refresh`: `DB_PW=...` stored nothing there, while the same name stored its value in a
    # JSON file. Every word of both lists holds one of KV_WORDS, which both the line's quick test and KV_LINE are made
    # from, and a line under each stores its value, in an .env's, a YAML's and a JSONC's shape. A line with no `=` or
    # `:` stores nothing (`access_log /var/log/made-up.log`, and one whose value is no path, which keep() would take:
    # `access_log Zq...7`), and a value under 8 characters stores nothing (`access: public`, `refresh_interval: 30s`).
    words = sorted(under_test.WEAK_PARTS | set(under_test.STRONG_ENDS))
    assert not [w for w in words if not any(k in w for k in under_test.KV_WORDS)], under_test.KV_WORDS
    g = random.Random(1608)
    for w in words:
        value = 'Zq' + r(20, rng=g) + '7'
        for line in (f'DB_{w.upper()}={value}', f'{w}: {value}', f'  "made_up_{w}": "{value}", // a note'):
            out = []
            under_test.harvest_lines(line + '\n', lambda v, key: out.append(v))
            assert set(out) == {value}, (line, out)  # each reading gives it, which stores it once
    d = T + '/config-words'
    os.makedirs(d)
    with open(d + '/app.env', 'w') as f:
        f.write(f'access_log /var/log/made-up.log\naccess_log Zq{r(20, rng=g)}7\naccess: public\n'
                'refresh_interval: 30s\n')
    under_test.SOURCES = {'structured': [d + '/app.env']}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    assert known == {} and per_file == [(d + '/app.env', 0)], (known, per_file)


test_a_config_line_is_searched_for_every_word_a_secret_name_holds()


def test_a_unit_s_line_that_names_a_credential_or_a_variable_stores_nothing():
    # `LoadCredential=NAME:PATH` was stored whole, as a value under `credential`: each session that wrote or read such a unit
    # held "a stored secret", which `check` and the pass record named. systemd.exec(5) and systemd.unit(5): these settings
    # name a credential, the place it comes from or a variable, or hold it encrypted. SetCredential= holds the data itself, and
    # stays, as does a secret in the unit's environment. A path from one of systemd's folders (`%d/token`, the way to a
    # loaded credential) is no value either, whatever its name; a value that only starts with `%` is one.
    g = random.Random(1226)
    data, sealed, env, odd = ('Zq' + r(20, rng=g) + '7' for _ in range(4))
    d = T + '/unit-credentials'
    os.makedirs(d)
    places = ['LoadCredential=settings.toml:/etc/made-up/settings.toml', 'LoadCredential=%s' % 'made-up-token2:/srv/app1/token2',
              'LoadCredential=made-up-credential', '#LoadCredential=old-token:/etc/made-up/old-token',
              'LoadCredentialEncrypted=made-up-key:/etc/credstore.encrypted/made-up-key', 'ImportCredential=made-up.wireguard.*',
              'ConditionCredential=made-up-credential', 'AssertCredential=!made-up-credential',
              'PassEnvironment=MADE_UP_VARIABLE made_up_other', f'SetCredentialEncrypted=made-up-password:{sealed}',
              'SetCredentialEncrypted=made-up-password: \\', f'        {sealed} \\', f'        {sealed}',
              'Environment=API_TOKEN_FILE=%d/token "DB_PASSWORD_FILE=%d/db-password2"', 'Environment=KEY_FILE=%h/.config/app1/key',
              'ExecStart=/usr/bin/made-up --token-file=%d/made-up-token']
    holds = [f'SetCredential=a:{data}', f'Environment=API_TOKEN={env}', f'Environment=OTHER_TOKEN=%d{odd}']
    for name, lines, want in (('places', places, set()), ('both', places + holds, {f'a:{data}', env, f'%d{odd}'})):
        with open(f'{d}/{name}.service', 'w') as f:
            f.write('[Unit]\nDescription=made up\n[Service]\n' + '\n'.join(lines) + '\n')
        under_test.SOURCES = {'structured': [f'{d}/{name}.service']}
        try:
            known = under_test.harvest([])[0]
        finally:
            under_test.SOURCES = {}
        assert set(known) == want, (name, len(known), len(want))
    # A key file holds no unit's path: a password there that starts so is stored alone too
    with open(d + '/key-file', 'w') as f:
        f.write(f'password: %q/{odd}\n')
    under_test.SOURCES = {'bare': [d + '/key-file']}
    try:
        assert f'%q/{odd}' in under_test.harvest([])[0]
    finally:
        under_test.SOURCES = {}


test_a_unit_s_line_that_names_a_credential_or_a_variable_stores_nothing()


def test_a_config_lines_value_is_read_whole_and_cut_and_a_yaml_list_item_whole():
    # The line reader cut an unquoted value at its first `#`, `,` or `;` and a quoted one at its first quote, escaped or
    # not, so a password holding one was stored only in part, and a bare copy of it showed its tail. A value is now read
    # whole too (KV_WHOLE), and both are stored: a `#` ends it only after whitespace (`.env`, compose, YAML), an INI
    # comment after whitespace is no part of it, `\"` and `\\` in a double-quoted value and YAML's `''` in a
    # single-quoted one are read as what they stand for, and an unquoted one is read twice, less a trailing run of `,`
    # and `;` and less one of `,` and `}`: a flow map's entry, its last too (`{apiKey: abc, region: x}` and `{region: x,
    # apiKey: abc}` give `abc`), and `password=ab;cd;` gives `ab;cd` and `ab;cd;` (the cut, stopping at the first `;`,
    # gives neither). The cut stays stored (`Password=abc;Database=x` is a connection string in some files). An unquoted
    # list gives each key-shaped part alone too (`API_KEYS=k1,k2` gives `k2`, a `;` list too, and a flow sequence,
    # `api_keys: [k1,k2]` or `[k1]`, its keys; a list of words, `gpg-agent,gnome-keyring`, gives no part); a quoted one
    # is one value (`QUOTED_KEYS="k5,k6"`); a list's parts come from each reading (`API_KEYS3=k1,k2}` gives `k2` from
    # the one less its `}`). A YAML list's item is read whole (a `#` with no space before it is text; a quoted one with
    # its `\"`, `\\` and `''` read, as a quoted value's) and cut; `- #note` and a bare `-` are no item, and the list
    # goes on after them. A key file's name=value line too, with the name test off (its value stored even when shaped
    # like a variable's name). Then the matcher, as the hook runs it: each whole value is hidden bare, JSON-escaped once
    # and twice, and with a stored `"` behind any run of 0 to 9 backslashes and a stored `\` as any run of 1 to 9, with
    # no part of it left (no run of 6 or more letters and digits).
    d = T + '/whole-lines'
    os.makedirs(d + '/keys')
    g = random.Random(1901)

    def v(n):
        return 'Zq' + r(n, rng=g) + '7'
    hash_cut, hash_tail, noted, semi, q1, q2, b1, b2, sq, flow, ini, y1, y3, k1, k2 = (v(8) for _ in range(15))
    flow_last, semi_end, list_a, list_b = v(8), v(8), v(30), v(30)  # the list's parts of key shape: 16+ characters
    s1, s2, s3, s4, s5, s6, y4, y5, y6 = (v(8) for _ in range(9))
    q5, q6, list_c, list_d, fs1, fs2, fs3, list_e, list_f = (v(30) for _ in range(9))
    y7, y8 = v(8), v(8)
    hash_pw = hash_cut + '#' + r(4, rng=g) + ',' + hash_tail
    with open(d + '/app.env', 'w') as f:
        f.write(f'DB_PASSWORD={hash_pw}\nAPI_TOKEN={noted} # a note\nCONN_PASSWORD={semi};Database=madeupdb\n'
                f'QUOTED_TOKEN="{q1}\\"{q2}"\nBACKSLASH_TOKEN="{b1}\\\\{b2}"\nexport K_TOKEN={semi_end};\n'
                f'API_KEYS={list_a},{list_b}\npassword-stores=gpg-agent,gnome-keyring,kwallet\n'
                f'SEMI_PASSWORD={s1};{s2};\nBRACE_PASSWORD={s3};{s4}}}\nDOUBLE_PASSWORD={s5};{s6};;\n'
                f'QUOTED_KEYS="{q5},{q6}"\nAPI_KEYS2={list_c};{list_d}\nAPI_KEYS3={list_e},{list_f}}}\n')
    with open(d + '/app.yaml', 'w') as f:
        f.write(f"password: 'it''s-{sq}'\n{{apiKey: {flow}, region: eu-made-up-1}}\nsecret = {ini} ; a note\n"
                f'{{region: eu-made-up-1, apiKey: {flow_last}}}\napi_keys: [{fs1},{fs2}]\napi_tokens: [{fs3}]\n'
                f'api_key: #made-up-comment-no-value\napi-keys:\n  - {y1}#{y3}\n  - {y3} # a comment\n'
                f"  - 'it''s-{y4}'\n" + '  - "' + y5 + '\\"' + y6 + '"\n  - #made-up-comment-item\n'
                f'  - {y7}\n  -\n  - {y8}\n')
    with open(d + '/keys/smb', 'w') as f:
        f.write(f'smb_password={k1};{k2}#x\nsmb_password=MADE_UP_PASSWORD_NAME\n')
    under_test.SOURCES = {'structured': [d + '/app.env', d + '/app.yaml'], 'bare': [d + '/keys/**']}
    try:
        known = under_test.harvest([])[0]
    finally:
        under_test.SOURCES = {}
    whole = [hash_pw, f'{semi};Database=madeupdb', f'{q1}"{q2}', f'{b1}\\{b2}', f"it's-{sq}", f'{y1}#{y3}',
             f'{k1};{k2}#x', f'{semi_end};', f'{list_a},{list_b}', 'gpg-agent,gnome-keyring,kwallet', flow_last,
             f'{s1};{s2}', f'{s3};{s4}', f'{s5};{s6}', f"it's-{y4}", f'{y5}"{y6}', f'{list_e},{list_f}']
    cut = [hash_cut, semi, q1 + '\\', f'{b1}\\\\{b2}', k1, semi_end, list_a, 'gpg-agent', flow_last + '}',  # as before
           s1, s3, s5, list_c, '[' + fs1, f'[{fs3}]', list_e, y1, y5 + '\\']  # a YAML item's cut too
    other = [noted, flow, ini, y3, list_b, 'MADE_UP_PASSWORD_NAME',  # a whole key-file line is a value too
             f'smb_password={k1};{k2}#x', 'smb_password=MADE_UP_PASSWORD_NAME',
             f'{s1};{s2};', f'{s3};{s4}}}', f'{s5};{s6};;', f'{q5},{q6}', f'{list_c};{list_d}', list_d,
             f'[{fs1},{fs2}]', fs1, fs2, fs3, f'{list_e},{list_f}}}', list_f, y7, y8]
    assert set(known) == set(whole + cut + other), sorted(set(known) ^ set(whole + cut + other))
    kept, rules = under_test.KNOWN, under_test.RULES
    under_test.KNOWN, under_test.RULES = known, under_test.compile_rules(known)

    def no_part_left(value, text, out):  # no run of 6 or more letters and digits of the value shows
        assert not [p for p in re.split('[^A-Za-z0-9]+', value) if len(p) >= 6 and p in out], (text, out)
        assert out.endswith(text[text.index(' done'):]) and '[REDACTED:known:' in out, (text, out)
    try:
        for value in whole:
            # the value as each text writes it: bare, JSON-escaped once and twice
            forms = {value, json.dumps(value)[1:-1], json.dumps(json.dumps(value)[1:-1])[1:-1]}
            for text in (f'echo {value} done', json.dumps(f'echo {value} done'),
                         json.dumps(json.dumps(f'echo {value} done'))):
                out = under_test.redact(text, under_test.Stats())
                no_part_left(value, text, out)
                assert not [x for x in forms if x in out], (text, out)
            for n in range(10):  # a stored `"` behind a run of n backslashes, a stored `\` as a run of 1 or more
                text = 'echo ' + value.replace('\\', '\\' * max(n, 1)).replace('"', '\\' * n + '"') + ' done'
                no_part_left(value, text, under_test.redact(text, under_test.Stats()))
            box = [f'echo {value} done']  # the hook's path for a tool's result
            under_test.redact_obj(box, under_test.Stats())
            no_part_left(value, f'echo {value} done', box[0])
    finally:
        under_test.KNOWN, under_test.RULES = kept, rules


test_a_config_lines_value_is_read_whole_and_cut_and_a_yaml_list_item_whole()


def test_a_command_line_with_other_spaces_and_a_duplicated_key_in_every_json_reader_are_read():
    # (1) A string under `args` or `command` whose only spaces are ones shlex does not split at (U+00A0 pasted from a
    # web page, U+3000 from a CJK input method) came back from shlex whole, and harvest_obj read it again for ever:
    # RecursionError, and every value of that file was lost (the env key beside it too). The shell reading that is the
    # string itself is dropped (command_words); the split reading gives the key. (2) A flag's value in double quotes
    # joined to it (`--token="K"`) and one in single quotes as the next item (`'K'`) are stored less their quotes too.
    # (3) A duplicated key's first value is on disk too, so every JSON reader keeps every pair (Obj): Claude Code's
    # config and settings (claude_configs) and pi's models.json (pi_models), as structured() does.
    d = T + '/shell-words'
    os.makedirs(d)
    g = random.Random(2602)
    nb_a, nb_b, env_key, dq, qn, env_a, env_b, set_a, set_b, pi_a, pi_b, url_a, url_b = (
        'Zq' + r(30, rng=g) + '7' for _ in range(13))
    mcp = d + '/mcp.json'
    with open(mcp, 'w') as f:
        json.dump({'mcpServers': {
            'nbsp-args': {'command': 'npx', 'args': ['-y', 'made-up-mcp', f'--api-key\u00a0{nb_a}']},
            'ideographic': {'command': f'npx\u3000-y\u3000made-up-mcp\u3000--api-key\u3000{nb_b}'},
            'env': {'command': 'made-up-mcp', 'env': {'MADE_UP_API_KEY': env_key}},
            'dq-joined': {'command': 'made-up-mcp', 'args': [f'--token="{dq}"']},
            'quoted-next': {'command': 'made-up-mcp', 'args': ['--api-key', f"'{qn}'"]}}}, f)
    claude = d + '/settings.json'  # written by hand: json.dump can't write a duplicated key
    with open(claude, 'w') as f:
        f.write('{"mcpServers": {"dup": {"command": "made-up-mcp", "env": {"MADE_UP_API_KEY": "%s", '
                '"MADE_UP_API_KEY": "%s"}}}, "env": {"API_TOKEN": "%s", "API_TOKEN": "%s"}}'
                % (env_a, env_b, set_a, set_b))
    models = d + '/models.json'
    with open(models, 'w') as f:
        f.write('{"providers": {"made-up": {"baseUrl": "https://made-up-user:%s@llm.example/v1", "apiKey": "%s",'
                ' "baseUrl": "https://made-up-user:%s@llm.example/v2", "apiKey": "%s"}}}' % (url_a, pi_a, url_b, pi_b))
    under_test.SOURCES = {'structured': [mcp], 'claude_configs': [claude], 'pi_models': [models]}
    try:
        known, keys, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    stored = {nb_a, nb_b, env_key, dq, f'"{dq}"', qn, f"'{qn}'", env_a, env_b, set_a, set_b, pi_a, pi_b, url_a, url_b}
    assert set(known) == stored, sorted(set(known) ^ stored)
    assert dict(per_file) == {mcp: 7, claude: 4, models: 4}, per_file


test_a_command_line_with_other_spaces_and_a_duplicated_key_in_every_json_reader_are_read()


config = T + '/hk.toml'
with open(config, 'w') as f:
    f.write('ntfy_url = "https://push.example/madeuptopicname"\nname = "plainwordinthere"\n'
            '[tokens]\na = "madeuptokenvalue1"\nother = "madeuptokenvalue2"\n')
under_test.SOURCES = {'housekeepd': [config]}
known = under_test.harvest([])[0]
for value in ('madeuptopicname', 'madeuptokenvalue1', 'madeuptokenvalue2'):
    assert value in known, value
assert 'plainwordinthere' not in known and 'https://push.example/madeuptopicname' not in known


def test_minted_tokens_stay_out_of_fixed_and_claudes_temporary_is_not_read():
    # A login's access and refresh tokens in opencode's database (the account tables' columns, an OAuth credential's
    # `access` and `refresh`) are redacted but not in `fixed`, the fingerprint's input: opencode mints them again on each
    # refresh, and in `fixed` each refresh would start a key search. An API key stays in `fixed`. (That a new value in
    # `fixed` starts one is pinned in test_key_change.py.) And Claude Code's temporary
    # `.claude.json.tmp.*`, which the config glob matches, is not read: it holds the config's values and is renamed
    # over it at once.
    d = T + '/minted'
    os.makedirs(d)
    g = random.Random(38)  # a generator of its own: the suite's shared one keeps its sequence for the tests after
    api, access, refresh, acct, rtok, kept, temp = ('Zq' + r(30, rng=g) + '7' for _ in range(7))
    c = sqlite3.connect(d + '/opencode.db')
    c.execute('create table credential (value text)')
    c.execute('create table account (access_token text, refresh_token text)')
    c.execute('insert into credential values (?)', (json.dumps({'type': 'api', 'key': api}),))
    c.execute('insert into credential values (?)', (json.dumps({'type': 'oauth', 'access': access, 'refresh': refresh, 'expires': 1}),))
    c.execute('insert into account values (?, ?)', (acct, rtok))
    c.commit()
    c.close()
    for name, value in (('.claude.json', kept), ('.claude.json.tmp.4242.0123456789ab', temp)):
        with open(d + '/' + name, 'w') as f:
            json.dump({'mcpServers': {'x': {'env': {'API_TOKEN': value}}}}, f)
    under_test.SOURCES = {'opencode_db': [d + '/opencode.db'], 'claude_configs': [d + '/.claude.json*']}
    try:
        known, _, per_file, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    assert {api, access, refresh, acct, rtok, kept} <= set(known) and temp not in known, sorted(per_file)
    assert api in fixed and kept in fixed and not {access, refresh, acct, rtok} & fixed
    assert not [label for label, _ in per_file if '.tmp.' in label], per_file


test_minted_tokens_stay_out_of_fixed_and_claudes_temporary_is_not_read()


def test_a_key_that_a_login_holds_too_in_opencodes_database_is_hand_kept():
    # A value that is a login's `access` in opencode's database and also another credential's API key is hand-kept,
    # though the login's row comes first (hand_kept, as for pi's and opencode's auth.json); the key name shown for it is
    # still the first it was met under.
    d = T + '/minted-both'
    os.makedirs(d)
    g = random.Random(67)
    both, refresh = ('Zq' + r(30, rng=g) + '7' for _ in range(2))
    c = sqlite3.connect(d + '/opencode.db')
    c.execute('create table credential (value text)')
    for value in ({'type': 'oauth', 'access': both, 'refresh': refresh, 'expires': 1}, {'type': 'api', 'key': both}):
        c.execute('insert into credential values (?)', (json.dumps(value),))
    c.commit()
    c.close()
    under_test.SOURCES = {'opencode_db': [d + '/opencode.db']}
    try:
        known, keys, _, fixed = under_test.harvest([])
    finally:
        under_test.SOURCES = {}
    assert set(known) == {both, refresh} and fixed == {both} and keys[both] == 'access', (keys, fixed)


test_a_key_that_a_login_holds_too_in_opencodes_database_is_hand_kept()


def name_test_alone(v):
    """The name test alone, on any name-shaped value: cut as a camelCase name is (digits join a lower-case run and cut
    an upper-case one)."""
    return bool(under_test.NAME_LIKE.fullmatch(v)) and under_test.is_secret_name(v)


def test_a_random_key_in_five_common_shapes_holding_a_secret_word_is_stored():
    # keep()'s name test is for a value that names a secret (an environment variable's name), and a random key holds
    # `Pw`, `auth` or `KEY` among its characters by chance. Run on every name-shaped value, it dropped 0.30% of random
    # 20-character letters-and-digits keys, 0.57% of 40-character ones, about as many (0.55-0.59%) of 40-character ones
    # with `-` and `_`, 0.11% of 32-character base32 secrets (upper case, which the name test alone cuts at its digits)
    # and 2.6% of JWTs, which were then never masked by value (200,000 made-up keys of each). None of these five shapes is
    # a variable's name, so none is dropped now; a random upper-case key with `_` can be (under 0.01%, keep()'s comment),
    # so it is not swept here. The floor: at this seed that test drops 57, 108, 114, 25 and 515 of each shape's 20,000
    # keys, in the order below (base32's 25 the fewest, as its rate gives about 22), so each sweep can fail on that test;
    # 20 is under the fewest.
    g = random.Random(1206)  # a generator of its own: the suite's shared one keeps its sequence for the tests after
    b64u, b32 = alnum + '-_', string.ascii_uppercase + '234567'
    shapes = {'letters and digits, 20': lambda: r(20, rng=g), 'letters and digits, 40': lambda: r(40, rng=g),
              'letters, digits, - and _, 40': lambda: r(40, b64u, rng=g), 'base32, 32': lambda: r(32, b32, rng=g),
              'JWT': lambda: 'eyJ' + r(33, b64u, rng=g) + '.eyJ' + r(80, b64u, rng=g) + '.' + r(43, b64u, rng=g)}
    for shape, make in shapes.items():
        keys = [make() for _ in range(20000)]
        assert sum(map(name_test_alone, keys)) >= 20, shape
        dropped = [k for k in keys if under_test.keep(k, True) is None]
        assert not dropped, (shape, len(dropped), dropped[:3])


test_a_random_key_in_five_common_shapes_holding_a_secret_word_is_stored()


def test_a_stored_key_holding_a_secret_word_is_stored_from_configs_and_opencodes_database_and_a_variables_name_is_not():
    # Through harvest: a key the name test alone would drop, in each kind of source that runs the name test (a JSON,
    # .env and YAML config, housekeepd's token table, Claude Code's config env, opencode's database; a key file's lines
    # skip it), is stored, as are a person's passwords made of lower-case words or of one upper-case word; a value naming a secret
    # as an environment variable's name is not, nor one with a digit in a plain word (S3_ACCESS_KEY, OAUTH2_TOKEN,
    # dropped for their KEY and TOKEN) or after its secret word (API_KEY1, API_KEY12, DB_PASSWORD1_FILE: the digits a
    # word ends in are not read; housekeepd's table holds one too). An upper-case key with `_` is read by its words, so
    # the digits inside a word neither cut it (`PW` in K7PW3X) nor go from it (KE5Y is no KEY), and a value that is a
    # name only in part (AB_CDEFG_pW, whose last word is not upper case) is not read as one.
    g = random.Random(1207)
    pw, auth, key = 'Zq3PwX' + r(14, rng=g), 'authX' + r(14, rng=g), 'Zq3KeyX' + r(14, rng=g)
    salt, api, token = 'Zq' + r(6, rng=g) + '-SaltX' + r(8, rng=g), 'Zq3AuthX' + r(14, rng=g), 'Zq3PassX' + r(14, rng=g)
    jwt = 'eyJ' + r(20, rng=g) + '.eyJ3PwX' + r(40, rng=g) + '.' + r(30, rng=g)
    hk = 'Zq3CookieX' + r(14, rng=g)
    upper = 'K7PW3X_KE5Y_Q9ZT4M8RB2'
    keys = [pw, auth, key, salt, api, token, jwt, hk, upper]
    # a person's passwords: of lower-case words, or one upper-case word (a name has two or more, OPENAI_API_KEY)
    words = ['hunter-password', 'correct_horse_salt_battery', 'ADMIN2024PASSWORD']
    assert all(name_test_alone(k) for k in keys + words), [name_test_alone(k) for k in keys + words]
    names = ['OPENAI_API_KEY', 'GITHUB_TOKEN', 'S3_ACCESS_KEY', 'OAUTH2_TOKEN', 'OPENCODE_TOKEN',
             'AWS_SECRET_ACCESS_KEY', 'API_KEY1', 'API_KEY12', 'DB_PASSWORD1_FILE']
    part_name = 'AB_CDEFG_pW'  # the name test alone stores it too (lower case at its end): not in `keys`
    d = T + '/names'
    os.makedirs(d)
    with open(d + '/app.json', 'w') as f:
        json.dump({'providers': {'a': {'apiKey': pw}, 'b': {'apiKeyEnv': 'OPENAI_API_KEY'}}, 'token': jwt,
                   'password': words[1]}, f)
    with open(d + '/app.env', 'w') as f:
        f.write(f'SERVICE_TOKEN={auth}\nTOKEN_VAR=GITHUB_TOKEN\nDB_PASSWORD={words[0]}\nAPP_SECRET={upper}\n'
                f'ROOT_PASSWORD={words[2]}\nDIGIT_TOKEN_VAR=API_KEY1\nDIGITS_TOKEN_VAR=API_KEY12\n'
                f'PART_TOKEN={part_name}\n')
    with open(d + '/config.yaml', 'w') as f:
        f.write(f'api-keys:\n  - {key}\n  - S3_ACCESS_KEY\n  - DB_PASSWORD1_FILE\n')
    with open(d + '/hk.toml', 'w') as f:
        f.write(f'[tokens]\na = "{hk}"\nname = "API_KEY1"\n')
    with open(d + '/.claude.json', 'w') as f:
        json.dump({'mcpServers': {'x': {'env': {'API_TOKEN': salt, 'TOKEN_NAME': 'OAUTH2_TOKEN',
                                                'AWS_KEY_VAR': 'AWS_SECRET_ACCESS_KEY'}}}}, f)
    c = sqlite3.connect(d + '/opencode.db')
    c.execute('create table credential (value text)')
    for value in ({'type': 'api', 'key': api}, {'type': 'wellknown', 'key': 'OPENCODE_TOKEN', 'token': token}):
        c.execute('insert into credential values (?)', (json.dumps(value),))
    c.commit()
    c.close()
    under_test.SOURCES = {'structured': [d + '/app.json', d + '/app.env', d + '/config.yaml'],
                          'housekeepd': [d + '/hk.toml'], 'claude_configs': [d + '/.claude.json'],
                          'opencode_db': [d + '/opencode.db']}
    try:
        known = under_test.harvest([])[0]
    finally:
        under_test.SOURCES = {}
    missing = [k for k in keys + words + [part_name] if k not in known]
    assert not missing, missing
    stored_names = [n for n in names if n in known]
    assert not stored_names, stored_names


test_a_stored_key_holding_a_secret_word_is_stored_from_configs_and_opencodes_database_and_a_variables_name_is_not()

# The key folder: a bare file gives its lines; a file STRUCTURED names is read only as structured; a URL line is a
# value like any other line, stored whole, and its key-shaped path and query parts are values too (test_keys.py's
# capability-URL test); its host and its plain words are not (they would wipe ordinary words).
os.makedirs(T + '/keys')
with open(T + '/keys/topic', 'w') as f:
    f.write('madeupkeytopic\nhttps://api.example.com/v1/chat/completions\n')
with open(T + '/keys/smb', 'w') as f:
    f.write('username=madeupsmbuser\npassword=' + 'madeupsmbpass1\n')
under_test.SOURCES = {'bare': [T + '/keys/**'], 'structured': [T + '/keys/smb']}
known = under_test.harvest([])[0]
# a whole line of a key file is a value, a URL too; a structured file is read as structured: no 'username=…'
assert set(known) == {'madeupkeytopic', 'https://api.example.com/v1/chat/completions', 'madeupsmbpass1'}, sorted(known)

# A private key file in the key folder: its lines are known values, and the first body line is the same in every
# unencrypted ed25519 key. The other key's block must still go whole (the private-key rules run before `known`),
# and the armour lines are no known values.
OSSH_FIRST = 'b3BlbnNzaC1r' + 'ZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW'  # the public format prefix


def made_up_key():
    body = [OSSH_FIRST] + [r(70, alnum + '+/') for _ in range(3)] + [r(14, alnum + '+/') + '==']
    return body, '-----BEGIN OPENSSH PRIVATE KEY-----\n' + '\n'.join(body) + '\n-----END OPENSSH PRIVATE KEY-----\n'


body_a, key_a = made_up_key()
body_b, key_b = made_up_key()
os.makedirs(T + '/keys2')
with open(T + '/keys2/id_a', 'w') as f:
    f.write(key_a)
under_test.SOURCES = {'bare': [T + '/keys2/*']}
known = under_test.harvest([])[0]
assert set(known) == set(body_a), sorted(known)  # the body lines only: no BEGIN or END armour line
under_test.KNOWN = known
under_test.RULES = under_test.compile_rules(known)
for label, mk in (('plain', lambda t: t), ('json', lambda t: json.dumps(t)[1:-1])):
    for name, k, body in (('A', key_a, body_a), ('B', key_b, body_b)):
        out = under_test.redact('before ' + mk(k) + ' after', under_test.Stats())
        assert out.startswith('before [REDACTED:private-key]') and out.endswith(' after'), (label, name, out)
        for line in body:
            assert line not in out, (label, name, line)
out = under_test.redact('config ' + OSSH_FIRST + ' end', under_test.Stats())  # a known value, no key block
assert out == f'config [REDACTED:known:{known[OSSH_FIRST]}] end', out
out = under_test.redact('the line -----BEGIN OPENSSH PRIVATE KEY----- opens a key', under_test.Stats())
assert '[REDACTED' not in out, out
under_test.SOURCES = {}

# The rules run on the original text and their hits merge into spans, so one rule's match never hides another's.
# A key cut short (`head -4`: no END line) is followed by a token: the no-END rule eats the token's letters, and
# the token's own rule still has to cover the rest.
user_k, val_k = 'madeupuser1', 'Zk8' + r(12) + '7'
kn = dict(known)
kn.update({user_k: 'keys/u', val_k: 'keys/v'})
under_test.KNOWN = kn
head4 = '\n'.join(['-----BEGIN OPENSSH PRIVATE KEY-----'] + body_b[:3])
tokens = {'github-token': 'ghp_' + r(36), 'google-api-key': 'AIza' + r(35), 'anthropic-key': 'sk-ant-api03-' + r(40),
          'known value': val_k}
under_test.RULES = under_test.compile_rules(kn)
for sep in ('\n', ' ', '\n\n'):
    for what, tok in tokens.items():
        out = under_test.redact('x ' + head4 + sep + tok + ' tail', under_test.Stats())
        assert tok not in out and not any(t in out for t in (tok[:6], tok[-6:])), (what, out)
        assert not any(line in out for line in body_b[:3]), (what, out)
        assert out.startswith('x [REDACTED:private-key]'), (what, out)
        spans = find_spans('x ' + head4 + sep + tok + ' tail', under_test.Stats())
        assert len(spans) == 1 and spans[0][1] >= 2 + len(head4) + len(sep) + len(tok), (what, spans)
for tail in ('password: Qx7' + r(9), 'token="Qx7' + r(9) + '"', 'https://u:Qx7' + r(9) + '@host/'):
    out = under_test.redact(head4 + '\n' + tail + '\n', under_test.Stats())
    assert 'Qx7' not in out and not any(line in out for line in body_b[:3]), out
# a known value that is no secret by itself (a user name) must not break the URL-password rule
pw_u = 'Qx7' + r(9)
out = under_test.redact(f'git clone https://{user_k}:{pw_u}@host/x', under_test.Stats())
assert pw_u not in out and 'REDACTED:url-password' in out, out
# the same text twice: each secret is named after the widest hit, and counted once
st = under_test.Stats()
under_test.redact('a ' + val_k + ' b ' + val_k, st)
assert st.known[val_k] == 2 and st.total == 2, st.known

# A key whose first line a known marker already replaces, the rest shown: the next scrub (and the hook) takes the
# whole block.
under_test.RULES = under_test.compile_rules(kn)
marker = '[REDACTED:known:keys2/id_a]'
split = '\n'.join(['-----BEGIN OPENSSH PRIVATE KEY-----', marker] + body_b[1:] + ['-----END OPENSSH PRIVATE KEY-----'])
for text_in in (split, json.dumps(split)[1:-1], json.dumps(json.dumps(split))[1:-1]):
    out = under_test.redact('a ' + text_in + ' b', under_test.Stats())
    assert out == 'a [REDACTED:private-key] b' or (out.startswith('a ') and '[REDACTED:private-key]' in out
                                                   and not any(line in out for line in body_b[1:])), out
out = under_test.redact('\n'.join(['-----BEGIN OPENSSH PRIVATE KEY-----', marker] + body_b[1:4]) + '\n',
                             under_test.Stats())  # and no END line
assert not any(line in out for line in body_b[1:4]) and 'REDACTED:private-key' in out, out

# A key inside JSON inside JSON: `\\n` between its lines
double = json.dumps(json.dumps(key_b))[1:-1]
assert '\\\\n' in double
under_test.RULES = under_test.compile_rules(kn)
out = under_test.redact('"' + double + '"', under_test.Stats())
assert out.count('[REDACTED:private-key]') == 1 and not any(line in out for line in body_b), out
assert len(out) < 80, out  # only the quotes and the final \\n are left
out = under_test.redact('"' + double[:double.index('\\\\n', 120)] + '"', under_test.Stats())  # no END line
assert not any(line in out for line in body_b[:3]), out

# The key folder is read whole: a subfolder and a dotfile too. A bare file's name=value line also gives its value.
os.makedirs(T + '/keys3/sub/deeper')
with open(T + '/keys3/sub/deeper/.hidden', 'w') as f:
    f.write('madeuphiddenvalue1\n')
with open(T + '/keys3/plain', 'w') as f:
    f.write('PASSWORD=' + '"madeupbarepw99"\nusername=madeupbareuser\n')
under_test.SOURCES = {'bare': [T + '/keys3/**']}
known = under_test.harvest([])[0]
assert 'madeuphiddenvalue1' in known and 'madeupbarepw99' in known, sorted(known)
assert 'madeupbareuser' not in known, sorted(known)  # a name that doesn't say it is secret
under_test.SOURCES = {}

# A dotenv file's multi-line key (python-dotenv): the name and the opening quote on the BEGIN line, the closing quote on
# the END line. Those two lines are armour, no secret: kept as values they hid their own text in code and docs. The body
# lines are values.
os.makedirs(T + '/keys3b')
dotenv_body = [r(64, alnum + '+/') for _ in range(2)]
with open(T + '/keys3b/app.env', 'w') as f:
    f.write('APPLE_KEY="-----BEGIN PRIVATE KEY-----\n' + '\n'.join(dotenv_body) + '\n-----END PRIVATE KEY-----"\n'
            "export OTHER_KEY='-----BEGIN EC PRIVATE KEY-----\n" + dotenv_body[0][::-1] + "\n-----END EC PRIVATE KEY-----'\n")
under_test.SOURCES = {'bare': [T + '/keys3b/**']}
known = under_test.harvest([])[0]
assert not [v for v in known if '-----' in v], [len(v) for v in known if '-----' in v]
assert all(b in known for b in dotenv_body + [dotenv_body[0][::-1]]), len(known)
under_test.SOURCES = {}

# The same with the other separators a config may use (`:`, `:=`, `=>`): a YAML `key: "-----BEGIN ...`, double- and
# single-quoted, keeps no armour line as a value either.
os.makedirs(T + '/keys3c')
yaml_body = [r(64, alnum + '+/') for _ in range(2)]
with open(T + '/keys3c/app.yaml', 'w') as f:
    f.write('signing_key: "-----BEGIN PRIVATE KEY-----\n' + '\n'.join(yaml_body) + '\n-----END PRIVATE KEY-----"\n'
            "other_key: '-----BEGIN EC PRIVATE KEY-----\n" + yaml_body[0][::-1] + "\n-----END EC PRIVATE KEY-----'\n"
            'GO_KEY := "-----BEGIN RSA PRIVATE KEY-----\n' + yaml_body[1][::-1] + '\n-----END RSA PRIVATE KEY-----"\n'
            "perl_key => '-----BEGIN OPENSSH PRIVATE KEY-----\n" + yaml_body[0][1:] + "\n-----END OPENSSH PRIVATE KEY-----'\n")
under_test.SOURCES = {'bare': [T + '/keys3c/**']}
known = under_test.harvest([])[0]
assert not [v for v in known if '-----' in v], [len(v) for v in known if '-----' in v]
assert all(b in known for b in yaml_body + [yaml_body[0][::-1], yaml_body[1][::-1], yaml_body[0][1:]]), len(known)
under_test.SOURCES = {}

# A tab-separated key file keeps a line's last field; an armour line there was stored as a value.
os.makedirs(T + '/keys3d')
tsv_body = [r(64, alnum + '+/') for _ in range(2)]
with open(T + '/keys3d/keys.tsv', 'w') as f:
    f.write('signer\t-----BEGIN PRIVATE KEY-----\n' + ''.join(f'signer\t{b}\n' for b in tsv_body)
            + 'signer\t-----END PRIVATE KEY-----\n')
under_test.SOURCES = {'bare': [T + '/keys3d/**']}
known = under_test.harvest([])[0]
assert not [v for v in known if '-----' in v], [len(v) for v in known if '-----' in v]
assert all(b in known for b in tsv_body), len(known)
under_test.SOURCES = {}

# The key folder walk: no .git, a symlinked folder once, a loop ends. A bare file's whole lines are kept as they are
# (a base64 line may start with '/', a name-like line or a plain word is a value too), its name=value values too.
os.makedirs(T + '/keys4/real')
os.makedirs(T + '/keys4/.git')
with open(T + '/keys4/real/f', 'w') as f:
    f.write('madeuprealvalue1\n')
with open(T + '/keys4/.git/config', 'w') as f:
    f.write('madeupgitjunk1\n} else {madeupjunk2\n[remote "origin"]\n\turl = https://bob:' + 'GitCfgPw12345@host/x.git\n')
with open(T + '/keys4/.git-credentials', 'w') as f:
    f.write('https://alice:' + 'GitCredsPw9876@host\n')
os.symlink(T + '/keys4/real', T + '/keys4/link')   # the same folder twice
os.symlink(T + '/keys4', T + '/keys4/real/loop')   # a loop
slash_line = '/' + r(59, alnum + '+/')
with open(T + '/keys4/bare', 'w') as f:
    f.write(slash_line + '\nMyKeyIsGreat2024\nghost.token.v2\nGITHUB_TOKEN\naccess_token\nAuthorizationHeader\n'
            'x-api-key\nauth-token\nprivate-key\nhunter-password\ncorrecthorsepassword\nSunshine\n'
            'smb_password=' + 'Sunshine2\napi_token=hunterwords\n'
            'auth_token=Zq7' + r(10) + '\n')
with open(T + '/keys4/.gitignore', 'w') as f:
    f.write('madeupignoreline1\n')
under_test.SOURCES = {'bare': [T + '/keys4/**']}
known, _, per_file, _ = under_test.harvest([])
assert 'madeuprealvalue1' in known and not any('madeup' + j in known for j in ('gitjunk1',)), sorted(known)
assert not any('madeupjunk2' in v for v in known), sorted(known)  # nothing from .git
assert sum(1 for label, n in per_file if label.endswith('/f')) == 1, per_file  # the linked folder is read once
assert slash_line in known and 'MyKeyIsGreat2024' in known and 'ghost.token.v2' in known, sorted(known)
assert all(v in known for v in ('GITHUB_TOKEN', 'access_token', 'AuthorizationHeader', 'x-api-key', 'auth-token',
                                'private-key', 'hunter-password', 'correcthorsepassword', 'Sunshine')), sorted(known)
# every whole line of a key file is a stored value, whatever it looks like (the cost: a label line is known)
assert 'madeupignoreline1' not in known, sorted(known)  # .gitignore
assert 'GitCredsPw9876' in known and 'GitCfgPw12345' in known, sorted(known)  # .git-credentials, .git/config
assert not any('repositoryformatversion' in v or 'origin' in v for v in known), sorted(known)
assert 'Sunshine2' in known and 'hunterwords' in known  # not strict: smbclient -U ops%Sunshine must be hidden
assert any(v.startswith('Zq7') and len(v) == 13 for v in known), sorted(known)
under_test.SOURCES = {}

# Every whole line of a key file is a value, however it looks: a prefix, a number, a URL; `# ` starts a comment.
# The value of a `name: value` line skips the secret-name test.
shapes_k = {'hash': '#Hk7' + r(9), 'dollar': '$x9Pq' + r(9), 'slash': '/notbase64!' + r(8), 'tilde': '~' + r(10),
            'number': '48151623', 'dashes': '1234-5678', 'spaced': '9306 4417', 'url': 'https://host.example/' + r(10)}
os.makedirs(T + '/keys5')
with open(T + '/keys5/shapes', 'w') as f:
    f.write('# a comment here\n#\n' + '\n'.join(shapes_k.values()) + '\nshort\npassword: correcthorse' + 'password\n'
            'token=hunter-pass' + 'word\nchangeme\n')
under_test.SOURCES = {'bare': [T + '/keys5/**']}
known = under_test.harvest([])[0]
for what, v in shapes_k.items():
    assert v in known, (what, sorted(known))
assert 'a comment here' not in known and '# a comment here' not in known and 'short' not in known, sorted(known)
assert 'changeme' not in known                       # a placeholder word stays out
assert 'correcthorsepassword' in known and 'hunter-password' in known, sorted(known)
under_test.SOURCES = {}


def test_a_value_counts_whatever_it_starts_with_but_a_reference_or_a_path():
    # A key file's `name: value` and a config's: a password may start with `/` or `~`, as 1 in 64 base64 keys does with `/`. In
    # both, `$NAME`, `{env:NAME}` and `<your key>` stand for a value, and a path is none: its start would hide `/var/lib`
    # wherever it shows.
    g = random.Random(328)
    keys = {c: c + r(5, rng=g) + '7' + r(12, rng=g) for c in ('/', '~', '$', '{', '<')}
    keys['//'] = '/' + r(5, rng=g) + '/Ab3' + r(12, rng=g)  # a second `/` in a key's shape
    keys['one'] = '/summer2026!pass'  # no second `/`, so no path, though its first part has a digit
    paths = ['/var/lib/app2026data01/key', '~/.ssh/id_ed25519_2026ab', './certs/server2026ab', '../x/server2026ab', '//198.51.100.1/share2026ab',
             '/volume1/docker/app/logs/access.log', '/volume1/photos/2026', '~/app2026/data/x']
    text = ''.join(f'a{i}_password: {v}\n' for i, v in enumerate([*keys.values(), *paths]))
    folder = T + '/starts'
    os.makedirs(folder)
    for name in ('bare', 'structured'):
        with open(f'{folder}/{name}', 'w') as f:
            f.write(text + '==========\n')
        under_test.SOURCES = {name: [f'{folder}/{name}']}
        known = under_test.harvest([])[0]
        under_test.SOURCES = {}
        assert {c for c, v in keys.items() if v in known} == {'/', '~', '//', 'one'}, (name, sorted(known))
        assert not set(paths) & known.keys() and '==========' not in known, (name, sorted(known))
    # A script or a template among the key files (an env file, say) refers to keys kept elsewhere, or leaves a place for
    # one: stored, a reference would be masked in every script and doc that holds the same words. Quoted and not: an
    # unquoted value is cut at its first space
    refs = ['$OPENROUTER_KEY', '$(cat ~/keys/github)', '${DB_PASSWORD}', '${GITHUB_TOKEN:-}', '$HOME/keys/token',
            '$HOME/.ssh/id_ed25519_2026ab', '$HOME/data2/keys/token', '$(openssl rand -hex 32)',
            '$(gcloud auth print-access-token)', '$(security find-generic-password -w x)', '$db_password', '$password',
            '$USER:$PASSWORD', '{{ vault_db_password }}', '<your-api-token>', '$dbPassword', '$KEY_ID-$SECRET', '{env:API_TOKEN}']
    xq = '$Xq7' + r(12, rng=g) + '9a'
    text = ''.join(f'export T{i}_TOKEN="{v}"\nexport U{i}_TOKEN={v}\n' for i, v in enumerate(refs))
    text += 'DATABASE_URL="postgres://app:${DB_PASSWORD}@db/app"\nown_password: $ecretPass99!x\nother_token=' + xq + '\n'
    for name in ('bare', 'structured'):
        with open(f'{folder}/{name}', 'w') as f:
            f.write(text)
        under_test.SOURCES = {name: [f'{folder}/{name}']}
        known = under_test.harvest([])[0]
        under_test.SOURCES = {}
        assert not (set(refs) | {v.split()[0] for v in refs}) & known.keys(), (name, sorted(known))
        assert not {'$ecretPass99!x', xq} & known.keys(), (name, sorted(known))  # the price: a password that starts so


test_a_value_counts_whatever_it_starts_with_but_a_reference_or_a_path()


def test_a_stored_jwts_header_is_public():
    # A JWT's first part names the algorithm and is the same in every JWT of a kind: alone, in a doc's example, it is no cut of one
    g = random.Random(9)
    header = 'eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9'
    jwt = header + '.eyJ' + r(60, rng=g) + '.' + r(43, rng=g)
    real = under_test.KNOWN, under_test.RULES
    under_test.KNOWN = {jwt: 'keys/login'}
    under_test.RULES = under_test.compile_rules(under_test.KNOWN)
    shown = [under_test.redact(f'a {t} b', under_test.Stats()) == f'a {t} b' for t in
             (header, header + '...', jwt[:len(header) + 8], jwt[:len(header) + 9], jwt[:len(header) + 9] + '...', jwt[-20:], jwt)]
    under_test.KNOWN, under_test.RULES = real
    under_test.scanned.cache_clear()
    under_test.known_value.cache_clear()
    assert shown == [True, True, True, False, False, False, False], shown


test_a_stored_jwts_header_is_public()

# The block rules stay linear on blocks cut short: 2,000 of them, and 3,000 BEGIN lines with no END at all (10 s before
# the first rule stopped at the next BEGIN, 7 to 10 s on these inputs). Measured with the stop: 0.05 to 0.3 s of CPU; 3
# s is 10 times that and a third of the broken time. CPU time (time.process_time), not wall time: on a busy host a
# wall-clock bound flakes (4.5 s wall for 0.3 s of CPU). The same holds for every bound below that times our own code.
under_test.RULES = under_test.compile_rules({})
BEGIN = '-----BEGIN OPENSSH PRIVATE KEY-----'
for what, many in (('two body lines', ''.join(f'{BEGIN}\n{r(70, alnum + "+/")}\n{r(70, alnum + "+/")}\n'
                                              for _ in range(2000))),
                   ('marker', ''.join(f'{BEGIN}\n[REDACTED:known:keys/x]\n' for _ in range(2000))),
                   ('bare BEGIN lines', BEGIN.join(['\n'] * (3000 + 1))),
                   ('3,000 BEGIN + body, no END', ''.join(f'{BEGIN}\n{r(70, alnum + "+/")}\n' for _ in range(3000)))):
    t0 = time.process_time()
    out = under_test.redact(many, under_test.Stats())
    took = time.process_time() - t0
    assert took < 3, (what, took)
    assert BEGIN not in out or what != 'two body lines', what

# grep -rn output of a key: every line has the path in front, and the path has an `_` in it
under_test.RULES = under_test.compile_rules(kn)
grep_out = '\n'.join(f'/srv/keys_old/id_ed25519:{i + 1}:{l}' for i, l in
                     enumerate(['-----BEGIN OPENSSH PRIVATE KEY-----'] + body_b + ['-----END OPENSSH PRIVATE KEY-----']))
out = under_test.redact(grep_out, under_test.Stats())
assert not any(line in out for line in body_b), out

# --- prefixed keys: a private key with a prefix, a quote mark or a colour code on every line (the private-key rule).
# Every key is made up: an OpenSSH-shaped one (its public first line, 70-wide lines) and a PKCS#8-shaped one (64-wide),
# each with a short last line. A body line holds both cases, as every real one does.
B64 = alnum + '+/'


def both_cases(n):
    while True:
        v = r(n, B64)
        if re.search('[a-z]', v) and re.search('[A-Z]', v):
            return v


def armoured(kind, body, end=True):
    return '\n'.join([f'-----BEGIN {kind}-----'] + body + ([f'-----END {kind}-----'] if end else [])) + '\n'


def per_line(pre, suf=''):  # the text ends with a newline; each of its lines gets the prefix and the suffix
    return lambda t: ''.join(pre(i) + line + suf + '\n' for i, line in enumerate(t.split('\n')[:-1]))


def journal(i):
    return f'2026-11-08T10:00:{i % 60:02d}+0000 host-01 sshd-keygen[1234]: '


PREFIXED_SHAPES = {
    'journal': per_line(journal),
    'journal, 64-char host': per_line(lambda i: f'2026-11-08T10:00:{i % 60:02d}+0000 {"host-01-" + "x" * 56} '
                                                f'systemd-tmpfile[4194304]: '),
    'quote': per_line(lambda i: '> '),
    'quote twice': per_line(lambda i: '>> '),
    'repr list': lambda t: repr(t.splitlines()),
    'readlines repr': lambda t: repr(t.splitlines(True)),
    'json list': lambda t: json.dumps(t.splitlines()),
    'json list, indent 2': lambda t: json.dumps(t.splitlines(), indent=2),
    'git diff colour': per_line(lambda i: '\x1b[32m+', '\x1b[m'),
    'git diff colour, deleted': per_line(lambda i: '\x1b[31m-', '\x1b[m'),  # its END line reads ------END
    'bat gutter': per_line(lambda i: f'\x1b[38;5;246m{i + 1:4d}\x1b[0m \x1b[38;5;246m│\x1b[0m '),
    'compose': per_line(lambda i: '\x1b[36mweb-1  |\x1b[0m '),
    'kubectl prefix': per_line(lambda i: '[pod/web-7d9f8b6c5d-x2x9z/app] '),
    'cat -A': per_line(lambda i: '', '$'),
}
PREFIXED_VARIANTS = {'as is': lambda t: t, 'crlf': lambda t: t.replace('\n', '\r\n'), 'json': json.dumps,
                     'json twice': lambda t: json.dumps(json.dumps(t))}
PX_OSSH = [OSSH_FIRST] + [both_cases(70) for _ in range(5)] + [r(22, B64) + '==']
# A made-up key's first line starts as a real one does (the private-key rule starts a chain after a head at a first
# line's start): an RSA-2048 PKCS#8 key's DER header, built from pieces
PKCS8_FIRST = 'MIIEvQ' + 'IBADAN' + 'BgkqhkiG9w0BAQEFAASC'
PX_PKCS8 = [PKCS8_FIRST + both_cases(32)] + [both_cases(64) for _ in range(5)] + [r(28, B64) + '=']
PX_KEYS = {'openssh': ('OPENSSH PRIVATE KEY', PX_OSSH), 'pkcs8': ('PRIVATE KEY', PX_PKCS8)}


# The terminal codes a reader's terminal drops, by the standard's own shape and not claude_scrub's ANSI: shows() reads
# the output as a person does, so codes left inside a leaking value can't hide the leak from a test.
TERMINAL_CODES = re.compile(r'(?:\x1b\[|\^\[\[|\x9b|\\+(?:u001[bB]|e|033|x1[bB])\[)[0-?]*[ -/]*[@-~]'
                            r'|(?:\x1b|\\+(?:u001[bB]|e|033|x1[bB])|\^\[)[()][0-9A-Za-z]'
                            r'|(?:\x1b|\\+(?:u001[bB]|e|033|x1[bB])|\^\[)\][^\x07\x1b]*?(?:\x07|\^G|\\+(?:u0007|x07|a|007)'
                            r'|(?:\x1b|\^\[|\\+(?:u001[bB]|e|033|x1[bB]))\\+)')


def shows(body, out, width=12):  # any `width` characters of a body line in the output, with its colour codes removed
    out = TERMINAL_CODES.sub('', out)
    return [line for line in body if any(line[i:i + width] in out for i in range(len(line) - width + 1))]


def test_shows_reads_the_output_without_its_colour_codes():
    line = both_cases(40)
    for code in ('\x1b[1;31m', '\x1b[m', '\\u001b[0m', '^[[1m', '\x1b(B', '^[(B', '\x9b1m', '\x1b[38:2::1:2:3m'):
        # a code every 10 characters: no 12 are in a row, so a raw look sees nothing, and a reader sees the whole line
        coded = code.join(line[i:i + 10] for i in range(0, 40, 10))
        assert not any(line[i:i + 12] in coded for i in range(29)), code
        assert shows([line], coded) == [line], code
    short = both_cases(20)
    assert shows([short], short[:10] + '[REDACTED:x]' + short[10:]) == []  # a marker is no code: 10 and 10 characters


test_shows_reads_the_output_without_its_colour_codes()


def px_compile(known=None):
    under_test.KNOWN = dict(known or {})
    under_test.RULES = under_test.compile_rules(under_test.KNOWN)


def px_redact(t):
    return under_test.redact(t, under_test.Stats())


def test_a_private_key_with_a_prefix_or_colour_code_on_every_line_is_hidden():
    px_compile()
    for shape, f in PREFIXED_SHAPES.items():
        for kname, (kind, body) in PX_KEYS.items():
            for end in (True, False):
                shaped = f(armoured(kind, body, end))
                for vname, v in PREFIXED_VARIANTS.items():
                    vt = v('before line 1\n' + shaped + 'after line 2\n')
                    out = px_redact(vt)
                    where = (shape, kname, end, vname)
                    assert not shows(body, out), where
                    lo, hi = vt.index('BEGIN'), vt.index('after line 2')
                    spans = find_spans(vt, under_test.Stats())
                    assert len([s for s in spans if s[0] < hi and s[1] > lo]) == 1, (where, spans)
                    if end:  # with no END line the text that follows within reach goes too (the end of text)
                        head, tail = vt[:vt.index('before line 1') + 13], vt[vt.index('after line 2'):]
                        assert out.startswith(head) and out.endswith(tail), (where, out)


def test_an_encrypted_traditional_key_and_a_pgp_block_with_a_prefix_are_hidden():
    # delta-like: 24-bit colour codes, a gutter, and each line padded to the width in a background colour
    def delta(i):
        return (f'\x1b[38;2;68;68;68m ⋮ \x1b[0m\x1b[38;2;68;68;68m│\x1b[0m\x1b[38;2;68;68;68m{i + 1:4d}\x1b[0m'
                f'\x1b[38;2;68;68;68m│\x1b[0m\x1b[48;2;0;40;0m\x1b[38;2;174;129;255m+')
    delta_shape = lambda t: ''.join(delta(i) + line + ' ' * (100 - len(line)) + '\x1b[0m\n'
                                    for i, line in enumerate(t.split('\n')[:-1]))
    body = [both_cases(64) for _ in range(6)] + [r(20, B64) + '==']  # ciphertext and PGP packets: any start
    trad = ('-----BEGIN RSA PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\nDEK-Info: AES-256-CBC,'
            + r(32, '0123456789ABCDEF') + '\n\n' + '\n'.join(body) + '\n-----END RSA PRIVATE KEY-----\n')
    pgp = ('-----BEGIN PGP PRIVATE KEY BLOCK-----\nComment: made up\n\n' + '\n'.join(body) + '\n=' + r(4, B64)
           + '\n-----END PGP PRIVATE KEY BLOCK-----\n')
    widest = 0
    px_compile()
    for kname, key in (('traditional encrypted', trad), ('pgp', pgp)):
        for shape, f in [('delta', delta_shape)] + list(PREFIXED_SHAPES.items()):  # every short shape
            for vname, v in PREFIXED_VARIANTS.items():
                vt = v('before\n' + f(key) + 'after\n')
                out = px_redact(vt)
                assert not shows(body, out), (kname, shape, vname)
                widest = max(widest, re.search(under_test.PEM_RUN, vt).start() - re.search('PRIVATE KEY', vt).end())
    assert widest > 700, widest  # delta, JSON-escaped twice: the gap the reach has to cover (743 measured)


def test_a_prefixed_key_with_no_end_line_hides_to_the_end_of_the_text():
    px_compile()
    for kname, (kind, body) in PX_KEYS.items():
        shaped = per_line(journal)(armoured(kind, body, end=False))
        for vname, v in PREFIXED_VARIANTS.items():
            out = px_redact(v('x\n' + shaped))  # the text ends after the short last line and its newline
            assert not shows(body, out), (kname, vname, 'ends after the key')
            cut = shaped[:shaped.index(body[2]) + len(body[2]) // 2]  # cut mid-line after the second full line
            out = px_redact(v('x\n' + cut))
            assert not shows(body[:2] + [body[2][:len(body[2]) // 2]], out), (kname, vname, 'cut')


def test_a_prefixed_key_cut_inside_its_first_body_line_is_hidden():
    # A one-line PKCS#8 key (Ed25519's shape) and a longer one, byte-cut inside the first body line: from 16
    # characters of it on, the piece goes (below 16 it holds no private bits).
    one_line = ['MC4C' + 'AQAw' + 'BQYDK2VwBCIEI' + both_cases(43)]
    px_compile()
    for kname, body in (('one-line pkcs8', one_line), ('pkcs8', PX_PKCS8)):
        for shape in ('journal', 'quote', 'bat gutter', 'git diff colour'):
            for vname, v in PREFIXED_VARIANTS.items():
                vt = v('x\n' + PREFIXED_SHAPES[shape](armoured('PRIVATE KEY', body)))
                at = vt.index(body[0])
                for k in range(16, 64, 5):  # the cut is made in the text as printed, escapes and all
                    for tail in ('', '\n', ' \r\n'):  # and printed again: print() or echo adds a newline
                        out = px_redact(vt[:at + k] + tail)
                        assert not shows([body[0][:k]], out), (kname, shape, k, vname, tail)


def test_a_text_cut_inside_the_end_line_of_a_key_shows_no_body_line():
    # Cut at every position (every 3rd, and each of the last 8) from the END line's first dash on, with nothing after
    # the cut, a newline, or a short echo. The last body line is short and in no run, so it went with the END line
    # before, except when the text ended inside the armour: PEM_GAP refuses the dashes, so `\Z` was out of reach (a
    # real-key sweep: 3,425 of 130,476 cuts showed it under the prefixed shapes). The unprefixed shapes are hidden by
    # the one rule.
    shapes = dict(PREFIXED_SHAPES, plain=lambda t: t, indent=per_line(lambda i: '    '))
    px_compile()
    for kname, (kind, body) in PX_KEYS.items():
        for shape, f in shapes.items():
            for variant in ('as is', 'json'):
                shaped = PREFIXED_VARIANTS[variant](f(armoured(kind, body)))
                at = shaped.index('-----END')
                ends = sorted(set(range(at, len(shaped) + 1, 3)) | set(range(len(shaped) - 7, len(shaped) + 1)))
                for n in ends:
                    for after in ('', '\n', '\necho done\n'):
                        out = px_redact('before line\n' + shaped[:n] + after)
                        assert shows(body, out, 8) == [], (kname, shape, variant, n - at, after)
    px_compile(kn)


def test_a_cut_end_line_takes_the_text_after_it_within_reach():
    # Covered up to PEM_REACH of text after it, like a key with no END line (so a `-----` line after a chain of runs,
    # then short text at the end, hides that text: the same reach as a key with no END line).
    px_compile()
    journal_key = PREFIXED_SHAPES['journal'](armoured('PRIVATE KEY', PX_PKCS8))
    cut = journal_key[:journal_key.index('-----END') + 12] + '\n'
    line = '2026-11-08T10:01:00+0000 host-01 app[7]: request done in 12 ms, all fine\n'
    for lines in (1, 12, 14, 15, 16, 30):  # 73 characters a line: 14 lines and the newline fit in the reach, 15 do not
        out = px_redact('before line\n' + cut + line * lines)
        past = 1 + len(line) * lines > under_test.PEM_REACH
        assert shows(PX_PKCS8[:-1] if past else PX_PKCS8, out, 8) == [], lines  # past the reach: as with no END line
        assert out.endswith(line * lines) == past, lines
    px_compile(kn)


def test_a_window_that_ends_before_the_text_is_not_a_cut_end_line_either():
    # The extra rounds hand a rule one line that holds a colour code, followed by armour so that the line's end is not
    # the text's. A cut END line takes the text to its end, so one armour line there would hide what follows the run on
    # that line: two armour lines in a row can't reach the end of the text.
    run = both_cases(70)
    key = '\x1b[1m-----BEGIN PRIVATE KEY-----\x1b[0m ' + run
    tail = ' (words after the run)\n' + 'later line of plain words\n' * 60
    px_compile()
    out = px_redact(key + tail)
    # the key's span ends at its run: the word after it stays (a rule for a key with no END once took the space after it)
    assert out == '\x1b[1m[REDACTED:private-key]' + tail, out[:80]
    px_compile(kn)


def test_a_public_key_line_after_a_cut_or_unended_key_hides_what_it_follows():
    # Public-key blobs are runs. With a blob excluded from the run, a key cut inside its first body line and then a
    # public-key line showed the piece (SEC1 EC and PKCS#8 Ed25519 private bytes), and a key with no END line, then a
    # public key and over PEM_REACH of text, showed its short last line (5,724 of 8,064 and 342 of 504 such cases).
    # Made-up values. Every public-key type: an exclusion of one type's blob start (`AAAAB3NzaC1yc2E` alone, ssh-rsa
    # being the commonest line of an authorized_keys) passed with an ed25519 line only. Each blob is its type's real
    # fixed start (the length and name the wire format begins with) and made-up bytes, about a real key's length.
    import base64, struct
    pubs = {t: t + ' ' + base64.b64encode(struct.pack('>I', len(t)) + t.encode() + bytes(rnd.randrange(256) for _ in range(n))).decode()
            + ' root@host' for t, n in (('ssh-ed25519', 36), ('ssh-rsa', 270), ('ecdsa-sha2-nistp256', 104),
                                        ('sk-ssh-ed25519@openssh.com', 60))}
    body = [PKCS8_FIRST + both_cases(32)] + [both_cases(64) for _ in range(5)] + [r(28, B64) + '=']
    head = '-----BEGIN PRIVATE KEY-----'
    filler = ''.join(f'line {i} of ordinary log text, nothing in it\n' for i in range(30))  # 1.5 KB: over PEM_REACH
    px_compile()
    for kind, pub in pubs.items():
        for shape in ('journal', 'quote', 'bat gutter'):
            f = PREFIXED_SHAPES[shape]
            for k in range(16, 64, 5):  # the cut is inside the first body line, then a public-key line and more text
                out = px_redact('x\n' + f(head + '\n' + body[0][:k] + '\n') + f(pub + '\nafter the keys\n'))
                assert not shows([body[0][:k]], out, 8), (kind, shape, k)
            out = px_redact('x\n' + f(head + '\n' + '\n'.join(body) + '\n') + f(pub + '\n') + f(filler))  # no END line
            assert not shows(body, out, 8), (kind, shape)
    px_compile(kn)


def test_a_text_that_names_a_head_and_ends_in_a_hash_or_a_word_is_kept():
    # Notes naming a head, then ending in a commit hash (one case) or a lowercase word, hold no key: a cut key's first
    # body line holds both cases, so neither is a cut piece. (A note ending in a bare public key is hidden with the text
    # to it, as a run.)
    head = '-----BEGIN OPENSSH PRIVATE KEY-----'
    px_compile()
    for last in ('last deploy: 0a1b2c3d4e5f60718293a4b5c6d7e8f901234567', 'image id 0A1B2C3D4E5F60718293A4B5C6D7E8F9',
                 'the word internationalization', 'sha256:' + r(64, '0123456789abcdef')):
        notes = f'db-02\nbackup key: a file starting {head} in the backup folder\nrotate it in March. ask Sam.\n' + last
        assert px_redact(notes) == notes, last
        assert px_redact(notes + '\n') == notes + '\n', last
    px_compile(kn)


def test_hex_ids_paths_and_one_case_runs_after_a_lone_head_stay():
    hexs = lambda n: r(n, '0123456789abcdef')
    lines = ['-----BEGIN OPENSSH PRIVATE KEY-----']
    for i in range(6):
        lines += [f'{journal(i)}container {hexs(64)} started', f'{journal(i)}pulled sha256:{hexs(64)}',
                  f'{journal(i)}mount /var/lib/docker/overlay2/{hexs(64)}/merged',
                  f'{journal(i)}name {r(70, string.ascii_lowercase)}', f'{journal(i)}iv {r(64, "0123456789ABCDEF")}']
    text = '\n'.join(lines) + '\n'
    px_compile()
    assert px_redact(text) == text


def test_the_key_rule_stops_at_armour_and_at_its_reach_and_reads_past_a_marker():
    J = per_line(journal)
    px_compile()
    key = J(armoured('PRIVATE KEY', PX_PKCS8, end=False))
    cert_body = [both_cases(64) for _ in range(4)]
    out = px_redact(key + J(armoured('CERTIFICATE', cert_body)))
    # the key's full lines go; its short last line shows when no END or end of text comes within reach
    assert not shows(PX_PKCS8[:-1], out) and len(shows(cert_body, out)) == 4, 'certificate'
    line = both_cases(64)
    far = key + J('nothing here, just a line of a log\n' * 30) + journal(0) + line + '\n'
    assert len(far) - len(key) - len(line) > 1025
    out = px_redact(far)
    assert not shows(PX_PKCS8[:-1], out) and line in out, 'reach'
    two = J(armoured('PRIVATE KEY', PX_PKCS8)) + J(armoured('OPENSSH PRIVATE KEY', PX_OSSH))
    assert len(find_spans(two, under_test.Stats())) == 2, 'back to back'
    assert not shows(PX_PKCS8 + PX_OSSH[1:], px_redact(two)), 'back to back'
    body = both_cases(64)  # another scrubber's line where a value stood is a line like any other: the rest of the key goes
    marked = '-----BEGIN PRIVATE KEY-----\n[redacted 1]\n' + journal(1) + body + '\n'
    assert body not in px_redact(marked), "after another scrubber's marker"
    marked = body + '\n[redacted 1]\n' + both_cases(64) + '\n-----END PRIVATE KEY-----\n'
    assert body not in px_redact(marked), "before another scrubber's marker, read back from the END line"


def test_the_key_rule_and_its_mirror_cost_linear_time():
    rule = re.compile(under_test.PRIVATE_KEY)
    chain = '-----BEGIN PRIVATE KEY-----' + (' ' * 1000 + both_cases(64)) * ((1 << 20) // 1064)
    t0 = time.process_time()
    m = rule.search(chain)
    took = time.process_time() - t0
    # 0.042 s of CPU measured for this 1 MiB chain of the widest gaps (best of 3); 1 s is 24 times that. A rule that
    # backtracks over its gaps or rescans the chain per line is quadratic here: minutes, not seconds.
    assert m and m.end() == len(chain) and took < 1, took
    # The mirror on the same chain read from an END line: 0.050 s measured the same way, the same bound (20 times that)
    ended = (both_cases(64) + ' ' * 1000) * ((1 << 20) // 1064) + '-----END PRIVATE KEY-----'
    t0 = time.process_time()
    m = re.search(under_test.MIRROR, ended[::-1])
    took = time.process_time() - t0
    assert m and m.end() == len(ended) and took < 1, took
    px_compile()
    heads = ('-----BEGIN PRIVATE KEY-----' + (both_cases(63) + ' ') * 16) * (256 * 1024 // 1051)
    t0 = time.process_time()
    px_redact(heads)
    took = time.process_time() - t0
    # 0.24 s measured the same way for 256 KiB of heads, each with sixteen runs one short of the whole first line START
    # takes after a head (redact, every rule); 2 s is 8 times that. Each head can try every run in its reach (1024
    # characters), so a quadratic rule costs far more than 2 s here.
    assert took < 2, took


def test_our_own_markers_after_a_lone_head_cost_linear_time():
    # A transcript of this tool's own work: source code naming a key's BEGIN line, then lines holding the marker this
    # tool writes, and no key. A gap that takes each marker two ways (whole, or a character at a time) makes the failing
    # match try 2^k ways for k markers in reach: 20 markers took 11 s, and each one more doubled it. 20 markers: such a
    # rule takes 11 to 13 s here, so it fails in seconds instead of hanging the suite; crossed only whole they cost
    # nothing measurable, and 1 s is far above that and far below such a rule's cost. The rule finds the same here:
    # nothing.
    rule = re.compile(under_test.PRIVATE_KEY)
    head, mark = "x = 'found -----BEGIN PRIVATE KEY----- here'\n", "y = '[REDACTED:key-value]'  # note\n"
    text = head + mark * 20 + "done\n"
    t0 = time.process_time()
    hits = list(rule.finditer(text))
    took = time.process_time() - t0
    assert not hits and took < 1, (len(hits), took)
    # Linear at full size: a head every 28 markers (28 of these lines fill a gap's 1,024-character reach) for 1 MiB.
    # 0.24 to 0.25 s of CPU measured; 2 s is 8 times that, as above.
    text = (head + mark * 28) * ((1 << 20) // len(head + mark * 28))
    t0 = time.process_time()
    hits = list(rule.finditer(text))
    took = time.process_time() - t0
    assert not hits and took < 2, (len(hits), took)
    # a marker inside a key's gap is crossed as any text is
    body = [both_cases(64) for _ in range(3)]
    key = '-----BEGIN PRIVATE KEY-----\n' + body[0] + '\n[REDACTED:known]\n' + body[1] + '\n' + body[2] + '\n'
    m = rule.search(key)
    assert m and m.start() == 0 and m.end() >= key.index(body[2]) + len(body[2]), m


def test_a_string_met_again_is_judged_by_the_rules_of_now():
    # A scan's hits in a string are remembered: a value stored since is found in it all the same, and one gone since is not
    text = 'said Kq' + r(20, rng=random.Random(8)) + ' and no more'
    real = under_test.KNOWN, under_test.RULES
    under_test.SCANNED_MAX = SCANNED_MAX
    under_test.KNOWN = {}
    under_test.RULES = under_test.compile_rules({})
    assert under_test.redact(text, under_test.Stats()) == under_test.redact(text, under_test.Stats()) == text
    under_test.KNOWN = {text.split()[1]: 'keys/a'}
    under_test.RULES = under_test.compile_rules(under_test.KNOWN)
    for _ in range(2):
        st = under_test.Stats()
        assert text.split()[1] not in under_test.redact(text, st) and st.total == 1 and list(st.known) == [text.split()[1]]
    assert under_test.scanned.cache_info().hits == 1
    under_test.KNOWN, under_test.RULES = real
    under_test.scanned.cache_clear()
    under_test.known_value.cache_clear()
    under_test.SCANNED_MAX = 0


test_a_string_met_again_is_judged_by_the_rules_of_now()


def test_no_short_repeated_text_holds_the_hook():
    # Long runs of one shape, each of which took time quadratic in its length or worse. A result past the hook's 30 s goes to the
    # model as it is, whatever else it holds. Sized so that the program before took 3 to 60 s of CPU for each, or GBs of memory;
    # now 0.01 to 0.15 s.
    texts = {'calls': 'pw:' * 30_000 + '(', 'flags': '--token ' + '--token=' * 12_000 + '(', 'jwt': 'eyJ' * 70_000,
             'a header': '-----BEGIN RSA ' + 'PRIVATE KEY-----\nDEK-Info: A,' + 'a1' * 4_000,
             'half markers': ('MAACAQA' + '[REDACTED:') * 600}
    for name, t in texts.items():
        for colour in ('', '\x1b[0m'):
            t0 = time.process_time()
            under_test.redact(t + colour, under_test.Stats())
            took = time.process_time() - t0
            assert took < 2, (name, len(t), took)


test_no_short_repeated_text_holds_the_hook()


def test_a_name_before_a_bracket_is_a_call_and_a_jwt_is_found_behind_any_character():
    g = random.Random(6)
    pw, jwt = 'Zq' + r(9, rng=g) + '7', 'eyJ' + r(20, rng=g) + '.eyJ' + r(40, rng=g) + '.' + r(43, rng=g)

    def shows(t, v):
        return v in under_test.redact(t, under_test.Stats())
    for t in (f'token = {pw}(x)', f'--password {pw}(x)', f'password {pw}(x)'):
        assert shows(t, pw) and not shows(t.replace('(x)', ' (x)'), pw), t
    assert not shows(f'password={pw}(x) password={pw} y', f'password={pw} y')  # the next one is still looked for
    for before in ('', ' ', '"', '=', '\\n', '%3D', '\\u003d', '\x1b[32m', 'Ab', '_', 'eyJ', 'eyJeyJ'):
        assert not shows(before + jwt, jwt), before
    inner = jwt[:14] + 'eyJ' + jwt[14:]  # a header with a JSON object of its own at a base64 boundary
    assert under_test.redact('a ' + inner + ' b', under_test.Stats()) == 'a ' + inner[:14] + '[REDACTED:' + 'jwt] b'


test_a_name_before_a_bracket_is_a_call_and_a_jwt_is_found_behind_any_character()


def test_one_case_runs_end_lines_and_narrow_blocks_cost_linear_time():
    # Texts of 1 MiB each, the rule and its mirror alone (the mirror on the text reversed, as raw_hits runs it): a
    # one-case run (hex, digits, upper case) after a command line and before a key's tail; END lines each after a
    # 1,000-character one-case run; a block of 40-column lines under a head. A mirror that ends in "a base64 run
    # that starts the text" has no edge and is retried at each of up to 1,024 places in a one-case run, and a STEP that
    # tries the lazy gap before PLAIN does so at every place of a narrow block: 13.4 to 14.6 s, 6.7 s and 3.8 s of CPU on
    # these, against 0.075 to 0.080 s, 0.150 s and 0.007 s for the rule as it is (best of 3). 1 s is about 7 times its
    # slowest, under a third of the fastest of those.
    rule = re.compile(under_test.PRIVATE_KEY)

    def cpu(text):  # the best of 3 CPU times of the rule and its mirror on text
        times = []
        for _ in range(3):
            t0 = time.process_time()
            list(rule.finditer(text))
            list(re.finditer(under_test.MIRROR, text[::-1]))
            times.append(time.process_time() - t0)
        return min(times)
    end = '-----END ' + 'PRIVATE KEY-----'
    tail = ''.join(both_cases(64) + '\n' for _ in range(8)) + both_cases(42) + '==\n' + end + '\n'
    for name, run in (('hex', '0123456789abcdef'), ('digits', '0123456789'), ('upper case', 'ABCDEFGHIJKLMNOPQRSTUVWXYZ')):
        took = cpu('$ cmd\n' + (run * (1 << 20))[:1 << 20] + '\n' + tail)
        assert took < 1, (name, took)
    took = cpu(('x' * 1000 + '\n' + both_cases(64) + '\n' + end + '\n') * ((1 << 20) // 1092))
    assert took < 1, ('END lines after one-case runs', took)
    head = '-----BEGIN ' + 'PRIVATE KEY-----\n' + PKCS8_FIRST[:28] + '\n'
    took = cpu(head + ''.join(both_cases(40) + '\n' for _ in range((1 << 20) // 41)))
    assert took < 1, ('a block of 40-column lines', took)
    # A line of backslashes glued to a word, directly above an END line: PLAIN_R repeats the mirror's line break (LB_R),
    # and while LB_R's backslash runs gave characters back, a run was split between the two at every place, quadratic in
    # the run. 32,000 backslashes: 13.3 to 14.3 s before they were possessive, 0.003 s now (measured as above). 32,000
    # and not 1 MiB: a quadratic rule fails the bound in seconds, not in hours.
    for word in ('abc', both_cases(21)):
        took = cpu('\\' * 32000 + word + '\n' + end + '\n')
        assert took < 1, ('backslashes glued to a word above an END line', len(word), took)


def test_a_key_folder_key_split_by_codes_or_cut_short_shows_no_line():
    # Every line of a key-folder key is a known value. Highlighting that splits one line (codes around the `=`
    # padding, as bat prints it) or a byte cut inside a line leaves a piece no known value matches.
    body = [OSSH_FIRST] + [both_cases(70) for _ in range(4)] + [r(14, B64) + '==']
    os.makedirs(T + '/keys-prefixed')
    with open(T + '/keys-prefixed/id_c', 'w') as f:
        f.write(armoured('OPENSSH PRIVATE KEY', body))
    under_test.SOURCES = {'bare': [T + '/keys-prefixed/*']}  # and no other source, whatever ran before
    known = under_test.harvest([])[0]
    under_test.SOURCES = {}
    assert set(known) == set(body), sorted(known)
    gutter = lambda i: f'\x1b[38;5;246m{i + 1:4d}\x1b[0m \x1b[38;5;246m│\x1b[0m '
    lines = armoured('OPENSSH PRIVATE KEY', body).split('\n')[:-1]
    lines[-2] = lines[-2][:-2] + '\x1b[38;5;203m==\x1b[0m'  # the last body line, its padding in another colour
    split = ''.join(gutter(i) + line + '\n' for i, line in enumerate(lines))
    plain = ''.join(gutter(i) + line + '\n' for i, line in enumerate(armoured('OPENSSH PRIVATE KEY', body).split('\n')[:-1]))
    cut = plain[:plain.index(body[2]) + 30]
    px_compile(known)
    for what, t in (('split by codes', split), ('cut after the second body line', cut)):
        for vname, v in PREFIXED_VARIANTS.items():
            out = px_redact(v('x\n' + t))
            pieces = body if what == 'split by codes' else body[:2] + [body[2][:30]]
            assert not shows(pieces, out), (what, vname)


def test_a_code_that_starts_the_next_line_stops_a_key_with_no_end_line():
    # The stripped round (claude_scrub.stripped_hits) removes the colour codes inside a line but keeps a code at a
    # line's start or end as one character (a boundary), so a key with no END line doesn't run on into the coloured
    # line after it and hide its first word. A plain key with no END line, then a line that starts with a code, then
    # more than PEM_REACH of plain text (so the key's `\Z` is out of reach): the key is hidden, the text after it kept.
    after = '\x1b[33mcommit 1234567\x1b[m words after the code\n' + 'plain line\n' * 200
    px_compile()
    out = px_redact(armoured('PRIVATE KEY', PX_PKCS8, end=False) + after)
    assert not shows(PX_PKCS8[:-1], out) and out.endswith(after), out[:200]


def test_the_key_rules_hold_no_state_per_character():
    import tracemalloc
    head = '-----BEGIN PRIVATE KEY-----\n'
    for tail in ('', '!', '-----END PRIVATE KEY-----'):
        text = head + (both_cases(64) + '\n') * ((1 << 20) // 65) + tail
        rules = [(re.compile(p), text) for name, p in under_test.TOKEN_RULES if name == 'private-key']
        for rx, t in rules + [(re.compile(under_test.MIRROR), text[::-1])]:  # the mirror reads the text reversed
            tracemalloc.start()
            list(rx.finditer(t))
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
            # 0 MB measured with possessive loops; a greedy or lazy loop keeps a frame per character, 153 MB for
            # this 1 MiB (1.4 GB in the hook for 10 MiB of base64 in one tool output). 8 MB leaves room for the
            # interpreter's own allocations.
            assert peak < 8e6, (tail, rx.pattern[:60], peak)


PREFIXED_TESTS = [test_the_key_rules_hold_no_state_per_character,
                  test_a_private_key_with_a_prefix_or_colour_code_on_every_line_is_hidden,
                  test_a_code_that_starts_the_next_line_stops_a_key_with_no_end_line,
                  test_an_encrypted_traditional_key_and_a_pgp_block_with_a_prefix_are_hidden,
                  test_a_prefixed_key_with_no_end_line_hides_to_the_end_of_the_text,
                  test_a_prefixed_key_cut_inside_its_first_body_line_is_hidden,
                  test_hex_ids_paths_and_one_case_runs_after_a_lone_head_stay,
                  test_the_key_rule_stops_at_armour_and_at_its_reach_and_reads_past_a_marker,
                  test_the_key_rule_and_its_mirror_cost_linear_time,
                  test_our_own_markers_after_a_lone_head_cost_linear_time,
                  test_one_case_runs_end_lines_and_narrow_blocks_cost_linear_time,
                  test_a_key_folder_key_split_by_codes_or_cut_short_shows_no_line,
                  test_a_text_cut_inside_the_end_line_of_a_key_shows_no_body_line,
                  test_a_cut_end_line_takes_the_text_after_it_within_reach,
                  test_a_window_that_ends_before_the_text_is_not_a_cut_end_line_either,
                  test_a_public_key_line_after_a_cut_or_unended_key_hides_what_it_follows,
                  test_a_text_that_names_a_head_and_ends_in_a_hash_or_a_word_is_kept]
for test in PREFIXED_TESTS:
    test()
under_test.KNOWN = kn
under_test.RULES = under_test.compile_rules(kn)
# --- end of prefixed keys

# A token that follows a JSON escape: the `n` of `\n` is no letter that glues the token to a word. Every rule whose
# lookbehind refuses a letter is covered.
after = {'openai-key': 'sk-' + r(40), 'google-aq-key': 'AQ.' + r(45), 'google-oauth': '1//0' + r(45),
         'huggingface-token': 'hf_' + r(34), 'xai-key': 'xai-' + r(45), 'replicate-token': 'r8_' + r(34),
         'stripe-key': 'sk_live_' + r(24), 'nextcloud-app-password': 'Ab3de' + '-Fg7hi' + '-Jk9lm' + '-Np2qr' + '-St5uv',
         'key-value': 'pass=Zq7' + r(9), 'password-word': 'password Zq7' + r(9),
         'short-flag': 'mysql -u root -pZq7' + r(9)}
for name, tok in after.items():
    for sep in ('\n', '\\n', '\\r', '\\t', ' ', '"'):
        out = under_test.redact('config x' + sep + tok + ' end', under_test.Stats())
        secret = tok[-8:]
        assert secret not in out and f'REDACTED:{name}' in out, (name, sep, out)

# A bounded-gap rule (curl-user 300, short-flag 200) measures its gap on the text: a long secret between the
# command and the flag is collapsed first, in extra rounds.
jwt = 'eyJ' + r(150) + '.eyJ' + r(150) + '.' + r(70)           # 370 characters
long_known = 'Lk' + r(248, alnum)
kn2 = dict(kn)
kn2[long_known] = 'keys/long'
under_test.KNOWN = kn2
under_test.RULES = under_test.compile_rules(kn2)
pw14 = 'Zq7' + r(10)
shapes = {'curl': f'curl -sS -H "Authorization: Bearer {jwt}" -u alice:{pw14} https://x.example/',
          'mysql': f'mysql --init-command="{long_known}" -u root -p{pw14} app',
          'redis-cli': f'redis-cli -h x --eval "{long_known}" -a {pw14}'}
for name, cmd in shapes.items():
    out = under_test.redact(cmd, under_test.Stats())
    assert pw14 not in out and jwt[:20] not in out and long_known not in out, (name, out)
    spans = find_spans(cmd, under_test.Stats())
    assert any(cmd[a:b].endswith(pw14) or pw14 in cmd[a:b] for a, b in spans), (name, spans)
# the cap: a chain of 800 of them, in linear time (0.04 to 0.07 s of CPU measured; 10 s is 100x, a quadratic chain is minutes); and 800 glued tokens,
# which also take linear time and leave no `ghp_` behind
for what, many in (('800 curl lines', '\n'.join(shapes['curl'] for _ in range(800))),
                   ('800 glued tokens: linear time, ghp_ gone', ''.join('ghp_' + r(36) for _ in range(800))),
                   ('800 mysql lines', '\n'.join(shapes['mysql'] for _ in range(800)))):
    t0 = time.process_time()
    out = under_test.redact(many, under_test.Stats())
    took = time.process_time() - t0
    assert took < 10, (what, took)
    assert pw14 not in out and 'ghp_' not in out, what
under_test.KNOWN = kn


def test_mysql_p_as_the_first_argument_is_hidden():
    # `-p` as the command's first argument, its value glued to it, ahead of the database's name. A rule that takes `-p`
    # only after another option, so a password typed so, stored nowhere, reached a transcript as it was. Its own draws,
    # so the values of the tests after this one stay as they were.
    rng = random.Random(21)
    saved = under_test.KNOWN, under_test.RULES
    px_compile()
    v = 'Zq7' + r(9, rng=rng)
    short = r(7, string.ascii_lowercase, rng)  # under 8 characters and letters only: the rule's floor is 4
    first = {'mysql': 'mysql -p{} db', 'mysqldump': 'mysqldump -p{} db > d.sql', 'mariadb': 'mariadb -p{}',
             'mysqladmin': 'mysqladmin -p{} status', 'a tab': 'mysql\t-p{} db', 'a path': '/usr/bin/mysql -p{} -h db',
             'quoted': "mysql -p'{}' db", 'double-quoted': 'mysql -p"{}" db', 'after a JSON \\n': 'x\\nmysql -p{} db',
             'in JSON': '{{"command": "mysql -p{} -e \\"show tables\\""}}', 'after &&': 'cd x && mysqldump -p{} db',
             # a later placeholder `-p` on the line, whose match not_placeholder dropped, hid the first value
             'a later -p$X': 'mysql -p{} app   # or mysql -p$MYSQL_PWD app',
             'a later -p<x>': 'Run `mysqldump -p{} app > a.sql` then `mysql -u app -p<password> app < a.sql`.',
             'a later -p"$X"': 'mysql -p{} -u root -p"$MYSQL_PWD" db'}
    for what, shape in first.items():
        for val in (v, short):
            out = px_redact(shape.format(val))
            assert val not in out and '[REDACTED:short-flag]' in out, f'{what}: -pVALUE first is shown: {out}'
    # What it leaves, as before: `-p` alone or before a blank asks for the password; a placeholder; under 4 characters;
    # a word that holds the command's name; mysql's `-P` (the port); a prompt's next line. And find's primaries after a
    # path or name ending in mysql.
    for t in ('mysql -p', 'mysql -p db', 'mysqldump -p -u root db', 'mysql -p\t-h db', 'mysql -p --host=db',
              'mysql -p$PW db', 'mysql -p"$PW" db', 'mysql -p${PW}', 'mysql -p$(cat pw) db', 'mysql -pxxxx',
              'mysql -p********', 'mysql -p<password>', 'mysql -pPASSWORD', 'mysql -pab1 db', '`mysql -p…`',
              f'mysql-shell -p{v}', f'x.mysql -p{v}', 'mysql -P3306 -h db', f'mysql -p\n{v}',
              'find /var/lib/mysql -print', 'find / -name mysql -print', 'find /var/lib/mysql -prune',
              "find / -name mysql -printf '%p\\n'", 'find / -name mysql -print0 | xargs -0 ls',
              'find /var/lib/mysql -prune -o -name x -print'):
        assert px_redact(t) == t, f'a false hit: {t!r}'
    # A value that starts as a find primary does but goes on with a letter, a digit or `_` is a value.
    for t, val in (('mysql -p' + 'rintAbc12', 'rintAbc12'), ('mysqldump -p' + 'rune_x7 db', 'rune_x7')):
        out = px_redact(t)
        assert val not in out and '[REDACTED:short-flag]' in out, f'a value like a find primary is shown: {out}'
    # Every character that the rule masked when it took `-p` only after another option, it masks: on the existing
    # strings with a mysql command, and on every string of a command word and up to three arguments from the list below.
    # That rule is this one with its options part required again. Not in the list: a first `-p` value glued to a next
    # command (`-pab;mysql -u r -pV`, `-pab;mysql -pxxxx -pV`): there the next command's `-p` is found in an extra
    # round. A placeholder `-p` hides no other `-p` on the line: one starting `$ { < * [`, a word or a run of `x` and
    # `*` (`mysql -u r -pxxxx -pV` masks V: the test after this one).
    now_part, old_part = r'[ \t](?:[^\n|;&]{0,200}?[ \t])?-p(?=[^\s-])', r'[ \t][^\n|;&]{0,200}?[ \t]-p(?=[^\s-])'
    rules = under_test.VALUE_RULES
    at = [k for k, (name, _, _) in enumerate(rules) if name == 'short-flag']
    assert len(at) == 1 and rules[at[0]][1].count(now_part) == 1, 'the short-flag rule changed: update this test'
    try:
        under_test.VALUE_RULES = list(rules)
        under_test.VALUE_RULES[at[0]] = ('short-flag', rules[at[0]][1].replace(now_part, old_part), rules[at[0]][2])
        earlier_rules = under_test.compile_rules({})
    finally:
        under_test.VALUE_RULES = rules
    now = under_test.compile_rules({})

    def masked(compiled, t):
        under_test.RULES = compiled
        return {k for a, b in find_spans(t, under_test.Stats()) for k in range(a, b)}

    existing = [x for x in rules_lines if 'mysql' in x] + [shapes['mysql'], after['short-flag']]
    existing += [f'config x{sep}{after["short-flag"]} end' for sep in ('\n', '\\n', '\\r', '\\t', ' ', '"')]
    t = 'mysql password "%s"' % v
    for _ in range(6):
        existing.append(t)
        t = json.dumps(t)[1:-1]
    import itertools
    args = (f'-p{v}', '-p', '-p$PW', '-pxxxx', '-pab1', '-uroot', 'db', f'-p"{v}"', '|', ';', '\\n', 'mysql')
    words = ('mysql', 'mariadb', 'mysqldump', 'mysqladmin', '/usr/bin/mysql', 'x.mysql')
    every = [' '.join((w,) + seq) for w in words for k in range(4) for seq in itertools.product(args, repeat=k)]
    for t in existing + [shape.format(v) for shape in first.values()] + every:
        was, now_masks = masked(earlier_rules, t), masked(now, t)
        assert was <= now_masks, f'the earlier rule masked more of {t!r}'
    assert sum(bool(masked(earlier_rules, t)) for t in existing) >= 4  # the existing strings hold the rule's hits
    # Linear time: the options part is tried first, then the flag right after the command word: one more try per command
    # word; a placeholder or a find primary refused goes on through the 200-character window. 100k units in a line with
    # no secret: 0.19 to 1.16 s of CPU measured for this rule alone; 10 s is 8.6x the slowest, and an options part with
    # no bound (each word searched to the line's end) is quadratic: minutes.
    rx = re.compile(rules[at[0]][1])
    for unit in ('mysql ', 'mysql -p ', 'mysql -pab1 ', 'mariadb mysql mysqladmin ', 'mysql -u r -p$PASS ',
                 'find /var/lib/mysql -prune ', 'mysql -pxxxx ', 'mysql -u r -pPASSWORD '):
        t0 = time.process_time()
        assert not any(True for _ in rx.finditer(unit * 100_000)), unit
        took = time.process_time() - t0
        assert took < 10, f'a line of {unit!r} took {took:.1f} s of CPU: is the rule quadratic?'
    under_test.KNOWN, under_test.RULES = saved


test_mysql_p_as_the_first_argument_is_hidden()


def test_a_placeholder_or_a_find_primary_after_mysql_hides_no_value():
    # A later word or x-run placeholder `-p` on the line (`-pPASSWORD`, `-pxxxx`), which not_placeholder dropped after
    # the regex had used up its text, hid the first `-p`'s value: the rule's value lookahead refuses not_placeholder's
    # words and x-runs too (PLACEHOLDER_VALUE), each only at the value's end, so the first is tried; the options part is
    # still tried first, so an x-run first and a value after it (`-pxxxx db -pV`) is masked as before. find's primaries
    # stay refused (`\b` after them): a primary refused only where a command ends it would mask prose (below; what that
    # leaves: the test after this one). Its own draws, so the values of the tests after this one stay as they were.
    rng = random.Random(24)
    saved = under_test.KNOWN, under_test.RULES
    px_compile()
    v = 'Zq7' + r(9, rng=rng)
    for what, t in (('a later word placeholder', f'mysql -p{v} db  # or mysql -pPASSWORD app'),
                    ('an x-run first, the value after it', f'mysql -pxxxx db -p{v}'),
                    ('a word placeholder after the value', f'mysql -p{v} db -pPASSWORD'),
                    ('an x-run after an option, the value after it', f'mysql -u r -pxxxx -p{v}'),
                    # a word placeholder after an option, the value after another option: were the first `-p` the
                    # options part reached the placeholder's, dropped after the regex, the value would show
                    ('a word placeholder after an option, the value after it', f'mysql -u r -pTOKEN -h db -p{v}'),
                    # an x-run that goes on is a value: the x-run is refused only at the value's end
                    ('a value starting as an x-run', 'mysql -p' + f'xxxx{v} db'),
                    # past the `;` that ends the options part
                    ('a quoted x-run in the next command', f"mysqldump -p{v} app > a.sql; mysql -p'xxxx' app")):
        out = px_redact(t)
        assert v not in out and '[REDACTED:short-flag]' in out, f'{what}: the value shows: {out}'
    # A placeholder alone is no value, as before
    for t in ('mysql -pPASSWORD', 'mysql -pxxxx', 'mysql -pPass123 db', 'mysql -p**** db', "mysql -p'password' db",
              'mysql -u r -pTOKEN -h db'):
        assert px_redact(t) == t, f'a placeholder masked: {t!r}'
    # A value that starts as a placeholder word and goes on is a value: the word is refused only at the value's end
    for shape, val in (('mysql -p{} db', 'Password1'), ('mysql -u r -p{} db', 'secret2024')):
        out = px_redact(shape.format(val))
        assert val not in out and '[REDACTED:short-flag]' in out, f'a value starting as a placeholder shows: {out}'
    # A value starting as a find primary does and going on with a word character is a value; `\b` is Unicode-aware, so a
    # letter of any script after the primary goes on as a value too (`-print` then `é`)
    for shape, val in (('mysqldump -p{} db', 'rinter9x'), ('mysql -p{} db', 'runeword1'),
                       ('mysql -p{} db', 'rint\u00e9' + v)):
        out = px_redact(shape.format(val))
        assert val not in out and '[REDACTED:short-flag]' in out, f'a value like a find primary shows: {out}'
    # find's primaries at a line end (LF, CRLF), in quotes, backticks, raw JSON's escaped newline, before a
    # redirection, a pipe, a parenthesis
    for t in ('find /var/lib/mysql -print', 'find /var/lib/mysql -print\nls', 'find /var/lib/mysql -print\r\nls',
              "sh -c 'find /var/lib/mysql -print'", 'x "find /var/lib/mysql -print" y', '`find /var/lib/mysql -print`',
              json.dumps({'command': 'find /var/lib/mysql -print\nls'}), 'find /var/lib/mysql -print>out',
              'find /var/lib/mysql -printf\n', 'find / -name mysql -print0|xargs ls', '(find /var/lib/mysql -prune)'):
        assert px_redact(t) == t, f'a find primary masked: {t!r}'
    # and in prose, followed by sentence punctuation or markup
    for t in ('Then run find /var/lib/mysql -print.', 'Then run find /var/lib/mysql -print, and check the list.',
              'Use find /var/lib/mysql -prune: it skips the tree.', 'find /var/lib/mysql -print!',
              'find /var/lib/mysql -name x -print?', '**find /var/lib/mysql -print**', '*find /var/lib/mysql -print*',
              'find /var/lib/mysql -print]', 'find /var/lib/mysql -print}', '- `find /var/lib/mysql -print`.',
              'find /var/lib/mysql -print0.', 'find /var/lib/mysql -printf.', 'find /var/lib/mysql -print...',
              'find /var/lib/mysql -print\u2014then', 'find /var/lib/mysql -print\u3002'):
        assert px_redact(t) == t, f'prose after a find primary masked: {t!r}'
    under_test.KNOWN, under_test.RULES = saved


test_a_placeholder_or_a_find_primary_after_mysql_hides_no_value()


def test_a_mysql_value_that_is_or_starts_as_a_find_primary_shows():
    # A known limitation (limitations.md): find's primaries after a word ending in mysql are refused as values before a
    # word boundary (`(?:rint[f0]?|rune)\b`), so a `-p` value that starts `rint`, `rintf`, `rint0` or `rune` and goes on
    # with a character no word holds shows, and so does one that is exactly one of them (4 or 5 characters). Refusing a
    # primary only where a command ends it would mask the first, and prose too (`find /var/lib/mysql -print.`: the test
    # before this one). Pinned as shown, so a fix flips this test on purpose.
    saved = under_test.KNOWN, under_test.RULES
    px_compile()
    for t in ('mysql -prune!Pass9 db', 'mysql -print.Pw4', 'mysql -prune db', 'mysqldump -print0 app'):
        assert px_redact(t) == t, f'{t!r} is masked now: the limitation is gone, so update this test and limitations.md'
    under_test.KNOWN, under_test.RULES = saved


test_a_mysql_value_that_is_or_starts_as_a_find_primary_shows()

# Colour codes (grep --color=always, bat) before a token: the `m` of ESC[32m would glue it to a word.
ESC = '\x1b'
codes = {'hf_': ('hf_' + r(34), ESC + '[32m', ESC + '[m'), 'ghp_': ('ghp_' + r(36), ESC + '[01;31m', ESC + '[m'),
         'sk-': ('sk-' + r(40), ESC + '[1m', ''), 'hf_ json': ('hf_' + r(34), '\\u001b[32m', '\\u001b[0m')}
under_test.RULES = under_test.compile_rules(kn)
for what, (tok, pre, post) in codes.items():
    for lead in ('', 'file.py:12:', 'x\n'):
        text_in = f'{lead}{pre}{tok}{post} end'
        out = under_test.redact(text_in, under_test.Stats())
        assert tok[3:] not in out and tok[:12] not in out, (what, out)
        assert out.endswith(' end') and pre in out, (what, out)  # the code itself is kept
        spans = find_spans(text_in, under_test.Stats())
        assert spans and text_in[spans[0][0]:spans[0][1]] == tok, (what, spans)
# a code in the gap of a bounded rule, with a secret before it
cmd = f'{ESC}[1mcurl -H "Authorization: Bearer {jwt}" -u alice:{pw14}{ESC}[m x'
out = under_test.redact(cmd, under_test.Stats())
assert pw14 not in out and jwt[:20] not in out, out

# Memory: a text of a few MB with one hit costs about the text and its output, not a list entry per character
# (which would cost 76 bytes a character in the extra rounds: +3 GB for a 40 MB file).
import tracemalloc
under_test.RULES = under_test.compile_rules(kn)
for what, lead in (('plain', ''), ('colour codes', ESC + '[32m')):
    big_text = ('ordinary build output line number 12345\n' * 100000) + lead + 'ghp_' + r(36) + '\n' + 'tail\n' * 10
    tracemalloc.start()
    out = under_test.redact(big_text, under_test.Stats())
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert 'ghp_' not in out and len(out) < len(big_text), what
    # measured: ~2x the text; per-character lists take ~76x. 10x is generous
    assert peak < 10 * len(big_text), (what, peak, len(big_text))
under_test.KNOWN = kn

# A bare ESC[ (no final byte of a colour code) is no colour code: the character after it is not eaten.
under_test.RULES = under_test.compile_rules(kn)
for tok in ('hf_' + r(34), 'ghp_' + r(36), val_k):
    for lead in (ESC + '[', 'x' + ESC + '[', ESC + '[x ', ESC + '[;'):
        out = under_test.redact(f'{lead}{tok} end', under_test.Stats())
        assert tok[1:] not in out and tok[:5] not in out, (lead, out)
        spans = find_spans(f'{lead}{tok} end', under_test.Stats())
        assert spans and (lead + tok)[spans[-1][0]:spans[-1][1]].endswith(tok), (lead, spans)

# A value right after a code, or after a bare ESC[ (no final byte of a code, or a final byte that is the value's
# first letter): the code collapses to a character a value may hold, and the rules also run on the original text.
under_test.RULES = under_test.compile_rules(kn)
for label in ('password: ', 'token=', 'api_key = '):
    for code in (ESC + '[', '\\u001b[', ESC + '[1;', '\\u001b[1;', ESC + '[0m', '\\u001b[32m', ESC + '[01;33m'):
        for value in ('Hunter2pass9x', 'Zq7abc1234xyz'):
            text_in = f'x {label}{code}{value} end'
            out = under_test.redact(text_in, under_test.Stats())
            assert value[3:] not in out and out.endswith(' end'), (label, code, value, out)

# Linear time: 100k hits on one 4 MB line, against its first 10k timed in the same run, before and after it (the slower
# of the two, so a short run in a quiet spell while the 100k run is not can't fail the test): linear is 10x and
# quadratic 100x; 30x is 3x above linear and, on the quadratic side, 1.6x under the 47x measured for a stand-in that
# counts each hit's line from the text's start. Measured: 8.7x to 10.2x. A ratio and no fixed bound, as it holds
# whatever a hit costs, on any host. line_windows searching back to the line's start for every hit (3.4 s then, 4.8x per
# doubling) gives 14x here: the line_windows check below is the one that catches it. And the memory of 1M colour codes
# with no secret (a list entry per code cost 647 MB for 2M; now ~7x the text, and 12x is the bound).
under_test.RULES = under_test.compile_rules({})
hits_100k = ['ghp_' + r(36) for _ in range(100000)]


def cpu_to_redact(text_in):
    t0 = time.process_time()
    out = under_test.redact(text_in, under_test.Stats())
    assert 'ghp_' not in out
    return time.process_time() - t0


first_10k = cpu_to_redact(' '.join(hits_100k[:10000]))
took = cpu_to_redact(' '.join(hits_100k))
slower_10k = max(first_10k, cpu_to_redact(' '.join(hits_100k[:10000])))
assert took < 30 * slower_10k, (f'100k hits took {took:.1f} s of CPU, {took / slower_10k:.0f}x 10k hits '
                                f'({slower_10k:.2f} s): quadratic?')
groups_many = [(i * 41, i * 41 + 40, None) for i in range(100000)]
t0 = time.process_time()
assert under_test.line_windows('x' * 41 * 100000, groups_many) == [[0, 41 * 100000]]
assert time.process_time() - t0 < 1, 'line_windows is not linear'  # 3 to 5 ms of CPU linear; seconds when it searches the line
codes_text = (ESC + '[32mfoo' + ESC + '[m bar baz\n') * 500000
tracemalloc.start()
out = under_test.redact(codes_text, under_test.Stats())
peak = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
assert out == codes_text and peak < 12 * len(codes_text), (peak, len(codes_text))
under_test.KNOWN = kn

# a JSON-escaped .netrc: the password after `\\npassword `
netrc = json.dumps('machine h.example login u\npassword ' + 'hunter2pass9\n')[1:-1]
out = under_test.redact(netrc, under_test.Stats())
assert 'hunter2pass9' not in out and 'REDACTED:password-word' in out, out

# A known value whose punctuation text escapes: hidden raw and inside JSON, once or twice over, a repr's \', a shell's \$.
# Each secret is built by concatenation: the tool's own hook redacts a literal.
import io
esc_values = {'quote': 'qu"ot' + 'e' + 'Zk9', 'backslash': 'ba\\ck' + 'Zs7', 'slash': 'sl/as' + 'hZ8',
              'apostrophe': "ap'os" + 'Zt6', 'dollar': 'do$l' + 'arZu5', 'accent': 'ca' + '\u00e9' + 'fZv4',
              'emoji': 'em' + '\U0001F600' + 'jiZw3', 'mixed': 'a"b\\c/d' + '\'e$f\u00e9' + 'Zy1',
              'tab': 'ta\tb' + 'c' + 'Zz3', 'control': 'co\n\r\x08\x0c\x0b\x01' + 'trlZa8',
              'surrogate': 'su' + '\udc00' + 'mid' + '\ud800' + 'rrZc2',  # json.loads keeps a lone surrogate
              'plain': 'Plain' + 'Zx2' + 'Alnum'}
esc_tails = {k: v[-3:] if k != 'plain' else 'Zx2' for k, v in esc_values.items()}
esc_kn = {v: 'esc/' + k for k, v in esc_values.items()}


def esc_forms(v):
    once = json.dumps(v)[1:-1]
    return [v, once, json.dumps(v, ensure_ascii=False)[1:-1], json.dumps(once)[1:-1],
            json.dumps(json.dumps(once)[1:-1])[1:-1], once.replace('\\u00e9', '\\u00E9'),
            once.replace('\\t', '\\u0009').replace('\\u000b', '\\u000B').replace('\\n', '\\u000a'),
            v.replace("'", "\\'").replace('$', '\\$').replace('/', '\\/')]


def esc_hidden(out, k):
    return esc_tails[k] not in out and out.count('[REDACTED') == 1 and f'[REDACTED:known:esc/{k}]' in out


under_test.KNOWN = esc_kn
under_test.RULES = under_test.compile_rules(esc_kn)
for k, v in esc_values.items():
    for f in esc_forms(v):
        out = under_test.redact('login with ' + f + ' ok', under_test.Stats())
        assert esc_hidden(out, k), (k, f, out)
        out = under_test.redact('{"msg": "' + f + '"}', under_test.Stats())
        assert esc_hidden(out, k), (k, f, out)

# alphanumeric values match exactly as before; a backslash run next to the value, not part of it, stays
plain = esc_values['plain']
under_test.RULES = under_test.compile_rules(esc_kn)
assert under_test.redact('a ' + plain + ' b', under_test.Stats()) == 'a [REDACTED:known:esc/plain] b'
assert under_test.redact('a ' + plain.lower() + ' b', under_test.Stats()) == 'a ' + plain.lower() + ' b'
assert under_test.redact('x\\\\\\' + plain + '\\\\\\y', under_test.Stats()) == 'x\\\\\\[REDACTED:known:esc/plain]\\\\\\y'
q = esc_values['quote']
assert under_test.redact(q.replace('"', '\\x'), under_test.Stats()) == q.replace('"', '\\x')  # no quote there
out = under_test.redact('x\\\\\\' + q + '\\\\\\y', under_test.Stats())
assert out == 'x\\\\\\[REDACTED:known:esc/quote]\\\\\\y', out
out = under_test.redact('x\\\\\\' + json.dumps(q)[1:-1] + '\\\\\\y', under_test.Stats())  # the value escaped
assert out == 'x\\\\\\[REDACTED:known:esc/quote]\\\\\\y', out

# a transcript line whose tool result is a `cat` of a JSON file (JSON inside other text), and the file's text whole:
# the masks hide the value and the line stays JSON
under_test.KNOWN = esc_kn
under_test.RULES = under_test.compile_rules(esc_kn)
for k, v in esc_values.items():
    conf = json.dumps({'service': {'login': v}}, indent=2)
    for result in ('$ cat conf.json\n' + conf + '\n$ echo done', conf, json.dumps(conf)):
        raw = json.dumps({'type': 'user', 'message': {'content': [{'type': 'tool_result', 'content': result}]}}).encode() + b'\n'
        ms, problem = under_test.chunk_masks(raw, under_test.Stats(), True)
        new = bytearray(raw)
        for o, m in ms:
            new[o:o + len(m)] = m
        got = json.loads(bytes(new))['message']['content'][0]['content']
        assert ms and problem is None and len(new) == len(raw) and esc_tails[k] not in got, (k, got)
        assert v not in got and json.dumps(v)[1:-1] not in got, (k, got)


def as_stdin(event, encoding='utf-8'):
    """sys.stdin with an event in it as Claude Code writes one, UTF-8, in a locale of this encoding."""
    return io.TextIOWrapper(io.BytesIO(json.dumps(event, ensure_ascii=False).encode('utf-8', 'surrogatepass')), encoding=encoding)


# the hook path
real_harvest, real_stdin, real_stdout = under_test.harvest, sys.stdin, sys.stdout
under_test.harvest = lambda extra: (esc_kn, {}, [], set())
try:
    for k, v in esc_values.items():
        sys.stdin = as_stdin({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_response': {
            'stdout': '$ cat conf.json\n' + json.dumps({'login': v}, indent=2), 'stderr': ''}})
        sys.stdout = io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
        under_test.hook()
        sys.stdout.flush()
        answer = json.loads(sys.stdout.buffer.getvalue())['hookSpecificOutput']['updatedToolOutput']['stdout']
        assert esc_tails[k] not in answer and f'[REDACTED:known:esc/{k}]' in answer, (k, answer)
finally:
    under_test.harvest, sys.stdin, sys.stdout = real_harvest, real_stdin, real_stdout


# Every encoding a writer gives a character that is no ASCII letter or digit: a value holding each kind of character,
# bare and inside {"msg": ...}. Secrets are built by concatenation.
import html, shlex, urllib.parse
enc_values = {'punct': 'Pu' + string.punctuation + 'nctZq1', 'space': 'sp ac' + 'e' + ' two' + 'Zw2',
              'control': 'co\x00\x01\x07\x08\t\n\x0b\x0c\r\x1b\x1f\x7f' + 'ntZe3',
              'latin': 'l' + 'aé ÿ' + 'tinZr4', 'bmp': 'bm' + '中€é' + 'pZs5',
              'astral': 'as' + '\U0001F600\U0001F511' + 'tralZt6', 'surrogate': 'su' + '\udc00' + 'r' + '\ud800' + 'gtZu7',
              # values that start with punctuation, a backslash and a non-ASCII character: the roots of the trie
              'lead-quote': '"qu' + 'oteZk9', 'lead-slash': '/pa' + 'th/Zs7', 'lead-apostrophe': "'ap" + 'osZt6',
              'lead-backslash': '\\ba' + 'ckZu5', 'lead-accent': '\u00e9ac' + 'centZv4', 'lead-emoji': '\U0001F600em' + 'ojiZw3'}
enc_tails = {k: v[-3:] for k, v in enc_values.items()}
enc_kn = {v: 'enc/' + k for k, v in enc_values.items()}


def each(v, fn):  # fn applied to every character that is no ASCII letter or digit
    return ''.join(c if (c.isascii() and c.isalnum()) else fn(c) for c in v)


def utf8(c):
    return c.encode('utf-8', 'surrogatepass')


def u_esc(c, fmt='\\u%04x'):
    u = c.encode('utf-16-be', 'surrogatepass')
    return ''.join(fmt % int.from_bytes(u[i:i + 2], 'big') for i in range(0, len(u), 2))


def py_esc(c):  # ascii(): \xNN, \uNNNN or \UNNNNNNNN
    return '\\x%02x' % ord(c) if ord(c) < 256 else '\\u%04x' % ord(c) if ord(c) < 65536 else '\\U%08x' % ord(c)


def html_named(v):
    return v.replace('&', '&amp;').replace('"', '&quot;').replace("'", '&apos;').replace('<', '&lt;').replace('>', '&gt;')


ENCODERS = {
    'json': lambda v: json.dumps(v)[1:-1],
    'json-noascii': lambda v: json.dumps(v, ensure_ascii=False)[1:-1],
    'json-twice': lambda v: json.dumps(json.dumps(v)[1:-1])[1:-1],
    'json-slash': lambda v: json.dumps(v)[1:-1].replace('/', '\\/'),
    'json-upper-hex': lambda v: each(v, lambda c: u_esc(c, '\\u%04X')),
    'json-every-punct-u': lambda v: each(v, lambda c: u_esc(c) if c not in '\\"' else json.dumps(c)[1:-1]),
    'json-html-safe': lambda v: ''.join(('\\u%04x' % ord(c)) if c in '<>&=\'' else json.dumps(c)[1:-1] for c in v),
    'u-all': lambda v: each(v, u_esc),
    'u-all-twice': lambda v: json.dumps(each(v, u_esc))[1:-1],
    'repr-of-json': lambda v: repr(json.dumps(v))[1:-1],
    'ascii': lambda v: ascii(v)[1:-1],
    'py-all': lambda v: each(v, py_esc),
    'py-all-in-json': lambda v: json.dumps(each(v, py_esc))[1:-1],
    'x-bytes': lambda v: each(v, lambda c: ''.join('\\x%02x' % b for b in utf8(c))),
    'octal-code': lambda v: each(v, lambda c: '\\%03o' % ord(c) if ord(c) < 256 else py_esc(c)),
    'octal-bytes': lambda v: each(v, lambda c: ''.join('\\%03o' % b for b in utf8(c))),
    'octal-bytes-in-json': lambda v: json.dumps(each(v, lambda c: ''.join('\\%03o' % b for b in utf8(c))))[1:-1],
    'percent': lambda v: each(v, lambda c: ''.join('%%%02X' % b for b in utf8(c))),
    'percent-lower': lambda v: each(v, lambda c: ''.join('%%%02x' % b for b in utf8(c))),
    'quote-plus': lambda v: urllib.parse.quote_plus(v, errors='surrogatepass'),
    'html-dec': lambda v: each(v, lambda c: '&#%d;' % ord(c)),
    'html-dec-zeros': lambda v: each(v, lambda c: '&#%05d;' % ord(c)),
    'html-hex': lambda v: each(v, lambda c: '&#x%X;' % ord(c)),
    'html-named': html_named,
    'html-escape': html.escape,
    'shlex-quote': shlex.quote,
    'shell-posix': lambda v: "'" + v.replace("'", "'\\''") + "'",
    'shell-posix-in-json': lambda v: json.dumps("'" + v.replace("'", "'\\''") + "'")[1:-1],
    'sql': lambda v: v.replace("'", "''"),
    'csv': lambda v: v.replace('"', '""'),
    'csv-in-json': lambda v: json.dumps(v.replace('"', '""'))[1:-1],
}
under_test.KNOWN = enc_kn
under_test.RULES = under_test.compile_rules(enc_kn)
for k, v in enc_values.items():
    for ename, enc in ENCODERS.items():
        try:
            f = enc(v)
        except UnicodeError:  # a library that cannot write a lone surrogate
            continue
        for ctx in ('login with {} ok', '{{"msg": "{}"}}'):
            out = under_test.redact(ctx.format(f), under_test.Stats())
            assert enc_tails[k] not in out and out.count('[REDACTED') == 1 and f'[REDACTED:known:enc/{k}]' in out, \
                (k, ename, f, out)
    for f in esc_forms(v):  # an unrelated run of backslashes before the value (a value led by punctuation absorbs it)
        out = under_test.redact('x\\\\' + f + ' y', under_test.Stats())
        assert enc_tails[k] not in out and out.count('[REDACTED') == 1 and f'[REDACTED:known:enc/{k}]' in out, (k, f, out)

# A run of backslashes before a value that starts with punctuation is scanned once, not once per position: the root
# lookbehind. Without it the known rule alone takes 0.5 s at 40,000 backslashes and quadratically more (about 30 s at
# 300,000); with it 0.01 s, and all the rules together about 0.25 s here. 5 s is 20x the linear time and a sixth of
# the quadratic one.
under_test.RULES = under_test.compile_rules(enc_kn)
t0 = time.process_time()
under_test.redact('"' + '\\' * 300000 + 'z', under_test.Stats())
assert time.process_time() - t0 < 5, 'a backslash run before a value led by punctuation is not linear'
under_test.KNOWN = kn


# An escape's backslash put in a URL or a page, as URL, decimal and hex HTML write one: `\"` as `%5C%22`, `\\` as
# `%5C%5C`, `\"` as `&#92;"`. Made-up values; markers built by concatenation.
ESCAPED_VALUES = {'backslash': 'Ab' + 'x7Kq2w' + '\\' + 'Lm4Rt9Zp', 'quote': 'Cd' + 'y8Jr3v' + '"' + 'Nb5Su0Xo'}


def test_an_escaped_then_encoded_value_is_hidden():
    # Eight cases: a value holding `\` and one holding `"`, each JSON-escaped then URL-encoded, JSON twice then URL,
    # JSON then HTML's `&#92;`, and URL alone, each hidden whole.
    px_compile({v: 'keys/' + k for k, v in ESCAPED_VALUES.items()})
    for k, v in ESCAPED_VALUES.items():
        j = json.dumps(v)[1:-1]
        for form, before, written in (('JSON then URL', 'https://x/?q=', urllib.parse.quote(j, safe='')),
                                      ('JSON twice then URL', 'https://x/?q=', urllib.parse.quote(json.dumps(j)[1:-1], safe='')),
                                      ('JSON then HTML', '', j.replace('\\', '&#92;')),
                                      ('URL', '', urllib.parse.quote(v, safe=''))):
            out = px_redact('x ' + before + written + ' y')
            assert out == 'x ' + before + '[REDACTED' + ':known:keys/' + k + '] y', (k, form, out)
    px_compile(kn)


test_an_escaped_then_encoded_value_is_hidden()


def test_an_escape_written_with_every_punctuation_encoded_is_hidden():
    # Every character that is no letter or digit as a hex or decimal entity (OWASP's HTML encoder writes them so), or
    # %XX, after JSON's escape: an escape's encoded backslash right after another character's entity, after a value's
    # own `;`, `C` or backslash (where ENCODED_RUN_START checks a run's start), and a value's own backslash after
    # another layer (n or more)
    values = ('Ef' + 'w2Hk7q' + '!"' + 'Tg3' + '\\' + 'Yp8Zr', 'Qx' + 'w2Hk7q' + ';"' + 'Tg3C' + '"' + 'Yp8Zr' + '\\' + '"' + 'Lm2')
    px_compile({v: 'keys/esc' for v in values})
    for value in values:
        j = json.dumps(value)[1:-1]
        for written in (each(j, lambda c: '&#x%x;' % ord(c)), each(j, lambda c: '&#%d;' % ord(c)),
                        each(json.dumps(j)[1:-1], lambda c: '&#x%X;' % ord(c)), urllib.parse.quote(json.dumps(j)[1:-1], safe=''),
                        urllib.parse.quote(j, safe='')):
            out = px_redact('x ' + written + ' y')
            assert out == 'x [REDACTED' + ':known:keys/esc] y', (written, out)
    px_compile(kn)


test_an_escape_written_with_every_punctuation_encoded_is_hidden()


def u_every(v):  # every character that is no ASCII letter or digit as \uXXXX (.NET's and Go's JSON write some so)
    return ''.join(c if c.isascii() and c.isalnum() else u_esc(c) for c in v)


# An escape written with letters (`\u0022`, `\n`, `\xc3`) whose backslash is then encoded: .NET's System.Text.Json (`"`
# and `+` as `\u0022`, `\u002B`), Go's encoding/json (`&` as `\u0026`), Python's json.dumps (`é` as `\u00e9`, an emoji
# as a surrogate pair, a line break as `\n`), a bytes repr; a value led by one (a root); a backslash written `\u005c`
LETTER_VALUES = {
    'quote': ('Ab' + 'x7Kq2w' + '"' + 'Lm4Rt9Zp', u_every), 'plus': ('Cd' + 'y8Jr3v' + '+' + 'Nb5Su0Xo', u_every),
    'ampersand': ('Ef' + 'w2Hk7q' + '&' + 'Tg3Yp8Zr', u_every),
    'e-acute': ('Gh' + 'u3Fd6s' + '\u00e9' + 'Wb2Mn7Qa', lambda v: json.dumps(v)[1:-1]),
    'emoji': ('Op' + 'q4Ws8d' + '\U0001F600' + 'Qr7St3Uv', lambda v: json.dumps(v)[1:-1]),
    'line break': ('Ij' + 'e5Qa1z' + '\n' + 'Vc4Lp9Rt', lambda v: json.dumps(v)[1:-1]),
    'bytes': ('Kl' + 'o2Xt8b' + '\u00e9' + 'Rd6Hy3Ns', lambda v: each(v, lambda c: ''.join('\\x%02x' % b for b in utf8(c)))),
    'led by a quote': ('"' + 'Gx5Hk2Qm9Rt', u_every), 'backslash': ('Wx' + 'j6Rv1n' + '\\' + 'Yz3Ab6Cd', u_every),
}


def test_an_escape_written_with_letters_behind_an_encoded_backslash_is_hidden():
    px_compile({v: 'keys/esc' for v, _ in LETTER_VALUES.values()})
    for k, (value, escape) in LETTER_VALUES.items():
        e = escape(value)
        for written in (e, urllib.parse.quote(e, safe=''), e.replace('\\', '&#92;'), e.replace('\\', '&#x5C;'),
                        urllib.parse.quote(json.dumps(e)[1:-1], safe=''), json.dumps(e)[1:-1].replace('\\', '&#92;')):
            out = px_redact('x ' + written + ' y')
            assert out == 'x [REDACTED' + ':known:keys/esc] y', (k, written, out)
    px_compile(kn)


test_an_escape_written_with_letters_behind_an_encoded_backslash_is_hidden()


def test_a_value_holding_an_encoded_backslash_as_written_is_still_hidden():
    # A value's own `%5C` or `&#92;` (a URL-encoded password stored as written): the run before its `%` or `&` is tried
    # with none, so the value as written still matches, and so does it escaped and encoded.
    values = ('Gh' + 'u3Fd6s' + '%5C' + 'Wb2Mn7', 'Ij' + 'e5Qa1z' + '&#92;' + 'Vc4Lp9', 'Kl' + 'o2Xt8b' + '%5C%22' + 'Rd6Hy3',
              'Mn' + 'i9Pw4c' + '\\' + '%5C' + 'Sg0Ke5')
    px_compile({v: 'keys/esc' for v in values})
    for v in values:
        for written in (v, urllib.parse.quote(json.dumps(v)[1:-1], safe=''), json.dumps(v)[1:-1]):
            out = px_redact('x ' + written + ' y')
            assert out == 'x [REDACTED' + ':known:keys/esc] y', (v[:2], written, out)
    px_compile(kn)


test_a_value_holding_an_encoded_backslash_as_written_is_still_hidden()


def test_a_long_run_of_encoded_backslashes_costs_linear_time():
    # Values whose start can end an encoded backslash (the `C` of `%5C`, the `;` of `&#92;`, a backslash itself) then
    # punctuation, and values led by punctuation, before 100,000 characters of each encoded form (zero-padded too) and a
    # mixture: each run read once. 2 s: about 15 times the linear cost (0.08 to 0.12 s of CPU for a whole redact at
    # 100,000), and under a fifth of a run read once from each place inside it (17 to 37 s at 100,000 with the run
    # before every token; 10 to 11.6 s for a guard blind to zero-padded entities).
    known = ('C' + '"' + 'ab3Kq7', 'c' + '-' + 'ab3Kq7', ';' + '"' + 'ab3Kq7', '2;' + '!' + 'ab3Kq7', '\\' + '"' + 'ab3Kq7',
             '"' + 'ab3Kq7Lm', '\\' + 'ab3Kq7Lm', 'Ab' + '"' + '3Kq7Lm', 'Ab' + '\\' + '3Kq7Lm')
    px_compile({v: 'keys/esc' for v in known})
    rng = random.Random(5)
    for unit in ('%5C', '%5c', '&#92;', '&#x5c;', '&#X5C;', '&#092;', '&#x0005c;', '&#0000000092;', '%5Cu0022', None):
        run_ = (unit * (100_000 // len(unit)) if unit else
                ''.join(rng.choice(('%5C', '%5c', '&#92;', '&#x5C;')) for _ in range(25_000)))
        for after in ('', 'Ab', 'C', ';', '\\'):
            t0 = time.process_time()
            px_redact(after + run_ + 'z')
            assert time.process_time() - t0 < 2, (unit, after)
    px_compile(kn)


test_a_long_run_of_encoded_backslashes_costs_linear_time()


# A value holding a backslash and an escape's own letters, its backslash encoded; a value whose last character is
# written longer; a cut piece after another character's escape letters; values led by `c\`, `C\`, `4\` or `;\` before a
# long run of a backslash's escapes. Made-up values; markers built by concatenation.
def test_a_value_holding_a_backslash_then_its_escape_letters_is_hidden_with_the_backslash_encoded():
    # `%5Cx5c` is one backslash written `\x5c` and then encoded, or one encoded backslash and the value's own `x5c`; a
    # possessive run read the first and could not give it back.
    values = ['Ab3x7Kq2' + '\\' * k + letters + 'Lm4Rt9Zp' for letters in ('134', 'x5c', 'x5C', 'u005c', 'u005C')
              for k in (1, 2)]
    px_compile({v: 'keys/esc' for v in values})
    for v in values:
        for src in (v, json.dumps(v)[1:-1]):
            for bs in ('%5C', '%5c', '&#92;', '&#x5c;', '&#X5C;', '&#092;'):
                for before, after in (('x ', ' y'), ('{"m": "', '"}')):
                    out = px_redact(before + src.replace('\\', bs) + after)
                    assert out == before + '[REDACTED' + ':known:keys/esc]' + after, (v, bs, out)
    px_compile(kn)


test_a_value_holding_a_backslash_then_its_escape_letters_is_hidden_with_the_backslash_encoded()


def test_a_values_own_escape_letters_after_another_character_are_hidden_before_its_encoded_backslash():
    # BACKSLASH_RUN_START reads the text, so its first form (a class before the letters) also refused a value's own
    # `134`, `u005c` or `x5c` after its `c`, `C`, `;` or after another character's entity or %XX (`&#34;134`, `%2C134`):
    # 2 to 7 of these 9 forms showed. Each lookbehind now reads a backslash's escape whole. `q134` is the control.
    values = ['Ab3x7K' + p + '\\' + 'Lm4Rt9Zp' for p in ('c134', 'Cu005c', ';x5c', '"134', ',134', '<x5c', 'q134')]
    px_compile({v: 'keys/esc' for v in values})
    for v in values:
        j = json.dumps(v)[1:-1]
        for written in (v, j, urllib.parse.quote(v, safe=''), urllib.parse.quote(j, safe=''), v.replace('\\', '%5C'),
                        v.replace('\\', '&#92;'), j.replace('\\', '&#92;'), each(v, lambda c: '&#%d;' % ord(c)),
                        each(j, lambda c: '&#x%x;' % ord(c))):
            out = px_redact('x ' + written + ' y')
            assert out == 'x [REDACTED' + ':known:keys/esc] y', (v, written, out)
    px_compile(kn)


test_a_values_own_escape_letters_after_another_character_are_hidden_before_its_encoded_backslash()


def test_a_value_ending_in_a_character_written_longer_is_hidden_whole():
    # At a value's end the first form that matches is taken, so `&#38;` read as `&` left `#38;`. `""` for a last `"` is
    # not read first: it would take the closing quote of a JSON string the value ends.
    tails = {'&': ('&#38;', '&amp;', '&#x26;', '&#0038;', '%26'), '%': ('%25', '&#37;'),
             "'": ("''", '&#39;', '&apos;', "'\\''"), '"': ('&quot;', '&#34;', '%22', '\\"'),
             '\\': ('\\u005c', '\\x5c', '\\134', '%5C', '&#92;', '\\\\')}
    for c, forms in tails.items():
        v = 'Cd8y' + 'Jr3vNb5S' + c
        px_compile({v: 'keys/esc'})
        for f in forms:
            out = px_redact('x ' + v[:-1] + f + ' y')
            assert out == 'x [REDACTED' + ':known:keys/esc] y', (c, f, out)
    v = 'Cd8y' + 'Jr3vNb5S' + '"'
    px_compile({v: 'keys/esc'})
    assert px_redact('{"k": "' + json.dumps(v)[1:-1] + '"}') == '{"k": "[REDACTED' + ':known:keys/esc]"}'
    px_compile(kn)


test_a_value_ending_in_a_character_written_longer_is_hidden_whole()


def test_a_cut_tail_after_another_characters_escape_letters_is_hidden():
    # Grown back over `x2d` after a `;` (past a value's first token a `;`, `C` or `c` lets an escape's letters through),
    # the piece reached the whole value and was dropped as the known rule's, whose first `-` takes them behind a
    # backslash only. A value's first token now grows as the rule's root reads it.
    v = '-' + 'Ab3x7Kq2Lm4Rt9Zp5Wq'
    px_compile({v: 'keys/esc'})
    for t in ('x foo;x2d' + v[1:] + ' y', 'x foo;\\x2d' + v[1:] + ' y'):
        assert px_redact(t) == 'x foo;[REDACTED' + ':known:keys/esc] y', t
    assert px_redact('x ' + v + ' y') == 'x [REDACTED' + ':known:keys/esc] y'
    px_compile(kn)


test_a_cut_tail_after_another_characters_escape_letters_is_hidden()


def test_a_long_run_of_a_backslashs_escapes_costs_linear_time():
    # A value led by `c`, `C`, `4` or `;` then a backslash, before a long run of a backslash's escapes, each of which
    # ends in one of those (`\x5c`, `%5Cu005C`, `\134`, `&#92;`): the value's root matched at each and its encoded run
    # read the rest from there, 38 to 99 s of CPU at 400,000 characters. Each run is timed at 100,000 and 400,000
    # characters in CPU time (process_time), best of 3, the two taken in turn so a load that comes and goes falls on
    # both: at most 8 times (4x the text: linear measured 3.5 to 4.7; quadratic gives 16; 8 sits between). Over 2 s at
    # 100,000 fails at once (about 15 times the linear cost, as above).
    px_compile({c + '\\' + 'Cd9Qw7Xz': 'keys/esc' for c in ('c', 'C', '4', ';')})

    def cpu(t):
        t0 = time.process_time()
        px_redact(t)
        return time.process_time() - t0
    for unit in ('\\x5c', '\\134', '\\u005C', '%5Cx5c', '%5Cu005C', '&#92;u005c', '%5C%5Cu005c', '&#x5c;134', '&#92;',
                 '%5C'):
        small, large = unit * (100_000 // len(unit)), unit * (400_000 // len(unit))
        times = [cpu(small)]
        assert times[0] < 2, (unit, times[0])
        times += [cpu(large), cpu(small), cpu(large), cpu(small), cpu(large)]
        assert min(times[1::2]) <= 8 * min(times[::2]), (unit, times)
    px_compile(kn)


test_a_long_run_of_a_backslashs_escapes_costs_linear_time()


# The hook when the stored secrets can't be read or compiled: the token and value rules still redact the output.
def hook_in_process(event, encoding='utf-8'):
    sys.stdin = as_stdin(event, encoding)
    sys.stdout = io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
    under_test.hook()
    sys.stdout.flush()
    raw = sys.stdout.buffer.getvalue()
    return json.loads(raw)['hookSpecificOutput']['updatedToolOutput'] if raw.strip() else None


def broken_harvest(extra):
    raise ValueError('a store could not be parsed')


gh = 'ghp_' + r(36)
event = {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_response': {'stdout': f'GITHUB_TOKEN={gh}\nok', 'stderr': ''}}
try:
    for broken in (broken_harvest, lambda extra: ({1: 'not a string'}, {}, [], set())):  # harvest raises; compile raises
        under_test.harvest = broken
        answer = hook_in_process(event)
        assert answer is not None and gh not in answer['stdout'] and '[REDACTED:github-token]' in answer['stdout'], answer
    # and a stored value whose pattern can't be built, which only a text that may hold it compiles: the values go, the
    # token and value rules run again over the result, and what the first pass masked is still answered
    value = 'Zq' + r(30) + '7'

    def broken_trie(words):
        if words:
            raise RecursionError('made up')
        return real_trie(words)
    real_trie, under_test.trie_regex = under_test.trie_regex, broken_trie
    under_test.harvest = lambda extra: ({value: 'keys/k'}, {}, [], set())
    after = 'ghp_' + r(36)
    cases = [{'stdout': f'GITHUB_TOKEN={gh}\n', 'stderr': value},
             # the token and the value in one string, and a token in a field after it: the second pass is over all
             {'stderr': f'GITHUB_TOKEN={gh}\n', 'stdout': f'{value} {gh}'},
             {'stdout': f'GITHUB_TOKEN={gh}\n', 'stderr': value, 'next': after},
             # and in JSON under a signature: a string the first pass redacted is remembered, and counts no hit again
             {'x': {'thinkingSignature': json.dumps({'a': 'pad ' * 80 + gh, 'b': value})}}]
    for resp in cases:
        answer = hook_in_process({**event, 'tool_response': resp})
        out = json.dumps(answer)
        assert answer is not None and gh not in out and after not in out and '[REDACTED:github-token]' in out, (resp, out)
        assert value in out, resp  # the stored value itself shows: the fallback ran
    under_test.trie_regex = real_trie
finally:
    under_test.harvest, sys.stdin, sys.stdout = real_harvest, real_stdin, real_stdout
under_test.KNOWN = kn


def test_the_hook_reads_utf_8_in_every_locale():
    real = under_test.harvest, sys.stdin, sys.stdout, under_test.KNOWN, under_test.RULES
    under_test.harvest = lambda extra: ({}, {}, [], set())
    try:
        text = 'Größe 5 €, 試験, TOKEN=' + 'gh' + 'p_' + r(36, rng=random.Random(11))
        for encoding in ('utf-8', 'latin-1', 'gbk', 'euc-jp', 'ascii'):
            got = hook_in_process({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_response': {'stdout': text}}, encoding)
            assert got and got['stdout'] == text[:text.index('gh')] + '[REDACTED:' + 'github-token]', (encoding, got)
    finally:
        under_test.harvest, sys.stdin, sys.stdout, under_test.KNOWN, under_test.RULES = real
        under_test.scanned.cache_clear()
        under_test.known_value.cache_clear()


test_the_hook_reads_utf_8_in_every_locale()


def test_data_beside_a_mime_type_is_kept_only_as_base64():
    # An MCP server's answer may hold a text under `data`; a picture's base64 stays, wrapped too, whatever stands in it by chance
    tok, b64 = 'gh' + 'p_' + r(36, rng=random.Random(12)), r(300, alnum + '+/', rng=random.Random(13))
    real = under_test.KNOWN, under_test.RULES
    kept = [b64 + tok + '==', '\r\n'.join([b64[:76], tok + b64[:36], b64[:20]]) + '\r\n', tok]
    under_test.KNOWN, under_test.RULES = {}, under_test.compile_rules({})
    for kind in ({'mimeType': 'text/plain'}, {'type': 'document', 'media_type': 'text/plain'}):
        for data in kept + ['TOKEN: ' + tok, 'TOKEN=' + tok, 'a line\n' + tok]:
            box = [{**kind, 'data': data}]
            under_test.redact_obj(box, under_test.Stats())
            assert (box[0]['data'] == data) is (data in kept) and (tok in box[0]['data']) is (data in kept), box
    under_test.KNOWN, under_test.RULES = real
    under_test.scanned.cache_clear()
    under_test.known_value.cache_clear()


test_data_beside_a_mime_type_is_kept_only_as_base64()


def test_a_remembered_string_is_masked_inside_a_json_signature_too():
    # A string that stands in a result and again in JSON under a signature: with a write-back on the count the second copy
    # would be left as it is if a string met again counted no hit. JSON that holds no secret stays byte for byte.
    gh = 'ghp_' + r(36)
    long = 'pad ' * 80 + gh
    kept = '{"a" :  1, "a": 2, "s": "\\u0041"}'
    got = hook({'hook_event_name': 'PostToolUse', 'tool_name': 'Read', 'tool_response': {
        'stdout': long, 'x': {'thinkingSignature': json.dumps({'summary': long})}, 'y': {'signature': kept}}})
    out = got['hookSpecificOutput']['updatedToolOutput']
    assert gh not in json.dumps(out) and out['y']['signature'] == kept, out


test_a_remembered_string_is_masked_inside_a_json_signature_too()


def test_a_json_string_nested_too_deep_switches_nothing_off():
    # json reads about 10,000 levels and raises RecursionError past them: the hook answered nothing for such a result,
    # and one such row of opencode.db stopped every scan of it.
    gh = 'ghp_' + r(36)
    deep = '[' * 20_000 + ']' * 20_000
    got = hook({'hook_event_name': 'PostToolUse', 'tool_name': 'Read', 'tool_response': {
        'stdout': f'GITHUB_TOKEN={gh}', 'x': {'thinkingSignature': deep}}})
    out = got['hookSpecificOutput']['updatedToolOutput']
    assert gh not in json.dumps(out) and out['x']['thinkingSignature'] == deep, out['stdout']
    d = T + '/deep'
    os.makedirs(d)
    with sqlite3.connect(d + '/opencode.db') as c:
        c.execute('create table part (id text primary key, data text not null)')
        c.execute('insert into part values (?, ?)', ('deep', '[' * 20_000 + f'"token {gh}"' + ']' * 20_000))
        c.execute('insert into part values (?, ?)', ('next', json.dumps({'text': f'token {gh}'})))
    changes = cs.db_scan(d + '/opencode.db', cs.Stats(), collections.Counter())
    assert len(changes) == 2 and not any(gh in new for *_, new in changes), len(changes)


test_a_json_string_nested_too_deep_switches_nothing_off()


def test_a_json_string_read_deeper_than_it_is_walked_switches_nothing_off():
    # Python 3.14's json reads some 60,000 levels, and the walk over what it read goes as deep as the recursion limit: the
    # hook answered nothing for a string between the two. A low limit makes the same gap with 3.12's and 3.13's json, which
    # stops near 10,000 whatever the limit is (3.11's counts by the limit, in steps of its own near it).
    gh = 'ghp_' + r(36)
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(1_000)
    try:
        for depth in (*range(900, 1_001 if sys.version_info >= (3, 12) else 980), 5_000):
            deep = '[' * depth + ']' * depth
            box = [{'stdout': f'GITHUB_TOKEN={gh}', 'x': {'thinkingSignature': deep}}]
            try:
                under_test.redact_obj(box, under_test.Stats())
            except RecursionError:
                raise AssertionError(f'{depth} levels') from None
            assert gh not in box[0]['stdout'] and box[0]['x']['thinkingSignature'] == deep, depth
    finally:
        sys.setrecursionlimit(limit)


test_a_json_string_read_deeper_than_it_is_walked_switches_nothing_off()


def test_stored_json_read_deeper_than_it_is_walked_is_masked_as_text():
    # The same gap in what a run reads: one such line ended the read of its file, one such row that of opencode's database,
    # at every run. The rules run on its text now, as on one too deep for json.
    gh = 'ghp_' + r(36)
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(1_000)
    try:
        for depth in (*range(900, 1_001 if sys.version_info >= (3, 12) else 980), 5_000):
            for a, b in ('[]', ('{"a":', '}')):
                deep = f'{a * depth}"token {gh}"{b * depth}'
                try:
                    masks, problem = under_test.chunk_masks(deep.encode(), under_test.Stats(), True)
                    row = under_test.scrub_value(deep, under_test.Stats())
                except RecursionError:
                    raise AssertionError(f'{depth} levels of {a}') from None
                assert [(at, len(m)) for at, m in masks] == [(deep.index(gh), len(gh))] and not problem, (depth, a, problem)
                assert row and gh not in row and row.startswith(a * depth) and row.endswith(b * depth), (depth, a)
    finally:
        sys.setrecursionlimit(limit)


test_stored_json_read_deeper_than_it_is_walked_is_masked_as_text()


def test_a_file_of_unended_blocks_is_read_in_linear_time():
    # A regex ran from each BEGIN line to the end of the file: 10,000 of them cost each hook call 6 s of CPU.
    text = '-----BEGIN A KEY-----\n' * 10_000
    t0 = time.process_time()
    assert not list(under_test.shared_lines(text))
    # a block with no line of base64 in it (a placeholder), and one whose body is one long line: the whole key
    for body in ('...', under_test.MAGIC + r(400, alnum)):
        assert not list(under_test.shared_lines(f'-----BEGIN A KEY-----\n{body}\n-----END A KEY-----\n')), body[:30]
    dt = time.process_time() - t0
    assert dt < 2, dt  # about 0.01 s; 6.5 s with a regex run from each


test_a_file_of_unended_blocks_is_read_in_linear_time()


def test_the_known_rule_builds_a_long_value_and_a_deep_prefix_chain():
    # A trie that recurses once per character raises RecursionError in compile at a 64 KB value, and the hook would then
    # drop every known value to the token-only fallback. Built with 60 frames to spare, so the build itself
    # holds no frame per character or per level; a chain of 500 values, each a prefix of the next, nests 500 deep.
    long_value = r(65536, B64)
    chain_base = r(600, B64)
    chain = [chain_base[:8 + i] for i in range(500)]
    for what, words in (('64 KB value', [long_value]), ('500-deep prefix chain', chain)):
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(len(__import__('inspect').stack(0)) + 60)
        try:
            pattern = under_test.trie_regex(words)
        except RecursionError:
            pattern = None
        finally:
            sys.setrecursionlimit(limit)
        assert pattern is not None, what
        known = {w: 'keys/deep' for w in words}
        px_compile(known)
        for w in (words[0], words[-1]):
            out = px_redact('before ' + w + ' after')
            assert out == 'before [REDACTED:known:keys/deep] after', (what, len(w), out[:80])
    px_compile(kn)


test_the_known_rule_builds_a_long_value_and_a_deep_prefix_chain()


# --- cut pieces: a piece another program's cut left of a key-shaped known value
CUT_VALUE = 'Ab1Cd2Ef3Gh4Ij5/' + 'Kl6+Mn7Op8Qr9St0'  # key-shaped, made up


def test_a_byte_cut_piece_of_a_known_value_is_hidden_in_any_encoding():
    px_compile({CUT_VALUE: 'keys/cut'})
    m = '[REDACTED:known:keys/cut]'
    for enc in ('raw', 'json-slash', 'percent', 'html-hex', 'u-all'):
        shown = (lambda v: v) if enc == 'raw' else ENCODERS[enc]
        assert px_redact('cut ' + shown(CUT_VALUE[:20]) + '...') == 'cut ' + m + '...', enc
        assert px_redact('cut ' + shown(CUT_VALUE[-20:]) + ' x') == 'cut ' + m + ' x', enc
    for k in range(8, len(CUT_VALUE)):  # head -c k, then the newline a print adds; and the tail a cut from the left leaves
        assert px_redact('x ' + CUT_VALUE[:k] + '\n') == 'x ' + m + '\n', k
        assert px_redact('...' + CUT_VALUE[-k:] + ' end') == '...' + m + ' end', k
    # a piece shorter than PIECE_MIN shows; a head that the text goes on past is no piece (another key's first line
    # often shares its first 16 characters: its DER header and the modulus's length)
    assert px_redact('x ' + CUT_VALUE[:7] + '\n') == 'x ' + CUT_VALUE[:7] + '\n'
    other = CUT_VALUE[:16] + 'Zz9Yy8Xx7Ww6Vv5U'
    assert px_redact('x ' + other + ' y') == 'x ' + other + ' y'
    px_compile(kn)


def test_a_vendor_keys_public_prefix_is_no_cut_piece():
    # Every key of a format starts with its prefix, so a stored key made `sk-or-v1-[` in the scrubbers' own rule and
    # test lines read as a cut key. A head piece must reach PIECE_MIN past the prefix.
    keys = {'anthropic': ('sk-ant-api03-', 'Zq7' + r(40)), 'openai': ('sk-proj-', 'Zq7' + r(40)),
            'openrouter': ('sk-or-v1-', r(40, '0123456789abcdef') + 'Z9'), 'github': ('github_pat_', 'Zq7' + r(40)),
            'stripe': ('sk_live_', 'Zq7' + r(24)),
            'anthropic refresh token': ('sk-ant-ort01-', 'Zq7' + r(40))}
    for name, (pre, body) in keys.items():
        key = pre + body
        px_compile({key: 'keys/vendor'})
        m = '[REDACTED:known:keys/vendor]'
        for t in (f"startswith('{pre}')", f'"{pre}"', f'{pre}...', f'`{pre}`', f"x = '{pre}' + y", f'{pre} .', f'{pre}\n',
                  f"r'{pre}['"):
            assert px_redact(t) == t, (name, t)
        assert px_redact('k ' + key + ' z') == 'k ' + m + ' z', name  # the whole key still goes
        n = len(pre) + under_test.PIECE_MIN
        assert px_redact('cut ' + key[:n] + '...') == 'cut ' + m + '...', (name, 'prefix + 8 hidden')
        assert px_redact('cut ' + key[:n - 1] + '...') == 'cut ' + key[:n - 1] + '...', (name, 'prefix + 7 shows')
        assert px_redact('cut ' + key[:n + 5] + '\n') == 'cut ' + m + '\n', name
        assert px_redact('...' + key[-20:] + ' end') == '...' + m + ' end', (name, 'a tail is as before')
    px_compile(kn)


def test_the_public_header_list_is_closed_and_each_header_belongs_to_a_token_rule():
    rules = dict(under_test.TOKEN_RULES)
    for rule, headers in under_test.PUBLIC_HEADERS.items():
        for h in headers:
            assert len(h) >= under_test.PIECE_MIN, (rule, h)  # a shorter one can't be a head piece by itself
            body = r(8) + '-' + r(40) if rule == 'tailscale-key' else 'Zq7' + r(57)
            m = re.search(rules[rule], h + body)
            assert m and m.start() == 0, (rule, h)  # the rule knows a key that starts with it
            assert under_test.public_len(h + body) == len(h), (rule, h)
        assert not [a for a in headers for b in headers if a != b and b.startswith(a)], rule  # none a prefix of another
    # a closed list: random tokens, a token of a lower-case alphabet and Slack's ids get no public header, so a cut
    # of 8 or more characters is hidden (the first form, a pattern over lower-case words, showed up to 39 of 40)
    slack = 'xoxb-' + r(12, string.digits) + '-' + r(12, string.digits) + '-' + r(24)
    lower = {t: 'keys/lower' for t in (r(40, 'abcdefghijklmnopqrstuvwxyz0123456789-_') for _ in range(60))}
    tokens = {t: 'keys/b64u' for t in (r(40, alnum + '-_') for _ in range(300))}
    for known in (dict(lower), dict(tokens), {slack: 'keys/slack'}):
        px_compile(known)
        for t in known:
            if not under_test.key_shaped(t):
                continue
            assert under_test.public_len(t) == 0, t
            for n in range(8, len(t)):
                out = px_redact('cut ' + t[:n] + '...')
                assert out == 'cut [REDACTED:known:' + known[t] + ']...', (known[t], n, out)
    px_compile(kn)


def test_a_key_that_names_its_vendor_after_sk_shows_that_start_alone():
    # The start every key of a product has (`sk-`, a lower-case word, a dash), which its docs print, was taken for a cut
    # piece of the stored key. It shows, whole or cut, in any encoding; one character more of the key hides all of it.
    g, hexd, m = random.Random(34), '0123456789abcdef', '[REDACTED:known:keys/vendor]'  # its own draws
    for pre, body in (('sk-madeup-', 'Zq7' + r(40, rng=g)), ('sk-acme-', r(47, hexd, rng=g) + '7'),
                      ('sk-madeup-', 'q' + r(40, alnum + '-_', rng=g) + '7')):
        key = pre + body
        px_compile({key: 'keys/vendor'})
        assert under_test.key_shaped(key) and under_test.public_len(key) == 0
        for shown in {pre, pre[:-1], pre[:8]}:
            for t in (f'a key starts with `{shown}`', f"startswith('{shown}')", f'{shown}...', f'{shown}\nnext', shown,
                      f'{shown}<your key>', f'"key": "{shown.replace("-", chr(92) + "u002d")}"', shown.replace('-', '%2D') + '&x=1'):
                assert px_redact(t) == t, (pre, t)
        for n in range(len(pre) + 1, len(key)):
            assert px_redact('cut ' + key[:n] + '...') == 'cut ' + m + '...', (pre, n)
        assert px_redact('k ' + key + ' z') == 'k ' + m + ' z'
        for n in (8, 20, len(key) - 4):  # a tail cut is as before, one that starts inside the word too
            assert px_redact('...' + key[-n:] + ' end') == '...' + m + ' end', (pre, n)
        assert under_test.vendor_len(key) == len(pre)
    # hidden from 8 characters as before: a second word, words with no `sk-` first (a password made of them), upper case,
    # a digit in the word, `_`, a word with no dash after it, and a key of a listed format (8 past its header)
    rest = 'Zq7' + r(30, rng=g)
    for pre, start, first in (('sk-madeup-live-', 10, 11), ('correct-horse-battery-', 0, 8), ('mk-madeup-', 0, 8),
                              ('sk-Madeup-', 0, 8), ('sk-made4up-', 0, 8), ('sk_madeup_', 0, 8), ('sk-madeuplive', 0, 8),
                              ('xsk-madeup-', 0, 8), ('sk-proj-', 8, 16)):
        key = pre + rest
        assert under_test.vendor_len(key) == start, pre
        px_compile({key: 'keys/vendor'})
        for n in range(first, len(key)):
            assert px_redact('cut ' + key[:n] + '...') == 'cut ' + m + '...', (pre, n)
    px_compile(kn)


def test_a_dotted_vendor_key_is_cut_to_no_piece():
    # SendGrid, JWTs, Google's ya29. and AQ. keys hold dots: they have pieces through the token rules (key_shaped), and
    # without them a cut of a stored one showed up to 69 of its characters. Dotted formats no token rule knows have them
    # through KEY_SHAPE's dot: without it a cut of a stored Discord, Vault, Doppler, kubeadm or Mapbox token showed its
    # body (816 of 816 Discord cuts). Each made-up value's last part holds a digit: one of letters only reads as a name
    # (NAME_END) and has no pieces.
    b64u = alnum + '-_'
    hexd = '0123456789abcdef'
    keys = {'sendgrid': 'SG.' + r(22, b64u) + '.' + r(43, b64u), 'jwt': 'eyJ' + r(20, b64u) + '.eyJ' + r(20, b64u) + '.' + r(20, b64u),
            'ya29': 'ya29.' + 'Zq7' + r(40, b64u), 'aq': 'AQ.' + 'Zq7' + r(50, b64u),
            'discord': 'MTA' + r(21) + '.' + r(6) + '.' + r(26, b64u) + '7', 'vault': 'hvs.' + r(89, b64u) + '7',
            'vault-legacy': 's.' + r(23) + '7', 'doppler': 'dp.st.' + 'dev.' + r(39) + '7', 'kubeadm': r(6, 'abcdefghijklmnopqrstuvwxyz0123456789') + '.' + r(15, hexd) + '7',
            'mapbox': 'sk.eyJ' + r(40, b64u) + '.' + r(21, b64u) + '7', 'cloudflare-origin-ca': 'v1.0-' + r(24, hexd) + '-' + r(145, hexd) + '7',
            # a last part of letters only, longer than NAME_END's 18 (the longest letters-only top-level domain): no name end
            'discord-letters-last': 'MTA' + r(21) + '.' + r(6) + '.' + r(27, string.ascii_letters),
            'mapbox-letters-last': 'sk.eyJ' + r(40, b64u) + '.' + r(22, string.ascii_letters),
            # an Azure Entra client secret holds `~` (KEY_SHAPE), an FCM server key `:` (its token rule)
            # (this one ends in a dot and letters, a name's end: its token rule gives it pieces all the same)
            'azure-secret': r(3) + '8Q~' + r(30, alnum + '_~-') + '.Abc', 'fcm': 'AAAA' + r(7, b64u) + ':APA91b' + r(134, b64u)}
    px_compile({k: 'keys/' + n for n, k in keys.items()})
    for name, key in keys.items():
        assert under_test.key_shaped(key), name
        assert px_redact('k ' + key + ' z') == 'k [REDACTED:known:keys/' + name + '] z', name
        public = key.index('.') + 1 if name == 'jwt' else 0  # its header, which names its algorithm
        for n in range(under_test.PIECE_MIN, len(key)):
            heads = () if n < public + under_test.PIECE_MIN else ('cut ' + key[:n] + '...', 'cut ' + key[:n] + '\n')
            for shown in (*heads, '...' + key[-n:] + ' end'):
                out = px_redact(shown)
                assert not shows([key[public:]], out, under_test.PIECE_MIN), (name, n, shown[:8], out)
    px_compile({})  # an FCM server key nobody stored is the token rule's
    assert px_redact('key=' + keys['fcm'] + ' x') == 'key=[REDACTED:fcm-server-key] x'
    assert px_redact('"' + keys['fcm'] + '"') == '"[REDACTED:fcm-server-key]"'
    assert px_redact('from the portal: ' + keys['azure-secret'] + ' x') == 'from the portal: [REDACTED:azure-client-secret] x'
    # The azure rule's left boundary and its cap. A token character right before it is no start (gitleaks' shape starts
    # the secret there); glued onto more token characters, only its 40 (Entra's length: 3, a digit, Q~, 34) go.
    sec = keys['azure-secret']
    assert len(sec) == 40 and '[REDACTED:azure-client-secret]' not in px_redact('see x' + sec + ' x')
    assert px_redact('from: ' + sec + 'Tail99 x') == 'from: [REDACTED:azure-client-secret]Tail99 x'
    px_compile(kn)


def test_a_name_value_line_has_no_pieces_and_a_token_with_an_equals_sign_has():
    # A bare key file's NAME=value line is stored whole: its head is the name, so it has no pieces and text naming the
    # variable keeps it. An Atlassian API token holds `=` too (ATATT3, base64url, `=`, 8 hex), with a run of letters and
    # digits before it: with any `=` refused, 7 of 7 head cuts of a stored one showed.
    line = 'DB_PASSWORD=' + 'Zq7' + r(20)
    atl = 'ATATT3' + r(180, alnum + '-_') + '=' + r(8, '0123456789ABCDEF')
    px_compile({line: 'keys/env', atl: 'keys/atl'})
    for n in range(under_test.PIECE_MIN, len(atl), 7):
        for shown in ('cut ' + atl[:n] + '...', '...' + atl[-n:] + ' end'):
            assert not shows([atl], px_redact(shown), under_test.PIECE_MIN), (n, shown[:8])
    assert not under_test.key_shaped(line) and under_test.key_shaped(atl)
    assert under_test.key_shaped('Zq7' + r(30) + '==')  # padding is no `=`
    for t in ('set DB_PASSWORD in the env', 'export DB_PASSWORD=$(cat f)', 'DB_PASSWORD='):
        assert px_redact(t) == t, t
    px_compile(kn)


test_a_name_value_line_has_no_pieces_and_a_token_with_an_equals_sign_has()


def test_a_value_a_token_rule_matches_is_key_shaped_whatever_its_runs():
    # AIza, glpat- and dckr_pat_ keys are short and may have `_` or `-` every few characters, so no 12-character run of
    # letters and digits holds both: 1 to 3 of 16 made-up keys of those formats had no pieces. A token rule's own match
    # is enough. A human password with the same look (16 characters, separators) still has none.
    keys = {'aiza': 'AIza' + 'Ab3d_Ef6G_Hj8K_Mn0P_Qr2S_Tu4V_Wx6Y9',
            'glpat': 'glpat-' + 'abcde_fghij_klmno_pqrst-uvwxy',
            'dckr': 'dckr_pat_' + 'abcdefg_hijklmn_opqrstu_vwxyz'}
    px_compile({k: 'keys/' + n for n, k in keys.items()})
    for name, key in keys.items():
        assert not any(under_test.mixed(run) for run in under_test.KEY_RUN.findall(key)), name  # no run holds both
        assert under_test.key_shaped(key), name
        # every cut, each number with its reason: a head piece exists from public_len(key) + PIECE_MIN characters (the
        # header, 0 for AIza and glpat- whose headers are under 8, is public and no piece; 8 past it is the least a cut
        # hides), a tail piece from PIECE_MIN; nothing of the key past its header may show in a run of PIECE_MIN. A shorter
        # head holds nothing of the key past the header that is hidden by design (dckr_pat_ is 9 characters, so a cut of
        # it shows its 9 and, with 7 more, still is no piece).
        hdr = under_test.public_len(key)
        for n in range(len(key)):
            for shown, ok in (('cut ' + key[:n] + '...', n >= hdr + under_test.PIECE_MIN),
                              ('...' + key[-n:] + ' end', n >= under_test.PIECE_MIN)):
                if n and ok:
                    out = px_redact(shown)
                    assert not shows([key[hdr:]], out, under_test.PIECE_MIN), (name, n, shown[:8], out)
    human = 'Correct-Horse-Battery-Staple-1'
    assert under_test.KEY_SHAPE.fullmatch(human) and not under_test.key_shaped(human)
    px_compile(kn)


def test_a_telegram_token_has_pieces_and_a_hostname_has_none():
    # key_shaped asks the token rules first: a Telegram bot token (`<digits>:AA<33>`) holds a colon KEY_SHAPE refuses,
    # so it had no pieces and a `tail -c 36` printed its 35 secret characters. And a hostname or a file name stored as a
    # line of a key file (RDS, a CDN, Azure, a tunnel, a mail host, an NLB with a capital in its name, a Windows host in
    # capitals, a k8s service, an EC2 name, Key Vault, appspot, Heroku, an onion, a backup archive, a public key file, a
    # host before a path, an FQDN with its trailing dot) is no key: it holds a name's end (NAME_END), and a text naming
    # its domain must keep it (when any dotted value counted, a stored host hid `example.com` in about 2% of the files
    # tried, and `github.com` before a path in 1%).
    tok = '7123456789:AA' + r(33, alnum + '_-')
    px_compile({tok: 'keys/telegram'})
    assert under_test.key_shaped(tok)
    # its `<digits>:` is the bot's public id (every chat sees it): its header, so the id alone is no piece
    assert under_test.public_len(tok) == 11, under_test.public_len(tok)
    for t in ('getMe: {"ok":true,"result":{"id":7123456789,"is_bot":true}}', 'from.id 7123456789 in every update',
              'bot 7123456789: started'):
        assert px_redact(t) == t, t
    assert px_redact('cut ' + tok[:11 + under_test.PIECE_MIN] + '...') == 'cut [REDACTED:known:keys/telegram]...'
    for n in range(under_test.PIECE_MIN, len(tok)):
        for shown in ('cut ' + tok[:n] + '...', '...' + tok[-n:] + ' end'):
            assert not shows([tok[11:]], px_redact(shown), 8), (n, shown[:12])
    hosts = {'rds': 'mydb.c9akciq32abc.us-east-1.rds.aws.example.com', 'cloudfront': 'd1a2b3c4d5e6f7.cloudfront.example.net',
             'azure': 'mystorageacct2024.blob.core.example.net', 'tunnel': '00000000-1111-4222-8333-0123456789ab.tunnel.example.com',
             'ngrok': 'a1b2c3d4e5f6.ngrok-free.example.org', 'mail': 'mx7k2p9q4r1s.mail.example.com',
             'nlb': 'Prod-NLB-0123456789abcdef.elb.us-west-2.aws.example.com', 'windows': 'SRV-DB-0123456789AB.corp.example.com',
             'k8s': 'my-svc2024abcdef.my-namespace.svc.cluster.local', 'ec2': 'ip-10-0-12-34.us-west-2.compute.internal',
             'keyvault': 'kv-prod2024abcdef.vault.azure.example.net', 'appspot': 'my-project-123456abc.appspot.example.com',
             'heroku': 'shielded-mesa-12345abc.herokuapp.example.com', 'onion': 'abcdefgh2345ijklmnop67qrstuv.onion',
             'archive': 'backup-2024-11-08T0300abc.tar.gz', 'pubkey': 'id_ed25519_github2024abc.pub',
             'host, path': 'github.com/myorg/service-2024abcdef12', 'fqdn': 'mydb.c9akciq32abc.us-east-1.rds.aws.example.com.',
             'idn': 'shop2024abcdef12.xn--p1ai', 'idn, path': 'api2024abcdef12.example.xn--fiqs8s/v1/items'}
    texts = {'rds': 'host: "*.rds.aws.example.com" (any RDS)', 'cloudfront': 'served from "cloudfront.example.net"',
             'azure': 'see "blob.core.example.net"', 'tunnel': 'CNAME to tunnel.example.com', 'ngrok': 'open "ngrok-free.example.org"',
             'mail': 'write to ops@mail.example.com or bob@mail.example.com', 'nlb': 'see "elb.us-west-2.aws.example.com"',
             'windows': 'ask corp.example.com or "example.com"', 'k8s': 'curl my-namespace.svc.cluster.local',
             'ec2': 'any "us-west-2.compute.internal" host', 'keyvault': 'see "vault.azure.example.net"', 'appspot': 'on "appspot.example.com"',
             'heroku': 'deployed to "herokuapp.example.com"', 'onion': 'reach it as ".onion"', 'archive': 'restore "backup-2024-11-08"',
             'pubkey': 'copy id_ed25519_github2024 and "github2024abc.pub"',
             'host, path': 'clone it from github.com or "github.com/myorg"',
             'fqdn': 'connect to mydb.c9akciq32abc.us-east-1.rds.aws.example.com (port 5432)',
             'idn': 'open shop2024abcdef12 in a browser', 'idn, path': 'call api2024abcdef12.example.xn--fiqs8s (v1)'}
    for name, host in hosts.items():
        px_compile({host: 'keys/hosts'})
        assert not under_test.key_shaped(host), name
        assert px_redact(texts[name]) == texts[name], name
    px_compile(kn)


def test_a_stored_one_line_pem_has_pieces_past_its_public_armour():
    # An `.env` file stores a key as one line, `\\n`-joined (Firebase, GCP service accounts, Apple .p8). A short cut of it
    # is no private-key rule's: a head cut inside a first line whose start the rule doesn't know (these made-up bodies)
    # or short of a whole first line, and a tail cut with under 48 characters of body before its END line (PEM_RUN, which
    # the mirror needs). So it has pieces (4 of 15 head cuts and 9 of 12 tail cuts showed body when it had none), and its armour is public
    # (public_len, public_tail): the armour alone was hidden wherever a text names a key, the scrubbers' own PEM_HEAD too.
    forms = {  # how a key is stored on one line, or whole
        'literal \\n, trailing': lambda h, b, t: h + '\\n' + '\\n'.join(b) + '\\n' + t + '\\n',
        'literal \\n, no trailing': lambda h, b, t: h + '\\n' + '\\n'.join(b) + '\\n' + t,
        'literal \\r\\n': lambda h, b, t: h + '\\r\\n' + '\\r\\n'.join(b) + '\\r\\n' + t + '\\r\\n',
        'real newlines': lambda h, b, t: h + '\n' + '\n'.join(b) + '\n' + t + '\n'}
    n_min = under_test.PIECE_MIN
    for head, tail in (('-----BEGIN PRIVATE KEY-----', '-----END PRIVATE KEY-----'),
                       ('-----BEGIN EC PRIVATE KEY-----', '-----END EC PRIVATE KEY-----')):
        for padded in (False, True):  # a last line with `=` padding: the `=` filter once kept such a value from pieces
            body = [both_cases(64), both_cases(56) + ('==' if padded else '')]
            for form, make in forms.items():
                v = make(head, body, tail)
                what = (head, padded, form)
                assert under_test.key_shaped(v), what
                lead, trail = under_test.public_len(v), under_test.public_tail(v)
                px_compile({v: 'keys/env'})
                for t in ('a file starting ' + head + ' in the backup folder', 'grep -l "' + head + '" -r .',
                          "PEM_HEAD = r'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----'",
                          'ends with ' + tail + ' and a newline', 'the file ends ' + tail + '\\n', head + '\\n'):
                    assert px_redact(t) == t, (what, t)
                assert v[:lead].startswith(head) and v[lead:].startswith(body[0]), what  # the armour and its break, no more
                assert v[-trail:].lstrip('\\rn\r\n').startswith(tail) and v[:-trail].endswith(body[-1]), what
                # every cut from PIECE_MIN past the public armour, to the value's end less one (the whole value is the
                # known rule's): nothing of the body shows in a run of PIECE_MIN. The cut is set off by dots, which the
                # value lacks: a space would read as the value's own (`PRIVATE KEY`) and carry the piece into the word.
                for k in range(lead + n_min, len(v), 5):
                    out = px_redact('cut ' + v[:k] + '...')
                    assert not shows(body, out, n_min), (what, 'head', k)
                for k in range(trail + n_min, len(v), 5):
                    out = px_redact('...' + v[-k:] + ' end')
                    assert not shows(body, out, n_min), (what, 'tail', k)
                assert px_redact('APPLE_KEY="' + v + '"') == 'APPLE_KEY="[REDACTED:known:keys/env]' + '\n' * v.count('\n') + '"', what
    px_compile(kn)


test_a_stored_one_line_pem_has_pieces_past_its_public_armour()


def test_a_piece_grows_over_a_run_of_backslashes_in_the_stored_value():
    # A key stored with `\\\\n` between its lines (a .env written from a JSON-escaped string, Terraform's jsonencode), or
    # any run of backslashes: the piece grew one character at a time, and the value's first backslash took the text's whole
    # run (a run is one token, as trie_regex reads a value), so it stopped at the first break and cuts showed (head cuts
    # 8-39 into the body, nearly every tail cut). The runs here are 2 and 3 backslashes.
    n_min = under_test.PIECE_MIN
    for run in ('\\\\', '\\\\\\'):
        body = [both_cases(64), both_cases(64), both_cases(40)]
        v = '-----BEGIN PRIVATE KEY-----' + run + 'n' + (run + 'n').join(body) + run + 'n-----END PRIVATE KEY-----' + run + 'n'
        lead, trail = under_test.public_len(v), under_test.public_tail(v)
        assert v[lead:].startswith(body[0]) and v[:-trail].endswith(body[-1]), len(run)
        px_compile({v: 'keys/env'})
        for k in range(lead + n_min, len(v), 5):
            assert not shows(body, px_redact('cut ' + v[:k] + '...'), n_min), (len(run), 'head', k)
        for k in range(trail + n_min, len(v), 5):
            assert not shows(body, px_redact('...' + v[-k:] + ' end'), n_min), (len(run), 'tail', k)
    px_compile(kn)


test_a_piece_grows_over_a_run_of_backslashes_in_the_stored_value()


def test_a_one_line_value_with_a_key_beside_another_pem_block_has_pieces():
    # `openssl ecparam -genkey` writes EC PARAMETERS before the key; an mTLS variable holds a certificate and its key, in
    # either order. Stored on one line no private-key rule matched it whole, so it had no pieces, and every tail cut into
    # the key's body showed. Everything outside the key's body is public: the parameters and the certificate are.
    ecp = '-----BEGIN EC PARAMETERS-----\\nBggqhkjOPQMBBw==\\n-----END EC PARAMETERS-----'
    cert = '-----BEGIN CERTIFICATE-----\\n' + '\\n'.join(both_cases(64) for _ in range(3)) + '\\n-----END CERTIFICATE-----'
    n_min = under_test.PIECE_MIN
    for kind, before, after in (('ec params + key', ecp + '\\n', ''), ('cert + key', cert + '\\n', ''),
                                ('key + cert', '', '\\n' + cert)):
        head, tail = ('-----BEGIN EC PRIVATE KEY-----', '-----END EC PRIVATE KEY-----') if 'ec' in kind else \
                     ('-----BEGIN PRIVATE KEY-----', '-----END PRIVATE KEY-----')
        body = [both_cases(64), both_cases(56)]
        v = before + head + '\\n' + '\\n'.join(body) + '\\n' + tail + after + '\\n'
        assert under_test.key_shaped(v), kind
        lead, trail = under_test.public_len(v), under_test.public_tail(v)
        px_compile({v: 'keys/bundle'})
        for t in (before or cert, 'see ' + head + ' here', 'ends with ' + tail + ' and more'):
            assert px_redact(t) == t, (kind, t[:40])
        assert v[lead:].startswith(body[0]) and v[:-trail].endswith(body[-1]), kind  # all but the body is public
        # every head and tail cut from PIECE_MIN into the key's body, set off by dots (the value has none)
        for k in range(lead + n_min, len(v), 7):
            assert not shows(body, px_redact('cut ' + v[:k] + '...'), n_min), (kind, 'head', k)
        for k in range(trail + n_min, len(v), 7):
            assert not shows(body, px_redact('...' + v[-k:] + ' end'), n_min), (kind, 'tail', k)
    px_compile(kn)


test_a_one_line_value_with_a_key_beside_another_pem_block_has_pieces()


def test_a_password_hashs_parameter_head_is_no_piece_and_its_salt_is():
    # A stored argon2, bcrypt, sha-crypt or yescrypt hash has pieces (its token rule matches it whole), and its head is the
    # same in every hash a system writes: a doc quoting `$argon2id$v=19$m=65536,t=3,p=4$` or `$6$rounds=656000$` lost it.
    # The head is public (public_len), so a head piece needs PIECE_MIN characters of the salt past it.
    b64 = alnum + '+/'
    hashes = {'argon2id': ('$argon2id$v=19$m=65536,t=3,p=4$', r(22, b64) + '$' + r(43, b64)),  # 22 + 43: a 16-byte salt, 32-byte hash
              'bcrypt': ('$2b$12$', r(53, alnum + './')),  # 53: bcrypt's 22 salt and 31 hash characters
              # sha512-crypt with explicit rounds (mkpasswd -R, Ansible's password_hash): a 16-character salt, 86 of hash
              'sha-crypt': ('$6$rounds=656000$', r(16, alnum + './') + '$' + r(86, alnum + './')),
              'yescrypt': ('$y$j9T$', r(22, alnum + './') + '$' + r(43, alnum + './'))}  # 22 + 43: what mkpasswd writes
    for name, (head, rest) in hashes.items():
        h = head + rest
        px_compile({h: 'keys/hash'})
        assert under_test.key_shaped(h) and under_test.public_len(h) == len(head), name
        for t in ('the format is ' + head + ' then salt and hash', 'grep -c "' + head + '" /etc/shadow', head):
            assert px_redact(t) == t, (name, t)
        n = len(head) + under_test.PIECE_MIN  # the shortest head cut that is a piece: PIECE_MIN past the public head
        assert px_redact('cut ' + h[:n] + ' end') == 'cut [REDACTED:known:keys/hash] end', name
        assert px_redact('cut ' + h[:n + 10] + ' end') == 'cut [REDACTED:known:keys/hash] end', name
        assert px_redact('k ' + h + ' z') == 'k [REDACTED:known:keys/hash] z', name
    px_compile(kn)


test_a_password_hashs_parameter_head_is_no_piece_and_its_salt_is()


def test_a_tail_piece_after_an_escaped_line_break_or_tab_is_hidden():
    # A cut that starts a line inside a JSON string or a repr (a CLI's --json, jq, a .jsonl log): the character before the
    # piece is the `n` of `\\n`, a token character, so the piece's run seemed to go on and it showed (3,020 of 3,053 tail
    # cuts of made-up stored tokens). A real newline was always a boundary.
    # (When the character before the cut in the value is the escape's own letter, `n`, `t` or `r`, the piece takes that
    # letter too: the marker then stands right after the backslash, and nothing of the key shows either way.)
    keys = {'gh': 'ghp_' + r(36), 'b64': 'Zq7' + r(37, B64)}
    px_compile({k: 'keys/' + n for n, k in keys.items()})
    for name, key in keys.items():
        for k in range(under_test.PIECE_MIN, len(key), 3):
            cut = key[-k:]
            for before in ('==> f <==\\n', 'a\\tb\\t', 'line\\r\\n', '==> f <==\n'):
                out = px_redact('{"out": "' + before + cut + '"}')
                assert not shows([key], out, under_test.PIECE_MIN) and out.startswith('{"out": "' + before[:-2]), (name, k, before)
            out = px_redact(json.dumps({'out': '==> f <==\n' + cut}))
            assert not shows([key], out, under_test.PIECE_MIN), (name, k, 'json.dumps')
    px_compile(kn)


test_a_tail_piece_after_an_escaped_line_break_or_tab_is_hidden()


def test_a_tail_after_a_cut_inside_an_encoded_character_is_hidden():
    value = 'Ab3dEf6Gh8Jk' + '+' + 'Lm0Np2Qr4St6' + '/' + 'Uv8Wx0Yz2Bc4'  # key-shaped, made up
    px_compile({value: 'keys/enc'})
    for form, written in (('percent', urllib.parse.quote(value, safe='')),
                          ('dotnet-u', value.replace('+', '\\u002B').replace('/', '\\u002F')),
                          ('bytes-x', value.replace('+', '\\x2b').replace('/', '\\x2f'))):
        j = written.index('Lm0')
        lead = written.rfind('%' if form == 'percent' else '\\', 0, j)
        for k in range(lead + 1, j + 1):  # someone else's cut inside the encoded `+`, then the rest of the value
            out = px_redact('log ' + written[k:] + ' end')
            assert 'Lm0Np2Qr' not in out and 'Uv8Wx0' not in out and out.endswith(' end'), (form, k, out)
    # The walk back over a remnant stops at REMNANT_MAX + 1. A 101 KB run of the value's last 8 characters again and
    # again has a tail at each, and walking each back to the run's start took 168 s; bounded 0.22 s of CPU. 5 s is 20x that.
    t0 = time.process_time()
    px_redact(value[-8:] * 12625 + ' end')
    assert time.process_time() - t0 < 5, 'the remnant walk is not bounded'
    px_compile(kn)


def test_remnant_max_is_the_longest_remnant_of_a_key_character():
    # The walk back from a tail stops one past REMNANT_MAX: right only while no remnant is longer. A cuttable value
    # is ASCII (KEY_SHAPE and the token rules' formats), and every ASCII character's longest form is \\u00XX (5): the
    # token rules add `:` (Telegram, FCM), `$` and `,` (password hashes) and `%` (X's bearer token) to KEY_SHAPE's.
    # KEY_SHAPE's characters and two of those are checked here; the rest have the same forms.
    chars = [chr(i) for i in range(128) if under_test.KEY_SHAPE.fullmatch(chr(i) * 16)] + ['.', ':']
    assert set('+/_=.:~-') <= set(chars) and all(c.isalnum() or c in '+/_=.:~-' for c in chars), chars
    assert max(len(x) for c in chars for x in under_test.remnants(c)) == under_test.REMNANT_MAX
    # and the encodings hold no longer one: no string of the characters a character's forms are written with, one
    # longer than the longest remnant after a % or a backslash, is a way the known rule writes it
    import itertools
    for c in '+/_=.:~-':
        o = ord(c)
        forms = ['%02x' % o, 'u%04x' % o, 'x%02x' % o, '%03o' % o]
        written = under_test.char_at(c)[0]
        assert all(written.fullmatch(i + f) for i, f in zip('%\\\\\\', forms)), c  # the forms are real ones
        alphabet = sorted(set(''.join(forms)) | set(''.join(forms).upper()))
        n = under_test.REMNANT_MAX + 1
        assert not [t for t in itertools.product(alphabet, repeat=n)
                    if written.fullmatch('%' + ''.join(t)) or written.fullmatch('\\' + ''.join(t))], c
        # and no longer family of the forms writers use for a character: a form past REMNANT_MAX is a remnant the walk
        # back would miss, so each must either not be a way the known rule writes c, or be no longer than REMNANT_MAX
        longer = ['U%08x' % o, 'u{%x}' % o, 'x{%x}' % o, 'u%04x%04x' % (o, o), 'u%08x' % o, '0%o' % o, '00%o' % o,
                  'x%04x' % o, 'u00%02x' % o]
        for f in longer:
            for intro in ('%', '\\'):
                if written.fullmatch(intro + f) or written.fullmatch(intro + f.upper()):
                    assert len(f) <= under_test.REMNANT_MAX, (c, intro + f)


def test_a_tail_is_found_across_a_character_written_through_four_json_layers():
    # PHP-style `\/`: each layer doubles the backslashes and adds one, so four layers are 15 and the slash. grow_back
    # looks BACK_WINDOW back for the encoded character before the piece; the part before it shows if it can't see it.
    value = 'Ab3dEf6Gh8Jk' + '/' + 'Lm0Np2Qr4St6' + 'Uv8Wx0Yz2Bc4'
    px_compile({value: 'keys/layers'})
    for layers in range(0, 5):
        written = value
        for _ in range(layers):
            written = written.replace('\\', '\\\\').replace('/', '\\/')
        cut = written[written.index('Jk') + 2 - 10:]  # the text starts 10 characters before the encoded slash
        assert px_redact('log ' + cut + ' end') == 'log [REDACTED:known:keys/layers] end', (layers, cut)
    assert under_test.BACK_WINDOW >= 16  # four layers
    px_compile(kn)


def test_a_cut_piece_is_found_when_another_keys_anchor_overlaps_it():
    one, two = 'Qz9Kw4mR7bT2nP8sLxYc', 'Qz9+Kw4/mR7bT2nP8sLx'  # two key-shaped values that share a run, made up
    px_compile({one: 'keys/one', two: 'keys/two'})
    for kept in ('z9Kw4mR7bT2nP8sLxYc then retry', 'Kw4mR7bT2nP8sLxYc then retry', 'mR7bT2nP8sLxYc then retry'):
        out = px_redact(kept)
        assert 'nP8sLx' not in out and out.endswith(' then retry'), out
    px_compile(kn)


def test_a_key_folder_key_cut_to_a_width_shows_no_line():
    # diff -y and sdiff cut each column at 61 characters; cut -c1-100 of a journal line keeps what fits after its
    # prefix. Neither leaves a 64-character body line, so only the cut-piece rule sees them (826 of 877 and 445 of 458
    # lines show without it).
    a = [OSSH_FIRST] + [both_cases(70) for _ in range(5)] + [r(22, B64) + '==']
    b = [OSSH_FIRST] + [both_cases(70) for _ in range(5)] + [r(22, B64) + '==']
    os.makedirs(T + '/keys-width', exist_ok=True)
    for name, body in (('id_a', a), ('id_b', b)):
        with open(f'{T}/keys-width/{name}', 'w') as f:
            f.write(armoured('OPENSSH PRIVATE KEY', body))
    under_test.SOURCES = {'bare': [T + '/keys-width/*']}
    known = under_test.harvest([])[0]
    under_test.SOURCES = {}
    assert set(known) == set(a + b), sorted(known)
    for cmd in (['diff', '-y'], ['sdiff']):
        side = subprocess.run(cmd + [T + '/keys-width/id_a', T + '/keys-width/id_b'], capture_output=True,
                              text=True).stdout
        assert side and max(map(len, side.split('\n'))) > 120, cmd  # two columns
        px_compile(known)
        for vname, v in PREFIXED_VARIANTS.items():
            out = px_redact(v(side))
            assert not shows(a[1:] + b[1:], out), (cmd, vname)
    for shape in ('journal', 'journal, 64-char host'):
        logged = PREFIXED_SHAPES[shape](armoured('OPENSSH PRIVATE KEY', a))
        cut100 = ''.join(line[:100] + '\n' for line in logged.split('\n')[:-1])
        px_compile(known)
        for vname, v in PREFIXED_VARIANTS.items():
            assert not shows(a[1:], px_redact(v(cut100))), (shape, vname)
    px_compile(kn)


for test in (test_a_byte_cut_piece_of_a_known_value_is_hidden_in_any_encoding,
             test_a_vendor_keys_public_prefix_is_no_cut_piece,
             test_the_public_header_list_is_closed_and_each_header_belongs_to_a_token_rule,
             test_a_dotted_vendor_key_is_cut_to_no_piece,
             test_a_key_that_names_its_vendor_after_sk_shows_that_start_alone,
             test_a_telegram_token_has_pieces_and_a_hostname_has_none,
             test_a_value_a_token_rule_matches_is_key_shaped_whatever_its_runs,
             test_remnant_max_is_the_longest_remnant_of_a_key_character,
             test_a_tail_is_found_across_a_character_written_through_four_json_layers,
             test_a_tail_after_a_cut_inside_an_encoded_character_is_hidden,
             test_a_cut_piece_is_found_when_another_keys_anchor_overlaps_it,
             test_a_key_folder_key_cut_to_a_width_shows_no_line):
    test()


# --- colour codes inside a value: the rules also run on the text with every code removed
def grep_colour(pattern, path, *flags):  # the real grep's own codes; GREP_COLORS left out so its defaults apply
    env = {k: v for k, v in os.environ.items() if not k.startswith('GREP_COLOR')}
    return subprocess.run(['grep', '--color=always', *flags, pattern, path], capture_output=True, text=True,
                          env=env).stdout


def ugrep_colour(pattern, text):  # ugrep --color=always's codes, made by hand (ugrep need not be installed): ESC[1;31m, ESC[m
    return re.sub(pattern, lambda m: '\x1b[1;31m' + m.group() + '\x1b[m', text)


def bat_split(text, rng=random.Random(3)):  # a highlighter that colours every 6 to 12 characters, with bat's gutter
    out = []
    for i, line in enumerate(text.split('\n')[:-1]):
        pieces, p = [], 0
        while p < len(line):
            q = min(len(line), p + rng.randint(6, 12))
            pieces.append('\x1b[38;5;%dm%s\x1b[0m' % (rng.randint(100, 250), line[p:q]))
            p = q
        out.append(f'\x1b[38;5;244m{i + 1:4} │\x1b[0m ' + ''.join(pieces) + '\n')
    return ''.join(out)


def test_a_key_folder_value_split_by_colour_codes_shows_nothing():
    body = [OSSH_FIRST] + [both_cases(70) for _ in range(5)] + [r(22, B64) + '==']
    token = 'tok' + r(29) + '7'
    password = 'Zq7' + 'a' + r(9) + '0' + 'a'  # holds the letter and the digit grep highlights
    os.makedirs(T + '/keys-colour', exist_ok=True)
    with open(T + '/keys-colour/id_c', 'w') as f:
        f.write(armoured('OPENSSH PRIVATE KEY', body))
    with open(T + '/keys-colour/tokens', 'w') as f:
        f.write(token + '\n' + password + '\n')
    under_test.SOURCES = {'bare': [T + '/keys-colour/*']}
    known = under_test.harvest([])[0]
    under_test.SOURCES = {}
    assert set(known) == set(body) | {token, password}, sorted(known)
    key_file, tok_file = T + '/keys-colour/id_c', T + '/keys-colour/tokens'
    plain_key, plain_tok = open(key_file).read(), open(tok_file).read()
    shapes = {'grep -i a': grep_colour('a', key_file, '-i') + grep_colour('a', tok_file, '-i'),
              'grep 0': grep_colour('0', key_file) + grep_colour('0', tok_file),
              'grep [A-Z]': grep_colour('[A-Z]', key_file) + grep_colour('[A-Z]', tok_file),
              'ugrep a': ugrep_colour('a', plain_key + plain_tok), 'ugrep 7': ugrep_colour('7', plain_key + plain_tok),
              'bat split': bat_split(plain_key + plain_tok)}
    import shutil
    if shutil.which('batcat') or shutil.which('bat'):  # bat itself: it splits a value at its + and / operators
        for path in (key_file, tok_file):
            shapes['bat ' + path[-6:]] = subprocess.run(
                [shutil.which('batcat') or shutil.which('bat'), '--color=always', '--paging=never', '-l', 'py', path],
                capture_output=True, text=True).stdout
    else:
        print('NOT CHECKED: no bat or batcat on PATH, so real bat output was not tested')
    for shape, t in shapes.items():
        assert '\x1b[' in t, shape  # the tool did colour it
        px_compile(known)
        for vname, v in PREFIXED_VARIANTS.items():
            out = px_redact(v(t))
            assert not shows(body[1:] + [token, password], out), (shape, vname)
    px_compile(kn)


def test_a_private_key_whose_begin_line_a_code_splits_is_hidden():
    # Not a key-folder key: only the private-key rules can see it, and they need its BEGIN line whole.
    body = [PKCS8_FIRST + both_cases(32)] + [both_cases(64) for _ in range(5)] + [r(28, B64) + '=']
    path = T + '/plain-key.pem'
    with open(path, 'w') as f:
        f.write('notes\n' + armoured('PRIVATE KEY', body) + 'after\n')
    shapes = {'grep --color -A 9 BEGIN': grep_colour('BEGIN', path, '-A', '9'),
              'grep --color -A 9 PRIVATE': grep_colour('PRIVATE', path, '-A', '9'),
              'word diff': open(path).read().replace('-----BEGIN PRIVATE', '-----BEGIN \x1b[32mPRIVATE\x1b[m'),  # --word-diff=color
              'delta': open(path).read().replace('BEGIN PRIVATE KEY', '\x1b[1;32mBEGIN\x1b[0m PRIVATE KEY')}
    for shape, t in shapes.items():
        assert '\x1b[' in t, shape
        px_compile()
        for vname, v in PREFIXED_VARIANTS.items():
            out = px_redact(v(t))
            assert not shows(body[:-1], out) and '[REDACTED:private-key]' in out, (shape, vname)
    px_compile(kn)


def test_a_strip_pass_hit_maps_back_to_the_text():
    value = 'Zq7' + r(10) + '9'
    px_compile({value: 'keys/m'})
    for codes in (('\x1b[1;31m', '\x1b[m'), ('\x1b[01;31m\x1b[K', '\x1b[m\x1b[K'), ('\\u001b[32m', '\\u001b[0m')):
        split = value[:5] + codes[0] + value[5] + codes[1] + value[6:]
        text_in = 'a ' + codes[0] + 'x' + codes[1] + ' ' + split + ' ' + codes[0] + 'b' + codes[1]
        out = px_redact(text_in)
        # the codes inside the value go with it; those outside stay where they were
        assert out == 'a ' + codes[0] + 'x' + codes[1] + ' [REDACTED:known:keys/m] ' + codes[0] + 'b' + codes[1], out
    px_compile(kn)


def test_a_value_beside_colour_codes_is_hidden_and_the_text_around_it_is_kept():
    # The rules read the text with each run of touching colour codes as one character, and a hit goes back to the text's
    # positions. The exact output is pinned, bare and as JSON text (`\u001b[`), after one code, two that touch (grep's
    # `ESC[m ESC[K`) and three. A value rule counts characters, and a run is one: a value of 6 stays whatever the run is
    # (7 characters with it, under the rule's 8; one character per code would have made 8 of a pair and hidden it), a
    # value of 7 goes. A hit that ends on a run ends at the run's end, so the words after it keep their space. A token a
    # code glues to a letter (`ab` + code + token) is found only on the collapsed text, so its end and start there are
    # pinned too.
    RD = '[REDACTED' + ':'
    g = random.Random(1113)  # of its own: the suite's shared one keeps its sequence for the tests after
    val = lambda n: ''.join(g.choice(alnum) for _ in range(n))
    v12, v7, v6 = 'Zq' + val(9) + '7', 'Qw3' + val(3) + 'y', 'Qw3' + val(2) + 'y'
    hf = 'hf_' + val(34)  # a Hugging Face token: its rule is the one a glued letter stops, so only the collapsed text finds it
    codes = {'one': '\x1b[m', 'pair': '\x1b[m\x1b[K', 'triple': '\x1b[0m\x1b[1m\x1b[K'}
    px_compile()
    for ctx, enc in (('bare', lambda t: t), ('json', lambda t: json.dumps(t)[1:-1])):
        for run, c in codes.items():
            cases = [('value of 12', f'k password={v12}{c} rest y', f'k password={RD}key-value] rest y'),
                     ('value of 7', f'k password={v7}{c} rest y', f'k password={RD}key-value] rest y'),
                     ('value of 6', f'k password={v6}{c} rest y', f'k password={v6}{c} rest y'),
                     ('value of 6, code first', f'x{c}password={v6} end', f'x{c}password={v6} end'),
                     ('token glued by a code', f'ab{c}{hf}{c} end', f'ab{c}{RD}huggingface-token]{c} end'),
                     ('token glued by a colour', f'ab\x1b[32m{hf}{c} end', f'ab\x1b[32m{RD}huggingface-token]{c} end')]
            for what, text_in, expected in cases:
                out = px_redact(enc(text_in))
                assert out == enc(expected), (ctx, run, what, out.replace(v12, '<v12>').replace(hf, '<hf>'))
    px_compile(kn)


def test_map_collapsed_hits_maps_each_hit_through_the_runs_it_touches():
    # That mapping against an oracle that builds each collapsed character's original span one run at a time: a hit's
    # start is the start of the first character's span and its end the end of the last one's, for every hit on any
    # collapsed character, runs and lone codes in every spelling.
    g = random.Random(1311)  # of its own
    pieces = ['ab', 'Zq7', ' ', '\n', '=', '\x1b[m', '\x1b[m\x1b[K', '\x1b[01;31m\x1b[K', '\\u001b[32m', '^[[1m', '\x1b(B', '\x1b]8;;u\x07']
    for _ in range(400):
        text_in = ''.join(g.choice(pieces) for _ in range(g.randrange(1, 24)))
        spans, last = [], 0  # the original span of each character of the collapsed text
        for m in under_test.ANSI_RUN.finditer(text_in):
            spans += [(i, i + 1) for i in range(last, m.start())] + [m.span()]
            last = m.end()
        spans += [(i, i + 1) for i in range(last, len(text_in))]
        assert len(under_test.ANSI_RUN.sub(under_test.COLLAPSED, text_in)) == len(spans)
        ab = [sorted(g.sample(range(len(spans) + 1), 2)) for _ in range(12)]  # a < b, on the collapsed text
        got = under_test.map_collapsed_hits(text_in, [(a, b, 3, 'x', 'v') for a, b in ab])
        want = [(spans[a][0], spans[b - 1][1]) for a, b in ab]
        assert [h[:2] for h in got] == want, (text_in, ab)
        assert [h[2:] for h in got] == [(3, 'x', text_in[a:b]) for a, b in want]  # order, name and value text kept


def test_caret_charset_colon_and_8bit_codes_split_nothing():
    # `cat -v` prints ESC as ^[; `tput sgr0` prints ESC ( B; tmux and kitty write colon-form parameters; 8-bit CSI is
    # U+009B. A value or a token any of them splits is whole once the codes are removed.
    value = 'Zq7' + r(10) + '9'
    gh = 'ghp_' + r(36)
    px_compile({value: 'keys/m'})
    pairs = [('^[[1;31m', '^[[m'), ('\x1b(B', '\x1b[m'), ('\x1b)0', '\x1b(B'), ('\x1b[38:2::255:0:0m', '\x1b[0m'),
             ('\x1b[4:3m', '\x1b[24m'), ('\x9b1;31m', '\x9b0m'), ('\\u001b(B', '\\u001b[m'), ('\\\\u001b(B', '\\u001b[0m'),
             ('^[[01;31m^[[K', '^[[m^[[K'), ('^[[31m', '^[(B^[[m')]
    for a, b in pairs:
        split = value[:5] + a + value[5] + b + value[6:]
        assert px_redact('x ' + split + ' y') == 'x [REDACTED:known:keys/m] y', (a, b)
        assert px_redact('x ' + gh[:9] + a + gh[9] + b + gh[10:] + ' y') == 'x [REDACTED:github-token] y', (a, b)
    # a literal `^[[` in plain text with no secret near it changes nothing
    for plain in ('grep -o "[^[[:space:]]*" f', 'cat -v shows ^[[1;31m for a colour', 'a regex ^[[:alpha:]]+ here',
                  'use ^[[ as the escape', 'the 8-bit \x9b is a C1 control'):
        assert px_redact(plain) == plain, plain
    px_compile(kn)


test_caret_charset_colon_and_8bit_codes_split_nothing()


def test_osc_sequences_and_spelled_out_escapes_split_nothing():
    # OSC 8 hyperlinks (and window titles) and an ESC spelled out in text (`\e[`, `\033[`, `\x1b[`, as a script echoes
    # them or a log quotes them) split a stored value or a token: 13 to 14 characters showed before.
    value = 'Zq7' + r(10) + '9'
    gh = 'ghp_' + r(36)
    px_compile({value: 'keys/m'})
    E = '\x1b'
    pairs = [(E + ']8;;http://example.com/a' + E + '\\', E + ']8;;' + E + '\\'), (E + ']8;;http://example.com/a\x07', E + ']8;;\x07'),
             (E + ']0;a window title\x07', ''), ('^[]8;;http://example.com/a^[\\', '^[]8;;^[\\'),
             ('^[]8;;http://example.com/a^G', '^[]8;;^G'),
             ('\\u001b]8;;http://example.com/a\\u001b\\\\', '\\u001b]8;;\\u001b\\\\'),
             ('\\\\u001b]8;;http://example.com/a\\\\u001b\\\\\\\\', '\\\\u001b]8;;\\\\u001b\\\\\\\\'),
             ('\\u001b]8;;http://example.com/a\\u0007', '\\u001b]8;;\\u0007'),
             ('\\e[1;31m', '\\e[0m'), ('\\033[1;31m', '\\033[0m'), ('\\x1b[1;31m', '\\x1b[0m'),
             ('\\\\x1B[1;31m', '\\\\x1B[0m'), ('\\e(B', '\\e[m'),
             # strace's write() of grep --color, bash's set -x / printf %q / declare -p, Rust's and Swift's debug strings
             ('\\33[01;31m\\33[K', '\\33[m\\33[K'), ('\\E[01;31m\\E[K', '\\E[m\\E[K'), ('\\u{1b}[1;31m', '\\u{1b}[0m'),
             ('\\u{1B}[1;31m', '\\u{1B}[0m')]
    for a, b in pairs:
        assert px_redact('x ' + value[:5] + a + value[5:9] + b + value[9:] + ' y') == 'x [REDACTED:known:keys/m] y', (a, b)
        assert px_redact('x ' + gh[:9] + a + gh[9:14] + b + gh[14:] + ' y') == 'x [REDACTED:github-token] y', (a, b)
    # text that is no code stays: an OSC with no end, a `^[]` or `\\e` that opens nothing, a path, a regex
    for plain in ('a ' + E + ']0;a title and no end', 'x ^[]foo and ^[]bar', 'tab \\end of line \\escape', 'C:\\etc\\hosts',
                  'a regex ^[a-z]+ and \\e', 'echo "\\e" then nothing'):
        assert px_redact(plain) == plain, plain
    # no length cap: every opener holds a character the OSC body refuses (ESC, BEL, `\\`, `^`, a newline), so a scan ends at the
    # next opener and the whole run is linear. A long OSC (a 5,000-character title or URL) is a code like a short one.
    long = E + ']8;;http://example.com/' + 'u' * 5000
    assert px_redact('x ' + value[:5] + long + E + '\\' + value[5:9] + E + ']8;;' + E + '\\' + value[9:] + ' y') == 'x [REDACTED:known:keys/m] y'
    # linear: 300,000 `^[]` with no end (each stops at the next `^`); an unended OSC behind a run of 1,000 backslashes
    # (each backslash of the run started a scan of the 1 MB body: 46 s of CPU before the opener started once per run)
    t0 = time.process_time()
    px_redact('^[]' * 300000)
    px_redact('\\' * 1000 + 'e]8;;' + 'a' * 1000000)
    # and a long run of backslashes with a colour code after it (each backslash started an opener that took the rest of
    # the run: 80,000 took 14 s of CPU so)
    px_redact('\\' * 100000 + 'z\\u001b[0m')
    # 1.6 s of CPU for the three; read so, the OSC case alone took 39 s and the run 18 s: 10 s is 6x the one and a
    # quarter of the other
    assert time.process_time() - t0 < 10, 'an unended OSC is not linear'
    px_compile(kn)


test_osc_sequences_and_spelled_out_escapes_split_nothing()


def test_every_spelling_of_an_osc_start_and_end_splits_nothing():
    # One table of spellings (ESC_FORMS, BEL_FORMS) serves ANSI's starts, its OSC ends and has_ansi: a form that opens
    # an OSC also ends it, with an ST or a BEL in any of its forms. Each start x each end, a value and a token split.
    ESC_SPELLINGS = {  # form -> (the ESC as written, the backslashes of an ST after it)
        'raw': ('\x1b', '\\'), 'caret': ('^[', '\\'), 'json': ('\\u001b', '\\\\'), 'json twice': ('\\\\u001b', '\\\\\\\\'),
        'json upper': ('\\u001B', '\\\\'), 'spelled \\e': ('\\e', '\\\\'), 'spelled \\033': ('\\033', '\\\\'),
        'spelled \\x1b': ('\\x1b', '\\\\'), 'spelled \\x1b, escaped': ('\\\\x1b', '\\\\\\\\'),
        'caret, JSON': ('^[', '\\\\'), 'caret, JSON twice': ('^[', '\\\\\\\\'),  # `cat -v` output in a transcript: `^[` stays
        'strace \\33': ('\\33', '\\\\'), 'strace \\33, in JSON': ('\\\\33', '\\\\\\\\'), 'bash \\E': ('\\E', '\\\\'),
        'Rust \\u{1b}': ('\\u{1b}', '\\\\'), 'Swift \\u{1B}': ('\\u{1B}', '\\\\')}
    BEL_SPELLINGS = {'raw': '\x07', 'caret': '^G', 'json': '\\u0007', 'json twice': '\\\\u0007', 'spelled \\x07': '\\x07',
                     'spelled \\a': '\\a', 'spelled \\007': '\\007', 'strace \\7': '\\7', 'Rust \\u{7}': '\\u{7}'}
    value = 'Zq7' + r(10) + '9'
    gh = 'ghp_' + r(36)
    px_compile({value: 'keys/m'})
    ends = {}
    for name, (esc, bs) in ESC_SPELLINGS.items():
        ends['ST ' + name] = esc + bs
    for name, bel in BEL_SPELLINGS.items():
        ends['BEL ' + name] = bel
    for oname, (opener, _) in ESC_SPELLINGS.items():
        for ename, end in ends.items():
            a, b = opener + ']8;;http://example.com/a' + end, opener + ']8;;' + end
            for what, secret, marker in ((value, value, 'x [REDACTED:known:keys/m] y'), (gh, gh, 'x [REDACTED:github-token] y')):
                text = 'x ' + secret[:5] + a + secret[5:9] + b + secret[9:] + ' y'
                assert px_redact(text) == marker, (oname, ename)
    # an ST followed at once by the next code ends one code and the next starts where it ends: a JSON ST is `\u001b\\`,
    # and the code that follows it starts with `\u001b`, so three backslashes stand between them (a greedy run once took all
    # three, and the next code was lost). A backslash-led code starts where its run starts, so the three are the next
    # code's and the ST ends after its `u001b`; raw and caret codes split where the text does.
    for oname, (opener, bs) in ESC_SPELLINGS.items():
        close, openr = opener + ']8;;' + opener + bs, opener + ']8;;http://example.com/a' + opener + bs
        text = close + openr
        spans = [m.span() for m in under_test.ANSI.finditer(text)]
        assert len(spans) == 2 and spans[0][0] == 0 and spans[0][1] == spans[1][0] and spans[1][1] == len(text), (oname, spans)
        assert opener[0] == '\\' or spans[0][1] == len(close), (oname, spans)
        assert px_redact('x ' + value[:5] + close + openr + value[5:] + ' y') == 'x [REDACTED:known:keys/m] y', oname
    # every trigger has_ansi relies on is in the table, and a lone spelled opener that opens nothing stays no code
    for oname, (opener, _) in ESC_SPELLINGS.items():
        assert under_test.has_ansi('a ' + opener + ']8;;u' + opener + '\\ b'), oname
    px_compile(kn)


test_every_spelling_of_an_osc_start_and_end_splits_nothing()


def test_a_value_in_jq_or_bat_colour_and_a_split_token_are_hidden():
    pw = 'Zq7' + r(10) + '4'
    gh = 'ghp_' + r(36)
    shapes = {'jq -C, a code before the quote': (f'{{\x1b[1;34m"password"\x1b[0m: \x1b[0;32m"{pw}"\x1b[0m}}', pw),
              'bat, a code between key and =': (f'\x1b[38;5;231mpassword\x1b[0m\x1b[38;5;203m=\x1b[0m'
                                                f'\x1b[38;5;186m{pw}\x1b[0m', pw),
              'a token a grep highlight splits': (f'see {gh[:10]}\x1b[01;31m\x1b[K{gh[10]}\x1b[m\x1b[K{gh[11:]} ok', gh)}
    px_compile()
    for shape, (t, secret) in shapes.items():
        for vname, v in PREFIXED_VARIANTS.items():
            out = px_redact(v(t))
            assert secret[4:12] not in out and secret[-8:] not in out, (shape, vname, out)
    px_compile(kn)


for test in (test_a_key_folder_value_split_by_colour_codes_shows_nothing,
             test_a_private_key_whose_begin_line_a_code_splits_is_hidden,
             test_a_strip_pass_hit_maps_back_to_the_text,
             test_a_value_beside_colour_codes_is_hidden_and_the_text_around_it_is_kept,
             test_map_collapsed_hits_maps_each_hit_through_the_runs_it_touches,
             test_a_value_in_jq_or_bat_colour_and_a_split_token_are_hidden):
    test()


def test_a_password_in_json_inside_json_is_hidden():
    # grep and cat over a transcript, jq -c, journalctl -o json and kubectl print JSON that holds JSON as raw text:
    # `\\\"password\\\": \\\"...\\\"`. The password patterns took one
    # backslash before a quote, so two or more levels of escaping showed the value.
    v = 'Zq7' + r(9) + 'k4'
    shapes = ['{"user": "u", "password": "%s"}', '{"passwd": "%s", "user": "u"}', "{'token': '%s'}",
              'sshpass -p "%s" ssh host', 'docker login -u u -p "%s" reg.example', 'curl -u "user:%s" https://h.example',
              'redis-cli -a "%s" ping', 'tool --password "%s" --x', 'mysql password "%s"',
              'tool --token "%s" --x']  # --token is the cli-flag rule's alone: password-word does not take it
    px_compile()
    for shape in shapes:
        t = shape % v
        for level in range(6):
            assert v not in px_redact(t), (shape, level)
            assert '[REDACTED:' in px_redact(t), (shape, level)
            t = json.dumps(t)[1:-1]
    # ordinary text with backslashes after a keyword is left alone, and a long run of backslashes costs linear time
    plain = 'the password: \\\\\\ is set; token: \\"short\\"'
    assert px_redact(plain) == plain
    t0 = time.process_time()
    # 1M backslashes in five runs after a keyword: 0.8 s of CPU measured; 5 s is 6x that, and a scan per position is
    # quadratic (hours)
    px_redact(('password: ' + '\\' * 200000 + ' ') * 5)
    assert time.process_time() - t0 < 5, 'a backslash run after a keyword is not linear'
    px_compile(kn)


test_a_password_in_json_inside_json_is_hidden()


def test_the_module_parses_on_python_3_11():
    # Python 3.12 lets an f-string nest one in the same quotes; 3.11 refuses the file, and the hook then passes
    # everything through. 3.11 is the floor (tomllib): 3.10 can't import the module at all, so it has no check here. An
    # absent interpreter is said so: an absent check is no pass.
    import shutil
    exe = shutil.which('python3.11')
    if exe is None:
        print('NOT CHECKED: no python3.11 on PATH, so the 3.11 parse test did not run')
        return
    p = subprocess.run([exe, '-I', '-c', 'import ast, sys; ast.parse(open(sys.argv[1]).read())', TOOL],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr[-300:]


test_the_module_parses_on_python_3_11()


# ================================================================ stored files: masks in place, never renamed
# The masker runs in this process on made-up files, with proxies for its os and fcntl modules and for builtins.open:
# every point of an interleaving is a call the masker makes anyway, so the shipped code has no test hooks. The
# writers are other processes (tests/writer.py, tests/writer.mjs), as real writers are.
import builtins, collections, copy, errno, fcntl, signal, types
signal.signal(signal.SIGIO, signal.SIG_IGN)  # as main() does: this process takes leases below
spec = importlib.util.spec_from_file_location('scrub_masker', TOOL)
wm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wm)
sys.modules['scrub_masker'] = wm  # so a pool started by wm.main() can name its functions
wm.SOURCES, wm.TARGETS, wm.STATE = {}, [T + '/no-targets'], T + '/no-state.json'  # nothing real is read or written
HERE = os.path.dirname(os.path.abspath(__file__))
WRITER, NODE_WRITER = os.path.join(HERE, 'writer.py'), os.path.join(HERE, 'writer.mjs')
SC = os.path.realpath(T) + '/scen'
os.makedirs(SC)
SECRET = 'ghp_' + r(36)
HEAD = '[' + 'REDACTED:'  # built by concatenation: the edit guard refuses a file holding a whole marker


def wm_compile(known=None):
    wm.KNOWN = dict(known or {})
    wm.RULES = wm.compile_rules(wm.KNOWN)
    wm.ESCAPED.clear()


wm_compile()


class Calls:
    """Proxies for the masker's os and fcntl, and for builtins.open, while a `with` block runs. They run the
    scenario's points where the masker's steps are (P1 the commit's O_RDWR open, after the scan; PR after the first
    read-back; P2 right after the lease attempt; PV before the first F_GETLEASE or pwrite; P3 before the time
    restore, the release, the fsync or the close), raise on any open() of a path while the lease is held,
    count what happened, and can make F_SETLEASE fail (setlease), F_GETLEASE lie (getlease) or the release fail
    after it is done (unlck)."""
    current = None  # the Calls whose `with` block runs: lease_breaking() looks at its lease

    def __init__(self, points=None, setlease=None, getlease=None, unlck=None, pwrite_fails=None, short=None, fails=None):
        self.points, self.fired, self.leased, self.fd = points or {}, set(), False, None
        self.log = collections.Counter()
        self.setlease, self.getlease, self.unlck = setlease, getlease, unlck
        self.pwrite_fails = pwrite_fails  # the pwrite (1 = the first) that fails with EIO, as a dying disk does
        self.short = short  # the pwrite (1 = the first) that writes only half and returns that count, as a full disk can
        self.fails = fails or {}  # {what: the call (1 = the first) that fails with EIO}, what as counted in log

    def point(self, name):
        if name not in self.fired:
            self.fired.add(name)
            if name in self.points:
                self.points[name]()

    def guard(self, what, path):
        self.log['opens'] += 1
        if self.leased:
            raise AssertionError(f'{what}() while holding the lease: {path!r}')

    def __enter__(self):
        calls, real_os, real_fcntl, real_open = self, os, fcntl, builtins.open

        class Os:
            def __getattr__(self, name):
                return getattr(real_os, name)

            def open(self, path, flags, *a, **k):
                calls.guard('os.open', path)
                if flags & 3 == real_os.O_RDWR:
                    calls.point('P1')
                    calls.fd = real_os.open(path, flags, *a, **k)
                    calls.log['commit open'] += 1
                    return calls.fd
                return real_os.open(path, flags, *a, **k)

            def pread(self, *a):
                what = 'pread under the lease' if calls.leased else 'pread'
                calls.log[what] += 1
                if calls.log[what] == calls.fails.get(what):
                    raise OSError(errno.EIO, os.strerror(errno.EIO))
                out = real_os.pread(*a)
                calls.point('PR')
                return out

            def pwrite(self, *a):
                calls.point('PV')
                calls.log['pwrite'] += 1
                if calls.log['pwrite'] == calls.pwrite_fails:
                    raise OSError(errno.EIO, os.strerror(errno.EIO))
                if calls.log['pwrite'] == calls.short:
                    fd, data, at = a
                    return real_os.pwrite(fd, data[:len(data) // 2], at)
                return real_os.pwrite(*a)

            def utime(self, *a, **k):
                calls.point('P3')
                calls.log['utime'] += 1
                if calls.log['utime'] == calls.fails.get('utime'):
                    raise OSError(errno.EIO, os.strerror(errno.EIO))
                return real_os.utime(*a, **k)

            def fsync(self, fd):
                calls.point('P3')
                return real_os.fsync(fd)

            def close(self, fd):
                if fd == calls.fd:
                    calls.point('P3')
                return real_os.close(fd)

        class Fcntl:
            def __getattr__(self, name):
                return getattr(real_fcntl, name)

            def fcntl(self, fd, cmd, arg=0):
                if cmd == real_fcntl.F_SETLEASE and arg == real_fcntl.F_WRLCK:
                    calls.log['setlease'] += 1
                    try:
                        if calls.setlease:
                            calls.setlease()
                        out = real_fcntl.fcntl(fd, cmd, arg)
                        calls.leased = True
                        calls.log['leased'] += 1
                        return out
                    finally:
                        calls.point('P2')
                if cmd == real_fcntl.F_GETLEASE:
                    calls.point('PV')
                    out = real_fcntl.fcntl(fd, cmd, arg)
                    return calls.getlease(out) if calls.getlease else out
                if cmd == real_fcntl.F_SETLEASE and arg == real_fcntl.F_UNLCK:
                    calls.point('P3')
                    try:
                        out = real_fcntl.fcntl(fd, cmd, arg)
                        if calls.unlck:
                            calls.unlck()
                        return out
                    finally:
                        calls.leased = False
                return real_fcntl.fcntl(fd, cmd, arg)

        def guarded_open(file, *a, **k):
            calls.guard('open', file)
            return real_open(file, *a, **k)
        self.saved = wm.os, wm.fcntl, builtins.open
        wm.os, wm.fcntl, builtins.open = Os(), Fcntl(), guarded_open
        Calls.current = self
        return self

    def __exit__(self, *exc):
        wm.os, wm.fcntl, builtins.open = self.saved
        Calls.current = None


def wline(n):
    return (json.dumps({'n': n, 'text': f'line {n}'}) + '\n').encode()


def lease_breaking():
    """Whether the masker running under Calls holds a lease that an opener is breaking (an open held back by it)."""
    c = Calls.current
    return bool(c and c.leased and fcntl.fcntl(c.fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK)


class Writer:
    """writer.py in its own process. A command is waited for until the writer answers it, or until the kernel
    shows our lease being broken: then its open is held back by the lease (it is noted as blocked) and finishes when
    the lease is released. Not a timeout: on a busy host the writer can take over 0.3 s to reach its open() at all.
    '&cmd' is sent without waiting: after '&sleep MS' the writer acts on its own clock while the masker works."""

    def __init__(self, path, records):
        self.p = subprocess.Popen([sys.executable, '-I', WRITER, path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, bufsize=1)
        os.set_blocking(self.p.stdout.fileno(), False)
        self.sent = self.acked = 0
        self.blocked, self.records = [], records

    def drain(self, limit, held_back=lambda: False):
        t = time.monotonic()
        while self.acked < self.sent and time.monotonic() - t < limit and not held_back():
            if self.p.stdout.readline():
                self.acked += 1
            else:
                time.sleep(0.0005)  # a command is answered in ~0.1 ms: poll a few times per answer

    def __call__(self, cmd):
        wait = not cmd.startswith('&')
        cmd = cmd.lstrip('&')
        op, *arg = cmd.split()
        if op in ('append', 'write', 'rest', 'swap', 'writeat'):
            self.records.append(int(arg[0]))
        elif op == 'tombcut':
            self.records.remove(int(arg[0]))
        elif op == 'rewrite':
            self.records.insert(0, -3)
        self.p.stdin.write(cmd + '\n')
        self.p.stdin.flush()
        self.sent += 1
        if wait:
            # 60 s: a command nothing holds back is answered in ~0.1 ms, a second or so on a busy host
            self.drain(60, lease_breaking)
            if self.acked < self.sent:
                self.blocked.append(cmd)

    def finish(self):
        self.drain(60)  # a held-back command waits for our release, or the kernel's 45 s lease-break-time at worst
        self.p.stdin.close()
        assert self.p.wait() == 0, 'the writer failed'


def fresh(path, last_newline=True):
    with open(path, 'wb') as f:
        f.write((json.dumps({'n': -1, 'text': f'GITHUB_TOKEN={SECRET}'}) + '\n').encode())
        for i in range(3):
            f.write(wline(i))
        if not last_newline:
            f.write(json.dumps({'n': 3, 'text': f'tail {SECRET}'}).encode())
    return [-1, 0, 1, 2] + ([] if last_newline else [3])


def check_records(path, want):
    ns, bad = [], 0
    for raw in open(path, 'rb').read().splitlines():
        try:
            ns.append(json.loads(raw)['n'])
        except ValueError:
            bad += 1
            ns.append('broken')
    lost = [w for w in want if w not in ns]
    v = f'LOST {lost}' if lost else f'REORDERED {ns}' if [n for n in ns if n != 'broken'] != want else 'all there'
    return v + (f', {bad} BROKEN' if bad else '')


class Hung(Exception):
    pass


def alarm(*_):
    raise Hung()


signal.signal(signal.SIGALRM, alarm)
RUN_LIMIT = 10  # s: a commit takes ms here; one still running then waits on something (our own open, 45 s)


def scenario(acts, nl=True, setup=(), calls=None, until=None):
    """Run the masker once on a fresh file while a writer acts at the points. Returns (status, records check,
    secret left, commands held back, the Calls, the bytes when the masker returned)."""
    path = SC + '/t.jsonl'
    if os.path.exists(path):
        os.unlink(path)
    records = fresh(path, nl)
    w = Writer(path, records)
    for c in setup:
        w(c)
    st0 = os.stat(path)
    calls = calls or Calls()
    calls.points.update({name: (lambda cmds=cmds: [w(c) for c in cmds]) for name, cmds in acts.items() if name != 'P4'})
    signal.alarm(RUN_LIMIT)
    try:
        with calls:
            n, status = wm.mask_file(path, st0, wm.Stats(), True)
    except Hung:
        status = 'HUNG'
    finally:
        signal.alarm(0)
    at_return = open(path, 'rb').read()
    for c in acts.get('P4', []):
        w(c)
    w.finish()
    if nl:  # the file is still one an appender can add a whole line to
        w2 = Writer(path, records)
        w2('append 99')  # 99: a record number past every scenario's
        w2.finish()
    left = SECRET.encode() in open(path, 'rb').read()
    return status, check_records(path, records), left, w.blocked, calls, at_return


# The writer's next step comes 1 s later, on its own clock, so it still holds the file when the commit runs: a commit
# takes a few ms, but on a busy host 20 ms is not enough (2 of 20 suite runs: S3's writer had closed, and the file was
# masked). 1 s is still well inside RUN_LIMIT.
LATER = ['&sleep 1000']
# name: (actions by point, the file ends with a newline, setup before the run, status, secret left, held back)
SCENARIOS = {
    'S1 a line after the scan, the next one after the masks': (
        {'P1': ['append 3'], 'P3': ['append 4']}, True, [], 'changed', False, ['append 4']),
    'S2 opens before the commit, writes 1 s later': (
        {'P2': ['open'] + LATER + ['&write 3', '&close']}, True, [], 'busy', True, ['open']),
    'S2b opens after the scan, writes 1 s later': (
        {'P1': ['open'] + LATER + ['&write 3', '&close']}, True, [], 'busy', True, []),
    'S3 half a line at the scan, the rest 1 s later': (
        {'P1': ['open', 'half 3'] + LATER + ['&rest 3', '&close']}, True, [], 'busy', True, []),
    'S4 opens before the commit and keeps writing': (
        {'P2': ['open'] + LATER + ['&write 3'] + LATER + ['&write 4', '&close']}, True, [], 'busy', True, ['open']),
    'S5 rewrites the file whole (O_TRUNC) after the scan': ({'P1': ['rewrite']}, True, [], 'busy', True, []),
    'S5b rewrites the file whole while we hold the lease': ({'P2': ['rewrite']}, True, [], 'busy', True, ['rewrite']),
    'S6 renames a new copy over the file after the scan': ({'P1': ['swap 3']}, True, [], 'busy', True, []),
    'S7 a reader holds the file': ({'P4': ['drop']}, True, ['hold'], 'busy', True, []),
    'S8 the last line has no newline, nobody holds the file': ({}, False, [], 'changed', False, []),
    'S9 an appender holds the file from before the run': (
        {'P3': ['write 3'], 'P4': ['write 4', 'close']}, True, ['open'], 'busy', True, []),
    'S10 a writer at its own offset opens after the scan': (
        {'P1': ['openat'], 'P4': ['writeat 3', 'close']}, True, [], 'busy', True, []),
    'S5c Claude Code removes a line (r+, truncate, write back) after the scan': (
        {'P1': ['tombcut 0', 'tombput']}, True, [], 'changed', False, []),
    'S5c2 the same, its open while we hold the lease': (
        {'P2': ['tombcut 0', '&tombput']}, True, [], 'busy', True, ['tombcut 0']),
    'S5c4 the same, no lease because a reader holds the file': (
        {'P1': ['tombcut 0', 'tombput'], 'P4': ['drop']}, True, ['hold'], 'busy', True, []),
}


def test_writer_interleavings():
    # Every record the writer wrote is there once, in its order, no line broken; the status; the secret. The proxies
    # raise on any open() of a path while the lease is held, in every scenario.
    wm_compile()
    opens = 0
    for name, (acts, nl, setup, want, left, held_back) in SCENARIOS.items():
        status, records, got_left, blocked, calls, _ = scenario(acts, nl, setup)
        assert (status, records, got_left, blocked) == (want, 'all there', left, held_back), \
            (name, status, records, got_left, blocked)
        opens += calls.log['opens']
    assert opens >= len(SCENARIOS) * 2, opens  # the guard saw each scenario's two opens: the scan's and the commit's
    # S1's opener: its open waited while the masks went in (held back), and its line landed after them (records in
    # order, above). S5c3: a truncating rewriter would strike between a chunk's check and its write on a file a
    # long-lived appender holds. With no write without the lease the file is busy and nothing is written, so it never
    # runs.
    status, records, left, _, calls, at_return = scenario({'PV': ['tombcut -1', 'tombput'], 'P4': ['close']}, True,
                                                          ['open'])
    assert (status, records, left, calls.log['pwrite']) == ('busy', 'all there', True, 0), (status, records)


def sigio_control():
    # The control: a lease holder with SIGIO at its default dies when an opener breaks its lease.
    path = SC + '/sigio'
    with open(path, 'w') as f:
        f.write('x\n')
    code = ('import fcntl, os, signal, sys, time; signal.signal(signal.SIGIO, signal.SIG_DFL); '  # we ignore it
            'fd = os.open(sys.argv[1], os.O_RDWR); '
            'fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK); print(1, flush=True); time.sleep(5)')
    # SIGIO comes as the opener's open starts (ms): a holder alive after its 5 s sleep exits 0 instead
    holder = subprocess.Popen([sys.executable, '-I', '-c', code, path], stdout=subprocess.PIPE)
    holder.stdout.readline()
    os.close(os.open(path, os.O_WRONLY | os.O_APPEND))  # breaks the lease
    assert holder.wait(10) == -signal.SIGIO, holder.returncode  # 10: past the holder's own 5 s


def sigio_main():
    # With main()'s setting: a worker of the pool takes a lease and an opener breaks it; the worker lives.
    d = SC + '/sigio-main'
    os.makedirs(d)
    path = d + '/f.jsonl'
    with open(path, 'w') as f:
        f.write('{"x": 1}\n')
    code = '''
import fcntl, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import claude_scrub as mod
d, path = sys.argv[2], sys.argv[3]
mod.SOURCES, mod.TARGETS, mod.STATE = {}, [d + '/none'], d + '/none.json'  # nothing real is read or written
def held_lease(path, st0, st, apply, *where, **more):  # in a pool worker: hold a lease until an opener breaks it
    fd = os.open(path, os.O_RDWR)
    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
    open(d + '/leased', 'w').close()
    t = time.monotonic()
    while fcntl.fcntl(fd, fcntl.F_GETLEASE) == fcntl.F_WRLCK and time.monotonic() - t < 10:  # the opener comes
        time.sleep(0.01)                     # within ms of the marker file; 10 s bounds a broken test; 10 ms polls
    time.sleep(0.2)  # SIGIO went with the break F_GETLEASE shows; 0.2 s lets a default disposition kill us first
    fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_UNLCK)
    os.close(fd)
    open(d + '/lived', 'w').close()
    return 0, 'clean'
mod.mask_file = held_lease
sys.argv = [sys.argv[1], '--paths', path, '--workers', '1']
sys.exit(mod.main())
'''
    p = subprocess.Popen([sys.executable, '-I', '-c', code, TOOL, d, path], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    t = time.monotonic()
    # The run reaches its pool in well under a second (no source is read); 20 s and 30 s only bound a broken run.
    while not os.path.exists(d + '/leased') and time.monotonic() - t < 20:
        time.sleep(0.01)
    assert os.path.exists(d + '/leased'), p.communicate(timeout=5)
    os.close(os.open(path, os.O_WRONLY | os.O_APPEND))  # waits for the release; the worker gets SIGIO
    out, err = p.communicate(timeout=30)
    assert p.returncode == 0 and os.path.exists(d + '/lived'), (p.returncode, out, err)


def two_lines(path, tail_newline):
    with open(path, 'w') as f:
        f.write(json.dumps({'n': -1, 'text': f'GITHUB_TOKEN={SECRET}'}) + '\n')
        f.write(json.dumps({'n': 0, 'text': f'tail {SECRET}'}) + ('\n' if tail_newline else ''))


def test_lease_rules():
    wm_compile()
    sigio_control()
    sigio_main()
    # 4c: a stall past lease-break-time, as F_GETLEASE shows it: the kernel broke the lease (F_UNLCK). Nothing is
    # written after it, no time is restored, and releasing the broken lease (EAGAIN) is tolerated.
    path = SC + '/stall.jsonl'
    two_lines(path, True)
    before, st0 = open(path, 'rb').read(), os.stat(path)

    def broken():
        raise OSError(errno.EAGAIN, 'the kernel broke the lease')
    with Calls(getlease=lambda real: fcntl.F_UNLCK, unlck=broken) as calls:
        n, status = wm.mask_file(path, st0, wm.Stats(), True)
    assert (n, status) == (0, 'busy') and calls.log['pwrite'] == calls.log['utime'] == 0, (n, status, calls.log)
    assert open(path, 'rb').read() == before and calls.log['leased'] == 1
    # F_SETLEASE fails with EINVAL or EACCES (a filesystem or caller that can't lease): nothing is written, whoever
    # holds the file (without the lease a line cut out between our check and our write takes a mask).
    for code in (errno.EINVAL, errno.EACCES):
        for who, want, left in (('nobody', 'busy', 2), ('reader', 'busy', 2), ('writer at its own offset', 'busy', 2)):
            two_lines(path, False)
            w = Writer(path, [])
            if who == 'reader':
                w('hold')
            elif who != 'nobody':
                w('openat')

            def refuse(code=code):
                raise OSError(code, os.strerror(code))
            with Calls(setlease=refuse) as calls:
                n, status = wm.mask_file(path, os.stat(path), wm.Stats(), True)
            w.p.kill()
            w.p.wait()
            body = open(path).read()
            assert status == want and body.count(SECRET) == left, (errno.errorcode[code], who, status, body)
            assert calls.log['leased'] == calls.log['pwrite'] == 0
    # The gap between the read-back and the lease (every chunk is compared again under the lease). A line appended in
    # the gap is harmless and the masks go in; a hit line rewritten in the gap, or during the read-back itself, is
    # dropped and left as its writer wrote it, while the other hit line is masked.
    def append_in_gap():
        with open(path, 'ab') as f:
            f.write(wline(7))
    for gap, when in (('append', 'setlease'), ('rewrite', 'setlease'), ('rewrite', 'PR')):
        two_lines(path, True)
        first = open(path, 'rb').readline()
        late = b'{"n": -1, "text": "' + b'y' * (len(first) - 22) + b'"}\n'  # 22: the bytes around the text

        def rewrite():
            with open(path, 'r+b') as f:
                f.write(late)
        hook = append_in_gap if gap == 'append' else rewrite
        with Calls({'PR': hook} if when == 'PR' else {}, setlease=hook if when == 'setlease' else None) as calls:
            n, status = wm.mask_file(path, os.stat(path), wm.Stats(), True)
        body = open(path, 'rb').read()
        want = ('changed', 2) if gap == 'append' else ('busy', 1)
        assert (status, n) == want and calls.log['pread under the lease'] == 2, (gap, when, status, n, calls.log)
        assert SECRET.encode() not in body and (gap == 'append' or body.startswith(late)), (gap, when)
        assert [json.loads(x)['n'] for x in body.splitlines()] == [-1, 0] + ([7] if gap == 'append' else [])


def run_paths(paths, *args):  # two workers: these folders hold a file or a few
    p = subprocess.run([*CMD, '--paths', paths, '--secret-file', T + '/known.txt', '--workers', '2', *args],
                       capture_output=True, text=True)
    assert p.returncode in (0, 1) and not p.stderr, p.stdout + p.stderr
    return p.stdout


def statuses(out, path):
    """The status of path in a run's summary: changed, clean, or what 'not done' says."""
    for line in out.splitlines():
        if line.strip().endswith(': ' + path):
            return line.strip()[:-len(': ' + path)]
    return 'changed' if re.search(r'rewrote [1-9]', out) else 'clean'


TOKEN = re.compile(rb'ghp_[A-Za-z0-9]{36}')


def race_trial(kind):
    """One trial of the race: a writer appends every 5 ms to a 1 MB transcript while the tool runs four times, then
    once more after it stops. kind: 'thread' (os.open, os.write, os.close in this process), 'promises' (Node's
    fs.promises.appendFile), 'big' (the same with every tenth record ~600 KiB, written in 512 KiB pieces)."""
    R = SC + f'/race-{kind}'
    os.makedirs(R)
    big = R + '/big.jsonl'
    with open(big, 'w') as f:  # 1,000 lines of 1 KB: a transcript of 1 MB
        f.write(json.dumps({'n': -1, 'text': f'GITHUB_TOKEN=ghp_{r(36)}'}) + '\n')
        for _ in range(1000):
            f.write(json.dumps({'n': -2, 'pad': 'p' * 1000}) + '\n')
    stop = threading.Event()
    appended = []
    if kind == 'thread':
        def appender():
            rng, k = random.Random(11), 0
            while not stop.is_set():
                line = {'n': k, 'text': f'GITHUB_TOKEN=ghp_{r(36, rng=rng)}' if k % 10 == 0 else f'line {k}'}
                fd = os.open(big, os.O_WRONLY | os.O_APPEND)
                os.write(fd, (json.dumps(line) + '\n').encode())
                os.close(fd)
                appended.append(k)
                k += 1
                time.sleep(0.005)  # 5 ms, to press: a session appends every few seconds
        th = threading.Thread(target=appender)
        th.start()
    else:
        node = subprocess.Popen(['node', NODE_WRITER, big, kind, '5', R + '/stop', R + '/done'])  # 5 ms, as above
    # The writer also stops once the file passes 1 GB, and the checks below read it a line at a time. Node's `big` mode
    # appends ~12 MB/s: a trial normally ends near 300 MB (5,128 records) and passed at 1.4 GB on a loaded host, but
    # with 20 suites on a host loaded past its cores the four runs stretched until the file reached 7.5 to 12 GB. A run
    # that outlasts the cap meets a stopped writer, still a valid trial.
    finished = threading.Event()

    def cap():
        while not finished.wait(0.1):  # 0.1 s: ~1.2 MB of the big writer between looks
            if os.path.getsize(big) > 1_000_000_000:
                stop.set()
                open(R + '/stop', 'w').close()
                return
    capper = threading.Thread(target=cap)
    capper.start()
    try:  # the writer stops whatever happens: a failure must not leave it appending
        time.sleep(0.2)  # the writer is going: ~40 records in
        outs = []
        for _ in range(4):  # four runs while it writes: each met busy or changed in ~half of 240 runs (20 x 3 x 4)
            upto = 0  # every complete line now is in the scan
            with open(big, 'rb') as f:
                for line in f:
                    if not line.endswith(b'\n'):
                        break
                    upto += len(line)
            out = run_paths(R)
            status = statuses(out, big)
            assert status in ('changed', 'busy', 'busy: last line open', 'clean'), (kind, status, out)
            if status == 'changed':
                with open(big, 'rb') as f:
                    left, seen = False, 0
                    for line in f:
                        if seen + len(line) > upto:
                            break
                        seen += len(line)
                        left = left or TOKEN.search(line) is not None
                assert not left, (kind, 'a run said changed and left a token it scanned')
            outs.append(status)
    finally:
        finished.set()
        capper.join()
        if kind == 'thread':
            stop.set()
            th.join()
        else:
            open(R + '/stop', 'w').close()
            try:
                node.wait(30)  # it stops within one 5 ms step of STOP; 30 s bounds a hung node
            except subprocess.TimeoutExpired:
                node.kill()
                node.wait()
    if kind == 'thread':
        count = len(appended)
    else:
        assert node.returncode == 0, node.returncode
        count = int(open(R + '/done').read())
    with open(big, 'a') as f:  # one more token, so the last run has something to mask
        f.write(json.dumps({'n': count, 'text': f'GITHUB_TOKEN=ghp_{r(36)}'}) + '\n')
    out = run_paths(R)
    assert statuses(out, big) == 'changed', (kind, out)
    ns, left = [], False
    with open(big, 'rb') as f:
        for line in f:
            ns.append(json.loads(line)['n'])
            left = left or TOKEN.search(line) is not None
    assert ns.count(-2) == 1000 and ns[0] == -1 and [n for n in ns if n >= 0] == list(range(count + 1)), \
        (kind, 'records lost, doubled, reordered or broken')
    assert not left, (kind, 'a token is left')
    shutil.rmtree(R)
    return outs, count


def test_race_strict():
    # A busy run may mask some chunks and leave others; the writer's own records carry tokens too. Whether a run masks
    # the file while the writer goes is not asserted: at a 5 ms cadence a run is busy in up to ~40% of trials (158 of
    # 600), so any fixed count would flake.
    kinds = ['thread', 'promises', 'big']
    if not shutil.which('node'):
        kinds = ['thread']
        print('NOT CHECKED: no node on PATH, so the race with a Node writer was not run')
    for kind in kinds:
        outs, count = race_trial(kind)
        # five runs of 0.1 s or more at one record per 5 ms is hundreds of records (seen: 579-666); under 50 the
        # writer hardly ran and the race was not exercised
        assert count > 50, (kind, count, 'the writer hardly ran: the race was not exercised')
        print(f'   race with a {kind} writer: {count} records; the runs while it wrote: {", ".join(outs)}')


def test_last_line_rules():
    # Nobody holds the file: its last line without a newline is masked. The line grew since the scan (a writer added to
    # it and closed): the complete line is masked, the last one waits (`busy: last line open`, the path in retry), and
    # the next run masks it. A file somebody holds is `busy` whole (S7, S9).
    d = SC + '/last'
    os.makedirs(d)
    path, state = d + '/t.jsonl', d + '/state.json'
    two_lines(path, False)
    out = run_paths(d)
    assert statuses(out, path) == 'changed' and SECRET not in open(path).read(), out
    two_lines(path, False)

    def grow():
        with open(path, 'ab') as f:
            f.write(b' more')  # a later piece of the last line: still no newline
    with Calls({'P1': grow}):
        n, status = wm.mask_file(path, os.stat(path), wm.Stats(), True)
    body = open(path).read()
    assert (n, status) == (1, 'busy: last line open') and body.count(SECRET) == 1, (n, status)
    assert body.splitlines()[1] == json.dumps({'n': 0, 'text': f'tail {SECRET}'}) + ' more'
    with open(path, 'w') as f:  # the same through the CLI's state: the path waits in retry
        f.write(body.splitlines()[0] + '\n' + json.dumps({'n': 0, 'text': f'tail {SECRET}'}))
    w = Writer(path, [])
    w('hold')
    out = run_paths(d, '--state', state)
    assert statuses(out, path) == 'busy' and path in json.load(open(state))['retry'], out
    w('drop')
    w.finish()
    out = run_paths(d, '--state', state)
    assert statuses(out, path) == 'changed' and SECRET not in open(path).read(), out
    assert all(json.loads(x) for x in open(path).read().splitlines())


def test_held_now():
    # A writer at its own offset holds the file: `busy` (no lease), and so for one that opens it after the scan (S10).
    # The bytes are unchanged either way.
    path = SC + '/t.jsonl'
    fresh(path)
    before = open(path, 'rb').read()
    w = Writer(path, [])
    w('openat')
    assert wm.process((path, 'x', True))[2] == 'busy' and open(path, 'rb').read() == before
    w('close')
    w.finish()
    status, records, left, _, _, at_return = scenario(*SCENARIOS['S10 a writer at its own offset opens after the '
                                                                 'scan'][:3])
    assert status == 'busy' and left and at_return == before, status


def test_rewritten_since_scan():
    # A line rewritten in place after the scan (same inode, same size), and S5's whole rewrite: busy, nothing written,
    # the file whole.
    path = SC + '/inplace.jsonl'
    with open(path, 'w') as f:
        f.write(json.dumps({'a': 'GITHUB_TOKEN=ghp_' + r(36)}) + '\n' + json.dumps({'b': 'plain'}) + '\n')
    st0 = os.stat(path)

    def rewrite():
        with open(path, 'r+b') as f:
            first = f.readline()
            f.seek(0)
            f.write(b'{"a": "' + b'x' * (len(first) - 10) + b'"}\n')  # the same size
    with Calls({'P1': rewrite}) as calls:
        n, status = wm.mask_file(path, st0, wm.Stats(), True)
    rewritten = open(path, 'rb').read()
    assert (n, status) == (0, 'busy') and rewritten.startswith(b'{"a": "xxxx') and calls.log['setlease'] == 0
    assert all(json.loads(x) for x in rewritten.splitlines())
    status, records, left, _, _, _ = scenario(*SCENARIOS['S5 rewrites the file whole (O_TRUNC) after the scan'][:3])
    assert (status, records, left) == ('busy', 'all there', True)
    assert not [n for _, _, ns in os.walk(T) for n in ns if n.endswith('.scrub-tmp')]


def test_inode_times_links():
    # The inode, mode and owner are unchanged, mtime and atime are restored under the lease (with --paths they are not:
    # keep_times), a hard link keeps nlink 2 and both names show the masks, and no .scrub-tmp file appears.
    d = SC + '/links'
    os.makedirs(d)
    path = d + '/t.jsonl'
    fresh(path)
    os.chmod(path, 0o640)
    os.link(path, d + '/other-name')
    os.utime(path, ns=(1_500_000_000 * 10**9, 1_600_000_000 * 10**9))  # any two past times, apart, not now
    st0 = os.stat(path)
    with Calls() as calls:
        n, status = wm.mask_file(path, st0, wm.Stats(), True)
    st1 = os.stat(path)
    assert status == 'changed' and n == 1 and calls.log['utime'] == 1, (status, n)
    assert (st1.st_ino, st1.st_mode, st1.st_uid, st1.st_gid, st1.st_nlink) == (st0.st_ino, st0.st_mode, st0.st_uid,
                                                                                st0.st_gid, 2)
    assert (st1.st_atime_ns, st1.st_mtime_ns) == (1_500_000_000 * 10**9, 1_600_000_000 * 10**9)
    assert st1.st_ctime_ns > st0.st_ctime_ns  # ctime moves, so the next incremental run reads it again
    for name in (path, d + '/other-name'):
        body = open(name, 'rb').read()
        assert SECRET.encode() not in body and (HEAD + 'github-token-').encode() in body, name
    assert sorted(os.listdir(d)) == ['other-name', 't.jsonl']


def test_no_rematch():
    # keep() refuses our own marks (`*` runs, `-` runs, anything holding REDACTED) and a run of any other one character. A secret
    # file holding them beside a real value: the second run rewrites nothing.
    for v in ('********', '--------', '-' * 30, '=' * 10, '00000000', 'xx' + 'REDACTED' + 'yy', HEAD + 'known]'):
        assert wm.keep(v, False, whole=True) is None, v
    for v in ('00000001', '11111112', 'aaaaaaab'):
        assert wm.keep(v, False, whole=True) == v, v
    d = SC + '/rematch'
    os.makedirs(d)
    real = 'Zq7' + r(27)  # 30 bytes: its mask ([REDACTED:known, from 16) holds 14 dashes, past the 8 and 12 below
    with open(SC + '/marks.txt', 'w') as f:
        f.write('\n'.join(['********', '--------', '-' * 12, 'x' + 'REDACTED' + 'x', real]) + '\n')
    with open(d + '/t.jsonl', 'w') as f:
        f.write(json.dumps({'text': f'use {real} here'}) + '\n')
    out = run_paths(d, '--secret-file', SC + '/marks.txt')
    assert 'rewrote 1' in out and real not in open(d + '/t.jsonl').read(), out
    assert (HEAD + 'known-').encode() in open(d + '/t.jsonl', 'rb').read()
    out = run_paths(d, '--secret-file', SC + '/marks.txt')
    assert 'rewrote 0' in out, out


def hook_stats(path):
    """The counts and samples the hook's path gives a stored file, as a rewrite of the whole file counts them: each JSONL line
    (or a .json file whole) through redact_obj, anything else through redact."""
    st = wm.Stats()
    data = open(path, 'rb').read()
    chunks = data.splitlines(keepends=True) if path.endswith('.jsonl') else [data]
    for raw in chunks:
        text_ = raw.decode('utf-8', 'surrogateescape')
        try:
            box = [json.loads(text_)] if path.endswith(('.jsonl', '.json')) else None
        except ValueError:
            box = None
        if box is None:
            wm.redact(text_, st)
        else:
            wm.redact_obj(box, st)
    return st


def stats_of(st):
    return st.total, dict(st.rules), dict(st.known), sorted(st.samples)


def test_dry_run_same_output():
    # The dry run's counts and samples are the hook path's, file by file; it reads only: no commit open, no lease,
    # nothing written.
    wm_compile({bare_pw: 'fx/known.txt', quoted_pw: 'fx/known.txt', quote_only: 'fx/known.txt',
                backslash_only: 'fx/known.txt'})
    d = SC + '/dry'
    shutil.copytree(P, d, symlinks=True)
    for name, o in (('a.jsonl', lines), ('b.jsonl', [{'message': {'content': f'{x} and {gkey}'}} for x in missed.values()])):
        with open(f'{d}/{name}', 'w') as f:
            f.writelines(json.dumps(x) + '\n' for x in o)
    with open(d + '/rules.txt', 'w') as f:
        f.write(open(P + '/rules.txt').read() + ''.join(f'password: "{v}"\n' for v in caught.values()))
    with open(d + '/c.json', 'w') as f:  # a .json file whole, written by json.dump with no newline at its end
        json.dump({'prompt': f'use password={pw}', 'more': [f'key = "{orkey}"', bare_pw]}, f, indent=2)
    with open(d + '/d.txt', 'w') as f:
        f.write(f'token: {orkey}\nhttps://bob:{urlpw}@host\nsaid {quoted_pw} and {gkey}\n')
    files = [os.path.join(dp, n) for dp, _, ns in os.walk(d) for n in ns if not os.path.islink(os.path.join(dp, n))]
    before = {p: (open(p, 'rb').read(), os.stat(p).st_mtime_ns) for p in files}
    compared = 0
    for p in files:
        st = wm.Stats()
        with Calls() as calls:
            n, status = wm.mask_file(p, os.stat(p), st, False)
        assert calls.log['commit open'] == calls.log['setlease'] == calls.log['pwrite'] == 0, (p, calls.log)
        want = hook_stats(p)
        assert stats_of(st) == stats_of(want), (p, stats_of(st), stats_of(want))
        assert status == ('would-change' if want.total else 'clean'), (p, status)
        compared += bool(want.total)
    assert compared >= 5, compared  # a.jsonl, b.jsonl, rules.txt, c.json and d.txt hold secrets
    assert {p: (open(p, 'rb').read(), os.stat(p).st_mtime_ns) for p in files} == before
    out = subprocess.run([*CMD, '--paths', d, '--secret-file', T + '/known.txt', '--dry-run', '--workers', '2'],
                         capture_output=True, text=True, check=True).stdout
    assert 'would rewrite' in out and '== samples' in out and '(dry run: nothing written)' in out, out
    assert {p: (open(p, 'rb').read(), os.stat(p).st_mtime_ns) for p in files} == before
    shutil.rmtree(d)
    wm_compile()


def io_wchar():
    with open('/proc/self/io') as f:
        return int(dict(x.split(': ') for x in f.read().splitlines())['wchar'])


def test_mask_writes_little():
    # A 10 MB transcript with one secret: the commit hands write() exactly the masks (the sum of their lengths; the old
    # rewrite wrote the whole 10 MB), and the inode is unchanged.
    path = SC + '/ten.jsonl'
    with open(path, 'w') as f:
        f.write(json.dumps({'n': -1, 'text': f'GITHUB_TOKEN={SECRET}'}) + '\n')
        pad = json.dumps({'n': -2, 'pad': 'p' * 1000}) + '\n'
        f.write(pad * 10_000)  # 10 MB
    st0 = os.stat(path)
    edits, size, problem = wm.scan_edits(path, st0, wm.Stats())
    want = sum(len(m) for *_, ms in edits for _, m in ms)
    w0 = io_wchar()
    n, status = wm.commit(path, st0, edits, size)
    w1 = io_wchar()
    assert status == 'changed' and want == len(SECRET) and w1 - w0 == want, (status, want, w1 - w0)
    assert os.stat(path).st_ino == st0.st_ino and os.path.getsize(path) == size
    os.unlink(path)


# --- the mask format
MASK_KNOWN = {'Zq8xLm2pQr7t': 'keys/service-token', 'Ab3dEf6hIj9k': 'keys/sk-proj-abcdefgh',
              'Pp9oO8iI7uU6': 'deploy/my app.env', 'Kk1jJ2hH3gG4': 'a"b/c\\d'}
MASK_CONTEXTS = ['{M}', 'password={M}', 'password: "{M}"', '"token": "{M}"', 'https://u:{M}@host/x',
                 'sshpass -p {M} ssh h', 'curl -u user:{M} https://x', 'mysql -h db -u root -p{M} app',
                 'redis-cli -h c -a {M} ping', 'docker login -u bob -p {M} reg', 'Authorization: token {M}',
                 'Authorization: Bearer {M}', '--api-key {M}', '--password={M}', 'machine x login y password {M}',
                 "CREATE USER a WITH PASSWORD '{M}';", 'x {M}{M} y', 'GITHUB_TOKEN={M}', 'secret = {M}', 'pw={M}']


def test_mask_format():
    wm_compile(MASK_KNOWN)
    names = sorted({n for n, _ in wm.TOKEN_RULES} | {n for n, _, _ in wm.VALUE_RULES})
    labels = [(n,) for n in names] + [('known:' + lab, 'known') for lab in wm.KNOWN.values()]
    longest = max(len(lab[0]) for lab in labels)
    bracketed = 0
    for lab in labels:
        for n in range(1, len(HEAD) + longest + 1 + 10):  # past the longest label's own form
            k = wm.mask(n, lab).decode('ascii')
            assert len(k) == n and '"' not in k and '\\' not in k, (lab, n, k)
            if k.startswith('['):
                bracketed += 1
                assert n >= 12 and wm.MARKER.fullmatch(k), (lab, n, k)
                label = k[len(HEAD):-1].rstrip('-')
                assert label in lab + ('s',) and (label != lab[0] or n >= len(HEAD) + len(lab[0]) + 1), (lab, n, k)
            else:
                assert set(k) == {'*'} and n < 12, (lab, n, k)
            assert not k.startswith('[REDACTED') or k.startswith(HEAD), (lab, n, k)
            for c in MASK_CONTEXTS:
                t = c.replace('{M}', k)
                assert not wm.scan(t, wm.Stats()), (lab, n, t)
    assert bracketed > len(labels) * 30  # every label is bracketed from 12 bytes to the end: 36 of its 47 lengths
    # the forms by length: a stored value's own name from 11 + its label, its kind `known` from 16, `s` from 12
    assert wm.mask(11, ('github-token',)) == b'*' * 11 and wm.mask(12, ('github-token',)) == (HEAD + 's]').encode()
    assert wm.mask(16, ('known:keys/service-token', 'known')) == (HEAD + 'known]').encode()
    assert wm.mask(35, ('known:keys/service-token', 'known')) == (HEAD + 'known:keys/service-token]').encode()
    # a label whose '-' padding would look like a token (openai-key's sk-proj-...) drops to the next form there
    sk = ('known:keys/sk-proj-abcdefgh', 'known')
    # from 50 bytes (its own form, 38, plus 12 dashes: 'abcdefgh' and the dashes make openai-key's 20 characters)
    assert all(wm.mask(n, sk).startswith((HEAD + 'known-').encode()) for n in range(50, 70))
    # a PEM block of whose body lines some were masked alone (known values): the rest is masked from both its ends
    body = [both_cases(64) for _ in range(4)]
    masked_lines = [body[0], wm.mask(64, ('known:keys/id', 'known')).decode(), HEAD + 'known:keys/id]', body[3]]
    block = 'x\n-----BEGIN PRIVATE KEY-----\n' + '\n'.join(masked_lines) + '\n-----END PRIVATE KEY-----\ny'
    spans = [g[:2] for g in wm.scan(block, wm.Stats())]
    assert block[spans[0][0]:].startswith('-----BEGIN') and block[:spans[-1][1]].endswith('KEY-----'), spans
    for line in (body[0], body[3]):
        at = block.index(line)
        assert any(a <= at and at + 64 <= b for a, b in spans), spans
    wm_compile()


# --- random transcript-shaped JSON with secrets in hostile strings
HOSTILE = '"\\/\b\f\n\r\t\x01\x1f\x7f é€😀  ' + "'<>&%+=:;#[]{}`$"


class Docs:  # the generator: a mix of kinds and sizes
    """A generator of transcript-shaped documents: secrets (tokens, password assignments, URL credentials, private
    keys, stored values) in strings with hostile characters and lone surrogates; signatures, encrypted parts, image
    data, data URLs and blobs that hold token look-alikes and must never change; pi's JSON in thinkingSignature."""
    def __init__(self, seed, known):
        self.rnd, self.known = random.Random(seed), list(known)

    def r(self, n, chars=alnum):
        return ''.join(self.rnd.choice(chars) for _ in range(n))

    def secret(self):
        k, r_ = self.rnd.random(), self.r
        if k < 0.25:
            return 'ghp_' + r_(36)
        if k < 0.4:
            return 'sk-ant-api03-' + r_(80, alnum + '-_')
        if k < 0.55:
            return f'password={r_(3)}9{r_(9)}'
        if k < 0.65:
            return f'https://user:{r_(6)}7x@example.com/p'
        if k < 0.75:
            return '-----BEGIN OPENSSH PRIVATE KEY-----\n' + '\n'.join(r_(64, alnum + '+/') for _ in range(3)) + \
                   '\n-----END OPENSSH PRIVATE KEY-----'
        return self.rnd.choice(self.known)

    def text(self):
        parts = []
        for _ in range(self.rnd.randint(1, 5)):
            parts.append(self.r(self.rnd.randint(0, 12), alnum + ' ' + HOSTILE) if self.rnd.random() < 0.6
                         else self.secret())
            if self.rnd.random() < 0.3:
                parts.append(chr(self.rnd.choice([0xd800, 0xdbff, 0xdc00, 0xdfff])))  # a lone surrogate
        return self.rnd.choice(['', ' ', '\n', ': ']).join(parts)

    def value(self, depth):
        k, r_ = self.rnd.random(), self.r
        if depth > 3 or k < 0.45:
            return self.text()
        if k < 0.55:
            return self.rnd.choice([1, -0.5, 1e21, True, None, 12345678901234567890])
        if k < 0.62:  # a signature: never touched
            return {'type': 'thinking', 'thinking': self.text(), 'signature': 'EqQB' + r_(80, alnum + '+/') + 'ghp_' + r_(36)}
        if k < 0.68:  # pi's thinkingSignature holding JSON with reasoning text, and an encrypted part
            inner = {'type': 'reasoning', 'summary': [{'text': self.text()}], 'encrypted_content': 'gAAA' + r_(60) + 'ghp_' + r_(36)}
            return {'thinkingSignature': self.esc(json.dumps(inner, ensure_ascii=self.rnd.random() < 0.5))}
        if k < 0.74:  # image data: never touched
            return {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png',
                                                'data': r_(300, alnum + '+/') + 'AIza' + r_(35)}}
        if k < 0.78:
            return 'data:image/png;base64,' + r_(200, alnum + '+/') + 'ghp_' + r_(36)
        if k < 0.785:  # a blob: over 100,000 characters of base64
            return r_(100_001, alnum + '+/') + 'ghp_' + r_(36)
        if k < 0.89:
            return [self.value(depth + 1) for _ in range(self.rnd.randint(0, 4))]
        return {self.rnd.choice(['text', 'content', 'input', 'message', r_(5), 'a"b\\c']): self.value(depth + 1)
                for _ in range(self.rnd.randint(0, 4))}

    def esc(self, s):  # a lone surrogate can't be written as UTF-8: every writer escapes it (JSON.stringify does)
        return wm.LONE_SURROGATE.sub(lambda m: f'\\u{ord(m.group()):04x}', s)

    def doc(self):
        return {'type': 'assistant', 'message': {'content': [self.value(0) for _ in range(self.rnd.randint(1, 4))]}}

    def serialize(self, doc):
        k = self.rnd.random()
        if k < 0.3:
            return wm.dump(doc).decode('utf-8', 'surrogateescape')  # JSON.stringify's form
        if k < 0.5:
            return json.dumps(doc, ensure_ascii=True)
        if k < 0.65:
            return self.esc(json.dumps(doc, ensure_ascii=False, indent=2))
        s = self.esc(json.dumps(doc, ensure_ascii=self.rnd.random() < 0.5))
        out, i = [], 0
        for tok in re.finditer(r'"(?:[^"\\]|\\.)*"', s, re.S):  # string bodies with other legal escapes
            out.append(s[i:tok.start()])
            body = tok.group()[1:-1]
            body = re.sub(r'(?<!\\)((?:\\\\)*)/', lambda m: m.group(1) + '\\/', body)
            body = re.sub(r'(\\u[0-9a-fA-F]{4}|\\.)|([A-Za-z])', lambda m: m.group(1) or (
                f'\\u{ord(m.group(2)):04X}' if self.rnd.random() < 0.1 else m.group(2)), body)
            out.append('"' + body + '"')
            i = tok.end()
        return ''.join(out) + s[i:]


def doc_known(seed):
    rnd_k, known = random.Random(seed), {}
    for i in range(40):  # 40 made-up stored values, 8-40 characters, half with hostile characters
        v = ''.join(rnd_k.choice(alnum + HOSTILE) for _ in range(rnd_k.randint(8, 30))) if i % 2 else \
            ''.join(rnd_k.choice(alnum) for _ in range(rnd_k.randint(10, 40)))
        if wm.keep(v, False, whole=True) == v:
            known[v] = f'fake/k{i}.toml'
    return known


def ref_redact_obj(o, st):
    """redact_obj as it was before the shared walker, frozen: the reference for the hook's output."""
    m = wm
    if isinstance(o, dict):
        skip_data = o.get('type') in ('base64', 'image', 'document', 'redacted_thinking') or any(
            x in o for x in ('mimeType', 'media_type', 'mime'))
        for k, v in o.items():
            if m.SKIP_KEY.search(k):
                if isinstance(v, str) and 'encrypt' not in k.lower() and v.lstrip()[:1] in ('{', '['):
                    try:
                        inner = json.loads(v)
                    except ValueError:
                        inner = None
                    if isinstance(inner, (dict, list)):
                        before = st.total
                        ref_redact_obj(inner, st)
                        if st.total != before:
                            o[k] = m.dump(inner).decode('utf-8')
                continue
            if k == 'data' and skip_data and (not isinstance(v, str) or wm.FILE_DATA.fullmatch(v)):
                continue
            if isinstance(v, str):
                if k in ('type', 'role'):
                    o[k] = m.marked(v, m.kind_scan(v, st), st)
                elif not m.looks_like_blob(v):
                    nv = m.marked(v, m.named_scan(o, k, v, st), st)
                    if nv != v:
                        o[k] = nv
            elif isinstance(v, (dict, list)):
                ref_redact_obj(v, st)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            if isinstance(v, str):
                if not m.looks_like_blob(v):
                    o[i] = m.redact(v, st)
            elif isinstance(v, (dict, list)):
                ref_redact_obj(v, st)


def ref_changes(o, path=()):
    """{path: scan spans} of every string a plain recursion over the object would change, and {path: inner} for each JSON
    string inside a signature key it would recurse into (redact_obj's rules, written out independently of walk())."""
    out, nested = {}, {}
    if isinstance(o, dict):
        skip_data = o.get('type') in ('base64', 'image', 'document', 'redacted_thinking') or any(
            x in o for x in ('mimeType', 'media_type', 'mime'))
        for k, v in o.items():
            if wm.SKIP_KEY.search(k):
                if isinstance(v, str) and 'encrypt' not in k.lower() and v.lstrip()[:1] in ('{', '['):
                    nested[path + (k,)] = v
                continue
            if k == 'data' and skip_data and (not isinstance(v, str) or wm.FILE_DATA.fullmatch(v)):
                continue
            if k in ('type', 'role') and isinstance(v, str):
                spans = [(a, b) for a, b, _, _ in wm.kind_scan(v, wm.Stats())]
                if spans:
                    out[path + (k,)] = spans
                continue
            a, b = ref_changes(v, path + (k,))
            out.update(a)
            nested.update(b)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            a, b = ref_changes(v, path + (i,))
            out.update(a)
            nested.update(b)
    elif isinstance(o, str) and not wm.looks_like_blob(o):
        spans = [(a, b) for a, b, _, _ in wm.scan(o, wm.Stats())]
        if spans:
            out[path] = spans
    return out, nested


def all_strings(o, path=()):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from all_strings(v, path + (k,))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from all_strings(v, path + (i,))
    elif isinstance(o, str):
        yield path, o


def get_at(o, path):
    for p in path:
        o = o[p]
    return o


def same_shape(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return list(a) == list(b) and all(same_shape(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same_shape(x, y) for x, y in zip(a, b))
    return isinstance(a, str) or a == b or (a != a and b != b)


MASKED = re.compile(r'\[REDACTED:[a-z0-9:/._-]*\]|\*+')


def masked_at(orig, new, spans):
    """Whether new is orig with a mask exactly at each span and the text around them unchanged."""
    q = prev = 0
    for a, b in spans:
        seg = orig[prev:a]
        if new[q:q + len(seg)] != seg:
            return False
        m = MASKED.match(new, q + len(seg))  # its length is the secret's as written, escapes and all
        if not m:
            return False
        q, prev = m.end(), b
    return new[q:] == orig[prev:]


def check_masked(orig, new, why):
    """Every string that a plain recursion would change (ref_changes) is masked at the scan's spans; every other string is the same."""
    if not same_shape(orig, new):
        why.append('shape')
        return
    changed, nested = ref_changes(orig)
    for p, o in all_strings(orig):
        n = get_at(new, p)
        if p in changed:
            if not masked_at(o, n, changed[p]):
                why.append(f'not masked at the scan spans at {p}')
        elif p in nested and n != o:
            try:
                check_masked(json.loads(o), json.loads(n), why)
            except ValueError:
                why.append(f'nested JSON broken at {p}')
        elif n != o:
            why.append(f'untouched string changed at {p}')


def apply_masks(raw, ms):
    out = bytearray(raw)
    for o, k in ms:
        out[o:o + len(k)] = k
    return bytes(out)


def test_masks_keep_json():
    # Same length; JSON; same shape; the masks exactly at scan()'s spans with the text around them unchanged; every
    # other string unchanged (signature, encrypted part, image data, data URL, blob); a duplicate key's first value
    # masked by the same rules; a second pass finds nothing.
    docs = strings_masked = dups = 0
    for seed in (1, 2, 3):
        known = doc_known(seed)
        wm_compile(known)
        g = Docs(seed, known)
        for t in range(1000):  # 3 x 1,000 documents, ~8 s
            doc = g.doc()
            s = g.serialize(doc)
            dup = g.text() if g.rnd.random() < 0.1 else None  # one in ten: ~100 duplicates per seed
            if dup is not None:  # an earlier duplicate of a key: on disk, though a parser keeps the last
                s = '{"message": ' + g.esc(json.dumps(dup, ensure_ascii=False)) + ', ' + s.lstrip()[1:]
            raw = s.encode('utf-8', 'surrogateescape')
            ms, problem = wm.chunk_masks(raw, wm.Stats(), True)
            out = apply_masks(raw, ms)
            why = [] if problem is None and len(out) == len(raw) else [f'length or problem {problem}']
            try:
                new = json.loads(out.decode('utf-8', 'surrogateescape'))
            except ValueError as e:
                why.append(f'not JSON: {e}')
            else:
                check_masked(json.loads(s), new, why)
                if dup is not None:
                    first = json.loads(out.decode('utf-8', 'surrogateescape'), object_pairs_hook=lambda p: p)[0][1]
                    dup = json.loads(s, object_pairs_hook=lambda p: p)[0][1]  # as written (escapes can pair up)
                    spans = [(a, b) for a, b, _, _ in wm.scan(dup, wm.Stats())]
                    if not masked_at(dup, first, spans) if spans else first != dup:
                        why.append('the earlier duplicate is not masked by the same rules')
                    dups += bool(spans)
                if wm.chunk_masks(out, wm.Stats(), True)[0]:
                    why.append('a second pass found more')
                again = wm.Stats()
                ref_redact_obj([new], again)
                if again.total:
                    why.append('the hook path still finds a secret')
            assert not why, (seed, t, why[:3], s[:300])
            docs += bool(ms)
            strings_masked += len(ms)
    # the generator's yield on these seeds: a generator that stopped making secrets would pass every check above
    assert docs > 2000 and strings_masked > 4000 and dups > 50, (docs, strings_masked, dups)
    wm_compile()


def test_hook_identical():
    # The hook's redact_obj (a loop over the shared walker) gives that reference's output byte for byte, with the same
    # counts (total, rules, known values, samples), on documents parsed as the hook gets them and on
    # hook-shaped events.
    def stats(st):
        return st.total, dict(st.rules), dict(st.known), list(st.samples)
    key = 'ghp_' + r(36)
    events = [
        {'stdout': f'GITHUB_TOKEN={key}\nok', 'stderr': '', 'interrupted': False, 'isImage': False, 'noOutputExpected': False},
        {'type': 'image', 'file': {'base64': r(3000, alnum + '+/') + 'AIza' + r(35), 'type': 'image/png'}},
        f'key {key}',
        {'content': [{'type': 'text', 'text': f'x {key}'}, {'type': 'image', 'data': r(500) + key, 'mimeType': 'image/png'}],
         'details': {'stdout': key, 'thinkingSignature': json.dumps({'summary': [{'text': key}], 'encrypted_content': key})},
         'structuredContent': {'a': [key, {'signature': key}]}},
        {'output': f'export TOKEN={key}', 'metadata': {'exit': 0, 'cmd': f'curl -H "Authorization: Bearer {key}"'}, 'title': 't'},
        {'errors': [{'message': f'failed {key}', 'stack': f'at x ({key})', 'metadata': None, 'error': None}]},
        {'type': 'thinking', 'thinking': f'the key is {key}', 'signature': 'EqQB' + key},
        [{'type': 'redacted_thinking', 'data': key}, {'type': 'document', 'data': key, 'title': key}],
    ]
    compared = hits = 0
    for seed in (4, 5, 6):
        known = doc_known(seed)
        wm.KNOWN = known
        wm.RULES = wm.compile_rules(known)  # as the hook compiles
        g = Docs(seed, known)
        docs = events + [json.loads(g.serialize(g.doc())) for _ in range(1000)]  # 3 x 1,000, as above
        for d in docs:
            a, b = [copy.deepcopy(d)], [copy.deepcopy(d)]
            s1, s2 = wm.Stats(), wm.Stats()
            ref_redact_obj(a, s1)
            wm.redact_obj(b, s2)
            assert wm.dump(a[0]) == wm.dump(b[0]) and stats(s1) == stats(s2), (seed, json.dumps(d)[:300])
            compared += 1
            hits += s1.total
    assert compared == 3 * (1000 + len(events)) and hits > 5000, (compared, hits)
    wm_compile()


def test_a_value_under_a_secrets_name_in_an_object_is_what_the_pair_as_text_is():
    # In a parsed object a value stands apart from its name. The key-value rules' word on `name="value"` counts, whole or not
    # at all, in a run and in the hook alike, and in JSON inside JSON.
    wm_compile()
    g = random.Random(2)
    good, words = 'Zq' + r(9, rng=g) + '7', 'correcthorsebattery'
    for key, value, hit in (('password', good, True), ('DB_PASSWORD', good, True), ('apiKey', good, True), ('tokens', good, True),
                            ('client-secret', good, True), ('x' * 70_000 + 'token', good, True),
                            ('password', words, False), ('password', 'Zq7abc', False), ('password', '$' + good, False),
                            ('password', good + ' ' + good, False), ('token_type', good, False),
                            ('compass', good, False), ('name', good, False), ('input_tokens', '123456789', False)):
        doc = {'a': [{key: value, 'n': 1}]}
        for raw in (json.dumps(doc), json.dumps({'thinkingSignature': json.dumps(doc)})):
            st = wm.Stats()
            ms, problem = wm.chunk_masks(raw.encode() + b'\n', st, True)
            new = apply_masks(raw.encode() + b'\n', ms).decode()
            assert problem is None and (value not in new) is hit and st.total == hit, (key[-20:], value, st.rules)
            assert not hit or json.loads(new) and st.rules['key-value'] == 1 and HEAD in new, new[-200:]
        box, st = [copy.deepcopy(doc)], wm.Stats()
        wm.redact_obj(box, st)
        assert box[0]['a'][0][key] == ('[REDACTED:' + 'key-value]' if hit else value) and st.total == hit, (key[-20:], value)


def test_a_value_under_a_secrets_name_that_hits_in_part_is_hidden_whole_and_counted_once():
    # An AWS key id before its secret, a stored word before a password: the part was hidden and the rest showed. The pair
    # takes the place of the hits inside the value, and still names the stored key that they held
    g = random.Random(4)
    wm_compile({'postgres': 'keys/db'})
    aws = 'AK' + 'IA' + r(16, string.ascii_uppercase, rng=g) + ':' + r(30, rng=g) + '7aZ'
    pw = 'postgres-' + 'Zq' + r(12, rng=g) + '7'
    for key, value, known in (('aws_credential', aws, {}), ('password', pw, {'postgres': 1})):
        doc = {key: value}
        raw = json.dumps(doc).encode() + b'\n'
        st = wm.Stats()
        ms, problem = wm.chunk_masks(raw, st, True)
        new = apply_masks(raw, ms).decode()
        assert problem is None and st.total == 1 and dict(st.rules) == {'key-value': 1} and dict(st.known) == known, st.rules
        assert value[-8:] not in new and value[:8] not in new and HEAD in new, new
        box, st = [copy.deepcopy(doc)], wm.Stats()
        wm.redact_obj(box, st)
        assert box[0][key] == '[REDACTED:' + 'key-value]' and st.total == 1, box
    wm_compile()


test_a_value_under_a_secrets_name_that_hits_in_part_is_hidden_whole_and_counted_once()


def test_a_stored_key_cut_under_a_secrets_name_keeps_its_source():
    # The pair's hit took the place of the cut one and no source was named, so nobody was told to change the key
    g = random.Random(5)
    cut = 'Zq' + r(60, rng=g) + '7a'
    wm_compile({cut: 'keys/cut'})
    raw = json.dumps({'api_key': cut[:40] + '...'}).encode() + b'\n'
    st = wm.Stats()
    ms, problem = wm.chunk_masks(raw, st, True)
    new = apply_masks(raw, ms).decode()
    assert problem is None and cut[:16] not in new and dict(st.known) == {cut: 1} and dict(st.rules) == {'key-value': 1}, (new, st.rules)
    wm_compile()


test_a_stored_key_cut_under_a_secrets_name_keeps_its_source()


def test_a_stored_key_that_starts_or_ends_with_a_records_word_leaves_the_record_as_it_is():
    # A cut of a stored key counts from 8 characters on, so a key `assistant-<random>` hits each `"role": "assistant"`, and
    # one `sessionId-<random>` each field of that name: masked there, no stored session could be read again
    g = random.Random(6)
    raw = json.dumps({'type': 'assistant', 'sessionId': 's', 'tool_use_id': 't', 'message': {'role': 'assistant', 'content': [{'type': 'tool_use'}]}}).encode() + b'\n'
    for v in ('assistant-prod-' + r(16, rng=g) + '7a', 'sessionId-' + r(16, rng=g) + '7a', r(16, rng=g) + '7a-tool_use'):
        wm_compile({v: 'keys/bot'})
        assert wm.key_shaped(v) and wm.chunk_masks(raw, wm.Stats(), True) == ([], None), v
    wm_compile()


test_a_stored_key_that_starts_or_ends_with_a_records_word_leaves_the_record_as_it_is()


def test_a_token_that_is_an_objects_key_is_masked_and_a_records_field_keeps_its_name():
    # {"ghp_...": "alice"}: check called a file of them clean, and a run left it. A stored word that is a field's name, or
    # stands in one, stays, as a session's records are read by their fields; a stored key is masked there too. What a record
    # says its kind is (`type`, `role`) is read the same way.
    g = random.Random(3)
    tok, stored = 'gh' + 'p_' + r(36, rng=g), 'Zq' + r(30, rng=g) + '7'
    wm_compile({'sessionId': 'keys/words', 'tool_use': 'keys/words', stored: 'keys/k'})
    doc = {'sessionId': 'a', 'tool_use_id': 'toolu_1', 'tokens': {tok: 'alice', f'for {tok}?': 'bob', stored: 'carol'}, 'n': 1,
           'type': 'tool_use', 'message': {'type': tok, 'role': stored}}
    box, st = [copy.deepcopy(doc)], wm.Stats()
    wm.redact_obj(box, st)
    assert st.total == 2 and box[0]['type'] == 'tool_use' and box[0]['message'] == {
        'type': '[REDACTED:' + 'github-token]', 'role': '[REDACTED:' 'known:keys/k]'}, box
    raw = json.dumps(doc).encode() + b'\n'
    st = wm.Stats()
    ms, problem = wm.chunk_masks(raw, st, True)
    new = apply_masks(raw, ms).decode()
    got = json.loads(new)
    assert problem is None and st.total == 5 and tok not in new and stored not in new and len(new) == len(raw), st.rules
    assert got['sessionId'] == 'a' and got['n'] == 1 and list(got['tokens'].values()) == ['alice', 'bob', 'carol'], new
    assert got['tool_use_id'] == 'toolu_1' and got['type'] == 'tool_use' and st.known == {stored: 2}, (new, st.known)
    wm_compile()


def test_a_misaligned_json_map_writes_nothing():
    # With a proxy making the string token map disagree with the parse (a bug walk() and STR_TOKEN can't make), nothing
    # is written in that line and the run reports `error json-map` (exit 1); no fallback reads the line as raw text.
    wm_compile()
    real = wm.STR_TOKEN

    class Short:  # every token one character short of its closing quote: the map disagrees with the parse
        def finditer(self, text):
            for m in real.finditer(text):
                yield types_ns(start=lambda m=m: m.start(), end=lambda m=m: m.end() - 1)
    d = SC + '/jsonmap'
    os.makedirs(d)
    ok_line = json.dumps({'a': f'GITHUB_TOKEN={SECRET}'}) + '\n'
    body = [both_cases(64) for _ in range(3)]
    # a token, then a key as a JSON list: a rule on the raw text spans the quotes between the list's strings, and
    # masking that would break the line
    across = json.dumps([f'note {SECRET}', '-----BEGIN PRIVATE KEY-----', *body, '-----END PRIVATE KEY-----']) + '\n'
    with open(d + '/t.jsonl', 'w') as f:
        f.write(ok_line + across)
    wm.STR_TOKEN = Short()
    try:
        path, st0 = d + '/t.jsonl', os.stat(d + '/t.jsonl')
        status = wm.process((path, 'x', True))[2]
    finally:
        wm.STR_TOKEN = real
    got = open(d + '/t.jsonl').read().splitlines()
    assert status == 'error json-map' and got[0] + '\n' == ok_line and got[1] + '\n' == across, status


def types_ns(**kw):
    return types.SimpleNamespace(**kw)


def test_colour_split_value_in_jsonl():
    # The colour strip pass composes with the masker. A JSON-escaped colour code splits a known value inside a JSONL
    # string: the value is masked whole (the codes inside it with it) and the line stays JSON.
    value = 'Zq7' + r(10) + '9'
    wm_compile({value: 'keys/m'})
    for codes in (('\\u001b[1;31m', '\\u001b[m'), ('\\u001b[01;31m\\u001b[K', '\\u001b[m\\u001b[K')):
        split = value[:5] + codes[0] + value[5] + codes[1] + value[6:]
        raw = ('{"type": "user", "content": "grep: ' + split + ' found"}\n').encode()
        ms, problem = wm.chunk_masks(raw, wm.Stats(), True)
        new = json.loads(apply_masks(raw, ms))['content']
        assert problem is None and len(ms) == 1 and new.startswith('grep: ' + HEAD) and new.endswith(' found'), new
        assert value[6:] not in new and '\x1b' not in new, new
    wm_compile()


def test_a_line_written_in_pieces_ends_the_scan():
    # Node writes a line over 512 KiB in 512 KiB pieces, the fd held between them. The scan meets the first piece at the
    # end of the file; the rest lands while it works. Read on, the rest would be a "complete" chunk that is no JSON
    # alone and gets the rules as text: an AIza look-alike in the image data masked. The scan stops at a chunk without
    # its newline: the commit finds the file grown and leaves the line for the next run (`busy: last line open`), the
    # image data untouched.
    wm_compile()
    rnd_s = random.Random(1)
    look = 'AIza' + r(35, alnum, rnd_s)
    data = r(300_000, B64, rnd_s) + look + r(300_000, B64, rnd_s)  # 600 KB: over 512 KiB, so Node writes two pieces
    tok = 'ghp_' + r(36, alnum, rnd_s)
    line = (json.dumps({'type': 'user', 'message': {'content': [
        {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': data}},
        {'type': 'text', 'text': 'GITHUB_TOKEN=' + tok}]}}) + '\n').encode()
    path = SC + '/pieces.jsonl'
    with open(path, 'wb') as f:
        f.write(b'{"type":"user","message":{"content":[]}}\n')
    w = os.open(path, os.O_WRONLY | os.O_APPEND)
    piece = 512 * 1024  # Node's piece size (strace of v26.13.0)
    os.write(w, line[:piece])  # past the look-alike, before the token
    real, sent = wm.chunk_masks, []

    def chunk_masks(raw, st, as_json):
        if not raw.endswith(b'\n') and not sent:  # the next piece lands while the scan works on the first
            os.write(w, line[piece:])
            os.close(w)
            sent.append(1)
        return real(raw, st, as_json)
    wm.chunk_masks = chunk_masks
    try:
        with Calls():
            n, status = wm.mask_file(path, os.stat(path), wm.Stats(), True)
    finally:
        wm.chunk_masks = real
    o = json.loads(open(path, 'rb').read().splitlines()[1])
    assert status == 'busy: last line open' and n == 0, (status, n)
    assert o['message']['content'][0]['source']['data'] == data, 'image data masked'
    with Calls():  # the next run: the line is whole now, and only its text is masked
        n, status = wm.mask_file(path, os.stat(path), wm.Stats(), True)
    o = json.loads(open(path, 'rb').read().splitlines()[1])
    assert status == 'changed' and o['message']['content'][0]['source']['data'] == data, status
    assert tok not in o['message']['content'][1]['text']


def test_another_name_for_a_secret_file_is_never_written():
    # A stored file that is a hard link (or a symlink) to a file the secrets are read from is that file: it is skipped
    # by its inode, not by its path, so the key is never masked away.
    d = SC + '/links-to-keys'
    os.makedirs(d)
    keyfile = SC + '/keyfile.txt'
    value = 'Zq7' + r(20)
    with open(keyfile, 'w') as f:
        f.write(value + '\n')
    os.link(keyfile, d + '/hard.txt')
    os.symlink(keyfile, d + '/soft.txt')
    with open(d + '/t.jsonl', 'w') as f:
        f.write(json.dumps({'text': f'use {value}'}) + '\n')
    out = run_paths(d, '--secret-file', keyfile)
    assert open(keyfile).read() == value + '\n', 'the key file was masked through its hard link'
    assert value not in open(d + '/t.jsonl').read() and 'rewrote 1' in out, out


def test_a_busy_run_counts_what_it_wrote():
    # A file that turns busy after some of its masks went in (here its first hit line was rewritten after the scan, so
    # only the second is masked) is counted with the masks it got: rewrote 1, 1 redaction, under "not done".
    import contextlib, io as io_
    d = SC + '/counts'
    os.makedirs(d)
    path = d + '/t.jsonl'
    two_lines(path, True)
    first = open(path, 'rb').readline()

    def rewrite():
        with open(path, 'r+b') as f:
            f.write(b'{"n": -1, "text": "' + b'z' * (len(first) - 22) + b'"}\n')  # 22: the bytes around the text
    argv, out = sys.argv, io_.StringIO()
    sys.argv = [TOOL, '--paths', d, '--workers', '1']
    try:
        with Calls({'P1': rewrite}), contextlib.redirect_stdout(out):  # the pool's worker inherits the proxies
            code = wm.main()
    finally:
        sys.argv = argv
    out = out.getvalue()
    assert code == 0 and 'rewrote 1, 1 redactions' in out and 'busy: ' + path in out, out
    assert open(path).read().count(SECRET) == 0 and open(path, 'rb').read().startswith(b'{"n": -1, "text": "zz')


def test_a_blob_is_base64_end_to_end():
    # A long string is kept unscanned as file data only when it is base64 (or a data URL) from end to end. A tool result
    # that starts with 2,500 characters of base64 and goes on as text (a secret in it) is redacted; a 120 KB base64
    # string (over BLOB_MIN) with a token-shaped run inside is data and stays as it is.
    wm_compile()
    b64 = r(2500, B64)  # long, so a look at the start alone would miss the token after it
    tok = 'ghp_' + r(36)
    text_ = b64 + '\n' + 'ordinary words here GITHUB_TOKEN=' + tok + ' end' + ' pad' * 30000  # 120 KB: over BLOB_MIN
    assert len(text_) > wm.BLOB_MIN
    box, st = [{'stdout': text_}], wm.Stats()
    wm.redact_obj(box, st)
    assert tok not in box[0]['stdout'] and st.total == 1, 'a secret after a base64 run reached the output'
    data = r(60_000, B64) + 'ghp_' + r(36) + r(60_000, B64) + '\n'  # 120 KB of base64, over BLOB_MIN
    box, st = [{'stdout': data}], wm.Stats()
    wm.redact_obj(box, st)
    assert box[0]['stdout'] == data and st.total == 0


def test_no_mask_where_the_lease_holds_back_too_little():
    # A file on FUSE (mergerfs included), NFS, SMB/CIFS or overlayfs is never masked: the lease can't hold back a writer
    # that reaches it another way. Its mount, the longest mount point holding it, comes from mountinfo (here a made-up
    # one: a mount point with a space is written `\040`). A dry run still reports it.
    real = wm.MOUNTINFO
    d = SC + '/mounts'
    kinds = ('fuse.mergerfs', 'fuse.sshfs', 'fuseblk', 'nfs', 'nfs4', 'cifs', 'smb3', 'overlay', 'xfs', 'ext4')
    lines = [f'{i + 30} 1 0:{i + 30} / {d}/{k.replace(".", "_")}{" x" if k == "nfs4" else ""} rw - {k} src rw'
             .replace(' x rw', '\\040x rw') for i, k in enumerate(kinds)]
    lines.insert(kinds.index('nfs'), f'29 1 0:29 / {d}/nfs rw - autofs systemd-1 rw')  # systemd's automount, under the real one
    with open(SC + '/mountinfo', 'w') as f:
        f.write('1 0 0:1 / / rw - xfs /dev/root rw\n' + '\n'.join(lines) + '\n')
    wm.MOUNTINFO = SC + '/mountinfo'
    wm.mounts.cache_clear()
    try:
        for k in kinds:
            sub = f'{d}/{k.replace(".", "_")}' + (' x' if k == 'nfs4' else '')
            os.makedirs(sub)
            path = sub + '/t.jsonl'
            two_lines(path, True)
            assert wm.process((path, 'other', False))[2] == 'would-change', k
            with Calls() as calls:
                _, _, status, _, n = wm.process((path, 'other', True))
            if k in ('xfs', 'ext4'):
                assert (status, n) == ('changed', 2), (k, status)
            else:
                assert (status, n) == (f'busy: no lease on {k}', 0) and calls.log['commit open'] == 0, (k, status)
                assert open(path).read().count(SECRET) == 2, k
    finally:
        wm.MOUNTINFO = real
        wm.mounts.cache_clear()


def test_wrapped_base64_is_a_blob():
    # Base64 wrapped at one width is file data too (the base64 CLI and MIME wrap at 76, PEM and openssl at 64), so a
    # token-shaped run inside it is no secret: AIza and 35 characters, the google-api-key shape, which chance puts in
    # ~5% of 2 MB images. Planted at the start of a line so that no wrap splits it: as text it is masked.
    import base64
    wm_compile()
    look = 'AIza' + r(35)
    data = base64.b64encode(rnd.randbytes(1_500_000)).decode()  # 2 MB of base64, an image's size
    at = 1216 * 50  # 1,216 = lcm(76, 64): a line start at both widths, so the run is whole in every case
    data = data[:at] + look + data[at + len(look):]
    def wrap(s, w, eol='\n'):
        return eol.join(s[i:i + w] for i in range(0, len(s), w)) + eol
    url = 'data:image/png;base64,' + base64.urlsafe_b64encode(rnd.randbytes(1000)).decode()  # 1,000: any size is a blob
    for name, v in (('unwrapped', data), ('76', wrap(data, 76)), ('64', wrap(data, 64)), ('76 CRLF', wrap(data, 76, '\r\n')),
                    ('base64url data URL', url)):
        assert wm.looks_like_blob(v), name
        box, st = [{'stdout': v}], wm.Stats()
        wm.redact_obj(box, st)
        assert box[0]['stdout'] == v and st.total == 0, name
    # Text: prose in lines of one width, a PEM block of 64-wide lines, base64 whose lines change width, and base64
    # wrapped under the floor (its data counted, not its newlines: 99,990 characters in 1,563 lines, 101,553 with them).
    words = ('ordinary words here and there ' * 7)[:200]  # 200-character lines, 600 of them: 120 KB
    prose = (words + '\n') * 600
    pem = '-----BEGIN ' + 'PRIVATE KEY-----\n' + wrap(data[:120_000], 64) + '-----END ' + 'PRIVATE KEY-----\n'
    uneven = wrap(data[:60_000], 76) + wrap(data[60_000:120_000], 64)
    short = wrap(data[:99_990], 64)
    for name, v in (('prose', prose), ('PEM', pem), ('uneven', uneven), ('under the floor', short)):
        assert len(v) > wm.BLOB_MIN and not wm.looks_like_blob(v), name


def test_the_pool_fills_the_machine():
    # By default the run starts one worker per core, seen at the pool's start.
    import concurrent.futures as cf
    seen = []

    class Stop(Exception):
        pass

    class Executor:
        def __init__(self, n, **k):
            seen.append(n)
            raise Stop()
    real, argv = cf.ProcessPoolExecutor, sys.argv
    cf.ProcessPoolExecutor, sys.argv = Executor, [TOOL, '--paths', SC + '/none']
    try:
        wm.main()
    except Stop:
        pass
    finally:
        cf.ProcessPoolExecutor, sys.argv = real, argv
    assert seen == [os.cpu_count()], seen


def test_a_json_file_read_mid_rewrite_waits():
    # A program rewrites an indented .json over 512 KiB in pieces (Node's writeFile: O_TRUNC, then 512 KiB pieces). The
    # scan meets the first piece, which may end at a newline: no JSON alone, so the rules run on it as text, image data
    # and all. A .json chunk is never complete: once the rest lands the file is bigger than the scan's read, and the
    # commit is plain `busy`, nothing written.
    wm_compile()
    rnd_j = random.Random(9)
    look = 'AIza' + r(35, alnum, rnd_j)
    img = r(200_000, B64, rnd_j) + look + r(200_000, B64, rnd_j)  # 400 KB: the first 512 KiB piece holds it
    doc = {'messages': [{'role': 'user', 'content': [{'type': 'image', 'source': {
        'type': 'base64', 'media_type': 'image/png', 'data': img}}]}]
        + [{'role': 'assistant', 'content': [{'type': 'text', 'text': f'line {i} ' + r(60, alnum, rnd_j)}]}
           for i in range(4000)]  # 4,000 messages of 60 characters, ~170 bytes each indented (680 KB): past the 512 KiB piece
        + [{'role': 'user', 'content': [{'type': 'text', 'text': 'GITHUB_TOKEN=ghp_' + r(36, alnum, rnd_j)}]}]}
    body = json.dumps(doc, indent=2).encode()
    piece = 512 * 1024  # Node's piece size (strace of v26.13.0)
    cut = body.rfind(b'\n', 0, piece) + 1  # a first piece that ends at a newline
    path = SC + '/rewrite.json'
    for k in (cut, cut + 7):  # the piece ends at a newline, or mid-line
        with open(path, 'wb') as f:
            f.write(b'{}\n')
        fd = os.open(path, os.O_WRONLY | os.O_TRUNC)
        os.write(fd, body[:k])
        st0 = os.stat(path)
        edits, size, problem = wm.scan_edits(path, st0, wm.Stats())
        os.write(fd, body[k:])
        os.close(fd)
        with Calls():
            n, status = wm.commit(path, st0, edits, size)
        assert (n, status) == (0, 'busy') and open(path, 'rb').read() == body, (k == cut, n, status)
    with Calls():  # the next run reads the whole document: only its text is masked
        n, status = wm.mask_file(path, os.stat(path), wm.Stats(), True)
    new = json.loads(open(path, 'rb').read())
    assert status == 'changed' and new['messages'][0]['content'][0]['source']['data'] == img, status
    assert 'ghp_' not in new['messages'][-1]['content'][0]['text']


def test_a_scrub_tmp_name_is_an_ordinary_file():
    # A `.scrub-tmp` file in a store is read and masked like any other file, and kept, however old: no run, dry or real,
    # removes it. A dry run changes nothing in it. The clock is moved on two hours for the runs, past the hour a sweep
    # of old temporaries would wait (a file's ctime can't be set back), so such a sweep would remove it.
    import contextlib, io as io_, types as types_
    d = SC + '/scrub-tmp-name'
    os.makedirs(d)
    tmp, secret = d + '/x.jsonl.1.scrub-tmp', 'gh' + 'p_' + r(36)
    with open(tmp, 'w') as f:
        f.write(json.dumps({'text': 'export GITHUB_TOKEN=' + secret}) + '\n')
    real_time, argv = wm.time, sys.argv
    wm.time = types_.SimpleNamespace(**{k: getattr(real_time, k) for k in dir(real_time) if not k.startswith('_')})
    wm.time.time = lambda: real_time.time() + 7200
    try:
        for args in (['--dry-run'], []):
            sys.argv = [TOOL, '--paths', d, '--workers', '1', *args]
            with contextlib.redirect_stdout(io_.StringIO()) as out:
                assert wm.main() == 0
            assert os.path.exists(tmp), (args, out.getvalue())
            assert (secret in text(tmp)) == (args == ['--dry-run']), (args, out.getvalue())  # the real run masks it
    finally:
        wm.time, sys.argv = real_time, argv
    assert HEAD in text(tmp), text(tmp)
    os.unlink(tmp)  # a fixture: test_rewritten_since_scan checks that no run leaves a `.scrub-tmp` file in the tree


def test_a_failed_write_counts_what_reached_the_disk():
    # An EIO on the second of two masks leaves the first on disk. The run says so: rewrote 1, 1 redaction, the file
    # under "not done" as `error EIO`, exit 1.
    import contextlib, io as io_
    d = SC + '/eio'
    os.makedirs(d)
    path = d + '/t.jsonl'
    two_lines(path, True)
    argv, out = sys.argv, io_.StringIO()
    sys.argv = [TOOL, '--paths', d, '--workers', '1']
    try:
        with Calls(pwrite_fails=2), contextlib.redirect_stdout(out):  # the pool's worker inherits the proxies
            code = wm.main()
    finally:
        sys.argv = argv
    out = out.getvalue()
    assert code == 1 and 'rewrote 1, 1 redactions' in out and 'error EIO: ' + path in out, out
    assert open(path).read().count(SECRET) == 1 and SECRET not in open(path).readline()


def test_an_error_under_the_lease_counts_what_is_on_disk():
    # An EIO from any call under the lease, not only a pwrite, ends the commit as `error EIO` with the lease released,
    # and the count is the masks on disk. Each line of two_lines holds one secret, so one mask a line: the second line's
    # compare read (2) failing leaves 1 mask; the time restore (1, the only one) failing, 2.
    for what, nth, want in (('pread under the lease', 2, 1), ('utime', 1, 2)):
        path = SC + f'/eio-{what.split()[0]}.jsonl'
        two_lines(path, True)
        with Calls(fails={what: nth}) as calls:
            _, _, status, _, n = wm.process((path, 'transcripts', True))  # a store: the times go back there (utime)
        assert (status, n) == ('error EIO', want) and not calls.leased, (what, status, n)
        assert open(path).read().count(SECRET) == 2 - want, what


def test_a_short_write_puts_the_bytes_back():
    # The kernel writes half of the first mask and returns that count (a full disk, a reflinked extent). The half goes
    # back as it was, nothing counts, the file is `error ENOSPC` and retried, exit 1: the next run masks the whole
    # secret. Half a mask would leave the secret's tail on disk past every rule, reported as masked.
    import contextlib, io as io_
    d = SC + '/short'
    os.makedirs(d)
    path = d + '/t.jsonl'
    two_lines(path, True)
    before = open(path, 'rb').read()
    argv, out = sys.argv, io_.StringIO()
    sys.argv = [TOOL, '--paths', d, '--workers', '1']
    try:
        with Calls(short=1), contextlib.redirect_stdout(out):  # 1: the first mask's pwrite
            code = wm.main()
    finally:
        sys.argv = argv
    out = out.getvalue()
    assert code == 1 and 'error ENOSPC: ' + path in out and 'rewrote 0, 0 redactions' in out, out
    assert open(path, 'rb').read() == before


def test_a_secret_glued_onto_file_data_is_found():
    # A blob (base64 from end to end, over BLOB_MIN) or a data URL still gets the known values and the tokens whose
    # fixed header is 8 or more characters: a stored value or such a token glued straight onto the data is masked, by
    # the hook and by the masker. Image data with an AIza look-alike (a 4-character header, ~5% of 2 MB images by
    # chance) is untouched, as a blob and inside an image block.
    known_v = 'Zq7' + r(29)  # 32 characters, a usual stored key's length; base64-class, so the blob stays a blob with it glued on
    tok = 'sk-ant-api03-' + r(95)  # a real api03 key's body is 95 characters; its header is 13 (PUBLIC_HEADERS)
    wm_compile({known_v: 'keys/glued'})
    data = r(120_000, B64)  # over BLOB_MIN
    url = 'data:image/png;base64,' + r(1_000, B64)  # 1,000: a data URL is a blob at any size, no floor
    for name, value in (('blob + stored value', data + known_v), ('blob + token', data + tok),
                        ('data URL + stored value', url + known_v), ('data URL + token', url + tok)):
        secret = known_v if 'stored' in name else tok
        box, st = [{'stdout': value}], wm.Stats()
        wm.redact_obj(box, st)
        assert secret not in box[0]['stdout'] and box[0]['stdout'].startswith(value[:-len(secret)]), name
        raw = (json.dumps({'type': 'user', 'content': value}) + '\n').encode()
        ms, problem = wm.chunk_masks(raw, wm.Stats(), True)
        got = json.loads(apply_masks(raw, ms))['content']
        assert problem is None and secret not in got and got.startswith(value[:-len(secret)]), name
    look = r(60_000, B64) + 'AIza' + r(35) + r(60_000, B64)  # 120,039 characters: over BLOB_MIN with the run
    for o in ({'stdout': look}, {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': look}}):
        box, st = [copy.deepcopy(o)], wm.Stats()
        wm.redact_obj(box, st)
        raw = (json.dumps(o) + '\n').encode()
        assert box[0] == o and st.total == 0 and wm.chunk_masks(raw, wm.Stats(), True)[0] == [], o.keys()
    wm_compile()


def test_a_stored_keys_base64_is_masked_by_value():
    # With no decoder: what is looked for are the characters that the key's own bytes decide, at each of the three places where
    # base64 can put them. What still shows of it is one character at either end, which holds 2 or 4 bits of the key and the
    # rest of what stands beside it: told by the same text with every letter and digit of the key another one.
    import base64
    g = random.Random(1225)
    key, short = 'Kq' + r(20, rng=g) + '7', 'Kx' + r(12, rng=g) + '8'  # 23 characters, and 15: one under CORE_FLOOR
    signs = 'Zq' + r(20, rng=g) + '?>~7?>~?>~'  # its base64 holds `/` and `+`, which some writers escape
    assert [len(short), len(short) + 1] == [wm.CORE_FLOOR - 1, wm.CORE_FLOOR]
    other = lambda k: ''.join(alnum[(alnum.index(x) + 1) % len(alnum)] if x in alnum else x for x in k)
    b64 = lambda t: base64.b64encode(t.encode()).decode()
    data = [r(3 * n, rng=g) for n in (15_000, 30_000)]
    forms = {'alone': b64, 'one on': lambda k: b64('x' + k), 'two on': lambda k: b64('xy' + k), 'a login': lambda k: 'see ' + b64('user:' + k) + ' there',
             'Docker': lambda k: json.dumps({'auths': {'registry.example': {'auth': b64('demo:' + k)}}}),
             'Kubernetes': lambda k: 'apiVersion: v1\nkind: Secret\ndata:\n  value: ' + b64(k + '\n') + '\n',
             'a config': lambda k: 'CFG_B64="' + b64('[server]\nport = 80\nkey = ' + k + '\n') + '"', 'JSON in JSON': lambda k: json.dumps(json.dumps({'a': b64('a' + k)})),
             'base64url': lambda k: base64.urlsafe_b64encode(('{"k":"' + k + '","note":"?>~"}').encode()).decode(),
             'file data': lambda k: b64(data[0] + k + data[1])}
    escaped = {'a slash escaped': lambda k: b64('a' + k).replace('/', '\\/'), 'in a URL': lambda k: urllib.parse.quote(b64('a' + k), safe='')}
    wm_compile({key: 'keys/a', short: 'keys/b', signs: 'keys/c'})
    for name, form in [*forms.items(), *escaped.items()]:
        for k in (key, signs):
            text, ref = form(k), form(other(k))
            box, st = [{'stdout': text}], wm.Stats()
            assert wm.looks_like_blob(text) == (name == 'file data')
            spans = (wm.blob_hits if name == 'file data' else wm.scan)(text, st)
            assert len(spans) == 1 and dict(st.known) == {k: 1} and dict(st.rules) == {'known': 1}, (name, spans, st.rules)
            a, b, *_ = spans[0]
            shown = [i for i, (x, y) in enumerate(zip(text, ref)) if x != y and not a <= i < b]
            assert len(text) == len(ref) and len(shown) <= 2, (name, shown, a, b)
            wm.redact_obj(box, wm.Stats())
            label = '[REDACTED:' + 'known:' + wm.KNOWN[k] + ']'
            assert box[0]['stdout'] == text[:a] + label + text[b:], name
            raw = (json.dumps({'type': 'user', 'content': text}) + '\n').encode()
            ms, problem = wm.chunk_masks(raw, wm.Stats(), True)
            got = json.loads(apply_masks(raw, ms))['content']
            assert problem is None and text[a:b] not in got and got[:a] + got[-len(text[b:]) or len(got):] == text[:a] + text[b:], name
        assert wm.scan(form(short), wm.Stats()) == [] or name == 'file data', name
    # Not covered (limitations.md): a cut of it, base64 of base64, base64 broken by a line inside the key
    for text in (b64('user:' + key[:-4]), b64('auth: ' + b64('user:' + key)), '\n'.join(re.findall('.{1,16}', b64('user:' + key)))):
        assert wm.scan(text, wm.Stats()) == [], text
    # and 120 stored values have no base64 in 4 MB of random base64, nor does the look for it find a place to try
    wm_compile({r(n, rng=g) + '7': 'keys/k' for n in (15, 23, 31, 39, 63) for _ in range(24)})
    noise = base64.b64encode(g.randbytes(3_000_000)).decode()
    assert wm.blob_hits(noise, wm.Stats()) == [] and wm.RULES[0][1].on(noise, noise) is None
    # At the floor, 16 characters, with one byte before it, a value has its shortest core, 20 characters. It is found wherever that
    # core starts: at 14 places in a row, one more than the look's step of 13, so that any wider step misses one. A value with
    # letters outside ASCII is found at each of the three places base64 can put it
    edge, odd = short + 'x', 'Zq' + r(6, rng=g) + 'é密' + r(8, rng=g) + '7'
    wm_compile({edge: 'keys/d', odd: 'keys/e'})
    for value, text in [*((edge, ' ' * n + b64('x' + edge)) for n in range(14)), *((odd, b64(pre + odd)) for pre in ('', 'x', 'xy'))]:
        st = wm.Stats()
        wm.scan(text, st)
        assert dict(st.known) == {value: 1}, (value, text)
    # What a hit stands for is remembered until the rules are compiled anew. These two, of 17 characters and apart in the last
    # alone, have one core where nothing stands before them: once one is stored in the other's place, its name is the answer
    for value in (edge + '1', edge + '2'):
        wm_compile({value: 'keys/f'})
        st = wm.Stats()
        wm.scan(b64(value), st)
        assert dict(st.known) == {value: 1}, value
    wm_compile()


def test_a_basic_login_without_a_digit_is_masked():
    # `curl -v` prints `Authorization: Basic` and the base64 of `user:password`. About one login in 30 has no digit there, which
    # `mixed` takes for a word. A text with a colon in it is a login; what stands after "basic" in prose is none, whether it is no
    # base64 at all or is and holds a colon's byte among bytes that are no text.
    import base64
    g = random.Random(16)
    b64 = lambda t: base64.b64encode(t.encode()).decode()
    odd = [b64(t) for t in ('api:horse battery', 'api:horse:battery', 'api:horse-wörd')]  # a space, a colon, a letter outside ASCII
    made = [b64('demo:' + r(g.randrange(8, 16), string.ascii_letters, g)) for _ in range(2000)]
    logins = [t for t in odd + made if not re.search('[0-9]', t)]
    assert logins[:3] == odd and len(logins) > 20 and {t[-2:].count('=') for t in logins} == {0, 1, 2}
    wm_compile()
    for t in logins:
        shown = f'> Authorization: Basic {t}\r\n> Accept: */*\r\n'
        assert wm.redact(shown, wm.Stats()) == shown.replace(t, HEAD + 'bearer-token]'), shown
    for prose in ('Basic understanding-of-things', 'basic authentication/authorization', 'basic configuration/PreToolUse'):
        assert wm.redact(prose, wm.Stats()) == prose, prose
    assert b':' in wm.strict_b64('configuration/PreToolUse')


def test_the_state_is_written_durably():
    # XFS keeps no order between a file's data and a rename over it, and hosts do get hard-reset: the state's data is
    # fsynced before its rename and its folder after, in that order (a crash can't be staged in a test, so the order is
    # what the test holds).
    d = SC + '/durable'
    os.makedirs(d)
    path, events = d + '/state.json', []
    real_fsync, real_replace = wm.os.fsync, wm.os.replace

    def fsync(fd):
        events.append(('fsync', os.path.realpath('/proc/self/fd/%d' % fd)))
        return real_fsync(fd)

    def replace(src, dst):
        events.append(('rename', os.path.realpath(src), os.path.realpath(dst)))
        return real_replace(src, dst)
    wm.os.fsync, wm.os.replace = fsync, replace
    try:
        wm.save_state(path, {'started': 1, 'retry': []})
    finally:
        wm.os.fsync, wm.os.replace = real_fsync, real_replace
    real = os.path.realpath(d)
    tmp = events[0][1] if events else None
    assert [e[0] for e in events] == ['fsync', 'rename', 'fsync'], events
    assert tmp.endswith(wm.TMP_SUFFIX) and events[1] == ('rename', tmp, real + '/state.json') and events[2] == ('fsync', real), events
    assert json.load(open(path)) == {'started': 1, 'retry': []} and os.listdir(d) == ['state.json']
    assert os.stat(path).st_mode & 0o777 == 0o600, oct(os.stat(path).st_mode)  # its owner alone reads the fingerprint


def test_a_tail_cut_of_a_second_stored_key_is_hidden():
    # A stored value holding two private keys (one key file, two blocks) counted everything from the FIRST END line as
    # public, so a tail cut of the second key (`tail -c 126`: its END line, a newline and 100 body characters) showed
    # its body. The public tail now starts at the last END line.
    def pem():
        body = [r(64, alnum + '+/') for _ in range(12)]  # 64-wide lines (RFC 7468), 12 of them: a key's size
        return '-----BEGIN ' + 'PRIVATE KEY-----\n' + '\n'.join(body) + '\n-----END ' + 'PRIVATE KEY-----', body
    ka, _ = pem()
    kb, body_b = pem()
    two = ka + '\n' + kb
    wm_compile({two: 'keys/two'})
    out = wm.redact('tail: ' + two[-(25 + 1 + 100):] + ' end', wm.Stats())  # 25: the END line's length
    assert body_b[-1][-30:] not in out and body_b[-2][-30:] not in out, out
    wm_compile()


def test_the_tree_goes_on_any_exit():
    # A copy of this suite made to fail, then one sent SIGTERM, each while the appender thread runs (each could leave
    # its tree: a failure hung on the non-daemon appender until a kill, and a signal skips atexit). Each prints its tree
    # first; the tree must be gone when it ends.
    for how, want in (('fail', 1), ('term', 128 + signal.SIGTERM)):
        try:
            out = subprocess.run([sys.executable, '-I', os.path.abspath(__file__)], capture_output=True, text=True,
                                 env=dict(os.environ, CLAUDE_SCRUB_TEST_STOP=how),
                                 timeout=300)  # it stops a few seconds in; 300 s bounds a hang on a busy host
        except subprocess.TimeoutExpired as e:  # killed: remove its tree here, then fail
            tree = (e.stdout or b'').decode().split('\n')[0]
            if tree.startswith(tempfile.gettempdir() + '/claude-scrub-test-'):
                shutil.rmtree(tree, True)
            raise AssertionError(f'{how}: the suite hung')
        tree = out.stdout.split('\n')[0]
        assert tree.startswith(tempfile.gettempdir() + '/claude-scrub-test-'), (how, out.stdout[:500])
        left = os.path.exists(tree)
        shutil.rmtree(tree, True)  # a failure here must not leave the tree it found either
        assert out.returncode == want and not left, (how, out.returncode, out.stderr[-1000:])


def test_a_token_line_after_file_data_is_hidden():
    # A long base64 line, a newline, then a line with a short-header token (`base64 -w0 f; echo; echo $GITHUB_TOKEN`)
    # read as wrapped base64, and the token's rule never ran. The last line of data with lines gets every rule, by the
    # hook and by the masker. 76-wide base64 whose last line is full, then a token line, the same.
    import base64
    wm_compile()
    one = base64.b64encode(rnd.randbytes(90_000)).decode()  # 120,000 characters, one line (base64 -w0)
    wrapped = base64.encodebytes(rnd.randbytes(57 * 1800)).decode()  # 57 bytes a 76-wide line: 1,800 full lines
    for tok in ('ghp_' + r(36), 'AIza' + r(35), 'glpat-' + r(20)):  # each format's length
        for shape, v in (('one line', one + '\n' + tok + '\n'), ('NAME=', one + '\nGH_TOKEN=' + tok),
                         ('76 wide', wrapped + tok + '\n')):
            box, st = [{'stdout': v}], wm.Stats()
            wm.redact_obj(box, st)
            assert tok not in box[0]['stdout'] and st.total == 1, (tok[:4], shape)
            raw = (json.dumps({'type': 'user', 'content': v}) + '\n').encode()
            ms, problem = wm.chunk_masks(raw, wm.Stats(), True)
            assert problem is None and tok not in json.loads(apply_masks(raw, ms))['content'], (tok[:4], shape)


def test_a_list_of_aws_key_ids_is_hidden():
    # 5,001 AWS key ids, one a line, are standard base64 at one width (20 characters), so the list was a blob and only
    # the stored id and the last line's were hidden: 5,000 showed. The aws-key-id rule runs on file data too.
    ids = [rnd.choice(('AKIA', 'ASIA')) + r(16, string.ascii_uppercase + string.digits) for _ in range(5001)]
    v = '\n'.join(ids)  # 105,020 characters: over BLOB_MIN
    assert wm.looks_like_blob(v)
    wm_compile({ids[100]: 'keys/aws'})
    box, st = [{'stdout': v}], wm.Stats()
    wm.redact_obj(box, st)
    assert not any(i in box[0]['stdout'] for i in ids), sum(i in box[0]['stdout'] for i in ids)
    raw = (json.dumps({'type': 'user', 'content': v}) + '\n').encode()
    ms, problem = wm.chunk_masks(raw, wm.Stats(), True)
    got = json.loads(apply_masks(raw, ms))['content']
    assert problem is None and not any(i in got for i in ids), sum(i in got for i in ids)
    wm_compile()


def test_an_equal_width_token_list_is_no_blob():
    # An equal-width list of tokens nobody stored (`grep -o 'ghp_[A-Za-z0-9]*' -r .` over 100,000 characters) read as
    # wrapped base64, so the short-header rules never ran: 2,599 of 2,600 ghp_ tokens showed. Wrapped data is a blob
    # only in the standard alphabet now (no `-` or `_`); the wrapped cases above are standard base64 and stay blobs.
    wm_compile()
    for make in (lambda: 'ghp_' + r(36), lambda: 'glpat-' + r(20), lambda: 'AIza' + r(35, alnum + '-_')):  # each format
        toks = [make() for _ in range(5000)]  # 5,000 lines: over 100,000 characters even for glpat-'s 26
        v = '\n'.join(toks) + '\n'
        assert len(v) > wm.BLOB_MIN and not wm.looks_like_blob(v), toks[0][:4]
        box, st = [{'stdout': v}], wm.Stats()
        wm.redact_obj(box, st)
        assert not any(t in box[0]['stdout'] for t in toks), toks[0][:4]


def test_a_file_over_1_gb_that_is_read_whole_is_named_before_it_is_read():
    # Where a memory cap on the unit ends a run while it reads such a file, nothing more is printed: so the name comes first.
    # The size alone is made up: no gigabyte is written. A JSONL file is read a line at a time, and one of 1 GB is not
    # named
    import contextlib, io as io_
    wm_compile()
    d = SC + '/whole'
    os.makedirs(d)
    for name in ('big.txt', 'big.jsonl'):
        with open(f'{d}/{name}', 'w') as f:
            f.write('nothing\n')
    lstat, mask_file, size = os.lstat, wm.mask_file, [0]

    def sized(path, *a, **k):
        s = lstat(path, *a, **k)
        return types_ns(st_mode=s.st_mode, st_dev=s.st_dev, st_ino=s.st_ino, st_size=size[0])

    def reading(*a, **k):
        said.append(err.getvalue())  # what stands on stderr when the file is about to be read
        return mask_file(*a, **k)
    os.lstat, wm.mask_file = sized, reading
    try:
        for name, n, line in (('big.txt', 10**9 + 1, f'claude-scrub: reading {d}/big.txt whole: 1.0 GB\n'),
                              ('big.txt', 3 * 10**9, f'claude-scrub: reading {d}/big.txt whole: 3.0 GB\n'),
                              ('big.txt', 10**9, ''), ('big.jsonl', 3 * 10**9, '')):
            size[0], said = n, []
            with contextlib.redirect_stderr(io_.StringIO()) as err:
                status = wm.process((f'{d}/{name}', 'other', False))[2]
            assert status == 'clean' and said == [line] and err.getvalue() == line, (name, n, status, said, err.getvalue())
    finally:
        os.lstat, wm.mask_file = lstat, mask_file


def test_a_big_jsonl_costs_its_longest_line():
    # A JSONL file is read a line at a time and an edit keeps a 32-byte digest of its line, not the line, so a worker's
    # memory follows the longest line, not the file (edits that hold their lines would hold every hit line: a 200 MB file with a hit on
    # each line then grows the worker by about 200 MB; the largest transcript seen was 617 MB). The lines are base64
    # blobs with a stored value glued on: the cheapest text to scan (0.06 s of CPU per MB) that still hits.
    d = SC + '/big-jsonl'
    os.makedirs(d)
    code = """
import base64, json, os, random, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import claude_scrub as mod
d, secret = sys.argv[2], sys.argv[3]
mod.SOURCES, mod.TARGETS, mod.STATE = {}, [d + '/none'], d + '/none.json'  # nothing real is read or written
mod.KNOWN = {secret: 'keys/made-up'}
mod.RULES = mod.compile_rules(mod.KNOWN)
blob = base64.b64encode(random.Random(5).randbytes(90_000)).decode()  # 120,000 characters, over BLOB_MIN
line = (json.dumps({'type': 'user', 'toolUseResult': {'stdout': blob + secret}}) + '\\n').encode()
path = d + '/big.jsonl'
with open(path, 'wb') as f:
    for _ in range(200_000_000 // len(line)):  # 200 MB
        f.write(line)
def hwm():  # this process's peak RSS in KiB; ru_maxrss would keep the suite's peak across the exec
    return int(next(l for l in open('/proc/self/status') if l.startswith('VmHWM:')).split()[1])
base = hwm()
n, status = mod.mask_file(path, os.stat(path), mod.Stats(), False)
print(status, (hwm() - base) // 1024)
os.unlink(path)
"""
    secret = 'Zq' + r(30) + '7'  # 32 characters, a usual stored key's length; base64-class, so the line stays a blob
    out = subprocess.run([sys.executable, '-I', '-c', code, TOOL, d, secret], capture_output=True, text=True,
                         timeout=600)  # ~12 s of CPU; 600 s bounds a broken run
    status, grew = out.stdout.split()
    # 64 MiB: the longest line (0.12 MB) a few times over, and ~1,700 edits of a digest and a mask each, with room;
    # a third of what edits that hold their lines take.
    assert status == 'would-change' and int(grew) < 64, (out.stdout, out.stderr[-2000:])


def test_a_dead_worker_ends_the_run():
    # A worker killed mid-run (the OOM killer) broke multiprocessing.Pool's imap_unordered for ever: the oneshot unit
    # stayed active, saved no state, and no later run started. Now the files it hadn't finished are `error worker died`,
    # in retry, the state is saved and the run exits 1.
    d = SC + '/dead-worker'
    os.makedirs(d)
    for name in ('die', 'a', 'b'):
        with open(f'{d}/{name}.jsonl', 'w') as f:
            f.write('{"x": 1}\n')
    code = """
import os, signal, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import claude_scrub as mod
d = sys.argv[2]
mod.SOURCES, mod.TARGETS, mod.STATE = {}, [d + '/none'], d + '/none.json'  # nothing real is read or written
real = mod.mask_file
def mask_file(path, st0, st, apply, *where, **more):  # in a pool worker
    if path.endswith('/die.jsonl'):
        os.kill(os.getpid(), signal.SIGKILL)
    return real(path, st0, st, apply, *where, **more)
mod.mask_file = mask_file
sys.argv = [sys.argv[1], '--paths', d, '--workers', '1', '--state', d + '/state.json']
sys.exit(mod.main())
"""
    try:
        out = subprocess.run([sys.executable, '-I', '-c', code, TOOL, d], capture_output=True, text=True,
                             timeout=60)  # the run takes well under a second; 60 s only bounds a hang
    except subprocess.TimeoutExpired:
        raise AssertionError('the run hung after its worker died')
    assert out.returncode == 1 and 'error worker died: ' + d + '/die.jsonl' in out.stdout, (out.returncode, out.stdout, out.stderr[-2000:])
    assert d + '/die.jsonl' in json.load(open(d + '/state.json'))['retry']


def test_a_worker_dying_while_files_go_in_ends_the_run():
    # The pool broke while main was still submitting files (the dying file is the biggest, so the first), and
    # pool.submit raised BrokenProcessPool outside the handler: a traceback, exit 1, no state saved. Made certain here:
    # main waits for the dying file's result before it submits the next. The files never sent are errors too.
    d = SC + '/dead-worker-early'
    os.makedirs(d)
    with open(d + '/a-die.jsonl', 'w') as f:
        f.write('{"x": 1}\n' * 100)  # the biggest file: submitted first
    for name in ('b', 'c', 'e'):
        with open(f'{d}/{name}.jsonl', 'w') as f:
            f.write('{"x": 1}\n')
    code = """
import concurrent.futures as cf, os, signal, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import claude_scrub as mod
d = sys.argv[2]
mod.SOURCES, mod.TARGETS, mod.STATE = {}, [d + '/none'], d + '/none.json'  # nothing real is read or written
real = mod.mask_file
def mask_file(path, st0, st, apply, *where, **more):  # in a pool worker
    if path.endswith('/a-die.jsonl'):
        os.kill(os.getpid(), signal.SIGKILL)
    return real(path, st0, st, apply, *where, **more)
mod.mask_file = mask_file
real_submit = cf.ProcessPoolExecutor.submit
def submit(self, fn, job):
    f = real_submit(self, fn, job)
    if job[0].endswith('/a-die.jsonl'):
        try:
            f.result(timeout=30)  # the worker dies at once; 30 s bounds a broken test
        except Exception:
            pass
    return f
cf.ProcessPoolExecutor.submit = submit
sys.argv = [sys.argv[1], '--paths', d, '--workers', '1', '--state', d + '/state.json']
sys.exit(mod.main())
"""
    try:
        out = subprocess.run([sys.executable, '-I', '-c', code, TOOL, d], capture_output=True, text=True,
                             timeout=60)  # the run takes well under a second; 60 s only bounds a hang
    except subprocess.TimeoutExpired:
        raise AssertionError('the run hung after its worker died')
    names = ('a-die', 'b', 'c', 'e')
    assert out.returncode == 1 and 'Traceback' not in out.stderr, (out.returncode, out.stderr[-2000:])
    assert all(f'error worker died: {d}/{n}.jsonl' in out.stdout for n in names), out.stdout
    assert sorted(json.load(open(d + '/state.json'))['retry']) == [f'{d}/{n}.jsonl' for n in names]


def test_a_long_escaped_line_with_a_hit_costs_little_memory():
    # A string with a hit and an escape (`\n` is enough) has only its spans' ends mapped: mapping every character's span
    # takes ~130 bytes a character (10 MB line: 1.39 GB; 30 MB: 4.14 GB, and there are several workers at once),
    # the ends 30 MiB for 10 MB and 77 MiB for 30 MB (measured over the scan's start). 10 MB and not 30: 12 s of
    # CPU against 36. 256 MiB is 8x the measured cost and a fifth of what mapping every character takes.
    d = SC + '/longline'
    os.makedirs(d)
    code = """
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import claude_scrub as mod
d, secret = sys.argv[2], sys.argv[3]
mod.SOURCES, mod.TARGETS, mod.STATE = {}, [d + '/none'], d + '/none.json'  # nothing real is read or written
mod.KNOWN = {secret: 'keys/made-up'}
mod.RULES = mod.compile_rules(mod.KNOWN)
line = 'drwxr-xr-x 2 root root 4096 Nov  9 01:00 some-folder-name and words of output here\\n'  # 86 characters
body = line * (10_000_000 // len(line))  # 10 MB
body = body[:len(body) // 2] + 'TOKEN=' + secret + '\\n' + body[len(body) // 2:]
path = d + '/t.jsonl'
with open(path, 'w') as f:
    f.write(json.dumps({'type': 'user', 'toolUseResult': {'stdout': body}}) + '\\n')
del body
def hwm():  # this process's peak RSS in KiB; ru_maxrss would keep the suite's peak across the exec
    return int(next(l for l in open('/proc/self/status') if l.startswith('VmHWM:')).split()[1])
base = hwm()
n, status = mod.mask_file(path, os.stat(path), mod.Stats(), False)
print(status, (hwm() - base) // 1024)
"""
    secret = 'Zq' + r(30) + '7'  # 32 characters, a usual stored key's length
    out = subprocess.run([sys.executable, '-I', '-c', code, TOOL, d, secret], capture_output=True, text=True,
                         timeout=600)  # 12 s of CPU; 600 s bounds a broken run
    status, grew = out.stdout.split()
    assert status == 'would-change' and int(grew) < 256, (out.stdout, out.stderr[-2000:])


def test_a_failed_save_leaves_no_temporary_and_a_run_globs_only_its_target():
    # A save that fails (here the fsync, as a full disk fails it) removes its temporary and raises; the state folder is
    # never swept, so it would stay. And no run globs for leftovers: only the target itself.
    d = SC + '/failed-save'
    os.makedirs(d)
    real_fsync = wm.os.fsync

    def full(fd):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    wm.os.fsync = full
    try:
        wm.save_state(d + '/state.json', {'started': 1})
        raise AssertionError('the save did not fail')
    except OSError as e:
        assert e.errno == errno.ENOSPC
    finally:
        wm.os.fsync = real_fsync
    assert os.listdir(d) == [], os.listdir(d)
    with open(d + '/t.jsonl', 'w') as f:
        f.write('{"text": "nothing here"}\n')
    real_glob, globs = wm.glob.glob, []
    wm.glob.glob = lambda p, **k: (globs.append(p), real_glob(p, **k))[1]
    try:
        assert list(wm.files_under([d + '/t.jsonl'])) == [d + '/t.jsonl'] and globs == []  # a name that is there is no pattern
        assert list(wm.files_under([d + '/t.json*'])) == [d + '/t.jsonl'] and globs == [d + '/t.json*'], globs
    finally:
        wm.glob.glob = real_glob


def test_the_summary_line_gives_the_stored_values_count():
    # The summary line ends with the stored values' count, which each text is searched for, and their total length,
    # which shows what long values cost the hook's compile; a dry run's note follows it. Three made-up values of 13, 20
    # and 31 letters and digits: 64 characters. A seeded generator of its own, so the suite's values stay as they were
    # for the tests after it.
    d = SC + '/known-count'
    os.makedirs(d)
    rng = random.Random(28)
    values = ['Zq' + r(n - 3, rng=rng) + '7' for n in (13, 20, 31)]
    with open(d + '/keys.txt', 'w') as f:
        f.write('\n'.join(values) + '\n')
    with open(d + '/t.jsonl', 'w') as f:
        f.write('{"text": "nothing here"}\n')
    for args, end in (([], ''), (['--dry-run'], ' (dry run: nothing written)')):
        p = subprocess.run([*CMD, '--paths', d, '--secret-file', d + '/keys.txt', '--state', d + '/state.json',
                            '--workers', '1', *args], capture_output=True, text=True)
        first = p.stdout.split('\n')[0]
        assert p.returncode == 0 and first.endswith('; known values: 3 (64 characters)' + end), p.stdout + p.stderr


RECORD_KEYS = {'started', 'full', 'why', 'paths', 'read', 'rules', 'stored', 'rotating', 'unread'}


def pass_record(out):
    """The pass record a run ends with: its last line, `claude-scrub pass: ` and one JSON object."""
    last = out.rstrip('\n').split('\n')[-1]
    assert last.startswith('claude-scrub pass: '), out
    rec = json.loads(last[len('claude-scrub pass: '):])
    assert set(rec) == RECORD_KEYS, sorted(rec)  # every key on every record, empty or not
    return rec


def test_the_pass_record_names_a_stored_secret_by_label_and_store():
    # Other programs read this line (README.md, "What other programs may read"). A stored secret (a --secret-file line,
    # as a ~/keys file's) is counted by its file's label and the store it was in, and a token shape by its rule alone. No
    # value is printed. `full` is true with no state, and false on the run after, whose `started` is the one state.json
    # keeps. A seeded generator of its own, so the suite's values stay as they were for the tests after.
    d = SC + '/record'
    os.makedirs(d + '/sess')
    g = random.Random(41)
    value, token = 'Zq' + r(20, rng=g) + '7', 'gh' + 'p_' + r(36, rng=g)
    with open(d + '/keys.txt', 'w') as f:  # beside the scrubbed folder, as ~/keys is
        f.write(value + '\n')
    with open(d + '/sess/t.jsonl', 'w') as f:
        f.write(json.dumps({'text': 'said ' + value}) + '\n' + json.dumps({'text': value + ' and ' + token}) + '\n')
    store = wm.store_of(d + '/sess/t.jsonl')  # `other` here; `transcripts` under ~/.claude/projects

    def go(*args):
        p = subprocess.run([*CMD, '--paths', d + '/sess', '--secret-file', d + '/keys.txt', '--state',
                            d + '/state.json', '--workers', '1', *args], capture_output=True, text=True)
        assert p.returncode == 0 and value not in p.stdout + p.stderr and token not in p.stdout + p.stderr, p.stderr
        return pass_record(p.stdout)
    for args in (['--dry-run'], []):  # the dry run's record counts what it would mask; it saves no state
        rec = go(*args)
        assert rec['full'] is True and rec['read'] == 1 and rec['paths'] is True, rec
        assert rec['stored'] == {'record/keys.txt': {store: 2}} and rec['rotating'] == {}, rec
        assert rec['rules']['known'] == 2 and sum(rec['rules'].values()) == 3, rec
        assert rec['unread'] == [] and isinstance(rec['started'], int), rec
    with open(d + '/state.json') as f:
        assert json.load(f)['started'] == rec['started']
    rec = go()  # the file was rewritten after the last start, so it is read again, and holds nothing now
    assert rec['full'] is False and rec['read'] == 1 and rec['stored'] == {} and rec['rules'] == {}, rec


def test_the_pass_record_names_a_stored_secret_inside_a_wider_hit():
    # A stored secret inside a wider hit, its base64 too, is in `stored` as well, once per mask and source, while the
    # masks, the markers and `rules` stay the wider rule's: a program that reads the record may look at `stored` alone.
    import base64
    d = SC + '/record-covered'
    os.makedirs(d + '/sess')
    g = random.Random(35)
    value = 'Zq' + r(20, rng=g) + '7'
    body = [r(64, alnum + '+/', rng=g) for _ in range(4)]
    kind = 'PRIVATE ' + 'KEY-----'
    block = '-----BEGIN ' + kind + '\n' + '\n'.join(body) + '\n-----END ' + kind
    for name, text in (('keys.txt', value), ('id', block)):
        with open(d + '/' + name, 'w') as f:
            f.write(text + '\n')
    texts = ['token=' + value + '/status', 'Authorization: Basic ' + base64.b64encode(b'u:' + value.encode()).decode(), block]
    marks = ['token=' + HEAD + 'key-value]', 'Authorization: Basic ' + HEAD + 'bearer-token]', HEAD + 'private-key]']
    with open(d + '/sess/t.jsonl', 'w') as f:
        f.writelines(json.dumps({'text': t}) + '\n' for t in texts)
    p = subprocess.run([*CMD, '--paths', d + '/sess', '--secret-file', d + '/keys.txt', '--secret-file', d + '/id',
                        '--workers', '1'], capture_output=True, text=True)
    assert p.returncode == 0 and not any(v in p.stdout + p.stderr for v in (value, *body)), p.stderr
    rec, store = pass_record(p.stdout), wm.store_of(d + '/sess/t.jsonl')
    assert rec['stored'] == {'record-covered/keys.txt': {store: 2}, 'record-covered/id': {store: 1}}, rec
    assert rec['rules'] == {'key-value': 1, 'bearer-token': 1, 'private-key': 1}, rec
    with open(d + '/sess/t.jsonl') as f:
        got = [json.loads(line)['text'] for line in f]
    assert [re.sub('-+]', ']', t) for t in got] == marks, got
    real = wm.KNOWN, wm.RULES
    try:
        wm.KNOWN = {value: 'x/keys.txt', **{v: 'x/id' for v in body}}
        wm.RULES = wm.compile_rules(wm.KNOWN)
        assert [wm.redact(t, wm.Stats()) for t in texts] == [*marks[:2], marks[2] + '\n' * 5]  # the key's lines stay lines
        # two stored values of one source and of one kind (FIXED holds neither) in one hit: one count, the widest's own
        short = value[:4] + 'x7' * 5
        wm.KNOWN = {value: 'x/auth.json', short: 'x/auth.json'}
        wm.RULES = wm.compile_rules(wm.KNOWN)
        for t in (value + short, short + value):
            st = wm.Stats()
            assert [x[2:] for x in wm.scan(t, st)] == [('known', value)] and st.known == {value: 1}, st.known
    finally:
        wm.KNOWN, wm.RULES = real


def test_the_pass_record_counts_a_rotating_login_apart_and_names_an_unread_source():
    # A login that renews itself (a ROTATING source) is counted under `rotating` by its label, never under `stored`:
    # there is nothing to rotate. A source that could not be read (here a Claude config cut short) is in `unread` by its
    # label: its values went unmasked in that pass. The module in-process, its sources pointed at made-up files and put
    # back after.
    import contextlib, io as io_
    d = SC + '/record-rotating'
    os.makedirs(d + '/sess')
    login = 'Zq' + r(30, rng=random.Random(43)) + '7'
    with open(d + '/auth.json', 'w') as f:
        json.dump({'access_token': login}, f)
    with open(d + '/.claude.json', 'w') as f:
        f.write('{"mcpServers": ')
    with open(d + '/sess/t.jsonl', 'w') as f:
        f.write(json.dumps({'text': 'login ' + login}) + '\n')
    sources, rotating, argv = wm.SOURCES, wm.ROTATING, sys.argv
    wm.SOURCES = {'structured': [d + '/auth.json'], 'claude_configs': [d + '/.claude.json']}
    wm.ROTATING = {d + '/auth.json'}
    sys.argv = [TOOL, '--paths', d + '/sess', '--workers', '1', '--dry-run']
    try:
        with contextlib.redirect_stdout(io_.StringIO()) as out:
            assert wm.main() == 0
    finally:
        wm.SOURCES, wm.ROTATING, sys.argv = sources, rotating, argv
        wm_compile()
    rec = pass_record(out.getvalue())
    assert rec['rotating'] == {'record-rotating/auth.json': 1} and rec['stored'] == {}, rec
    assert rec['unread'] == ['record-rotating/.claude.json'] and login not in out.getvalue(), rec


def opencode_with_a_stored_value(name, seed):
    """A folder with a stored value in a key file and an opencode database holding it in one `part` row (as the
    fixture above); returns (folder, value). A generator of its own: the suite's shared one keeps its sequence."""
    d = SC + '/' + name
    os.makedirs(d)
    value = 'Zq' + r(26, rng=random.Random(seed)) + '7'
    with open(d + '/keys.txt', 'w') as f:
        f.write(value + '\n')
    c = sqlite3.connect(d + '/opencode.db')
    c.execute('create table part (id text primary key, message_id text, session_id text, time_created integer, '
              'time_updated integer, data text not null)')
    c.execute('insert into part values ("p1", "m", "s", 1, 1, ?)',
              (json.dumps({'type': 'text', 'text': 'the key is ' + value}),))
    c.commit()
    c.close()
    return d, value


def db_text(d):
    with sqlite3.connect(d + '/opencode.db') as c:
        return c.execute('select data from part').fetchone()[0]


def test_the_pass_record_counts_a_stored_secret_in_an_opencode_database():
    # A stored secret found in opencode's database is `stored` by label and store, as one found in a file.
    d, value = opencode_with_a_stored_value('record-db', 51)
    store = wm.store_of(d + '/opencode.db')
    for args in (['--dry-run'], []):  # the dry run counts what it would mask and leaves the database alone
        p = subprocess.run([*CMD, '--paths', d, '--secret-file', d + '/keys.txt', '--workers', '1', *args],
                           capture_output=True, text=True)
        assert p.returncode == 0 and value not in p.stdout + p.stderr, p.stdout + p.stderr
        rec = pass_record(p.stdout)
        assert rec['stored'] == {'record-db/keys.txt': {store: 1}} and rec['rotating'] == {}, rec
        assert rec['rules'] == {'known': 1} and rec['read'] == 1 and rec['unread'] == [], rec
        assert (value in db_text(d)) == bool(args)


def test_a_database_named_from_inside_its_folder_counts_under_its_store():
    # The store is told by the whole path, as a file's is: the name given says nothing from inside opencode's folder.
    d, value = opencode_with_a_stored_value('home-db/.local/share/opencode', 53)
    for name in ('opencode.db', '.'):
        p = subprocess.run([*CMD, '--paths', name, '--secret-file', d + '/keys.txt', '--workers', '1', '--dry-run'],
                           capture_output=True, text=True, cwd=d, env={**os.environ, 'HOME': SC + '/home-db'})
        assert p.returncode == 0 and value not in p.stdout + p.stderr, p.stdout + p.stderr
        assert pass_record(p.stdout)['stored'] == {'opencode/keys.txt': {'opencode-db': 1}}, (name, p.stdout)


def run_with_a_failing_vacuum(name, seed):
    """A run over an opencode database holding a stored value whose vacuum fails after the rows were masked (the module
    in-process, put back after): (exit code, output, folder, value, the database's store)."""
    import contextlib, io as io_
    d, value = opencode_with_a_stored_value(name, seed)
    store, vacuum, argv = wm.store_of(d + '/opencode.db'), wm.db_vacuum, sys.argv

    def vacuum_fails(path):
        raise sqlite3.OperationalError('disk I/O error')
    wm.db_vacuum = vacuum_fails
    sys.argv = [TOOL, '--paths', d, '--secret-file', d + '/keys.txt', '--state', d + '/state.json', '--workers', '1']
    try:
        with contextlib.redirect_stdout(io_.StringIO()) as out:
            code = wm.main()
    finally:
        wm.db_vacuum, sys.argv = vacuum, argv
        wm_compile()
    return code, out.getvalue(), d, value, store


def test_the_pass_record_keeps_a_stored_secret_masked_before_a_database_step_failed():
    # The masks are written row by row, and the steps after them (the vacuum, the checkpoint) can fail: the run ends
    # with exit 1 and its database error, the next run finds nothing, so this record is the only one that can tell the
    # secret was there. Counting once the scan is done, before the first write, keeps it. The database was read, so it
    # is not `unread`.
    code, out, d, value, store = run_with_a_failing_vacuum('record-db-fails', 52)
    assert code == 1 and 'error OperationalError: ' + d + '/opencode.db' in out and value not in out, out
    assert value not in db_text(d)  # the masks are on disk: nothing is left for the next run to find
    rec = pass_record(out)
    assert rec['stored'] == {'record-db-fails/keys.txt': {store: 1}} and rec['rules'] == {'known': 1}, rec
    assert rec['unread'] == [], rec


def test_a_database_whose_masks_are_written_counts_among_the_files_rewritten_whatever_fails_after():
    # A step after the masks (the vacuum) fails with the rows on disk; the summary's top line and its stores table still
    # count the database as rewritten, beside its redactions, as the record counts its hits.
    code, out, d, value, store = run_with_a_failing_vacuum('summary-db-fails', 53)
    assert code == 1 and value not in db_text(d), out
    assert out.split('\n')[0].startswith('claude-scrub: read 1 all files; rewrote 1, 1 redactions; '), out
    assert any(line.split()[:1] == [store] and 'changed=1' in line.split() for line in out.split('\n')), out


def test_a_database_whose_scan_raises_is_unread_and_names_its_store():
    # A database that cannot be scanned (here a file that is no database) is read again and fails on every run; its
    # store is in the record's `unread`, as a secret source it could not read is, so a watcher can say it. The run ends
    # with exit 1, its error in "not done", and no hit counted for it.
    d, value = opencode_with_a_stored_value('record-db-unscannable', 54)
    with open(d + '/opencode.db', 'wb') as f:
        f.write(b'this is no SQLite database ' * 40)
    store = wm.store_of(d + '/opencode.db')
    p = subprocess.run([*CMD, '--paths', d, '--secret-file', d + '/keys.txt', '--workers', '1'],
                       capture_output=True, text=True)
    assert p.returncode == 1 and 'error DatabaseError: ' + d + '/opencode.db' in p.stdout, p.stdout + p.stderr
    assert value not in p.stdout + p.stderr
    rec = pass_record(p.stdout)
    assert rec['unread'] == [store] and rec['stored'] == {} and rec['rules'] == {} and rec['read'] == 1, rec


def test_a_grown_jsonl_is_read_from_where_the_last_scan_ended():
    # A JSONL line is scanned on its own, so a file that only grew is read from the end of the lines an earlier run
    # scanned, when the bytes before that point still hash as they did. A secret in those bytes is not read again
    # (planted here under a matching hash, as if a run had read it); any other prefix, or a shorter file, is read whole.
    import hashlib
    d = SC + '/resume-scan'
    os.makedirs(d)
    path = d + '/t.jsonl'
    one = (json.dumps({'text': 'old line one'}) + '\n').encode()
    head = one + (json.dumps({'text': 'old ' + SECRET}) + '\n').encode()
    tail = (json.dumps({'text': 'new ' + SECRET}) + '\n').encode()
    with open(path, 'wb') as f:
        f.write(head + tail)
    whole, sha = len(head + tail), lambda b: hashlib.sha256(b).hexdigest()
    dev, ino = os.stat(path).st_dev, os.stat(path).st_ino
    good = (len(head), sha(head))

    def scan(resume, bound=10**12, ident=None):
        st = wm.Stats()
        edits, size, problem = wm.scan_edits(path, os.stat(path), st, resume, (ident or [dev, ino]) + [bound])
        assert problem is None, problem
        return [e[0] for e in edits], size, st.point
    assert scan(good) == ([len(head)], whole, [whole, sha(head + tail)])
    for resume in (None, (len(head), '0' * 64), (len(head) - 1, good[1]), (whole + 1, good[1])):
        assert scan(resume) == ([len(one), len(head)], whole, [whole, sha(head + tail)]), resume
    # A run adds to the point only lines that end within bound (the file's size before the run read its secrets): it
    # ends at the last complete line that ends at or before it, or where the read resumed when that is past it.
    assert scan(None, len(head) + 5)[2] == [len(head), sha(head)]
    assert scan(None, 0)[2] == [0, sha(b'')]
    assert scan(good, len(head) + 5)[2] == [len(head), sha(head)]
    # A size main took of another file (this path renamed over since) bounds nothing it read: the point stays at
    # where the read started.
    assert scan(None, whole, [dev, ino + 1])[2] == [0, sha(b'')]
    assert scan(good, whole, [dev, ino + 1])[2] == [len(head), sha(head)]
    # A last line without its newline is read, and left out of the point.
    with open(path, 'ab') as f:
        f.write(b'{"text": "half')
    assert scan(good) == ([len(head)], whole + 14, [whole, sha(head + tail)])


def test_a_run_reads_a_grown_jsonl_from_its_point_and_a_changed_one_whole():
    # End to end: the state keeps each clean JSONL file's point, and the next run reads only what was added after it. A
    # run that writes masks keeps the old point, so the run after reads the masked lines again and finds them clean; a
    # prefix that changed, or a full pass, reads the file whole.
    import hashlib
    d = SC + '/resume-run'
    os.makedirs(d)
    path, state = d + '/t.jsonl', d + '-state.json'  # outside the scrubbed folder: no file of its own there
    first = json.dumps({'text': 'x' * len(SECRET)}) + '\n' + json.dumps({'text': 'line two ' + 'y' * len(SECRET)}) + '\n'
    with open(path, 'w') as f:
        f.write(first)
    sha = lambda: hashlib.sha256(open(path, 'rb').read()).hexdigest()
    points = lambda: json.load(open(state))['points']
    assert 'read 1 all files' in run(paths=d, state=state)
    assert points() == {path: [len(first), sha()]}
    # A secret in the read part, written in place under a matching stored hash, stands for bytes a run already read:
    # the next run starts after them and masks only the appended line's secret.
    time.sleep(2.5)
    planted = first.replace('x' * len(SECRET), SECRET)
    with open(path, 'r+') as f:
        f.write(planted)
    st = json.load(open(state))
    st['points'][path][1] = sha()
    with open(state, 'w') as f:
        json.dump(st, f)
    other = 'ghp_' + r(36)
    with open(path, 'a') as f:
        f.write(json.dumps({'text': 'new ' + other}) + '\n')
    out = run(paths=d, state=state)
    assert 'read 1 files changed since the last run; rewrote 1' in out, out
    assert SECRET in text(path) and other not in text(path)
    assert points() == {path: [len(first), hashlib.sha256(planted.encode()).hexdigest()]}  # the old one
    time.sleep(2.5)
    out = run(paths=d, state=state)  # our own masks moved its ctime: read from the old point, found clean
    assert 'read 1 files changed since the last run; rewrote 0' in out, out
    assert points() == {path: [os.path.getsize(path), sha()]}
    # A prefix that no longer hashes as stored (a secret written over the second line's y run) is read whole: the
    # secret planted in the first line is found too.
    time.sleep(2.5)
    with open(path, 'r+') as f:
        f.seek(len(planted) - len(SECRET) - 3)
        f.write(other)
    out = run(paths=d, state=state)
    assert 'read 1 files changed since the last run; rewrote 1' in out, out
    assert SECRET not in text(path) and other not in text(path)
    # A full pass reads every file whole, whatever its point: a secret under a matching stored hash, which the
    # incremental run skips, is found.
    time.sleep(2.5)
    third = 'ghp_' + r(36)
    with open(path, 'r+') as f:
        f.seek(planted.index(SECRET))
        f.write(third)
    st = json.load(open(state))
    st['points'][path] = [os.path.getsize(path), sha()]
    with open(state, 'w') as f:
        json.dump(st, f)
    out = run(paths=d, state=state)
    assert 'read 1 files changed since the last run; rewrote 0' in out and third in text(path), out
    out = run('--full', paths=d, state=state)
    assert 'read 1 all files; rewrote 1' in out and third not in text(path), out


def test_a_resume_point_stops_at_the_size_taken_before_the_secrets_were_read():
    # main takes each file's size before harvest() reads the secrets, and a run adds to a resume point only lines that
    # end within it. Here a login that renews itself is minted, and a line holding it added to the transcript, once the
    # run has read its secrets: the run can't know that login, so it leaves the line unmasked and out of the point, and
    # the next run, which reads the new login, masks it from the point. The module in a subprocess, as
    # test_a_dead_worker_ends_the_run does, its one secret source a made-up file.
    import hashlib
    d = SC + '/resume-bound'
    os.makedirs(d)
    path, state, tok = d + '/t.jsonl', d + '-state.json', d + '-login'  # the last two outside the scrubbed folder
    login, minted = ('Zq' + r(26, rng=random.Random(seed)) + '7' for seed in (44, 45))
    with open(tok, 'w') as f:
        f.write(login + '\n')
    head = ''.join(json.dumps({'text': t}) + '\n' for t in ('line one', 'line two'))
    with open(path, 'w') as f:
        f.write(head)
    code = """
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import claude_scrub as mod
d, tok, minted = sys.argv[2:5]
mod.SOURCES, mod.ROTATING = {'bare': [tok]}, {tok}  # a made-up file; its change starts no key search
mod.TARGETS, mod.STATE = [d + '/none'], d + '/none.json'  # nothing real is read or written
real = mod.harvest
def harvest(extra):
    out = real(extra)
    if minted:  # the secrets are read: a new login, and a line holding it
        with open(tok, 'w') as f:
            f.write(minted + '\\n')
        with open(d + '/t.jsonl', 'a') as f:
            f.write('{"text": "login ' + minted + '"}\\n')
    return out
mod.harvest = harvest
sys.argv = [sys.argv[1], '--paths', d, '--workers', '1', '--state', d + '-state.json']
sys.exit(mod.main())
"""

    def go(mint):
        p = subprocess.run([sys.executable, '-I', '-c', code, TOOL, d, tok, mint], capture_output=True, text=True,
                           timeout=60)  # a run takes about a second; 60 s only bounds a hang
        assert p.returncode == 0 and minted not in p.stdout + p.stderr, (p.returncode, p.stdout, p.stderr[-2000:])
        return p.stdout
    assert 'read 1 all files' in go(minted)
    assert minted in text(path)  # this run could not know it
    assert json.load(open(state))['points'] == {path: [len(head), hashlib.sha256(head.encode()).hexdigest()]}
    out = go('')
    assert 'read 1 files changed since the last run; rewrote 1' in out, out
    assert minted not in text(path)


def test_a_run_that_reads_no_file_keeps_its_point():
    # A file a run does not read (nothing changed since the last start) keeps its point in the state.
    import hashlib
    d = SC + '/resume-kept'
    os.makedirs(d)
    path, state = d + '/t.jsonl', d + '-state.json'  # the state outside the scrubbed folder
    with open(path, 'w') as f:
        f.write(json.dumps({'text': 'line one'}) + '\n')
    time.sleep(2.5)  # the file's ctime is older than the next start less SLACK (2 s): the second run leaves it unread
    assert 'read 1 all files' in run(paths=d, state=state)
    point = [os.path.getsize(path), hashlib.sha256(open(path, 'rb').read()).hexdigest()]
    assert json.load(open(state))['points'] == {path: point}
    assert 'read 0 files changed since the last run' in run(paths=d, state=state)
    assert json.load(open(state))['points'] == {path: point}


# pi's and opencode's auth.json (PARTLY_ROTATING) hold API keys a person stored, and a login's tokens that the program
# mints again (MINTED_KEYS); this fixture's Claude Code .credentials.json and cursor auth.json (ROTATING, though the
# second is named like the PARTLY_ROTATING files) hold only minted tokens, in camelCase. main() in a subprocess, as
# test_a_resume_point_stops_at_the_size_taken_before_the_secrets_were_read runs it, with its secret sources pointed at
# made-up files beside the scrubbed folder `sess`. cursor/auth.json, named as the PARTLY_ROTATING file is, is written
# only by the test that refreshes it (a source with no file reads nothing).
LOGINS_RUN = """
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import claude_scrub as mod
d = sys.argv[2]
mod.SOURCES = {'structured': [d + '/auth.json', d + '/.credentials.json', d + '/cursor/auth.json']}
mod.PARTLY_ROTATING, mod.ROTATING = {d + '/auth.json'}, {d + '/.credentials.json', d + '/cursor/auth.json'}
mod.TARGETS, mod.STATE = [d + '/none'], d + '/none.json'  # nothing real is read or written
sys.argv = [sys.argv[1], '--paths', d + '/sess', '--workers', '1', '--state', d + '/state.json']
sys.exit(mod.main())
"""


def logins_folder(name, auth, claude_access, claude_refresh, lines):
    """A folder for the tests of the two login files: the two login files (write_logins) and sess/t.jsonl holding `lines`; returns the
    folder, the transcript's path, and a function that runs main() over it and gives (its output, the state's
    fingerprint, the pass record). Every value is made up."""
    d = SC + '/' + name
    os.makedirs(d + '/sess')
    write_logins(d, auth, claude_access, claude_refresh)
    path = d + '/sess/t.jsonl'
    with open(path, 'w') as f:
        f.write(''.join(json.dumps({'text': t}) + '\n' for t in lines))

    def go():
        p = subprocess.run([sys.executable, '-I', '-c', LOGINS_RUN, TOOL, d], capture_output=True, text=True,
                           timeout=60)  # a run takes about a second; 60 s only bounds a hang
        assert p.returncode == 0, (p.returncode, p.stdout, p.stderr[-2000:])
        return p.stdout, json.load(open(d + '/state.json'))['fingerprint'], pass_record(p.stdout)
    return d, path, go


def write_logins(d, auth, claude_access, claude_refresh):
    """pi's or opencode's auth.json holding `auth` (provider -> its entry, in the file's order), and Claude Code's
    .credentials.json."""
    with open(d + '/auth.json', 'w') as f:
        json.dump(auth, f)
    with open(d + '/.credentials.json', 'w') as f:
        json.dump({'claudeAiOauth': {'accessToken': claude_access, 'refreshToken': claude_refresh, 'expiresAt': 1}}, f)


def api(key):  # an API key as opencode stores it; pi's entry is {'type': 'api_key', 'key': ...}
    return {'type': 'api', 'key': key}


def oauth(access, refresh):  # a login, as pi and opencode store it
    return {'type': 'oauth', 'refresh': refresh, 'access': access, 'expires': 1}


def append_line(path, t):
    with open(path, 'a') as f:
        f.write(json.dumps({'text': t}) + '\n')


def test_a_key_stored_into_a_login_file_is_masked_in_a_grown_transcripts_old_lines():
    # A key pasted into a session, and stored into pi's or opencode's auth.json once the session's lines were read, is
    # hand-kept: storing it changes the fingerprint, and the next run is a key search that masks it in the transcript's
    # old lines, which an incremental run starts after. Changing it does the same.
    g = random.Random(61)  # a generator of its own: the suite's shared one keeps its sequence for the tests after
    key, pasted, pasted2, access, refresh, c_access, c_refresh = ('Zq' + r(26, rng=g) + '7' for _ in range(7))
    d, path, go = logins_folder('logins-static', {'gpu1': api(key), 'anthropic': oauth(access, refresh)}, c_access,
                                c_refresh, ['set up ' + pasted, 'and ' + pasted2, 'line three'])
    out, fp, rec = go()
    assert rec['full'] is True and pasted in text(path) and pasted2 in text(path), out  # neither is stored yet
    assert json.load(open(d + '/state.json'))['points'][path][0] == os.path.getsize(path)  # its lines are read
    write_logins(d, {'gpu1': api(key), 'vendor': api(pasted), 'anthropic': oauth(access, refresh)}, c_access,
                 c_refresh)  # the person stores it
    append_line(path, 'the session goes on')
    out, fp2, rec = go()
    assert fp2 != fp and rec['full'] is True and 'read 1 all files; rewrote 1' in out, out
    assert pasted not in text(path) and pasted2 in text(path) and 'the session goes on' in text(path)
    store = wm.store_of(path)
    assert rec['stored'] == {'logins-static/auth.json': {store: 1}} and rec['rotating'] == {}, rec
    write_logins(d, {'gpu1': api(key), 'vendor': api(pasted2), 'anthropic': oauth(access, refresh)}, c_access,
                 c_refresh)  # and changes it
    append_line(path, 'and on')
    out, fp3, rec = go()
    assert fp3 not in (fp, fp2) and rec['full'] is True and pasted2 not in text(path), out
    assert rec['stored'] == {'logins-static/auth.json': {store: 1}}, rec


def test_a_key_that_a_login_holds_too_is_hand_kept_whichever_entry_comes_first():
    # A login's `access` (as pi writes one); the same value stored as another provider's API key is hand-kept whichever
    # entry the file holds first (hand_kept reads every name a value is met under): storing both starts a key search
    # that masks the key in the transcript's old lines. Read by its first name alone, it was a minted token when the
    # login came first, and the old line kept it.
    g = random.Random(64)
    for order in ('login first', 'key first'):
        key, pasted, access, refresh, refresh2, c_access, c_refresh = ('Zq' + r(26, rng=g) + '7' for _ in range(7))
        name = 'logins-both-' + order.replace(' ', '-')
        d, path, go = logins_folder(name, {'gpu1': api(key), 'anthropic': oauth(access, refresh)}, c_access, c_refresh,
                                    ['set up ' + pasted, 'line two'])
        out, fp, rec = go()
        assert rec['full'] is True and pasted in text(path), (order, out)
        login, stored = ('openrouter', oauth(pasted, refresh2)), ('vendor', {'type': 'api_key', 'key': pasted})  # pi's
        auth = dict([('gpu1', api(key)), ('anthropic', oauth(access, refresh)),
                     *([login, stored] if order == 'login first' else [stored, login])])
        write_logins(d, auth, c_access, c_refresh)
        append_line(path, 'the session goes on')
        out, fp2, rec = go()
        assert fp2 != fp and rec['full'] is True and pasted not in text(path), (order, out)
        assert rec['stored'] == {name + '/auth.json': {wm.store_of(path): 1}} and rec['rotating'] == {}, (order, rec)


def test_a_hand_kept_key_beside_a_login_of_its_file_in_one_hit_is_on_the_record():
    # The base64 of the whole auth.json, as a CI secret holds it: one hit, with a key a person keeps and a login's tokens in
    # it. The record tells of the key (`stored`) beside the login (`rotating`), whichever entry the file holds first: with
    # the login's count alone nobody would know that the key got out.
    import base64
    g = random.Random(68)
    for order in ('login first', 'key first'):
        key, access, refresh, c_access, c_refresh = ('Zq' + r(26, rng=g) + '7' for _ in range(5))
        name = 'logins-one-hit-' + order.replace(' ', '-')
        entries = [('anthropic', oauth(access, refresh)), ('gpu1', api(key))]
        auth = dict(entries if order == 'login first' else entries[::-1])
        line = 'token=' + base64.b64encode(json.dumps(auth).encode()).decode()
        d, path, go = logins_folder(name, auth, c_access, c_refresh, [line])
        rec = go()[2]
        assert re.sub('-+]', ']', json.loads(text(path))['text']) == 'token=' + HEAD + 'key-value]', order
        label = name + '/auth.json'
        assert rec['rules'] == {'key-value': 1} and rec['stored'] == {label: {wm.store_of(path): 1}}, (order, rec)
        assert rec['rotating'] == {label: 1}, (order, rec)


def test_a_well_known_login_stored_into_a_login_file_is_masked_in_a_grown_transcripts_old_lines():
    # opencode's well-known login (`{"type": "wellknown", "key": <a variable's name>, "token": ...}`) keeps under
    # `token` what a command printed at the person's login, which no refresh mints again: hand-kept, so storing it after
    # a session quoted it starts a key search that masks it in the transcript's old lines.
    g = random.Random(65)
    key, token, access, refresh, c_access, c_refresh = ('Zq' + r(26, rng=g) + '7' for _ in range(6))
    d, path, go = logins_folder('logins-wellknown', {'gpu1': api(key), 'anthropic': oauth(access, refresh)}, c_access,
                                c_refresh, ['got ' + token, 'line two'])
    out, fp, rec = go()
    assert rec['full'] is True and token in text(path), out
    write_logins(d, {'gpu1': api(key), 'anthropic': oauth(access, refresh),
                     'https://opencode.example': {'type': 'wellknown', 'key': 'OPENCODE_TOKEN', 'token': token}},
                 c_access, c_refresh)
    append_line(path, 'the session goes on')
    out, fp2, rec = go()
    assert fp2 != fp and rec['full'] is True and token not in text(path), out
    assert rec['stored'] == {'logins-wellknown/auth.json': {wm.store_of(path): 1}}, rec


def test_a_refreshed_login_in_a_login_file_keeps_the_incremental_pass():
    # A refresh, which writes a new `access` and `refresh` into pi's or opencode's auth.json, leaves the fingerprint as
    # it was: the next run reads only what changed, and masks the new token in the line that quotes it (a `rotating`
    # hit). In `fixed`, every refresh would start a key search.
    g = random.Random(62)
    key, access, refresh, access2, refresh2, c_access, c_refresh = ('Zq' + r(26, rng=g) + '7' for _ in range(7))
    d, path, go = logins_folder('logins-refresh', {'gpu1': api(key), 'anthropic': oauth(access, refresh)}, c_access,
                                c_refresh, ['line one'])
    out, fp, rec = go()
    assert rec['full'] is True, out
    write_logins(d, {'gpu1': api(key), 'anthropic': oauth(access2, refresh2)}, c_access, c_refresh)
    append_line(path, 'login ' + access2)
    out, fp2, rec = go()
    assert fp2 == fp and rec['full'] is False and 'read 1 files changed since the last run; rewrote 1' in out, out
    assert access2 not in text(path) and rec['rotating'] == {'logins-refresh/auth.json': 1} and rec['stored'] == {}, rec


def test_a_login_file_whose_tokens_all_rotate_still_starts_no_key_search():
    # The by-key rule is only for the PARTLY_ROTATING files. Claude Code's .credentials.json names its tokens in
    # camelCase, which MINTED_KEYS doesn't hold: a ROTATING store's every value rotates, so a new token there leaves the
    # fingerprint as it was too.
    g = random.Random(63)
    key, access, refresh, c_access, c_refresh, c_access2, c_refresh2 = ('Zq' + r(26, rng=g) + '7' for _ in range(7))
    d, path, go = logins_folder('logins-claude', {'gpu1': api(key), 'anthropic': oauth(access, refresh)}, c_access,
                                c_refresh, ['line one'])
    out, fp, rec = go()
    assert rec['full'] is True, out
    write_logins(d, {'gpu1': api(key), 'anthropic': oauth(access, refresh)}, c_access2, c_refresh2)
    append_line(path, 'login ' + c_access2)
    out, fp2, rec = go()
    assert fp2 == fp and rec['full'] is False and 'read 1 files changed since the last run; rewrote 1' in out, out
    assert c_access2 not in text(path) and rec['rotating'] == {'logins-claude/.credentials.json': 1}, rec


def test_a_rotating_login_file_named_auth_json_keeps_the_incremental_pass():
    # The by-key rule goes by the PARTLY_ROTATING files' paths, not their name. cursor's login file is an auth.json too,
    # in ROTATING, and names its tokens in camelCase, which MINTED_KEYS doesn't hold: by the name, its every refresh
    # would start a key search.
    g = random.Random(66)
    key, access, refresh, c_access, c_refresh, u_access, u_refresh, u_access2, u_refresh2 = (
        'Zq' + r(26, rng=g) + '7' for _ in range(9))
    d, path, go = logins_folder('logins-cursor', {'gpu1': api(key), 'anthropic': oauth(access, refresh)}, c_access,
                                c_refresh, ['line one'])
    os.makedirs(d + '/cursor')

    def write_cursor(access_token, refresh_token):
        with open(d + '/cursor/auth.json', 'w') as f:
            json.dump({'accessToken': access_token, 'refreshToken': refresh_token}, f)
    write_cursor(u_access, u_refresh)
    out, fp, rec = go()
    assert rec['full'] is True, out
    write_cursor(u_access2, u_refresh2)
    append_line(path, 'login ' + u_access2)
    out, fp2, rec = go()
    assert fp2 == fp and rec['full'] is False and 'read 1 files changed since the last run; rewrote 1' in out, out
    assert u_access2 not in text(path) and rec['rotating'] == {'cursor/auth.json': 1} and rec['stored'] == {}, rec


def test_an_answer_keyed_by_a_question_about_encryption_is_masked():
    # Claude Code keeps an AskUserQuestion's answers and annotations keyed by the question's text, so the keep rule
    # (SKIP_KEY, meant for identifier keys) took a question holding "encrypted" or ending in "signature": the person's
    # answer, and its notes through the rule's recursion, was never masked by a run nor redacted by the hook. The rule
    # takes an identifier key only (ASCII letters, digits, `_`, `.`, `-`): such an answer is read, a question with a
    # space, a one-word one (`encrypted?`) and one in CJK text alike, while an identifier key's value (a signature,
    # encrypted reasoning, image data) is kept as before, by the hook and by a run. The hook leaves an AskUserQuestion's
    # own result as it is (ASK_TOOLS), so another tool's of that shape stands in for it there.
    qs = ('Should the workspace be encrypted?', 'Which key goes in the signature', 'encrypted?',
          '\u5de5\u4f5c\u533a\u8981encrypted\u5417\uff1f', '\u9009\u54ea\u4e2asignature')
    answers = {q: 'ghp_' + r(36) for q in qs}
    notes = {q: 'ghp_' + r(36) for q in qs}
    kept_tok = 'ghp_' + r(36)
    resp = {'questions': [{'question': q, 'header': 'Workspace', 'multiSelect': False,
                           'options': [{'label': 'Yes', 'description': 'the usual'}, {'label': 'No', 'description': 'x'}]}
                          for q in qs],
            'answers': answers,
            'annotations': {q: {'notes': 'use ' + notes[q], 'preview': 'Yes'} for q in qs}}
    assert hook({'hook_event_name': 'PostToolUse', 'tool_name': 'AskUserQuestion', 'tool_response': resp}) is None
    got = hook({'hook_event_name': 'PostToolUse', 'tool_name': 'mcp__forms__ask',
                'tool_input': {'questions': resp['questions']}, 'tool_response': resp})
    assert got, 'the hook redacted no answer'
    new = got['hookSpecificOutput']['updatedToolOutput']
    shown = [q for q in qs if answers[q] in json.dumps(new) or notes[q] in json.dumps(new)]
    assert not shown and list(new['answers']) == list(qs), ('the hook left an answer or a note', shown)
    assert list(new['annotations']) == list(qs) and new['annotations'][qs[0]]['preview'] == 'Yes', new
    # The hook keeps an identifier key's value as before, whatever it holds: every key the rule is for, and keys with
    # the class's `-` and `.`
    ids = {'signature': {'inner': ['x ' + kept_tok]}, 'thinkingSignature': kept_tok, 'thoughtSignature': kept_tok,
           'apiSignature': kept_tok, 'encrypted_content': kept_tok, 'reasoningEncryptedContent': kept_tok,
           'encrypted_token': kept_tok, 'base64': kept_tok, 'x-signature': kept_tok, 'a.signature': kept_tok,
           'source': {'type': 'image', 'media_type': 'image/png', 'data': kept_tok}}
    assert hook({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_response': ids}) is None, \
        'the hook redacted a value under an identifier key'
    # A run: the line as Claude Code writes it, with an identifier key's value beside the answers
    d = SC + '/answers'
    os.makedirs(d)
    line = {'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'tool_result', 'tool_use_id': 't1', 'content': 'User has answered your questions.'}]},
            'toolUseResult': resp, 'reasoning': ids}
    with open(d + '/s.jsonl', 'w') as f:
        f.write(json.dumps(line) + '\n')
    subprocess.run([*CMD, '--paths', d, '--workers', '1'], capture_output=True, check=True)
    got = json.loads(open(d + '/s.jsonl').read())
    shown = [q for q in qs if answers[q] in json.dumps(got) or notes[q] in json.dumps(got)]
    assert not shown, ('a run left an answer or a note', shown)
    assert list(got['toolUseResult']['answers']) == list(qs) and got['reasoning'] == ids, got
    # Linear time on a long key, in the module's ratio style: a key of 10n characters against one of n, timed before and
    # after it (the slower of the two, and at least 1 ms, too short to time below); linear is 10x, 30x is the bound. n
    # is 10,000 first, where a quadratic rule fails by name in under a minute (the rule without its `\A`: 0.44 to 0.49 s
    # of CPU at 10,000 characters, 43 to 50.5 s at 100,000, 97x to 103x), then a million, where it would run for hours
    # before failing. Each key is an identifier that every choice reads to its end and misses (`signatur` and `encrypte`
    # repeated), or one that the class refuses at its last character (`?`, a space): 9 and 90 ms of CPU at a million and
    # 10 million, 6 and 61 ms refused (best of 3).
    for unit, tail in (('signatur', ''), ('encrypte', ''), ('encrypte', '?'), ('signatur', ' ')):
        def cpu(n):
            k = unit * (n // len(unit)) + tail
            t0 = time.process_time()
            assert wm.SKIP_KEY.search(k) is None, (unit, tail)
            return time.process_time() - t0
        for n in (10_000, 1_000_000):
            first = cpu(n)
            took = cpu(10 * n)
            slower = max(first, cpu(n), 1e-3)
            assert took < 30 * slower, (unit, tail, f'{10 * n:,} characters took {took:.3f} s of CPU, '
                                                    f'{took / slower:.0f}x {n:,} ({slower:.4f} s)')


def test_the_edit_guard_knows_every_marker_the_hook_writes():
    # A key file named with characters MARKER's label does not hold (a space, brackets, `@`, `+`): the hook wrote the name
    # into its marker as it was, and the edit guard let that marker be written back over the key
    d = SC + '/odd-names'
    os.makedirs(d + '/keys')
    rng = random.Random(6)  # its own draws: the later tests' values stay as they were
    names = {'my key.txt': 'my_key.txt', 'key (1).txt': 'key__1_.txt', 'me@host.key': 'me_host.key', 'a+b': 'a_b'}
    values = {n: 'Zq' + r(20, rng=rng) + '7' for n in names}
    for name, v in values.items():
        with open(f'{d}/keys/{name}', 'w') as f:
            f.write(v + '\n')
    real = under_test.SOURCES, under_test.KNOWN, under_test.RULES, sys.stdin, sys.stdout

    def hook_says(event):
        sys.stdin, sys.stdout = as_stdin(event), io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
        under_test.hook()
        sys.stdout.flush()
        return json.loads(sys.stdout.buffer.getvalue() or b'{}').get('hookSpecificOutput', {})
    try:
        under_test.SOURCES = {'bare': [d + '/keys/**']}
        for name, v in values.items():
            got = hook_says({'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_response': {'stdout': 'k ' + v}})
            shown = got['updatedToolOutput']['stdout']
            assert shown == 'k ' + HEAD + 'known:keys/' + names[name] + ']', (name, shown)
            got = hook_says({'hook_event_name': 'PreToolUse', 'tool_name': 'Write',
                             'tool_input': {'file_path': f'{d}/keys/{name}', 'content': shown}})
            assert got.get('permissionDecision') == 'deny', (name, shown, got)
    finally:
        under_test.SOURCES, under_test.KNOWN, under_test.RULES, sys.stdin, sys.stdout = real


def ways(seq, words, width):
    """What a parsed pattern's matches can look like, for the search of a word that is in every one: a list of ways, each
    True (it holds one of words) or its cells: a set of characters (one of them stands there) or None (any text). A way
    keeps its first and last width - 1 cells, all that a word across its edge can touch."""
    from re import _constants as c
    out = [()]
    for op, arg in seq:
        if op is c.LITERAL:
            item = [({chr(arg)},)]
        elif op is c.IN and all(o is c.LITERAL for o, _ in arg):  # a small one is a way each: `[_-]` in `api[_-]?key`
            chars = [chr(x) for _, x in arg]
            item = [({x},) for x in chars] if len(chars) < 4 else [(set(chars),)]
        elif op is c.BRANCH:
            item = [w for alt in arg[1] for w in ways(alt, words, width)]
        elif op is c.SUBPATTERN:
            item = ways(arg[3], words, width)
        elif op is c.ATOMIC_GROUP:
            item = ways(arg, words, width)
        elif op in (c.MAX_REPEAT, c.MIN_REPEAT, c.POSSESSIVE_REPEAT):
            low, high, body = arg
            item = ways(list(body) * min(low, width), words, width) if low else [()]
            item = item + ways(body, words, width) if high == 1 and not low else item if low == high else [w if w is True else (*w, None) for w in item]
        elif op is c.ASSERT and arg[0] == 1:  # a lookahead's text is in the text too, though maybe past the match
            item = [True] if all(w is True for w in ways(arg[1], words, width)) else [()]
        elif op in (c.ASSERT, c.ASSERT_NOT, c.AT):
            item = [()]
        else:
            item = [(None,)]
        new = {}
        for a in out:
            for b in item:
                w = True if a is True or b is True else a + b
                if w is not True and any(all(cell and cell <= {ch} for cell, ch in zip(w[i:i + len(x)], x))
                                         for x in words for i in range(len(w) - len(x) + 1)):
                    w = True
                if w is not True and len(w) > 2 * width:
                    w = w[:width] + (None,) + w[-width:]
                new[w if w is True else tuple(cell and frozenset(cell) for cell in w)] = w
        out = list(new.values())
        if out == [True]:  # whatever comes after
            break
    return out


def test_no_match_of_a_rule_lacks_all_its_words():
    # A text that holds none of a rule's words (RULE_WORDS) is not searched for it, so each match must hold one. Shown
    # from the patterns' own parse, for every text at once, not for samples. A case-blind rule's words are looked for in
    # the folded text, where each letter it takes is the ASCII one.
    from re import _parser
    patterns = [(n, p) for n, p in under_test.TOKEN_RULES] + [(n, p) for n, p, _ in under_test.VALUE_RULES]
    assert set(under_test.RULE_WORDS) == {n for n, _ in patterns} - {'github-token', 'nextcloud-app-password'}
    assert not any('(?i' in p for _, p in under_test.TOKEN_RULES)  # blob_hits and key_shaped give a text as its folded one
    assert not any(re.search(r'\(\?[a-hj-z]+i', p) for _, p in patterns)  # `(?i` is the one case-blind form Rule looks for
    for name, pattern in patterns + [('mirror', under_test.MIRROR)]:
        words = under_test.RULE_WORDS.get(name) or under_test.MIRROR_TRIGGERS if name != 'github-token' else ()
        if name in ('github-token', 'nextcloud-app-password'):
            continue
        if name == 'mirror':  # it reads the text reversed
            words = tuple(w[::-1] for w in words)
        assert all(w == w.lower() for w in words) or '(?i' not in pattern, name
        left = [w for w in ways(_parser.parse(pattern), words, max(map(len, words))) if w is not True]
        assert not left, (name, left[:3])
        # and no word is there for nothing: without it `ways`, which errs towards "not proven", can't show that every
        # match holds one (of the private-key rule, its starts are asked: the chain after them can look like anything)
        starts = '|'.join((under_test.PEM_HEAD, under_test.PGP_HEAD, under_test.MAGIC, under_test.DER))
        for w in words if len(words) > 1 else ():
            rest = tuple(x for x in words if x != w)
            asked = _parser.parse(starts if name == 'private-key' else pattern)
            assert any(x is not True for x in ways(asked, rest, max(map(len, words)))), (name, w)
    # the letters outside ASCII that a case-blind pattern takes for one of ASCII: folded writes each as that one
    for letter in string.ascii_lowercase:
        rx = re.compile('(?i:%s)' % letter)
        taken = [chr(c) for c in range(0x110000) if rx.fullmatch(chr(c))]
        assert all(under_test.folded(x) == letter for x in taken) and len(taken) >= 2, (letter, taken)
    under_test.KNOWN, under_test.RULES = {}, under_test.compile_rules({})
    for name in ('password', 'pas\u017fword', 'PA\u017f\u017fWORD', 'to\u212aen', 'api_\u212aey', 'coo\u212a\u0131e', 'COO\u212a\u0130E'):
        v = 'Zq' + 'x7' * 8
        assert under_test.redact(f'{name}={v} x', under_test.Stats()) == f'{name}={HEAD}key-value] x', name


def test_a_text_that_can_match_no_rule_compiles_none():
    # The hook is a new process a call, so each compile is paid at every tool result. On a plain text only the two rules
    # with no words are compiled, on one with a rule's word that rule's too, and of the stored values only those the
    # text may hold.
    rng = random.Random(30)
    values = ['Zq' + r(30, rng=rng) + '7' for _ in range(50)] + ['sk-madeup-' + r(40, rng=rng) for _ in range(5)]
    under_test.KNOWN = {v: 'keys/k' for v in values}

    def compiled(text):
        under_test.RULES = under_test.compile_rules(under_test.KNOWN)
        under_test.values_regex.cache_clear(), under_test.pieces_matcher.cache_clear()
        out = under_test.redact(text, under_test.Stats())
        n = under_test.values_regex.cache_info().misses, under_test.pieces_matcher.cache_info().misses
        return out, {name for name, rule, *_ in under_test.RULES if isinstance(rule, under_test.Rule) and rule.rx}, n
    always, plain = {'github-token', 'nextcloud-app-password'}, 'def step(path, rows=None):  # reads the next part\n' * 40
    under_test.MIRROR_RULE.rx = None
    assert compiled(plain) == (plain, always, (0, 0)) and under_test.MIRROR_RULE.rx is None
    assert compiled(plain + 'see https://example.org')[1:] == (always | {'url-password'}, (0, 0))
    out, rules, n = compiled(plain + 'the key is ' + values[7] + '\n' + plain)
    # `cli-flag`: the second round's window has `-----` around it; `key-value`: a random value can hold a `pw`
    assert out == plain + 'the key is ' + HEAD + 'known:keys/k]\n' + plain and n == (1, 1), n
    assert rules <= always | {'cli-flag', 'key-value'}, rules
    under_test.KNOWN, under_test.RULES = {}, under_test.compile_rules({})


def test_a_hook_call_imports_only_what_it_needs():
    # Each import is paid at every tool result; these are for the hourly run, for `check` and for a value that needs one
    # (hashlib, argparse and multiprocessing, shlex and urllib.parse). A whole call: a key file read, a result masked.
    d = SC + '/hook-imports'
    os.makedirs(d)
    value = 'Zq' + 'x7' * 12
    with open(d + '/keys', 'w') as f:
        f.write(value + '\n')
    code = ('import io, sys; sys.path.insert(0, sys.argv[1]); import claude_scrub\n'
            'claude_scrub.SOURCES, sys.stdin = {"bare": [sys.argv[2]]}, io.TextIOWrapper(io.BytesIO(sys.argv[3].encode()))\n'
            'claude_scrub.hook()\n'
            'print([m for m in ("argparse", "hashlib", "multiprocessing", "shlex", "urllib.parse") if m in sys.modules])')
    event = json.dumps({'hook_event_name': 'PostToolUse', 'tool_response': {'stdout': 'said ' + value}})
    p = subprocess.run([sys.executable, '-IS', '-c', code, os.path.dirname(os.path.abspath(TOOL)), d + '/keys', event],
                       capture_output=True, text=True)
    answer, imported = p.stdout.splitlines() or ['', p.stderr]
    assert HEAD + 'known:hook-imports/keys]' in answer and imported == '[]', p.stdout + p.stderr


def test_a_yaml_list_and_a_percent_value_are_read_by_the_line_reader():
    # The line reader reads a line only when it can hold a secret's name or a list goes on: a list's items past a
    # comment and up to its end, a value after `=` as after `:`, and a value's %XX read too.
    d, rng = SC + '/lines', random.Random(31)
    os.makedirs(d)
    k = ['Zq' + r(20, rng=rng) + '7' for _ in range(6)]
    with open(d + '/c.yml', 'w') as f:
        f.write(f'name: x\napi_keys:\n  - {k[0]}\n# note\n  - "{k[1]}"\nother:\n  - {k[2]}\ntoken={k[3]}%2B\n'
                f'api_keys:\nplain words\n  - {k[4]}\npw: {k[5]}\n')
    real = under_test.SOURCES
    try:
        under_test.SOURCES = {'structured': [d + '/c.yml']}
        assert set(under_test.harvest([])[0]) == {k[0], k[1], k[3] + '%2B', k[3] + '+', k[5]}
    finally:
        under_test.SOURCES = real


def test_the_rules_compiled_for_a_text_find_what_all_of_them_find():
    # The same hits, in the same order, as with every rule and every stored value compiled: over made-up texts of
    # values, cut and encoded and glued, tokens and names.
    import base64, urllib.parse
    rng = random.Random(3030)
    b64u = alnum + '-_'

    class Always:
        def __init__(self, matcher):
            self.matcher = matcher

        def on(self, text, low):
            return self.matcher
    values = ([r(n, b64u, rng=rng) for n in (9, 12, 20, 24, 32, 40, 43, 51, 64, 86) for _ in range(4)]
              + [r(rng.randrange(8, 20), alnum + string.punctuation, rng=rng) for _ in range(20)]
              + ['-'.join(r(9, rng=rng)) for _ in range(4)] + ['--__--..~~//', 'Pässwörd-Grüße-2024', 'correct horse battery 9']
              + ['sk-madeup-' + r(40, rng=rng) for _ in range(3)] + ['API_TOKEN=' + r(30, rng=rng), '$2b$12$' + r(53, rng=rng)])
    values += [v[:12] for v in values[20:26]] + [v + '=' for v in values[26:30]]
    under_test.KNOWN = {v: 'keys/k' for v in values}
    sets, under_test.VALUE_SETS = under_test.VALUE_SETS, 10**9  # each set's own pattern: the next test has the other
    lazy = under_test.compile_rules(under_test.KNOWN)
    pieces = under_test.piece_rule(under_test.KNOWN)
    cores = [c for v in values for c in under_test.cores(v)]
    every = [('known', Always(re.compile(under_test.trie_regex([*under_test.KNOWN, *cores]))), 0, None),
             (under_test.PIECE_RULE, Always((re.compile(pieces[0]), re.compile(pieces[1])) + pieces[2:]), 0, None)]
    every += [(n, Always(re.compile(p)), 0, None) for n, p in under_test.TOKEN_RULES]
    every += [(n, Always(re.compile(p)), 1, c) for n, p, c in under_test.VALUE_RULES]
    tokens = ['gh' + 'p_' + r(36, rng=rng), 'sk-' + r(48, rng=rng), 'AIza' + r(35, rng=rng), 'hf' + '_' + r(34, rng=rng),
              '$6$' + r(16, rng=rng) + '$' + r(86, rng=rng), 'MIIEvQIBADAN' + 'BgkqhkiG9w0BAQEF' + r(200, alnum + '+/', rng=rng)]
    forms = (lambda v: v, lambda v: json.dumps(v)[1:-1], lambda v: urllib.parse.quote(v, safe=''), lambda v: repr(v)[1:-1],
             lambda v: v[:rng.randrange(8, max(9, len(v)))], lambda v: v[-rng.randrange(8, max(9, len(v))):],
             lambda v: base64.b64encode(rng.choice(('', 'x', 'xy')).encode() + v.encode()).decode(),
             lambda v: rng.choice(('password=', 'TOKEN: ', 'https://u:', 'Bearer ', '--api-key ', 'mysql -p')) + v)
    hits = 0
    for _ in range(3000):
        t = ''.join(rng.choice(('', ' ', '\n', '"', '...', 'x', 'said ')) + rng.choice(forms)(rng.choice(values + tokens))
                    + rng.choice(('', ' ', '\n', '"', '...', 'x', '@h')) for _ in range(rng.randrange(1, 5)))
        under_test.RULES = every
        want = under_test.raw_hits(t)
        under_test.RULES = lazy
        assert under_test.raw_hits(t) == want, t
        hits += len(want)
    assert hits > 5000, hits
    under_test.VALUE_SETS = sets
    under_test.KNOWN, under_test.RULES = {}, under_test.compile_rules({})


def test_texts_of_many_sets_of_stored_values_take_the_one_pattern_of_all():
    # A pattern is compiled for each set of stored values that a text may hold. With key files of ordinary words nearly
    # every text had a set of its own, and 3,000 texts took 15 s of patterns, of the hook's 30. Past VALUE_SETS sets a new
    # one takes the pattern of all, in both matchers, with the hits of every value compiled: whole values, cut pieces,
    # base64, none. A set that has its pattern keeps it, or a long run whose sets come back would get slower.
    import base64
    rng = random.Random(3131)
    words = [''.join(rng.choice(string.ascii_lowercase) for _ in range(9)) for _ in range(40)]
    keys = ['Zq' + r(40, rng=rng) + '7' for _ in range(20)]
    values = [' '.join(rng.sample(words, 3)) for _ in range(30)] + keys
    under_test.KNOWN = {v: 'keys/k' for v in values}
    pieces = under_test.piece_rule(under_test.KNOWN)
    cores = [c for v in values for c in under_test.cores(v)]

    class Always:
        def __init__(self, matcher):
            self.matcher = matcher

        def on(self, text, low):
            return self.matcher
    every = [('known', Always(re.compile(under_test.trie_regex([*values, *cores]))), 0, None),
             (under_test.PIECE_RULE, Always((re.compile(pieces[0]), re.compile(pieces[1])) + pieces[2:]), 0, None)]
    sets, under_test.VALUE_SETS = under_test.VALUE_SETS, 12  # the switch, well within the 200 texts
    lazy = under_test.compile_rules(under_test.KNOWN)[:2]  # the two rules of the stored values
    under_test.values_regex.cache_clear(), under_test.pieces_matcher.cache_clear()
    holds = (lambda: '', lambda: rng.choice(values), lambda: rng.choice(keys)[:rng.randrange(8, 30)] + '...',
             lambda: '...' + rng.choice(keys)[-rng.randrange(8, 30):],
             lambda: base64.b64encode(('u:' + rng.choice(keys)).encode()).decode())
    hits, first = 0, None
    for i in range(200):
        t = ' '.join(rng.sample(words, 8)) + '\n' + holds[i % len(holds)]()  # its words: a set of its own
        first = first or t
        under_test.RULES = every
        want = under_test.raw_hits(t)
        under_test.RULES = lazy
        assert under_test.raw_hits(t) == want, t
        hits += len(want)
    assert hits > 100, hits
    n = under_test.values_regex.cache_info().misses, under_test.pieces_matcher.cache_info().misses
    assert n == (13, 13), n  # 12 sets' patterns and the one of all; the lines of words take none of the pieces' places
    assert not any(' ' in v for vs in lazy[1][1].runs.values() for v in vs)
    known = lazy[0][1]
    assert known.on(first, first) is not under_test.values_regex(known.every)
    under_test.VALUE_SETS = sets
    under_test.KNOWN, under_test.RULES = {}, under_test.compile_rules({})


for test in (test_a_key_stored_into_a_login_file_is_masked_in_a_grown_transcripts_old_lines,
             test_no_match_of_a_rule_lacks_all_its_words, test_a_text_that_can_match_no_rule_compiles_none,
             test_the_rules_compiled_for_a_text_find_what_all_of_them_find,
             test_texts_of_many_sets_of_stored_values_take_the_one_pattern_of_all, test_a_hook_call_imports_only_what_it_needs,
             test_a_yaml_list_and_a_percent_value_are_read_by_the_line_reader,
             test_a_key_that_a_login_holds_too_is_hand_kept_whichever_entry_comes_first,
             test_a_hand_kept_key_beside_a_login_of_its_file_in_one_hit_is_on_the_record,
             test_a_well_known_login_stored_into_a_login_file_is_masked_in_a_grown_transcripts_old_lines,
             test_a_refreshed_login_in_a_login_file_keeps_the_incremental_pass,
             test_a_login_file_whose_tokens_all_rotate_still_starts_no_key_search,
             test_a_rotating_login_file_named_auth_json_keeps_the_incremental_pass,
             test_a_grown_jsonl_is_read_from_where_the_last_scan_ended,
             test_a_run_reads_a_grown_jsonl_from_its_point_and_a_changed_one_whole,
             test_a_resume_point_stops_at_the_size_taken_before_the_secrets_were_read,
             test_a_run_that_reads_no_file_keeps_its_point,
             test_the_summary_line_gives_the_stored_values_count, test_a_list_of_aws_key_ids_is_hidden, test_an_equal_width_token_list_is_no_blob, test_a_worker_dying_while_files_go_in_ends_the_run, test_a_tail_cut_of_a_second_stored_key_is_hidden, test_the_tree_goes_on_any_exit, test_a_token_line_after_file_data_is_hidden, test_a_file_over_1_gb_that_is_read_whole_is_named_before_it_is_read, test_a_big_jsonl_costs_its_longest_line, test_a_dead_worker_ends_the_run, test_a_long_escaped_line_with_a_hit_costs_little_memory, test_a_failed_save_leaves_no_temporary_and_a_run_globs_only_its_target, test_no_mask_where_the_lease_holds_back_too_little, test_wrapped_base64_is_a_blob, test_an_error_under_the_lease_counts_what_is_on_disk, test_a_short_write_puts_the_bytes_back, test_the_state_is_written_durably, test_a_secret_glued_onto_file_data_is_found, test_a_stored_keys_base64_is_masked_by_value, test_a_basic_login_without_a_digit_is_masked, test_a_failed_write_counts_what_reached_the_disk, test_a_scrub_tmp_name_is_an_ordinary_file, test_a_json_file_read_mid_rewrite_waits, test_the_pool_fills_the_machine, test_a_blob_is_base64_end_to_end, test_a_busy_run_counts_what_it_wrote, test_another_name_for_a_secret_file_is_never_written, test_a_line_written_in_pieces_ends_the_scan, test_mask_format, test_masks_keep_json, test_hook_identical, test_colour_split_value_in_jsonl,
             test_the_pass_record_names_a_stored_secret_by_label_and_store,
             test_the_pass_record_names_a_stored_secret_inside_a_wider_hit,
             test_the_pass_record_counts_a_rotating_login_apart_and_names_an_unread_source,
             test_the_pass_record_counts_a_stored_secret_in_an_opencode_database,
             test_a_database_named_from_inside_its_folder_counts_under_its_store,
             test_the_pass_record_keeps_a_stored_secret_masked_before_a_database_step_failed,
             test_a_database_whose_masks_are_written_counts_among_the_files_rewritten_whatever_fails_after,
             test_a_database_whose_scan_raises_is_unread_and_names_its_store,
             test_a_value_under_a_secrets_name_in_an_object_is_what_the_pair_as_text_is,
             test_a_token_that_is_an_objects_key_is_masked_and_a_records_field_keeps_its_name,
             test_a_misaligned_json_map_writes_nothing, test_writer_interleavings, test_lease_rules, test_last_line_rules, test_held_now,
             test_rewritten_since_scan, test_inode_times_links, test_no_rematch, test_dry_run_same_output,
             test_mask_writes_little, test_race_strict,
             test_the_edit_guard_knows_every_marker_the_hook_writes,
             # last: its draws leave the earlier tests' values as they were
             test_an_answer_keyed_by_a_question_about_encryption_is_masked):
    t0 = time.perf_counter()
    test()
    print(f'{test.__name__} ok ({time.perf_counter() - t0:.1f} s)')
print('ALL OK')

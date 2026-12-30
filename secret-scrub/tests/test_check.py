#!/usr/bin/env python3
"""Fixture test for `claude-scrub check`: it reports what a run would mask, by file and line, never a value or
the text around one, writes nothing, and exits 0, 1 or 3. Every secret here is made up, from a random generator with a
fixed seed (the same values on every run); the real stores are never touched (every run points SOURCES at nothing, as
isolated.py does)."""
import atexit, base64, json, os, random, re, shutil, signal, string, subprocess, sys, tempfile, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import keygen

TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'bin', 'claude_scrub.py')
T = os.path.realpath(tempfile.mkdtemp(prefix='claude-scrub-check-'))
atexit.register(shutil.rmtree, T, True)  # on any exit; SIGTERM and SIGINT become SystemExit so atexit runs then too
for _sig in (signal.SIGTERM, signal.SIGINT):
    signal.signal(_sig, lambda sig, frame: sys.exit(128 + sig))
CMD = [sys.executable, '-I', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'isolated.py'), TOOL]
HOME = T + '/home'  # the runs' HOME: isolated.py puts the default state under it, so a state a run saved lands here
os.makedirs(HOME)
ROOT = os.geteuid() == 0  # whose reads a mode of 000 does not stop
rnd = random.Random(14)
alnum = string.ascii_letters + string.digits


RANDOM = []  # every random part made: no 8 characters of one may show in a check's output


def r(n, chars=alnum):
    RANDOM.append(''.join(rnd.choice(chars) for _ in range(n)))
    return RANDOM[-1]


def mixed(n=16):  # letters and digits, so the password rules take it
    return 'Zq' + r(n - 3) + '7'


ghp = 'ghp_' + r(36)
ant = 'sk-ant-api03-' + r(80, alnum + '_-')
gkey = 'AIza' + r(35)
orkey = 'sk-or-v1-' + r(64, '0123456789abcdef')
pw, pw2, pw3 = mixed(), mixed(18), mixed(14)
known = 'Kv' + r(20) + '9'  # a value only the secret file names
known2 = 'plain words ' + r(8)  # a stored secret no rule's shape could find
pem_body = [r(64, alnum + '+/') for _ in range(4)]
pem = '-----BEGIN OPENSSH PRIVATE KEY-----\n' + '\n'.join(pem_body) + '\n-----END OPENSSH PRIVATE KEY-----'
LEFT = 'leftofthesecret'  # a plain word right before a hit: the dry run's sample shows it, a check never does
PLANTED = [ghp, ant, gkey, orkey, pw, pw2, pw3, known, known2, LEFT] + pem_body
SECRETS = T + '/sec/known.txt'  # its label: sec/known.txt
os.makedirs(T + '/sec')
with open(SECRETS, 'w') as f:
    f.write(known + '\n' + known2 + '\n')
LABEL = 'known:sec/known.txt'


# A run with part of the module replaced (patch: Python run after the import, with `mod` the module), as isolated.py
# runs it otherwise: every secret source pointed at nothing.
DRIVER = """
import os, signal, sys
sys.dont_write_bytecode = True
tool, *args = sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.abspath(tool)))
import claude_scrub as mod
mod.SOURCES = {}
%s
sys.argv = [tool] + args
sys.exit(mod.run())
"""


def run_tool(*args, patch=None, cwd=None):
    # 300 s: a check of these trees takes a few seconds; the bound only ends a hang (a FIFO read for ever)
    cmd = [sys.executable, '-I', '-c', DRIVER % patch, TOOL] if patch else CMD
    p = subprocess.run([*cmd, *args], capture_output=True, text=True, env={**os.environ, 'HOME': HOME}, timeout=300,
                       cwd=cwd)
    if args[:1] == ('check',):
        out = p.stdout + '\n' + p.stderr
        for v in PLANTED:  # never a value, never the text left of one: on every check, whatever it was asked
            assert v not in out, (args, 'printed a planted value or the text before one')
        for v in RANDOM:  # nor any 8 characters of a value's random part
            assert not any(v[i:i + 8] in out for i in range(len(v) - 7)), (args, 'printed a part of a planted value')
    return p


def check(*args, secret_files=(SECRETS,), cwd=None):
    """(exit status, {path: (hits, [lines], {rule: count})}, {name: why not read}, summary line), run in cwd."""
    cmd = ['check', *args, '--workers', '2']
    for s in secret_files:
        cmd += ['--secret-file', s]
    p = run_tool(*cmd, cwd=cwd)
    assert p.returncode in (0, 1, 3) and not p.stderr, (p.returncode, p.stdout, p.stderr)
    out = p.stdout.splitlines()
    assert out and out[-1].startswith('claude-scrub check: '), p.stdout
    assert len(set(out)) == len(out), ('a line printed twice', p.stdout)  # the dicts below would hide it
    assert 'claude-scrub pass:' not in p.stdout  # no pass record: a check is no pass of the stores
    hits, unread = {}, {}
    for line in out[:-1]:
        m = re.fullmatch(r'(.*): ([0-9]+) hits? on lines? ([0-9, ]+) \((.*)\)', line)
        if m:
            rules = {k: int(c) for k, c in (x.rsplit(' ', 1) for x in m[4].split(', '))}
            hits[m[1]] = (int(m[2]), [int(x) for x in m[3].split(', ')], rules)
            continue
        m = re.fullmatch(r'(.*): not read: (.*)', line)
        assert m, (line, p.stdout)
        unread[m[1]] = m[2]
    return p.returncode, hits, unread, out[-1]


def tree_state(d):
    return {os.path.join(dp, n): (open(os.path.join(dp, n), 'rb').read(), os.lstat(os.path.join(dp, n)).st_mtime_ns)
            for dp, _, ns in os.walk(d) for n in ns if os.path.isfile(os.path.join(dp, n))}


def section(out, name):
    """A dry run's `== name` section: its lines (each indented 3 spaces), stripped."""
    lines = out.split('\n== ' + name + '\n', 1)[1].splitlines()
    return [ln.strip() for ln in lines[:next((i for i, ln in enumerate(lines) if not ln.startswith('   ')), len(lines))]]


def mixed_tree(d):
    """Token shapes, stored values from the secret file, password assignments, a key block over six lines, a .json
    and a .jsonl file, a clean file. Every secret is 12 bytes or more, so each mask a run writes starts with its head
    and can be found by it."""
    os.makedirs(d + '/sub')
    with open(d + '/notes.txt', 'w') as f:
        f.write('\n'.join([
            'nothing here',                        # 1
            f'export GITHUB_TOKEN={ghp}',          # 2
            '',                                    # 3
            f'{LEFT} password: {pw}',              # 4
            f'said {known} and {gkey} on one line',  # 5: two hits
            'plain',                               # 6
            'see below',                           # 7
            pem,                                   # 8 to 13: one hit, from its BEGIN line
            f'last line {known2}',                 # 14, with no newline after it
        ]))
    with open(d + '/sub/sess.jsonl', 'w') as f:
        for o in [{'type': 'user', 'message': {'content': 'hello'}},
                  {'type': 'user', 'message': {'content': f'key is {gkey}\nand more'}},
                  {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'fine'}]}},
                  {'type': 'user', 'message': {'content': f'stored {known} and password={pw2}'}},
                  {'type': 'tool', 'content': json.dumps({'inner': f'Authorization: Bearer {orkey}'})}]:
            f.write(json.dumps(o) + '\n')
    with open(d + '/conf.json', 'w') as f:  # lines 6, 8 and 10 hold a hit each (indent 2)
        json.dump({'name': 'x', 'nested': {'list': ['a', f'token: {ant}'], 'db': f'postgres://u:{pw3}@db/x'},
                   'note': f'line one\nline two {known2}'}, f, indent=2)
    with open(d + '/clean.txt', 'w') as f:
        f.write('nothing secret here\nat all\n')


def test_check_never_prints_a_value_or_its_context():
    # The output may land in a transcript or a log: rule names, a stored value's label, file names and line numbers,
    # and nothing a value or the text around one could show (run_tool asserts that on every run).
    d = T + '/novalue'
    mixed_tree(d)
    code, hits, unread, _ = check(d)
    assert code == 1 and not unread, (code, unread)
    assert hits[d + '/notes.txt'][2] == {'github-token': 1, 'key-value': 1, LABEL: 2, 'google-api-key': 1,
                                         'private-key': 1}, hits[d + '/notes.txt']


def test_check_reports_what_a_dry_run_would_mask():
    # For each regular file it reads, check reports what `--dry-run` over the same paths would mask there. It differs
    # from such a run in four ways, none of them on this tree: a secret source among the paths, which a run passes over
    # and a check reads and reports (a test of its own); the copies for /rewind, the same (test_lists.py); a value a run
    # keeps in JSON (a signature, encrypted reasoning, image data), which a check reads too (a test of its own);
    # opencode.db and its -wal, -shm and -journal, which a run reads through SQLite and a check, as binary, does not
    # read. Pinned three ways: the lines are
    # where a real run's masks start (found by their head in the masked copy, each one's line counted in the original
    # bytes); each file's hits are the dry run's `top files` count; the hits by rule are the dry run's `rules` and
    # `known-value hits by source`.
    d = T + '/eq'
    mixed_tree(d)
    before = tree_state(d)
    code, hits, unread, summary = check(d)
    assert code == 1 and not unread, (code, unread)
    assert tree_state(d) == before  # nothing written: no byte, no mtime
    assert not os.listdir(HOME), 'a check saved a state'
    assert re.fullmatch(r'claude-scrub check: read 4 files; 13 hits in 3 files; 0 not read; known values: [1-9][0-9]*',
                        summary), summary

    shutil.copytree(d, T + '/eq-run')
    p = run_tool('--paths', T + '/eq-run', '--secret-file', SECRETS, '--workers', '2')
    assert p.returncode == 0, p.stdout + p.stderr
    want = {}
    for path in before:
        raw, masked = before[path][0], open(T + '/eq-run' + path[len(d):], 'rb').read()
        starts = [m.start() for m in re.finditer(re.escape(b'[REDACTED:'), masked)]
        if starts:
            want[path] = (len(starts), sorted({raw.count(b'\n', 0, s) + 1 for s in starts}))
    assert {path: h[:2] for path, h in hits.items()} == want, ({path: h[:2] for path, h in hits.items()}, want)
    # The lines by hand as well, so the two can't agree on a shared mistake
    assert want == {d + '/notes.txt': (6, [2, 4, 5, 8, 14]), d + '/sub/sess.jsonl': (4, [2, 4, 5]),
                    d + '/conf.json': (3, [6, 8, 10])}, want

    dry = run_tool('--paths', d, '--secret-file', SECRETS, '--dry-run', '--workers', '2')
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert LEFT in dry.stdout  # the dry run's sample shows the text left of a value: a check's output never does
    assert tree_state(d) == before
    top = {path: int(n) for n, path in (ln.split(None, 1) for ln in section(dry.stdout, 'top files'))}
    assert top == {path: h[0] for path, h in hits.items()}, (top, hits)
    rules, labels = {}, {}
    for h in hits.values():
        for name, c in h[2].items():
            if name.startswith('known:'):
                labels[name[len('known:'):]] = labels.get(name[len('known:'):], 0) + c
                rules['known'] = rules.get('known', 0) + c
            else:
                rules[name] = rules.get(name, 0) + c
    assert {k: int(v) for k, v in (ln.rsplit(None, 1) for ln in section(dry.stdout, 'rules'))} == rules, (dry.stdout, rules)
    assert {k: int(v) for k, v in (ln.rsplit(None, 1) for ln in section(dry.stdout, 'known-value hits by source'))} \
        == labels, (dry.stdout, labels)
    assert labels == {'sec/known.txt': 4}, labels  # notes.txt 2, sess.jsonl 1, conf.json 1


def test_line_numbers_in_a_text_a_jsonl_and_a_json_file():
    # 1-based, the line each hit starts on; a hit on the first line is line 1, one on the last line (no newline after
    # it) is that line; in a .json document read whole, the line in the file.
    d = T + '/lines'
    os.makedirs(d)
    with open(d + '/a.txt', 'w') as f:
        f.write(f'{ghp} first\nplain\npassword: {pw}\n\n\n\nx {gkey}')
    with open(d + '/b.jsonl', 'w') as f:
        f.write(json.dumps({'m': f'key {gkey}'}) + '\n' + json.dumps({'m': 'two'}) + '\n' + json.dumps({'m': '3'})
                + '\n' + json.dumps({'m': f'x password={pw2}'}) + '\n')
    with open(d + '/c.json', 'w') as f:
        f.write('{\n  "a": "nothing",\n  "b": "%s",\n  "c": ["x", "password=%s"]\n}\n' % (ghp, pw3))
    with open(d + '/d.json', 'w') as f:
        f.write(json.dumps({'only': ant}))
    code, hits, unread, _ = check(d)
    assert code == 1 and not unread, (code, unread)
    assert {path[len(d) + 1:]: h[:2] for path, h in hits.items()} == {
        'a.txt': (3, [1, 3, 7]), 'b.jsonl': (2, [1, 4]), 'c.json': (2, [3, 4]), 'd.json': (1, [1])}, hits


def test_check_reads_what_a_run_keeps():
    # A run leaves alone, in a .json or .jsonl file, a value under a key ending in `signature`, holding `encrypted` or
    # named `base64`, and an image's or document's data (walk()'s keep rule), since changing one can break its record. A
    # check reads them, so a token stored under such a key is found: each planted value here is under 257 characters or
    # holds other characters, so it is read as text (a longer value of base64 alone is file data: the next test). A
    # clean signature and image data still pass: AIza and 35 characters inside a longer base64 run is the shape that
    # gave the google rule a few false hits in real signatures read as text.
    d = T + '/kept'
    os.makedirs(d)
    clean_sig = 'EqQB' + r(600, alnum + '+/') + 'AIza' + r(35) + 'Q' + r(400, alnum + '+/') + '=='
    clean_img = r(3000, alnum + '+/') + 'AIza' + r(35) + 'k' + r(500, alnum + '+/')
    tok = {name: 'ghp_' + r(36) for name in ('apiSignature', 'encrypted_token', 'encrypted_content', 'thinkingSignature',
                                             'nested', 'image', 'not json', 'text')}
    docs = [{'type': 'assistant', 'message': {'content': [  # 1: a run's own kept values, no token
                {'type': 'thinking', 'thinking': 'plain words', 'signature': clean_sig},
                {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': clean_img}}]}},
            {'type': 'x', 'apiSignature': tok['apiSignature']},
            {'type': 'x', 'encrypted_token': tok['encrypted_token']},
            {'type': 'reasoning', 'encrypted_content': tok['encrypted_content']},
            {'type': 'thinking', 'thinking': 'y', 'thinkingSignature': tok['thinkingSignature']},
            {'type': 'x', 'signature': {'inner': ['plain', {'deeper': 'key ' + tok['nested']}]}},  # an object under one
            {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png', 'data': tok['image']}},  # no file data
            {'type': 'x', 'signature': '[' + tok['not json'] + ' only looks like JSON'},
            {'type': 'text', 'text': 'GITHUB_TOKEN=' + tok['text']}]  # 9: text, which a run masks too
    with open(d + '/kept.jsonl', 'w') as f:
        f.writelines(json.dumps(o) + '\n' for o in docs)
    with open(d + '/kept.json', 'w') as f:
        json.dump(docs, f, indent=2)
    with open(d + '/clean.jsonl', 'w') as f:
        f.write(json.dumps(docs[0]) + '\n')
    with open(d + '/clean.json', 'w') as f:
        json.dump(docs[0], f, indent=2)
    body = open(d + '/kept.json').read()
    json_lines = sorted(body[:body.index(t)].count('\n') + 1 for t in tok.values())

    code, hits, unread, summary = check(d)
    assert code == 1 and not unread, (code, unread)
    assert hits == {d + '/kept.jsonl': (8, [2, 3, 4, 5, 6, 7, 8, 9], {'github-token': 8}),
                    d + '/kept.json': (8, json_lines, {'github-token': 8})}, hits
    assert summary.startswith('claude-scrub check: read 4 files; 16 hits in 2 files; 0 not read'), summary
    for name in ('clean.jsonl', 'clean.json'):
        assert check(d + '/' + name)[:3] == (0, {}, {}), name

    # A run keeps them all as they are: a dry run counts one hit a file (the text), and a run masks only that
    dry = run_tool('--paths', d, '--secret-file', SECRETS, '--dry-run', '--workers', '2')
    assert dry.returncode == 0, dry.stdout + dry.stderr
    top = {path: int(n) for n, path in (ln.split(None, 1) for ln in section(dry.stdout, 'top files'))}
    assert top == {d + '/kept.jsonl': 1, d + '/kept.json': 1}, top
    shutil.copytree(d, T + '/kept-run')
    p = run_tool('--paths', T + '/kept-run', '--secret-file', SECRETS, '--workers', '2')
    assert p.returncode == 0, p.stdout + p.stderr
    for got in ([json.loads(ln) for ln in open(T + '/kept-run/kept.jsonl')], json.load(open(T + '/kept-run/kept.json'))):
        assert got[:8] == docs[:8] and tok['text'] not in got[8]['text'], 'a kept value masked, or the text not'
    for name in ('clean.jsonl', 'clean.json'):
        assert open(T + '/kept-run/' + name).read() == open(d + '/' + name).read(), name


def test_check_reads_a_long_base64_kept_value_as_file_data():
    # In a check, a kept value of base64 alone on one line (BLOB_CHARS) over 256 characters (KEPT_BLOB_MIN: longer than
    # every token rule's shortest match, fcm-server-key's 152, of base64 characters alone x-bearer-token's 80; 22 of the
    # 28 rules have no maximum, so a longer short-header token stored whole is file data too) is file data, with the
    # rules a run gives file data, and so is file data by its shape (looks_like_blob: wrapped base64 over 100,000, a
    # data: URL); anything else is text. Read as text, url-safe base64 (OpenAI's encrypted_content, pi's signatures)
    # trips the short-header rules by chance (0.30 to 0.33 per MB), and where a check guards a push of a whole history,
    # one chance hit blocks every later push. So a short-header token glued inside such a value is not found (a known
    # limitation, pinned here), while one in a value of 256 characters, one in a longer value holding a space, and one
    # with a header of 8 or more characters (PUBLIC_HEADERS) are. One file a case, so a hit names its case.
    rng = random.Random(22)  # the long values' own draws: run_tool looks for every r() part in each check's output

    def data(n, chars=alnum + '+/'):
        return ''.join(rng.choice(chars) for _ in range(n))
    url = alnum + '-_'
    d = T + '/long'
    os.makedirs(d)
    look = 'AIza' + data(35, alnum)  # the google-api-key shape chance makes in base64
    run = 'ghp_' + data(36, alnum)  # a github-token shape, as chance makes it in url-safe base64
    tok256, tok340 = 'ghp_' + r(36), 'ghp_' + r(36)  # made-up tokens, glued onto data
    cases = {
        # clean: a chance short-header run inside a kept value of base64 alone over 256 characters
        'url-safe': {'type': 'reasoning', 'encrypted_content': 'gAAAAAB' + data(1000, url) + run + data(1000, url)},
        'signature': {'type': 'thinking', 'thinking': 'x', 'signature': 'EqQB' + data(600) + look + 'Q' + data(400)
                      + '=='},  # standard base64, AIza and 35 then a letter
        'just-over': {'type': 'thinking', 'thinking': 'x', 'signature': data(109) + look + 'k' + data(108)},  # 257
        'mid': {'type': 'thinking', 'thinking': 'x', 'thinkingSignature': data(5000) + look + 'x' + data(5000)},
        'over-blob-min': {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png',
                                                      'data': data(60_000) + look + data(60_000)}},  # over 100,000
        # not clean: 256 characters of base64 alone is text, so the token glued at its end is found
        'at-256': {'type': 'x', 'apiSignature': data(216) + tok256},
        # the limitation: a token glued onto 300 characters of base64 under a kept key is file data, not found
        'glued-340': {'type': 'x', 'signature': data(300) + tok340},
    }
    # (drawn after the cases above, so their values stay as they were)
    wrapped = data(60_000) + look + data(60_000)  # MIME's 76 columns, the AIza run inside one line: file data by shape
    assert wrapped.index(look) % 76 + len(look) <= 76
    tok_spaced, long_header = 'ghp_' + r(36), 'sk-ant-api03-' + r(80, alnum + '_-')  # made up
    cases.update({
        # clean: wrapped standard base64 over 100,000 is file data by its shape (looks_like_blob), though not one line
        'wrapped': {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png',
                                                'data': '\r\n'.join(wrapped[i:i + 76] for i in range(0, len(wrapped), 76))}},
        # not clean: over 256 but holding a space, text, so the glued short-header token is found
        'spaced-401': {'type': 'x', 'signature': data(200) + ' ' + data(160) + tok_spaced},
        # not clean: a header of 8 or more characters glued inside a long kept value, which file data's rules find
        'long-header-699': {'type': 'thinking', 'thinking': 'x', 'signature': 'EqQB' + data(300) + long_header + data(300)
                            + '=='},
    })
    assert [len(v) for v in (cases['just-over']['signature'], cases['at-256']['apiSignature'],
                             cases['glued-340']['signature'], cases['spaced-401']['signature'],
                             cases['long-header-699']['signature'])] == [257, 256, 340, 401, 699]
    # (drawn after the cases above, so their values stay as they were)
    proj, aiza = 'sk-proj-' + data(40, alnum), 'AIza' + data(35, alnum)  # made up: openai-key's and google-api-key's

    def lines(v):  # the base64 CLI's 76 columns, LF
        return '\n'.join(v[i:i + 76] for i in range(0, len(v), 76))
    cases.update({
        # not clean: openai-key's `sk-proj-` (8 characters, in PUBLIC_HEADERS) glued inside a long kept value
        'proj-header-654': {'type': 'thinking', 'thinking': 'x', 'signature': 'EqQB' + data(300) + proj + data(300)
                            + '=='},
        # not clean: wrapped standard base64 is text up to 100,000 data characters (BLOB_MIN), so the AIza run on a
        # middle line is found; over it, file data by its shape, not found. Each AIza run starts a line (76 x 20, 658).
        'wrapped-3000': {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png',
                                                     'data': lines(data(1520) + aiza + data(1441))}},
        'wrapped-100000': {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png',
                                                       'data': lines(data(50_008) + aiza + data(49_953))}},
        # clean: one data character more
        'wrapped-100001': {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/png',
                                                       'data': lines(data(50_008) + aiza + data(49_954))}},
    })
    assert [len(cases['proj-header-654']['signature'])] + [
        len(cases[f'wrapped-{n}']['source']['data'].replace('\n', '')) for n in (3000, 100000, 100001)] == [
        654, 3000, 100_000, 100_001]
    RANDOM.extend((look, run, proj, aiza))  # no 8 of their characters printed
    for name, o in cases.items():
        with open(f'{d}/{name}.jsonl', 'w') as f:
            f.write(json.dumps(o) + '\n')
    code, hits, unread, summary = check(d)
    assert code == 1 and not unread, (code, unread)
    assert hits == {d + '/at-256.jsonl': (1, [1], {'github-token': 1}), d + '/spaced-401.jsonl': (1, [1], {'github-token': 1}),
                    d + '/long-header-699.jsonl': (1, [1], {'anthropic-key': 1}),
                    d + '/proj-header-654.jsonl': (1, [1], {'openai-key': 1}),
                    d + '/wrapped-3000.jsonl': (1, [1], {'google-api-key': 1}),
                    d + '/wrapped-100000.jsonl': (1, [1], {'google-api-key': 1})}, hits
    assert summary.startswith('claude-scrub check: read 14 files; 6 hits in 6 files; 0 not read'), summary

    # A run keeps such a value as written, a stored value inside it too (a check finds that one: file data's rules
    # take the stored values)
    d = T + '/long-run'
    os.makedirs(d)
    with open(d + '/held.jsonl', 'w') as f:
        f.write(json.dumps({'type': 'thinking', 'thinking': 'x', 'signature': 'EqQB' + data(600) + known + data(400)
                            + '=='}) + '\n')
    before = open(d + '/held.jsonl', 'rb').read()
    p = run_tool('--paths', d, '--secret-file', SECRETS, '--workers', '2')
    assert p.returncode == 0, p.stdout + p.stderr
    assert open(d + '/held.jsonl', 'rb').read() == before, 'a run changed a long kept value'
    assert check(d)[:3] == (1, {d + '/held.jsonl': (1, [1], {LABEL: 1})}, {}), 'a check missed the stored value'


def test_check_reads_the_text_inside_a_json_signature():
    # pi stores an openai-responses reasoning item as JSON in thinkingSignature: its summary text is text, which a run
    # masks and a check reads, its encrypted_content kept by a run and, over 256 characters of base64 alone, file data
    # to a check. So a token in the summary is one hit, and a chance run in the encrypted part none.
    rng = random.Random(23)
    pad = ''.join(rng.choice(alnum + '-_') for _ in range(1500))
    run = 'ghp_' + ''.join(rng.choice(alnum) for _ in range(36))  # a github-token shape, as chance makes it
    enc = 'gAAAAAB' + pad + run + ''.join(rng.choice(alnum + '-_') for _ in range(1500))
    RANDOM.append(run)  # no 8 of its characters printed
    tok = 'ghp_' + r(36)
    sig = json.dumps({'type': 'reasoning', 'id': 'rs_' + r(24), 'summary': [
        {'type': 'summary_text', 'text': 'The token is ' + tok + ', so the call goes through.'}], 'encrypted_content': enc})
    d = T + '/jsonsig'
    os.makedirs(d)
    with open(d + '/pi.jsonl', 'w') as f:
        f.write(json.dumps({'type': 'message', 'message': {'role': 'assistant', 'content': [
            {'type': 'thinking', 'thinking': 'The token is in the summary.', 'thinkingSignature': sig}]}}) + '\n')
    code, hits, unread, _ = check(d)
    assert code == 1 and not unread and hits == {d + '/pi.jsonl': (1, [1], {'github-token': 1})}, (code, hits, unread)
    # A run masks the summary's token and keeps the encrypted part as written
    p = run_tool('--paths', d, '--secret-file', SECRETS, '--workers', '2')
    assert p.returncode == 0, p.stdout + p.stderr
    got = json.loads(json.loads(open(d + '/pi.jsonl').read())['message']['content'][0]['thinkingSignature'])
    assert (tok not in got['summary'][0]['text'] and '[REDACTED:github-token' in got['summary'][0]['text']
            and got['encrypted_content'] == enc), 'a run left the summary\'s token, or changed the encrypted part'


def test_check_reads_a_kept_value_starting_as_a_private_key_as_text():
    # A private key's body stored whole on one line under a kept key (`base64 -w0` of a PKCS#8 or an encrypted PKCS#8
    # key's DER, or of an OpenSSH key's body) can be over 256 characters of base64 alone (an RSA one is; a P-256 or
    # Ed25519 PKCS#8 one is not, and is text by its length), and file data gets no private-key rule: a kept value that
    # starts as a key's body (KEY_START) is read as text, so it is found there as under any other key. A long kept value
    # with no such start is still file data, so the short-header token glued onto it is not found. Made-up keys: a DER
    # or OpenSSH header, then random bytes. One file a case, so a hit names its case.
    rng = random.Random(25)

    def body(head, n=1200):
        return base64.b64encode(head + bytes(rng.getrandbits(8) for _ in range(n))).decode()
    pkcs8 = body(bytes.fromhex('308204bd020100300d06092a864886f70d0101010500048204a7'))  # RSA, version 0
    encrypted = body(bytes.fromhex('3082051c304e06092a864886f70d01050d3041'))  # PBES2 (1.2.840.113549.1.5.13)
    openssh = body(b'openssh-key-v1\0')
    cases = {'pkcs8-encryptedKey': {'encryptedKey': pkcs8},
             'encrypted-pkcs8-encrypted_private_key': {'encrypted_private_key': encrypted},
             'openssh-base64': {'type': 'x', 'base64': openssh},
             'pkcs8-privateKey': {'privateKey': pkcs8},  # no kept key: text
             # no key's start (its first character changed), so file data: the glued token is not found
             'no-key-start': {'encryptedKey': 'N' + pkcs8[1:] + 'ghp_' + r(36)}}
    # (drawn after the cases above, so their values stay as they were)
    # A P-521 key's EC bodies, each over 256 though an EC key: SEC1 (223 bytes, 300 characters) and PKCS#8 (241 bytes,
    # 324 characters), real structures (the curve's OID, the lengths) around random key bytes. Their DER starts with a
    # one-byte long length (`30 81 LL`), the form a P-256 PKCS#8 key has too.
    sec1 = base64.b64encode(
        bytes.fromhex('3081dc0201010442') + rng.randbytes(66) + bytes.fromhex('a00706052b81040023a181890381860004')
        + rng.randbytes(132)).decode()
    p521_pkcs8 = base64.b64encode(
        bytes.fromhex('3081ee020100301006072a8648ce3d020106052b810400230481d63081d30201010442') + rng.randbytes(66)
        + bytes.fromhex('a181890381860004') + rng.randbytes(132)).decode()
    # The rule's short-form start (`30 LL`, a SEQUENCE under 128 bytes: a P-256 SEC1 key's header) running on past 256:
    # no real key has that shape, but the private-key rule takes it under any key, and KEY_START is the rule's own start
    short_form = body(bytes.fromhex('30770201010420'), 300)
    # The glued case: a key's body after other characters inside a long kept value is file data, as KEY_START tests the
    # value's first character only (under another key, text, the private-key rule finds it after the `-`)
    cases.update({'plus-pkcs8-encryptedKey': {'encryptedKey': '+' + pkcs8},  # a diff's `+` before the body
                  'p521-sec1-encrypted_private_key': {'encrypted_private_key': sec1},
                  'p521-pkcs8-base64': {'type': 'x', 'base64': p521_pkcs8},
                  'short-form-encryptedKey': {'encryptedKey': short_form},
                  'glued-after-two-characters': {'encryptedKey': 'a-' + pkcs8}})
    assert [len(v) for v in (sec1, p521_pkcs8, short_form)] == [300, 324, 412]
    RANDOM.extend((pkcs8, encrypted, openssh, sec1, p521_pkcs8, short_form))  # no 8 of their characters printed
    d = T + '/keystart'
    os.makedirs(d)
    for name, o in cases.items():
        with open(f'{d}/{name}.jsonl', 'w') as f:
            f.write(json.dumps(o) + '\n')
    code, hits, unread, _ = check(d)
    assert code == 1 and not unread, (code, unread)
    found = [name for name in cases if name not in ('no-key-start', 'glued-after-two-characters')]
    assert hits == {f'{d}/{name}.jsonl': (1, [1], {'private-key': 1}) for name in found}, hits


def test_exit_codes():
    # 0: every file read, none holds a hit. 1: a file holds one, whatever else. 3: none does, but a file was not read
    # (binary, unreadable, gone): a check that skipped a file can't call it clean.
    d = T + '/codes'
    for sub in ('clean', 'hit', 'binary', 'locked', 'both'):
        os.makedirs(f'{d}/{sub}')
    for path, body in (('clean/a.txt', 'nothing\n'), ('clean/empty.txt', ''), ('clean/s.jsonl', '{"a": "b"}\n'),
                       ('hit/a.txt', f'x {ghp}\n'), ('binary/a.bin', 'abc\0def'), ('binary/b.png', 'no NUL but a .png'),
                       ('locked/sealed.txt', f'x {ghp}\n'), ('locked/dir/inner.txt', f'x {gkey}\n'),
                       ('both/a.txt', f'password: {pw}\n'), ('both/a.bin', f'{gkey}\0'), ('both/sealed.txt', 'x\n')):
        os.makedirs(os.path.dirname(f'{d}/{path}'), exist_ok=True)
        with open(f'{d}/{path}', 'w') as f:
            f.write(body)

    code, hits, unread, summary = check(d + '/clean')
    assert (code, hits, unread) == (0, {}, {}), (code, hits, unread)
    assert summary.startswith('claude-scrub check: read 3 files; 0 hits in 0 files; 0 not read; known values: '), summary

    code, hits, unread, _ = check(d + '/hit')
    assert code == 1 and list(hits) == [d + '/hit/a.txt'] and not unread, (code, hits, unread)

    code, hits, unread, summary = check(d + '/binary')
    assert (code, hits) == (3, {}), (code, hits)
    assert unread == {d + '/binary/a.bin': 'binary', d + '/binary/b.png': 'binary'}, unread
    assert summary.startswith('claude-scrub check: read 0 files; 0 hits in 0 files; 2 not read'), summary

    code, hits, unread, _ = check(d + '/nothing-here')  # a path that names nothing is no clean file
    assert (code, hits, unread) == (3, {}, {d + '/nothing-here': 'no such file'}), (code, hits, unread)

    if ROOT:
        print('NOT CHECKED: test_exit_codes: the unreadable cases skipped as root (a mode of 000 does not stop root reading)')
    else:
        os.chmod(d + '/locked/sealed.txt', 0)
        os.chmod(d + '/locked/dir', 0)
        os.chmod(d + '/both/sealed.txt', 0)
        try:
            code, hits, unread, _ = check(d + '/locked')  # each holds a token the check can't see
            assert (code, hits) == (3, {}), (code, hits)
            assert unread == {d + '/locked/sealed.txt': 'error PermissionError',
                              d + '/locked/dir': 'error PermissionError'}, unread
            code, hits, unread, _ = check(d + '/both')
            assert code == 1 and list(hits) == [d + '/both/a.txt'], (code, hits)
            assert unread == {d + '/both/a.bin': 'binary', d + '/both/sealed.txt': 'error PermissionError'}, unread
        finally:
            for path in ('locked/sealed.txt', 'locked/dir', 'both/sealed.txt'):
                os.chmod(f'{d}/{path}', 0o755)
    # a hit and a file not read, as root too: the binary file stands for the unreadable one
    os.remove(d + '/both/sealed.txt')
    code, hits, unread, _ = check('--workers', '1', d + '/both')  # options before the path, too
    assert (code, list(hits), unread) == (1, [d + '/both/a.txt'], {d + '/both/a.bin': 'binary'}), (code, hits, unread)


def test_what_a_check_does_not_read_is_named():
    # A FIFO in a folder (a read would wait for ever), a FIFO and a device given, a symlink in a folder, to a file or
    # to a folder, whose target (followed to its end, through a chain of links too) lies outside every path given or
    # names nothing: each named as not read, so the check exits 3, not 0. A symlink in a folder whose target lies
    # inside what was given (by its real path, a relative path given too) is not named: its target is read under its
    # own name. A symlink given is read as its target. A name with glob characters is a name.
    d = T + '/names'
    os.makedirs(d + '/real')
    os.makedirs(T + '/outside/sub')
    with open(d + '/clean.txt', 'w') as f:
        f.write('nothing\n')
    os.mkfifo(d + '/fifo')
    code, hits, unread, summary = check(d)
    assert (code, hits, unread) == (3, {}, {d + '/fifo': 'not a regular file'}), (code, hits, unread)
    assert summary.startswith('claude-scrub check: read 1 files; 0 hits in 0 files; 1 not read'), summary
    code, hits, unread, _ = check(d + '/fifo', '/dev/null')
    assert (code, hits, unread) == (3, {}, {d + '/fifo': 'not a regular file', '/dev/null': 'not a regular file'}), \
        (code, hits, unread)
    os.remove(d + '/fifo')

    with open(d + '/real/a[1].txt', 'w') as f:
        f.write(f'x {gkey}\n')
    os.symlink(d + '/real', d + '/link')
    os.symlink(d + '/real/a[1].txt', T + '/outside-link.txt')
    code, hits, unread, _ = check(d + '/link')  # given: read as its target
    assert (code, list(hits), unread) == (1, [d + '/real/a[1].txt'], {}), (code, hits, unread)
    code, hits, unread, _ = check(T + '/outside-link.txt')
    assert (code, list(hits), unread) == (1, [d + '/real/a[1].txt'], {}), (code, hits, unread)
    code, hits, unread, _ = check(d + '/real/a[1].txt')
    assert (code, list(hits), unread) == (1, [d + '/real/a[1].txt'], {}), (code, hits, unread)

    # Inside a folder: not followed. A file link and a folder link, each to a token outside the folder: named.
    shutil.rmtree(d + '/real')
    os.remove(d + '/link')
    with open(T + '/outside/tok.txt', 'w') as f:
        f.write(f'export GITHUB_TOKEN={ghp}\n')
    with open(T + '/outside/sub/inner.txt', 'w') as f:
        f.write(f'key {gkey}\n')
    os.symlink(T + '/outside/tok.txt', d + '/tok-link.txt')
    os.symlink(T + '/outside/sub', d + '/sub-link')
    code, hits, unread, summary = check(d)
    assert (code, hits) == (3, {}), (code, hits)  # the tokens behind the links are not reported
    assert unread == {d + '/tok-link.txt': 'a symlink, not followed', d + '/sub-link': 'a symlink, not followed'}, unread
    assert summary.startswith('claude-scrub check: read 1 files; 0 hits in 0 files; 2 not read'), summary
    # Their targets given too, as paths of their own or under a folder given: inside what was given, so not named,
    # and each token reported once, under its own name
    for targets in ((T + '/outside/tok.txt', T + '/outside/sub'), (T + '/outside',)):
        code, hits, unread, _ = check(d, *targets)
        assert (code, sorted(hits), unread) == (1, [T + '/outside/sub/inner.txt', T + '/outside/tok.txt'], {}), \
            (targets, code, hits, unread)
    os.remove(d + '/tok-link.txt')
    os.remove(d + '/sub-link')
    # A chain of two links inside the folder, the second to the token outside: each named, the first too, as its
    # target followed to the end lies outside
    os.symlink('chain-2.txt', d + '/chain-1.txt')
    os.symlink('../outside/tok.txt', d + '/chain-2.txt')
    code, hits, unread, _ = check(d)
    assert (code, hits, unread) == (3, {}, {d + '/chain-1.txt': 'a symlink, not followed',
                                            d + '/chain-2.txt': 'a symlink, not followed'}), (code, hits, unread)
    os.remove(d + '/chain-1.txt')
    os.remove(d + '/chain-2.txt')
    # A folder beside it whose name starts with the folder's (names-old beside names): outside, so a link into it is
    # named
    os.makedirs(d + '-old')
    with open(d + '-old/tok.txt', 'w') as f:
        f.write(f'key {gkey}\n')
    os.symlink('../names-old/tok.txt', d + '/old-link.txt')
    code, hits, unread, _ = check(d)
    assert (code, hits, unread) == (3, {}, {d + '/old-link.txt': 'a symlink, not followed'}), (code, hits, unread)
    os.remove(d + '/old-link.txt')

    # A file link and a folder link to targets inside the folder: read there, so not named; a clean folder exits 0
    os.symlink('clean.txt', d + '/in-link.txt')
    code, hits, unread, summary = check(d)
    assert (code, hits, unread) == (0, {}, {}), (code, hits, unread)
    assert summary.startswith('claude-scrub check: read 1 files; 0 hits in 0 files; 0 not read'), summary
    code, hits, unread, summary = check('names', cwd=T)  # a relative PATH: the link's target lies inside its real path
    assert (code, hits, unread) == (0, {}, {}), (code, hits, unread)
    assert summary.startswith('claude-scrub check: read 1 files; 0 hits in 0 files; 0 not read'), summary
    os.makedirs(d + '/inner')
    with open(d + '/inner/tok.txt', 'w') as f:
        f.write(f'key {gkey}\n')
    os.symlink('inner', d + '/inner-link')
    os.symlink(d + '/inner/tok.txt', d + '/tok-in-link.txt')
    code, hits, unread, summary = check(d)
    assert (code, list(hits), unread) == (1, [d + '/inner/tok.txt'], {}), (code, hits, unread)
    assert summary.startswith('claude-scrub check: read 2 files; 1 hits in 1 files; 0 not read'), summary
    for name in ('in-link.txt', 'inner-link', 'tok-in-link.txt'):
        os.remove(d + '/' + name)
    shutil.rmtree(d + '/inner')

    # Dangling: a link to a link outside the folder (outside-link.txt) whose own target, gone now, was a name inside
    # the folder; one to a name inside the folder and one to a name outside, both naming nothing: each named
    os.symlink(T + '/outside-link.txt', d + '/inner-link.txt')
    os.symlink('missing.txt', d + '/missing-link.txt')
    os.symlink(T + '/nowhere.txt', d + '/nowhere-link.txt')
    dangling = {d + '/' + n: 'a symlink, not followed'
                for n in ('inner-link.txt', 'missing-link.txt', 'nowhere-link.txt')}
    code, hits, unread, _ = check(d)
    assert (code, hits, unread) == (3, {}, dangling), (code, hits, unread)
    code, hits, unread, _ = check(d, d)  # paths that overlap name a thing once
    assert (code, hits, unread) == (3, {}, dangling), (code, hits, unread)


def test_a_name_with_glob_characters_in_a_folder_not_listed():
    # A PATH is its own name, never a pattern: a glob of a name holding [, * or ? lists the folder above it, and where
    # that folder can be entered but not listed (mode 0311) finds nothing, which read as "read 0 files", exit 0.
    if ROOT:
        print('NOT CHECKED: test_a_name_with_glob_characters_in_a_folder_not_listed: skipped as root (root lists any folder)')
        return
    d = T + '/unlisted'
    os.makedirs(d + '/P/d[1]')
    with open(d + '/P/a[1].txt', 'w') as f:
        f.write(f'x {ghp}\n')
    with open(d + '/P/d[1]/in*.txt', 'w') as f:
        f.write(f'key {gkey}\n')
    os.chmod(d + '/P', 0o311)
    try:
        code, hits, unread, summary = check(d + '/P/a[1].txt')
        assert (code, list(hits), unread) == (1, [d + '/P/a[1].txt'], {}), (code, hits, unread)
        assert summary.startswith('claude-scrub check: read 1 files; 1 hits in 1 files; 0 not read'), summary
        code, hits, unread, _ = check(d + '/P/d[1]')  # a folder given under it is walked
        assert (code, list(hits), unread) == (1, [d + '/P/d[1]/in*.txt'], {}), (code, hits, unread)
        code, hits, unread, _ = check(d + '/P')  # the folder that can't be listed, given: named
        assert (code, hits, unread) == (3, {}, {d + '/P': 'error PermissionError'}), (code, hits, unread)
    finally:
        os.chmod(d + '/P', 0o755)


def test_paths_given_twice_or_overlapping_are_read_once():
    # A path given twice, or a file given with the folder holding it, in either order, or a folder under two
    # spellings: each file read once (by its real path), so each hit line printed once, under the first spelling met,
    # and the summary counts each file once (check() refuses a line printed twice as well).
    d = T + '/overlap'
    os.makedirs(d + '/src')
    with open(d + '/src/notes.txt', 'w') as f:
        f.write(f'x {ghp}\n')
    with open(d + '/src/more.txt', 'w') as f:
        f.write(f'nothing\npassword: {pw}\n')
    with open(d + '/src/clean.txt', 'w') as f:
        f.write('nothing\n')
    want = [f'{d}/src/more.txt: 1 hit on line 2 (key-value 1)', f'{d}/src/notes.txt: 1 hit on line 1 (github-token 1)']
    for args in ((d + '/src', d + '/src/notes.txt'), (d + '/src/notes.txt', d + '/src'), (d + '/src', d + '/src')):
        p = run_tool('check', *args, '--workers', '2', '--secret-file', SECRETS)
        lines = p.stdout.splitlines()
        assert p.returncode == 1 and not p.stderr, (args, p.returncode, p.stdout, p.stderr)
        assert lines[:-1] == want, (args, p.stdout)  # sorted by path, as check prints them
        assert lines[-1].startswith('claude-scrub check: read 3 files; 2 hits in 2 files; 0 not read; '), \
            (args, p.stdout)
    # The same folder as an absolute path and a path relative to the cwd, in either order
    for args, first in (((d + '/src', './src'), d), (('./src', d + '/src'), '.')):
        p = run_tool('check', *args, '--workers', '2', '--secret-file', SECRETS, cwd=d)
        lines = p.stdout.splitlines()
        assert p.returncode == 1 and not p.stderr, (args, p.returncode, p.stdout, p.stderr)
        assert lines[:-1] == [line.replace(d, first, 1) for line in want], (args, p.stdout)
        assert lines[-1].startswith('claude-scrub check: read 3 files; 2 hits in 2 files; 0 not read; '), \
            (args, p.stdout)


def test_a_name_given_from_inside_an_agents_folder_is_read_as_a_run_reads_it():
    # A command's output in one of the agents' folders is text, the NULs of `env -0` and all. Which folder a file lies in
    # is told by its whole path, as a run tells it: not by the name given, which says nothing from inside ~/.claude.
    d = HOME + '/.claude'
    os.makedirs(d)
    try:
        with open(d + '/env.txt', 'w') as f:
            f.write(f'PATH=/bin\0GITHUB_TOKEN={ghp}\0')
        code, hits, unread, _ = check('env.txt', cwd=d)
        assert (code, list(hits), unread) == (1, ['env.txt'], {}), (code, hits, unread)
    finally:
        shutil.rmtree(d)  # the other tests want a HOME that a check left empty


def test_a_secret_source_in_the_paths_is_read_with_its_hits():
    # The true answer to "does this file hold a secret": a file the secrets are read from, inside the paths, holds
    # them. A run never writes it; a check reads it as any file.
    d = T + '/source'
    os.makedirs(d)
    shutil.copy(SECRETS, d + '/known.txt')
    with open(d + '/clean.txt', 'w') as f:
        f.write('nothing\n')
    code, hits, unread, summary = check(d, secret_files=(d + '/known.txt',))
    assert (code, unread) == (1, {}), (code, unread)
    assert hits == {d + '/known.txt': (2, [1, 2], {'known:source/known.txt': 2})}, hits
    assert summary.startswith('claude-scrub check: read 2 files; 2 hits in 1 files; 0 not read'), summary


def test_secret_files_take_patterns_and_one_giving_no_regular_file_is_named():
    # A --secret-file is a name or a pattern, as it always was for a run (harvest reads it as it reads its built-in
    # sources): a pattern reads what it matches. A name or pattern that gives no regular file (no match, a folder, a
    # FIFO) is a source not read, which check names by the name given, as it names a matched file it can't open by
    # its path: either exits 3 when no file holds a hit. A run's summary and pass record name it by its label.
    d = T + '/secret-files'
    for sub in ('sdir', 'tree', 'deep/er', 'a/x', 'b/x'):
        os.makedirs(d + '/' + sub)
    v1, v2, v3 = 'Kv' + r(20) + '9', 'Kv' + r(20) + '8', 'Kv' + r(20) + '7'
    for name, body in (('k[1].txt', v1), ('k1.txt', v2), ('deep/er/.k', v3), ('locked.txt', v2), ('m[2].txt', v1),
                       ('a/x/keys.txt', v1), ('b/x/keys.txt', v2), ('tree/a.txt', f'one {v1}\ntwo {v2}\nthree {v3}'),
                       ('clean.txt', 'nothing')):
        with open(d + '/' + name, 'w') as f:
            f.write(body + '\n')
    os.mkfifo(d + '/sfifo')

    # A pattern reads what it matches: k[1].txt is k1.txt (line 2's value), not the file bearing that name
    code, hits, unread, _ = check(d + '/tree', secret_files=(d + '/k[1].txt',))
    assert (code, unread) == (1, {}), (code, unread)
    assert hits == {d + '/tree/a.txt': (1, [2], {'known:secret-files/k1.txt': 1})}, hits
    code, hits, unread, _ = check(d + '/tree', secret_files=(d + '/k*.txt', d + '/deep/**'))
    assert (code, unread) == (1, {}), (code, unread)
    assert hits == {d + '/tree/a.txt': (3, [1, 2, 3], {'known:secret-files/k[1].txt': 1, 'known:secret-files/k1.txt': 1,
                                                       'known:er/.k': 1})}, hits

    # Each one that gives no regular file, by the name given: a typo, a pattern matching nothing (one matching only a
    # folder and a FIFO, one a file bears as its name), a folder, a FIFO
    for name, why in (('gone.txt', 'no such file'), ('nothing*.txt', 'no such file'), ('s*', 'no such file'),
                      ('m[2].txt', 'matches no file'), ('sdir', 'not a regular file'),
                      ('sfifo', 'not a regular file')):
        code, hits, unread, _ = check(d + '/clean.txt', secret_files=(SECRETS, d + '/' + name))
        assert (code, hits, unread) == (3, {}, {f'secrets from {d}/{name}': why}), (name, code, hits, unread)
    # Two missing names with the same label (x/gone.txt), each named (the pair of unreadable files, label x/keys.txt,
    # is below)
    code, hits, unread, summary = check(d + '/clean.txt', secret_files=(d + '/a/x/gone.txt', d + '/b/x/gone.txt'))
    assert (code, hits, unread) == (3, {}, {f'secrets from {d}/a/x/gone.txt': 'no such file',
                                            f'secrets from {d}/b/x/gone.txt': 'no such file'}), (code, hits, unread)
    assert summary.startswith('claude-scrub check: read 1 files; 0 hits in 0 files; 2 not read'), summary
    if ROOT:
        print('NOT CHECKED: test_secret_files_take_patterns_and_one_giving_no_regular_file_is_named: the unreadable ones skipped '
              'as root')
    else:
        for name in ('locked.txt', 'a/x/keys.txt', 'b/x/keys.txt'):
            os.chmod(d + '/' + name, 0)
        try:
            code, hits, unread, _ = check(d + '/tree', secret_files=(d + '/k1.txt', d + '/locked.txt'))
            assert code == 1 and list(hits) == [d + '/tree/a.txt'], (code, hits)
            assert unread == {f'secrets from {d}/locked.txt': 'error PermissionError'}, unread
            code, hits, unread, _ = check(d + '/clean.txt', secret_files=(d + '/a/x/keys.txt', d + '/b/x/*.txt'))
            assert (code, hits, unread) == (3, {}, {f'secrets from {d}/a/x/keys.txt': 'error PermissionError',
                                                    f'secrets from {d}/b/x/keys.txt': 'error PermissionError'}), \
                (code, hits, unread)
        finally:
            for name in ('locked.txt', 'a/x/keys.txt', 'b/x/keys.txt'):
                os.chmod(d + '/' + name, 0o644)

    # A run takes --secret-file the same way (harvest): its summary names each by its label, as the record's `unread`
    # does, and its exit stays 0; a pattern's matches are read
    p = run_tool('--paths', d + '/clean.txt', '--dry-run', '--workers', '1', '--secret-file', d + '/sdir',
                 '--secret-file', d + '/gone.txt', '--secret-file', d + '/nothing*.txt', '--secret-file', d + '/sfifo',
                 '--secret-file', d + '/k[1].txt')
    assert p.returncode == 0, p.stdout + p.stderr
    for line in ('secret-files/sdir: not a regular file', 'secret-files/gone.txt: no such file',
                 'secret-files/nothing*.txt: no such file', 'secret-files/sfifo: not a regular file',
                 'secret-files/k1.txt: 1'):
        assert f'\n   secrets from {line}\n' in p.stdout, (line, p.stdout)
    record = json.loads(p.stdout.rsplit('claude-scrub pass: ', 1)[1])
    assert record['unread'] == ['secret-files/gone.txt', 'secret-files/nothing*.txt', 'secret-files/sdir',
                                'secret-files/sfifo'], record


def test_a_dead_worker_is_named():
    # A worker killed mid-check (the OOM killer) breaks the pool: each file it had not finished is named `error worker
    # died`, so the check exits 3, never 0, and does not hang.
    d = T + '/dead-worker'
    os.makedirs(d)
    with open(d + '/die.txt', 'w') as f:
        f.write('nothing\n' * 100)  # the biggest file: sent first
    with open(d + '/a.txt', 'w') as f:
        f.write('nothing\n')
    patch = """
real = mod.mask_file
def mask_file(path, *rest, **more):  # in a pool worker
    if path.endswith('/die.txt'):
        os.kill(os.getpid(), signal.SIGKILL)
    return real(path, *rest, **more)
mod.mask_file = mask_file
"""
    p = run_tool('check', d, '--workers', '1', patch=patch)
    assert p.returncode == 3 and not p.stderr, (p.returncode, p.stdout, p.stderr[-2000:])
    # One worker, the biggest file first: it dies on die.txt before a.txt starts, and the broken pool fails both
    assert p.stdout.splitlines()[:2] == [d + '/a.txt: not read: error worker died',
                                         d + '/die.txt: not read: error worker died'], p.stdout
    assert p.stdout.splitlines()[2].startswith('claude-scrub check: read 0 files; 0 hits in 0 files; 2 not read; '), \
        p.stdout


def test_a_usage_error_and_a_crash():
    # --workers takes a positive whole number: 0, -1 or a word is a usage error (2). An unexpected error inside the
    # check ends it with one line naming the error's type, never its message (it can quote a file's text), and exit 3:
    # nothing was found, and nothing can be called clean.
    d = T + '/crash'
    os.makedirs(d)
    with open(d + '/a.txt', 'w') as f:
        f.write('nothing\n')
    for n in ('0', '-1', 'x'):
        p = run_tool('check', d, '--workers', n)
        assert p.returncode == 2 and 'claude-scrub check' in p.stderr and '--workers' in p.stderr, (n, p.stderr)
    planted = r(24)
    patch = f"""
def store_of(path):  # raises with text from a file in its message
    raise RuntimeError('the file said {planted} {ghp}')
mod.store_of = store_of
"""
    p = run_tool('check', d, '--workers', '1', patch=patch)
    assert (p.returncode, p.stdout, p.stderr) == (3, '', 'claude-scrub check: could not finish: RuntimeError\n'), \
        (p.returncode, p.stdout, p.stderr[-2000:])


def test_help_names_the_exit_codes():
    p = run_tool('check', '--help')
    text = ''.join(p.stdout.split())  # argparse wraps its text to the terminal's width, at a hyphen too
    assert p.returncode == 0 and 'Exitstatus:0wheneveryfilewasread' in text \
        and ';1whenafileholdsone;3whennonedoesbutsomethingwasnotread' in text \
        and 'asymlinknotfollowed' in text and 'orthecheckcouldnotfinish' in text, p.stdout
    p = run_tool('check')  # no PATH: argparse's usage error
    assert p.returncode == 2 and 'claude-scrub check' in p.stderr, (p.returncode, p.stderr)
    p = run_tool('--help')
    assert p.returncode == 0 and 'claude-scrubcheckPATH' in ''.join(p.stdout.split()), p.stdout


def openssh_key(comment='made@up'):
    """A made-up unencrypted OpenSSH ed25519 key, its bytes in the format's own layout, as its body lines (70 wide): the
    first line is the same in every such key."""
    b = lambda n: bytes(rnd.randrange(256) for _ in range(n))
    st = lambda x: len(x).to_bytes(4, 'big') + x
    pub, check = b(32), b(4)
    blob = st(b'ssh-ed25519') + st(pub)
    private = check + check + blob + st(b(32) + pub) + st(comment.encode())
    private += bytes(range(1, 9))[:-len(private) % 8]
    text = base64.b64encode(b'openssh-key-v1' + bytes(1) + st(b'none') + st(b'none') + st(b'') + (1).to_bytes(4, 'big')
                            + st(blob) + st(private)).decode()
    return [text[i:i + 70] for i in range(0, len(text), 70)]


def armoured(body):
    kind = 'OPENSSH PRIVATE ' + 'KEY-----'
    return '-----BEGIN ' + kind + '\n' + '\n'.join(body) + '\n-----END ' + kind


def test_a_stored_key_inside_a_wider_hit_is_named():
    # A hit is named after its widest rule, so a stored key inside a wider one was masked but not named,
    # and a push gate that blocks on `known:` let it pass. Each text is one file; what the list holds, by hand.
    d = T + '/covered'
    os.makedirs(d + '/t')
    K, K2, K3 = 'Kw' + r(20) + '8', 'Kx' + r(24) + '6', 'gh' + 'p_' + r(36)
    keyfile, other = openssh_key(), openssh_key()
    two, three = [r(64, alnum + '+/') for _ in range(2)], [r(64, alnum + '+/') for _ in range(3)]
    before = r(64, alnum + '+/')  # the one line of a block before the key's, in its file
    b64 = lambda s: base64.b64encode(s.encode()).decode()
    head = b64('{"alg":"HS256","typ":"JWT"}').rstrip('=')  # the header every such JWT has, which is no secret
    jwt = head + '.' + b64('{"sub":"%s"}' % r(20)).rstrip('=') + '.' + r(43)
    PLANTED.extend([K, K2, K3, jwt, *keyfile, *other, *two, *three, before])
    stored = {'a': K, 'b': K2 + '\n' + K3, 'id': armoured([before]) + '\n' + armoured(keyfile), 'j': jwt, 'two': armoured(two),
              'three': '    ' + armoured(three).replace('\n', '\n    ')}  # indented, as in a YAML block
    for name, text in stored.items():
        with open(d + '/' + name, 'w') as f:
            f.write(text + '\n')
    a, b, ident = 'known:covered/a', 'known:covered/b', 'known:covered/id'
    first = lambda lines: armoured(lines[:1]).rsplit('\n', 1)[0]  # a block cut after its first body line
    cases = {
        # the stored key alone, or as wide as the rule's hit: once, under its own name
        'bare': ('said ' + K + ' here', {a: 1}), 'quoted': ('token = "' + K + '"', {a: 1}),
        'quoted, JSON.json': (json.dumps({'token': K}), {a: 1}), 'bearer': ('Authorization: Bearer ' + K, {a: 1}),
        # inside a wider hit
        'path': ('token=' + K + '/status', {a: 1, 'key-value': 1}),
        'sentence': ('Authorization: Bearer ' + K + '.', {a: 1, 'bearer-token': 1}),
        'cookie': ('Cookie: session_token=' + K + '.sig; path=/', {a: 1, 'key-value': 1}),
        'JSON line.jsonl': (json.dumps({'text': 'token=' + K + '/status'}), {a: 1, 'key-value': 1}),
        'letters after': (K3 + 'abc', {b: 1, 'github-token': 1}),
        # a cut piece of a stored value names it where it is the hit itself, not from inside another rule's hit: a doc's
        # example of a key, its header alone, is no leak
        'cut': ('said ' + K[:14] + '... here', {a: 1}),
        'cut inside': ('token=' + K[:14] + '.../x', {'key-value': 1}),
        'public header': ('Authorization: Bearer ' + head + '...', {'bearer-token': 1}),
        # another secret in the same hit: only a stored one joins the hit's own rule
        'two kinds': ('token=' + K + '.gh' + 'o_' + r(36), {a: 1, 'key-value': 1}),
        # two stored keys in one hit: both sources, each once
        'two sources': ('token=' + K + '/' + K2, {a: 1, b: 1, 'key-value': 1}),
        'touching': (K + K2, {a: 1, b: 1}),
        'one source twice': ('token=' + K2 + '/' + K3, {b: 1, 'key-value': 1}),
        # the stored key's base64, alone and inside a wider hit
        'base64': (b64('user:' + K), {a: 1}), 'base64, quoted': ('token = "' + b64(K) + '"', {a: 1, 'key-value': 1}),
        'basic': ('Authorization: Basic ' + b64('user:' + K), {a: 1, 'bearer-token': 1}),
        # a stored private key: its block, and its lines behind a prefix
        'key block': (armoured(keyfile), {ident: 1, 'private-key': 1}),
        'key block quoted': ('> ' + armoured(keyfile).replace('\n', '\n> '), {ident: 1, 'private-key': 1}),
        # and one nobody stored: the first line, the same in both keys, names none (a throwaway key in a test would read
        # as the stored one)
        'another key': (armoured(other), {'private-key': 1}),
        # that line shown alone is named as before; only an OpenSSH block's first and last lines are kept from naming it
        # inside another hit: another kind's are its own
        'first line alone': ('said ' + keyfile[0] + ' here', {ident: 1}),
        'two body lines, cut': (first(two), {'known:covered/two': 1, 'private-key': 1}),
        'three body lines, cut': (first(three), {'known:covered/three': 1, 'private-key': 1}),
    }
    assert keyfile[0] == other[0] and keyfile[1] != other[1]
    for name, (text, _) in cases.items():
        with open(d + '/t/' + name, 'w') as f:
            f.write(text + '\n')
    code, hits, unread, summary = check(d + '/t', secret_files=[d + '/' + name for name in stored])
    assert code == 1 and not unread, (code, unread)
    got = {name: hits.get(d + '/t/' + name, (0, [], {}))[2] for name in cases}
    want = {name: rules for name, (_, rules) in cases.items()}
    assert got == want, {name: (got[name], want[name]) for name in cases if got[name] != want[name]}
    # the hits are the masks, whatever the names add up to: the file's count, its line and the summary's
    assert all(hits[d + '/t/' + name][:2] == (1, [1]) for name in cases), hits
    assert f'; {len(cases)} hits in {len(cases)} files;' in summary, summary


def test_a_line_that_different_keys_share_names_no_source_from_inside_a_wider_hit():
    # Keys of a kind share whole lines (the first of an OpenSSH key, the end of its comment and padding, `Proc-Type`),
    # which are stored values like the rest of a stored key. Inside another hit such a line says nothing: a stranger's
    # throwaway key must not read as the stored one, which a push gate would refuse. A stored key shown whole, or its
    # first or last three lines, is still named; its last two are masked and name nobody. An EC curve's name (`openssl
    # ecparam -genkey` writes it before the key) is public and stored from no file, and a SEC1 key's first line, which
    # holds its private key, is its own. Real keys.
    if not all([keygen.have(t) for t in sorted(keygen.TOOLS)]):
        return
    d = T + '/shared'
    os.makedirs(d + '/t')
    keys = keygen.keys(['trad_rsa2048_enc', 'p8_rsa2048', 'p8_ed25519', 'p8_ed448'], 2, d + '/made')
    texts = {kind: [p.read_text() for p in files] for kind, files in keys.items()}

    def made(name, *cmd):
        subprocess.run([*cmd, name], cwd=d, check=True, capture_output=True)
        with open(d + '/' + name) as f:
            return f.read()

    def rewrapped(text, width):  # an OpenSSH key as a writer of another width has it (python cryptography's is 76)
        lines = text.split()[4:-4]  # the armour's words off both ends
        body = ''.join(lines)
        return armoured([body[i:i + width] for i in range(0, len(body), width)]) + '\n'
    # a comment of 44 characters: the last line is its end and the padding alone, the same in both keys
    for kind, comment in (('long comment', 'c' * 44), ('76 columns', 'made@up')):
        texts[kind] = [made(kind.replace(' ', '-') + str(i), 'ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', comment,
                            '-f') for i in range(2)]
    texts['76 columns'] = [rewrapped(t, 76) for t in texts['76 columns']]
    ordinary = (('ed25519', '256'), ('ecdsa', '256'), ('rsa', '2048'))
    for t, bits in ordinary:
        texts[t] = [made(f'{t}{i}', 'ssh-keygen', '-q', '-t', t, '-b', bits, '-N', '', '-C', 'made@up', '-f') for i in range(2)]
    texts['ecparam'] = [made('ec' + str(i), 'openssl', 'ecparam', '-name', 'prime256v1', '-genkey', '-out') for i in range(2)]
    cases, secrets = {}, []
    b64 = lambda t: base64.b64encode(t.encode()).decode()
    for kind, (mine, strangers) in texts.items():
        os.makedirs(d + '/' + kind)
        secrets.append(d + '/' + kind + '/key')
        with open(secrets[-1], 'w') as f:
            f.write(mine)
        PLANTED.extend(x for x in (mine + strangers).split('\n') if len(x) >= 20 and x[0] != '-')
        label = 'known:' + kind + '/key'
        key = mine.split('-----END EC PARAMETERS-----\n')[-1]  # the key's own block, where a curve's name goes first
        cases.update({kind + ', stored': (mine, label), kind + ', stored, first three lines': (
            ''.join(key.splitlines(True)[:3]), label), kind + ', stored, base64': (b64(mine), label),
            kind + ', stranger': (strangers, None), kind + ', stranger, base64': (b64(strangers), None)})
    for t, _ in ordinary:
        for who, text, label in (('stored', texts[t][0], f'known:{t}/key'), ('stranger', texts[t][1], None)):
            tail = text.splitlines(True)
            cases[f'{t}, {who}, tail -n 3'] = (''.join(tail[-3:]), label)
            cases[f'{t}, {who}, tail -n 2'] = (''.join(tail[-2:]), None)
    params = texts['ecparam'][0].split('\n')[1]
    cases['the parameters line alone'] = (params, None)
    for who, text, label in (('stored', texts['ecparam'][0], 'known:ecparam/key'), ('stranger', texts['ecparam'][1], None)):
        begin, body = text.split('-----END EC PARAMETERS-----\n')[-1].split('\n')[:2]
        cases['sec1, ' + who + ', BEGIN and one line'] = (begin + '\n' + body, label)
        cases['sec1, ' + who + ', a line behind a name'] = ('token=' + body + '/x', label)
    cases['the first line alone'] = (texts['long comment'][0].split('\n')[1], 'known:long comment/key')
    for name, (text, _) in cases.items():
        with open(d + '/t/' + name, 'w') as f:
            f.write(text + '\n')
    code, hits, unread, _ = check(d + '/t', secret_files=secrets)
    assert code == 1 and not unread, (code, unread)
    got = {name: sorted(k for k in hits.get(d + '/t/' + name, (0, [], {}))[2] if k.startswith('known:'))
           for name in cases}
    want = {name: [label] if label else [] for name, (_, label) in cases.items()}
    assert got == want, {name: (got[name], want[name]) for name in cases if got[name] != want[name]}


def test_a_key_after_a_label_in_a_key_file_is_found_alone():
    # A key file's line `gpu1: KEY`, its label no secret's name, was stored only whole, so the key alone showed. The
    # last word of a line, less a name glued to it, is stored too where it is key-shaped; a word that is not stays with
    # its line, and a URL's scheme is no label (`//192.0.2.5/...` would hide every `//192.0.2` address).
    d = T + '/labels'
    os.makedirs(d + '/t')
    K = ['Kl' + r(24) + str(i) for i in range(9)]
    bot = str(1_000_000_000 + rnd.randrange(10 ** 8)) + ':AA' + r(33)
    atlassian, spaced = ('ATATT3' + r(20) + '=' + r(8, '0123456789ABCDEF') for _ in range(2))
    word, path = 'Sunshine' + r(6, string.ascii_lowercase), 'aB3' + r(15)
    dashed, quoted, noted = 'Kd' + r(24) + '1', 'Kq' + r(24) + '1', 'Kn' + r(24) + '1'
    padded = '/Kw' + r(39) + '1='  # a base64 key may start so, and is no path
    PLANTED.extend([*K, bot, atlassian, spaced, path, dashed, quoted, padded])
    lines = ['gpu1: ' + K[0], 'model=' + K[1], 'router admin ' + K[2], 'lab:' + K[3], 'relay := ' + K[4], 'nas => ' + K[5],
             'vps "' + K[6] + '",', 'name=>' + K[7], 'box:=' + K[8], 'bot: ' + bot, 'jira=' + atlassian, 'wiki: ' + spaced,
             'pet: ' + word, 'http://192.0.2.5/' + path, 'api_v2.gpu1-2:' + dashed, "nas '" + quoted + "';",
             'wg: ' + padded,
             # a comment's last word is no key of the file, and a folder is none
             '# was ' + noted, 'see /var/lib/postgresql2026data01/pg_hba', 'models=/media/disk/models2026archive/x',
             'gpu1:/srv/models/testmodel80b12a/weights', 'share //198.51.100.13/share2026archive1']
    with open(d + '/key', 'w') as f:
        f.write('\n'.join(lines) + '\n')
    cases = {'label %d' % i: ('said ' + k + ' here', 1) for i, k in enumerate(K)}
    cases.update({'a token with a colon': ('said ' + bot + ' here', 1), 'a token with =': ('said ' + atlassian, 1),
                  'a token with = after a space': ('said ' + spaced, 1),
                  # stored whole, not with the `=` before it: named from inside another rule's hit too
                  'after :=, inside a wider hit': ('Authorization: Bearer ' + K[8] + '.', 1),
                  'no key shape': ('the ' + word + ' fell', 0), 'its host alone': ('see http://192.0.2.5 now', 0),
                  'the whole line': ('pet: ' + word, 1), 'a label with a digit, _, - and .': ('said ' + dashed, 1),
                  'padded base64 after a slash': ('said ' + padded, 1),
                  'in quotes, a semicolon after': ('said ' + quoted, 1), 'a comment': ('said ' + noted + ' here', 0),
                  'folders': ('under /var/lib/ here, mount /media/disk now, ls /srv/models, on //198.51.100.13', 0)})
    for name, (text, _) in cases.items():
        with open(d + '/t/' + name, 'w') as f:
            f.write(text + '\n')
    code, hits, unread, _ = check(d + '/t', secret_files=[d + '/key'])
    assert code == 1 and not unread, (code, unread)
    got = {name: int('known:labels/key' in hits.get(d + '/t/' + name, (0, [], {}))[2]) for name in cases}
    want = {name: n for name, (_, n) in cases.items()}
    assert got == want, {name: (got[name], want[name]) for name in cases if got[name] != want[name]}


def test_a_parameters_block_is_public_only_as_a_curves_name():
    # One object identifier and nothing else is a curve's name. A block so labelled that holds anything else stays
    # stored: dropped by its label alone, a mislabelled block would take a real key out of the stored values.
    d = T + '/params'
    os.makedirs(d + '/t')
    b64 = lambda raw: base64.b64encode(raw).decode()
    name = bytes([6, 8, 42, 134, 72, 206, 61, 3, 1, 7])  # prime256v1's
    other = bytes([6, 5, 43, 129, 4, 0, 34])  # secp384r1's, so that no case starts as another does
    held = {'a curve': (b64(name), 0), 'random': (r(40, alnum + '+/'), 1),
            'a name and more': (b64(other + bytes(rnd.randrange(256) for _ in range(20))), 1),
            'another tag': (b64(bytes([48, 8]) + name[2:]), 1), 'no base64': ('Zq' + r(10) + '7', 1)}
    PLANTED.extend(x for x, kept in held.values() if kept)
    for case, (body, _) in held.items():
        with open(d + '/' + case, 'w') as f:
            f.write('-----BEGIN EC PARAMETERS-----\n' + body + '\n-----END EC PARAMETERS-----\n')
        with open(d + '/t/' + case, 'w') as f:
            f.write('said ' + body + ' here\n')
    code, hits, unread, _ = check(d + '/t', secret_files=[d + '/' + case for case in held])
    assert code == 1 and not unread, (code, unread)
    got = {case: int(d + '/t/' + case in hits) for case in held}
    want = {case: kept for case, (_, kept) in held.items()}
    assert got == want, {case: (got[case], want[case]) for case in held if got[case] != want[case]}


for test in (test_check_never_prints_a_value_or_its_context, test_check_reports_what_a_dry_run_would_mask,
             test_line_numbers_in_a_text_a_jsonl_and_a_json_file, test_exit_codes,
             test_what_a_check_does_not_read_is_named, test_a_name_with_glob_characters_in_a_folder_not_listed,
             test_paths_given_twice_or_overlapping_are_read_once,
             test_a_name_given_from_inside_an_agents_folder_is_read_as_a_run_reads_it,
             test_a_secret_source_in_the_paths_is_read_with_its_hits,
             test_secret_files_take_patterns_and_one_giving_no_regular_file_is_named, test_a_dead_worker_is_named,
             test_a_usage_error_and_a_crash, test_help_names_the_exit_codes,
             # last: their draws leave the earlier tests' values as they were
             test_check_reads_what_a_run_keeps, test_check_reads_a_long_base64_kept_value_as_file_data,
             test_check_reads_the_text_inside_a_json_signature,
             test_check_reads_a_kept_value_starting_as_a_private_key_as_text,
             test_a_stored_key_inside_a_wider_hit_is_named,
             test_a_line_that_different_keys_share_names_no_source_from_inside_a_wider_hit,
             test_a_key_after_a_label_in_a_key_file_is_found_alone,
             test_a_parameters_block_is_public_only_as_a_curves_name):
    t0 = time.perf_counter()
    test()
    print(f'{test.__name__} ok ({time.perf_counter() - t0:.1f} s)')
print('ALL OK')

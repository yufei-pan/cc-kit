#!/usr/bin/env python3
"""What a change of the stored keys makes a run do (README.md, "The run"): the text scanned before is searched
for the new values alone (opencode's database is scanned whole), a removed one starts no reading, and only a changed
program, --full or a state that does not read starts a full pass. Each test has a folder of its own with made-up keys,
sessions and a state; the program runs on it as the unit runs it (main(), its worker pool), its sources pointed at
made-up files. No real store or key is read. Prints
`<test> ok (N s)` for each test, then `ALL OK`."""
import atexit, base64, hashlib, html, importlib.util, json, os, random, shutil, signal, socket, sqlite3, string, subprocess, sys
import tempfile, time, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, '..', 'bin', 'claude_scrub.py')
spec = importlib.util.spec_from_file_location('scrub_key_change_under_test', TOOL)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.SOURCES = {}  # no real source is read
T = tempfile.mkdtemp(prefix='claude-scrub-keys-')
atexit.register(shutil.rmtree, T, True)
for _sig in (signal.SIGTERM, signal.SIGINT):  # the tree goes then too: atexit runs on SystemExit
    signal.signal(_sig, lambda sig, frame: sys.exit(128 + sig))
rnd = random.Random(29)
A62 = string.ascii_letters + string.digits


def r(n, chars=A62):  # a made-up value of n characters and more, key-shaped from 16 on
    return ''.join(rnd.choice(chars) for _ in range(n)) + '7aZ'


def token():  # an unstored GitHub token, built by concatenation
    return 'gh' + 'p_' + r(33)


def line(t, **kw):
    return json.dumps({'text': t}, **kw) + '\n'


# The run: main() with every source, target and state inside the host's folder. SLACK_NS is 0, so a test waits a few
# ticks of the file clock, not seconds. `how` bends one thing: 'die', a worker is killed (SIGKILL, as the OOM killer
# does) at sess/die.jsonl; 'stop', the run is killed after its first file; 'full', the state's save fails as on a full
# disk; 'killed', the run is killed at that save; 'program', the program's hash is another one;
# 'replaced', the program's file gets a line more after the run started and before it scans (on a copy: Host.tool);
# 'targets', the default targets are made-up /tmp/pi-* folders; 'stranger', those too, and the run is another account's;
# 'applied', the run is killed once a database's rows are masked.
# Each slow_hash is counted in the file `hashes`.
RUN = r"""
import os, signal, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[1])))
import claude_scrub as mod
T, how = sys.argv[2], sys.argv[3]
mod.SOURCES = {'bare': [T + '/keys/**', T + '/login'], 'structured': [T + '/app.env'], 'opencode_db': [T + '/oc/opencode.db']}
mod.ROTATING, mod.SLACK_NS = {T + '/login'}, 0
mod.TARGETS, mod.STATE = [T + '/none'], T + '/none.json'  # nothing real is read or written
connect = mod.sqlite3.connect
mod.sqlite3.connect = lambda *a, **k: connect(*a, **dict(k, timeout=0))  # a held database answers at once
slow, masked, program = mod.slow_hash, mod.mask_file, mod.program_hash
def slow_hash(*a):
    with open(T + '/hashes', 'a') as f:
        f.write('x')
    return slow(*a)
def mask_file(path, *a, **k):  # in a pool worker
    if how == 'die' and path.endswith('/die.jsonl'):
        os.kill(os.getpid(), signal.SIGKILL)
    return masked(path, *a, **k)
def stopping(jobs, workers):  # in the pool's place: the first file, then the run is stopped before the rest
    yield mod.process(jobs[0])
    os.kill(os.getpid(), signal.SIGKILL)
def full(*a):
    raise OSError(28, 'No space left on device')
mod.slow_hash, mod.mask_file = slow_hash, mask_file
if how == 'full':
    mod.save_state = full
if how == 'killed':
    mod.save_state = lambda *a: os.kill(os.getpid(), signal.SIGKILL)
if how == 'stop':
    mod.pooled = stopping
if how == 'applied':
    apply = mod.db_apply
    def killed(*a):
        apply(*a)
        os.kill(os.getpid(), signal.SIGKILL)
    mod.db_apply = killed
if how == 'aside':  # sess/p is moved away after the walk, before the scan
    whole = mod.pooled
    def aside(jobs, workers):
        os.rename(T + '/sess/p', T + '/p')
        yield from whole(jobs, workers)
    mod.pooled = aside
if how in ('renamed', 'linked', 'moved'):  # after the walk, another program's file is at login, or a link or a file at sess/a.jsonl
    walk = mod.files_under
    def swapping(*a, **k):
        yield from walk(*a, **k)
        if how == 'renamed':
            os.rename(T + '/new', T + '/login')
    mod.files_under = swapping
    whole = mod.pooled
    def pooled(jobs, workers):
        if how != 'renamed':
            os.rename(T + ('/link' if how == 'linked' else '/other'), T + '/sess/a.jsonl')
        yield from whole(jobs, workers)
    mod.pooled = pooled
if how == 'program':
    mod.program_hash = lambda: 'f' * 64
if how == 'replaced':  # the walk is what a run does first: its stand-in does the replacing
    walk = mod.files_under
    def replacing(*a, **k):
        with open(mod.__file__, 'a') as f:
            f.write('# another version\n')
        return walk(*a, **k)
    mod.files_under = replacing
if how in ('targets', 'stranger'):
    mod.TARGETS = [T + '/tmp/pi-*', T + '/store', T + '/shut/store']
    mod.UID += how == 'stranger'
sys.stdout.reconfigure(errors='strict')  # as in a UTF-8 locale: a name that is no UTF-8 raises
sys.argv = [sys.argv[1], *sys.argv[4:]]
sys.exit(mod.run())
"""


class Host:
    """A folder with keys/ (a key folder), login (a login a program mints again), app.env (a config), oc/opencode.db
    (opencode's stored keys), sess/ (what is scrubbed) and state.json."""

    def __init__(self, name):
        self.T = os.path.join(T, name)
        for d in ('sess', 'keys', 'oc'):
            os.makedirs(os.path.join(self.T, d))
        self.state_path = self.T + '/state.json'
        self.canaries = {}
        self.tool = TOOL  # the program that runs; a test that replaces it sets a copy

    def run(self, *args, how='', rc=0, state=True, paths=None):
        """main() on the folder: (its output, its pass record); self.hashed: how many slow_hashes it computed.
        paths: what --paths gets (sess/ when None), or False for a run without it."""
        time.sleep(0.05)  # past the file clock's tick, before and after: a file written now is changed for this run alone
        open(self.T + '/hashes', 'w').close()
        given = [] if paths is False else ['--paths', paths or self.T + '/sess']
        p = subprocess.run([sys.executable, '-I', '-B', '-c', RUN, self.tool, self.T, how, *given, '--workers',
                            '2', *(['--state', self.state_path] if state else []), *args], capture_output=True, text=True, timeout=120)
        assert p.returncode == rc, (p.returncode, p.stdout[-2000:], p.stderr[-2000:])
        time.sleep(0.05)
        rec = [x for x in p.stdout.splitlines() if x.startswith(mod.PASS_RECORD)]
        self.hashed = os.path.getsize(self.T + '/hashes')
        return p.stdout, json.loads(rec[0][len(mod.PASS_RECORD):]) if rec else None

    def wr(self, name, text, mode='w'):
        os.makedirs(os.path.dirname(f'{self.T}/{name}'), exist_ok=True)
        with open(f'{self.T}/{name}', mode, encoding='utf-8', errors='surrogateescape') as f:
            f.write(text)

    def rd(self, name):
        with open(f'{self.T}/{name}', encoding='utf-8', errors='surrogateescape') as f:
            return f.read()

    def state(self):
        with open(self.state_path) as f:
            return json.load(f)

    def put(self, **changes):  # the state, changed as given (None: the field goes)
        st = dict(self.state(), **changes)
        with open(self.state_path, 'w') as f:
            json.dump({k: v for k, v in st.items() if v is not None}, f)

    def canary(self, *names):
        """Writes a token no earlier run saw into sess/<name> (each a file that is there), and tells the state that a run
        scanned it: the start moved past the file's times, its point made true. A run that scans the file's old text
        masks it; one that only searches there leaves it."""
        points = self.state()['points']
        for name in names:
            self.canaries[name] = token()
            self.wr('sess/' + name, line('canary ' + self.canaries[name]) + self.rd('sess/' + name) if name.endswith('.jsonl')
                    else 'canary ' + self.canaries[name] + '\n' + self.rd('sess/' + name))
            path = f'{self.T}/sess/{name}'
            if name.endswith('.jsonl'):
                points[path] = [os.path.getsize(path), sha(path)]
        time.sleep(0.05)
        self.put(started=time.time_ns(), points=points)
        time.sleep(0.05)

    def unscanned(self):  # the canaries that are still there: files whose old text no run scanned since
        return sorted(n for n, t in self.canaries.items() if t in self.rd('sess/' + n))

    def ready(self, binary=0):  # runs until nothing is left to read: our own masks give a file a new ctime, so it is read once
        self.run()  # more. A binary .jsonl gets no point, so every run opens it again: `binary` of them
        self.run()
        assert self.run()[1]['read'] == binary


def sha(path, n=None):
    with open(path, 'rb') as f:
        return hashlib.sha256(f.read(n)).hexdigest()


def true_points(h):  # every point is a line's end and hashes what lies before it
    for path, (o, x) in h.state()['points'].items():
        with open(path, 'rb') as f:
            raw = f.read(o)
        assert len(raw) == o and raw[-1:] in (b'', b'\n') and hashlib.sha256(raw).hexdigest() == x, path
    return True


def sources(out):  # the sources a run's reason line names, or None
    lines = [x for x in out.splitlines() if 'stored keys changed' in x]
    assert len(lines) <= 1, out
    return lines[0].rpartition(' of ')[2].split(', ') if lines else None


SHORT = 'Kx7!p "Q9-aB'  # a short password with characters that every writer escapes


def test_a_new_key_is_masked_in_every_old_file_by_the_next_run_with_no_full_scan():
    h = Host('new')
    old, new, dbkey = r(40), r(40), r(40)
    h.wr('keys/old', old + '\n')
    # Old text that quotes keys nobody has stored yet, in each kind of file and form a run masks
    h.wr('sess/plain.jsonl', line('x') + line('tok ' + new) + line('y'))
    h.wr('sess/grown.jsonl', line('x') + line('tok ' + new + ' ' + SHORT) + line('y'))
    h.wr('sess/clean.jsonl', line('nothing') * 3)
    h.wr('sess/more.jsonl', line('nothing') * 3)
    h.wr('sess/notes.txt', 'a\nkey ' + new + '\n')
    h.wr('sess/clean.txt', 'nothing\n')
    h.wr('sess/one.json', json.dumps({'a': {'b': 'k ' + new}}))
    h.wr('sess/head.jsonl', line('cut ' + new[:14] + '...'))
    h.wr('sess/tail.jsonl', line('...' + new[-13:] + ' end'))
    h.wr('sess/colour.jsonl', line(new[:4] + '\x1b[31m' + new[4:-4] + '\x1b[0m' + new[-4:]))
    h.wr('sess/b64.jsonl', line(base64.b64encode(('user:' + new + '\n').encode()).decode()))
    h.wr('sess/esc.jsonl', line(json.dumps({'in': json.dumps({'p': SHORT})})) + line('p=' + urllib.parse.quote_plus(SHORT) + '&'))
    h.wr('sess/bin.jsonl', '\x00' + new)
    db = sqlite3.connect(h.T + '/sess/opencode.db')
    db.execute('create table part (id integer primary key, data text)')
    db.execute('insert into part (data) values (?)', (json.dumps({'text': 'row ' + new}),))
    db.commit()
    db.close()
    out, rec = h.run()
    assert rec['full'] and rec['why'] == 'no state' and '   all files: no state of an earlier run that reads\n' in out, out
    files = rec['read']
    h.ready(binary=1)  # bin.jsonl
    h.wr('sess/clean.jsonl', line('quotes ' + old), 'a')  # stored all along: a search for every value would mask it
    in_db = token()  # an unstored token no run saw, in a row of before the start that canary() sets
    db = sqlite3.connect(h.T + '/sess/opencode.db')
    db.execute('insert into part (data) values (?)', (json.dumps({'text': 'row ' + in_db}),))
    db.commit()
    db.close()
    h.canary('clean.jsonl', 'more.jsonl', 'plain.jsonl', 'grown.jsonl', 'clean.txt')
    points = h.state()['points']
    out, rec = h.run()
    assert rec['read'] == 1 and rec['why'] == '' and not rec['full'] and 'all files' not in out, out  # bin.jsonl, opened
    # Two keys stored, in two files; one session grows meanwhile, with a token in its new line
    grown = token()
    h.wr('keys/sub/new', new + '\n')
    h.wr('keys/short', SHORT + '\n')
    h.wr('sess/grown.jsonl', line('grown since ' + grown), 'a')
    h.wr('sess/more.jsonl', line('and more'), 'a')
    out, rec = h.run()
    assert rec['full'] and rec['why'] == 'keys' and rec['read'] == files, out
    assert sources(out) == ['keys/short', 'sub/new'] and new not in out and 'Kx7' not in out, out
    assert true_points(h)  # no point is left that hashes bytes the search masked
    assert old in h.rd('sess/clean.jsonl')  # the new values alone were searched for
    for name in os.listdir(h.T + '/sess'):
        if name.endswith(('.jsonl', '.txt', '.json')) and name != 'bin.jsonl':
            t = h.rd('sess/' + name)
            assert new not in t and new[4:-4] not in t and new[:14] not in t and new[-13:] not in t and 'Q9-aB' not in t, (name, t)
    assert base64.b64encode(('user:' + new).encode()).decode()[8:40] not in h.rd('sess/b64.jsonl')
    json.loads(h.rd('sess/one.json'))
    assert new in h.rd('sess/bin.jsonl')  # a binary file is no text: a full scan skips it too
    db = sqlite3.connect(h.T + '/sess/opencode.db')
    rows = str(db.execute('select data from part').fetchall())
    assert new not in rows and in_db not in rows  # the database gets every rule, as the line under the summary says
    db.close()
    # No full scan: the canaries stay, and the session that grew was scanned from its point, its new line with every rule
    assert h.unscanned() == ['clean.jsonl', 'clean.txt', 'grown.jsonl', 'more.jsonl', 'plain.jsonl'], h.unscanned()
    assert grown not in h.rd('sess/grown.jsonl')
    # A file that did not change keeps its point as it was, and one that grew by nothing to mask gets the point an hourly run
    # gives it; the ones written get theirs from the next run
    now = h.state()['points']
    assert now[h.T + '/sess/clean.jsonl'] == points[h.T + '/sess/clean.jsonl']
    more = h.T + '/sess/more.jsonl'
    assert now[more] == [os.path.getsize(more), sha(more)] and now[more][0] > points[more][0]
    h.ready(binary=1)
    assert true_points(h)
    assert set(h.state()['points']) == {f'{h.T}/sess/{n}' for n in os.listdir(h.T + '/sess') if n.endswith('.jsonl') and n != 'bin.jsonl'}


def test_a_removed_key_starts_no_reading():
    h = Host('removed')
    keep, gone = r(40), r(40)
    h.wr('keys/keep', keep + '\n')
    h.wr('keys/gone', gone + '\n')
    h.wr('sess/a.jsonl', line('nothing'))
    h.ready()
    h.canary('a.jsonl')
    st = h.state()
    os.unlink(h.T + '/keys/gone')
    out, rec = h.run()
    assert rec['read'] == 0 and rec['why'] == '' and not rec['full'] and h.unscanned() == ['a.jsonl'], out
    now = h.state()
    assert now['points'] == st['points'] and now['fingerprint'] != st['fingerprint'] and len(now['known']['values']) == 1, now
    assert now['known']['salt'] == st['known']['salt'] and set(now['known']['values']) < set(st['known']['values'])
    # one key gone and another stored in the same hour: only the new one is searched for
    h.wr('keys/more', (more := r(40)) + '\n')
    os.unlink(h.T + '/keys/keep')
    h.wr('sess/b.jsonl', line('was ' + keep))
    out, rec = h.run()
    assert rec['why'] == 'keys' and sources(out) == ['keys/more'] and keep in h.rd('sess/b.jsonl') and more not in out, out
    # and one that comes back is new again: what was written while it was away was not scanned for it
    h.wr('keys/keep', keep + '\n')
    out, rec = h.run()
    assert rec['why'] == 'keys' and sources(out) == ['keys/keep'] and keep not in h.rd('sess/b.jsonl'), out


def test_an_hourly_run_with_nothing_new_computes_one_hash_and_reads_nothing():
    h = Host('quiet')
    for i in range(6):
        h.wr(f'keys/k{i}', r(20 + i) + '\n')
    h.wr('sess/a.jsonl', line('nothing'))
    h.run()
    assert h.hashed == 7  # the first run: each value's, and the one of all
    h.ready()
    assert h.hashed == 1
    h.wr('keys/k9', r(30) + '\n')
    h.run()
    assert h.hashed == 8
    h.run()
    assert h.hashed == 1
    # a full pass with the same keys keeps the hashes it has, and a run that keeps no state makes none
    st = h.state()['known']
    h.run('--full')
    assert h.hashed == 1 and h.state()['known'] == st
    h.run(state=False)
    assert h.hashed == 1


def test_a_new_key_is_found_whatever_its_files_times_said():
    # Deciding by a source file's ctime, inode or path lost the key for good
    h = Host('times')
    old, stepped, linked, swapped, moved, word, lent = r(40), r(40), r(40), r(40), r(40), 'correcthorse', r(40)
    h.wr('keys/old', old + '\n')
    h.wr('app.env', 'DB_PASSWORD=' + word + '\nAPI_TOKEN=' + r(30) + '\n')  # its word is no stored value of a config
    h.wr('l1', old + '\n')
    h.wr('l2', swapped + '\n')
    h.wr('away/m', moved + '\n')
    h.wr('keys/lent', lent + '\n')
    os.symlink(h.T + '/l1', h.T + '/keys/cur')
    quoted = {'stepped': stepped, 'swapped': swapped, 'moved': moved, 'word': word, 'linked': linked}
    for name, v in quoted.items():
        h.wr(f'sess/{name}.jsonl', line('was ' + v) + line('y'))
    h.wr('sess/canary.jsonl', line('nothing'))
    h.ready()
    h.canary('canary.jsonl')
    # the clock stepped back an hour after the last run: a key added in place has a ctime before that run's start
    h.put(started=time.time_ns() + 3600 * 10**9)
    h.wr('keys/old', stepped + '\n', 'a')
    out, rec = h.run()
    assert rec['why'] == 'keys' and sources(out) == ['keys/old'] and stepped not in h.rd('sess/stepped.jsonl'), out
    # a link in the key folder to a config that was read already, whose word only a key file's reading stores; and beside
    # it, in the same hour, another source that changed
    os.symlink(h.T + '/app.env', h.T + '/keys/link')
    h.wr('keys/linked', linked + '\n')
    out, rec = h.run()
    assert rec['why'] == 'keys' and sources(out) == ['keys/link', 'keys/linked'], out
    assert word not in h.rd('sess/word.jsonl') and linked not in h.rd('sess/linked.jsonl')
    # a link turned to another old file; a folder of old key files moved in; a file put aside and back
    os.symlink(h.T + '/l2', h.T + '/x')
    os.rename(h.T + '/x', h.T + '/keys/cur')
    out, rec = h.run()
    assert sources(out) == ['keys/cur'] and swapped not in h.rd('sess/swapped.jsonl'), out
    os.rename(h.T + '/away', h.T + '/keys/away')
    out, rec = h.run()
    assert sources(out) == ['away/m'] and moved not in h.rd('sess/moved.jsonl'), out
    os.rename(h.T + '/keys/lent', h.T + '/aside')
    out, rec = h.run()
    assert rec['why'] == '', out
    h.wr('sess/gap.jsonl', line('while it was away ' + lent))
    out, rec = h.run()
    assert rec['why'] == '' and lent in h.rd('sess/gap.jsonl'), out
    os.rename(h.T + '/aside', h.T + '/keys/lent')
    out, rec = h.run()
    assert sources(out) == ['keys/lent'] and lent not in h.rd('sess/gap.jsonl'), out
    assert h.unscanned() == ['canary.jsonl']


def test_a_database_of_stored_keys_unreadable_for_one_run_loses_none():
    h = Host('locked')
    key, added = r(40), r(40)
    db = sqlite3.connect(h.T + '/oc/opencode.db', isolation_level=None)
    db.execute('create table credential (value text)')
    db.execute('insert into credential values (?)', (json.dumps({'type': 'api', 'key': key}),))
    h.wr('sess/a.jsonl', line('was ' + added))
    h.ready()
    # another program holds the database for a whole run (rollback mode), in which a session quotes its keys
    db.execute('insert into credential values (?)', (json.dumps({'type': 'api', 'key': added}),))
    db.execute('begin exclusive')
    h.wr('sess/b.jsonl', line('now ' + key))
    out, rec = h.run()
    assert rec['why'] == '' and key in h.rd('sess/b.jsonl'), out  # this run could not know them
    assert rec['unread'] == ['opencode/credential'] and 'secrets from opencode/credential: error OperationalError' in out, out
    db.execute('commit')
    db.close()
    out, rec = h.run()
    assert rec['why'] == 'keys' and sources(out) == ['opencode/credential'], out
    assert key not in h.rd('sess/b.jsonl') and added not in h.rd('sess/a.jsonl')


def test_a_key_a_program_rewrites_starts_no_search_and_a_key_file_is_the_way_out():
    # A known limitation (limitations.md, "A key given to cursor-agent"): its login file counts as rewritten by the
    # program itself. The way out it names: the key in a file of the key folder.
    h = Host('login')
    given = r(40)
    h.wr('login', r(40) + '\n')
    h.wr('sess/a.jsonl', line('was ' + given))
    h.ready()
    h.wr('login', given + '\n')
    out, rec = h.run()
    assert rec['why'] == '' and rec['read'] == 0 and given in h.rd('sess/a.jsonl'), out
    h.wr('keys/given', given + '\n')
    out, rec = h.run()
    assert rec['why'] == 'keys' and sources(out) == ['keys/given'] and given not in h.rd('sess/a.jsonl'), out


def test_a_folder_moved_into_the_stores_is_read_whole_and_only_its_other_files_wait():
    # A JSONL file the state holds no point for was never scanned clean, so it is read whole whatever its times: a folder
    # restored from a backup or brought from elsewhere and moved in keeps its files' ctime. Their other files wait (the
    # limitation "Some old text waits until every file is read again"), and --paths is the way out it names, on a file and
    # on a folder.
    h = Host('moved-in')
    tok, old, new = token(), r(40), r(40)
    h.wr('keys/old', old + '\n')
    h.wr('restored/a.jsonl', line('has ' + tok) + line('was ' + old))  # from before the masks: the key was stored all along
    h.wr('restored/notes.txt', 'has ' + tok + '\n')
    h.wr('brought/b.jsonl', line('has ' + tok) + line('was ' + new))
    h.wr('sess/src.jsonl', line('has ' + tok))  # a key source at first, which no run scans
    os.symlink(h.T + '/sess/src.jsonl', h.T + '/keys/src')
    h.wr('sess/c.jsonl', line('nothing'))
    h.ready()
    os.rename(h.T + '/restored', h.T + '/sess/restored')
    out, rec = h.run()
    a = h.rd('sess/restored/a.jsonl')
    assert rec['why'] == '' and rec['read'] == 1 and tok not in a and old not in a, out
    assert tok in h.rd('sess/restored/notes.txt'), out
    os.unlink(h.T + '/keys/src')  # no source any more: it has no point either
    out, rec = h.run()
    assert tok not in h.rd('sess/src.jsonl'), out
    h.ready()
    # moved in the hour a new key is stored: the search scans such a file with every rule, not for the new key alone
    h.wr('keys/new', new + '\n')
    os.rename(h.T + '/brought', h.T + '/sess/brought')
    out, rec = h.run()
    b = h.rd('sess/brought/b.jsonl')
    assert rec['why'] == 'keys' and tok not in b and new not in b, out
    assert tok in h.rd('sess/restored/notes.txt') and true_points(h), out
    # what waits, and the way out
    h.wr('older/c.txt', 'has ' + tok + '\n')
    h.wr('older/d.log', 'has ' + tok + '\n')
    h.ready()
    os.rename(h.T + '/older', h.T + '/sess/older')
    assert h.run()[1]['read'] == 0 and tok in h.rd('sess/older/c.txt')
    for what, read in ((h.T + '/sess/older/c.txt', 1), (h.T + '/sess/older', 2)):
        out, rec = h.run(state=False, paths=what)
        assert rec['read'] == read and 'rewrote 1' in out, out
    assert tok not in h.rd('sess/older/c.txt') + h.rd('sess/older/d.log')
    # an older copy put at paths a run had scanned keeps their points, and waits like the other files
    h.wr('sess/q/e.jsonl', line('nothing'))
    h.wr('copy/e.jsonl', line('has ' + tok))
    h.ready()
    os.rename(h.T + '/sess/q', h.T + '/was')
    os.rename(h.T + '/copy', h.T + '/sess/q')
    assert h.run()[1]['read'] == 0 and tok in h.rd('sess/q/e.jsonl')


def test_a_folder_put_aside_while_a_key_was_found_new_is_masked_by_the_next_run():
    # The search did not see it and counts the key as known from then on. The state holds no point for a file a run did not
    # walk, nor for one gone between its walk and its scan, so the folder's transcripts are read whole when they are back
    for how in ('', 'aside'):
        h = Host('aside-' + (how or 'before'))
        new = r(40)
        h.wr('sess/p/a.jsonl', line('was ' + new))
        h.ready()
        if not how:
            os.rename(h.T + '/sess/p', h.T + '/p')
        h.wr('keys/new', new + '\n')
        out, rec = h.run(how=how)
        assert rec['why'] == 'keys' and h.state()['points'] == {}, out
        os.rename(h.T + '/p', h.T + '/sess/p')
        out, rec = h.run()
        assert rec['why'] == '' and rec['read'] == 1 and new not in h.rd('sess/p/a.jsonl'), out


def test_a_pipe_or_a_socket_in_a_store_is_passed_over():
    # Opening a FIFO waits for a writer (an hourly run would hang until the unit's limit, its state unsaved) and a socket
    # can't be opened (every run would fail): the walk takes regular files only
    h = Host('pipe')
    key = r(40)
    h.wr('keys/a', key + '\n')
    h.wr('sess/a.jsonl', line('was ' + key))
    with socket.socket(socket.AF_UNIX) as s:
        s.bind(h.T + '/sess/sock.jsonl')
    out, rec = h.run()
    assert rec['read'] == 1 and key not in h.rd('sess/a.jsonl') and h.state()['retry'] == [], out
    os.mkfifo(h.T + '/sess/pipe.jsonl')
    try:
        out, rec = h.run()
    except subprocess.TimeoutExpired:
        raise AssertionError('the run waits on the pipe')
    assert rec['read'] == 1 and h.state()['retry'] == [], out


def test_a_name_that_is_no_utf_8_ends_no_run():
    # A key file out of a Windows zip: the run that found its key new printed its label and died, the masks in but no state
    # saved, so every later run searched again and died again. The same for a busy file named so.
    h = Host('bytes')
    old, new = r(40), r(40)
    h.wr('keys/old', old + '\n')
    h.wr('sess/a.jsonl', line('was ' + new))
    h.ready()
    h.wr('keys/k\udcff', new + '\n')
    out, rec = h.run()
    assert sources(out) == ['keys/k\\xff'] and new not in h.rd('sess/a.jsonl'), out
    assert rec['stored'] == {'keys/k\\xff': {'other': 1}}, rec  # no lone surrogate: other programs read these
    assert len(h.state()['known']['values']) == 2
    h.wr('sess/b\udcff.jsonl', line('was ' + old))
    with open(h.T + '/sess/b\udcff.jsonl', 'a'):  # held open: busy, and named under the summary
        out, rec = h.run()
    assert 'busy' in out and 'b\\udcff.jsonl' in out and h.state()['retry'] == [h.T + '/sess/b\udcff.jsonl'], out


def test_a_default_targets_match_counts_only_when_the_account_owns_it():
    # /tmp is every account's: another can make /tmp/pi-* and put a link there, and this one would write masks into the
    # link's target. To a run of another account ('stranger') both matches are another's; root can give one away as well.
    h = Host('owned')
    key = r(40)
    mine, theirs = 'tmp/pi-subagents-mine/a.jsonl', 'tmp/pi-subagents-theirs/b.jsonl'
    h.wr('keys/a', key + '\n')
    h.wr(mine, line('was ' + key))
    h.wr(theirs, line('was ' + key))
    out, rec = h.run(how='stranger', paths=False, state=False)
    assert rec['read'] == 0 and key in h.rd(mine) and key in h.rd(theirs), out
    root = os.geteuid() == 0
    if root:
        os.chown(h.T + '/tmp/pi-subagents-theirs', 65534, 65534)
    out, rec = h.run(how='targets', paths=False)
    assert rec['read'] == 2 - root and key not in h.rd(mine) and (key in h.rd(theirs)) is root, out
    h.wr(theirs, line('was ' + key))
    out, rec = h.run(how='stranger', state=False, paths=h.T + '/tmp/pi-subagents-theirs')  # named with --paths
    assert rec['read'] == 1 and key not in h.rd(theirs), out
    # a match deleted between the glob and the look at its owner (pi's logs in /tmp come and go) is passed over
    real = mod.glob.glob
    mod.glob.glob = lambda p, **k: [h.T + '/gone']
    try:
        assert list(mod.files_under([h.T + '/*'], own=True)) == []
    except FileNotFoundError:
        raise AssertionError('a match gone since the glob ends the run')
    finally:
        mod.glob.glob = real


def test_the_first_folder_in_tmp_has_to_be_the_accounts_own():
    # Another account makes /tmp/claude-<uid> before Claude Code does, and links from it to a folder of this account's that
    # holds a `tasks`: the match is this account's own, the way to it is not. (No test account can make a folder of
    # another's: the owner is put on.)
    real, folder = os.lstat, tempfile.mkdtemp(prefix='claude-scrub-top-', dir='/tmp')
    atexit.register(shutil.rmtree, folder, True)
    os.makedirs(folder + '/s/tasks')
    with open(folder + '/s/tasks/main.yml', 'w') as f:
        f.write('x\n')
    targets = [folder + '/*/tasks']
    assert list(mod.files_under(targets, own=True)) == [folder + '/s/tasks/main.yml']
    mod.os.lstat = lambda p, **k: os.stat_result((*real(p)[:4], mod.UID + 1, *real(p)[5:])) if p == folder else real(p, **k)
    try:
        assert list(mod.files_under(targets, own=True)) == []
        assert list(mod.files_under(targets)) == [folder + '/s/tasks/main.yml']  # named with --paths
    finally:
        mod.os.lstat = real
    # a store in the home counts whoever owns it: root's run in a container that shares its user's folder read nothing
    store = tempfile.mkdtemp(prefix='claude-scrub-home-', dir='/dev/shm')
    atexit.register(shutil.rmtree, store, True)
    with open(store + '/a.jsonl', 'w') as f:
        f.write('{}\n')
    mod.UID += 1
    try:
        assert list(mod.files_under([store], own=True)) == [store + '/a.jsonl'] and list(mod.files_under(targets, own=True)) == []
    finally:
        mod.UID -= 1


def test_a_file_put_in_a_walked_ones_place_is_not_written():
    # Claude Code renames a new ~/.claude.json over the old one often, while it runs: a --paths run that had walked the
    # old one masked the keys in the new one, the live file. And an account that may write in a folder that is cleaned can
    # put a link there after the walk.
    h = Host('swapped')
    key = r(40)
    h.wr('keys/a', key + '\n')
    h.wr('login', key + '\n')
    h.wr('new', key + '\n')
    h.wr('sess/a.jsonl', line('was ' + key))
    out, rec = h.run(how='renamed', paths=h.T)
    assert h.rd('login') == h.rd('keys/a') == key + '\n' and key not in h.rd('sess/a.jsonl'), out
    h.wr('sess/a.jsonl', line('was ' + key))
    h.wr('other', line('was ' + key))  # a file that nobody looked at, at a walked file's name
    out, rec = h.run(how='moved')
    assert key in h.rd('sess/a.jsonl') and f'   busy: {h.T}/sess/a.jsonl\n' in out, out
    h.wr('theirs', line('was ' + key))
    os.symlink(h.T + '/theirs', h.T + '/link')
    out, rec = h.run(how='linked')
    assert key in h.rd('theirs') and f'   busy: {h.T}/sess/a.jsonl\n' in out, out


def test_a_files_name_makes_no_line_of_a_runs_output():
    # A line break and what looks like a pass record in a name: a program that reads the journal took it for one
    h = Host('forged')
    key = r(40)
    h.wr('keys/a\n' + mod.PASS_RECORD + '{}', key + '\n')
    h.wr('sess/a\n' + mod.PASS_RECORD + '{}', key + '\n')
    out, rec = h.run('--dry-run', state=False)
    assert rec['read'] == 1 and out.count('\n' + mod.PASS_RECORD) == 1 and out.count(mod.PASS_RECORD) > 3, out


def test_paths_takes_a_name_that_is_there_as_it_is():
    # `[id]` is a folder's name in many web projects; read as a pattern, it named the folder `i`, which was masked instead
    h = Host('names')
    key = r(40)
    h.wr('keys/a', key + '\n')
    for name in ('app/[id]/a.txt', 'app/i/a.txt', 'app/x1/a.txt'):
        h.wr(name, key + '\n')
    h.run(paths=h.T + '/app/[id]', state=False)
    assert key not in h.rd('app/[id]/a.txt') and key in h.rd('app/i/a.txt')
    h.run(paths=h.T + '/app/x[0-9]', state=False)  # no such name: a pattern, as ever
    assert key not in h.rd('app/x1/a.txt') and key in h.rd('app/i/a.txt')


def test_a_database_is_read_whatever_characters_its_folder_has():
    h = Host('uri')
    key = r(40)
    h.wr('keys/a', key + '\n')
    for name in ('bk#1', 'bk?mode=rwc', 'bk%41'):
        os.makedirs(f'{h.T}/{name}')
        with sqlite3.connect(f'{h.T}/{name}/opencode.db') as conn:
            conn.execute('create table part (data text)')
            conn.execute('insert into part values (?)', ('was ' + key,))
        conn.close()
        out, rec = h.run(paths=f'{h.T}/{name}', state=False)
        assert rec['stored'] == {'keys/a': {'other': 1}} and not os.path.exists(h.T + '/bk'), (name, out)


def test_a_linked_folder_is_cleaned_and_what_gave_nothing_is_named():
    # Sessions moved to another disk, with a link in their place: each run read 0 files and exited 0, and nothing was cleaned
    h = Host('moved')
    key = r(40)
    h.wr('keys/a', key + '\n')
    h.wr('disk/p/a.jsonl', line('was ' + key))
    os.symlink(h.T + '/disk', h.T + '/store')
    os.symlink(h.T + '/disk', h.T + '/disk/p/loop')  # one inside is not followed
    out, rec = h.run(how='targets', paths=False)
    assert rec['read'] == 1 and key not in h.rd('disk/p/a.jsonl'), out
    assert h.run(how='targets', paths=False)[1]['read'] == 1  # its own masks gave the file a new time
    assert h.run(how='targets', paths=False)[1]['read'] == 0 and list(h.state()['points']) == [h.T + '/store/p/a.jsonl']
    os.rename(h.T + '/disk', h.T + '/gone')  # the disk is not mounted: said, but not that the other target is not there
    out, rec = h.run(how='targets', paths=False, rc=1)
    assert f'\n   {h.T}/store: not read: no such file\n' in out and out.count('not read: ') == 1, out
    assert 'moved/store' in rec['unread'], rec  # another program reads the record, not the lines above it
    h.wr('gone/p/a.jsonl', line('was ' + key))
    for name in ('typo', 'x*', 'store'):
        out, rec = h.run(paths=f'{h.T}/{name}', state=False, rc=1)
        assert f'\n   {h.T}/{name}: not read: no such file\n' in out and rec['read'] == 0, out
    os.symlink(h.T + '/gone/p/a.jsonl', h.T + '/file')  # a link to a file too
    h.run(paths=h.T + '/file', state=False)
    assert key not in h.rd('gone/p/a.jsonl')
    if os.geteuid():  # root may list any folder
        h.wr('shut/store/a.jsonl', line('was ' + key))
        os.unlink(h.T + '/store')
        h.wr('store/in/a.jsonl', line('was ' + key))
        os.chmod(h.T + '/shut', 0)
        os.chmod(h.T + '/store/in', 0)
        out, rec = h.run(how='targets', paths=False, rc=1)
        for name in ('shut/store', 'store/in'):
            os.chmod(f'{h.T}/{name.replace("/store", "")}', 0o700)
            assert f'\n   {h.T}/{name}: not read: error PermissionError\n' in out, out


def test_a_search_whose_worker_died_is_done_again():
    h = Host('died')
    new = r(40)
    h.wr('sess/die.jsonl', line('x' * 50) * 200)  # the biggest file: the pool takes it first
    for i in range(12):
        h.wr(f'sess/f{i}.jsonl', line('was ' + new) + line('y'))
    h.wr('sess/canary.jsonl', line('nothing'))
    h.ready()
    h.canary('canary.jsonl', 'die.jsonl')
    before = h.rd('state.json')
    h.wr('keys/new', new + '\n')
    tok = token()
    h.wr('sess/f1.jsonl', line('grown ' + tok), 'a')
    out, rec = h.run(how='die', rc=1)
    assert 'error worker died: ' + h.T + '/sess/die.jsonl' in out and rec['why'] == 'keys', out
    assert h.rd('state.json') == before  # nothing is saved: the last run's `known`, points and start stand
    out, rec = h.run()
    assert rec['why'] == 'keys' and sources(out) == ['keys/new'], out
    assert not any(new in h.rd(f'sess/f{i}.jsonl') for i in range(12)) and tok not in h.rd('sess/f1.jsonl')
    assert h.unscanned() == ['canary.jsonl', 'die.jsonl'], h.unscanned()  # and no file is scanned whole for it
    # in a run that is no key search the state is saved as before, the files left in retry
    h.run()
    h.wr('sess/die.jsonl', line('more'), 'a')
    h.run(how='die', rc=1)
    assert h.T + '/sess/die.jsonl' in h.state()['retry']


def test_a_run_tells_what_it_masked_though_its_state_is_not_saved():
    # A mask needs no room on a full disk, the state's new file does. Saved first, a save that failed, or a kill at it, left
    # a key masked and no record of it, and no later run finds it there: the record goes out first, past every buffer.
    for how, rc in (('full', 1), ('killed', -9)):
        h = Host('unsaved-' + how)
        key = r(40)
        h.wr('keys/k', key + '\n')
        h.wr('sess/a.jsonl', line('was ' + key))
        out, rec = h.run(how=how, rc=rc)
        assert key not in h.rd('sess/a.jsonl') and not os.path.exists(h.state_path), out
        assert rec and rec['stored'] == {'keys/k': {'other': 1}}, out


def test_a_search_that_is_stopped_or_dry_saves_nothing():
    h = Host('stopped')
    new = r(40)
    h.wr('sess/a.jsonl', line('was ' + new))
    h.wr('sess/b.jsonl', line('was ' + new))
    h.ready()
    before = h.rd('state.json')
    h.wr('keys/new', new + '\n')
    out, rec = h.run('--dry-run')
    assert rec['why'] == 'keys' and h.rd('state.json') == before and new in h.rd('sess/a.jsonl'), out
    h.run(how='stop', rc=-9)
    assert h.rd('state.json') == before and new in h.rd('sess/a.jsonl') + h.rd('sess/b.jsonl')  # stopped part way
    h.wr('sess/late.jsonl', line('late ' + new))
    out, rec = h.run()
    assert rec['why'] == 'keys' and not any(new in h.rd(f'sess/{n}.jsonl') for n in ('a', 'b', 'late')), out


def test_a_file_a_search_could_not_finish_is_read_whole_by_the_next_run():
    h = Host('held')
    new, tok = r(40), token()
    for name in ('held', 'shut', 'waits'):
        h.wr(f'sess/{name}.jsonl', line('was ' + new) + line('z'))
    h.ready()
    h.canary('held.jsonl', 'shut.jsonl')
    # a file the last run could not finish, in retry: its new lines are no scanned text, whatever its ctime
    h.wr('sess/waits.jsonl', line('GITHUB ' + tok), 'a')
    with open(h.T + '/sess/waits.jsonl', 'a'):
        h.run()
    assert h.state()['retry'] == [h.T + '/sess/waits.jsonl'] and h.T + '/sess/waits.jsonl' in h.state()['points']
    time.sleep(0.05)
    h.put(started=time.time_ns())
    h.wr('keys/new', new + '\n')
    os.chmod(h.T + '/sess/shut.jsonl', 0)
    with open(h.T + '/sess/held.jsonl', 'a'):
        out, rec = h.run(rc=0 if os.geteuid() == 0 else 1)  # (root reads a file of mode 0)
    st = h.state()
    assert rec['why'] == 'keys' and tok not in h.rd('sess/waits.jsonl') and new not in h.rd('sess/waits.jsonl'), out
    left = ['held.jsonl'] if os.geteuid() == 0 else ['held.jsonl', 'shut.jsonl']
    assert st['retry'] == [f'{h.T}/sess/{n}' for n in left] and not set(st['retry']) & set(st['points']), st['retry']
    os.chmod(h.T + '/sess/shut.jsonl', 0o644)
    assert all(new in h.rd('sess/' + n) for n in left)
    out, rec = h.run()  # an hourly run, no search: the files are read whole, their old text too
    assert rec['why'] == '' and not any(new in h.rd('sess/' + n) for n in left) and h.unscanned() == [], (out, h.unscanned())
    h.run()
    assert h.state()['retry'] == [] and true_points(h) and len(h.state()['points']) == 3


def test_only_the_program_the_option_or_a_state_that_does_not_read_starts_a_full_pass():
    h = Host('full')
    h.wr('keys/a', r(40) + '\n')
    h.wr('sess/a.jsonl', line('nothing'))
    h.ready()
    good = h.state()
    older = {'started': good['started'], 'fingerprint': 'a' * 64, 'retry': [], 'points': good['points']}  # an older version's
    for name, args, how, change, why, words in (
            ('--full', ['--full'], '', {}, '--full', '--full was given'),
            ('another program', [], 'program', {}, 'program', 'the program changed'),
            ('an older version', [], '', dict(known=None, program=None, fingerprint='a' * 64), 'program', 'the program changed'),
            ('a `known` that does not read', [], '', dict(known={'salt': 'x', 'values': []}), 'no state', 'no state of an earlier run that reads'),
            ('no `known`', [], '', dict(known=None), 'no state', 'no state of an earlier run that reads')):
        h.ready()
        h.canary('a.jsonl')
        h.put(**change)
        if name == 'an older version':
            assert set(h.state()) == set(older)
        out, rec = h.run(*args, how=how)
        assert rec['full'] and rec['why'] == why and out.splitlines()[1] == '   all files: ' + words, (name, out)
        assert h.unscanned() == [], name
        assert set(h.state()) == {'started', 'program', 'fingerprint', 'known', 'retry', 'points'}, name
    # the program's hash is of its bytes: a comment line more is another program
    copy, path, was = h.T + '/claude_scrub.py', mod.__file__, mod.program_hash()
    shutil.copyfile(TOOL, copy)
    mod.__file__ = copy
    try:
        assert mod.program_hash() == was
        with open(copy, 'a') as f:
            f.write('# a comment\n')
        assert mod.program_hash() != was
    finally:
        mod.__file__ = path
    h.canary('a.jsonl')
    h.wr('state.json', '{"started": ')  # a state cut short
    out, rec = h.run()
    assert rec['why'] == 'no state' and h.unscanned() == [], out
    # a full pass that finds a key stored since says why it was full, not that a key changed, and searches nothing apart
    h.canary('a.jsonl')
    h.wr('keys/b', r(40) + '\n')
    out, rec = h.run('--full')
    assert rec['why'] == '--full' and sources(out) is None and h.unscanned() == [], out
    assert h.run()[1]['why'] == ''
    # a run that keeps no state says nothing of one
    out, rec = h.run(state=False)
    assert rec['full'] and 'all files:' not in out, out


def test_a_run_whose_program_was_replaced_records_the_one_it_ran():
    # A run that began just before its file was replaced scans under the old rules. Were the new file's hash in its state,
    # the full pass that must follow would never come.
    h = Host('replaced')
    h.tool = h.T + '/claude_scrub.py'
    shutil.copyfile(TOOL, h.tool)
    h.wr('sess/a.jsonl', line('nothing'))
    h.ready()
    h.run(how='replaced')
    out, rec = h.run()
    assert rec['full'] and rec['why'] == 'program', out


def test_the_state_holds_no_value_and_nothing_a_short_one_is_guessed_from_quickly():
    h = Host('state')
    short = 'hunter22'
    h.wr('keys/a', short + '\n')
    h.wr('sess/a.jsonl', line('nothing'))
    h.run()
    raw, st = h.rd('state.json'), h.state()
    assert short not in raw and '/keys/' not in raw and os.stat(h.state_path).st_mode & 0o777 == 0o600, raw
    salt = bytes.fromhex(st['known']['salt'])
    assert len(salt) == 16 and st['known']['values'] == [hashlib.scrypt(short.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=16).hex()]
    # its only value is the short one, so a fast hash of it, alone or with the program, the salt or a NUL, would give it away
    with open(TOOL, 'rb') as f:
        program = f.read()
    v, quick = short.encode(), set()
    for before in (b'', program, program + b'\0', b'\0', salt, salt.hex().encode(), hashlib.sha256(program).digest()):
        for after in (b'', b'\0', b'\n', salt):
            for algorithm in ('sha256', 'md5', 'sha1', 'blake2b', 'sha512'):
                quick.add(hashlib.new(algorithm, before + v + after).hexdigest())
    fields = [st['fingerprint'], st['program'], *st['known']['values']]
    assert not any(q.startswith(x) or x.startswith(q) for q in quick for x in fields), 'a fast hash of the value'
    # two states of the same key share neither a salt nor a hash
    h2 = Host('state2')
    h2.wr('keys/a', short + '\n')
    h2.run()
    assert not {st['fingerprint'], *st['known']['values'], st['known']['salt']} & {
        h2.state()['fingerprint'], *h2.state()['known']['values'], h2.state()['known']['salt']}


def test_an_opencode_database_nobody_wrote_is_not_scanned_again():
    # Root's opening of a database in WAL mode, even to read it (harvest does, each run), moves its -wal's ctime (a chown
    # to the database's owner), and every hourly run then scanned the whole database. Here a chmod moves it.
    h = Host('wal')
    path = h.T + '/sess/opencode.db'
    db = sqlite3.connect(path, isolation_level=None)
    db.execute('pragma journal_mode=wal')
    db.execute('create table part (id integer primary key, data text)')
    db.execute('insert into part (data) values (1)')
    h.ready()
    os.chmod(path + '-wal', 0o600)
    out, rec = h.run()
    assert rec['read'] == 0, out
    tok = token()
    db.execute('insert into part (data) values (?)', (json.dumps({'t': 'GH ' + tok}),))
    assert os.stat(path).st_mtime_ns < h.state()['started'] < os.stat(path + '-wal').st_mtime_ns  # the row waits in the -wal
    out, rec = h.run()
    assert rec['read'] == 1 and not any(tok in str(x) for x, in db.execute('select data from part')), out
    h.run()
    # written without a -wal, or replaced by another file: its own ctime
    db.execute('pragma journal_mode=delete')
    h.ready()
    db.execute('insert into part (data) values (?)', (json.dumps({'t': 'GH ' + tok}),))
    assert not os.path.exists(path + '-wal')
    out, rec = h.run()
    assert rec['read'] == 1 and not any(tok in str(x) for x, in db.execute('select data from part')), out
    db.close()


def database(h, value, name='sess/opencode.db'):
    """A database of opencode's as a running one holds it: WAL mode, the connection returned left open, and a tool part
    rewritten as its output streams in, so that old copies of value lie in freed pages and in the -wal."""
    os.makedirs(os.path.dirname(f'{h.T}/{name}'), exist_ok=True)
    db = sqlite3.connect(f'{h.T}/{name}', isolation_level=None)
    db.execute('pragma journal_mode=wal')
    db.execute('create table if not exists part (id integer primary key, data text)')
    row = db.execute('insert into part (data) values (1)').lastrowid
    for i in range(1, 5):
        db.execute('update part set data=? where id=?', (json.dumps({'t': ('was ' + value + ' ' + 'x' * 6000) * i}), row))
    return db


def copies(h, value, name='sess/opencode.db'):  # of value's bytes, in the database's file and its -wal
    found = 0
    for path in (f'{h.T}/{name}', f'{h.T}/{name}-wal'):
        if os.path.exists(path):
            with open(path, 'rb') as f:
                found += f.read().count(value.encode())
    return found


def hold(db):  # a reader's old snapshot, as a running opencode holds one; `commit` lets it go
    db.execute('begin')
    db.execute('select count(*) from part').fetchone()


def test_a_run_cut_off_once_a_databases_rows_are_masked_leaves_its_clean_up_to_the_next():
    # Once the rows are masked no scan finds the old text again, so the clean-up is noted before the first write. With no
    # earlier state the note is all there is: the next run still says it has none.
    for name, earlier, why in (('applied', True, ''), ('applied-first', False, 'no state')):
        h = Host(name)
        key = r(40)
        h.wr('keys/k', key + '\n')
        h.wr('sess/a.jsonl', line('nothing'))
        if earlier:
            h.ready()
        before = h.state() if earlier else {}
        db = database(h, key)
        h.run(how='applied', rc=-9)
        assert copies(h, key) and h.state() == dict(before, retry=[h.T + '/sess/opencode.db']), h.state()
        out, rec = h.run()
        assert rec['why'] == why and not copies(h, key) and h.state()['retry'] == [], (name, out, copies(h, key))
        db.close()


def test_a_search_whose_worker_died_keeps_the_clean_ups_its_databases_are_owed():
    # Such a run saves no state of its own (the old `known` has to stand), and a reader held each database back.
    h = Host('died-held')
    new, names = r(40), ('sess/opencode.db', 'sess/second/opencode.db')
    h.wr('sess/die.jsonl', line('x' * 50) * 200)
    dbs = [database(h, new, n) for n in names]
    h.ready()
    before = h.state()
    h.wr('keys/new', new + '\n')
    for db in dbs:
        hold(db)
    out, rec = h.run(how='die', rc=1)
    assert rec['why'] == 'keys' and 'error worker died' in out and out.count('held by') == 2, out
    assert h.state() == dict(before, retry=[f'{h.T}/{n}' for n in names]), h.state()
    for db in dbs:
        db.execute('commit')
    assert all(copies(h, new, n) for n in names)
    out, rec = h.run()
    assert rec['why'] == 'keys' and not any(copies(h, new, n) for n in names) and h.state()['retry'] == [], out
    for db in dbs:
        db.close()


def test_a_full_pass_does_the_clean_up_a_database_is_owed():
    h = Host('owed-full')
    key = r(40)
    h.wr('keys/k', key + '\n')
    for args, how, why in ((['--full'], '', '--full'), ([], 'program', 'program')):
        db = database(h, key)
        hold(db)
        out, rec = h.run()
        assert 'held by' in out and h.state()['retry'] == [h.T + '/sess/opencode.db'], out
        db.execute('commit')
        assert copies(h, key)
        out, rec = h.run(*args, how=how)
        assert rec['why'] == why and not copies(h, key) and h.state()['retry'] == [], (why, out, copies(h, key))
        db.close()


def test_the_words_of_the_record_and_the_reason():
    # Other programs read `full` (every file's text was read), and the reason's line is right under the summary
    h = Host('words')
    h.wr('keys/a', r(40) + '\n')
    h.wr('sess/a.jsonl', line('nothing'))
    h.ready()
    h.wr('keys/a', (a := r(40)) + '\n')
    h.wr('keys/b', (b := r(40)) + '\n')
    h.wr('keys/z/c', b + '\n')  # the same value in a second file: the harvest's label is the first one's
    out, rec = h.run()
    assert out.splitlines()[0].startswith('claude-scrub: read 1 all files; rewrote 0, 0 redactions; known values: 2 ('), out
    assert out.splitlines()[1] == ('   all files: stored keys changed; opencode.db gets every rule, other text scanned '
                                   'before was only searched for the new values of keys/a, keys/b'), out
    assert a not in out and b not in out and rec['full'] is True and rec['why'] == 'keys' and rec['read'] == 1, rec


def search(*values):
    """The rules of a run that knows only `values`, and the key search's for them."""
    mod.KNOWN = {v: 'keys/made-up' for v in values}
    mod.RULES = [x for x in mod.compile_rules(mod.KNOWN) if x[0] in ('known', mod.PIECE_RULE)]
    mod.ESCAPED.clear()
    mod.FRESH = mod.fresh_rule(values)


def found(text):
    """(a scan of a JSON line, a scan of the text itself) as (it masks something, the search finds the line)."""
    for raw, as_json in ((line(text).encode(), True), (line(text, ensure_ascii=False).encode(), True), (text.encode(), False)):
        yield bool(mod.chunk_masks(raw, mod.Stats(), as_json)[0]), mod.may_hold_fresh(raw)


def b64(s):
    return base64.b64encode(s.encode()).decode()


def test_the_search_finds_every_form_a_scan_masks():
    head, end = '-----BEGIN ' 'PRIVATE KEY-----', '-----END ' 'PRIVATE KEY-----'
    shapes = (lambda: r(rnd.choice([6, 9, 13, 17, 37, 80]), A62 + '-_'), lambda: r(rnd.choice([6, 9, 13, 21]), string.punctuation + A62 + ' é'),
              lambda: 'sk-ant-' 'api03-' + r(92), lambda: 'github' '_pat_' + r(79), lambda: '7123456789:' 'AA' + r(30),
              lambda: head + '\\n' + 'MIIEvQ' 'IBADAN' 'BgkqhkiG9w0BAQEFAASC' + r(41) + '\\n' + end, lambda: 'API_TOKEN=' + r(40),
              lambda: rnd.choice(('-', '_', '--', '!!!', '#$%&*')) + r(rnd.choice([5, 21])), lambda: 'sk-proj-' + 'ab'[:rnd.randrange(3)],
              lambda: r(23, A62 + '+/') + 'AAAAB3NzaC1yc2EAAAADAQABAAABgQ' + r(11, A62 + '+/'))
    masked, missed = 0, []
    for i in range(400):
        v = shapes[i % len(shapes)]().strip()
        search(v)
        cut = rnd.randrange(8, len(v) + 1)
        forms = {'plain': 'k=' + v + ' x', 'JSON': json.dumps({'k': v}), 'JSON three deep': json.dumps(json.dumps(json.dumps({'k': v}))),
                 'URL': '?k=' + urllib.parse.quote(v, safe='') + '&', 'JSON in a URL': urllib.parse.quote(json.dumps({'k': v})),
                 'HTML': '<i>' + html.escape(v) + '</i>', 'shell': "'" + v.replace("'", "'\\''") + "'", 'a head cut': v[:cut] + ' ',
                 'a tail cut': ' ' + v[-cut:], 'base64': b64('x' * (i % 3) + '=' + v + '\n'), 'base64, its start cut': b64('x' * 40 + '=' + v)[i % 20:]}
        if v[2] not in '\\^' and v[-4] not in '\\^':  # (else a code would follow the value's own backslash or caret)
            forms['colour'] = v[:3] + '\x1b[01;31m' + v[3:-3] + '\x1b[0m' + v[-3:]
        for form, t in forms.items():
            for hit, sent in found(t):
                masked += hit
                if hit and not sent:
                    missed.append((form, v))
    assert masked > 10_000 and not missed, (masked, missed[:5])


def test_a_search_word_is_never_a_short_common_one():
    # Two characters at most are left out before a word's first letter: more would leave a word that every line holds, and
    # the search would send every line to the scan
    for v in ('!!!!!!!ab', '-------x7', '#$%&*+ab', '~~~~~~~~~a', '+++++++++1'):
        search(v)
        assert all(hit and sent for hit, sent in found('k ' + v + ' end')), v
        assert not mod.may_hold_fresh(b'a line of words: ab x7 a 1 a1 7 ab\n'), v
    search('sk-ant-' 'api03-' + r(92))  # nor a vendor's public header, which rules and docs name
    assert not mod.may_hold_fresh(b"a rule: 'sk-ant-" b"api03-[A-Za-z0-9]{80,}'")
    search('sk-proj-')  # a header alone: nothing past it to search for, so its last eight characters
    assert mod.may_hold_fresh(b'sk-proj-abc') and not mod.may_hold_fresh(b'sk-ant-api03')


tests = (test_a_new_key_is_masked_in_every_old_file_by_the_next_run_with_no_full_scan, test_a_removed_key_starts_no_reading,
         test_an_hourly_run_with_nothing_new_computes_one_hash_and_reads_nothing,
         test_a_new_key_is_found_whatever_its_files_times_said,
         test_a_database_of_stored_keys_unreadable_for_one_run_loses_none,
         test_a_key_a_program_rewrites_starts_no_search_and_a_key_file_is_the_way_out,
         test_a_folder_moved_into_the_stores_is_read_whole_and_only_its_other_files_wait,
         test_a_folder_put_aside_while_a_key_was_found_new_is_masked_by_the_next_run,
         test_a_pipe_or_a_socket_in_a_store_is_passed_over, test_a_name_that_is_no_utf_8_ends_no_run,
         test_a_default_targets_match_counts_only_when_the_account_owns_it,
         test_the_first_folder_in_tmp_has_to_be_the_accounts_own, test_a_file_put_in_a_walked_ones_place_is_not_written,
         test_a_files_name_makes_no_line_of_a_runs_output, test_paths_takes_a_name_that_is_there_as_it_is,
         test_a_database_is_read_whatever_characters_its_folder_has,
         test_a_linked_folder_is_cleaned_and_what_gave_nothing_is_named,
         test_a_search_whose_worker_died_is_done_again, test_a_search_that_is_stopped_or_dry_saves_nothing,
         test_a_run_tells_what_it_masked_though_its_state_is_not_saved,
         test_a_file_a_search_could_not_finish_is_read_whole_by_the_next_run,
         test_only_the_program_the_option_or_a_state_that_does_not_read_starts_a_full_pass,
         test_a_run_whose_program_was_replaced_records_the_one_it_ran,
         test_the_state_holds_no_value_and_nothing_a_short_one_is_guessed_from_quickly,
         test_an_opencode_database_nobody_wrote_is_not_scanned_again,
         test_a_run_cut_off_once_a_databases_rows_are_masked_leaves_its_clean_up_to_the_next,
         test_a_search_whose_worker_died_keeps_the_clean_ups_its_databases_are_owed,
         test_a_full_pass_does_the_clean_up_a_database_is_owed, test_the_words_of_the_record_and_the_reason,
         test_the_search_finds_every_form_a_scan_masks,
         test_a_search_word_is_never_a_short_common_one)
if __name__ == '__main__':
    for test in tests:
        t0 = time.perf_counter()
        test()
        print(f'{test.__name__} ok ({time.perf_counter() - t0:.1f} s)', flush=True)
    print('ALL OK')

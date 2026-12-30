#!/usr/bin/env python3
"""The list of a machine's own secret sources (~/.config/claude-scrub/sources; README.md, "Your own files"), the home
folder every list is read under, the edit guard's sign of the program's own source, and the launcher. Every key is made up, from a
generator with a fixed seed, and every file lies in a folder of the test's own; the program runs through isolated.py, which
gives it a home there, so no real store is read. Prints `<test> ok (N s)` for each test, then `ALL OK`."""
import atexit, hashlib, json, os, random, re, shutil, signal, sqlite3, stat, string, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import isolated

REPO = os.path.dirname(HERE)
TOOL = REPO + '/bin/claude_scrub.py'
# in /tmp itself, whatever TMPDIR says: Host.tool gives the first folder under /tmp to the program's account
T = os.path.realpath(tempfile.mkdtemp(prefix='claude-scrub-lists-', dir='/tmp'))
atexit.register(shutil.rmtree, T, True)
for _sig in (signal.SIGTERM, signal.SIGINT):  # the tree goes then too: atexit runs on SystemExit
    signal.signal(_sig, lambda sig, frame: sys.exit(128 + sig))
ROOT = os.geteuid() == 0  # whose reads a mode of 000 does not stop
rnd = random.Random(1222)
A62 = string.ascii_letters + string.digits
MARK = '[REDACTED:' + 'github-token]'


def key(n=24):
    return 'q' + ''.join(rnd.choice(A62) for _ in range(n)) + '7'


def write(path, text, mode='w'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode) as f:
        f.write(text)


class NotHere(Exception):
    """This machine can't run the case; its reason is printed."""


class Host:
    """An account of its own: home/ with a key folder, srv/ with a one-key file and a config, which only the list can
    name, and one session."""

    def __init__(self, name):
        self.T = T + '/' + name
        self.home, self.srv = self.T + '/home', self.T + '/srv'
        self.list, self.session = self.home + '/.config/claude-scrub/sources', self.home + '/.claude/projects/p/s.jsonl'
        self.keys = {'folder': key(), 'one': key(), 'config': key()}
        write(self.home + '/keys/x', self.keys['folder'] + '\n')
        write(self.srv + '/a b/tok', self.keys['one'] + '\n')
        write(self.srv + '/app/.env', f'PORT=8080\nAPI_TOKEN={self.keys["config"]}\n')
        self.lines = f'secret-file {self.srv}/a b/tok\nconfig-file {self.srv}/*/.env\n'
        write(self.session, json.dumps({'a': 'x'}) + '\n')
        write(self.T + '/clean.txt', 'nothing\n')
        os.makedirs(os.path.dirname(self.list))
        self.here, self.prog, self.account = HERE, TOOL, {}

    def shut(self, *paths):
        """Makes the program's account another one than root, which may not read paths: the test's own when it is not root;
        else nobody, to whom everything here then belongs but these files, root's own (as a unit's in /etc)."""
        if not ROOT:
            for p in paths:
                os.chmod(p, 0)
            return
        if not os.stat('/dev/shm').st_mode & stat.S_IWOTH:  # a sandbox's own can be root's alone
            raise NotHere('another account can not write in /dev/shm here, where the workers\' locks lie')
        os.chmod(T, 0o755)
        shutil.copytree(HERE, self.T + '/copy/tests')  # the repo itself may lie where nobody can't go
        shutil.copy(TOOL, self.T + '/copy/claude_scrub.py')
        self.here, self.prog = self.T + '/copy/tests', self.T + '/copy/claude_scrub.py'
        self.account = {'user': 65534, 'group': 65534, 'extra_groups': []}
        for d, _, names in os.walk(self.T):
            for p in [d, *(os.path.join(d, n) for n in names)]:
                os.chown(p, *((0, 0) if p in paths else (65534, 65534)), follow_symlinks=False)
        for p in paths:
            os.chmod(p, 0o600)

    def tool(self, *args, stdin=None, rc=None, cwd=None):
        # a run leaves a match in /tmp alone when another account owns the first folder under /tmp on the way (anothers):
        # that folder of the test's own is the other account's while it runs
        if self.account:
            os.chown(T, 65534, 65534)
        try:
            p = subprocess.run([sys.executable, '-I', self.here + '/isolated.py', '--lists', self.prog, *args], input=stdin,
                               text=True, capture_output=True, env={'HOME': self.home, 'PATH': os.environ['PATH']}, timeout=300,
                               cwd=cwd, **self.account)
        finally:
            if self.account:
                os.chown(T, 0, 0)
        assert rc is None or p.returncode == rc, (args, p.returncode, p.stdout, p.stderr)
        return p

    def showing(self, text):  # which of the keys show
        return {name for name, k in self.keys.items() if k in text}

    def hook(self):
        """Which keys show in a tool result that holds each. No answer passes the result through, so all of them do."""
        event = {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_response': {'stdout': ' '.join(self.keys.values())}}
        p = self.tool('hook', stdin=json.dumps(event), rc=0)
        assert not p.stderr, p.stderr
        return self.showing(p.stdout) if p.stdout else set(self.keys)

    def run(self, *args, rc=0, cwd=None):
        """(its output, its pass record)"""
        p = self.tool('--workers', '2', *args, rc=rc, cwd=cwd)
        assert not p.stderr, p.stderr
        return p.stdout, json.loads(p.stdout.rsplit('claude-scrub pass: ', 1)[1])

    def check(self, *paths):
        """(its exit status, {secret source: why it was not read})"""
        p = self.tool('check', '--workers', '1', *(paths or [self.T + '/clean.txt']))
        assert not p.stderr, p.stderr
        return p.returncode, dict(m.groups() for m in re.finditer(r'^secrets from (.*): not read: (.*)$', p.stdout, re.M))

    def unread(self):
        """What the hook lets show, and what a run (twice: not only the first says so) and check say was not read."""
        first, again = self.run(), self.run()
        assert first[1]['unread'] == again[1]['unread'], (first, again)
        said = dict(m.groups() for m in re.finditer(r'^   secrets from (.*?): (\D.*)$', again[0], re.M))
        assert sorted(said) == again[1]['unread'], again
        code, unread = self.check()
        assert code == (3 if unread else 0) and len(unread) == len(said), (code, unread, said)
        assert {name.replace(self.home + '/.config/', ''): why for name, why in unread.items()} == said, (unread, said)
        return self.hook(), said


# ---------------------------------------------------------------- the lists themselves
# claude_scrub.py's own lists, written out: what a public program puts into its user's home or /etc, and the key folder.
# A machine's own sources stand in its list alone.
OWN = {
    'SOURCES': {
        'bare': ['/home/me/keys/**', '/home/me/.ansible/galaxy_token', '/run/housekeepd/cli.token'],
        'structured': [
            '/home/me/.git-credentials', '/home/me/.claude/.credentials.json', '/home/me/.pi/agent/auth.json',
            '/home/me/.config/cursor/auth.json', '/home/me/.local/share/opencode/auth.json',
            '/home/me/.config/trmnl-token-meter/credentials.json', '/home/me/.config/gh/hosts.yml', '/home/me/.docker/config.json',
            '/etc/systemd/system/*.service', '/home/me/.config/systemd/user/*.service',
            '/home/me/.config/opencode/service.json', '/home/me/.local/state/opencode/service.json',
            '/home/me/.config/opencode/opencode.json', '/home/me/.config/opencode/opencode.jsonc', '/home/me/.pi/agent/mcp.json',
            '/home/me/.cursor/mcp.json', '/home/me/.pi/agent/mcp-auth.json', '/home/me/.cursor/projects/mcp-auth.json',
            '/home/me/.cursor/projects/*/mcp-auth.json', '/home/me/.grok/auth.json', '/home/me/.grok/mcp_credentials.json',
            '/home/me/.grok/auth-xai-subscription-token.json', '/etc/housekeepd/housekeepd.toml'],
        'housekeepd': ['/etc/housekeepd/housekeepd.toml'],
        'claude_configs': ['/home/me/.claude.json*', '/home/me/.claude/settings.json', '/home/me/.claude/settings.local.json'],
        'opencode_db': ['/home/me/.local/share/opencode/opencode.db'],
        'pi_models': ['/home/me/.pi/agent/models.json'],
        'list': ['/home/me/.config/claude-scrub/sources']},
    'ROTATING': {'/run/housekeepd/cli.token', '/home/me/.claude/.credentials.json', '/home/me/.config/cursor/auth.json',
                 '/home/me/.config/trmnl-token-meter/credentials.json', '/home/me/.config/opencode/service.json',
                 '/home/me/.local/state/opencode/service.json', '/home/me/.pi/agent/mcp-auth.json',
                 '/home/me/.cursor/projects/mcp-auth.json', '/home/me/.cursor/projects/*/mcp-auth.json',
                 '/home/me/.grok/auth.json', '/home/me/.grok/mcp_credentials.json',
                 '/home/me/.grok/auth-xai-subscription-token.json'},
    'PARTLY_ROTATING': {'/home/me/.pi/agent/auth.json', '/home/me/.local/share/opencode/auth.json'},
    'TARGETS': [
        '/home/me/.claude/projects', '/home/me/.claude/history.jsonl', '/home/me/.claude/paste-cache',
        '/home/me/.claude/jobs/*/*.json*', '/home/me/.claude/tasks', '/home/me/.claude/sessions/*.json',
        '/home/me/.claude/security/log.txt*', '/home/me/.claude/daemon.log', '/home/me/.claude/feedback', '/home/me/.claude/downloads',
        '/tmp/claude-1000/*/*/tasks', '/home/me/.claude/plugins/store/cc-plugin-you-should-know_*.json',
        '/home/me/.claude/side-look', '/home/me/.pi/agent/sessions', '/home/me/.pi/agent/missions',
        '/home/me/.local/share/opencode/opencode.db', '/home/me/.local/share/opencode/log', '/home/me/.local/share/opencode/shell',
        '/home/me/.local/share/opencode/tool-output', '/home/me/.local/state/opencode/*history*', '/tmp/pi-bash-*.log',
        '/tmp/pi-subagents-*'],
    'STATE': '/home/me/.local/state/claude-scrub/state.json'}


def test_the_programs_own_lists_are_these():
    mod = isolated.load(TOOL, '/home/me', uid=1000)
    assert {kind: sorted(paths) for kind, paths in mod.SOURCES.items()} \
        == {kind: sorted(paths) for kind, paths in OWN['SOURCES'].items()}
    for name in ('ROTATING', 'PARTLY_ROTATING', 'TARGETS', 'STATE'):
        assert getattr(mod, name) == OWN[name], name


def test_every_list_is_under_the_accounts_home_and_number():
    home = '/home/some one'
    mod = isolated.load(TOOL, home, uid=4321)
    lists = [*mod.SOURCES.values(), mod.ROTATING, mod.PARTLY_ROTATING, mod.TARGETS, [mod.STATE]]
    assert not [p for paths in lists for p in paths if p.startswith(('~', '/root')) or '/claude-0/' in p], lists
    assert home + '/keys/**' in mod.SOURCES['bare'] and home + '/.pi/agent/mcp-auth.json' in mod.ROTATING
    assert mod.rotates(home + '/.cursor/projects/x/mcp-auth.json') and not mod.rotates('/root/.cursor/projects/x/mcp-auth.json')
    for path, store in ((home + '/.claude/projects/p/s.jsonl', 'transcripts'), (home + '/.pi/agent/missions/a', 'pi-missions'),
                        (home + '/.local/share/opencode/opencode.db', 'opencode-db'), ('/tmp/claude-4321/a/b/tasks/t', 'task-outputs'),
                        (home + '/.local/state/opencode/prompt-history.jsonl', 'opencode-state'), ('/tmp/pi-bash-1.log', 'pi-tmp'),
                        ('/tmp/claude-0/a/b/tasks/t', 'other'), ('/root/.claude/projects/p/s.jsonl', 'other')):
        assert mod.store_of(path) == store, (path, mod.store_of(path))
    # a match in /tmp counts when the account owns it, whoever that is
    write(T + '/tmp/pi-subagents-a/b.jsonl', '{}\n')
    mine = isolated.load(TOOL, home)
    assert list(mine.files_under([T + '/tmp/pi-*'], own=True)) == [T + '/tmp/pi-subagents-a/b.jsonl']
    assert list(mod.files_under([T + '/tmp/pi-*'], own=True)) == []  # to account 4321 it is another's


def test_the_home_folder_is_the_password_files():
    # A hook or a push started with another $HOME still reads the stored keys. $HOME only for an account with no entry in
    # the password file, and /root with neither: `~` stays a folder's name nowhere.
    code = '''
import pwd, sys
sys.path.insert(0, sys.argv[1])
entry = sys.argv[2]
if entry != 'real':
    class Entry: pw_dir = entry
    def getpwuid(uid):
        if entry == 'none':
            raise KeyError(uid)
        return Entry
    pwd.getpwuid = getpwuid
import claude_scrub as mod  # loading it reads no source
print(mod.HOME, mod.STATE)
'''
    def home(entry, env):
        p = subprocess.run([sys.executable, '-I', '-B', '-c', code, REPO + '/bin', entry], env=env, capture_output=True, text=True, check=True)
        at, state = p.stdout.split()
        assert state == at + '/.local/state/claude-scrub/state.json', p.stdout
        return at
    import pwd
    elsewhere = {'HOME': '/elsewhere'}
    assert home('/home/me', elsewhere) == '/home/me' and home('/home/me', {}) == '/home/me'
    assert home('none', elsewhere) == '/elsewhere' and home('none', {}) == home('none', {'HOME': ''}) == '/root'
    try:
        assert home('real', elsewhere) == pwd.getpwuid(os.getuid()).pw_dir
    except KeyError:
        assert home('real', elsewhere) == '/elsewhere'


# ---------------------------------------------------------------- a line
def test_each_spelling_of_a_line_is_read_and_stays_so():
    # A list line's form is an API: one accepted once stays accepted.
    d = T + '/spellings'
    mod = isolated.load(TOOL, d + '/home')
    path = d + '/list'

    def listed(text):
        write(path, text, 'wb')
        mod.SOURCES = {'list': [path]}
        named, unread = mod.listed()
        assert {where for entries in named.values() for _, where in entries} | {where for where, _ in unread} \
            <= {path} | {f'{path} line {n + 1}' for n in range(text.count(b'\n') + 1)}, (named, unread)
        return {kind: [p for p, _ in entries] for kind, entries in named.items()}, [where for where, _ in unread]
    for word, kind in (('secret-file', 'bare'), ('config-file', 'structured')):
        what, file = word.split('-')
        words = [word, word.upper(), word.title(), what + '_' + file, what + ' ' + file, what + '\t' + file, word + 's',
                 what + file, what.title() + file.title()]
        words += ['secrets-file', 'secrets_files', 'secretsfile'] if kind == 'bare' else []
        for w in words:
            for between in (' ', '\t', '   ', ':', '=', ': ', ' = ', ' : '):
                for to in ('/srv/x', '~/x', '/srv/a b/*.env', '/srv/**', '/srv/x"y', "/srv/it's"):
                    for wrap in ('%s', '"%s"', "'%s'", '%s  ', '  %s') if to[-1] != 's' else ('%s',):
                        line = (w + between + wrap % to) if wrap != '  %s' else '  ' + w + between + to
                        want = to.replace('~', mod.HOME) if to[0] == '~' else to
                        for form in (b'%s', b'%s\n', b'%s\r\n', b'\xef\xbb\xbf%s\n'):
                            got = listed(form % line.encode())
                            assert got == ({**{'bare': [], 'structured': []}, kind: [want]}, []), (line, got)
    # comments and empty lines are no lines; a name that is no UTF-8 is kept as its bytes
    assert listed(b'# mine\n\n   \n  # secret-file /x\r\n#secret-file /x\n') == ({'bare': [], 'structured': []}, [])
    assert listed(b'# nothing to name') == ({'bare': [], 'structured': []}, [])
    for emptied in (b'', b'\n', b' \t\r\n\n', b'\xef\xbb\xbf', b'\xef\xbb\xbf\n'):
        assert listed(emptied) == ({'bare': [], 'structured': []}, [path]), emptied
    assert listed(b'secret-file /srv/caf\xe9\n')[0]['bare'] == [os.fsdecode(b'/srv/caf\xe9')]
    # Anything else is said, by its line's number, and the lines around it are read.
    for bad in ('confg-file /srv/x', 'secret-file', 'secret-file srv/x', 'secret-file $HOME/x', '/srv/x', 'config-file "/srv/x',
                'secret-file/srv/x', 'secretfile/srv/x', 'markers-in /srv', 'export secret-file /srv/x',
                'secret-file ~other/x', '\0', 'config-file /srv/**/.env', 'secret-file /srv/**x', 'secret-file ~/a**',
                'config-file "/srv/**/**"', 'secret-file /srv/**/', 'secret-file /srv/***'):
        got = listed(f'secret-file /a\n{bad}\nconfig-file /b\n'.encode())
        assert got == ({'bare': ['/a'], 'structured': ['/b']}, [path + ' line 2']), (bad, got)
    # a line of any length takes no time to speak of (each of these took minutes with a pattern that reads blanks twice)
    t = time.process_time()
    listed(b'secret-file /a' + b' ' * 200_000 + b'b\nsecret-file' + b' :=' * 70_000 + b'\nsecret-file "/' + b'" ' * 100_000 + b'\n')
    assert time.process_time() - t < 5, time.process_time() - t


def test_the_list_masks_what_it_names():
    h = Host('named')
    write(h.list, h.lines)
    assert h.unread() == (set(), {})
    write(h.session, json.dumps({'a': ' '.join(h.keys.values())}) + '\n')
    p = h.tool('check', '--workers', '1', h.session)
    assert p.returncode == 1 and 'known:a b/tok' in p.stdout and 'known:app/.env' in p.stdout, p.stdout
    _, rec = h.run()
    assert not h.showing(open(h.session).read()) and rec['stored'] == {'keys/x': {'transcripts': 1}, 'a b/tok': {'transcripts': 1},
                                                                       'app/.env': {'transcripts': 1}}, rec
    assert h.check(h.session) == (0, {})


# ---------------------------------------------------------------- when the list, or a line, is wrong
SOME = {'one', 'config'}  # what only the list names


def test_a_list_that_is_not_there_or_not_read_is_named_by_every_run_and_check():
    h = Host('lost')
    h.run()
    name, gone = 'claude-scrub/sources', 'no such file: make it, with a comment in it when there is nothing to name'
    assert h.unread() == (SOME, {name: gone})
    os.symlink(h.T + '/nowhere', h.list)  # a dangling link is no list
    assert h.unread() == (SOME, {name: gone})
    os.unlink(h.list)
    write(h.list + '.txt', h.lines)  # nor is a misspelt name
    assert h.unread() == (SOME, {name: gone})
    os.mkdir(h.list)
    assert h.unread() == (SOME, {name: 'not a regular file'})
    os.rmdir(h.list)
    os.mkfifo(h.list)
    assert h.unread() == (SOME, {name: 'not a regular file'})
    os.unlink(h.list)
    os.symlink(h.list, h.list)  # unreadable to root too
    assert h.unread() == (SOME, {name: 'error OSError'})
    os.unlink(h.list)
    if ROOT:
        print('NOT CHECKED: test_a_list_that_is_not_there...: the unreadable list is skipped as root')
    else:
        write(h.list, h.lines)
        os.chmod(h.list, 0)
        assert h.unread() == (SOME, {name: 'error PermissionError'})
        os.unlink(h.list)
    for emptied in ('', '\n'):  # no line at all: a list that was emptied, not one with nothing to name
        write(h.list, emptied)
        assert h.unread() == (SOME, {name: 'empty: write a comment in it when there is nothing to name'}), emptied
    write(h.list, '# nothing to name\n')  # a comment alone says that there is nothing to name
    assert h.unread() == (SOME, {})
    write(h.list, h.lines)
    assert h.unread() == (set(), {})


def test_a_line_that_is_wrong_is_named_by_its_number_and_the_others_work():
    h = Host('lines')
    os.makedirs(h.srv + '/folder')
    write(h.srv + '/m[2].env', 'x')
    form = 'not `secret-file PATH` or `config-file PATH`, PATH starting with / or ~/'
    write(h.list, f'# mine\n\n{h.lines}confg-file {h.srv}/x\nsecret-file {h.srv}/gone\nconfig-file {h.srv}/*.toml\n'
                  f'secret-file {h.srv}/folder\nconfig-file {h.srv}/m[2].env\nsecret-file /a\0b/**\nconfig-file /a\0b/x\n'
                  f'config-file {h.srv}/**/.env\n')
    at, fix = 'claude-scrub/sources line ', ': put it right or take the line out'
    assert h.unread() == (set(), {at + '5': form, at + '6': 'no such file' + fix, at + '7': 'no such file' + fix,
                                  at + '8': 'not a regular file' + fix,
                                  at + '9': 'matches no file' + fix, at + '10': 'error ValueError' + fix, at + '11': 'error ValueError' + fix,
                                  at + '12': '`**` goes at the end of a path only, as `dir/**`'})
    # a listed file that is deleted later is the same: what moved away would show
    write(h.list, h.lines)
    os.rename(h.srv + '/a b/tok', h.srv + '/moved')
    assert h.unread() == ({'one'}, {at + '1': 'no such file' + fix})
    if not ROOT:  # a file that a line finds and that can't be opened is named by its own name, as any source is
        os.rename(h.srv + '/moved', h.srv + '/a b/tok')
        os.chmod(h.srv + '/a b/tok', 0)
        out, rec = h.run()
        assert '\n   secrets from a b/tok: error PermissionError\n' in out and rec['unread'] == ['a b/tok'], out
    else:
        print('NOT CHECKED: test_a_line_that_is_wrong...: the listed file that cannot be opened is skipped as root')


def test_a_wrong_line_costs_only_itself():
    # Every other line is still read, by the hook too, wherever the wrong one stands and whatever is wrong with it.
    h = Host('only-itself')
    good = h.lines.splitlines()
    for wrong, why in ((f'confg-file {h.srv}/x', 'not `'), (f'secret-file {h.srv}/gone', 'no such file'), ('config-file /a\0b', 'error'),
                       (f'secret-file "{h.srv}/x', 'not `'), (f'secret-file {h.srv}/' + '*/' * 3 + 'no.such[', 'no such file')):
        write(h.list, '\n'.join([wrong, good[0], wrong, good[1], wrong]))
        showing, said = h.unread()
        assert not showing, (wrong, showing)
        assert sorted(said) == [f'claude-scrub/sources line {n}' for n in (1, 3, 5)], (wrong, said)
        assert all(w.startswith(why) for w in said.values()), (wrong, said)


def test_what_the_program_knows_by_itself_never_depends_on_the_list():
    # The key folder, and every kind of the program's own sources, give the same values whatever the list is.
    h = Host('own')
    mod = isolated.load(TOOL, h.home)
    kv = {name: key() for name in ('git', 'gh', 'unit', 'claude', 'pi', 'minted', 'model', 'hk', 'topic', 'oc')}
    for path, text in (('.git-credentials', f'https://u:{kv["git"]}@host\n'), ('.config/gh/hosts.yml', f'oauth_token: {kv["gh"]}\n'),
                       ('.config/systemd/user/a.service', f'Environment=API_TOKEN={kv["unit"]}\n'),
                       ('.claude.json', json.dumps({'env': {'API_KEY': kv['claude']}})),
                       ('.pi/agent/auth.json', json.dumps({'a': {'type': 'api_key', 'key': kv['pi']}, 'b': {'access': kv['minted']}})),
                       ('.pi/agent/models.json', json.dumps({'providers': {'a': {'apiKey': kv['model']}}})),
                       ('hk.toml', f'ntfy_url = "https://ntfy.example/{kv["topic"]}"\n[tokens]\na = "{kv["hk"]}"\n')):
        write(h.home + '/' + path, text)
    db = h.home + '/.local/share/opencode/opencode.db'
    os.makedirs(os.path.dirname(db))
    conn = sqlite3.connect(db)
    conn.execute('create table credential (value text)')
    conn.execute('insert into credential values (?)', (json.dumps({'key': kv['oc']}),))
    conn.commit()
    conn.close()
    own = {kind: [p for p in paths if p.startswith(h.home + '/')] for kind, paths in mod.SOURCES.items() if kind != 'list'}
    own['housekeepd'] = [h.home + '/hk.toml']  # its own path is in /etc

    def harvest(sources):
        mod.READ_FROM.clear()
        mod.SOURCES = sources
        known, _, per_file, fixed = mod.harvest([])
        return known, fixed, set(mod.READ_FROM), {p for p, n in per_file if isinstance(n, str)}
    known, fixed, read, unread = harvest(own)
    assert set(kv.values()) | {h.keys['folder']} <= known.keys() and not unread, (known.keys() ^ set(kv.values()), unread)
    assert kv['minted'] not in fixed and kv['pi'] in fixed

    def noise():
        write(h.list, bytes(rnd.randrange(256) for _ in range(4000)), 'wb')
    states = {'no list': lambda: None, 'a folder': lambda: os.mkdir(h.list), 'noise': noise,
              'empty': lambda: write(h.list, ''), 'its own lines': lambda: write(h.list, h.lines),
              'wrong lines': lambda: write(h.list, 'confg-file ~/keys/*\nsecret-file ~/keys\nconfig-file ~/gone\n'),
              'lines over them all': lambda: write(h.list, ''.join(f'{w} {p}\n' for w in ('config-file', 'secret-file')
                                                                   for paths in own.values() for p in paths))}
    for state, make_it in states.items():
        make_it()
        now = harvest({**own, 'list': [h.list]})
        # (a label may be another one: a value that a line reads too is known by the first reading)
        assert now[0].keys() >= known.keys() and now[1] >= fixed and now[2] >= read, (state, known.keys() - now[0].keys())
        shutil.rmtree(h.list) if os.path.isdir(h.list) else os.path.lexists(h.list) and os.unlink(h.list)


def own_files(h):
    """A made-up file of each kind of the program's own lists, in the account's home: {its path there: the kind}"""
    kinds = {'.config/systemd/user/a.service': 'structured', '.ansible/galaxy_token': 'bare', 'keys/locked': 'bare',
             '.claude.json': 'claude_configs', '.pi/agent/models.json': 'pi_models',
             '.local/share/opencode/opencode.db': 'opencode_db'}
    write(h.home + '/.config/systemd/user/a.service', f'[Service]\nEnvironment=API_TOKEN={key()}\n')
    write(h.home + '/.ansible/galaxy_token', key() + '\n')
    write(h.home + '/keys/locked', key() + '\n')
    write(h.home + '/.claude.json', json.dumps({'env': {'API_KEY': key()}}))
    write(h.home + '/.pi/agent/models.json', json.dumps({'providers': {'a': {'apiKey': key()}}}))
    os.makedirs(h.home + '/.local/share/opencode')
    with sqlite3.connect(h.home + '/.local/share/opencode/opencode.db') as conn:
        conn.execute('create table credential (value text)')
        conn.execute('insert into credential values (?)', (json.dumps({'key': key()}),))
    conn.close()
    return {h.home + '/' + path: kind for path, kind in kinds.items()}


def test_a_file_in_the_home_that_the_account_may_not_read_is_a_source_not_read():
    # A file there was put there on purpose (a key file that only root may read, after a `sudo cp`), so it is named, like a
    # file that a line of the list or a --secret-file names, wherever that lies, a folder the account can't enter too. What
    # is passed over lies outside the home (test_only_that_error_outside_the_home_and_never_for_root_passes_over_a_source):
    # no run of the program here could show that, as isolated.py drops every source outside the home.
    h = Host('shut')
    shut, other = h.srv + '/shut', h.srv + '/other/tok'
    write(shut + '/tok', key() + '\n')
    write(other, key() + '\n')
    write(h.list, h.lines + f'secret-file {shut}/tok\n')
    # Not the database where the test is not root's: with mode 0 but still the account's own, it is a store that a run can't
    # clean, which is an error of its own
    own = [p for p, kind in own_files(h).items() if ROOT or kind != 'opencode_db']
    locked = open(h.home + '/keys/locked').read().strip()
    folder = h.home + '/keys/folder'  # one that the account can't list, as a `sudo cp -r` can leave it
    write(folder + '/k', key() + '\n')
    h.shut(*own, h.srv + '/app/.env', other, shut, folder)
    named = sorted(['user/a.service', '.ansible/galaxy_token', 'keys/locked', 'keys/folder', 'home/.claude.json', 'agent/models.json',
                    'app/.env', 'claude-scrub/sources line 3'] + ['opencode/credential'] * ROOT)
    out, rec = h.run()
    assert rec['unread'] == named, out
    assert h.hook() == {'config'}  # the key of srv/app/.env, one of the files not read
    code, unread = h.check()
    database = {'opencode/credential'} if ROOT else set()
    assert code == 3 and set(unread) == {*own[:5], folder, h.srv + '/app/.env', f'{h.list} line 3'} | database, unread
    assert unread[h.home + '/keys/locked'] == unread[folder] == 'error PermissionError', unread
    assert unread[f'{h.list} line 3'] == 'error PermissionError: put it right or take the line out', unread
    p = h.tool('check', '--workers', '1', h.T + '/clean.txt', '--secret-file', other, rc=3)
    assert f'secrets from {other}: not read: error PermissionError\n' in p.stdout, p.stdout
    assert 'other/tok' in h.run('--secret-file', other)[1]['unread']
    # a --paths run passes over each, as over any file that secrets are read from
    out, rec = h.run('--paths', h.home + '/.config/systemd', h.home + '/.ansible', '--dry-run')
    assert rec['read'] == 0, out
    # once the account can read it, its value is masked
    os.chown(h.home + '/keys/locked', 65534, 65534) if ROOT else os.chmod(h.home + '/keys/locked', 0o600)
    write(h.session, json.dumps({'a': locked}) + '\n')
    out, rec = h.run()
    assert 'keys/locked' not in rec['unread'] and locked not in open(h.session).read(), out
    os.chmod(shut, 0o700)  # so that the tree can go
    os.chmod(folder, 0o700)


def test_no_key_folder_is_no_error():
    h = Host('nokeys')
    write(h.list, h.lines)
    shutil.rmtree(h.home + '/keys')
    assert h.check() == (0, {}), h.check()


def test_a_keystore_in_the_key_folder_gives_no_values_and_stops_no_check():
    # Its bytes between two line ends were stored as if each were a key. Nearly every text holds a letter or two of each, so a
    # hook call built patterns of them all: 12 KB of them took it 29 s for 5 KB of text
    h = Host('keystore')
    write(h.list, h.lines)
    write(h.home + '/keys/store.p12', rnd.randbytes(6000), 'wb')
    write(h.home + '/keys/photo.png', b'a picture\0\x01', 'wb')
    assert h.hook() == set() and h.check() == (0, {})
    out = h.run('--dry-run')[0]
    assert '   secrets from keys/store.p12: 0\n' in out and '   secrets from keys/photo.png: 0\n' in out, out
    assert '; known values: 3 (' in out, out


def test_a_key_file_is_binary_by_its_content_and_one_named_that_is_binary_is_not_read():
    # A text file of keys under a name that a run's targets pass over gave no key, and `check` called the folder clean; a
    # binary file that was named gave none either, without a word
    h = Host('bytes')
    write(h.list, h.lines)
    h.keys['gz'], h.keys['db'] = key(), key()
    write(h.home + '/keys/tokens.gz', 'service\t' + h.keys['gz'] + '\n')
    write(h.srv + '/svc.db', h.keys['db'] + '\n')
    write(h.srv + '/wide', key().encode('utf-16'), 'wb')  # UTF-16: a NUL beside each letter
    write(h.list, h.lines + f'secret-file {h.srv}/svc.db\n')
    assert h.hook() == set() and h.check() == (0, {})
    p = h.tool('check', '--workers', '1', h.T + '/clean.txt', '--secret-file', h.srv + '/wide', rc=3)
    assert f'secrets from {h.srv}/wide: not read: binary\n' in p.stdout, p.stdout
    write(h.list, h.lines + f'secret-file {h.srv}/svc.db\nsecret-file {h.srv}/wide\n')
    assert h.check() == (3, {h.srv + '/wide': 'binary'}), h.check()
    out, rec = h.run('--dry-run')
    assert '   secrets from srv/wide: binary\n' in out and rec['unread'] == ['srv/wide'], out
    # one that a pattern or `dir/**` finds is not named: else one keystore under it made every check exit 3
    write(h.srv + '/certs/a.p12', b'0\x82\0\0' + rnd.randbytes(200), 'wb')
    write(h.list, h.lines + f'secret-file {h.srv}/certs/**\nsecret-file {h.srv}/certs/*.p12\n')
    assert h.check() == (0, {}), h.check()
    h.tool('check', '--workers', '1', h.T + '/clean.txt', '--secret-file', h.srv + '/certs/*.p12', rc=0)
    write(h.list, h.lines + f'secret-file {h.srv}/certs/a.p12\n')
    assert h.check() == (3, {h.srv + '/certs/a.p12': 'binary'}), h.check()


def test_a_link_in_the_key_folder_counts_as_in_the_home():
    h = Host('link')
    write(h.list, h.lines)
    write(h.srv + '/real', key() + '\n')
    os.symlink(h.srv + '/real', h.home + '/keys/link')
    h.shut(h.srv + '/real')
    assert h.check() == (3, {h.home + '/keys/link': 'error PermissionError'}), h.check()


def test_a_key_folder_that_may_be_listed_but_not_entered_is_named_by_its_files():
    # `chmod -R 600 ~/keys`, by its owner: each key in it shows from then on
    h = Host('noentry')
    write(h.list, h.lines)
    h.shut()
    os.chmod(h.home + '/keys', 0o600)
    code, unread = h.check()
    os.chmod(h.home + '/keys', 0o700)
    assert (code, unread) == (3, {h.home + '/keys/x': 'error PermissionError'}), unread


def test_a_loop_of_links_among_the_key_files_is_named():
    # Any error but "not there" is one: `check` called all clean with a loop of links where its keys were to be read
    h = Host('loop')
    write(h.list, h.lines)
    for name, to in (('a', 'b'), ('b', 'a')):
        os.symlink(h.home + '/keys/' + to, h.home + '/keys/' + name)
    code, unread = h.check()
    assert (code, unread) == (3, {h.home + '/keys/a': 'error OSError', h.home + '/keys/b': 'error OSError'}), (code, unread)
    shutil.rmtree(h.home + '/keys')
    os.symlink(h.home + '/keys', h.home + '/keys')  # the key folder itself
    assert h.check() == (3, {h.home + '/keys': 'error OSError'}), h.check()
    os.unlink(h.home + '/keys')  # not there: said by nobody
    assert h.check() == (0, {}), h.check()


def test_a_key_file_behind_a_folder_that_the_account_may_not_enter_is_a_source_not_read():
    # ~/.docker that root owns, after a `sudo cp -r` say: from outside, a file in it looks like one that is not there, so its
    # key showed and `check` called every file clean. It is named as a file in the home that can't be read is.
    h = Host('behind')
    write(h.list, h.lines + f'secret-file {h.srv}/tree/**\n')
    own_files(h)
    h.keys['docker'] = key()
    docker = h.home + '/.docker/config.json'
    write(docker, json.dumps({'auths': {'https://registry.example': {'auth': h.keys['docker']}}}))
    write(h.home + '/.local/share/opencode/auth.json', json.dumps({'a': {'type': 'api', 'key': key()}}))
    write(h.srv + '/shut/tok', key() + '\n')
    write(h.srv + '/tree/tok', key() + '\n')
    for link in (h.home + '/keys/link', h.srv + '/tree/link'):
        os.symlink(h.srv + '/shut/tok', link)
    assert h.check() == (0, {})  # and neither ~/.config/gh nor any other of the lists' files that is not there is named
    shut = [h.home + '/.docker', h.home + '/.local/share/opencode', h.home + '/.cursor', h.srv + '/shut']
    os.mkdir(h.home + '/.cursor')  # a pattern's files too, by the pattern
    h.shut(*shut)
    code, unread = h.check()
    error = 'error PermissionError'
    want = {docker: error, h.home + '/.local/share/opencode/auth.json': error, 'opencode/credential': 'error OperationalError',
            h.home + '/keys/link': error, h.srv + '/tree/link': error,
            **{f'{h.home}/.cursor/{name}': error for name in ('mcp.json', 'projects/mcp-auth.json', 'projects/*/mcp-auth.json')}}
    assert (code, unread) == (3, want), (code, unread)
    out, rec = h.run(rc=1)  # opencode's own folder holds sessions too, which a run can't clean then
    assert f'\n   {h.home}/.local/share/opencode/log: not read: {error}\n' in out, out
    stores = {f'opencode/{name}' for name in ('opencode.db', 'log', 'shell', 'tool-output')}  # what the walk could not list
    assert rec['unread'] == sorted(stores | {'/'.join(name.split('/')[-2:]) for name in want}), out
    assert f'   secrets from .docker/config.json: {error}\n' in out and h.hook() == {'docker'}, out
    # What lies outside the home is passed over without a word behind such a folder too, as a file there that can't be read is
    # (the next test but one)
    read = ('import json, sys; sys.path.insert(0, sys.argv[1]); import isolated; mod = isolated.load(*sys.argv[2:4]); '
            'mod.SOURCES = {"bare": sys.argv[4:]}; print(json.dumps(mod.harvest([])[2]))')
    p = subprocess.run([sys.executable, '-I', '-c', read, h.here, h.prog, h.home, h.srv + '/shut/tok', docker],
                       capture_output=True, text=True, timeout=60, **h.account)
    assert p.stdout == json.dumps([[docker, error]]) + '\n', p
    for folder in shut:  # so that the tree can go
        os.chown(folder, 65534, 65534) if ROOT else None
        os.chmod(folder, 0o700)
    assert h.check() == (0, {}) and h.hook() == set()  # once the account may enter them, the keys are masked


def test_a_home_written_with_a_slash_at_its_end_is_the_same_home():
    # The password file may have it so. A pattern's match comes back with one slash where the pattern had two.
    h = Host('slash')
    own_files(h)
    mod = isolated.load(TOOL, h.home + '/', uid=1000)
    assert mod.HOME == h.home and h.home + '/keys/**' in mod.SOURCES['bare'], mod.HOME
    assert isolated.load(TOOL, '/', uid=1000).SOURCES['bare'][0].startswith('/keys/')


def test_only_that_error_outside_the_home_and_never_for_root_passes_over_a_source():
    # One unit in /etc/systemd/system that root alone may read made every check of another account exit 3, a pre-push's too.
    h = Host('errors')
    own = {**own_files(h), h.home + '/hk.toml': 'housekeepd'}
    write(h.home + '/hk.toml', f'ntfy_url = "https://ntfy.example/{key()}"\n[tokens]\na = "{key()}"\n')
    # made up outside the home, as /etc is: a unit and housekeepd's config, and a folder whose name only starts as the home's
    unit, hk, sibling = h.T + '/etc/a.service', h.T + '/etc/hk.toml', h.home + '2/.ansible/galaxy_token'
    named = h.T + '/etc/b.service'  # one of the program's own that a line of the list names too
    write(unit, f'[Service]\nEnvironment=API_TOKEN={key()}\n')
    write(named, f'[Service]\nEnvironment=API_TOKEN={key()}\n')
    write(hk, f'[tokens]\na = "{key()}"\n')
    write(sibling, key() + '\n')
    write(h.list, h.lines + f'config-file {named}\n')
    own.update({unit: 'structured', named: 'structured', hk: 'housekeepd', sibling: 'bare'})
    for uid in (1000, 0):
        mod = isolated.load(TOOL, h.home, uid=uid)
        outside = {p: kind for p, kind in own.items() if not p.startswith(h.home + '/')}
        mod.SOURCES = {kind: [p for p in paths if p.startswith(h.home + '/')] + [p for p in outside if outside[p] == kind]
                       for kind, paths in mod.SOURCES.items()}
        mod.SOURCES['housekeepd'] = [h.home + '/hk.toml', hk]
        for error in (PermissionError(13, ''), FileNotFoundError(2, ''), OSError(5, ''), None):  # gone since the glob; a bad disk
            for path, kind in own.items():
                if kind == 'opencode_db':  # SQLite opens it, not open(): it lies in the home, and the test above names it
                    continue

                def opened(p, *a, **kw):
                    if p == path and error:
                        raise error
                    return open(p, *a, **kw)
                mod.open = opened
                known, _, per_file, _ = mod.harvest([])
                over = bool(uid and isinstance(error, PermissionError) and path in (unit, hk, sibling))
                want = [] if not error or over else [(path, f'error {type(error).__name__}')]
                assert [x for x in per_file if isinstance(x[1], str)] == want, (uid, path, error, per_file)
                assert set(h.keys.values()) <= known.keys() and any(what == path for what, _ in per_file) != over, (uid, path, error)


def test_nothing_a_line_holds_raises():
    # In the hook an error in the reading would leave the token rules alone, without one stored value.
    h = Host('noise')
    for name in ('a', 'b', '[x]', '-', '!^', 'd/a'):  # what the patterns below are held against (no `.`, so none leaves it)
        write(f'{h.T}/pit/{name}', 'x\n')
    lines = [b'secret-file ' + os.fsencode(h.T) + b'/pit/' + bytes(rnd.choice(b'/~*?[]!-^\\\0ab\xff\xe9 "') for _ in range(rnd.randrange(12)))
             for _ in range(1000)]
    write(h.list, b'\n'.join([*lines, h.lines.encode(), bytes(rnd.randrange(256) for _ in range(4000))]), 'wb')
    mod = isolated.load(TOOL, h.home)
    mod.SOURCES = {'list': [h.list], 'bare': [h.home + '/keys/**']}
    known, _, per_file, _ = mod.harvest([])
    whys = {n.removesuffix(mod.LIST_FIX) if isinstance(n, str) else 'read' for _, n in per_file}
    assert set(h.keys.values()) <= known.keys(), len(known)
    assert {'read', 'no such file', 'not a regular file', 'error ValueError', mod.LIST_FORM} <= whys, whys


def test_a_line_too_deep_to_search_costs_only_itself():
    # glob takes a level of recursion a part, so a line of thousands of parts raises RecursionError, which would leave the
    # hook without one stored value. A lower limit than the program's stands in for such a line, which takes 600 MB.
    h = Host('deep')
    write(h.list, f'secret-file {h.srv}' + '/*' * 1000 + '/x\n' + h.lines)
    mod = isolated.load(TOOL, h.home)
    mod.SOURCES = {'list': [h.list], 'bare': [h.home + '/keys/**']}
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(300)
    try:
        known, _, per_file, _ = mod.harvest([])
    finally:
        sys.setrecursionlimit(limit)
    assert set(h.keys.values()) <= known.keys(), len(known)
    assert (h.list + ' line 1', 'error RecursionError' + mod.LIST_FIX) in per_file, per_file


def test_a_key_pasted_as_a_line_stands_in_no_output():
    h = Host('pasted')
    pasted = [key(), key(), key(), key()]
    h.keys.update({f'pasted {i}': k for i, k in enumerate(pasted)})
    write(h.list, f'{pasted[0]}\nsecret-file {pasted[1]}\nmy key: {pasted[2]}\nsecret-file {h.srv}/{pasted[3]}\n{h.lines}')
    for args in (['--workers', '2'], ['--workers', '2', '--dry-run'], ['--workers', '2', '--paths', h.T + '/clean.txt'],
                 ['check', h.T + '/clean.txt']):
        p = h.tool(*args)
        out = p.stdout + p.stderr
        assert out.count('claude-scrub/sources line ') >= 4, out
        assert not [k for k in pasted for i in range(len(k) - 7) if k[i:i + 8] in out], (args, 'printed a part of a pasted key')
    assert not [k for k in pasted if k in open(h.home + '/.local/state/claude-scrub/state.json').read()]


def test_a_dry_run_gives_every_sources_count():
    # The likeliest slip: a one-key file under `config-file`, from which no key is read. 0 is a count like any other, of the
    # program's own sources (keys/empty) as of a line's, under either word.
    h = Host('counts')
    write(h.home + '/keys/empty', '# nothing\n')
    write(h.srv + '/none', '# nothing\n')
    write(h.list, f'config-file {h.srv}/a b/tok\nsecret-file {h.srv}/none\nconfig-file {h.srv}/*/.env\n')
    out, rec = h.run('--dry-run')
    assert rec['unread'] == [] and h.hook() == {'one'}
    assert re.findall(r'^   secrets from (.*)$', out, re.M) == ['keys/empty: 0', 'keys/x: 1', 'srv/none: 0', 'a b/tok: 0',
                                                              'app/.env: 1'], out
    assert 'secrets from' not in h.run()[0]


# ---------------------------------------------------------------- what a line adds
def test_a_line_only_ever_adds():
    # A file of the program's own lists that matches both kinds is read as a config alone. A line never takes a reading
    # away: with `config-file ~/keys/*` every key of the key folder must stay stored.
    h = Host('adds')
    h.keys.update(git=key())
    write(h.home + '/.git-credentials', h.keys['git'] + '\n')  # one of the program's own configs, with a line that is none
    write(h.list, h.lines + 'config-file ~/keys/*\n')
    assert h.unread() == ({'git'}, {})
    write(h.list, h.lines + 'secret-file ~/.git-credentials\n')
    assert h.unread() == (set(), {})
    # as before, a --secret-file that is one of those configs is read as one: its line that is none holds nothing
    write(h.list, h.lines)
    write(h.T + '/git.txt', h.keys['git'] + '\n')
    p = h.tool('check', '--workers', '1', h.T + '/git.txt', '--secret-file', h.home + '/.git-credentials')
    assert p.returncode == 0, p.stdout


def test_a_file_named_under_both_words_is_read_both_ways():
    h = Host('both')
    mod = isolated.load(TOOL, h.home)
    both = h.srv + '/both.json'
    write(both, json.dumps({'args': ['--api-key', key()], 'note': key()}) + '\n')

    def known(text):
        write(h.list, text)
        mod.SOURCES = {'list': [h.list]}
        return mod.harvest([])[0].keys()
    as_config, as_lines = known(f'config-file {both}'), known(f'secret-file {both}')
    assert as_config - as_lines and as_lines - as_config, 'the two readings give the same: no test of anything'
    assert known(f'config-file {both}\nsecret-file {both}') == as_config | as_lines
    assert known(f'secret-file {both}\nsecret-files: {both}\nconfig-file {both}') == as_config | as_lines


def test_a_new_line_starts_a_key_search_and_a_line_taken_away_starts_nothing():
    h = Host('search')
    write(h.list, '# nothing to name\n')
    h.run()
    write(h.session, json.dumps({'a': ' '.join(h.keys.values())}) + '\n')
    h.run()
    assert h.showing(open(h.session).read()) == SOME
    write(h.list, h.lines)
    out, rec = h.run()
    assert rec['why'] == 'keys' and not h.showing(open(h.session).read()), out
    write(h.list, '# nothing to name\n')
    assert h.run()[1]['why'] == ''


# ---------------------------------------------------------------- a run over named folders
def test_the_copies_for_rewind_are_cleaned_by_no_run():
    # Claude Code's /rewind writes a copy in file-history back over the live file: a mask in it would take the key's place
    # there, and nothing would say so. The transcripts beside the copies are cleaned as ever.
    h = Host('rewind')
    write(h.list, h.lines)
    keys = ' '.join(h.keys.values())
    claude, other = h.home + '/.claude', h.T + '/other-claude'
    copies = [f'{claude}/file-history/0a1b-2c/3f9e@v1', f'{claude}/file-history/0a1b-2c/3f9e@v2', f'{claude}/file-history/9d8e-7f/77aa@v1',
              f'{claude}/file-history/9d8e-7f/s.jsonl', f'{other}/file-history/5c-5c/11bb@v1']
    texts = {p: f'API_TOKEN={keys}\nn = {i}\n' for i, p in enumerate(copies)}
    texts[copies[3]] = json.dumps({'a': keys}) + '\n'
    moved, disk = h.T + '/moved-claude', h.T + '/disk/fh'  # a file-history moved to another disk, a link in its place
    texts[disk + '/5c/22cc@v1'] = f'API_TOKEN={keys}\n'
    for p, text in texts.items():
        write(p, text)
    os.makedirs(moved)
    os.symlink(disk, moved + '/file-history')
    # beside them; the last is no copy, but in a folder of that name: the plain run cleans it, a --paths run goes by the name
    beside = [claude + '/file-history.txt', claude + '/projects/file-history-x/a.txt']
    named_so = claude + '/projects/p/file-history/a.txt'
    a_file = claude + '/projects/q/file-history'  # a file of that name is no copy
    sessions = [h.session, other + '/projects/p/s.jsonl', *beside, named_so, a_file]

    def left(cleaned, *args, passed=None, **kw):  # one run: which sessions it cleaned, and no copy, by any means
        for p in sessions:
            write(p, (json.dumps({'a': keys}) if p.endswith('.jsonl') else keys) + '\n')
        out, rec = h.run(*args, **kw)
        assert {p: open(p).read() for p in texts} == texts, (args, 'a copy was written')
        assert {p for p in sessions if not h.showing(open(p).read())} == set(cleaned), (args, out)
        said = re.findall(r'^   (\d+) files in folders named file-history not read: ', out, re.M)
        assert said == ([] if passed is None else [str(passed)]), (args, out)
        assert rec['read'] == len(cleaned) and rec['unread'] == [], (args, rec)
        return rec
    mine = [h.session, beside[1], named_so, a_file]
    assert left(mine)['why'] == 'no state' and left(mine)['why'] == '' and left(mine, '--full')['why'] == '--full'
    # a state from when they were cleaned holds some: to read again, or with a point
    path = h.home + '/.local/state/claude-scrub/state.json'
    state = json.load(open(path))
    raw = texts[copies[3]].encode()
    state.update(retry=copies[:4], points={**state['points'], copies[3]: [len(raw), hashlib.sha256(raw).hexdigest()]})
    write(path, json.dumps(state))
    assert left(mine)['why'] == ''
    state = json.load(open(path))
    assert state['retry'] == [] and not set(copies) & state['points'].keys(), state
    # nor by --paths, over a Claude folder, this account's or another, or however else the copies are named
    os.symlink(claude + '/file-history', h.T + '/link')
    all_here = [h.session, *beside, a_file]
    for paths, cleaned, passed, cwd in (
            ([claude], all_here, 5, None), ([claude + '/'], all_here, 5, None), ([claude + '/*'], all_here, 5, None),
            (['.'], all_here, 5, claude), ([other, h.session], sessions[:2], 1, None), ([claude + '/file-history'], [], 4, None),
            (['file-history/'], [], 4, claude), (['.'], [], 2, os.path.dirname(copies[0])), ([h.T + '/link/'], [], 4, None),
            ([copies[0], beside[0]], [beside[0]], 1, None), ([claude + '/projects/file-history-x'], [beside[1]], None, None),
            ([a_file], [a_file], None, None), ([moved + '/file-history/'], [], 1, None),
            ([moved + '/file-history/5c/22cc@v1'], [], 1, None), (['file-history/'], [], 1, moved)):
        left(cleaned, '--paths', *paths, passed=passed, cwd=cwd)
    left([], '--paths', copies[3], '--state', h.T + '/state.json', passed=1)
    out, rec = h.run('--paths', claude, '--dry-run')
    assert '\n   5 files in folders named file-history not read: ' in out and rec['read'] == 4, out
    # check writes nothing, so it reads what it is given
    p = h.tool('check', '--workers', '1', claude + '/file-history')
    assert p.returncode == 1 and 'claude-scrub check: read 4 files; ' in p.stdout, p.stdout


def test_a_run_leaves_the_files_that_a_program_reads_back():
    # A background session's scratch folder holds code and tests, Claude Code loads shell-snapshots and session-env before each
    # Bash command, and a plugin may keep its login in its store: a mask there takes the place of what is in use.
    h = Host('inuse')
    write(h.list, h.lines)
    text = json.dumps({'a': h.keys['folder']}) + '\n'
    claude = h.home + '/.claude/'
    used = ['jobs/0a1b/tmp/repo/.env', 'jobs/0a1b/tmp/x.json', 'shell-snapshots/snapshot-bash-1.sh', 'session-env/s/1.sh',
            'plugins/store/cc-plugin-other_x-1.json']
    logs = ['jobs/0a1b/timeline.jsonl', 'jobs/0a1b/state.json', 'plugins/store/cc-plugin-you-should-know_x-1.json',
            'tasks/a/1.json', 'paste-cache/1.txt']
    for name in used + logs:
        write(claude + name, text)
    out, rec = h.run()
    assert {name for name in used + logs if h.showing(open(claude + name).read())} == set(used), out
    assert rec['read'] == len(logs) + 1, out  # and the session


def test_a_stored_output_with_nul_bytes_is_masked():
    # `env -0` and `cat /proc/PID/environ` end each entry with one: such an output was passed over as binary, and its key stayed
    h = Host('nul')
    write(h.list, h.lines)
    text = f'HOME=/x\0GITHUB_TOKEN={"gh" + "p_" + "x7Kq" * 9}\0A={h.keys["folder"]}\0B=\xe9\0'
    stored = [h.home + '/.claude/projects/p/s/tool-results/a.txt', h.home + '/.claude/tasks/b.output']
    other = [h.home + '/.claude/tasks/c.bin', h.srv + '/a.txt']
    for path in stored + other:
        write(path, text)
    # one whose first 64 KB are no UTF-8 is a picture or an archive, whatever its name (read as text, 100 MB of one took a
    # run 207 s); the 64 KB of another end inside a character
    picture, shot = h.home + '/.claude/tasks/pic.output', b'\x89PNG\r\n\x1a\n\0' + h.keys['folder'].encode() + b'\n'
    write(picture, shot, 'wb')
    long = h.home + '/.claude/tasks/long.log'
    write(long, 'B=\0' + '\u20ac' * 30_000 + f'\0A={h.keys["folder"]}\0')
    h.run()
    h.run('--paths', h.srv)
    with open(picture, 'rb') as f:
        assert f.read() == shot
    with open(long) as f:
        assert not h.showing(f.read())
    for path in stored + other:
        with open(path, newline='') as f:
            now = f.read()
        if path in other:
            assert now == text, path
        else:
            assert len(now) == len(text) and now.count('\0') == 4 and now.endswith('B=\xe9\0'), now
            assert 'x7Kq' not in now and not h.showing(now) and now.startswith('HOME=/x\0GITHUB_TOKEN=['), now


def test_a_paths_run_writes_nothing_while_the_list_or_a_line_is_not_read():
    # A file that secrets are read from is never written, and only the list says that this one is such a file: a run that
    # could not read the list, or the line that means it, would mask the key in the config itself.
    h = Host('paths')
    env, was = h.srv + '/app/.env', open(h.srv + '/app/.env').read()
    write(h.srv + '/log.txt', 'said ' + h.keys['config'] + '\n')
    write(h.list, h.lines)
    h.run('--paths', h.srv)
    assert open(env).read() == was and not h.showing(open(h.srv + '/log.txt').read())
    write(h.srv + '/log.txt', 'said ' + h.keys['folder'] + '\n')
    for lose, why in ((os.unlink, 'no such file'), (os.mkdir, 'not a regular file'),
                      (lambda path: (os.rmdir(path), write(path, '')), 'empty'), (lambda path: write(path, '\n'), 'empty')):
        lose(h.list)
        p = h.tool('--paths', h.srv, '--workers', '1')
        assert p.returncode == 1 and open(env).read() == was and 'claude-scrub pass:' not in p.stdout, p
        assert h.showing(open(h.srv + '/log.txt').read()) == {'folder'}  # nothing at all was written
        assert p.stderr.startswith(f'claude-scrub: nothing written: {h.list}: {why}') and p.stderr.count('\n') == 1, p.stderr
        # a dry run writes nothing anyway, and the plain run reads none of this: both go on and name the list
        for args in (['--paths', h.srv, '--dry-run'], []):
            assert h.run(*args)[1]['unread'] == ['claude-scrub/sources']
        assert open(env).read() == was
    # so does a line that is wrong or finds no file, one message each; a dry run and the plain run go on and name it
    for text, said in ((f'confg-file {env}\n', [(1, 'not `secret-file PATH`')]),  # a mistyped word
                       (f'config-file {h.srv}/apq/.env\n', [(1, 'no such file')]),  # a mistyped path
                       (f'# mine\nconfig-file {h.srv}/*/.env\nsecret-file {h.srv}/app\nconfig-file {h.srv}/**/.env\n',
                        [(3, 'not a regular file'), (4, '`**`')])):
        write(h.list, text)
        p = h.tool('--paths', h.srv, '--workers', '1')
        assert p.returncode == 1 and open(env).read() == was and 'claude-scrub pass:' not in p.stdout, (text, p)
        assert h.showing(open(h.srv + '/log.txt').read()) == {'folder'}
        got = p.stderr.splitlines()
        assert len(got) == len(said) and all(any(line.startswith(f'claude-scrub: nothing written: {h.list} line {n}: {why}')
                                                 for line in got) for n, why in said), p.stderr
        for args in (['--paths', h.srv, '--dry-run'], []):
            assert h.run(*args)[1]['unread'] == [f'claude-scrub/sources line {n}' for n, _ in said], args
        assert open(env).read() == was
    # a --secret-file that gives no file is no entry of the list: the run goes on, and writes
    write(h.list, h.lines)
    assert h.run('--paths', h.srv, '--secret-file', h.T + '/nothing')[1]['unread'] == ['paths/nothing']
    assert open(env).read() == was and not h.showing(open(h.srv + '/log.txt').read())


# ---------------------------------------------------------------- the edit guard
def test_the_edit_guard_lets_a_copy_of_the_programs_source_hold_markers():
    # A copy (a checkout, a worktree, the folder it is shipped in) is told by tests/test_claude_scrub.py in it, for every
    # file under its folder. The file's real path counts.
    h = Host('guard')
    d = h.T + '/work'
    for name in ('copy/tests/test_claude_scrub.py', 'copy/docs/deep/er/x.md', 'copy-2/x.md', 'other/tests/x.md', 'other/config.toml'):
        write(f'{d}/{name}', 'x\n')
    os.symlink(d + '/copy/docs/deep', d + '/in')
    os.symlink(d + '/other/config.toml', d + '/copy/docs/out.toml')

    def denied(path, text=MARK):
        event = {'hook_event_name': 'PreToolUse', 'tool_name': 'Write', 'tool_input': {'file_path': path, 'content': text}}
        out = h.tool('hook', stdin=json.dumps(event), rc=0).stdout
        return bool(out) and json.loads(out)['hookSpecificOutput']['permissionDecision'] == 'deny'
    for name in ('copy/README.md', 'copy/docs/deep/er/new/x.md', 'copy/tests/test_claude_scrub.py', 'in/er/x.md'):
        assert not denied(f'{d}/{name}'), name
    for name in ('x.md', 'copy-2/x.md', 'other/tests/x.md', 'other/config.toml', 'copy/docs/out.toml', 'copy/../other/x', 'new/x.md'):
        assert denied(f'{d}/{name}'), name
        assert not denied(f'{d}/{name}', 'no marker'), name
    assert not denied(REPO + '/README.md') and denied('/x.md')


# ---------------------------------------------------------------- the launcher
def test_the_launcher_runs_the_program_beside_it():
    # The program beside it is a stand-in here: the launcher takes no made-up home, so it is never run with the real one.
    # --help, which the stand-in ignores: a launcher that took an installed program instead would start no run of it.
    d = T + '/launcher'
    write(d + '/real/claude_scrub.py', 'def run():\n    print(__file__)\n    return 7\n')
    shutil.copy(REPO + '/bin/claude-scrub', d + '/real/claude-scrub')
    os.makedirs(d + '/bin')
    os.symlink(d + '/real/claude-scrub', d + '/bin/claude-scrub')
    for name in ('real', 'bin'):
        p = subprocess.run([d + '/' + name + '/claude-scrub', '--help'], capture_output=True, text=True, cwd='/')
        assert (p.returncode, p.stdout) == (7, d + '/real/claude_scrub.py\n'), p
    assert open(REPO + '/bin/claude-scrub').readline() == '#!/usr/bin/python3 -IS\n'  # a session's own python must not run it


for test in (test_the_programs_own_lists_are_these,
             test_every_list_is_under_the_accounts_home_and_number, test_the_home_folder_is_the_password_files,
             test_each_spelling_of_a_line_is_read_and_stays_so, test_the_list_masks_what_it_names,
             test_a_list_that_is_not_there_or_not_read_is_named_by_every_run_and_check,
             test_a_line_that_is_wrong_is_named_by_its_number_and_the_others_work, test_a_wrong_line_costs_only_itself,
             test_what_the_program_knows_by_itself_never_depends_on_the_list,
             test_a_file_in_the_home_that_the_account_may_not_read_is_a_source_not_read,
             test_no_key_folder_is_no_error, test_a_keystore_in_the_key_folder_gives_no_values_and_stops_no_check,
             test_a_key_file_is_binary_by_its_content_and_one_named_that_is_binary_is_not_read,
             test_a_link_in_the_key_folder_counts_as_in_the_home,
             test_a_key_folder_that_may_be_listed_but_not_entered_is_named_by_its_files,
             test_a_loop_of_links_among_the_key_files_is_named,
             test_a_key_file_behind_a_folder_that_the_account_may_not_enter_is_a_source_not_read,
             test_a_home_written_with_a_slash_at_its_end_is_the_same_home,
             test_only_that_error_outside_the_home_and_never_for_root_passes_over_a_source, test_nothing_a_line_holds_raises,
             test_a_line_too_deep_to_search_costs_only_itself,
             test_a_key_pasted_as_a_line_stands_in_no_output, test_a_dry_run_gives_every_sources_count,
             test_a_line_only_ever_adds, test_a_file_named_under_both_words_is_read_both_ways,
             test_a_new_line_starts_a_key_search_and_a_line_taken_away_starts_nothing,
             test_the_copies_for_rewind_are_cleaned_by_no_run, test_a_run_leaves_the_files_that_a_program_reads_back,
             test_a_stored_output_with_nul_bytes_is_masked,
             test_a_paths_run_writes_nothing_while_the_list_or_a_line_is_not_read,
             test_the_edit_guard_lets_a_copy_of_the_programs_source_hold_markers, test_the_launcher_runs_the_program_beside_it):
    t0 = time.perf_counter()
    try:
        test()
    except NotHere as e:
        print(f'NOT CHECKED: {test.__name__}: {e}', flush=True)
        continue
    print(f'{test.__name__} ok ({time.perf_counter() - t0:.1f} s)', flush=True)
print('ALL OK')

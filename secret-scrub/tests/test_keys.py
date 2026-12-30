#!/usr/bin/env python3
"""Key tests for claude_scrub.py: what its harvests store from a key folder's keys and public material, and the
token rules for password hashes, X's app bearer token and URL-encoded bearer tokens. Every key is a throwaway made
at test time (keygen.py); every other secret here is made up, and every key-shaped literal is built from pieces. Prints
`<test> ok (N s)` for each test, then `ALL OK`."""
import atexit, base64, contextlib, importlib.util, json, os, random, re, shutil, signal, string, struct, subprocess, sys
import tempfile, time
import urllib.parse
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import keygen

TOOL = os.path.join(HERE, '..', 'bin', 'claude_scrub.py')
T = tempfile.mkdtemp(prefix='claude-scrub-keys-')
# The keys go on any exit, as the main suite's tree does: atexit, with SIGTERM and SIGINT made SystemExit.
atexit.register(shutil.rmtree, T, True)
for _sig in (signal.SIGTERM, signal.SIGINT):
    signal.signal(_sig, lambda sig, frame: sys.exit(128 + sig))
spec = importlib.util.spec_from_file_location('scrub_keys_under_test', TOOL)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
mod.SOURCES = {}  # no real source is read: harvested() points it at one test file at a time
rnd = random.Random(96)
alnum = string.ascii_letters + string.digits
B64 = alnum + '+/'
LINE_END = re.compile(r'\r\n|\r|\n')  # the line ends a text is read by
ZWSP, BAD_BYTE = chr(0x200b), chr(0xfffd)  # a zero-width space; a byte that isn't UTF-8, as the harvests read it
# Labels of public material: a body is dropped only by a positive test of its own label's structure
LABELS = ('CERTIFICATE', 'X509 CERTIFICATE', 'TRUSTED CERTIFICATE', 'CERTIFICATE REQUEST', 'NEW CERTIFICATE REQUEST',
          'X509 CRL', 'PUBLIC KEY', 'RSA PUBLIC KEY', 'EC PUBLIC KEY', 'DSA PUBLIC KEY', 'EC PARAMETERS', 'DH PARAMETERS',
          'DSA PARAMETERS', 'PKCS7', 'CMS', 'PGP PUBLIC KEY BLOCK', 'PGP SIGNATURE', 'SSH2 PUBLIC KEY', 'SSH SIGNATURE')
_files = [0]


def r(n, chars=alnum):
    return ''.join(rnd.choice(chars) for _ in range(n))


def tok():  # a made-up token: key-shaped (a letter and a digit), so every harvest stores it alone or in its line
    return 'Zq' + r(29) + '7'


def harvested(kind, text):
    """The values claude-scrub stores from text as a `kind` source ('bare' or 'structured')."""
    _files[0] += 1
    path = os.path.join(T, 'src', f'{_files[0]}.txt')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='') as f:
        f.write(text)
    mod.SOURCES = {kind: [path]}
    try:
        return list(mod.harvest([])[0])
    finally:
        mod.SOURCES = {}


@contextlib.contextmanager
def nothing_removed():
    """The harvests with nothing taken for public: no line or blob of any text is public (public_cuts)."""
    real = mod.public_cuts
    mod.public_cuts = lambda text: [(x, []) for x in re.split(r'(?<=\n)|(?<=\r)(?!\n)', text)]
    try:
        yield
    finally:
        mod.public_cuts = real


def stored(values, secret):  # a stored value holds it: for what must be gone, the strictest test
    return any(secret in v for v in values)


@contextlib.contextmanager
def stored_only(values):  # the rules these stored values make, and no other: the known and known-piece rules alone
    mod.KNOWN = dict.fromkeys(values, 'test')
    rules = mod.compile_rules(mod.KNOWN)
    mod.RULES = [x for x in rules if x[0] in ('known', mod.PIECE_RULE)]
    try:
        yield
    finally:
        mod.KNOWN, mod.RULES = {}, []


def shown(values, text):
    """text as redact() leaves it with these stored values and no other rule (stored_only). A secret counts as kept
    where it is hidden in the text it came from, not where a stored value merely holds it: a line stored with a blob's
    spaces inside it holds its comment and hides nothing."""
    with stored_only(values):
        return mod.redact(text, mod.Stats())


def hidden(text):  # the (start, end) of each span the rules in place hide in text
    return [(a, b) for a, b, _, _ in mod.scan(text, mod.Stats())]


def body(pem):  # a PEM's body lines: neither armour (either style) nor blank nor a `Name: value` header
    return [x for x in pem.splitlines() if x and not x.startswith('----') and not re.match(r'[A-Za-z0-9-]+:', x)]


def armoured(label, lines):  # a block with this label around these lines, in its label's armour style
    d, e = ('---- ', ' ----') if label == 'SSH2 PUBLIC KEY' else ('-----', '-----')
    return d + 'BEGIN ' + label + e + '\n' + ''.join(x + '\n' for x in lines) + d + 'END ' + label + e + '\n'


def ppk(public, private, comment='made-up-key'):
    """A made-up .ppk (PuTTY's format 3, unencrypted) with these public and private lines."""
    return ''.join(['PuTTY-User-' 'Key-File-3: ssh-ed25519\n', 'Encryption: none\n', 'Comment: %s\n' % comment,
                    'Public-Lines: %d\n' % len(public), *[x + '\n' for x in public],
                    'Private-' 'Lines: %d\n' % len(private), *[x + '\n' for x in private],
                    'Private-MAC: %s\n' % r(64, '0123456789abcdef')])


def ppk_encrypted(public, private, comment='made-up-key'):
    """The same .ppk encrypted, as PuTTY's format 3 writes it: aes256-cbc, then the Argon2id costs and salt before
    Private-Lines (8192 KiB and parallelism 1 are puttygen's defaults; the format takes any count)."""
    text = ppk(public, private, comment).replace('Encryption: none\n', 'Encryption: aes256-cbc\n')
    return text.replace('Private-' 'Lines:', 'Key-Derivation: Argon2id\nArgon2-Memory: 8192\nArgon2-Passes: 13\n'
                        'Argon2-Parallelism: 1\nArgon2-Salt: %s\nPrivate-' 'Lines:' % r(32, '0123456789abcdef'), 1)


# A .ppk's structure lines: what PPK_STRUCTURE drops, by name
PPK_STRUCTURE_NAMES = ('PuTTY-User-', 'Encryption:', 'Key-Derivation:', 'Argon2-Memory:', 'Argon2-Passes:',
                       'Argon2-Parallelism:', 'Public-Lines:', 'Private-' 'Lines:')


READY = all([keygen.have(t) for t in sorted(keygen.TOOLS)])
if READY:
    KEYS = keygen.keys(list(keygen.TYPES), 3, Path(T) / 'keys')  # 3 of each of the 25 types
    MATERIAL = keygen.public_material(Path(T) / 'public')
    PUTTY = keygen.have('puttygen', so='the folder test (test_other_keys_public_material_loses_only_the_ssh2_comment) '
                        'did not run')
    SETS = keygen.key_sets(5, Path(T) / 'sets', PUTTY)  # two key folders and three other keys' sets
    SMALL = keygen.small_encrypted(Path(T) / 'small')  # small encrypted PKCS#8 keys


def kept_shapes(i):
    """Shapes whose secrets every harvest that stores them without public_removed must still store, with key i of each
    type used: name -> (text, secrets)."""
    pub = MATERIAL['ssh-public'].strip()
    blob = pub.split()[1]
    # A blob of 2 characters past a multiple of 4: with `===` it is no base64 to any Python, so it is no public blob
    two = base64.b64encode(struct.pack('>I7sI1s', 7, b'ssh-rsa', 1, b'#')).decode().rstrip('=')
    priv = KEYS['ssh_ed25519'][i].read_text()
    rsa = KEYS['trad_rsa2048'][i].read_text().splitlines()
    p8 = KEYS['p8_rsa2048'][i].read_text().splitlines()
    rsa_body, p8_body, ssh_body = body('\n'.join(rsa)), body('\n'.join(p8)), body(priv)
    cert = MATERIAL['certificate']
    cert_body = body(cert)
    bc, ec = '-----BEGIN CERTIFICATE-----', '-----END CERTIFICATE-----'
    cb, key = '\n'.join(cert_body), '\n'.join(rsa_body)
    t = [tok() for _ in range(20)]
    pw = 'Hx' + r(10) + '!' + r(6)
    # Two made key-shaped: a typed token, and a 32-byte value's base64 (44 characters) with a run of letters and digits
    # holding both; a random one is key-shaped 1,983 times in 2,000
    word, b64v = tok(), 'Zq' + r(17) + '7/' + r(22, B64) + '='
    shapes = {
        'an authorized_keys line with environment="TOKEN=..."': (
            'environment="DEPLOY_TOKEN=%s",restrict %s\n' % (t[0], pub), [t[0]]),
        'a one-line JSON holding a public key, a token and a password': (
            '{"public_key":"%s","token":"%s","password":"%s"}\n' % (pub, t[1], pw), [t[1], pw]),
        'a YAML flow line holding a public key and a password': (
            'deploy: {user: ci, key: "%s", password: "%s"}\n' % (pub, t[2]), [t[2]]),
        'a PGP clearsigned note holding a token': (
            '-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\nAPI_TOKEN=%s\n-----BEGIN PGP SIGNATURE-----\n\n%s\n'
            '=abcd\n-----END PGP SIGNATURE-----\n' % (t[3], r(64, B64)), [t[3]]),
        'a certificate cut before its END, then a token': (
            '-----BEGIN CERTIFICATE-----\nMIIB' + r(60, B64) + '\n\napi_token = %s\n' % t[4], [t[4]]),
        'a private key cut before its END, then "Name: value"': (
            priv.rsplit('-----END', 1)[0] + 'api-key: %s\n' % t[5], [t[5]]),
        'control: a token on its own line after a .pub line': (pub + '\ntoken: %s\n' % t[6], [t[6]]),
        'a certificate with no END, then a private key': (
            '-----BEGIN CERTIFICATE-----\n' + '\n'.join(rsa_body[:4]) + '\n' + '\n'.join(rsa) + '\n', rsa_body),
        'a certificate with no END, then a private key, then a whole certificate': (
            cert.split('-----END')[0] + '\n'.join(rsa) + '\n' + cert, rsa_body),
        'an ACCESS TOKEN block': (
            '-----BEGIN ACCESS TOKEN-----\n%s\n-----END ACCESS TOKEN-----\n' % (t[7] + t[7]), [t[7] + t[7]]),
        'a blob after an environment= option': ('environment="API_TOKEN=%s" %s\n' % (t[8], pub), [t[8]]),
        '"Note: <secret>" right after a private BEGIN': (
            '\n'.join(rsa[:1] + ['Note: ' + t[9]] + rsa[1:]) + '\n', [t[9]]),
        '"Comment: ... C:\\" in a private block, then the body': (
            '\n'.join(rsa[:1] + ['Comment: note C:\\'] + rsa[1:]) + '\n', rsa_body),
        # An armour line with a quote or code on it is no armour line, so the text is no block
        '.env, a quoted END, a token, a quoted key, then a quoted certificate': (
            bc + '\n' + cb + '\n' + ec + '"\nAPI_TOKEN=' + t[10] + '\nKEY="' + rsa[0] + '\n' + key + '\n' + rsa[-1]
            + '"\nCA="' + bc + '\n' + cb + '\n' + ec + '\n"\n', [t[10]] + rsa_body),
        'TOML triple quotes around a certificate, a key and a CA': (
            'cert = """\n' + bc + '\n' + cb + '\n' + ec + '"""\ntoken = "' + t[11] + '"\nkey = """' + rsa[0] + '\n' + key
            + '\n' + rsa[-1] + '"""\nca = """' + bc + '\n' + cb + '\n' + ec + '\n"""\n', [t[11]] + rsa_body),
        "Python ''' strings, a comment after the END": (
            "CERT = '''\n" + bc + '\n' + cb + '\n' + ec + "'''  # the leaf\nTOKEN = '" + t[12] + "'\nKEY = '''" + rsa[0]
            + '\n' + key + '\n' + rsa[-1] + "'''\nCA = '''" + bc + '\n' + cb + '\n' + ec + "\n'''\n", [t[12]] + rsa_body),
        'a comment after an END, then secrets, then a certificate': (
            bc + '\n' + cb + '\n' + ec + ' # leaf\npassword: ' + pw + '\napi_key = ' + t[13] + '\nCA: ' + bc + '\n' + cb
            + '\n' + ec + '\n', [pw, t[13]]),
        'colour codes on an END line, a token and a prefixed key, then an END': (
            bc + '\n' + cb + '\n\x1b[32m' + ec + '\x1b[0m\ntoken = ' + t[14] + '\nKEY=' + rsa[0] + '\n' + key + '\n'
            + rsa[-1] + ' (the key)\n' + ec + '\n', [t[14]] + rsa_body),
        'a cut certificate, secrets, then a stray END': (
            bc + '\n' + '\n'.join(cert_body[:2]) + '\npassword: ' + pw + '\napi_token = ' + t[15] + '\n' + ec + '\n', [pw, t[15]]),
        # A .ppk is read no further than its own lines, and its Comment is free text
        '.ppk, then a passphrase line': (ppk([blob], [r(64, B64)]) + 'passphrase: ' + pw + '\n', [pw]),
        '.ppk, then the same key in OpenSSH form': (ppk([blob], [r(64, B64)]) + priv, ssh_body),
        ".ppk: its Comment line": (ppk([blob], [r(64, B64)], comment='deploy ' + t[16]), ['Comment: deploy ' + t[16]]),
        # A private body no positive test reads as public stays stored, whatever its label
        'a traditional RSA key relabelled CERTIFICATE, a zero-width space in a line': (
            armoured('CERTIFICATE', rsa_body[:2] + [rsa_body[2][:30] + ZWSP + rsa_body[2][30:]] + rsa_body[3:]),
            rsa_body[:2] + [rsa_body[2][:30] + ZWSP + rsa_body[2][30:]] + rsa_body[3:]),
        'a traditional RSA key relabelled CERTIFICATE, a stray byte in a line': (
            armoured('CERTIFICATE', rsa_body[:3] + [rsa_body[3][:9] + BAD_BYTE + rsa_body[3][9:]] + rsa_body[4:]),
            rsa_body[:3] + [rsa_body[3][:9] + BAD_BYTE + rsa_body[3][9:]] + rsa_body[4:]),
        'a relabelled key, a space inside its first line': (
            armoured('CERTIFICATE', [rsa_body[0][:20] + ' ' + rsa_body[0][20:]] + rsa_body[1:]),
            [rsa_body[0][:20] + ' ' + rsa_body[0][20:]] + rsa_body[1:]),
        'a relabelled key, a space before its first line': (
            armoured('CERTIFICATE', [' ' + rsa_body[0]] + rsa_body[1:]), rsa_body),
        'an api_token: line before a relabelled body': (
            armoured('CERTIFICATE', ['api_token: ' + t[17]] + rsa_body), [t[17]] + rsa_body),
        'a Key ID: line before a relabelled body': (
            armoured('PUBLIC KEY', ['Key ID: ' + t[18]] + rsa_body), [t[18]] + rsa_body),
        'a token line inside a real certificate': (
            armoured('CERTIFICATE', cert_body[:3] + ['token: ' + t[19]] + cert_body[3:]), [t[19]]),
        'a key cut into two CERTIFICATE blocks': (
            armoured('CERTIFICATE', p8_body[:12]) + armoured('CERTIFICATE', p8_body[12:]), p8_body),
        'a blob-shaped field with three = stays stored': ('ssh-rsa %s=== made@up\n' % two, [two + '===']),
        # A token-shaped value typed after a blob on a key-file line is stored alone, so it is hidden as its line was
        'a blob, then a typed token': ('%s %s %s\n' % (pub.split()[0], blob, word), [word]),
        'a blob, then a base64 private value': ('%s %s %s\n' % (pub.split()[0], blob, b64v), [b64v]),
    }
    for header in ('x-api-token: ', 'Comment: ', 'Subject: token ', 'Version: ', 'Hash: ', 'Charset: ', 'MessageID: '):
        secret = tok()
        shapes['"%s<token>" right after a private BEGIN' % header.strip()] = (
            '\n'.join(p8[:1] + [header + secret] + p8[1:]) + '\n', [secret])
    dek = KEYS['trad_rsa2048_enc'][i].read_text()
    dek_lines = [x for x in dek.splitlines() if x and not x.startswith('-----')]
    shapes['a DEK-encrypted key: its Proc-Type and DEK-Info lines, and its body'] = (dek, dek_lines)
    shapes['a DEK-encrypted key under CERTIFICATE, with its headers'] = (armoured('CERTIFICATE', [
        x for x in dek.splitlines() if not x.startswith('-----')]), dek_lines)
    shapes['a DEK-encrypted body under CERTIFICATE, its headers gone'] = (armoured('CERTIFICATE', body(dek)), body(dek))
    pgp = KEYS['pgp'][i].read_text()
    shapes['the GnuPG stand-in under PGP PUBLIC KEY BLOCK'] = (
        armoured('PGP PUBLIC KEY BLOCK', [x for x in pgp.splitlines() if not x.startswith('-----')]),
        [x for x in body(pgp) if len(x) >= 8])
    shapes["a PKCS#8 key's body under BEGIN and END CERTIFICATE"] = (armoured('CERTIFICATE', p8_body), p8_body)
    shapes['a traditional RSA body under BEGIN and END PUBLIC KEY'] = (armoured('PUBLIC KEY', rsa_body), rsa_body)
    shapes["an OpenSSH key's body under BEGIN and END CERTIFICATE"] = (armoured('CERTIFICATE', ssh_body), ssh_body)
    return shapes


def dropped_shapes():
    """What is positively public: name -> (text, what no harvest stores, what the bare harvest still stores)."""
    pub = MATERIAL['ssh-public'].strip()
    blob = pub.split()[1]
    public = [blob[i:i + 64] for i in range(0, len(blob), 64)]
    private = [r(64, B64) for _ in range(3)]
    key = KEYS['trad_rsa2048'][0].read_text()
    cert = MATERIAL['certificate']
    key_type = pub.split()[0]  # it goes with its blob (blob_spans): alone it would hide that type in every key line
    shapes = {
        "a .pub line's blob": (pub + '\n', [blob, key_type], []),
        "an authorized_keys line's blob, after its options": (
            'from="192.0.2.0/24",no-agent-forwarding ' + pub + '\n', [blob, key_type], []),
        "a known_hosts line's blob": ('host1.example ' + ' '.join(pub.split()[:2]) + '\n', [blob, key_type], []),
        # A side of a blob that isn't key-shaped is a comment or a host list, hidden wherever it shows if stored
        "a known_hosts line: github.com before the blob": (
            'github.com ' + ' '.join(pub.split()[:2]) + '\n', [blob, key_type, 'github.com'], []),
        "a .pub line: alice@laptop after the blob": (
            ' '.join(pub.split()[:2]) + ' alice@laptop\n', [blob, key_type, 'alice@laptop'], []),
        "a JSON config's public key": (json.dumps({'public_key': pub}) + '\n', [blob, key_type], []),
        'two certificates in one file': (cert + cert, body(cert), []),
        'a certificate, then a private key': (cert + key, body(cert), body(key)),
    }
    # a .ppk: its Public-Lines and structure lines go (the key type with them, which would hide that type in every other
    # key's public line); its Comment, salt, Private-Lines and Private-MAC stay
    for name, make in (('.ppk', ppk), ('an encrypted .ppk', ppk_encrypted)):
        text = make(public, private, comment='made-up-key-1')
        lines = text.splitlines()
        shapes[name + ': its Public-Lines and structure lines go; the rest stays'] = (
            text, [x for x in public if len(x) >= 8] + [x for x in lines if x.startswith(PPK_STRUCTURE_NAMES)] + ['ssh-ed25519'],
            private + [x for x in lines if x.startswith(('Comment:', 'Argon2-Salt:', 'Private-MAC:'))])
    for name, text in MATERIAL.items():
        if name not in ('ssh-public', 'pkcs7'):  # pkcs7: no positive test, so it stays stored
            shapes[name + ': its body'] = (text, [x for x in body(text) if len(x) >= 8],
                                           [x for x in text.splitlines() if x.startswith('Comment:')])
    return shapes


def test_public_removed_keeps_every_secret_beside_public_material():
    # These shapes stay stored: a secret beside public material, a private body under a public label in any form a
    # positive test can't read as public, header lines (free text), and anything after a .ppk. The bare harvest stores
    # each line whole, so every secret; the structured one stores only what a secret name gives, so it must keep what it
    # stores with nothing taken for public.
    for i in range(3):
        for name, (text, secrets) in kept_shapes(i).items():
            bare = shown(harvested('bare', text), text)
            assert all(s not in bare for s in secrets), ('bare', name, sum(s in bare for s in secrets))
            structured = shown(harvested('structured', text), text)
            with nothing_removed():
                before = shown(harvested('structured', text), text)
            assert all(s not in structured for s in secrets if s not in before), ('structured', name)
    # and a key file alone keeps every line of 8 or more characters but its armour, in all 25 types: no private line
    # reads as public material (an OpenSSH body line starting `AAAA` is no blob), and a DEK key's headers stay
    for t, paths in KEYS.items():
        for p in paths:
            text = p.read_text()
            bare = shown(harvested('bare', text), text)
            assert all(x not in bare for x in text.splitlines() if len(x) >= 8 and not x.startswith('-----')), (t, p.name)


def test_every_key_type_under_any_public_label_stays_stored():
    # All 25 types (DEK-encrypted, the PGP stand-in and RSA-512/768 included) under each public label: every body line
    # stays stored, since no private body passes a label's positive test.
    for t, paths in KEYS.items():
        for p in paths:
            lines = [x for x in p.read_text().splitlines() if not x.startswith('-----')]
            want = [x for x in lines if len(x) >= 8]
            for label in LABELS:
                text = armoured(label, lines)
                assert mod.public_removed(text) == text, (t, p.name, label)
            bare = shown(harvested('bare', armoured('CERTIFICATE', lines)), armoured('CERTIFICATE', lines))
            assert all(x not in bare for x in want), (t, p.name)
    assert len(KEYS) == 25, sorted(KEYS)


def test_public_removed_drops_public_material():
    for name, (text, gone, kept) in dropped_shapes().items():
        for kind in ('bare', 'structured'):
            assert not any(stored(harvested(kind, text), x) for x in gone), (kind, name)
        bare = shown(harvested('bare', text), text)
        assert all(x not in bare for x in kept), ('bare', name)
        with nothing_removed():  # and the shape is no empty case: with nothing taken for public the bare harvest stores some of it
            assert any(stored(harvested('bare', text), x) for x in gone), ('before', name)
    # A Public-Lines count longer than the text has lines is no count, so the line after it stays (a count one digit
    # past int()'s limit would raise); the count line itself is a .ppk structure line, and goes
    huge = 'Public-Lines: ' + '9' * (sys.int_info.default_max_str_digits + 1) + '\nx\n'
    assert mod.public_removed(huge) == '\nx\n' and mod.public_pieces(huge) == ['x']
    # a label with no positive test stays stored: PKCS#7 here
    pkcs7 = MATERIAL['pkcs7']
    assert mod.public_removed(pkcs7) == pkcs7
    # each positive test: the public material made here passes its own, and fails every other label's
    for name, label in (('certificate', 'CERTIFICATE'), ('csr', 'CERTIFICATE REQUEST'), ('crl-rsa', 'X509 CRL'),
                        ('crl-ec', 'X509 CRL'), ('crl-ed25519', 'X509 CRL'), ('spki-rsa', 'PUBLIC KEY'),
                        ('spki-x448', 'PUBLIC KEY'), ('pkcs1-public', 'RSA PUBLIC KEY'), ('ssh2-public', 'SSH2 PUBLIC KEY')):
        lines = body(MATERIAL[name])
        assert mod.public_body(label, lines), name
        assert not mod.public_body('PKCS7', lines) and not mod.public_body('EC PARAMETERS', lines), name
    assert not mod.public_body('CERTIFICATE', body(MATERIAL['pkcs1-public']))  # two INTEGERs end in no BIT STRING
    assert not mod.public_body('RSA PUBLIC KEY', body(MATERIAL['spki-rsa']))


def test_a_sign_stands_in_every_text_that_holds_public_material():
    # A harvest reads a text for public material only where one of PUBLIC_SIGNS stands, so each form public_cuts drops
    # must hold one, alone among a config's lines too; a text with none comes back as it is, unread.
    field = lambda x: len(x).to_bytes(4, 'big') + x
    blob = base64.b64encode(field(b'ssh-ed25519') + field(bytes(rnd.randrange(256) for _ in range(32)))).decode()
    rsa = base64.b64encode(bytes([0x30, 7, 2, 2, 0x51, 0x35, 2, 1, 3])).decode()  # two INTEGERs: a public RSA key's form
    forms = ['PuTTY-User-Key-File-3: ssh-rsa', 'Encryption: none', 'Encryption: aes256-cbc', 'Key-Derivation: Argon2id',
             'Argon2-Memory: 8192', 'Argon2-Passes: 13', 'Argon2-Parallelism: 1', 'Public-Lines: 6', 'Private-Lines: 14',
             'ssh-ed25519 ' + blob + ' me', '-----BEGIN RSA PUBLIC ' 'KEY-----\n' + rsa + '\n-----END RSA PUBLIC ' 'KEY-----',
             '---- BEGIN SSH2 PUBLIC ' 'KEY ----\n' + blob + '\n---- END SSH2 PUBLIC ' 'KEY ----']
    alone = set()
    for end in ('\n', '\r\n', '\r'):
        for form in forms:
            text = ('a = 1\n' + form + '\nb: 2\n').replace('\n', end)
            out = mod.public_removed(text)
            assert out != text and mod.private_text(text) == out, form
            signs = [sign for sign in mod.PUBLIC_SIGNS if sign in text]
            alone |= set(signs if len(signs) == 1 else ())
    assert alone == set(mod.PUBLIC_SIGNS)  # and each sign is some form's only one
    texts = [text for text, *_ in dropped_shapes().values()] if READY else []
    assert all(mod.private_text(t) == mod.public_removed(t) for t in texts)
    plain = 'token = "x"\n# a comment, no key\nurl: https://example.org\n'
    assert mod.private_text(plain) is plain and mod.public_removed(plain) == plain


def test_public_removed_keeps_line_numbers():
    # Every line end stays, so no line moves: in each of the line-end forms, with a last line end and without, the same
    # lines go, and the line ends are the text's own.
    texts = [text for i in range(3) for text, _ in kept_shapes(i).values()]
    texts += [text for text, _, _ in dropped_shapes().values()] + list(MATERIAL.values())
    for text in texts:
        for cut in (text, text.rstrip('\n')):
            lf = mod.public_removed(cut)
            for end in ('\n', '\r\n', '\r'):
                t = cut.replace('\n', end)
                out = mod.public_removed(t)
                assert len(LINE_END.split(out)) == len(LINE_END.split(t)), t[:40]
                assert LINE_END.findall(out) == LINE_END.findall(t), t[:40]
                assert out == lf.replace('\n', end), t[:40]


def test_a_key_file_splits_into_values_by_its_lines():
    # A key file's values are its lines (splitlines, then strip), so passwords joined by a form feed, U+2028 or NEL, or
    # one with a pasted NBSP or U+3000, are each stored alone: hidden in an outside line too
    seps = {'form feed': chr(0x0c), 'U+2028': chr(0x2028), 'NEL': chr(0x85)}
    texts = []
    for name, sep in seps.items():
        pw1, pw2 = 'Hx' + r(10) + '!' + r(6), 'Hy' + r(10) + '!' + r(6)
        texts.append(pw1 + sep + pw2 + '\n')
        values = harvested('bare', texts[-1])
        assert all(pw not in shown(values, 'echo %s done' % pw) for pw in (pw1, pw2)), name
    for name, pad in (('NBSP', chr(0xa0)), ('U+3000', chr(0x3000))):
        pw = 'Hx' + r(10) + '!' + r(6)
        texts.append(pw + pad + '\n')
        assert pw not in shown(harvested('bare', texts[-1]), 'echo %s done' % pw), name
    # and a text with no public material gives exactly its lines
    texts += [text for i in range(3) for text, _ in kept_shapes(i).values()] + [p.read_text() for ps in KEYS.values() for p in ps]
    plain = [t for t in texts if all(spans == [] for _, spans in mod.public_cuts(t))]
    assert len(plain) > len(KEYS), len(plain)
    for t in plain:
        assert mod.public_pieces(t) == [x.strip() for x in t.splitlines() if x.strip()], t[:40]


def test_an_rsa_3072_private_line_hides_nothing_of_other_public_keys():
    # ssh-keygen's default RSA key (3072 bits) has a 9th body line that ends in its private section's `ssh-rsa` header.
    # Stored line by line, its tail piece hid those 14 characters in every other RSA-3072 public key. A key type's
    # header is the same in every key of the type, so it is public in the piece test.
    name = b'ssh-' b'rsa'
    head = struct.pack('>I', len(name)) + name
    header = base64.b64encode(head).decode()[:len(head) * 8 // 6]  # the characters its own bytes decide, 6 bits each
    key = SETS[0]['rsa3072']
    lines = body(key)
    values = harvested('bare', key)
    assert lines[8].endswith(header) and lines[8] in values
    with stored_only(values):
        for s in SETS[1:4]:
            pub = s['rsa3072.pub']
            for text in (pub, 'from="192.0.2.0/24",no-agent-forwarding ' + pub, 'host.example ' + ' '.join(pub.split()[:2])):
                assert header in text and hidden(text) == [], text[:40]


def test_ssh_header_parts_count_from_eight_characters():
    # A start or end of a value that is part of a key-type header's base64 counts from PIECE_MIN (8): a shorter part
    # can't make a piece alone, and counted, a chance match would let a cut show up to 6 more characters
    assert len(mod.SSH_HEADER_B64) == 3 * len(mod.SSH_HEADER_NAMES)  # each name at its three byte alignments
    for h in mod.SSH_HEADER_B64:
        assert (mod.ssh_head(h[-7:] + 'x' * 20), mod.ssh_head(h[-8:] + 'x' * 20)) == (0, 8), h
        assert (mod.ssh_tail('x' * 20 + h[:7]), mod.ssh_tail('x' * 20 + h[:8])) == (0, 8), h
        assert mod.public_len(h[-8:] + 'x' * 20) == 8 and mod.public_tail('x' * 20 + h[:8]) == 8, h
        assert mod.public_len(h + 'x' * 20) == len(h) and mod.public_tail('x' * 20 + h) == len(h), h


def test_a_tail_piece_that_starts_with_an_ssh_header_counts_past_it():
    # A tail piece's own start is public as a value's start is when it ends a key-type header's base64, so a tail piece
    # that starts with a whole header counts from PIECE_MIN characters past it, as a head piece does (the boundary case,
    # on every header)
    for h in mod.SSH_HEADER_B64:
        for past, hide in (('Ab3dEfGh', True), ('Ab3dEfG', False)):
            with stored_only(['Zq9' + h + past]):
                assert bool(hidden('cut: ' + h + past)) is hide, (h, past)


def test_a_long_key_file_line_is_stored():
    # A key-file line of any length is a stored value: a ceiling would have no reason. 100,000 characters cost a hook
    # call +73 ms of compile. It holds one of KV_LINE's words, as a random line that long almost always does.
    line = 'Zq' + r(50_000) + 'key' + r(100_000 - 50_006) + '7'
    t0 = time.process_time()
    values = harvested('bare', line + '\n')
    # 30 s of CPU: 150 times the measured 0.2 s, and with KV_LINE trying every character as a start the harvest took 455
    # s, so a regression fails here and a busy host doesn't
    assert time.process_time() - t0 < 30
    assert line in values
    assert line not in shown(values, 'echo ' + line + ' done')


def test_a_capability_urls_parts_are_stored():
    # A URL kept as a key file's line is a capability whose secret is a path or query part, and a cut of the URL showed
    # it (the URL itself is no key shape, so it had no pieces). Each key-shaped part is now a stored value of its own:
    # hidden alone, and its head hidden under a cut of the URL. A URL with no key-shaped part adds none. Made-up values
    # from a generator of this test's own, built from pieces.
    g = random.Random(129)
    rand = lambda n, chars=alnum: ''.join(g.choice(chars) for _ in range(n))  # noqa: E731
    hook_id, hook_token = rand(19, string.digits), 'Zq' + rand(64, alnum + '-_') + '7x'  # 68 base64url characters
    webhook = 'https://' + 'chat.example.com' + '/api/webhooks/' + hook_id + '/' + hook_token
    token = 'Zq' + rand(26) + '7'
    query = 'https://' + 'push.example.net' + '/v1/send?channel=ops&token=' + token + '&ttl=60'
    slack_token = 'Zq' + rand(21) + '7'
    slack = 'hooks.example.com' + '/services/' + 'T' + rand(8, string.ascii_uppercase) + '/' + 'B' + rand(8, string.ascii_uppercase) + '/' + slack_token
    docs = 'https://' + 'example.com' + '/docs/getting-started'
    values = harvested('bare', '\n'.join((webhook, query, slack, docs)) + '\n')
    for part in (hook_token, token, slack_token):
        assert part in values, len(part)
        assert part not in shown(values, 'the token is ' + part + ' here')
    assert hook_id not in values, 'digits only: no key shape, so no part'
    # the docs URL has no key-shaped part, so its line alone is stored: whole, as every line of a bare key file is
    assert [v for v in values if v in docs] == [docs], [v for v in values if v in docs]
    for url, part in ((webhook, hook_token), (query, token), (slack, slack_token)):
        cut = url[:url.index(part) + 20]  # an output cap or `head -c` ends the URL inside its secret part
        assert part[:20] not in shown(values, cut + '\n'), url[:30]


def test_public_tail_reads_a_long_run_of_breaks_back_once():
    # public_tail searched PEM_BREAKS + PEM_TAIL at each place of a run of breaks inside a one-line key, reading the run
    # to its end each time: 37 s for 65,536 spaces, 41 s for `\n` escapes. It finds the last END line once and reads the
    # breaks back from it.
    head, end = '-----BEGIN ' 'PRIVATE KEY-----', '-----END ' 'PRIVATE KEY-----'
    # A value is a key's only with a start after its head, so each shape has a first line's start (made up, built from
    # pieces) after the BEGIN line
    key = head + '\n' + 'MIIEvQ' + 'IBADAN' + 'BgkqhkiG9w0BAQEFAASC'
    for run in (' ' * 65_536, '\\n' * 32_768):
        for v, want in ((key + run + 'x' + end, len(end)), (key + 'x' + run + end, len(run) + len(end))):
            t0 = time.process_time()
            assert mod.public_tail(v) == want
            # 5 s of CPU: the search took 37 s here and the walk back takes a few milliseconds, so a regression
            # fails and load doesn't
            assert time.process_time() - t0 < 5
    # and the search's answers on random shapes after a BEGIN: spaces, line ends, `\n` and `\r` behind backslash runs,
    # bare backslashes, n and r, END lines alone and glued
    search = re.compile(mod.PEM_BREAKS + mod.PEM_TAIL)
    toks = [' ', '\t', '\n', '\r\n', '\\n', '\\\\n', '\\r', '\\', 'n', 'r', 'x', chr(0xa0), chr(0x2028), end,
            '-----END EC ' 'PRIVATE KEY-----', '-----END ' 'PRIVATE KEY', '-----', head]
    for _ in range(5000):
        v = key + ''.join(rnd.choice(toks) for _ in range(rnd.randrange(14)))
        if mod.pem_value(v):
            m = None
            for m in search.finditer(v, re.search(mod.PEM_HEAD, v).end()):
                pass
            assert mod.public_tail(v) == max(len(v) - m.start() if m else 0, mod.ssh_tail(v)), v


# The password-hash rule's forms, X's app bearer token and the bearer rule's `%`. These need no key tool. Made-up values
# from their own generator, so they are the same whatever ran before.
hr = random.Random(163)
CRYPT64 = alnum + './'  # crypt(3)'s base64 alphabet


def hr_s(n, chars=alnum):
    return ''.join(hr.choice(chars) for _ in range(n))


def hr_b64(n):  # n random bytes in padded base64, as Django writes a PBKDF2 hash
    return base64.b64encode(bytes(hr.randrange(256) for _ in range(n))).decode()


# Each form the password-hash rule knows: name -> a function giving (its public head, the rest), at the lengths the
# tools write (libxcrypt's crypt and crypt_gensalt, openssl passwd, Django, Nextcloud).
HASH_FORMS = {
    'bcrypt': lambda: ('$2b$12$', hr_s(53, CRYPT64)),  # 22 of salt, 31 of hash
    'argon2id': lambda: ('$argon2id$v=19$m=65536,t=3,p=4$', hr_s(22, B64) + '$' + hr_s(43, B64)),  # 16 and 32 bytes
    'argon2id without v=': lambda: ('$argon2id$m=65536,t=3,p=4$', hr_s(22, B64) + '$' + hr_s(43, B64)),  # argon2 1.0
    'sha256-crypt': lambda: ('$5$', hr_s(16, CRYPT64) + '$' + hr_s(43, CRYPT64)),
    'sha256-crypt with rounds': lambda: ('$5$rounds=535000$', hr_s(16, CRYPT64) + '$' + hr_s(43, CRYPT64)),  # passlib's
    'sha512-crypt': lambda: ('$6$', hr_s(16, CRYPT64) + '$' + hr_s(86, CRYPT64)),
    'sha512-crypt with rounds': lambda: ('$6$rounds=656000$', hr_s(16, CRYPT64) + '$' + hr_s(86, CRYPT64)),  # passlib's
    'yescrypt': lambda: ('$y$j9T$', hr_s(22, CRYPT64) + '$' + hr_s(43, CRYPT64)),  # j9T: mkpasswd's default costs
    'gost-yescrypt': lambda: ('$gy$j9T$', hr_s(22, CRYPT64) + '$' + hr_s(43, CRYPT64)),
    'md5crypt': lambda: ('$1$', hr_s(8, CRYPT64) + '$' + hr_s(22, CRYPT64)),
    'apr1': lambda: ('$apr1$', hr_s(8, CRYPT64) + '$' + hr_s(22, CRYPT64)),  # htpasswd's default
    'scrypt': lambda: ('$7$' + hr_s(11, CRYPT64), hr_s(22, CRYPT64) + '$' + hr_s(43, CRYPT64)),  # N, r, p: 11
    'django pbkdf2_sha256': lambda: ('pbkdf2_sha256$600000$', hr_s(22) + '$' + hr_b64(32)),  # Django 4.2's iterations
    'django pbkdf2_sha1': lambda: ('pbkdf2_sha1$600000$', hr_s(22) + '$' + hr_b64(20)),
    # crypt(5)'s other forms and salts: an empty salt and a punctuated one, as libxcrypt and openssl write them
    'bcrypt $2x$': lambda: ('$2x$10$', hr_s(53, CRYPT64)),
    'md5crypt with no salt': lambda: ('$1$', '$' + hr_s(22, CRYPT64)),  # openssl passwd -1 -salt ''
    'md5crypt web-01': lambda: ('$1$', 'web-01$' + hr_s(22, CRYPT64)),
    'sha256-crypt with no salt': lambda: ('$5$', '$' + hr_s(43, CRYPT64)),
    'sha512-crypt with no salt': lambda: ('$6$', '$' + hr_s(86, CRYPT64)),
    'sha512-crypt my_salt': lambda: ('$6$', 'my_salt$' + hr_s(86, CRYPT64)),
    'sha1crypt': lambda: ('$sha1$480000$', hr_s(20, CRYPT64) + '$' + hr_s(28, CRYPT64)),  # what libxcrypt writes
    'SunMD5': lambda: ('$md5,rounds=5000$', hr_s(8, CRYPT64) + '$$' + hr_s(22, CRYPT64)),
    'SunMD5 with one $': lambda: ('$md5$', hr_s(8, CRYPT64) + '$' + hr_s(22, CRYPT64)),
    # Argon2's shortest salt and tag (8 and 4 bytes); the labels Django and Nextcloud write before argon2 and bcrypt,
    # and Django's scrypt (its hashers.py: n, the salt, r and p, then 64 bytes)
    'argon2id shortest': lambda: ('$argon2id$v=19$m=65536,t=3,p=4$', hr_s(11, B64) + '$' + hr_s(6, B64)),
    'django argon2': lambda: ('argon2$argon2id$v=19$m=102400,t=2,p=8$', hr_s(22, B64) + '$' + hr_s(43, B64)),
    'django bcrypt_sha256': lambda: ('bcrypt_sha256$$2b$12$', hr_s(53, CRYPT64)),
    'django bcrypt': lambda: ('bcrypt$$2b$12$', hr_s(53, CRYPT64)),
    'django scrypt': lambda: ('scrypt$16384$', hr_s(22) + '$8$5$' + hr_b64(64)),
    'nextcloud argon2id': lambda: ('3|$argon2id$v=19$m=65536,t=4,p=1$', hr_s(22, B64) + '$' + hr_s(43, B64)),
    'nextcloud bcrypt': lambda: ('1|$2y$10$', hr_s(53, CRYPT64)),
}


def x_tail(n=95):
    """An X app bearer token's tail: letters and digits with URL-encoded `+`, `/` and `=` (`%2B`, `%2F`, `%3D`), as
    in X's documented example, which has 95. Its first character is no `A`, so the token's run of `A`s is as made."""
    out = hr.choice(alnum.replace('A', ''))
    while len(out) < n:
        # 0.05: about 4 escapes in 95 characters (X's example has 3)
        out += hr.choice(('%2B', '%2F', '%3D')) if hr.random() < 0.05 else hr.choice(alnum)
    return out[:n]


@contextlib.contextmanager
def rules_only():  # every rule, and no stored value
    mod.KNOWN = {}
    mod.RULES = mod.compile_rules(mod.KNOWN)
    try:
        yield
    finally:
        mod.KNOWN, mod.RULES = {}, []


def named(text):  # (start, end, rule) of each span the rules in place hide in text
    return [(a, b, name) for a, b, name, _ in mod.scan(text, mod.Stats())]


def test_every_password_hash_form_is_hidden_whole():
    # 30 made-up hashes of each form, each hidden whole inside a sentence and on a shadow line.
    missed = []
    with rules_only():
        for form, make in HASH_FORMS.items():
            for _ in range(30):  # 30 of each form
                h = ''.join(make())
                for text in ('alice set ' + h + ' as the hash', 'alice:' + h + ':20000:0:99999:7:::'):
                    at = text.index(h)
                    if named(text) != [(at, at + len(h), 'password-hash')]:
                        missed.append((form, text))
    assert not missed, (len(missed), missed[:3])


def test_a_stored_hash_s_pieces_start_at_its_salt():
    # A stored hash of each form has pieces (its token rule matches it whole, a label too), and its parameter head is
    # public: public_len reads it from the form's named group, so a text naming the head keeps it and a cut is a piece
    # from PIECE_MIN characters past it, a cut dropping the last 30 characters too.
    for form, make in HASH_FORMS.items():
        head, rest = make()
        h = head + rest
        assert mod.key_shaped(h) and mod.public_len(h) == len(head), form
        n = len(head) + mod.PIECE_MIN  # the shortest head cut that is a piece
        with stored_only([h]):
            for t in ('the format is ' + head + ' then salt and hash', 'grep -c "' + head + '" /etc/shadow'):
                assert hidden(t) == [], (form, t)
            assert hidden('cut ' + h[:n - 1] + ' end') == [], form
            assert hidden('cut ' + h[:n] + ' end') == [(4, 4 + n)], form
            if len(h) - 30 >= n:
                assert hidden('cut ' + h[:-30] + ' end') == [(4, 4 + len(h) - 30)], form


def test_a_stored_x_bearer_token_s_pieces_start_past_its_run_of_as():
    # An X app bearer token starts with a run of `A`s (21 in X's documented example), and a stored value's leading run
    # of 20 or more `A`s is public, whatever follows: the harvests store the token, its decoded form (`%2B` as `+`) and
    # other parts of it, so a run of `A`s in other text (base64 of zero bytes in a key, a blob or a dump) is no piece of
    # any of them, and a cut needs PIECE_MIN past the run. Through the harvests: a bare key file and a structured one.
    v = 'A' * 21 + x_tail()
    assert '%' in v and mod.key_shaped(v) and mod.public_len(v) == 21
    assert mod.public_len('A' * 24 + 'B3NzaC1yc2E' + hr_s(40, B64)) == 24  # base64 of zero bytes, then more
    for kind, text in (('bare', v + '\n'), ('structured', 'X_BEARER_TOKEN=' + v + '\n')):
        values = harvested(kind, text)
        assert v in values and len(values) > 1, (kind, values)  # the token and its decoded form at least
        with stored_only(values):
            for t in ('zeros: ' + 'A' * 24 + ' end', 'AAAAB3NzaC1yc2EAAAADAQABAAABgQ ' + 'A' * 64 + '\n',
                      'zeros: ' + 'A' * 21 + ' end', 'A' * 21):
                assert hidden(t) == [], (kind, t)
            assert hidden('cut ' + v[:28] + ' end') == [], kind
            assert hidden('cut ' + v[:29] + ' end') == [(4, 33)], kind
            assert hidden('cut ' + v[:60] + '\n') == [(4, 64)], kind


def test_the_x_bearer_token_is_hidden():
    # A run of 20 or more `A`s, then 60 or more of [A-Za-z0-9%]. 21 `A`s and 95 characters (X's documented example's
    # shape) are hidden whole; 19 `A`s are not this rule's.
    x_rule = re.compile(dict(mod.TOKEN_RULES)['x-bearer-token'])
    with rules_only():
        for i in range(30):  # 30 tokens, as the hash test makes of each form
            tail = x_tail() if i % 2 else hr.choice(alnum.replace('A', '')) + hr_s(94, alnum + '%')
            for text in ('curl with ' + 'A' * 21 + tail + ' as the app key', 'X_BEARER=' + 'A' * 21 + tail + '\n'):
                at = text.index('A' * 21)
                assert named(text) == [(at, at + 21 + 95, 'x-bearer-token')], text
            text = 'curl with ' + 'A' * 19 + tail + ' as the app key'
            assert not x_rule.search(text) and 'x-bearer-token' not in [n for _, _, n in named(text)], text


def test_a_bearer_token_with_percent_escapes_is_hidden():
    # A URL-encoded bearer token holds `%`, which must not end the bearer rule's value: 24 random characters holding
    # `%2B` and `%3D` are hidden whole.
    with rules_only():
        for _ in range(30):  # 30 tokens, as the hash test makes of each form
            k, m = sorted((hr.randrange(0, 19), hr.randrange(0, 19)))  # where the two escapes go among 18 others
            v = hr_s(k) + '%2B' + hr_s(m - k) + '%3D' + hr_s(18 - m)
            text = 'curl -H "Authorization: Bearer ' + v + '" https://api.example/'
            at = text.index(v)
            assert len(v) == 24 and named(text) == [(at, at + 24, 'bearer-token')], text


def test_crypt5_s_longest_and_empty_salts_are_hidden_whole():
    # crypt(5)'s formats: scrypt's `$7$` then 11 to 97 characters (N, r and p, then a salt of up to 86), and yescrypt's
    # and gost-yescrypt's salt of 0 to 86. The longest scrypt salt and an empty or longest yescrypt salt are hidden
    # whole, in a sentence and on a shadow line.
    with rules_only():
        for _ in range(30):  # 30 of each, as the hash test makes of each form
            for h in ('$7$' + hr_s(11, CRYPT64) + hr_s(86, CRYPT64) + '$' + hr_s(43, CRYPT64),
                      '$y$j9T$$' + hr_s(43, CRYPT64), '$gy$j9T$$' + hr_s(43, CRYPT64),
                      '$y$j9T$' + hr_s(86, CRYPT64) + '$' + hr_s(43, CRYPT64)):
                for text in ('alice set ' + h + ' as the hash', 'alice:' + h + ':20000:0:99999:7:::'):
                    at = text.index(h)
                    assert named(text) == [(at, at + len(h), 'password-hash')], text


def test_one_line_base64url_of_binary_data_is_no_x_token():
    # Base64url of binary data on one line (a JSON field, a JWE) has runs of `A`s (zero bytes) after its own `-` or `_`;
    # the X rule takes no start inside a base64url run, so none of them is a token. Blocks of 30 random bytes, 18 zero
    # bytes (24 `A`s, past the rule's 20) and 60 random bytes: a `-` or `_` comes before the run in 1 block of 32 and 60
    # characters with neither follow it in about 1 of 7, so the lookbehind without them takes about 9 of these 2,000
    # blocks (asserted: the text holds the case).
    data = b''.join(bytes(hr.randrange(256) for _ in range(30)) + bytes(18)
                    + bytes(hr.randrange(256) for _ in range(60)) for _ in range(2000))
    text = '{"data": "' + base64.urlsafe_b64encode(data).decode().rstrip('=') + '"}'
    x_rule = re.compile(dict(mod.TOKEN_RULES)['x-bearer-token'])
    before = re.compile(r'(?<![A-Za-z0-9+/%])(?P<xbearer>A{20,}+)[A-Za-z0-9%]{60,}')  # the rule without its edge
    assert before.search(text)
    assert not x_rule.search(text)
    with rules_only():
        assert 'x-bearer-token' not in [n for _, _, n in named(text)]


def test_the_x_bearer_token_after_bearer_a_quote_or_equals_is_hidden():
    # Where an X token stands in text (after `Bearer `, a quote, `=`) is outside the rule's lookbehind, so the rule
    # takes it there whole.
    x_rule = re.compile(dict(mod.TOKEN_RULES)['x-bearer-token'])
    with rules_only():
        for _ in range(30):  # 30 tokens, as the hash test makes of each form
            tok = 'A' * 21 + x_tail()
            for text in ('curl -H "Authorization: Bearer ' + tok + '" https://api.example/',
                         '{"app_bearer": "' + tok + '"}', "app = '" + tok + "'", 'X_BEARER=' + tok + '\n'):
                at = text.index(tok)
                assert [m.span() for m in x_rule.finditer(text)] == [(at, at + len(tok))], text
                assert [(a, b) for a, b, _ in named(text)] == [(at, at + len(tok))], text


def test_an_x_token_and_a_django_hash_after_a_json_escape_are_hidden_whole():
    # A token on the next line of a JSON string or a repr follows `\n` or `\t` as written, whose letter the other token
    # rules let a match start after: the X rule and Django's form do too.
    with rules_only():
        for _ in range(30):  # 30 of each, as the hash test makes of each form
            x = 'A' * 21 + x_tail()
            head, rest = HASH_FORMS['django pbkdf2_sha256']()
            dj = head + rest
            for secret, text in ((x, '{"stdout": "token file:\\n' + x + '\\n"}'), (x, 'name\\t' + x + '\\tok'),
                                 (dj, '{"out": "users:\\n' + dj + '\\n"}'), (dj, 'a\\t' + dj + '\\tb')):
                at = text.index(secret)
                assert [(a, b) for a, b, _ in named(text)] == [(at, at + len(secret))], text


def test_an_x_or_bearer_token_after_a_url_encoded_delimiter_is_hidden():
    # A token in a query string or a header written into a URL follows `%3D`, `%20`, `%22`... whose last character is a
    # letter or digit: the X rule starts after those (either case), and the bearer rule's value follows `Bearer%20`. The
    # control: URL-encoded base64 of binary data gives no X hit (`%2B` and `%2F` stay out; a rule that took a start
    # after them finds some there).
    with rules_only():
        for _ in range(30):  # 30 tokens, as the hash test makes of each form
            x = 'A' * 21 + x_tail()
            k, m = sorted((hr.randrange(0, 19), hr.randrange(0, 19)))  # where the two escapes go among 18 others
            b = hr_s(k) + '%2B' + hr_s(m - k) + '%3D' + hr_s(18 - m)
            for secret, text in ((x, 'https://a.example/login?next=%2Fx%3Ftoken%3D' + x + '&x=1'),
                                 (x, 'GET /cb?state=%22' + x + '%22'), (x, 'q=a%2cb%3d' + x + '%26z'),
                                 (x, 'h=Authorization%3A%20Bearer%20' + x), (b, 'h=Authorization%3A%20Bearer%20' + b)):
                # hidden from its first character; in URL-encoded text the X rule's tail, URL-encoded itself, also
                # takes the escapes after it (`%22`, `%26z`): more hidden, never less
                at = text.index(secret)
                spans = [(a, b_) for a, b_, _ in named(text)]
                assert len(spans) == 1 and spans[0][0] == at and spans[0][1] >= at + len(secret), text
    # as in the base64url test: zero runs among random bytes
    data = b''.join(bytes(hr.randrange(256) for _ in range(30)) + bytes(18)
                    + bytes(hr.randrange(256) for _ in range(60)) for _ in range(2000))
    blob = urllib.parse.quote(base64.b64encode(data).decode(), safe='')
    x_rule = re.compile(dict(mod.TOKEN_RULES)['x-bearer-token'])
    assert re.search(r'(?<=%2[BF])A{20,}+[A-Za-z0-9%]{60,}', blob) and not x_rule.search('d=' + blob + '&e=1')


def bearer_value():
    """A made-up URL-encoded bearer value: 18 random letters and digits with three of `%2B`, `%2F` and `%3D` among
    them, 27 characters (and a digit, so the rule's mixed check holds)."""
    v = hr_s(6)
    for _ in range(3):
        v += hr.choice(('%2B', '%2F', '%3D')) + hr_s(4)
    return v


def test_a_bearer_value_after_a_form_encoded_plus_is_hidden():
    # Form encoding (urlencode, quote_plus) writes a space as `+`, so a header in a form or a query reads
    # `Authorization%3A+Bearer+<token>`; the bearer rule's separator takes `+` too. Before, these showed whole.
    with rules_only():
        for _ in range(30):  # 30 tokens, as the hash test makes of each form
            v = bearer_value()
            raw = hr_s(8) + '+' + hr_s(7) + '/' + hr_s(7) + '='  # a b64token as a header holds it
            enc = urllib.parse.quote_plus(raw)
            for secret, text in ((v, 'h=Authorization%3A+Bearer+' + v + '&x=1'), (v, 'Authorization=Bearer+' + v),
                                 (v, 'auth=Basic+' + v + '&y=2'),
                                 (enc, urllib.parse.urlencode({'h': 'Authorization: Bearer ' + raw}))):
                at = text.index(secret)
                assert named(text) == [(at, at + len(secret), 'bearer-token')], text


def test_a_long_run_after_bearer_costs_no_memory():
    # A greedy repeat of a group keeps a frame per repeat: the separator `(?:[ \t]|%20)+` took 123 MB for a million
    # spaces after `bearer` (1.43 GB for 10 million). Both of the rule's groups repeat possessively, so 10 million
    # spaces, `%20`s, `+`s or value characters after `bearer` cost under 1 MB (0.0 measured).
    import tracemalloc
    rx = re.compile(dict((n, p) for n, p, _ in mod.VALUE_RULES)['bearer-token'])
    n = 10_000_000
    for text in ('bearer' + ' ' * n, 'Bearer' + '%20' * (n // 3), 'Basic' + '+' * n, 'bearer ' + 'a1' * (n // 2),
                 'bearer ' + 'a%2B' * (n // 4)):
        tracemalloc.start()
        try:
            rx.search(text)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        assert peak < 1 << 20, (text[:12], peak)


def test_an_encoded_space_ends_a_bearer_value():
    # A bearer or basic value never holds an encoded space (RFC 6750's b64token has none; its `+`, `/` and `=` encode as
    # %2B, %2F and %3D), so `%20` ends the value: a documentation link to OpenZFS's
    # `Basic%20Concepts/dRAID%20Howto.html` (whose second `%20` made the value mixed) is no token, and a value with %2B,
    # %2F and %3D is hidden whole, up to a `%20` after it.
    with rules_only():
        link = 'https://docs.example.org/openzfs-docs/Basic%20Concepts/dRAID%20Howto.html'
        for text in (link, '<a href="' + link + '">dRAID</a>', 'see ' + link.replace('Basic', 'basic')):
            assert named(text) == [], text
        for _ in range(30):  # 30 tokens, as the hash test makes of each form
            v = bearer_value()
            for text in ('h=Authorization%3A%20Bearer%20' + v + '%20x', 'curl -H "Authorization: Bearer ' + v + '"',
                         'q=Basic+' + v + '%20and%20more'):
                at = text.index(v)
                assert named(text) == [(at, at + len(v), 'bearer-token')], text


def folder(s, i):
    """Key set s as a key folder: file name -> text. i names its known_hosts line's host."""
    files = {}
    for kind in keygen.SSH_KINDS:
        pub = s[kind + '.pub'].strip()
        files.update({kind: s[kind], kind + '.pub': pub + '\n',
                      'authorized_keys-' + kind: 'from="192.0.2.0/24",no-agent-forwarding ' + pub + '\n',
                      'known_hosts-' + kind: 'host%d.example ' % i + ' '.join(pub.split()[:2]) + '\n'})
    for kind in keygen.PUTTY_KINDS:
        files['ppk-' + kind], files['ppkpub-' + kind] = s['ppk-' + kind], s['ppkpub-' + kind]
    files.update({'sshcom': s['sshcom'], 'sshcompub': s['sshcompub'], 'combined': s['rsa.key'] + s['rsa.crt'],
                  'ec.crt': s['ec.crt']})
    return files


def private_lines(s):
    """Key set s's private lines: its OpenSSH keys' and RSA key's body lines, the SSH2 key's, and the .ppk keys'
    Private-Lines."""
    out = [x for kind in keygen.SSH_KINDS for x in body(s[kind])] + body(s['rsa.key']) + body(s['sshcom'])
    for kind in keygen.PUTTY_KINDS:
        lines = s['ppk-' + kind].splitlines()
        k = next(i for i, x in enumerate(lines) if x.startswith('Private-' 'Lines:'))
        out += lines[k + 1:k + 1 + int(lines[k].split(':')[1])]
    return out


def others(s):
    """Key set s's public material as other text shows it, 27 texts: each .pub line alone, with an option and as a
    known_hosts line; the .ppk keys' OpenSSH public keys; the SSH2 public block; both certificates."""
    out = []
    for kind in keygen.SSH_KINDS:
        pub = s[kind + '.pub']
        out += [pub, 'from="x" ' + pub, 'h ' + ' '.join(pub.split()[:2]) + '\n']
    return out + [s['ppkpub-' + kind] for kind in keygen.PUTTY_KINDS] + [s['sshcompub'], s['ec.crt'], s['rsa.crt']]


def test_other_keys_public_material_loses_only_the_ssh2_comment():
    # Two key folders stored, then three other key sets' public material of the same kinds read. Every private line is a
    # stored value, and what the folders' values hide of the other keys' public text lies in an SSH2 public block's
    # `Comment: "rsa-key-<date>"` line alone: puttygen gives every RSA key made on one day that comment, and the
    # folder's SSH2 private key stores it as a header line (an accepted cost).
    if not PUTTY:
        return
    kept = private = hit = texts = chars = total = 0
    outside = []  # hidden spans that lie in no such Comment line
    for i, s in enumerate(SETS[:2]):
        values = list(dict.fromkeys(v for text in folder(s, i).values() for v in harvested('bare', text)))
        lines = [x for x in private_lines(s) if len(x) >= 8]  # a shorter one is stored nowhere (keep())
        kept, private = kept + sum(x in values for x in lines), private + len(lines)
        with stored_only(values):
            for text in (t for other in SETS[2:] for t in others(other)):
                spans = hidden(text)
                for a, b in spans:
                    start, end = text.rfind('\n', 0, a) + 1, text.find('\n', a)
                    end = len(text) if end < 0 else end
                    if not (text[start:end].startswith('Comment: "rsa-key-') and b <= end):
                        outside.append((text[:24], text[a:b]))
                texts, total, hit = texts + 1, total + len(text), hit + bool(spans)
                chars += sum(b - a for a, b in spans)
    print(f'   private lines stored {kept} of {private}; other keys\' public texts hit {hit} of {texts}, characters '
          f'hidden {chars} of {total} ({len(outside)} spans outside a Comment line)')
    assert kept == private and not outside, outside[:3]


# ---- One private-key rule and its mirror; the colour window's guard --------------------------
# 23 key types (RSA-512 and RSA-768 are the tests' above); the DER types (no OpenSSH, PGP or DEK-encrypted
# key); the types with a DER or OpenSSH start (STRICT)
FULL_TYPES = [t for t in keygen.TYPES if t not in ('trad_rsa512', 'trad_rsa768')]
DER_TYPES = [t for t in FULL_TYPES if not t.startswith(('ssh_', 'pgp')) and t != 'trad_rsa2048_enc']
STRICT_TYPES = [t for t in FULL_TYPES if t not in ('pgp', 'trad_rsa2048_enc')]
# How many characters of a type's first body line are public, the same in every key of the type (the prefix 95% of 200
# keys share): EC and Ed keys' DER headers, an encrypted key's algorithm header; RSA's and OpenSSH's first lines are
# public whole (the modulus, the public key), so 70; the DEK-encrypted and PGP bodies are private from the start.
PUB = {'p8_ec256': 48, 'p8_ec384': 46, 'p8_ed25519': 21, 'p8_ed448': 21, 'trad_ec256': 9, 'trad_ec384': 10,
       'p8_enc_rsa2048': 48, 'trad_rsa2048_enc': 0, 'pgp': 0, 'ssh_ed25519_enc': 62}
# The prefix of a one-line DER key that 95% of 200 keys of the type share: RSA's is short only because its length bytes
# vary, and its next 20 or so characters are DER header and the public modulus
DER_PREFIX = {'p8_ec256': 48, 'p8_ec384': 46, 'p8_ed25519': 21, 'p8_ed448': 21, 'p8_enc_rsa2048': 48, 'p8_rsa2048': 5,
              'p8_rsa3072': 5, 'p8_rsa4096': 4, 'trad_ec256': 9, 'trad_ec384': 10, 'trad_rsa2048': 4, 'trad_rsa3072': 4,
              'trad_rsa4096': 4}
CODES = re.compile(r'(?:\x1b|\\+u001[bB])\[[0-?]*[ -/]*[@-~]')  # terminal codes, raw or JSON-escaped: a reader's terminal drops them


def failed(missed):
    """A failing fresh-key test's message: how many cases failed, the first five, and the first one's key in full.
    Each case ends with its key's text, a throwaway made for this run and gone when the run ends, so the message is the
    only way to run the case again."""
    return '%d failed, the first %s\nthe first one\'s key, a throwaway made for this run:\n%s' % (
        len(missed), [m[:-1] for m in missed[:5]], missed[0][-1])


def shown_lines(out, lines, w=12):
    """The lines of which some w-character window is in out, its terminal codes removed."""
    out = CODES.sub('', out)
    return [x for x in lines if any(x[i:i + w] in out for i in range(len(x) - w + 1))]


def shown_run(spans, a, b):
    """The longest run of [a, b) that no span covers: what shows of a piece there. Read from the spans, so a few
    characters of the piece found elsewhere in the text by chance (a journal entry's hex ids) don't count."""
    covered = [False] * (b - a)
    for x, y in spans:
        covered[max(x, a) - a:max(min(y, b) - a, 0)] = [True] * max(min(y, b) - max(x, a), 0)
    return max((len(r) for r in ''.join('x' if c else '.' for c in covered).split('x')), default=0)


def shown_chars(out, secret, w=8):
    """How many characters of secret some w-character window of it in out covers."""
    cov = [False] * len(secret)
    for i in range(len(secret) - w + 1):
        if secret[i:i + w] in out:
            cov[i:i + w] = [True] * w
    return sum(cov)


def redacted(text):
    return mod.redact(text, mod.Stats())


def test_a_whole_key_is_hidden_in_every_shape():
    # 3 keys of each of the 23 types in the 17 shapes, each as is, with CRLF, and inside one and two JSON layers: no
    # body line shows
    shapes, missed, n = keygen.shapes(), [], 0
    with rules_only():
        for t in FULL_TYPES:
            for p in KEYS[t]:
                key = p.read_text()
                lines = keygen.body_lines(key)
                for sn, sf in shapes.items():
                    shaped = sf(key)
                    for vn, vf in keygen.VARIANTS.items():
                        n += 1
                        if shown_lines(redacted(vf(shaped)), lines):
                            missed.append((t, p.name, sn, vn, key))
    print(f'   {n} texts, {len(missed)} showing a body line')
    assert not missed, failed(missed)


def test_a_key_cut_or_without_its_end_line_shows_nothing_private():
    # The leak rows, with made-up journal text around the key: no END line and 2 KB of text after it, in every shape
    # (with CRLF and JSON layers for every other key); the first body line cut 8, 12, 15, 24, 40 and 56 characters in,
    # then text, in every shape: at most 3 private characters (a cut of 4 shows up to 4, public header or ciphertext:
    # not an issue); every line cut narrower by another tool; `tail -n 10` and `tail -c 300`
    shapes, rnd, missed, worst, n = keygen.shapes(), random.Random(19), [], 0, 0
    with rules_only():
        for t in FULL_TYPES:
            for i, p in enumerate(KEYS[t]):
                key = p.read_text()
                lines, ne = keygen.body_lines(key), keygen.no_end(key)
                for sn, sf in shapes.items():
                    for vn, vf in keygen.VARIANTS.items():
                        if vn != 'as-is' and (sn.startswith('journal-') or i % 2):
                            continue
                        n += 1
                        if shown_lines(redacted(vf(sf(ne) + keygen.journal_text(rnd, 2048))), lines):
                            missed.append(('no END, then 2 KB', t, p.name, sn, vn, key))
                    for k in (8, 12, 15, 24, 40, 56):
                        cut = keygen.cuts(key, k)['first-line']
                        line, pub = keygen.split_lines(cut)[-1], PUB.get(t, 70)
                        if k - pub >= 4:  # 4 or more private characters in the piece
                            n += 1
                            text = sf(cut + '\n' + keygen.journal_text(rnd, 300))
                            at = text.index(line)
                            most = shown_run(hidden(text), at + pub, at + k)
                            worst = max(worst, most)
                            if most > 3:
                                missed.append(('cut %d, then text' % k, t, p.name, sn, most, key))
                for nn, nf in keygen.NARROW.items():
                    n += 1
                    if shown_lines(redacted(nf(key)), lines):
                        missed.append(('narrower', t, p.name, nn, key))
                kl = keygen.split_lines(key, True)
                for what, text in (('tail -n 10', ''.join(kl[-10:])), ('tail -c 300', key[-300:])):
                    n += 1
                    if shown_lines(redacted(text), lines):
                        missed.append((what, t, p.name, key))
    print(f'   {n} texts, {len(missed)} showing private characters; a first-line cut showed at most {worst}')
    assert not missed, failed(missed)


def test_strict_alone_and_small_encrypted_keys_are_taken():
    # With no head, a DER or OpenSSH key's body lines (STRICT: its first line and one more), and a one-line DER or
    # OpenSSH key alone (ALONE), each among text; and the small encrypted PKCS#8 keys both ways. Nothing shows.
    missed, n = [], 0
    with rules_only():
        keys = [(t, p.read_text()) for t in STRICT_TYPES for p in KEYS[t]] + list(SMALL.items())
        for t, key in keys:
            lines = keygen.body_lines(key)
            for what, text in (('headless', '$ sed 1d key\n' + '\n'.join(body(key)) + '\n$ done\n'),
                               ('crlf', '$ sed 1d key\r\n' + '\r\n'.join(body(key)) + '\r\n$ done\r\n'),
                               ('json', json.dumps({'output': '\n'.join(body(key)) + '\n'}))):
                n += 1
                if shown_lines(redacted(text), lines):
                    missed.append((what, t, key))
            one = keygen.one_line(key)  # every type: an OpenSSH body on one line too
            for text in ('KEY=' + one + '\n', 'x ' + one + ' y', one):
                n += 1
                if shown_lines(redacted(text), [one]):
                    missed.append(('one line alone', t, text[:2], key))
    print(f'   {n} texts, {len(missed)} showing a line')
    assert not missed, failed(missed)
    assert len(SMALL) == 9, sorted(SMALL)


def test_public_material_is_never_hidden():
    # Public material (SPKI of RSA, EC, Ed25519, Ed448, X25519, X448; a PKCS#1 public key; certificates, a CSR, CRLs,
    # PKCS#7; an ssh public line and its RFC 4716 form) as a first line with no head, as one line and alone, and as it
    # is: no private-key hit. And 20,000 random 80-character base64 runs alone: none taken.
    hit = []
    with rules_only():
        for name, text in MATERIAL.items():
            lines = [text.split()[1]] if name == 'ssh-public' else body(text)
            one = ''.join(lines)
            for what, t in (('as is', text), ('first line', 'x\n' + '\n'.join(lines) + '\ny\n'), ('one line', 'x ' + one + ' y'),
                            ('alone', one)):
                if any(rule == 'private-key' for _, _, rule in named(t)):
                    hit.append((name, what))
        g = random.Random(34)
        runs = [''.join(g.choice(B64) for _ in range(80)) for _ in range(20_000)]
        taken = sum(any(rule == 'private-key' for _, _, rule in named(x)) for x in runs)
    print(f'   public material hit {len(hit)} of {4 * len(MATERIAL)}; random runs taken {taken} of {len(runs)}')
    assert not hit and not taken, hit


def test_a_headless_glued_cut_shows_no_private_character():
    # Nothing stored, a one-line DER key cut from its type's public prefix + 8 to 77 characters, between a command and
    # the next output: no private character shows, but for RSA, whose 95%-shared prefix is short only because its length
    # bytes vary (13 characters at most: DER header and the public modulus)
    worst, missed = {}, []
    with rules_only():
        for t in DER_TYPES:
            for p in KEYS[t]:
                key = p.read_text()
                src = keygen.one_line(key)
                most = 0
                for n in range(DER_PREFIX[t] + 8, 78):
                    for after in ('\n---', '---\nok\n'):
                        out = redacted('$ cmd\n' + keygen.cuts(key, n)['headless'] + after)
                        most = max(most, shown_chars(out, src[DER_PREFIX[t]:n]))
                worst[t] = max(worst.get(t, 0), most)
                if most > (13 if 'rsa' in t and 'enc' not in t else 0):
                    missed.append((t, p.name, most, key))
    print('   most private characters shown: ' + ', '.join(f'{t} {v}' for t, v in worst.items() if v))
    assert not missed, failed(missed)


def guard_texts(key, rnd, code=True):
    """A `tail -c 300` of a key, and its one-line form: a key's tail (its last body lines, the first cut 50
    characters from its end, so the mirror's run reaches it) after a cut line of journal text, with a colour code in a
    later line, or on the key's own line in the one-line form (none with code=False). [(text, where the key starts,
    where its END line ends)]."""
    lines = keygen.split_lines(key, True)
    k = max([i for i, x in enumerate(lines) if x.strip() and not x.startswith('-----')][1], len(lines) - 5)
    tail = lines[k][-51:] + ''.join(lines[k + 1:])  # 50 characters of a body line and its newline, then the rest
    end = tail.index('-----END') + len(keygen.split_lines(tail)[-1])
    before = keygen.journal_text(rnd, 6000)
    before = before[:before.rindex(' ', 0, len(before) - 20) + 1]  # cut inside its last line, after a space
    after = keygen.journal_text(rnd, 9000)
    lead = '\x1b[1mlog\x1b[m ' if code else 'log '
    if code:
        after = after.replace(' done ', ' \x1b[33mdone\x1b[m ', 1)
    one = json.dumps(tail)[1:-1]
    at = len(before) + len(lead)
    return [(before + tail + after, len(before), len(before) + end),
            (before + lead + one + '\n' + after, at, at + one.index('-----END') + len(keygen.split_lines(tail)[-1]))]


def test_the_window_guard_reads_no_window_start_as_the_text_start():
    # The colour round rescans the lines around a hit. Its window had the armour pair after it but not before, and the
    # mirror read the window's start as the text's (a first line cut by `tail -c`): with a colour code anywhere in the
    # text, a key's tail after a cut line of journal text was hidden from that line's start. Now from the key's first
    # byte, as with no colour code.
    mod.KNOWN = {}
    mod.RULES = mod.compile_rules(mod.KNOWN)
    try:
        for t in ('p8_rsa2048', 'ssh_ed25519', 'trad_ec256'):
            for code in (True, False):  # with no colour code, the same span
                key = KEYS[t][0].read_text()
                for text, a, b in guard_texts(key, random.Random(99), code):
                    spans = [(x, y) for x, y in hidden(text) if y > a - 200 and x < b + 200]
                    assert spans == [(a, b)], failed([(t, code, spans, (a, b), key)])
    finally:
        mod.KNOWN, mod.RULES = {}, []


# ---- Cuts and joined lines of a key ---------------------------------------------------------------------------
SSH_TYPES = [t for t in FULL_TYPES if t.startswith('ssh_')]
PER_LINE = ('journal', 'quote', 'kubectl', 'cat-A')  # shapes with something on every line, cut by `tail -c`
# The shapes whose `tail -n 10` is read per line: every shape but the lists and journalctl's four forms
LISTS_AND_FORMS = ('repr-list', 'json-list', 'json-list-pretty', 'journal-json', 'journal-json-pretty', 'journal-verbose',
                   'journal-export')
HEAD, TAIL = '-----BEGIN ' + 'PRIVATE KEY-----', '-----END ' + 'PRIVATE KEY-----'  # built from pieces


def shown_piece(text, piece, spans=None):
    """The longest run of piece's characters that no span covers where piece stands in text; where it stands more than
    once, the place with the least showing counts. By position: a chance match elsewhere is no leak."""
    spans = hidden(text) if spans is None else spans
    best, at = None, text.find(piece)
    while at >= 0:
        most = shown_run(spans, at, at + len(piece))
        best = most if best is None else min(best, most)
        at = text.find(piece, at + 1)
    return len(piece) if best is None else best


def shown_whole(text, lines, spans=None):
    """The lines of which a 12-character window shows where the line stands in text (by
    position)."""
    spans = hidden(text) if spans is None else spans
    return [x for x in lines if shown_piece(text, x, spans) >= 12]


def kept(text, part):
    """Whether part (ordinary text) is left whole where it first stands in text."""
    at = text.index(part)
    return not any(x < at + len(part) and y > at for x, y in hidden(text))


def is_b64(s):
    return bool(s) and all(c in B64 or c == '=' for c in s)


def tail_cut(text, n, lines):
    """`tail -c n` of text: the cut, the piece of a body line its top line holds (or None), and the body lines in it
    whole."""
    cut = text[-n:]
    top, _, rest = cut.partition('\n')
    piece = top if is_b64(top) and any(x.endswith(top) and x != top for x in lines) else None
    return cut, piece, [x for x in lines if x in rest.split('\n')]


def short_key(i):
    """A made-up key of a short format: a head, 32 random bytes as one
    44-character line, the END line. The label is made up: no real format's banner was checked."""
    label = 'EXAMPLE X25519 ' + 'PRIVATE KEY'
    line = base64.b64encode(random.Random(300 + i).randbytes(32)).decode()
    return '-----BEGIN ' + label + '-----\n' + line + '\n-----END ' + label + '-----\n'


def test_a_short_closed_block_is_hidden():
    # A short format (CLOSED): a head, one 44-character line and its END line, in every shape and variant, alone and
    # with text before and after it: the line shows in none. Stored on one line it is a key with its armour (pem_value),
    # so the armour is no piece. What stays: a head and an END line named in one sentence, and a head line, a note line
    # and an END line. (A head and a piece that starts like no first line stays too:
    # test_a_window_that_ends_before_the_text_is_not_a_cut_end_line_either.)
    shapes, rnd, missed, n = keygen.shapes(), random.Random(3), [], 0
    with rules_only():
        for i in range(3):
            key = short_key(i)
            lines = keygen.body_lines(key)
            for sn, sf in shapes.items():
                shaped = sf(key)
                for vn, vf in keygen.VARIANTS.items():
                    around = keygen.journal_text(rnd, 600) + shaped + keygen.journal_text(rnd, 600)
                    for what, text in (('alone', vf(shaped)), ('with text around', vf(around))):
                        n += 1
                        if shown_lines(redacted(text), lines):
                            missed.append((i, sn, vn, what, key))
            for one in (key.replace('\n', ''), key.replace('\n', ' ').strip(), key.replace('\n', '\\n')):
                if not mod.pem_value(one):
                    missed.append(('not a PEM value', i, one))
        for text, part in (('A key file starts with ' + HEAD + ' and ends with ' + TAIL + '.\n', ' and ends with '),
                           (HEAD + '\n(the key body goes here: base64, 64 columns)\n' + TAIL + '\n',
                            '(the key body goes here: base64, 64 columns)')):
            assert kept(text, part), part
    print(f'   {n} texts, {len(missed)} showing the line')
    assert not missed, failed(missed)


def test_an_openssh_body_on_one_line_is_hidden():
    # A joined body (ALONE): every OpenSSH type, encrypted too, its body joined on one line with no BEGIN or END line
    # (`sed '1d;$d' key | tr -d '\n'`), whole and cut to 71, 100, 131, 140 and 200; alone, after a command line, with 2
    # KB after it and in one JSON layer: nothing past its public start shows. A wrapped key's first line alone (70
    # characters, public) stays; with its second line it is hidden.
    rnd, missed, n = random.Random(71), [], 0
    with rules_only():
        for t in SSH_TYPES:
            for p in KEYS[t]:
                key = p.read_text()
                one = keygen.one_line(key)
                for k in (71, 100, 131, 140, 200, len(one)):
                    cut = one[:k]
                    for what, text in (('alone', cut + '\n'),
                                       ('after a command line', "$ sed '1d;$d' key | tr -d '\\n'\n" + cut + '\n---\n'),
                                       ('then 2 KB', '$ x\n' + cut + '\n' + keygen.journal_text(rnd, 2048)),
                                       ('one JSON layer', json.dumps({'output': cut + '\n'}))):
                        n += 1
                        most = shown_piece(text, cut[PUB.get(t, 70):])
                        if most > 3:
                            missed.append((t, k, what, most, key))
                n += 2
                if not kept('$ sed -n 2p key\n' + one[:70] + '\nnext line\n', one[:70]):
                    missed.append((t, 'a first line alone is hidden', key))
                if shown_piece('$ x\n' + one[:70] + '\n' + one[70:140] + '\nnext line\n', one[70:140]) > 3:
                    missed.append((t, 'a first and a second line show', key))
    print(f'   {n} texts, {len(missed)} showing private characters')
    assert not missed, failed(missed)


def test_a_tail_c_cut_after_other_text_shows_no_private_line():
    # A byte tail (the mirror: the cut top line is the line directly above its top run, TOP_R): `tail -c N` of a key, N
    # from 150 to 600 and one per key, after nothing, `---`, a command line or 2 KB of log lines; after a command line
    # with CRLF and in one and two JSON layers; in a repr; and of the journal, quote, kubectl and cat -A shapes: no
    # whole line shows, and the cut top line at most 3 characters. `tail -c` of 60, 80, 100 and 130 after a command
    # line: a cut line, the short last line, the END line.
    rnd, missed, n = random.Random(1), [], 0
    with rules_only():
        for t in FULL_TYPES:
            for i, p in enumerate(KEYS[t]):
                key = p.read_text()
                lines = keygen.body_lines(key)
                cases = []
                for c in (150, 220, 300, 430, 600, 100 + (i * 37 + len(key)) % 500):
                    cut, piece, whole = tail_cut(key, c, lines)
                    if piece is not None:
                        cmd = '$ tail -c %d key\n' % c
                        cases += [(c, what, text, piece, whole) for what, text in (
                            ('alone', cut), ('after ---', '---\n' + cut), ('after a command line', cmd + cut),
                            ('after 2 KB of log lines', keygen.journal_text(rnd, 2048) + cut),
                            ('CRLF', keygen.VARIANTS['crlf'](cmd + cut)), ('one JSON layer', keygen.VARIANTS['json'](cmd + cut)),
                            ('two JSON layers', keygen.VARIANTS['json2'](cmd + cut)), ('repr', repr('$ x\n' + cut)))]
                    for sn in PER_LINE:
                        cut = keygen.SHAPES[sn](key)[-(c + 300):]
                        top, _, rest = cut.partition('\n')
                        top = top[:-1] if sn == 'cat-A' else top
                        if is_b64(top) and any(x.endswith(top) and x != top for x in lines):
                            cases.append((c, sn, '$ cmd\n' + cut, top, [x for x in lines if x in rest]))
                last = [x for x in keygen.split_lines(key) if x and not x.startswith('-----')][-1]
                for c in (60, 80, 100, 130):
                    cut, piece, whole = tail_cut(key, c, lines)
                    piece = piece or (last if len(last) >= 4 and last in keygen.split_lines(cut) else None)
                    cases.append((c, 'a short tail', '$ tail -c %d key\n' % c + cut, piece, whole))
                for c, what, text, piece, whole in cases:
                    n += 1
                    spans = hidden(text)
                    most = shown_piece(text, piece, spans) if piece else 0
                    if most > 3 or shown_whole(text, whole, spans):
                        missed.append((t, c, what, most, key))
    print(f'   {n} texts, {len(missed)} showing private characters')
    assert not missed, failed(missed)


def test_the_tail_of_a_key_wrapped_at_40_or_56_columns_and_its_last_lines_are_hidden():
    # A tail of plain lines (PLAIN_R, a plain line read backwards): `tail -n 10` of a key wrapped again at 40 and 56
    # columns, alone, after a command line or 2 KB of log lines, as is, CRLF and in one and two JSON layers: no line
    # shows. An OpenPGP block's tail holds its checksum line above the END line. And `tail -n 2` and `tail -n 3` (the
    # short last line, LAST_R) alone, after a command line and in one JSON layer.
    rnd, missed, n = random.Random(6), [], 0
    with rules_only():
        for t in FULL_TYPES:
            for p in KEYS[t]:
                key = p.read_text()
                for w in (40, 56):
                    folded = keygen.split_lines(keygen.NARROW['plain-fold%d' % w](key), True)
                    if len(folded) < 12:
                        continue
                    tl = ''.join(folded[-10:])
                    lines = [x for x in keygen.split_lines(tl) if not x.startswith('-----') and len(x) > 12]
                    for what, front in (('alone', ''), ('after a command line', '$ fold -w %d key | tail\n' % w),
                                        ('after 2 KB of log lines', keygen.journal_text(rnd, 2048))):
                        for vn, vf in keygen.VARIANTS.items():
                            n += 1
                            if shown_whole(vf(front + tl), lines):
                                missed.append((t, w, what, vn, key))
                kl = keygen.split_lines(key, True)
                for k in (2, 3):
                    tl = ''.join(kl[-k:])
                    lines = [x for x in keygen.split_lines(tl) if not x.startswith('-----') and ':' not in x and len(x) > 12]
                    for what, text in (('alone', tl), ('after a command line', '$ tail -n %d key\n' % k + tl),
                                       ('one JSON layer', json.dumps({'output': '$ tail -n %d key\n' % k + tl}))):
                        n += 1
                        if lines and shown_whole(text, lines):
                            missed.append((t, 'tail -n %d' % k, what, key))
    print(f'   {n} texts, {len(missed)} showing a line')
    assert not missed, failed(missed)


def test_the_mirror_leaves_the_text_before_a_tail_and_reads_every_shape():
    # Before a key with no BEGIN line, a prose line, 970 characters of log lines and a 64-digit hash on the line above
    # stay. An END line ends a key whatever follows it on its line (a test for "an END line named in a sentence", was
    # measured and left out for this): blanks, a tag or a prompt glued to it, a blank and a word, a tab and text
    # (`paste`), `diff -y`'s columns. `tail -n 10` in every per-line shape and variant, and in journalctl's four forms,
    # with its entries as large as the largest real one, as is and in two JSON layers: no line shows.
    shapes, rnd, missed, n = keygen.shapes(), random.Random(5), [], 0
    with rules_only():
        for t in FULL_TYPES:
            for i, p in enumerate(KEYS[t]):
                key = p.read_text()
                kl = keygen.split_lines(key, True)
                if len(kl) < 12:
                    continue
                tail = ''.join(kl[-10:])
                lines = [x for x in keygen.body_lines(key) if x in keygen.split_lines(tail)]
                hexline = ''.join(rnd.choice('0123456789abcdef') for _ in range(64))
                log = keygen.journal_text(rnd, 970)
                for front, part in (('Here are the last lines of the file:\n', 'Here are the last lines of the file:'),
                                    (log, log[:-1]), ('$ sha256sum key; tail key\n' + hexline + '\n', hexline)):
                    n += 1
                    if not kept(front + tail, part):
                        missed.append((t, 'hidden before a tail', part[:24], key))
                ended = tail.rstrip('\r\n')
                for what, text in (('blanks', ended + '   \n'), ('a tag glued to it', ended + '</pre>\n'),
                                   ('a prompt glued to it', ended + 'root@host:~# '), ('a blank and a word', ended + ' done\n'),
                                   ('a tab and text', ended + '\tnotes for the next step\n')):
                    n += 1
                    if shown_whole('$ cmd\n' + text, lines):
                        missed.append((t, 'the END line, then ' + what, key))
                diff = keygen.split_lines(subprocess.run(['diff', '-y', '-', '/dev/null'], input=key, capture_output=True,
                                                         text=True).stdout, True)
                text = '$ diff -y key /dev/null | tail\n' + ''.join(diff[-10:])
                n += 1
                if shown_lines(redacted(text), [x for x in keygen.body_lines(key) if shown_lines(text, [x])]):
                    missed.append((t, 'diff -y, the key on the left', key))
                for sn, sf in shapes.items():
                    if sn in LISTS_AND_FORMS or (sn in keygen.SHAPE_TOOLS and i):  # the tools' shapes on one key
                        continue
                    tl = ''.join(keygen.split_lines(sf(key), True)[-10:])
                    shown = [x for x in keygen.body_lines(key) if shown_lines(tl, [x])]
                    for vn, vf in keygen.VARIANTS.items():
                        n += 1
                        if shown_lines(redacted(vf('$ cmd | tail\n' + tl)), shown):
                            missed.append((t, 'tail -n 10', sn, vn, key))
                for sn in LISTS_AND_FORMS[:3]:
                    last = keygen.split_lines(key)[-10:]
                    tl = repr(last) if sn == 'repr-list' else json.dumps(last, indent=2 if sn.endswith('pretty') else None)
                    n += 1
                    if shown_lines(redacted(tl), [x for x in lines if x in last]):
                        missed.append((t, 'tail -n 10', sn, key))
                if i == 0:  # journalctl's forms on one key of each type: each text is 16 to 60 KB
                    for sn, sf in keygen.JOURNAL_LARGEST.items():
                        for vn in ('as-is', 'json2'):
                            n += 1
                            if shown_lines(redacted(keygen.VARIANTS[vn](sf(tail))), lines):
                                missed.append((t, 'tail -n 10', sn, vn, key))
    print(f'   {n} texts, {len(missed)} showing a line or hiding text')
    assert not missed, failed(missed)


def test_a_head_c_cut_inside_a_later_line_shows_no_piece():
    # A byte head (NEXT): `head -c N` of a key cut 4, 8, 20, 40 or 47 characters into a body line after the first (its
    # second, its middle and its last but one), then `---` or ` ok` glued on or a line break, then 1.5 KB of output,
    # plain and in one JSON layer: the piece shows at most 3 characters. After a key with no END line the next line
    # keeps all but its first word, and a 64-digit hash on that line stays.
    rnd, missed, n = random.Random(2), [], 0
    with rules_only():
        for t in FULL_TYPES:
            for p in KEYS[t]:
                key = p.read_text()
                kl = keygen.split_lines(key, True)
                at = [j for j, x in enumerate(kl) if x.strip() and not x.startswith('-----') and ':' not in x]
                for j in sorted({at[1], at[len(at) // 2], at[-2]}) if len(at) >= 3 else ():
                    for k in (4, 8, 20, 40, 47):
                        if len(kl[j].rstrip('\r\n')) <= k:
                            continue
                        piece = kl[j][:k]
                        head = ''.join(kl[:j]) + piece
                        more = keygen.journal_text(rnd, 1500)
                        for what, text in (('`---`', head + '---\n' + more), ('` ok`', head + ' ok\n' + more),
                                           ('a line break', head + '\n' + more),
                                           ('`---`, one JSON layer', json.dumps({'output': head + '---\n' + more}))):
                            n += 1
                            most = shown_piece(text, piece)
                            if most > 3:
                                missed.append((t, j, k, what, most, key))
                ne, more = keygen.no_end(key), keygen.journal_text(rnd, 1500)
                hexline = ''.join(rnd.choice('0123456789abcdef') for _ in range(64))
                n += 2
                if not (kept(ne + 'total 24 files\n' + more, ' 24 files\n' + more[:40])):
                    missed.append((t, 'the line after a key with no END line', key))
                if not kept(ne + hexline + '  key.pem\n' + more, hexline):
                    missed.append((t, 'a hash on the line after a key with no END line', key))
    print(f'   {n} texts, {len(missed)} showing a piece or hiding text')
    assert not missed, failed(missed)


def entry(message, pad):
    """One journal entry as `journalctl -o json` prints it, `pad` characters longer than its message:
    made-up fields, one sized to fill."""
    base = json.dumps({'__CURSOR': 's=0', 'MESSAGE': message, '_COMM': ''}, separators=(',', ':')) + '\n'
    fill = pad - (len(base) - len(message))
    return json.dumps({'__CURSOR': 's=0', 'MESSAGE': message, '_COMM': 'x' * fill}, separators=(',', ':')) + '\n'


def test_a_key_in_journal_entries_is_hidden_within_the_journal_reach():
    # Every type in journalctl's four forms with every entry as large as the largest real one, as is, with CRLF and in
    # one and two JSON layers: no body line shows (at 4,096, up to 23 of 200 DEK-encrypted keys showed in two layers).
    # And the number, pinned with entries `pad` characters longer than their message: a DEK-encrypted key with no END
    # line, whose head is two entries from its first body line, is hidden in entries of 4,800 and 6,000 characters and
    # shows in entries of 6,200 (gaps of about 9,600, 12,000 and 12,400); its body lines and END line with no head, one
    # entry between two lines (the mirror's journal step), are hidden in entries of 12,000 and show in entries of
    # 12,400.
    missed, n = [], 0
    with rules_only():
        for t in FULL_TYPES:
            key = KEYS[t][0].read_text()
            lines = keygen.body_lines(key)
            for sn, sf in keygen.JOURNAL_LARGEST.items():
                for vn, vf in keygen.VARIANTS.items():
                    n += 1
                    if shown_lines(redacted(vf(sf(key))), lines):
                        missed.append((t, sn, vn, key))
        for p in KEYS['trad_rsa2048_enc']:
            key = p.read_text()
            lines = keygen.body_lines(key)
            head = keygen.split_lines(keygen.no_end(key))
            tail = [x for x in lines if len(x) >= 48] + [keygen.split_lines(key)[-1]]
            for pad, parts, want in ((4800, head, True), (6000, head, True), (6200, head, False),
                                     (12000, tail, True), (12400, tail, False)):
                n += 1
                text = ''.join(entry(x, pad) for x in parts)
                if (not shown_whole(text, lines)) != want:
                    missed.append(('entries of %d characters' % pad, 'hidden' if want else 'out of reach', key))
    print(f'   {n} texts, {len(missed)} not as the reach says')
    assert not missed, failed(missed)


def test_a_dek_info_key_s_first_cut_is_found_past_a_line_prefix():
    # An encrypted traditional key's headers, then a cut of 8 characters of its first body line, then journal text. The
    # start after DEK-Info took the first 8-character run after the header, which could be the next line's prefix
    # (journal-max's host name, `NetworkManager[812]:`), and a single-case cut then showed, in 9 of 300 trials of each.
    # Random 8-character pieces stand in for keys: the cut keeps nothing else of the key.
    key = KEYS['trad_rsa2048_enc'][0].read_text()
    kl = keygen.split_lines(key, True)
    i = 0
    while kl[i].startswith('-----') or ':' in kl[i] or not kl[i].strip():
        i += 1
    head, dek = kl[:i], [j for j, x in enumerate(kl[:i]) if x.startswith('DEK-Info')][0]
    b64c = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    g, jr, missed, n = random.Random(1), random.Random(2), [], 0
    shapes = dict(keygen.shapes(), **{'NetworkManager prefix': keygen.per_line(
        lambda j: '2026-11-08T10:00:%02d+0000 host-01 NetworkManager[812]: ' % (j % 60))})
    with rules_only():
        for trial in range(300):
            piece = ''.join(g.choice(b64c) for _ in range(8))
            h = list(head)
            h[dek] = h[dek].split(',')[0] + ',' + ''.join(g.choice('0123456789ABCDEF') for _ in range(32)) + '\n'
            for sn in ('journal-max', 'NetworkManager prefix'):
                n += 1
                text = shapes[sn](''.join(h) + piece + '\n' + keygen.journal_text(jr, 2048))
                at = text.index(piece)
                if shown_run(hidden(text), at, at + 8) > 3:
                    missed.append((sn, trial))
    print(f'   {n} texts, {len(missed)} showing more than 3 characters of the cut')
    assert not missed, missed[:5]


tests = (test_public_removed_keeps_every_secret_beside_public_material, test_every_key_type_under_any_public_label_stays_stored,
         test_public_removed_drops_public_material, test_public_removed_keeps_line_numbers,
         test_a_key_file_splits_into_values_by_its_lines, test_an_rsa_3072_private_line_hides_nothing_of_other_public_keys,
         test_ssh_header_parts_count_from_eight_characters, test_a_long_key_file_line_is_stored,
         test_public_tail_reads_a_long_run_of_breaks_back_once,
         test_other_keys_public_material_loses_only_the_ssh2_comment,
         test_a_whole_key_is_hidden_in_every_shape, test_a_key_cut_or_without_its_end_line_shows_nothing_private,
         test_strict_alone_and_small_encrypted_keys_are_taken, test_public_material_is_never_hidden,
         test_a_headless_glued_cut_shows_no_private_character,
         test_the_window_guard_reads_no_window_start_as_the_text_start, test_a_short_closed_block_is_hidden,
         test_an_openssh_body_on_one_line_is_hidden, test_a_tail_c_cut_after_other_text_shows_no_private_line,
         test_the_tail_of_a_key_wrapped_at_40_or_56_columns_and_its_last_lines_are_hidden,
         test_the_mirror_leaves_the_text_before_a_tail_and_reads_every_shape,
         test_a_head_c_cut_inside_a_later_line_shows_no_piece,
         test_a_key_in_journal_entries_is_hidden_within_the_journal_reach,
         test_a_dek_info_key_s_first_cut_is_found_past_a_line_prefix)
rule_tests = (test_every_password_hash_form_is_hidden_whole, test_a_stored_hash_s_pieces_start_at_its_salt,
              test_a_stored_x_bearer_token_s_pieces_start_past_its_run_of_as, test_the_x_bearer_token_is_hidden,
              test_a_bearer_token_with_percent_escapes_is_hidden,
              test_crypt5_s_longest_and_empty_salts_are_hidden_whole,
              test_one_line_base64url_of_binary_data_is_no_x_token,
              test_the_x_bearer_token_after_bearer_a_quote_or_equals_is_hidden,
              test_an_x_token_and_a_django_hash_after_a_json_escape_are_hidden_whole,
              test_an_x_or_bearer_token_after_a_url_encoded_delimiter_is_hidden,
              test_a_bearer_value_after_a_form_encoded_plus_is_hidden, test_a_long_run_after_bearer_costs_no_memory,
              test_an_encoded_space_ends_a_bearer_value,
              test_a_capability_urls_parts_are_stored, test_a_sign_stands_in_every_text_that_holds_public_material,
              test_a_tail_piece_that_starts_with_an_ssh_header_counts_past_it)  # no key tool: run without one too
for test in (tests if READY else ()) + rule_tests:
    t0 = time.perf_counter()
    test()
    print(f'{test.__name__} ok ({time.perf_counter() - t0:.1f} s)')
print('ALL OK')

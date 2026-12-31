#!/usr/bin/python3 -I
"""Redact access tokens and passwords from Claude Code's, opencode's and pi's local session data.

Overwrites each secret in a stored file where it is, with a mask of the same byte length, under a write lease;
a file is never renamed or truncated (its inode, mode and owner kept; its atime and mtime put back in the agents' own
folders, not elsewhere; ctime moves).
--dry-run shows what would change, with masked samples. Only what changed since the last run is read (with what that run
could not finish, and every JSONL file the state holds no point for), unless this program changed or no state of an
earlier run reads (a full pass, every file with every rule) or a secret was stored (a key search: the others are
searched for it alone, opencode's database scanned whole). No secret value is ever printed.
`claude-scrub hook` is the Claude Code hook mode: it redacts each tool result before Claude sees it, with markers (see
README.md). `claude-scrub check PATH...` is the check mode: it reads the files and folders given, writes nothing, and
exits 1 when a file holds a secret, naming the file, the lines and the rules that hit, never the value (for a push's
leak check).

Secrets are found two ways: the account's real secret values, read from the files that store them (SOURCES below, and
the machine's own list), and patterns for token formats and password assignments. JSON lines are parsed, so image data
and thinking signatures are never touched."""
import array, binascii, bisect, collections, errno, fcntl, fnmatch, functools, gc, glob, itertools, json, os, pwd, re, signal, sqlite3, stat, sys, time, tomllib
# Where they are used, as a hook call, a new process each time, pays for every import: argparse, hashlib,
# multiprocessing and shlex

# re's parser takes 2 frames per level of a prefix chain (500 known values, each a prefix of the next, need 1,010: the
# default 1,000 fails) and redact_obj 1 per level of nested JSON (500 levels need 506). 10000 is about 10x the suite's
# deepest case and is sized by that, not by a measure of real data: nothing real nests near it. Not 20000: Python 3.11's json
# then ran out of the C stack on 19,000 levels, and the process died. A deeper input raises
# RecursionError, and the hook then passes the result through (json's C parser stops near 10,000 levels on 3.13 in any
# case; no real tool result nests near that, so there is no text fallback: Claude Code keeps the original output when a
# string comes back for an object (not documented, and not confirmed for an MCP tool's result), and opencode's and pi's
# plugins drop a string too).
sys.setrecursionlimit(10000)

UID = os.getuid()


def home():
    """The account's home folder, by the password file: a hook or a push started with another $HOME still reads the
    stored keys. $HOME only where the account has no entry there, and /root with neither: `~` left as written would be a
    folder of that name."""
    try:
        return pwd.getpwuid(UID).pw_dir
    except KeyError:
        return os.environ.get('HOME') or '/root'


HOME = home().rstrip('/')  # `/home/me/` too is told from a path in it


def at_home(path):
    return HOME + path[1:] if path.startswith('~/') else path


# Every place secrets are read from, by how each is read: files that a public program puts into its user's home or
# /etc, and the key folder. No pattern for a name that any folder can hold (a compose file, a `.env`): a cloned repository
# would then say what is masked, up to every `tool_use` in the stored sessions. A machine's own are lines of the `list`
# (LIST_LINE, below). One value, so a test or driver
# points every source at nothing in one line (`SOURCES = {}`) and can't miss one: a kind left out is read from nowhere.
SOURCES = {
    # Files holding one secret per line (a tab-separated line keeps its last field).
    # ~/keys is the key folder: every file in it, subfolders and dotfiles too, is bare, except those 'structured' names.
    # A pattern ending in /** is a folder read whole.
    'bare': [
        '~/keys/**', '~/.ansible/galaxy_token', '/run/housekeepd/cli.token',
    ],
    # Config files whose secret-named keys hold secrets: JSON parsed, TOML parsed and read as key=value lines, the rest
    # read as key=value lines (structured, in harvest).
    'structured': [
        '~/.git-credentials',
        '~/.claude/.credentials.json', '~/.pi/agent/auth.json',
        '~/.config/cursor/auth.json', '~/.local/share/opencode/auth.json',
        '~/.config/trmnl-token-meter/credentials.json', '~/.config/gh/hosts.yml', '~/.docker/config.json',
        '/etc/systemd/system/*.service', '~/.config/systemd/user/*.service',
        '~/.config/opencode/service.json', '~/.local/state/opencode/service.json',  # opencode's server password
        # opencode's own config: a provider's `apiKey` (`provider.<id>.options`, or opencode 2's
        # `providers.<id>.settings`) is the key itself or a reference (`{env:NAME}`, `{file:path}`), which keep() drops.
        # A person writes it, so a key stored there starts a key search. opencode 2.4.5 reads its global config from
        # both `opencode.json` and `opencode.jsonc` in this folder (its Config.load), each JSONC: read as JSON once its
        # comments and trailing commas go (jsonc, as opencode reads it), every pair of a duplicated key kept, and by its
        # lines too, both stored (structured: a key in a commented-out line is still stored). A file that is neither
        # JSON nor TOML is read by its lines alone, as a config file's (harvest_lines); a TOML one by its parse and its
        # lines. Not `config.json` there: opencode reads only its update setting from it (`update`, `autoupdate`). Not
        # read: a project's own opencode config.
        '~/.config/opencode/opencode.json', '~/.config/opencode/opencode.jsonc',
        # The MCP configs of pi and cursor: a header's value (`Authorization`), a server's `env` and an OAuth client's
        # secret (pi's `oauth.clientSecret`, by its docs, mcp.md; cursor's `auth.CLIENT_SECRET`, as of cursor-agent
        # 2026.12.04) may be literal keys. A server's `command` and `args` sit under no secret name: from them,
        # and from its `url`, harvest_obj takes a secret-named flag's value and a URL's key-shaped parts and user-info
        # password, and a JSON object inside a string is read as one (a server's headers in an `env` value); pi's
        # `!command` value is stored whole, as in its models.json (below). A person writes them, so a key stored there
        # starts a key search. Not read: a project's own (`.pi/mcp.json`, `.cursor/mcp.json`).
        '~/.pi/agent/mcp.json', '~/.cursor/mcp.json',
        # The MCP logins of pi and cursor: minted, so in ROTATING too (below, with why).
        '~/.pi/agent/mcp-auth.json',
        '~/.cursor/projects/mcp-auth.json', '~/.cursor/projects/*/mcp-auth.json',
        # Grok Build's logins, which cursor-agent was seen to use too (December 2026; not documented). As of version 2.0.25
        # (not documented either) they hold `key` and `refresh_token`; an MCP server's `token_response` (`access_token`,
        # `refresh_token`); `accessToken`
        '~/.grok/auth.json', '~/.grok/mcp_credentials.json', '~/.grok/auth-xai-subscription-token.json',
        # housekeepd, a program that watches servers: its model's key, by its name; 'housekeepd' below takes the rest
        '/etc/housekeepd/housekeepd.toml',
    ],
    # Config files whose secrets sit under keys that don't say so: a push topic's URL, and a table of tokens by source.
    'housekeepd': ['/etc/housekeepd/housekeepd.toml'],
    # Claude's own config: only MCP server settings and env hold secrets.
    'claude_configs': ['~/.claude.json*', '~/.claude/settings.json', '~/.claude/settings.local.json'],
    # opencode's database: its credential columns (CRED_COLUMNS below) hold its stored API keys and logins.
    'opencode_db': ['~/.local/share/opencode/opencode.db'],
    # pi's models: a provider's `apiKey`, and a secret-named header's value (`Authorization`, `X-Api-Key`) among the
    # `headers` of a provider, a model or a model override (`modelOverrides`), may be the key itself (pi's docs,
    # models.md and models-configuration.md). Only those are read, wherever they sit (a model's `apiKey` too): its
    # `compat` names request fields under secret-looking names (`maxTokensField`: `max_tokens` or
    # `max_completion_tokens`; `thinkingTokenBudgetField`), which a config's read stores, as keep()'s name test drops
    # only an environment variable's name, masking `max_tokens` wherever it shows. keep() drops a `$NAME` or `${NAME}`
    # reference, and a value under 8 characters, such as the `ollama` pi's docs give a local server; a `!command`, which
    # pi runs for the key, is stored whole and masked wherever it shows: a cost, not a leak. A person writes it, so a
    # key stored there starts a key search. Read as pi 1.8.0 reads it (pi_json): `//` comments, trailing commas and a
    # BOM are taken; a block comment is not, in pi either, so a file holding one is a source not read (the summary's
    # line and the pass record's `unread` name it), as pi reads none of it.
    'pi_models': ['~/.pi/agent/models.json'],
    # The machine's own sources, one a line (listed). A source like any other, so that a missing one is said as it is.
    'list': ['~/.config/claude-scrub/sources'],
}
SOURCES = {kind: [at_home(p) for p in paths] for kind, paths in SOURCES.items()}
# Stores whose every value a program writes: Claude Code's and cursor's logins, trmnl's and housekeepd's tokens,
# opencode's server password, and pi's and cursor's MCP logins. The program mints them again by itself, and a new token
# can only be in files written after it was minted, which the incremental pass reads anyway, so their values are
# redacted but start no key search (main: the text scanned before searched for a new value alone). A value a person
# stored in one of them, or a token met while its file could not be read, is found in text scanned before only at the
# next full pass, which only a changed program, --full or a state that does not read starts. That holds for cursor's
# login file, where cursor-agent also keeps keys it is given (as of 2026.12.04; not documented): an API key (`apiKey`, from
# --api-key, CURSOR_API_KEY or GROK_BUILD_API_KEY), the person's AWS keys for Bedrock (`bedrockCredentials`:
# `accessKey`, `secretKey`, `sessionToken`), and an auth token (--auth-token or CURSOR_AUTH_TOKEN), under both
# `accessToken` and `refreshToken`. Storing one starts no key search: accepted, and the way out is the key in a file of
# the key folder.
# PARTLY_ROTATING, below, holds the files that hold both kinds. An entry of ROTATING may be a pattern, as in SOURCES
# (rotates); PARTLY_ROTATING's are plain paths.
ROTATING = {'/run/housekeepd/cli.token', '~/.claude/.credentials.json', '~/.config/cursor/auth.json',
            '~/.config/trmnl-token-meter/credentials.json',
            # opencode's server password is minted by opencode, like the logins above
            '~/.config/opencode/service.json', '~/.local/state/opencode/service.json',
            # The MCP logins, by server: every secret in them is minted by the server or the tool. Their registration's
            # `token_endpoint_auth_method` and discovery's `token_endpoint_auth_methods_supported` hold OAuth's own words
            # under secret names (NO_SECRETS).
            # pi's (pi 1.8.0's code): `tokens` (`access_token`, `refresh_token`, `id_token`), a client registration's
            # answer (`clientInformation`: `client_secret`, `registration_access_token`), `discovery`, `oauthState`,
            # `codeVerifier`; a client configured in mcp.json (`oauth.clientId`, `oauth.clientSecret`) is never saved
            # there. The file does not exist until a sign-in.
            '~/.pi/agent/mcp-auth.json',
            # cursor's, one per project (as of cursor-agent 2026.12.04; not documented): `tokens`, `clientInfo` (a
            # registration's answer, or a metadata document's URL) and `scopeStepUp`; a client configured in mcp.json
            # (`auth.CLIENT_ID`, `auth.CLIENT_SECRET`) is never saved there. A project's folder is named after its
            # workspace's path, every run of characters other than letters and digits made one `-` and trimmed at both
            # ends (`/root` is `root`): never a dot first, so glob's `*` finds every one; the workspace `/` gets the
            # empty name, so its file sits in `projects` itself. Not read: the MCP logins of Cursor's other programs,
            # whose shape is not known.
            '~/.cursor/projects/mcp-auth.json', '~/.cursor/projects/*/mcp-auth.json',
            '~/.grok/auth.json', '~/.grok/mcp_credentials.json', '~/.grok/auth-xai-subscription-token.json'}
ROTATING = set(map(at_home, ROTATING))
# Login files that hold both kinds: a login's tokens, which pi or opencode mints again on each refresh, under
# MINTED_KEYS (below), and values a person stored, which stay: an API key (opencode's `{"type": "api", "key": ...}`,
# pi's `{"type": "api_key", "key": ...}`). A value met only under MINTED_KEYS rotates, as in opencode's database; any
# other is hand-kept (hand_kept), so storing or changing one starts a key search. In ROTATING, a key pasted into a
# session and stored in one of these files later would stay in that transcript's old lines until the next full pass,
# since a grown JSONL file is read from its point. The writers' code (pi 1.8.0, opencode 2.4.5) names a login's tokens
# `access` and `refresh` (beside `expires`, `accountId`, `enterpriseUrl`, `clientId`, `scope` and `scopes`: names
# is_secret_name does not count as secret, so harvest keeps none of their values), an API key `key` (with pi's `env` and
# opencode's `metadata`: more values a person set), and opencode's well-known login's `token` (`{"type": "wellknown",
# "key": <a variable's name>, "token": ...}`), a command's output at the person's login, which opencode's database keeps
# as an API key too.
PARTLY_ROTATING = {at_home('~/.pi/agent/auth.json'), at_home('~/.local/share/opencode/auth.json')}

# Records of what was done: sessions, logs and histories. Programs read some back (a session that is resumed, the records in
# jobs/ and sessions/, tasks, paste-cache; a restart reads a job's state.json), where a mask takes the key's place and
# the rest stays. Not what is there to be run or written back: file-history, the copies that Claude Code keeps for /rewind
# and writes back over the live files (main() passes over them in what --paths names, too); nor a background session's
# scratch folder (jobs/*/tmp: code, tests, a cloned repository); nor shell-snapshots and session-env, which each Bash
# command of a running session loads; nor the stores of plugins, which may keep a login there.
TARGETS = [at_home(p) for p in (
    '~/.claude/projects', '~/.claude/history.jsonl', '~/.claude/paste-cache',
    '~/.claude/jobs/*/*.json*', '~/.claude/tasks',
    '~/.claude/sessions/*.json', '~/.claude/security/log.txt*', '~/.claude/daemon.log',
    '~/.claude/feedback', '~/.claude/downloads', f'/tmp/claude-{UID}/*/*/tasks',
    '~/.claude/plugins/store/cc-plugin-you-should-know_*.json',  # the side agent's notes, which quote what it read
    '~/.claude/side-look',  # the side-look mod's logs: a note or an unreadable reply can quote the session
    '~/.pi/agent/sessions', '~/.pi/agent/missions',
    '~/.local/share/opencode/opencode.db', '~/.local/share/opencode/log', '~/.local/share/opencode/shell',
    '~/.local/share/opencode/tool-output', '~/.local/state/opencode/*history*',
    '/tmp/pi-bash-*.log', '/tmp/pi-subagents-*',
)]
# opencode keeps its sessions in SQLite: these columns hold conversation text. credential, account, control_account
# and session_share hold its live logins and are never written (their values are harvested, below).
DB_COLUMNS = [
    ('part', 'data'), ('message', 'data'), ('session_message', 'data'), ('session_inbox', 'payload'),
    ('session_part', 'data'), ('session_pending', 'data'), ('event', 'data'), ('job', 'output'), ('job', 'error'),
    ('todo', 'content'), ('session', 'title'),
    ('session', 'summary_diffs'), ('session_v2', 'title'), ('session_v2', 'summary_diffs'),
]  # Not the instruction_* tables: opencode rebuilds a session's instructions from them, so changing them changes
#    what the model is told and breaks its prompt cache.
CRED_COLUMNS = [('credential', 'value'), ('account', 'access_token'), ('account', 'refresh_token'),
                ('control_account', 'access_token'), ('control_account', 'refresh_token'), ('session_share', 'secret')]
# The keys a login's minted tokens sit under in those columns: the account tables' own columns, and an OAuth
# credential's fields as opencode's auth.json writes them (`{"type": "oauth", "refresh": ..., "access": ...}`), as do
# the PARTLY_ROTATING files. Redacted, but no key search (hand_kept). The set must grow when a writer of these stores
# mints a token under another name (pi-ai's OAuthCredentials allows any extra field): a minted token under a name
# outside it is hand-kept, and each refresh would then start a key search.
MINTED_KEYS = {'access_token', 'refresh_token', 'access', 'refresh'}
STATE = at_home('~/.local/state/claude-scrub/state.json')
# A run's last line, this and one JSON object, for another program: a watcher that reads the journal, say (README). No
# value read from a source, and no scanned text, is in it. A key may be added, never renamed or dropped.
PASS_RECORD = 'claude-scrub pass: '
# File ctimes come from the kernel's coarse clock, a tick (1 to 4 ms at HZ 1000 to 250) behind time.time_ns(): 2 s
# covers the tick hundreds of times over, and costs only a second read of the files written in the run's last 2 s.
SLACK_NS = 2 * 10**9
# Names of files that are passed over (is_binary). `.tsvz`: the TSVZ library's files, which are text and are passed over all the
# same.
BINARY_EXT = {'.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.gz', '.zip', '.pyc', '.so', '.db', '.sqlite',
              '.tsvz', '.mp4', '.wav', '.mp3', '.br', '.zst', '.xz', '.bz2'}
TMP_SUFFIX = '.scrub-tmp'  # the state file's temporary

# Bounded: with an unbounded run before ://, a long run of letters made every search quadratic.
SCHEME = r'[a-z][a-z0-9+.\-]{0,31}://'

# A line of the list: how the file is read, then its path or pattern to the line's end, as SOURCES' are. This form is an
# API: what it accepts once, it accepts for good. The path's first character tells where the path begins, so what stands
# between the two may be blanks, `:` or `=`. Matched on the line without the blanks at its ends.
LIST_LINE = re.compile(r'''(?:(secret)s?|config)[-_ \t]?files?[\s:=]+(["']?)(~?/.*)\2''', re.I)
LIST_FORM = 'not `secret-file PATH` or `config-file PATH`, PATH starting with / or ~/'
# `**` means something at the end of a path alone (`dir/**`, a folder read whole). Elsewhere glob reads it as one `*` and
# passes over every deeper file without a word, so such a line is not read. Not made recursive: Python's glob follows
# links to folders, and a loop of links would hang the hook.
LIST_STARS = '`**` goes at the end of a path only, as `dir/**`'
LIST_FIX = ': put it right or take the line out'  # behind why a line's path gave no file


def listed():
    """What SOURCES' `list` names: {kind: [(path or pattern, the line's place)]}, and [(what, why)] for the list and
    each line not read. A line is named by its number alone, as somebody may paste a key there. The list is always
    there, with a comment alone when there is nothing to name: were it optional, or an empty one right, one that was
    lost, saved under another name or emptied would look like none."""
    named, unread = {'bare': [], 'structured': []}, []
    for path in SOURCES.get('list', []):
        lines = []
        try:
            if stat.S_ISREG(os.stat(path).st_mode):  # opening a FIFO waits for a writer
                with open(path, encoding='utf-8', errors='surrogateescape') as f:
                    lines = f.read().removeprefix('\ufeff').split('\n')
                if not any(map(str.strip, lines)):  # no line at all: emptied, by a `>` slip or a hard reset, say
                    unread.append((path, 'empty: write a comment in it when there is nothing to name'))
            else:
                unread.append((path, 'not a regular file'))
        except FileNotFoundError:
            unread.append((path, 'no such file: make it, with a comment in it when there is nothing to name'))
        except OSError as e:
            unread.append((path, no_file(e)))
        for n, line in enumerate(map(str.strip, lines), 1):
            if line and not line.startswith('#'):
                m = LIST_LINE.fullmatch(line)
                if not m:
                    unread.append((f'{path} line {n}', LIST_FORM))
                elif '**' in m[3].removesuffix('/**'):
                    unread.append((f'{path} line {n}', LIST_STARS))
                else:
                    named['bare' if m[1] else 'structured'].append((at_home(m[3]), f'{path} line {n}'))
    return named, unread


# ---------------------------------------------------------------- known values ---------------------------------
# The words a secret's name holds, as a config line is searched for them: each of is_secret_name's parts (WEAK_PARTS,
# STRONG_ENDS) holds one, so a name that is a secret's in a JSON config is one on a config line too.
KV_WORDS = ('pass', 'pw', 'secret', 'token', 'key', 'auth', 'access', 'refresh', 'credential', 'salt', 'cookie', 'csrf',
            'bearer')
# A name starts a run of name characters: without the lookbehind every character of a long run was a start, each read
# to the run's end, so a key-file line holding one of the words took quadratic time (KV_LINE alone: 48 s on a made-up
# 30,000-character line ending in `key`; the harvest of a 100,000-character one, 455 s). The matches are the same, since
# a leftmost match already starts its run (the same spans and groups were found in code, prose, random text and random
# name=value pairs). One run dense with the words still costs time quadratic in its length, as the run's start tries
# each word in it: `key` 10,000 times took 2.9 s, 30,000 times 26.6 s.
KV_NAME = (r'''(?<![A-Za-z0-9_.\-])([A-Za-z0-9_.\-]*(?i:''' + '|'.join(KV_WORDS) + r''')[A-Za-z0-9_.\-]*)'''
           r'''['"]?\s*(?:=>|[:=])\s*''')
# A config line's value is read two ways, and both are stored. Cut (KV_LINE): an unquoted value up to
# its first whitespace, quote, `#`, `,` or `;`, a quoted one up to its next quote, escaped or not. And whole (KV_WHOLE):
# a double-quoted value with its escapes `\"` and `\\` read (unescaped), a single-quoted one with YAML's `''`, an
# unquoted one up to whitespace or a quote, a `#` ending it only after whitespace (an inline comment, as .env files,
# compose and YAML write one: `KEY=ab#cd` is `ab#cd`), twice: less a trailing run of `,` and `;`, and less one of `,`
# and `}` (a one-line flow map's entry, its last too: `{other: def, apiKey: abc}` gives `abc`; whole_values); an
# unquoted one holding `,`, `;` or a bracket gives each key-shaped part (key_shaped: 16 or more characters) alone too
# (a list of keys, `API_KEYS=K1,K2`, or a flow sequence, `api_keys: [K1,K2]`). Which reading is right depends on a
# format the line reader doesn't know: `;` ends a value in a connection string (`Password=abc;Database=x`) and a git
# config, and joins two assignments on one line (`a_key=abc;b_token=def`), which the whole reading takes as one value.
# Storing both hides more where one is wrong, and never less than the cut alone. A YAML list's item is read the same two
# ways: whole (YAML_ITEM), a `#` with no space before it text there and a quoted one with its `\"` and `\\` read, as a
# quoted value's; and cut (YAML_ITEM_CUT): an unquoted item up to a `#`, a quoted one up to its next quote.
KV_LINE = re.compile(KV_NAME + r'''(?:"([^"\n]*)"|'([^'\n]*)'|([^\s'",#;]+))''')
KV_WHOLE = re.compile(KV_NAME + r'''(?:"((?:\\.|[^"\\\n])*)"|'((?:''|[^'\n])*)'|(?!(?<=\s)#)([^\s'"]+))''')
YAML_KEY = re.compile(r'^\s*-?\s*([A-Za-z0-9_.\-]+)\s*:\s*$')
# A YAML list's item: its value as KV_WHOLE's, quoted (with its escapes) or not (`#` as there).
YAML_ITEM = re.compile(r'''^\s*-\s*(?:"((?:\\.|[^"\\\n])*)"|'((?:''|[^'\n])*)'|(?!(?<=\s)#)([^\s'"]+))''')
YAML_ITEM_CUT = re.compile(r'''^\s*-\s*(?:"([^"\n]*)"|'([^'\n]*)'|([^\s'"#]+))''')
# A list's item line, with a value or none (`-` alone, `- #note`): it keeps the list going. `---` (a document's
# start) is no item line.
YAML_DASH = re.compile(r'^\s*-(?:\s|$)')
URL_CRED_LOOSE = re.compile(SCHEME + r'[^\s/:@]*:([^\s/@]+)@')
NAME_LIKE = re.compile(r'[A-Za-z_][A-Za-z0-9_.\-]*')
ENV_NAME = re.compile(r'[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+')  # an environment variable's name: upper-case words joined by _
WEAK_PARTS = {'pass', 'pwd', 'pw', 'key', 'keys', 'auth', 'access', 'refresh', 'salt', 'cookie', 'cookies', 'csrf',
              'bearer', 'authorization', 'credential', 'credentials'}
STRONG_ENDS = ('password', 'passwd', 'passphrase', 'secret', 'secrets', 'token', 'tokens', 'apikey', 'authkey', 'salt')

# A unit's settings that name a credential, the place it comes from (`LoadCredential=token:/etc/app/token`) or a variable, or
# hold it encrypted, to stand in the unit for all to read (systemd.exec(5), systemd.unit(5)). Not SetCredential=, which
# holds the data itself.
UNIT_NAMES = {'LoadCredential', 'LoadCredentialEncrypted', 'ImportCredential', 'ConditionCredential', 'AssertCredential',
              'SetCredentialEncrypted', 'PassEnvironment'}


def is_secret_name(name):  # by whole name parts, so author and valkey are not secret names
    parts = re.findall(r'[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])', name)
    return name not in UNIT_NAMES and any(p.lower() in WEAK_PARTS or p.lower().endswith(STRONG_ENDS) for p in parts)


# Words that programs write under a secret's name: placeholders, the ways a client may show who it is (OAuth's
# `token_endpoint_auth_method`, the names registered with IANA), and Grok Build's `auth_mode`.
NO_SECRETS = {'changeme', 'password', 'required', 'disabled', 'client_secret_basic', 'client_secret_post', 'client_secret_jwt',
              'private_key_jwt', 'tls_client_auth', 'self_signed_tls_client_auth', 'web_login'}
# A path, by its first part (`/var`, `~/.ssh`, `./certs`), which has no digit: 10 in 11 of the random base64 keys that start
# with `/` (1 in 64 does) have one before their next `/`. Stored, a path's start would hide `/var/lib` everywhere. A path
# whose first part has a digit (`/volume1/docker/app/logs/access.log`) is told by a second `/` and no key's shape instead
# (keep), which drops about 1 more in 130 of those keys at 40 characters, 1 in 9 to 19 at 10 to 24.
PATH = re.compile(r'(?:~|\.{0,2})/[^\d/]*(?:/|\Z)')
PATH_START = re.compile(r'(?:~|\.{0,2})/')
# A path from one of systemd's folders, as a unit writes it (`%d/token`: a loaded credential's; `%h/.config/app/key`). 1 in
# 16,000 random printable passwords starts so.
UNIT_PATH = re.compile('%[a-zA-Z]/')


def keep(v, strict, whole=False, name_test=True):
    """The value to store, or None. whole: a whole line of a bare key file, a stored value whatever it looks like:
    a base64 line may start with '/', a number, a URL, a name (hunter-password) or a plain word (Sunshine) is a value
    too; only the length and the placeholder words still apply. name_test=False: the value of a name=value line in
    such a file, which skips the secret-name test and UNIT_PATH's alone: a `$`, `{` or `<` at its start is a script's or a
    template's reference there too, whose words would be masked in every script. The cost: a label line in a key file is
    known."""
    v = v.strip()
    if v.lower().startswith(('bearer ', 'basic ')):
        v = v.split(None, 1)[1].strip()
    # 8: PIECE_MIN; a shorter value would match common words. No longest: a long key-file line is a secret like any
    # other. Its cost is a compile, for a text that may hold it (Values): 5 ms for a 10 KB value, 73 ms for 100 KB, 0.83
    # s for 1 MB (base64; a 1 MB value of one run costs the harvest as much too, and about 0.4 GB). Punctuation-heavy
    # long values cost more: at 100,000 characters, random base64 0.35 s and 62 MB, printable ASCII 4.9 s and 342 MB, a
    # run of `/` 13.4 s and 932 MB. A run's summary line counts the stored values' characters (`known values: N (C
    # characters)`), so a cost like that shows there.
    if len(v) < 8 or '\n' in v:
        return None
    # Our own marks: a marker or mask (anything holding REDACTED), or a run of a mask's fill character (`*`, `-`). Kept,
    # such a value would be found inside the masks already written and mask them again every run. And a run of any other
    # one character (a line of `=` between two keys), which would hide every such line of a program's output.
    if 'REDACTED' in v or len(set(v)) == 1:
        return None
    if not whole and (PATH.match(v) or PATH_START.match(v) and v.count('/') > 1 and not key_shaped(v)
                      or name_test and UNIT_PATH.match(v) or re.match(SCHEME, v) or v[0] in '${<'):
        return None
    if v.lower() in NO_SECRETS:
        return None
    if not whole and re.fullmatch(r'[\d\-:.TZ+ ]+', v):
        return None
    # A config value that names a secret instead of holding it is no stored value: stored, a variable's name such as
    # OPENAI_API_KEY would be masked wherever it shows. Such a value is an environment variable's name (opencode's
    # well-known login keeps one under `key`, `{"type": "wellknown", "key": <a variable's name>, ...}`), so the test is
    # for that shape only: upper-case words joined by `_`, each word read whole but for the digits it ends in (API_KEY2
    # names a key as API_KEY does). Whole, so the digits inside a random upper-case key's word don't cut it into secret
    # words: K7PW3X holds no `PW`. Any wider test reads random keys as names, as a key holds `Pw`, `auth` or `KEY` among
    # its characters by chance: run on every name-shaped value, cut as a camelCase name is (digits join a lower-case run
    # and cut an upper-case one), it dropped 0.30% of random 20-character letters-and-digits keys, 0.57% of 40-character
    # ones, 2.6% of JWTs and 0.11% of 32-character base32 secrets, which were then never masked by value. This test
    # drops none of those, and under 0.01% of random 40-character keys of upper case, digits and `_` (a word such as PW
    # or PW9 by chance), where the wider one dropped 0.21% (200,000 made-up keys of each shape); such a key is never
    # masked by value. The cost: a name written another way (`db_password`, `x-api-key`) is stored, and masked where it
    # shows, as is one with a digit inside a secret word (MY_KEY1A).
    if not whole and name_test and ENV_NAME.fullmatch(v) \
            and is_secret_name(re.sub(r'(?<=[a-z])[0-9]+(?=_|$)', '', v.lower())):
        return None
    if strict and not whole and v.isalpha() and len(v) < 16:  # a word in a config file (a model or provider name), not a secret
        return None
    return v


# The keys under which a parsed config's string can carry a key inside a URL: an MCP server's `url` (Claude Code's,
# pi's, cursor's and opencode's configs all name it so: a hosted server's key may be a path part or the query, as
# Zapier's `?token=` and Tavily's `?tavilyApiKey=` are, by their docs), and a command line's items (`args`, and
# opencode's `command` list), where a URL is an argument (mcp-remote's server, a database's). By key name only, in any
# parsed config (a TOML config's `url` too, any MCP server's or not). Not every URL: a key-shaped part that is no secret
# (a commit id, a UUID, an account id) is stored and hidden wherever it shows, from the hook's results too, so other
# fields (a provider's `baseURL`, an `instructions` link) give only a user-info password (url_password).
URL_KEYS = {'url', 'args', 'command'}
# A command line, a list of strings: Claude Code's, pi's and cursor's `args`, opencode's `command`. A string under one
# of these names that holds whitespace is a command line too, and is read as the lists of its words (command_words):
# a `command` given as one string, which cursor-agent splits so (as of 2026.12.04, the quotes taken off a quoted word)
# when `args` is empty, and runs (Tavily's docs give cursor such a line, `npx -y mcp-remote
# https://...?tavilyApiKey=...`), and an item a shell runs as a line (`"args": ["-c", "npx -y m --api-key KEY"]` under
# `"command": "sh"`). Claude Code and pi 1.8.0 start a server with no shell (not documented), so there a one-string
# `command` is looked up whole, spaces and all, as one program's name.
COMMAND_KEYS = {'args', 'command'}
# One item of a command line that names a secret: a flag (`--api-key`, `-token`) with its value after `=` or alone in
# the next item, or an item `NAME=value` (docker's `-e API_TOKEN=KEY`) or `Name: value` (a header, as mcp-remote's
# `--header "Authorization: Bearer KEY"` takes one).
FLAG = re.compile(r'(-{0,2})([A-Za-z][A-Za-z0-9_.\-]*)(?:(=|:[ \t]*)(.*))?', re.S)


def flag_values(items):
    """(value, name) for each item of a command line (a list) whose name is a secret's (is_secret_name): the value it
    gives after `=` or `:`; or, for a flag alone (`--api-key KEY`), the next item, unless that is a long flag (a flag
    with no value of its own, as `--no-auth` is, would give it). A next item that starts with one `-` is a value: a
    random key may (1 in 64 of base64url ones), and Go's flag package and Node's commander take it as a valued flag's
    value. Each value also less one pair of matching quotes around it (`--token='KEY'`), as a shell reads it. An item
    holding whitespace is also read as its words (harvest_obj), so a shell line's `API_TOKEN=KEY node s.js` gives
    `KEY` alone too."""
    for i, item in enumerate(items):
        m = FLAG.fullmatch(item) if isinstance(item, str) else None
        if not m or not is_secret_name(m[2]):
            continue
        if m[3] is not None:
            value = m[4]
        elif m[1] and i + 1 < len(items) and isinstance(items[i + 1], str) and not items[i + 1].startswith('--'):
            value = items[i + 1]
        else:
            continue
        yield value, m[2]
        if len(value) > 1 and value[0] == value[-1] and value[0] in '\'"':
            yield value[1:-1], m[2]


def command_words(s):
    """A command line given as one string, as lists of its words: split at whitespace, and as a shell reads it (shlex:
    quotes taken off, a quoted run holding spaces one word, as cursor-agent reads it too) where that
    differs. Both: shlex drops a backslash inside a word, and refuses an unclosed quote (then the split alone). A
    shell reading that is the string itself is dropped: shlex splits only at ASCII space, tab and line ends, so a
    string whose only spaces are others (U+00A0, U+3000, a form feed) comes back whole, and read again it would give
    itself for ever (the split reading has its words). Every other shell word is shorter than the string, so the
    reading of words ends."""
    import shlex
    words = s.split()
    try:
        shell = shlex.split(s)
    except ValueError:
        return [words]
    return [words] if shell in (words, [s]) else [words, shell]


def url_password(s, add):
    """Stores the user info's password of each URL in a string (`scheme://user:PASSWORD@host`), as `url-password`."""
    if '://' in s:
        for m in URL_CRED_LOOSE.finditer(s):
            add(m.group(1), 'url-password')


def harvest_obj(o, key, add):
    """Stores a parsed config's secrets (JSON, TOML) through add(value, key): a string under a secret-named key; and
    under any key, a URL's user-info password (url_password, as a config line's is read), a URL's key-shaped parts under
    URL_KEYS (url_parts: add() takes a URL whole only from a key file's line), and in a command line (a list under
    COMMAND_KEYS) the value of a secret-named flag (flag_values). A list's items are read under the list's key. A string
    under COMMAND_KEYS holding whitespace is read as the lists of its words (COMMAND_KEYS, above), and a string that
    starts with `{` and holds a JSON object (Notion's server takes its headers so, in `OPENAPI_MCP_HEADERS`) as that
    object, by the same rules; a URL's password is read from the whole string first, so one in such an object's key,
    which no rule reads, is stored too. A parse that kept every pair (Obj, structured()) gives a duplicated key's every
    value."""
    if isinstance(o, dict):
        for k, v in (o.pairs if isinstance(o, Obj) else o.items()):
            harvest_obj(v, str(k), add)
    elif isinstance(o, list):
        for v in o:
            harvest_obj(v, key, add)
        if key in COMMAND_KEYS:
            for value, name in flag_values(o):
                add(value, name)
    elif isinstance(o, str):
        url_password(o, add)
        if o.startswith('{'):
            try:
                inner = json.loads(o)
            except ValueError:
                inner = None
            if isinstance(inner, dict):
                return harvest_obj(inner, key, add)
        if key in COMMAND_KEYS and re.search(r'\s', o):  # a command line in one string
            for words in command_words(o):
                harvest_obj(words, key, add)
            return
        if key in URL_KEYS:
            for part in url_parts(o):
                add(part, key)
        if key is not None and is_secret_name(key):
            add(o, key)


def subtrees(o, names):
    if isinstance(o, dict):
        for k, v in (o.pairs if isinstance(o, Obj) else o.items()):
            yield from ([v] if k in names else subtrees(v, names))
    elif isinstance(o, list):
        for v in o:
            yield from subtrees(v, names)


JSON_STRING = r'"(?:\\.|[^"\\])*"'


def jsonc(text, block_comments=True, object_pairs_hook=None):
    """A JSON file with comments, read string-aware: each comment goes (`//` to its line's end, and a `/* ... */`
    unless block_comments is off), then each comma before a `}` or `]`; a string's own text stays, a URL's `//` too.
    As opencode 2.4.5 reads its config (jsonc-parser's parse, which skips both kinds of comment, with
    allowTrailingComma), so a structured config with comments is read as JSON. A leading BOM is gone before: collect()
    drops every source's. object_pairs_hook: json's (structured() passes Obj)."""
    comments = r'|//[^\n]*|/\*[\s\S]*?\*/' if block_comments else r'|//[^\n]*'
    text = re.sub(JSON_STRING + comments, lambda m: m[0] if m[0][0] == '"' else '', text)
    return json.loads(re.sub(JSON_STRING + r'|,(\s*[}\]])', lambda m: m[0] if m[1] is None else m[1], text),
                      object_pairs_hook=object_pairs_hook)


def pi_json(text):
    """A JSON file as pi 1.8.0 reads its models.json (`JSON.parse(stripJsonComments(stripBom(content)))`, its
    dist/core/model-config.js; the strip is utils/json.js's two string-aware passes): a leading BOM goes (collect()
    drops it, as every source's), then each `//` comment to its line's end, then each comma before a `}` or `]`; a
    string's own text stays, a URL's `//` too. A block comment is left, as in pi, so json refuses it. Every pair of a
    duplicated key is kept (Obj): pi uses the last, but the first is on disk too."""
    return jsonc(text, block_comments=False, object_pairs_hook=Obj)


def unescaped(double, single):
    """A quoted value's text (KV_WHOLE's or YAML_ITEM's groups): a double-quoted one with `\\"` and `\\\\` read as the
    characters they stand for (the matcher finds a stored `"` or `\\` behind any run of backslashes, so the bare value
    and every escaped copy are hidden), a single-quoted one with YAML's `''` read as `'`."""
    return re.sub(r'\\([\\"])', r'\1', double) if double is not None else single.replace("''", "'")


def whole_values(m):
    """A KV_WHOLE match's values, read whole: a quoted one unescaped; an unquoted one twice, less a trailing run of `,`
    and `;` and less a trailing run of `,` and `}` (`password=ab;cd;` gives `ab;cd` and `ab;cd;`; a one-line flow map's
    entry, its last too, `{region: x, apiKey: KEY}`, gives `KEY}` and `KEY`), once where the two are the same. Both, as
    the line reader doesn't know the format: a trailing `;` ends a statement in one file and is part of a password in
    another (the cut reading stops at the first `;`, so it gives neither of `ab;cd` and `ab;cd;`)."""
    double, single, bare = m.group(2, 3, 4)
    if bare is None:
        return [unescaped(double, single)]
    return list(dict.fromkeys((bare.rstrip(',;'), bare.rstrip(',}'))))


def harvest_lines(text, add):
    """Stores a config's `name=value` and `name: value` lines' values under a secret name, read both ways (KV_LINE
    and KV_WHOLE, above), each key-shaped part of an unquoted list, from each whole reading (`API_KEYS=K1,K2` gives
    `K2` alone too, as `api_keys: [K1,K2]` gives `K1` and `K2`, keys of 16 or more characters), every URL's user-info
    password, and a YAML list's items under a secret-named key, whole and cut. A value both readings give is added
    twice, which stores it once."""
    list_key = None
    for line in text.splitlines():
        word = None  # one of KV_LINE's words, which most lines hold none of: a cheaper test first
        if ':' in line or '=' in line:  # and a name with a value has one of these, a URL too
            low = line.lower()
            word = next(filter(low.__contains__, KV_WORDS), None)
            if word:
                for m in KV_LINE.finditer(line):
                    if is_secret_name(m[1]):
                        add(next(g for g in m.groups()[1:] if g is not None), m[1])
                for m in KV_WHOLE.finditer(line):
                    if is_secret_name(m[1]):
                        for value in whole_values(m):
                            add(value, m[1])
                            if m[4] is not None and re.search('[][,;]', value):  # an unquoted list's key-shaped parts
                                for part in filter(key_shaped, re.split('[][,;]', value)):
                                    add(part, m[1])
            url_password(line, add)
        if not word and list_key is None:  # no secret's name in it, and no list goes on: no YAML line to read
            continue
        km, im = YAML_KEY.match(line), YAML_ITEM.match(line)
        if km:
            list_key = km.group(1) if is_secret_name(km.group(1)) else None
        elif im and list_key:
            double, single, bare = im.groups()
            add(bare if bare is not None else unescaped(double, single), list_key)
            cut = YAML_ITEM_CUT.match(line)  # none for an item that starts with `#` (`-#ab`): only the whole then
            if cut:
                add(next(g for g in cut.groups() if g is not None), list_key)
        elif line.strip() and not line.lstrip().startswith('#') and not YAML_DASH.match(line):
            list_key = None


# ---------------------------------------------------------------- public material ------------------------------
# Public material in a key folder is no stored value: stored, a certificate's body, an SSH public key's blob or a .ppk's
# Public-Lines would hide the same public text wherever it shows, and their shared headers would be pieces of other
# keys' public material. It goes only when it is positively public: a format is read only to drop what is positively
# public, and anything that doesn't parse cleanly stays stored, so a parsing mistake over-hides and never leaks. Both
# harvests, bare and structured, read a file's text through public_removed; bare stores public_pieces as its lines.
#
# A raw private key's first bytes, as a scrubber gets them: a byte from 0x80 up arrives as U+FFFD (Claude Code,
# opencode and pi decode UTF-8 with replacement) or as a surrogate escape (a decoding with surrogateescape, as
# holds_key_start makes); a byte under 0x80 arrives as itself, NUL and the other control bytes too. holds_key_start
# reads a decoded body's bytes with RAW_KEY_START.
RAW_H = r'[\ufffd\udc80-\udcff]'  # one byte from 0x80 up, as each form shows it
RAW_X = r'[\s\S]'  # a length byte: any one character
RAW_HV = r'[^\x00-\x7f]'  # a key byte from 0x80 up: with the bytes after it, it may decode to one character of any
                          # kind (C3 A9 is U+00E9)


def raw_bytes(*bs):
    """A byte string's pattern: printable ASCII as itself, the space and control bytes as \\xNN, a byte from 0x80 up
    as RAW_H."""
    return ''.join(RAW_H if x >= 0x80 else re.escape(chr(x)) if 0x20 < x < 0x7f else '\\x%02x' % x for x in bs)


RAW_LEN = '(?:[\\x00-\\x7f]|' + RAW_H + RAW_X + '{1,2})'  # a DER length: the short form, or 81 LL, or 82 LL LL
RAW_SEQ = '0' + RAW_LEN  # a SEQUENCE (0x30 is '0')
# PKCS#8's private-key algorithms, pinned whole: rsaEncryption and RSASSA-PSS (1.2.840.113549.1.1.1 and .10),
# dhKeyAgreement (1.2.840.113549.1.3.1); id-ecPublicKey (1.2.840.10045.2.1) and DSA (1.2.840.10040.4.1); X25519, X448,
# Ed25519 and Ed448 (1.3.101.110 to .113, `n` to `q`).
RAW_OID_KEY = ('(?:' + raw_bytes(0x06, 0x09, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01) + r'(?:\x01[\x01\x0a]|\x03\x01)'
               + '|' + raw_bytes(0x06, 0x07, 0x2a, 0x86, 0x48, 0xce) + r'(?:=\x02\x01|8\x04\x01)'
               + '|' + raw_bytes(0x06, 0x03, 0x2b, 0x65) + '[n-q])')
# Encrypted PKCS#8: PBES2 (1.2.840.113549.1.5.13), or one of the six PKCS#12 PBE schemes
# (1.2.840.113549.1.12.1.1 to .6, `[\x01-\x06]`)
RAW_OID_PBE = ('(?:' + raw_bytes(0x06, 0x09, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x05, 0x0d)
               + '|' + raw_bytes(0x06, 0x0a, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x0c, 0x01) + r'[\x01-\x06])')
# A DER or OpenSSH private key's start:
# - PKCS#1 RSA and DSA: version 0, then the modulus (p) as an INTEGER of the long form, a 0 byte and a byte from 0x80
#   up. The INTEGER is the condition: the bare version-0 INTEGER start hit 12 of 9,350 system files, 10 of them
#   machine code;
# - SEC1 EC: version 1, then the private scalar's OCTET STRING of 24 to 66 bytes (`[\x18-\x42]`: P-192 to P-521's
#   scalar);
# - PKCS#8 version 0: a SEQUENCE with a short length, then RAW_OID_KEY;
# - PKCS#8 version 1 (with the public key): an Ed or X curve, then the key's OCTET STRING. A CRL's TBS is version 1,
#   then its signature's OID, then the issuer: an Ed25519- or RSA-PSS-signed CRL names a key OID there, so version 1
#   takes only the Ed and X curves, followed by an OCTET STRING, not a CRL's issuer;
# - encrypted PKCS#8: RAW_OID_PBE;
# - OpenSSH's binary key (base64 -d of its body): the magic, then its cipher's name, whose length is 4 (`none`) to 32
#   (`[\x04-\x20]`: the longest in use, chacha20-poly1305@openssh.com, is 29; the magic alone hit 7 system programs).
RAW_KEY_START = ('(?:' + RAW_SEQ + r'(?:\x02\x01\x00\x02' + RAW_H + RAW_X + r'{1,2}\x00' + RAW_HV
                 + r'|\x02\x01\x01\x04[\x18-\x42]'
                 + r'|\x02\x01\x000[\x00-\x7f]' + RAW_OID_KEY
                 + r'|\x02\x01\x010\x05' + raw_bytes(0x06, 0x03, 0x2b, 0x65) + r'[n-q]\x04'
                 + '|0' + RAW_LEN + RAW_OID_PBE + ')'
                 + r'|openssh-key-v1\x00\x00\x00\x00[\x04-\x20][a-z0-9-])')
# The labels whose body has a positive test. The X.509 family: its DER is one complete SEQUENCE whose last
# element is a BIT STRING (a signature, or a SubjectPublicKeyInfo's key; a private structure ends in an INTEGER, an
# OCTET STRING or a context tag). RSA PUBLIC KEY: one SEQUENCE of exactly two INTEGERs, n and e (RSAPrivateKey has
# nine). SSH2 PUBLIC KEY (RFC 4716): an SSH public-key blob (ssh_blob). Any other label (PKCS7, CMS, parameters,
# OpenPGP's, SSH signatures, EC or DSA PUBLIC KEY) has no positive test, so its block stays stored.
X509_LABELS = ('CERTIFICATE', 'X509 CERTIFICATE', 'TRUSTED CERTIFICATE', 'CERTIFICATE REQUEST',
               'NEW CERTIFICATE REQUEST', 'X509 CRL', 'PUBLIC KEY')
# An armour line in either style: RFC 7468's five dashes, or RFC 4716's four and a space (SSH2). Groups: the dashes,
# BEGIN or END, the label.
PEM_ARMOUR_ANY = re.compile(r'(-{4,5}) ?(BEGIN|END) ([A-Za-z0-9 ]+?) ?-{4,5}')
PEM_HEADER_LINE = re.compile(r'[A-Za-z0-9-]+:.*')  # a header after BEGIN: `Name: value` (RFC 1421, RFC 4716, OpenPGP)
BASE64_LINE = re.compile(r'[A-Za-z0-9+/]+=*')  # a body line: base64 alone; the strict decode checks its padding
# An SSH public-key blob's field: base64 starting `AAAA` (a uint32 length under 256, its first three bytes 0), with
# the field's padding as written; ssh_blob's decode refuses more than base64's two, so a malformed field stays stored.
SSH_BLOB = re.compile(r'(?<![A-Za-z0-9+/=])AAAA[A-Za-z0-9+/]+=*')
SSH_KEY_TYPE = re.compile(rb'(?:ssh-|ecdsa-sha2-|sk-|rsa-sha2-)[a-z0-9@.-]+')  # a key-type name's bytes
PPK_PUBLIC = re.compile(r'Public-Lines:[ \t]*([0-9]+)')  # a .ppk's header naming how many public lines follow
# A .ppk line that is the format's own structure, whole: its key-type line, Encryption, Key-Derivation and the Argon2
# cost lines, the Public-Lines and Private-Lines counts. No free text fits one, so it goes; the Comment, Argon2-Salt and
# Private-MAC lines, and any other line, stay. Stored, the key-type line would hide that key type in every other key's
# public line (882 of 60,810 characters of other keys' public text hidden, against 162 without it).
PPK_STRUCTURE = re.compile(r'PuTTY-User-Key-File-[0-9]+:[ \t]*' + SSH_KEY_TYPE.pattern.decode() + '|'
                           r'Encryption:[ \t]*(?:none|aes256-cbc)|Key-Derivation:[ \t]*Argon2(?:id|i|d)|'
                           r'(?:Argon2-(?:Memory|Passes|Parallelism)|Public-Lines|Private-Lines):[ \t]*[0-9]+')


def strict_b64(text):
    """The bytes of strict base64 (its alphabet only, padding only at its end), or None."""
    try:
        return binascii.a2b_base64(text, strict_mode=True)
    except ValueError:
        return None


def holds_key_start(data):
    """Whether bytes hold a DER or OpenSSH private-key start: RAW_KEY_START, on them decoded with surrogateescape."""
    return re.search(RAW_KEY_START, data.decode('utf-8', 'surrogateescape')) is not None


def der_tags(der):
    """The tags of a DER SEQUENCE's elements, when der is exactly one complete SEQUENCE that its elements fill; else
    None."""
    def element(at):  # (tag, where its content starts, where it ends), or None when it runs past der
        if at + 2 > len(der):
            return None
        start, n = at + 2, der[at + 1]
        if n & 0x80:  # the long form: the low 7 bits count the length's bytes (0x80 alone is BER's indefinite form)
            k = n & 0x7f
            if not k or start + k > len(der):
                return None
            n, start = int.from_bytes(der[start:start + k], 'big'), start + k
        return (der[at], start, start + n) if start + n <= len(der) else None
    top = element(0)
    if not top or top[0] != 0x30 or top[2] != len(der):
        return None
    tags, at = [], top[1]
    while at < len(der):
        e = element(at)
        if not e:
            return None
        tags.append(e[0])
        at = e[2]
    return tags


def ssh_blob(field):
    """The key-type name (bytes) of an SSH public-key blob in base64, whole: strings (each a 4-byte length, then that
    many bytes) that fill it exactly, the first a key-type name (SSH_KEY_TYPE), and no private-key start in it; else
    None."""
    raw = strict_b64(field + '=' * (-len(field) % 4))
    if not raw or holds_key_start(raw):
        return None
    parts, at = [], 0
    while at + 4 <= len(raw):
        n = int.from_bytes(raw[at:at + 4], 'big')
        parts.append(raw[at + 4:at + 4 + n])
        at += 4 + n
    return parts[0] if at == len(raw) and SSH_KEY_TYPE.fullmatch(parts[0]) else None


def public_body(label, lines):
    """Whether a whole block's body (its base64 lines) is positively public by its label: strict base64 whose
    bytes hold no private-key start and pass the label's test (X509_LABELS' comment)."""
    text = ''.join(lines)
    if label == 'SSH2 PUBLIC KEY':
        return ssh_blob(text) is not None
    der = strict_b64(text)
    if not der or holds_key_start(der):
        return False
    tags = der_tags(der)
    if label == 'RSA PUBLIC KEY':
        return tags == [0x02, 0x02]
    return label in X509_LABELS and bool(tags) and tags[-1] == 0x03


def public_block(bare, i):
    """The lines to blank of the block whose BEGIN line is bare[i] (lines without their spaces, tabs and line ends):
    its BEGIN, body and END lines, when it is whole and its body positively public (public_body); else none.
    Whole: header lines (`Name: value`, continued on the next line after a `\\`, RFC 4716) and one blank line may
    follow BEGIN, then base64 lines only, then its own END line. Any other line first means the text is not one block
    (a quote or code on an armour line, a cut block, a token among the lines), and nothing of it goes. Header lines
    stay, as free text where a secret may be typed; a Proc-Type or DEK-Info header marks a private block."""
    label, k, private = PEM_ARMOUR_ANY.fullmatch(bare[i]).group(3), i + 1, False
    while k < len(bare) and PEM_HEADER_LINE.fullmatch(bare[k]):
        private = private or bare[k].startswith(('Proc-Type:', 'DEK-Info:'))
        while bare[k].endswith('\\') and k + 1 < len(bare):
            k += 1
        k += 1
    if k < len(bare) and not bare[k]:
        k += 1
    start = k
    while k < len(bare) and BASE64_LINE.fullmatch(bare[k]):
        k += 1
    end = PEM_ARMOUR_ANY.fullmatch(bare[k]) if k < len(bare) else None
    if private or not end or end.group(2, 3) != ('END', label) or not public_body(label, bare[start:k]):
        return []
    return [i, *range(start, k), k]


def blob_spans(line):
    """The (start, end) of each SSH public-key blob field in a line (ssh_blob), taking in the key-type name right before
    it when that is the blob's own: stored alone, the name would hide that type in every public key line."""
    spans = []
    for f in SSH_BLOB.finditer(line):
        name = ssh_blob(f.group())
        if name:  # the name as its own word, then spaces or tabs, then the blob
            word = re.search(r'(?<![a-z0-9@.-])' + re.escape(name.decode()) + r'[ \t]+\Z', line[:f.start()])
            spans.append((word.start() if word else f.start(), f.end()))
    return spans


def public_cuts(text):
    """Each line of text with its own line end (\n, \r\n or \r), and what of it is positively public: None when the
    whole line is (a whole block's BEGIN, body or END line whose body passes its label's test,
    public_block; a .ppk's Public-Lines when together they are an SSH blob; a .ppk structure line, PPK_STRUCTURE), else
    its blob fields' spans (blob_spans). Everything else is kept, so a block or line in doubt is stored: over-hiding is
    the only cost."""
    lines = re.split(r'(?<=\n)|(?<=\r)(?!\n)', text)
    bare = [x.strip(' \t\r\n') for x in lines]
    drop = set()
    for i, s in enumerate(bare):
        a = PEM_ARMOUR_ANY.fullmatch(s)
        if a and a.group(2) == 'BEGIN':
            drop.update(public_block(bare, i))
        if PPK_STRUCTURE.fullmatch(s):
            drop.add(i)
        n = PPK_PUBLIC.fullmatch(s)
        # a count can't exceed the file's lines, so a longer digit string is no count (and int() refuses one of over
        # 4,300 digits); with none, k is 0 and the empty text is no blob
        k = int(n.group(1)) if n and len(n.group(1)) <= len(str(len(bare))) else 0
        if i + k < len(bare) and ssh_blob(''.join(bare[i + 1:i + 1 + k])):
            drop.update(range(i + 1, i + 1 + k))
    return [(x, None if i in drop else blob_spans(x)) for i, x in enumerate(lines)]


def public_removed(text):
    """text with what is positively public blanked (public_cuts), for a harvest to read: a public line becomes its
    line end, and a blob field (with its key-type name) spaces of its length, so the rest of its line is still read (an
    authorized_keys option's token, a JSON or YAML line's other fields). Every line end stays, so no line moves."""
    out = []
    for x, spans in public_cuts(text):
        if spans is None:
            x = x[len(x.rstrip('\r\n')):]
        for a, b in spans or ():
            x = x[:a] + ' ' * (b - a) + x[b:]
        out.append(x)
    return ''.join(out)


def public_pieces(text):
    """The text a harvest stores whole as a line once public material is out: its lines (splitlines, then strip: a form
    feed, NEL or U+2028 ends a value too, and a pasted NBSP is no part of one; public_cuts' own line ends only place its
    lines), a public line giving none, and of a line a blob was cut from, each part
    of each side of the blob that key_shaped accepts. A public key's other text is by convention a comment or a host
    list, which stored would hide wherever it shows (`github.com` in every git remote, `user@host` in every prompt); a
    token-shaped side is plausibly a secret typed there, and is stored alone, not with the blob's spaces inside it,
    which no text shows."""
    pieces = []
    for x, spans in public_cuts(text):
        ends = [0, *(e for span in spans for e in span), len(x)] if spans is not None else []
        sides = [s.strip() for a, b in zip(ends[::2], ends[1::2]) for s in x[a:b].splitlines()]
        pieces += [p for p in sides if p and (not spans or key_shaped(p))]
    return pieces


# Each of these stands in any text that public_cuts finds something public in: a blob's first letters (SSH_BLOB), armour's
# dashes (PEM_ARMOUR_ANY), and what each form of a .ppk's own lines starts with (PPK_STRUCTURE, PPK_PUBLIC).
PUBLIC_SIGNS = ('AAAA', '----', 'PuTTY-User-Key-File-', 'Encryption:', 'Key-Derivation:', 'Argon2-', 'Public-Lines:',
                'Private-Lines:')


def private_text(text):
    """public_removed(text), which reads each line, run only where a sign of public material stands: few configs hold
    one, and on a real set of configs reading them all cost a hook call 13 ms of CPU, looking for the signs 2."""
    return public_removed(text) if any(sign in text for sign in PUBLIC_SIGNS) else text


# An EC PARAMETERS block that holds one object identifier, a curve's name, is public material, as a certificate's body
# is: every key of the curve has it (`openssl ecparam -genkey` writes it before the key), so stored, it named a stored
# key in a stranger's file.
CURVE_BLOCK = re.compile(r'-----BEGIN EC PARAMETERS-----\s+([A-Za-z0-9+/]+=*)\s+-----END EC PARAMETERS-----')


def curve_blocks_removed(text):
    def cut(m):
        der = strict_b64(m[1]) or b''
        return '' if len(der) > 2 and der[0] == 6 and der[1] == len(der) - 2 else m[0]
    return CURVE_BLOCK.sub(cut, text)


# A key block's lines that another key of its kind may hold too: an OpenSSH block's first body line (every unencrypted
# key of a kind starts alike), its last, and `Proc-Type`. Inside another rule's hit they name no source (counted), or a
# stranger's throwaway key would read as the stored one. The last line is the end of the comment, or padding alone, in
# ECDSA P-521 keys, in P-256 ones with a comment of 9 characters or more (of 8, in half) and in the others with one of
# about 30: half of all P-256 keys with a comment of 10 characters end alike, whatever it says. The price: elsewhere that
# line is the key's own, and the last two lines of a stored key, shown alone, are masked and name nobody's key (three
# lines do, but for the rare key whose last line is `==` alone).
# Other blocks' first and last lines are their own (25 kinds measured), but for DSA and DH keys of one group and EC keys
# that spell out their parameters.
SHARED_LINES = set()  # those of the key files harvest() read


def shared_lines(text):
    for block in text.split('-----BEGIN ')[1:]:
        lines = [x.strip() for x in block.partition('-----END ')[0].splitlines()]
        body = [x for x in lines if BASE64_LINE.fullmatch(x)]
        yield from (x for x in lines if x.startswith('Proc-Type:'))
        if len(body) > 2 and body[0].startswith(MAGIC):  # one long line is the whole key
            yield from (body[0], body[-1])


# A URL kept as a stored value (a key file's line: a webhook, a push topic) is a capability whose secret is a path or
# query part, and a scheme's `:` keeps a URL from being key-shaped, so it has no pieces of its own and a cut of it would
# show. Each key-shaped part of it (a random token, as a webhook's is) is stored too, so a cut of the URL is hidden as
# any stored value's cut is (a middle slice, and a cut glued to more output, still show); a part that is no key shape (a
# topic of words and dashes) gets none, and a cut of the URL shows it: accepted, as not every shape is covered. The
# URL's start: a scheme and its host, or a host name and then a `/`. Our own split, at `/ ? & = # ;`: urllib's urlsplit
# raises on a `[`.
URL_START = re.compile(SCHEME + r'[^/?#]*|[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?::[0-9]+)?(?=/)')
URL_SPLIT = re.compile(r'[/?&=#;]')


def url_parts(v):
    """The key-shaped parts of a URL value's path and query, PIECE_MIN characters or more (the URL's start is always
    cut off first, so a part is never the whole value); [] for a value that is no URL or holds whitespace."""
    start = None if re.search(r'\s', v) else URL_START.match(v)
    if not start:
        return []
    return [p for p in URL_SPLIT.split(v[start.end():]) if len(p) >= PIECE_MIN and key_shaped(p)]


# A label glued to the value after it: `server:`, `gateway=`, `NAME:=`, `name=>`. A `:` before `//` ends a URL's scheme,
# no label: cut there, `//10.0.0.5/...` would be a stored value, and its start, the host, a piece hidden wherever it
# shows.
GLUED_NAME = re.compile(r'\A[A-Za-z_][A-Za-z0-9_.\-]*(?::=|=>|=|:(?!//))')


def shown(name):
    """A file's name as a line of output holds it: one with a line break, or with bytes that are no UTF-8, as Python
    writes it. Raw, a file could be named so that a line of its own stood in a run's output, a pass record say."""
    return name if name.isprintable() else repr(name)


def label_of(path):
    """A secret source's label: its path's last two parts (a run's summary and pass record, check's `known:`), a byte
    that is no UTF-8 written as `\\xNN`: a name out of a Windows zip ends neither a run nor the program that reads its
    record."""
    return shown(os.fsencode('/'.join(path.split('/')[-2:])).decode('utf-8', 'backslashreplace'))


def no_file(e):
    """Why a name given (check's PATH, a --secret-file, a line of the list) was not read, from its stat's error: one
    wording for a name that names nothing, and any other error by its type."""
    return 'no such file' if isinstance(e, FileNotFoundError) else f'error {type(e).__name__}'


def hand_kept(found):
    """The values a person keeps of a store that holds a login's minted tokens too (the PARTLY_ROTATING files,
    opencode's database), from value -> every key name it was met under there: those met under any name outside
    MINTED_KEYS. Any, not the first: a value that is a login's `access` and another entry's `key` is hand-kept
    whichever entry comes first."""
    return {v for v, names in found.items() if not MINTED_KEYS.issuperset(names)}


def rotates(path):
    """Whether a secret source is in ROTATING, whose entries are paths and patterns as SOURCES' are: a pattern matches
    part by part, so its `*` stays inside one folder, as glob's does. Only the path's text is matched: no file is
    read."""
    parts = path.split('/')
    return path in ROTATING or any(len(parts) == p.count('/') + 1 and all(map(fnmatch.fnmatchcase, parts, p.split('/')))
                                   for p in ROTATING if '*' in p)


def db_uri(path):
    """A database's URI, which opens it to read alone. A `?` or `#` in the path would end it: SQLite then opened the file of
    that shorter name, and made it. (By hand, not by urllib, whose import each hook call would pay for.)"""
    for c, quoted in (('%', '%25'), ('?', '%3f'), ('#', '%23')):
        path = path.replace(c, quoted)
    return f'file:{path}?mode=ro'


def harvest(extra_bare):
    """value -> label, value -> the key it was stored under (the first, where it was met under several), (path, n
    values or why it was not read) per source file (a --secret-file that gives no regular file: the name given; the
    list, or its line's place, where one was not read; opencode's database: its label), and `fixed`, the values a person
    keeps: those of every source but ROTATING's, less those met only under MINTED_KEYS in the PARTLY_ROTATING files and
    opencode's database (hand_kept; a value one of them shares with another source is fixed)."""
    known, keys, fixed = {}, {}, set()
    named, per_file = listed()
    # The files that a line of the list or a --secret-file gave, and those that one names itself, by its own path
    asked, itself = set(), set()

    def unlisted(e):  # os.walk's: a folder that this account may not list, as one in the key folder after a `sudo cp -r`
        if not isinstance(e, (FileNotFoundError, NotADirectoryError)):  # an account with no key folder is no error
            per_file.append((e.filename, f'error {type(e).__name__}'))

    def may_be_file(f):
        """Whether f is a regular file, or can't be told from one: any error but "not there" (this account may not enter a
        folder on the way to it, or to what it links to; a loop of links; a mount that does not answer). That one is tried
        as a file is, so that collect names it."""
        try:
            return stat.S_ISREG(os.stat(f).st_mode)
        except OSError as e:
            return not isinstance(e, (FileNotFoundError, NotADirectoryError))

    def files(patterns, own=True):  # own: of the program's own lists, not a line of the list or a --secret-file (given)
        for p in patterns:
            if p.endswith('/**'):  # a folder, every file in it: subfolders and dotfiles too, which a glob skips
                seen = set()  # real paths walked: a symlinked folder is read once, and a loop ends
                for d, subs, names in os.walk(p[:-3], onerror=unlisted, followlinks=True):
                    if os.path.realpath(d) in seen:
                        subs[:] = []
                        continue
                    seen.add(os.path.realpath(d))
                    if '.git' in subs and os.path.isfile(os.path.join(d, '.git', 'config')):
                        yield os.path.join(d, '.git', 'config')  # remote URLs may hold a password; read as a config
                    subs[:] = sorted(x for x in subs if x != '.git')  # git's own files are no secrets
                    yield from filter(may_be_file, (os.path.join(d, n) for n in sorted(names) if n not in GIT_FILES))
            else:
                # glob finds nothing behind a folder that this account may not enter: the path is then tried as it stands
                yield from sorted(filter(may_be_file if own else os.path.isfile, glob.glob(p) or own * [p]))

    def given(names):
        """The secret files that the caller (--secret-file) or a line of the list names, as (a name or a pattern, what
        names it when it gives none), read as the built-in sources' are (files): a pattern reads only what it matches.
        One that gives no regular file (no match, a folder, a FIFO, which files() passes over) is a source not read, in
        per_file; a matched file that can't be opened is one under its path (collect)."""
        for p, where in names:
            found, why = [], None
            try:
                found = list(files([p], own=False))
                if not found:  # a pattern that found no file, where a regular file bears it as its name (m[2].txt finds m2.txt)
                    why = 'matches no file' if stat.S_ISREG(os.stat(p).st_mode) else 'not a regular file'
            except (OSError, ValueError, RecursionError) as e:  # a NUL in the name; thousands of parts to glob
                why = no_file(e)
            if why:
                per_file.append((where, why if where == p else why + LIST_FIX))
            asked.update(found)
            if found == [p]:  # no pattern or folder that found it
                itself.add(p)
            yield from found

    def collect(path, fn, strict=True):
        try:  # by identity: another name for the file (a hard link, a symlink) is the same secret store
            st = os.stat(path)
            READ_FROM.add((st.st_dev, st.st_ino))
        except OSError:
            pass
        label = label_of(path)
        found = {}  # value -> every key name it was met under here, in the order met

        def add(v, key, whole=False, name_test=True):
            variants = [v]
            if '%' in v:  # URL-decoded (not by urllib, whose import each hook call would pay for)
                variants.append(re.sub('(?:%[0-9A-Fa-f]{2})+',
                                       lambda m: bytes.fromhex(m[0].replace('%', '')).decode('utf-8', 'replace'), v))
            for variant in variants:
                kv = keep(variant, strict, whole, name_test)
                if kv:
                    for value in [kv] + url_parts(kv):  # a URL's key-shaped parts are stored values too
                        found.setdefault(value, []).append(key if NAME_LIKE.fullmatch(key) and len(key) <= 40 else '?')
        try:
            # A keystore among the key files (a .p12, a .kdbx) holds no line of text. Its bytes between two line ends were stored
            # as values that nearly every text may hold (Values), and 12 KB of them took a hook call 29 s. Told by its
            # content, never by its name: a text file of keys can have a name that a run passes over (`svc.db`)
            if fn is bare and holds_nul(path):
                # Named itself by the caller or the list: not read, so `check` does not call it clean. One that a pattern
                # or `dir/**` found is as one in ~/keys: else one keystore under it stopped every push that waits on `check`
                if path in itself:
                    per_file.append((path, 'binary'))
                    return
            else:
                # a leading BOM is the file's encoding mark, no part of its text: json refuses it, and a key file's first line
                # would be stored with it
                with open(path, encoding='utf-8', errors='replace') as f:
                    fn(f.read().removeprefix('\ufeff'), add)
        except Exception as e:  # report the type only: messages can quote file content
            # A file of the program's own lists outside the account's home (a unit in /etc) that this account may not
            # read is no source: named, one root-only unit makes every check exit 3. The program does not know its
            # values then, and `sudo`, or `systemctl show` for a unit, can still print them. Root may read every file,
            # so for root it is an error like any.
            if not (UID and isinstance(e, PermissionError) and path not in asked and not path.startswith(HOME + '/')):
                per_file.append((path, f'error {type(e).__name__}'))
            return
        for v, names in found.items():
            known.setdefault(v, label)
            keys.setdefault(v, names[0])
        if path in PARTLY_ROTATING:  # only a login's tokens rotate; any other value (a key, pi's env) is hand-kept
            fixed.update(hand_kept(found))
        elif not rotates(path):
            fixed.update(found)
        per_file.append((path, len(found)))

    def bare(text, add):
        # public material is no stored value: each line's text without it, a blob's key-shaped sides apart
        # (public_pieces)
        for line in public_pieces(curve_blocks_removed(text)):
            field = line.split('\t')[-1]  # a TSV line's last field is its value; the armour test on it too
            if not re.match(r'#(?:\s|$)', line) and not ARMOUR_LINE.fullmatch(line) \
                    and not ARMOUR_LINE.fullmatch(field.strip()):  # `# ` a comment
                add(field, 'line', whole=True)
                # and the key alone after a label that is no secret's name (`server: KEY`, `gateway=KEY`, `router admin
                # KEY`): the line's last word, and that word less a name glued to it, each where it is key-shaped
                for word in field.split()[-1:]:
                    for v in (word.strip('"\',;'), GLUED_NAME.sub('', word).strip('"\',;')):
                        if v != field and key_shaped(v):
                            # a path or a date is no key (keep); padded base64 is one, whatever it starts with
                            add(v, 'line', whole=v.endswith('='))
        # a name=value or name: value line whose name is a secret's also gives its value alone (smbclient -U user%pw), as
        # in a config file; not strict and not name-tested: password: correcthorsepassword must hide the value, a leak
        # costs more than a plain word or a name-like value
        harvest_lines(private_text(text), lambda v, key: add(v, key, name_test=False))
        SHARED_LINES.update(shared_lines(text))

    def structured(text, add):
        """A config read as JSON (json's own parse, then jsonc's, for a text that opens with `{`, `[`, `//` or `/*`),
        else as TOML (a TOML file that opens with a `[table]` too), else by its lines. Both JSON parses keep every pair
        (Obj), so a duplicated key's earlier value is read too. Plain JSON, which holds no comment, is read by its parse
        alone: a `NAME=value` or `?key=` inside one of its strings is read only by harvest_obj's rules (a command line's
        flag value, a key-shaped URL part under url, args or command, a URL's password). A format that allows comments
        (JSONC, TOML) is read by its parse and by its lines, both stored: the lines give a key in a commented-out line,
        and a `NAME=value` or `?key=` inside a string that those rules don't read. Most service units name nothing that
        either reading stores: they are parsed by none."""
        low = text.lower()
        if not any(word in low for word in (*KV_WORDS, *URL_KEYS, '\\')) and not URL_CRED_LOOSE.search(text):
            return
        text = private_text(text)  # public material is no stored value
        json_like = text.lstrip().startswith(('{', '[', '//', '/*'))
        pairs = {'object_pairs_hook': Obj}  # every pair: a duplicated key's earlier values too
        for parse, how in ((json.loads, pairs), (jsonc, pairs), (tomllib.loads, {})) if json_like \
                else ((tomllib.loads, {}),):
            try:
                obj = parse(text, **how)
            except ValueError:  # json's and tomllib's errors are ValueErrors
                continue
            harvest_obj(obj, None, add)
            if parse is json.loads:
                return
            break
        harvest_lines(text, add)

    def claude_config(text, add):
        for sub in subtrees(json.loads(text, object_pairs_hook=Obj), {'mcpServers', 'env'}):  # every pair (Obj)
            harvest_obj(sub, None, add)

    lines, configs = (list(given(named[kind])) for kind in ('bare', 'structured'))
    own_configs = list(files(SOURCES.get('structured', [])))
    for path in dict.fromkeys(itertools.chain(files(SOURCES.get('bare', [])), lines, given((p, p) for p in extra_bare))):
        # A config of the program's own list is read in its own form alone: a key=value line is not one secret. A line
        # of the machine's list only ever adds a reading: it takes none away, and what it names is read as it says
        if path in own_configs and path not in lines:
            continue
        if os.path.basename(os.path.dirname(path)) == '.git':  # a git config: its URLs, not its lines
            collect(path, structured)
        else:
            collect(path, bare, strict=False)

    def housekeepd(text, add):
        config = tomllib.loads(text)
        for value in (config.get('tokens') or {}).values():
            add(value, 'token')
        if isinstance(config.get('ntfy_url'), str):  # a URL isn't kept whole; its last part is the topic, the secret
            add(config['ntfy_url'].rstrip('/').rsplit('/', 1)[-1], 'ntfy_url')

    for path in dict.fromkeys(configs + own_configs):
        collect(path, structured)
    for path in files(SOURCES.get('housekeepd', [])):
        collect(path, housekeepd, strict=False)

    def pi_models(text, add):  # a key and the headers only, read as pi reads them (SOURCES)
        models = pi_json(text)
        for name in ('apiKey', 'headers'):
            for sub in subtrees(models, {name}):
                harvest_obj(sub, name, add)
        for s in strings(models, ()):  # and a URL's user-info password anywhere (a provider's `baseUrl`)
            url_password(s, add)

    for path in files(SOURCES.get('pi_models', [])):
        collect(path, pi_models)
    for path in files(SOURCES.get('claude_configs', [])):
        # Not Claude Code's temporary (`.claude.json.tmp.<pid>.<hex>`), which the glob also matches: it is renamed over
        # the config at once, so it holds the config's values and is mostly gone by the read, which would name it as a
        # source not read
        if '.tmp.' not in os.path.basename(path):
            collect(path, claude_config)
    # opencode's stored API keys: static, so in `fixed` like a hand-kept secret. Its logins' access and refresh tokens
    # are not (MINTED_KEYS, hand_kept): opencode mints them again on each refresh, as it does those in its auth.json,
    # and a new one can only be in files written after it, which the incremental pass reads; in `fixed`, each refresh
    # would start a key search. The database is also a target (its conversation columns), so it is not in READ_FROM.
    for db in files(SOURCES.get('opencode_db', [])):
        found = {}  # value -> every key name it was met under, as in collect

        def add_db(v, key):
            kv = keep(v, False)
            if kv:
                found.setdefault(kv, []).append(key)
        try:
            conn = sqlite3.connect(db_uri(db), uri=True, timeout=10)
            try:
                for table, col in CRED_COLUMNS:
                    try:  # names in brackets: SQLite reads a double-quoted name it can't find as a string, so a
                        # missing column gave its own name in every row, a value stored and masked everywhere
                        rows = conn.execute(f'SELECT [{col}] FROM [{table}]').fetchall()
                    except sqlite3.OperationalError as e:
                        if not str(e).startswith(('no such table:', 'no such column:')):
                            raise  # locked, say: the database was not asked, so it is not read
                        continue  # no such table or column in this opencode version
                    for (v,) in rows:
                        if isinstance(v, str):
                            try:
                                harvest_obj(json.loads(v), col, add_db)
                            except ValueError:  # a plain cell: the value, and a URL's password in it
                                add_db(v, col)
                                url_password(v, add_db)
            finally:
                conn.close()
        except Exception as e:
            per_file.append(('opencode/credential', f'error {type(e).__name__}'))
        else:
            for v, names in found.items():
                known.setdefault(v, 'opencode/credential')
                keys.setdefault(v, names[0])
            fixed.update(hand_kept(found))
            per_file.append(('opencode/credential', len(found)))
    return known, keys, per_file, fixed


SHORT_ESCAPE = {'\t': 't', '\n': 'n', '\r': 'r', '\b': 'b', '\f': 'f', '\a': 'a', '\v': 'v', '\x1b': '[eE]'}  # JSON, C, bash
HTML_NAMED = {'"': 'quot', '&': 'amp', '<': 'lt', '>': 'gt', "'": 'apos'}

# An encoded backslash, as URL, decimal and hex HTML write one: an escape's backslash put in a URL or a page,
# so `\"` reads `%5C%22` and `\\` reads `%5C%5C`. A run of them may stand before a value's character past its first
# (token_regex): any length, since each layer of escaping doubles a run and adds one; possessive, so a run is read
# once; all of it or none, so a value's own `%` or `&` (`p%5Cw` stored as written) is tried with none.
ENCODED_BACKSLASH = r'(?:%5[cC]|&#0*92;|&#[xX]0*5[cC];)'
# Where a run may start when the value's token before it can end an encoded backslash (`C`, `c`, `;`, a backslash run):
# not right after one, or a value led by such a token (`C"...`) would read a long run once from each place inside it,
# in time quadratic in its length. No other token's text can end one, so no other run needs this. A lookbehind has one
# width, so each entity is spelled out with up to five leading zeros (decimal) or three (hex); six zeros before `92;`,
# or four before `5c;`, are read alone: no other character's entity ends so (its code would be 100,000,092 or 0x100005C
# at least, past U+10FFFF, Unicode's last).
ENCODED_RUN_START = ('(?<!%5[cC])' + ''.join('(?<!&#%s92;)' % ('0' * k) for k in range(6)) + '(?<!0{6}92;)'
                     + ''.join('(?<!&#[xX]%s5[cC];)' % ('0' * k) for k in range(4)) + '(?<!0{4}5[cC];)')
# Where an escape's letters may stand (`u0022` of `\u0022`, `n` of `\n`): right after a backslash, raw or encoded
# (.NET's `\u0022`, Go's `\u0026`, Python's `\u00e9` put in a URL or a page read `%5Cu0022`, `&#92;u0022`), read
# by the last character an encoded one ends with. Any other `C`, `c` or `;` lets the letters through too: that needs
# the value's own characters around them, and only hides more. One class compiles about as fast as the raw backslash
# alone; four lookbehinds reading each encoded form whole took 20 to 45% more compile at 2,000 values.
# A value's first token takes only a raw backslash's (its own run is in encodings), as the cut pieces' grow_back does.
ESCAPE_AFTER = r'(?<=[\\cC;])'
# Where a backslash run's encoded form may start when the value's token before it is `C`, `c`, `;` or `4`: as
# ENCODED_RUN_START, and not where the text right before is a backslash's escape (`\x5c`, `%5Cu005c`, `&#92;134`),
# which ends in those. Else a value led by `c\` would read a long run of them once from each one, in time quadratic in
# its length. Each lookbehind reads the escape whole, its backslash raw, `%5C`, or an entity's `92;` or `5c;`,
# so a value's own letters after another character (`c134\`, `,134\` as `%2C134%5C`) still match. The condition is
# on the text: a value holding a backslash and then those letters right before its own backslash (`\x5c\`, `\134\134`),
# that backslash encoded, shows.
BACKSLASH_RUN_START = (ENCODED_RUN_START + r'(?<!\\(?:x5[cC]|134))(?<!(?:%5[cC]|92;|5[cC];)(?:x5[cC]|134))'
                       + r'(?<!\\u005[cC])(?<!(?:%5[cC]|92;|5[cC];)u005[cC])')


@functools.lru_cache(maxsize=None)  # a token's pattern, built once per process, not once per trie node
def token_regex(tok, root, after=None):
    r"""One token of a known value (a character, or a run of backslashes) as it can look in text. An ASCII letter
    or digit is itself. Any other character matches every way a writer encodes a character in text:
    - itself behind any run of backslashes (the layers of JSON, repr, shell or Markdown quoting: \" \\\" \/ \' \$);
    - behind a run of backslashes, an escape: the short forms \t \n \r \b \f \a \v \e (JSON, C, bash); \uXXXX for every
      such character, two for one beyond the BMP, a lone surrogate included (HTML-safe JSON writes ASCII punctuation so,
      Python writes DEL so); \xXX and a 3-digit octal below 256 (repr, C); \UXXXXXXXX beyond the BMP (ascii()); \xXX
      and octal for each UTF-8 byte (bytes repr, bash $'...'). Hex is read in either case;
    - %XX for each UTF-8 byte, and + for a space (URL, form);
    - an HTML entity: decimal or hex with any leading zeros, and the named ones;
    - ' also as '' (SQL), '\'' and '"'"' (shell); " also as "" (CSV);
    - past the value's first token, any of these behind a run of encoded backslashes (ENCODED_BACKSLASH, from where
      ENCODED_RUN_START lets one start), and an escape's letters behind one (ESCAPE_AFTER; a root's own run in
      encodings).
    A run of backslashes in the value needs a run at least as long, raw or encoded. A raw run is possessive, and a root
    token starts only at the start of one, so a long run of backslashes costs one scan, not one per position; an
    encoded run is read once from each place ENCODED_RUN_START or BACKSLASH_RUN_START lets it start.
    `after` is the value's token before this one, None when not known (an encoded run then takes those starts)."""
    lead = r'(?<!\\)' if root else ''
    start = ENCODED_RUN_START if after is None or after in ('C', 'c', ';') or after[0] == '\\' else ''
    if tok[0] == '\\':  # a run of backslashes: each backslash encoded, or as itself; the longer form first
        n, encoded = len(tok), encodings('\\', lead)
        if root:  # exactly n encoded: a root takes no run before its forms (below)
            return '(?:%s{%d}|' % (encoded, n) + lead + r'\\{%d,}+)' % n
        # n or more: a layer doubles a run. Not possessive: `%5Cx5c` is one backslash written `\x5c` and then
        # encoded, or one encoded backslash and the value's own `x5c`, and only the value's next tokens tell which.
        run_start = BACKSLASH_RUN_START if after is None or after in ('C', 'c', ';', '4') else ''
        return '(?:' + run_start + '%s{%d,}|' % (encoded, n) + r'\\{%d,}+)' % n
    if tok.isascii() and tok.isalnum():
        return re.escape(tok)
    if root:
        # No run before a root's forms: the escape before a value is no part of it. An escape's letters need theirs
        # (`%5Cu0022` is all of `"`), so encodings gives a root that alternative, behind ENCODED_RUN_START.
        return encodings(tok, lead)
    return '(?:' + start + ENCODED_BACKSLASH + '++)?' + encodings(tok, lead)


def hexre(h):  # hex digits in either case: a letter as a class, which is cheaper to compile than (?i:...)
    return ''.join(f'[{c}{c.upper()}]' if c.isalpha() else c for c in h)


def encodings(tok, lead):
    """A character that is no ASCII letter or digit, as every writer encodes it (see token_regex); a backslash
    here is the encodings of one, not the backslash itself."""
    code, bs = ord(tok), r'(?:\\++|' + ENCODED_BACKSLASH + '++)'  # what joins the parts of one escape: raw or encoded
    utf8 = tok.encode('utf-8', 'surrogatepass')
    utf16 = tok.encode('utf-16-be', 'surrogatepass')
    escapes = [bs.join(f'u{hexre(utf16[i:i + 2].hex())}' for i in range(0, len(utf16), 2))]
    if code < 256:
        escapes += [f'x{hexre(f"{code:02x}")}', f'{code:03o}']
    if code > 0xFFFF:
        escapes.append(f'U{hexre(f"{code:08x}")}')
    if len(utf8) > 1:
        escapes += [bs.join(f'x{hexre(f"{b:02x}")}' for b in utf8), bs.join(f'{b:03o}' for b in utf8)]
    if tok in SHORT_ESCAPE:
        escapes.append(SHORT_ESCAPE[tok])
    # The longer forms before the character itself: at a value's end the first form that matches is taken, so
    # `&#38;` read as `&` left `#38;` showing. One that starts with a literal is skipped at a glance by the regex
    # engine.
    # `""` stays after `"`: first, it would take the closing quote of a JSON string the value ends (`"...\""`).
    alts = []
    if tok == '\\':  # one encoded backslash before its escape, not a run: each is one item of a run's {n}
        alts.append(lead + r'(?:\\++|' + ENCODED_BACKSLASH + ')(?:' + '|'.join(escapes) + ')')
    alts += [''.join(f'%{hexre(f"{b:02x}")}' for b in utf8), f'&#0*{code};', f'&#[xX]0*{hexre(f"{code:x}")};']
    if tok in HTML_NAMED:
        alts.append(f'&{HTML_NAMED[tok]};')
    if tok == "'":
        alts += ["''", r"'\\++''", r"""'\\*+"'\\*+"'"""]
    if tok != '\\':  # one lookbehind guards all the escapes: a position with no backslash before it fails them
        alts.append(lead + r'\\*+(?:' + re.escape(tok) + '|' + (r'(?<=\\)' if lead else ESCAPE_AFTER) + '(?:'
                    + '|'.join(escapes) + '))')
    if tok == ' ':
        alts.append(r'\+')
    if tok == '"':
        alts.append(lead + r'\\*+"\\*+"')
    if lead and tok != '\\':  # a root's escape behind encoded backslashes: no run before its other forms (token_regex)
        alts.append(ENCODED_RUN_START + ENCODED_BACKSLASH + '++(?:' + '|'.join(escapes) + ')')
    return '(?:' + '|'.join(alts) + ')'


def trie_regex(words):
    """One pattern for all words: a trie, each token as token_regex has it. Built without recursion, by a stack of
    pieces still to write, so a value of any length (a 64 KB line) or a chain of values each a prefix of the next
    builds, and each piece is written once (no string is copied into its parent's)."""
    trie = {}
    for w in words:
        node = trie
        for tok in re.findall(r'\\+|[^\\]', w):
            node = node.setdefault(tok, {})
        node[''] = True
    if not trie:
        return r'(?!x)x'

    def plain(t):
        return t.isascii() and t.isalnum()

    def joined(alts):  # the pieces of the alternatives, `|` between them
        out = []
        for i, alt in enumerate(alts):
            out += (['|'] if i else []) + alt
        return out

    def pieces(node, root, after):
        """A node's pattern as pieces: strings, and (child, False, token) for a child's pattern still to write; `after`
        is the token that leads to the node. A chain of nodes that each have one child, a letter or a digit, and end no
        word is written in one step: most of a stored value's trie is such a chain, and a step per node cost about a
        third of the hook's compile at 2,000 values."""
        chain = []
        while not root and len(node) == 1 and '' not in node:
            (t, child), = node.items()
            if not plain(t):
                break
            chain.append(t)  # a letter or digit is itself (token_regex)
            node, after = child, t
        if chain:
            return [''.join(chain)] + pieces(node, False, after)
        toks = sorted(k for k in node if k)
        if not toks:
            return []
        alts = [[token_regex(t, root, after), (node[t], False, t)] for t in toks]
        if root and any(not plain(t) for t in toks):
            # A root whose pattern starts with a lookbehind or a group is tried at every position, which costs ten
            # times the scan of a literal root. So the letter and digit roots stay literal alternatives, and each
            # other root sits behind a lookahead of the characters it can start with: a backslash (a run before the
            # character, or an escape), % and & (URL, HTML), + (a space) and the character itself. One lookahead of
            # all of them guards the lot, so the roots are tried only where one can match.
            def first(t):
                return {'\\', '%', '&'} | ({t[0]} if t[0] != '\\' else set()) | ({'+'} if t == ' ' else set())
            look = lambda cs: '(?=[' + ''.join(re.escape(c) for c in sorted(cs)) + '])'  # noqa: E731
            other = [[look(first(t))] + a for t, a in zip(toks, alts) if not plain(t)]
            allfirst = set().union(*(first(t) for t in toks if not plain(t)))
            alts = [a for t, a in zip(toks, alts) if plain(t)] + [[look(allfirst), '(?:'] + joined(other) + [')']]
        body = alts[0] if len(alts) == 1 else ['(?:'] + joined(alts) + [')']
        return ['(?:'] + body + [')?'] if '' in node else body

    out, todo = [], [(trie, True, None)]
    while todo:
        item = todo.pop()
        if isinstance(item, str):
            out.append(item)
        else:
            todo += reversed(pieces(*item))
    return ''.join(out)


ESCAPED = {}  # known value -> its own compiled regex, made when a hit is no value as written
LETTERS_DIGITS = re.compile(r'[A-Za-z0-9]+')


@functools.lru_cache(maxsize=None)  # one per known value
def literal_run(v):
    """v's longest run of letters and digits ('' when it has none): token_regex writes a letter or a digit as itself,
    so every encoded form of v holds it as it is."""
    return max(LETTERS_DIGITS.findall(v), key=len, default='')


@functools.lru_cache(maxsize=None)  # one per form of a value that a text holds; compile_rules() empties it
def known_value(hit):
    """The known value a hit of the `known` rule stands for: the text itself, or, when it carries escapes or is base64, the
    longest value whose escaped form, or one of its cores', the whole text is. Only one whose literal_run the hit holds can
    be it: each other value's own pattern compiled to be tried too took about 90 ms for a hit at 2,000 values."""
    if hit in KNOWN:
        return hit
    best = value = ''
    for v in KNOWN:
        for w in (v, *cores(v)):
            if len(best) < len(w) <= len(hit) and literal_run(w) in hit:
                rx = ESCAPED.get(w) or ESCAPED.setdefault(w, re.compile(trie_regex([w])))
                if rx.fullmatch(hit):
                    best, value = w, v
    return value

# ---------------------------------------------------------------- cut pieces -----------------------------------
# A piece of a stored value that another program's cut left (head -c, a tool's output cap, diff -y's 61 columns,
# cut -c1-100 of a journal line): its first or last PIECE_MIN or more characters, where the run of token characters
# around them ends. 8: the floor a whole value read from a key file needs (keep()), since a shorter piece gives away
# less than a whole value we already let through.
PIECE_MIN = 8
# Only values that look like a key have pieces: a value a token rule matches whole (the formats the rules know, which
# include dotted ones, SendGrid `SG.`, JWTs `eyJ`, Google `ya29.` and `AQ.`, Telegram's and FCM's `:`, Azure's `~`,
# password hashes' `$`, X's bearer token's `%`, and a private key stored on one line; whatever their runs, so a short
# AIza or glpat- key with a separator every few characters has pieces), or 16 or more characters of A-Za-z0-9+/_=.~-
# with a run of 12 or more letters and digits holding both. 16: under the shortest key format the rules know (an AWS key
# id's 20; on 56 ordinary names a floor anywhere from 8 to 16 changed nothing). The trade, measured: a floor of 12 (the
# run's own length) also gives pieces to 88-92% of 12-15-character random passwords, but makes `postgresql16` key-shaped
# (so that `postgres` is hidden) and 884 of 44,648 words of ordinary text against 516; a floor of 20 drops the 95% of
# 16-19-character random tokens that have pieces at 16. A cut of a 12-15-character stored value is rare, so 16 stays.
# The run keeps a uuid4's last group and most random tokens (a `-`, `_`, `+` or `/` breaks a run: of random base64url
# tokens 18% have no pieces at 20 characters, 10% at 24, 3% at 32, 1% at 40, 0.05% at 64; of base62 3% at 20, those with
# no digit; of hex none), and no model id, region, project id or path tried has one except `postgresql16`. The dot is a
# key character (Discord bot tokens, HashiCorp Vault `hvs.` and `s.`, Doppler `dp.st.`, kubeadm, Mapbox `sk.`,
# Cloudflare `v1.0-` tokens hold dots and no token rule knows them: without it a cut of a stored one showed its body),
# unless the value holds a name's end (NAME_END): a dot and 1 to 18 letters, then the end, a trailing dot (an FQDN as
# `dig` writes it) or a `/` (a host and then a path, `github.com/org/repo...`). Every hostname and letters-only file
# extension has one (`.com`, `.internal`, `.onion`, `.gz`, `.pub`), and a stored host with pieces hid its domain
# (`example.com` in about 2% of the files tried; `github.com`, before a path, in 1%). 18: the longest letters-only
# top-level domain in the IANA root zone (`travelersinsurance`, `northwesternmutual`), so a token whose last part is
# letters only and longer (Discord's 27, Mapbox's and a JWE's 22) keeps its pieces. An internationalised label ends a
# name too: `xn--` and 1 to 59 letters, digits and dashes (punycode labels start `xn--`, and a DNS label is at most 63
# characters), so `.xn--p1ai` (.рф) and `.xn--fiqs8s` (.中国) are names. A host under a private suffix of 19 or more
# letters that holds a 12-character run gets pieces and can hide its start: accepted. Of 20,000 made-up tokens each,
# those with no pieces: Discord 0.16%, Mapbox 0.10%, a JWE none, Vault `s.` 1.5% and kubeadm 0.5% (all for want of a
# 12-character run). The tilde is a key character too (Azure Entra client secrets hold it; their token rule gives every
# one pieces). A human password, a label or a plain word in a key file has no pieces.
KEY_SHAPE = re.compile(r'[A-Za-z0-9+/_=.~-]{16,}')
NAME_END = re.compile(r'\.(?:[A-Za-z]{1,18}|xn--[A-Za-z0-9-]{1,59})(?:/|\.?\Z)')
KEY_RUN = re.compile(r'[A-Za-z0-9]{12,}')
TOKEN_CHAR = re.compile(r'[A-Za-z0-9+/_\-]')  # what a piece's run of token characters ends at: anything else
# ...and a line break or tab as JSON or a repr writes it (`\n`, `\r`, `\t`), before a tail piece: its letter is a token
# character, so a cut that starts a line inside a JSON string (a CLI's `--json`, `jq`, a `.jsonl` log, `print(repr(out))`)
# showed (99 in 100 tail cuts of made-up stored tokens). The mirror of after_not; a head piece already ends at the
# backslash.
JSON_BREAK = re.compile(r'\\[nrt]')
# How far back grow_back looks for the encoded character before a piece: its form behind the backslashes of JSON layers.
# PHP-style `\/` at four layers is 15 backslashes and the slash (a layer doubles them and adds one): 16 characters;
# `\u002b` behind 8 is 13. Four layers is the deepest any tool prints (a fifth is not found); 24 is half as much again.
# One layer alone is at most 6 for the characters a cuttable value holds (`\u002b`, `&#x2b;`).
BACK_WINDOW = 24
# The longest remnant a cut can leave of one encoded character: the letters and digits after its `%` or backslash. A
# cuttable value is ASCII (KEY_SHAPE, and the token rules' formats), and the longest form of its characters is `\u002b`
# (`u002b`, 5; `%2B`, `\x2b` and octal are shorter; an entity holds `&#` and `;`, which end a run of token characters).
# The walk back over a run of token characters stops one past it, so a long run costs REMNANT_MAX + 1 steps, not the run
# (a 101 KB run took 56 s with the whole walk). A test computes it from the encodings.
REMNANT_MAX = 5


# A vendor key's public header (`sk-ant-api03-`, `sk-proj-`, `github_pat_`...): a closed list, PUBLIC_HEADERS, each
# header named under the token rule it belongs to. Every key of the format starts with it, so it is no secret: a head
# piece must hold PIECE_MIN characters past it, or a scrubber's own rule and test lines (`'sk-or-v1-['`) read as a cut
# key. A list and not a pattern: a pattern over lower-case words (`[a-z]+(?:[-_][a-z0-9]+)*[-_]`) took
# the first characters of random base64url tokens (2.1%, an 8-character cut showed 8 characters of 1.7% of them) and
# all of a token over [a-z0-9_-] (a cut showed up to 39 of 40), and Slack's team and user ids; a header that is not
# listed is not public (SK_VENDOR's start apart), so its cut is hidden from 8 characters, the safe side. One header is
# not fixed: a Telegram bot token's `<digits>:` is the bot's id, which every chat sees (`from.id`, getMe's
# `"id":7123456789`), so it is public too.
# A password hash's parameter head is public too: the algorithm, version and costs, the same in every hash a system
# writes (`$argon2id$v=19$m=65536,t=3,p=4$`, bcrypt's `$2b$12$`, sha-crypt's `$6$rounds=656000$`, yescrypt's `$y$j9T$`),
# so a doc quoting the parameters is no cut piece and a stored hash's pieces start at its salt. Each form of the
# password-hash rule names its head as a group, so the head is read from the rule's own match (one copy).
# A private key's armour is public too, the same in every key of its kind. For a value that holds a private key (one
# stored as an `.env` line, `\n`-joined, or beside another PEM block, see pem_value), everything before its body (the
# BEGIN line and the break after it) is its head and everything after it (the END line, the breaks around it, and any
# block that follows) its tail (public_tail), so a head or tail piece must reach PIECE_MIN characters into the body, and
# a text naming the armour alone (`grep -l "-----BEGIN PRIVATE KEY-----"`, PEM_HEAD's own text) keeps it.
# Breaks: a space, or `\n` or `\r\n` behind any backslashes; a real newline too, though keep() refuses a value with one.
PEM_BREAKS = r'(?:\\+[rn]|\s)*'


@functools.lru_cache(maxsize=None)  # one per known value
def pem_value(v):
    """Whether v holds a private key with its armour: a BEGIN line and a private-key rule's match. A key alone, or one
    stored on one line with another PEM block (`openssl ecparam -genkey`'s EC PARAMETERS before it, a certificate before
    or after it): everything outside the key's body is public (public_len, public_tail). The BEGIN line is asked for
    because a headless match (STRICT, ALONE) has none for public_len to measure from."""
    return re.search(PEM_HEAD, v) is not None and any(re.search(p, v) for n, p in TOKEN_RULES if n == 'private-key')


# An SSH key's blob starts with its key type: a 4-byte length, then the name (RFC 4251's string), then for most types
# bytes that every key of the type has (SSH_HEADER_REST). That header's base64 is the same in every key of the type, so
# it is public too: a head piece must run PIECE_MIN past the longest start of the value that ends one (ssh_head), and a
# tail piece PIECE_MIN before the longest end that starts one (ssh_tail) and past the longest start of its own that ends
# one (piece_spans). Without it, ssh-keygen's default RSA key (3072 bits), stored line by line, hid 14 characters of
# every other RSA-3072 public key: its 9th body line ends `...AAAAB3NzaC1yc2`, the start of its private section's
# `ssh-rsa`. And an OpenSSH P-256 key's 4th body line holds, from its 3rd character, its private section's copy of the
# blob on a `.pub` line's alignment: a scrubber that stores a key line's `/`-parts too has a tail piece of the part up
# to a `/` at the blob's 55th character (1 key in 64) that would hide the first 54 characters of 1 in 16 other P-256
# public keys, were a header its name alone or a tail piece's own start not counted. Such a start or end counts from
# PIECE_MIN (8) characters: a shorter header part can't make a piece alone, so it never hides other keys' public
# material, and counted, a chance match would let a cut show up to 6 more characters: a line starts with 1, 2 or 3
# characters that end a header's base64 by chance on 22%, 1.1% and 0.01% of lines, and with more only where a P-256
# key's 6th body line starts with its point's last 4 bits and its scalar's length, 6 characters on 10 of 200 keys: 2 of
# the 16 values of those bits, with a 32-byte scalar, 1 key in 16 (over every body line of 200 keys of each of 23 types;
# the 2-character figure over 25 types, 2.5-4.3% of OpenSSH RSA lines, 1.4% of RSA-512's and 0-0.6% of the rest). A real
# header split by the wrap is 12 to 47 characters at the end of an OpenSSH line, or 4 to 6 at the end of an RSA-3072 or
# P-521 key's line, and 12 to 40 at its start, or 6 at the start of a P-521 key's 6th body line (its point's length and
# form byte); one under PIECE_MIN is not counted.
SSH_HEADER_NAMES = (b'ssh-rsa', b'ssh-dss', b'ssh-ed25519', b'ssh-ed448', b'ecdsa-sha2-nistp256', b'ecdsa-sha2-nistp384',
                    b'ecdsa-sha2-nistp521', b'sk-ssh-ed25519@openssh.com', b'sk-ecdsa-sha2-nistp256@openssh.com')
# What every key of the type has right after its name: for ECDSA the curve's string, then the
# point's length and form byte, uncompressed: 0x04 then x and y of 32, 48 or 66 bytes, 65, 97 or 133 in all (RFC 5656
# 3.1 allows a compressed point too, but OpenSSH reads no other form: get_ec in its sshbuf-getput-crypto.c; a compressed
# key from another program counts no header where a value or a piece starts, the safe side); for EdDSA the key's
# length (RFC 8709 4: 32 bytes for Ed25519, 57 for Ed448); the -sk types' blobs start the same (PROTOCOL.u2f). RSA's
# exponent and DSA's p come next and can differ, so those names stand alone.
SSH_HEADER_REST = {
    b'ssh-ed25519': b'\0\0\0\x20', b'sk-ssh-ed25519@openssh.com': b'\0\0\0\x20', b'ssh-ed448': b'\0\0\0\x39',
    b'ecdsa-sha2-nistp256': b'\0\0\0\x08nistp256\0\0\0\x41\x04',
    b'sk-ecdsa-sha2-nistp256@openssh.com': b'\0\0\0\x08nistp256\0\0\0\x41\x04',
    b'ecdsa-sha2-nistp384': b'\0\0\0\x08nistp384\0\0\0\x61\x04',
    b'ecdsa-sha2-nistp521': b'\0\0\0\x08nistp521\0\0\0\x85\x04'}


def b64_cores(data):
    """data's base64 at each of the three byte alignments base64 can put it at (3 bytes are 4 characters), kept to the
    characters its own bytes decide: a character holds 6 bits, so after k bytes data's whole characters run from index
    ceil(8k / 6) to floor((8k + 8 * its length) / 6)."""
    return {binascii.b2a_base64(bytes(k) + data, newline=False).decode()[-(-8 * k // 6):(8 * k + 8 * len(data)) // 6]
            for k in range(3)}


CORE_FLOOR = 16  # KEY_SHAPE's floor: the program takes a shorter value for a password. Cores of 16 have 20 characters or more
CORE_STEP = 20 - PIECE_MIN + 1  # so of the windows of PIECE_MIN characters at every 13th place of a text one lies in any core


@functools.lru_cache(maxsize=None)  # one per known value
def cores(v):
    """A known value as the text it is in base64, whatever stands around it (b64_cores), and in base64url, which differs for
    few values (in ASCII text only a `>`, a `?` or a `~` makes a `+` or a `/`); none for one under CORE_FLOOR."""
    found = b64_cores(v.encode('utf-8', 'surrogatepass')) if len(v) >= CORE_FLOOR else set()
    return found | {c.translate({ord('+'): '-', ord('/'): '_'}) for c in found}


SSH_HEADER_B64 = tuple(sorted(set().union(*(
    b64_cores(len(n).to_bytes(4, 'big') + n + SSH_HEADER_REST.get(n, b'')) for n in SSH_HEADER_NAMES))))


def ssh_head(v):
    """The length of v's longest start that ends a key-type header's base64 (SSH_HEADER_B64), from PIECE_MIN; else 0.
    Only a header that holds v's first PIECE_MIN characters can end such a start, so only those are tried: asked of
    every tail piece a text holds, trying each header at every length made the redaction of a `cat` of 308 throwaway key
    files take 1.8 s, not 1.0 s."""
    return max((n for h in SSH_HEADER_B64 if v[:PIECE_MIN] in h for n in range(PIECE_MIN, min(len(h), len(v)) + 1)
                if h.endswith(v[:n])), default=0)


def ssh_tail(v):
    """The length of v's longest end that starts a key-type header's base64 (SSH_HEADER_B64), from PIECE_MIN; else 0."""
    return max((n for h in SSH_HEADER_B64 for n in range(PIECE_MIN, min(len(h), len(v)) + 1) if h.startswith(v[-n:])),
               default=0)


# A stored value's leading run of 20 or more `A`s is public too, whatever follows: base64 of 15 or more
# zero bytes, and the head of every X app bearer token (21 in X's documented example), as the harvests store one:
# whole, decoded (`%2B` as `+`), or its first run of letters and digits. Without it, each of those hid any run of 21
# `A`s in other text (an SSH key's base64, a dump of zero bytes). 20: the X rule's run, 15 zero bytes.
A_RUN = re.compile(r'A{20,}+')


@functools.lru_cache(maxsize=None)  # one per known value
def public_len(v):
    """How many of v's first characters are public: a Telegram bot's id, a password hash's parameters (a label before
    them too), a private key's armour before its body, a JWT's header, which names its algorithm, a vendor's header
    (PUBLIC_HEADER_LIST), an SSH key-type header's base64 (ssh_head), or a run of 20 or more `A`s (A_RUN), whichever is
    longest. A head piece must hold PIECE_MIN characters past it."""
    if re.fullmatch(dict(TOKEN_RULES)['telegram-bot-token'], v):
        n = v.index(':') + 1
    elif hashed := re.fullmatch(dict(TOKEN_RULES)['password-hash'], v):
        n = hashed.end(hashed.lastgroup)
    elif pem_value(v):
        n = re.search(PEM_HEAD + PEM_BREAKS, v).end()
    elif re.fullmatch(dict(TOKEN_RULES)['jwt'], v):
        n = v.index('.') + 1
    else:
        n = next((len(h) for h in PUBLIC_HEADER_LIST if v.startswith(h)), 0)
    a_run = A_RUN.match(v)
    return max(n, ssh_head(v), a_run.end() if a_run else 0)


# A key that starts `sk-`, a lower-case word and a dash names its vendor or product there, as servers with an
# OpenAI-style API write theirs: the vendor's docs print that start, and nothing in it is random, so there is no list.
# That start alone is no cut piece; one character more is, whole (past a header of PUBLIC_HEADERS a piece needs
# PIECE_MIN characters, which here would show up to 7 random ones). Only the first word, and only after `sk-`: a wider
# pattern reads the first characters of random keys as words. The miss: `sk-` and then random base64url starts with 4 or
# more lower-case letters and a dash once in 1,400, and a cut of 8 or more characters up to that dash shows them.
SK_VENDOR = re.compile(r'sk-[a-z]+-')


def vendor_len(v):
    """The length of v's start that names its vendor (SK_VENDOR); else 0."""
    m = SK_VENDOR.match(v)
    return m.end() if m else 0


def pem_breaks_before(v, at, floor):
    """Where the run of PEM_BREAKS that ends at `at` in v starts, not before floor: read back a break at a time (a
    space or line break, or `n` or `r` behind backslashes). A search for PEM_BREAKS + PEM_TAIL tried each place in a
    long run of breaks and read it to its end: 37 s for a one-line key with 65,536 spaces in it, 41 s with `\\n`
    escapes; read back, a few milliseconds. The same start as that search on 1,000,000 random texts after a BEGIN
    (441,473 with an END)."""
    while at > floor:
        if v[at - 1].isspace():  # \s: the same characters (every code point checked)
            at -= 1
        elif v[at - 1] in 'nr' and at - 2 >= floor and v[at - 2] == '\\':
            at -= 2
            while at > floor and v[at - 1] == '\\':
                at -= 1
        else:
            break
    return at


@functools.lru_cache(maxsize=None)  # one per known value
def public_tail(v):
    """How many of v's last characters are public: from a private key's last END line, with the breaks before it, to
    the end of v (a certificate stored after the key too), or an SSH key-type header's base64 (ssh_tail), whichever is
    longer; 0 for any other value. A tail piece must hold PIECE_MIN characters before it. The last END, not the first: a
    value holding two keys keeps the second key's body private, so a tail cut of it is hidden. The breaks before it are
    those after the END line before it, or after the BEGIN line."""
    head = re.search(PEM_HEAD, v) if pem_value(v) else None
    floor, last = (head.end(), None) if head else (0, None)
    for m in re.compile(PEM_TAIL).finditer(v, floor) if head else ():
        floor, last = last.end() if last else floor, m
    return max(len(v) - pem_breaks_before(v, last.start(), floor) if last else 0, ssh_tail(v))


def key_shaped(v):
    """Whether a known value has cut pieces: it is of key shape, does not end as a hostname or a file name does, has a
    run of letters and digits holding both (see KEY_SHAPE), and is no NAME=value line (named); or a token rule matches
    it whole (it may hold characters KEY_SHAPE refuses, the `.` and `:` of dotted and Telegram keys, the line breaks of
    a one-line private key), asked last, as each costs a compile."""
    return (KEY_SHAPE.fullmatch(v) is not None and not NAME_END.search(v) and not named(v)
            and any(mixed(r) for r in KEY_RUN.findall(v))
            or any(rx.fullmatch(v) for rx in filter(None, (rule.on(v, v) for rule in TOKEN_TESTS))) or pem_value(v))


def named(v):
    """Whether a value is a NAME=value line, as a bare key file's line is stored whole: `=` inside (padding at the end is
    none), and the part before the first is a name, with no run of letters and digits holding both (`DB_PASSWORD`,
    `api-key`). Its head piece would be the name, hidden wherever text names it. A token with `=` inside has such a run
    before it (Atlassian's `ATATT3...=<8 hex>`; all 7 of 7 head cuts of a stored one showed when any `=` counted)."""
    body = v.rstrip('=')
    return '=' in body and not any(mixed(r) for r in KEY_RUN.findall(body[:body.index('=')]))


def piece_rule(known):
    """The cut-piece matcher for the key-shaped known values, or None: one pattern for every value's first PIECE_MIN
    characters and one for its last, and the values by their raw head and tail."""
    cuttable = sorted(v for v in known if key_shaped(v))
    if not cuttable:
        return None
    by_head, by_tail = {}, {}
    for v in cuttable:
        by_head.setdefault(v[:PIECE_MIN], []).append(v)
        by_tail.setdefault(v[-PIECE_MIN:], []).append(v)
    return trie_regex(by_head), trie_regex(by_tail), cuttable, by_head, by_tail


@functools.lru_cache(maxsize=None)  # one per character of a known value
def char_at(c, first=False):
    """Token c of a known value (a character, or a run of backslashes) in any encoding: a pattern to match at a place,
    and one that ends where a search ends, for growing a piece backward. first: the value's first token, read as the
    known rule's root reads it, so a piece grown back over all of a value is one the known rule finds (a piece after
    `;x2d` is no `-` the rule would hide)."""
    tok = token_regex(c, first)
    return re.compile(tok), re.compile('(?:%s)\\Z' % tok)


@functools.lru_cache(maxsize=None)
def anchor(word):
    return re.compile(trie_regex([word]))


BS_RUN = re.compile(r'\\+')


def grow(s, at, v, n):
    """Where the piece of v whose first n characters end at `at` ends, and its length: one token at a time, a character
    or a run of backslashes, as trie_regex reads a value (a run's pattern takes the text's whole run, so a run read one
    backslash at a time stopped at its second: a key stored with `\\\\n` breaks showed under a cut)."""
    while n < len(v):
        tok = BS_RUN.match(v, n).group() if v[n] == '\\' else v[n]
        m = char_at(tok)[0].match(s, at)
        if not m:
            break
        at, n = m.end(), n + len(tok)
    return at, n


def grow_back(s, at, v, n):
    """Where the piece of v whose last n characters start at `at` starts, and its length: one token at a time."""
    while n < len(v):
        e = i = len(v) - n
        i -= 1
        while i > 0 and v[i] == v[i - 1] == '\\':
            i -= 1
        tok = v[i:e]
        m = char_at(tok, i == 0)[1].search(s, max(0, at - BACK_WINDOW), at)
        if not m:
            break
        at, n = m.start(), n + len(tok)
    return at, n


@functools.lru_cache(maxsize=None)
def remnants(c):
    r"""The letters and digits another program's cut can leave of the encoded forms of c (an ASCII character: a
    cuttable value is): %XX, \uXXXX, \xXX and octal, each one's suffixes after its % or backslash, in lower case."""
    o = ord(c)
    forms = ['%02x' % o, 'u%04x' % o, 'x%02x' % o, '%03o' % o]
    return frozenset(f[i:] for f in forms for i in range(len(f)))


def after_remnant(s, start, c):
    r"""start, or where the run of token characters before it starts when that run is what a cut left of character
    c encoded (2B of %2B, u002B of \u002B): a tail cut inside the character before it is still a tail. The walk
    stops one character past REMNANT_MAX: a longer run is no remnant."""
    run, floor = start, max(0, start - REMNANT_MAX - 1)
    while run > floor and TOKEN_CHAR.match(s[run - 1]):
        run -= 1
    return run if run < start and s[run:start].lower() in remnants(c) else start


def overlapping(rx, s):
    """Every match of rx in s, overlapping ones too: one value's first or last PIECE_MIN characters can sit inside
    another's (two keys that share a run), and finditer would skip the second."""
    m = rx.search(s)
    while m:
        yield m
        m = rx.search(s, m.start() + 1)


def piece_spans(s, pieces):
    """(start, end, value) of each cut piece of a value in s: its first PIECE_MIN or more characters where the run
    of token characters in s ends after them, or its last where that run starts before them (a cut leaves one at
    `...`, `)`, a space, a newline or tab as written or as JSON escapes it, the text's edge), as any writer encodes
    them. Each value's first or last PIECE_MIN characters are found with one pattern, then the piece grows as far as the
    value goes on: a whole value is the known rule's."""
    heads, tails, values, by_head, by_tail = pieces
    spans = []
    for m in overlapping(heads, s):
        for v in by_head.get(m.group()) or [v for v in values if anchor(v[:PIECE_MIN]).fullmatch(m.group())]:
            end, n = grow(s, m.end(), v, PIECE_MIN)
            if (public_len(v) + PIECE_MIN <= n < len(v) and n > vendor_len(v)
                    and (end == len(s) or not TOKEN_CHAR.match(s[end]))):
                spans.append((m.start(), end, v))
    for m in overlapping(tails, s):
        for v in by_tail.get(m.group()) or [v for v in values if anchor(v[-PIECE_MIN:]).fullmatch(m.group())]:
            start, n = grow_back(s, m.start(), v, PIECE_MIN)
            # a tail piece's own start is public as a value's start is when it ends an SSH key-type header
            if public_tail(v) + ssh_head(v[-n:]) + PIECE_MIN <= n < len(v):
                start = after_remnant(s, start, v[-n - 1])
                if start == 0 or not TOKEN_CHAR.match(s[start - 1]) or JSON_BREAK.fullmatch(s, max(0, start - 2), start):
                    spans.append((start, m.end(), v))
    return spans

# ---------------------------------------------------------------- patterns -------------------------------------
def after_not(chars):
    """A boundary: not right after one of chars, nor right after a JSON escape (\\n, \\r, \\t), whose letter would
    otherwise count as one: in a JSON-escaped tool result a token follows a newline as `\\nhf_...`."""
    return r'(?:(?<![' + chars + r'])|(?<=\\[nrt]))'


VC = r'''[^\s"'\\`,;()\[\]{}<>|&\x00]'''                  # a value char: stops at quotes, escapes and code punctuation
VAL = rf'''(?!{SCHEME})(?![$<*%./~=:]){VC}{{8,}}+'''
# Right after VAL's group: a name before `(` is a call, no value, and raw_hits drops a match that has this group. Refused in
# the pattern itself, each of many names in one run read on to the `(` and failed there.
CALL = r'(\()?'
SEP = r'''(?:\\*["'])?[ \t]*(?:=>|:=|[:=])[ \t]*(?:\\*["'])?'''
# The letters that one of the words can start with, looked at first (the long s is an `s` to a case-blind pattern): a place that
# none can start at then costs one test, which takes a quarter off a scan
KEYWORD = (r'''(?=[aAcCpPsS\u017ftT])(?:''' + after_not(r'A-Za-z') + r'''(?<!--- )(?i:pass|pwd|pw)|(?i:password|passwd|passphrase|secret|token|api[_\-]?key|'''
           r'''apikey|access[_\-]?key|secret[_\-]?key|private[_\-]?key|auth[_\-]?key|authkey|credential|cookie))s?''')
QUOTED_KEY = KEYWORD + r'''["']?[ \t]*(?:=>|:=|[:=])[ \t]*'''  # then a value in quotes, taken whole
PEM_HEAD = r'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----'
PEM_TAIL = r'-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----'
# ---- the private-key rule: one rule, and its mirror on the reversed text ----
# A key is a chain: a start, then body lines (steps), each within a gap of the one before, then an end. In words:
# - a start: a head (BEGIN line) and the first body line's start; a head with its END line within a gap and a base64
#   run with both cases between them (CLOSED); or, with no head, the bytes every DER or OpenSSH private key starts with
#   (STRICT, which needs one more body line: OpenSSH's first line alone is public), or a key alone on its line (ALONE:
#   a DER start, or OpenSSH's magic in a run longer than its first line; `base64 -w0` of a key, an env value, a one-line
#   key cut short);
# - steps: a whole plain line of base64 right after one or two line breaks (PLAIN), or a run of PEM_RUN within a gap;
# - an end, optional: the END line, the end of the text or a cut END line within a gap; a journal entry's MESSAGE run;
#   the key's short last line (LAST_LINE); or the piece that starts the next line (NEXT: a line cut by `head -c`).
# The mirror (MIRROR) is the same chain read backwards from an END line, on the text reversed, so a key with no BEGIN
# line (`tail -n 10`, `tail -c 300` of a key file) is hidden from its END line up. Every loop is possessive, so a long
# chain keeps no backtracking frame per line.
B64C = r'[A-Za-z0-9+/]'  # a base64 character
BOTH = r'(?=[A-Za-z0-9+/]*?[a-z])(?=[A-Za-z0-9+/]*?[A-Z])'  # the run ahead holds both cases, as every key line does
# Where a start may begin: no base64 character before it, or a JSON escape's letter (a key in a JSON string)
EDGE = r'(?:(?<![A-Za-z0-9+/])|(?<=\\[nrt]))'
PGP_HEAD = r'-----BEGIN PGP PRIVATE KEY BLOCK-----'
TAIL_R = r'-----(?:KCOLB )?YEK ETAVIRP(?: [A-Z0-9]+)* DNE-----'  # PEM_TAIL reversed, for the mirror
# An encrypted traditional PEM's cipher and IV header. Possessive: with a digit given back at a time, each try searched the
# gaps after it again
DEK_INFO = r'DEK-Info:[ \t]*[A-Za-z0-9-]+,[0-9A-Fa-f]++'
# A first body line's start after a head: OpenSSH's `b3Bl` or DER's SEQUENCE `M[A-P]`, then base64 with both cases. 8
# characters in all: PIECE_MIN, the shortest piece that counts anywhere; a cut under 8 shows at most 7
# characters, public header or at most 4 characters of ciphertext.
FIRST = EDGE + r'\+?(?:b3Bl|M[A-P])' + BOTH + B64C + '{6,}+'
FIRST_PGP = EDGE + r'\+?[lx]' + BOTH + B64C + '{7,}+'  # GnuPG's first line after its head: `l` or `x`, 8 in all
# The base64 every DER private key starts with, at alignment 0 (derived and checked on 200 keys of each type): a
# SEQUENCE, then the version INTEGER 0 or 1 in each length form (PKCS#1, PKCS#8, SEC1); or a SEQUENCE then the PKCS#5
# (1.2.840.113549.1.5) or PKCS#12-PBE (1.2.840.113549.1.12.1) OID to the end of its arc, for encrypted PKCS#8; and the
# short forms for encrypted keys under 256 bytes: PBES with a one-byte length (`30 81 xx`), PKCS#12-PBE in the same
# form, and PKCS#12-PBE under 128 bytes (`30 LL`)
DER = ('M[A-P][AEIMQUYcgkosw048]CAQ[A-H]|MI[E-H]' + B64C + 'AgE[AB]|MI[I-L]' + B64C + B64C + '[AQgw]IBA[A-f]|MI[I-L]'
       + B64C + B64C + '[DTjz][A-D]' + B64C + 'Bg[ko]qhkiG9w0B(?:BQ|DAE)'
       + '|MI[GH]' + B64C + 'M' + B64C + B64C + 'GC(?:SqGSIb3DQEF|iqGSIb3DQEM)|M[A-H]' + B64C + 'w' + B64C
       + 'AYKKoZIhvcNAQwB')
MAGIC = 'b3BlbnNzaC1r' + 'ZXktdjEA'  # OpenSSH's magic, `openssh-key-v1` and its NUL: every OpenSSH key's body starts so
# A headless start: OpenSSH's magic or a DER start, then the rest of its run
STRICT = EDGE + r'\+?' + '(?:' + MAGIC + '|' + DER + ')' + B64C + '*+'
# A key standing alone on its line, with no second line:
# - a DER start and 8 more characters (PIECE_MIN, as FIRST's 8). Measured against floors of 64, 48, 32, 24
#   and 16: it takes every one-line DER key (2,684 of 2,684), no public material, no random run (200,000 of 80
#   characters), and in headless cuts it leaves only RSA's DER header and public modulus (13 characters at most) where
#   a floor of 24 left up to 14 private characters of EC and Ed keys;
# - OpenSSH's magic at the start of a run of 71 or more: one more than the 70 columns OpenSSH wraps a key's
#   body at. A wrapped key's first line alone is public (the format's name, cipher, KDF and the public key's start) and
#   stays; a run of 71 or more is no wrapped first line but the body joined (`sed '1d;$d' key | tr -d '\n'`).
ALONE = (EDGE + r'\+?(?:(?:' + DER + ')' + B64C + '{8,}+|(?=' + B64C + '{71})(?:' + MAGIC + ')' + B64C
         + '++)={0,2}+')
# journalctl -o json, json-pretty, json-seq, json-sse, verbose and export: a key's next line is the next entry's
# MESSAGE, a whole entry of other fields away
MESSAGE = r'MESSAGE(?:\\*"[ \t]*:[ \t]*\\*"|=)'
LINE_BREAK = r'(?:\r?\n|\\+r\\+n|\\+[rn])'  # a line break, raw or escaped (JSON, JSON in JSON)


def body_run(floor):
    """A key's body line: a run of `floor` or more base64 characters holding both cases, not the tail of a longer run.
    Both cases: hex ids, sha256 sums and overlay2 paths are one case; every key line has both."""
    return r'(?<![A-Za-z0-9+/])' + BOTH + B64C + '{%d,}' % floor


# 48: the shortest body line after the first, the narrowest width a common tool leaves of a key line behind
# a prefix: `diff -y` 61, a journal's `cut -c1-100` 51 to 56, a fold or a quote 56. A floor of 40 chained runs through
# a busy journal and hid 36 KB of ordinary text.
PEM_RUN = body_run(48)
# A cut piece of a body line, or a key's short last line: 1 to 47 base64 characters, PEM_RUN's 48 less one. A longer
# line with both cases is a step by itself, and a longer one with one case (a 64-digit hash, a hex dump's line) is no
# key line: without the bound NEXT would take such a line after a key with no END line, and the mirror one above a
# key's tail.
PIECE = B64C + '{1,%d}+' % (48 - 1)
# The furthest apart two body lines can be, and the furthest the END line can be from the last one. It covers the short
# journal and log formats: the widest gap measured in them is 743 characters (a head to its first line in an encrypted
# traditional PEM, its two headers and blank line, under delta's line numbers and 24-bit colour, JSON-escaped twice),
# and journal prefixes reach 64 (one long journal). 1024 leaves a third over that. A longer reach hides more ordinary
# text: at 8192 a key with no END line hid the rest of its text in 138 of 150 samples.
PEM_REACH = 1024
# The journal gap's reach (journalctl's JSON, verbose and export forms). A key's next line is up to three entries away:
# after a head come header lines (`Proc-Type`, `DEK-Info`, a blank line; OpenPGP's blank line), each its own entry, so
# the gap is the tail of one entry, a whole entry and the head of the next; and each JSON layer lengthens every entry (a
# transcript stores a tool result in one). The longest such gap measured is 9,616 characters (a DEK-encrypted key's head
# over three `-o json-pretty` entries inside two JSON layers, the worst of every placement in one long journal; 7,728 in
# a sample of it: the worst grew 24% from the one to the other). 12,288 is 28% above it, and the smallest of the reaches
# measured (4,096, 5,120, 6,144, 7,168, 8,192, 10,240, 12,288, 16,384, 32,768) that leaves that much; 10,240 is 6%
# above. It counts only when it ends at a MESSAGE field. (A reach of 4,096 covers one entry as printed: with it, up to
# 23 of 200 DEK-encrypted keys showed a body line in two JSON layers.)
JOURNAL_REACH = 12288


def key_gap(reach):
    """What can sit between a key's lines, up to `reach` characters: anything but PEM armour. Armour is five dashes and no
    sixth: a key deleted in a diff reads `------END`, whose first dash is gap; the window guard in collapsed_hits
    ('-----\\n-----' after a window) relies on five dashes stopping it twice. No marker has a branch of its own: one that
    crossed ours whole tried 2^k ways for k markers in reach (20 markers took 11 s, and each one more doubled it)."""
    return r'(?:(?!-----(?!-))[\s\S]){0,%d}?' % reach


PEM_GAP = key_gap(PEM_REACH)
JOURNAL_GAP = key_gap(JOURNAL_REACH) + MESSAGE  # a journal gap: up to JOURNAL_REACH, ending at a MESSAGE field
GAP = '(?:' + PEM_GAP + '|' + JOURNAL_GAP + ')'
# A key cut inside its END line: the armour's five dashes, then what the name holds (capitals, digits, spaces) and at
# most four dashes of the five that close it. PEM_GAP refuses the armour, so without this a text that ends inside the
# END line never reaches `\Z` and the key's short last line shows (cut at every point after the fifth dash).
PEM_ARMOUR_CUT = r'-----[A-Z0-9 ]*+-{0,4}+'
# A whole line of base64 with both cases right after one or two line breaks: a block wrapped narrower than PEM_RUN.
# 16: KEY_SHAPE's floor; leaks and false hides were the same without the step, which keeps a list of short
# lines splittable for a reader that takes a text in parts. One line break, or two: a blank line between two lines, as a
# key shows up when a tool turns a CRLF file's CR into a line break or mail or a web page doubles the breaks. Measured:
# with one break allowed, 1,881 of 3,680 double-spaced whole keys at 40 columns show, against 80 with two; at 64
# columns neither shows any.
PLAIN = ('(?:' + LINE_BREAK + '){1,2}' + BOTH + B64C + '{16,}+={0,2}+' + r'(?=\\+[rn]|[\r\n]|\Z|[\'"])')
# PLAIN first: it is anchored at the line break, so it fails at once where it doesn't apply, while the lazy gap was
# tried at every position of a block of narrow lines before PLAIN got its turn (a 1 MB block of 40-column lines under
# a head: 5.0 s for the rule alone, now 0.007 s; the same texts are hidden).
STEP = '(?:' + PLAIN + '|' + GAP + PEM_RUN + ')'
# A head, base64 and its END line are a key whatever the first line starts with (a short format's one 44-character
# line): the END line stands within a gap of the head, and between them is a base64 run with both cases of
# PLAIN's 16 or more, which asks what PLAIN asks of a body line. Its price: a head, a both-case word of 16 or more and
# an END line within 1 KB of each other, with no armour between, are hidden as a key.
CLOSED = '(?=' + GAP + PEM_TAIL + ')' + GAP + EDGE + BOTH + B64C + '{16,}+'
# A start after a head: the first body line's start; a DEK-Info header, then 8 or more characters of ciphertext
# (it starts anywhere; 8 as FIRST's); a whole line of 64 that is no public-key blob (`AAAA`), for a format whose
# first line we don't know (64: RFC 7468's line width, an uncut first line; the start is what turns a head into a key,
# so it must be a whole line); or a closed block (CLOSED).
# The ciphertext after DEK-Info is, first, a run that ends its line (the body's first line, or what a cut left of it);
# then a journal MESSAGE field's value (journalctl's JSON forms); then any run. The first run after the header could
# be the next line's prefix (a journal's host name, `NetworkManager[812]:`): the chain then started there and lost a
# single-case cut of the first line (8 characters of ciphertext shown in 1 of 4,758 texts; 35 of 3,000 cuts behind the
# longest journal prefix, 300 of 600 behind `NetworkManager[812]:`; now 0 of 3,000 and 0 of 600).
# A cut with more text or a quote after it on its line starts the chain at a later line's last run instead, so the
# hit hides the text between: 79 to 106 characters past the cut on average, at most PEM_REACH's 1,024. That fails
# closed, and only after an encrypted key's head.
DEK_END = r'(?=(?:\$|(?:\x1b|\\+u001[bB])\[[0-9;]*m)*(?:\\+[rn]|[\r\n]|\Z))'  # LINE_END without a quote: the line's end
START = ('(?:' + PGP_HEAD + GAP + FIRST_PGP + '|' + PEM_HEAD + '(?:' + GAP + '(?:' + FIRST + '|' + DEK_INFO + '(?:' + GAP
         + EDGE + B64C + '{8,}+' + DEK_END + '|' + JOURNAL_GAP + EDGE + B64C + '{8,}+|' + GAP + EDGE + B64C + '{8,}+)'
         + '|(?!AAAA)' + body_run(64) + ')|' + CLOSED + '))')
# The key's short last line, when no END line comes: the rest of the last run's line (LREST: no armour, line break or
# list separator), a line break (LBREAK: raw, escaped, or a repr or JSON list's `', '`), and that line up to a base64
# run at its end with both cases or `=` padding (an ordinary line's last word has one case), maybe then `$` (cat -A)
# or a colour reset (LINE_END).
LREST = r'(?:(?!-----|\\+[rn]|[\r\n]|\\*[\'"],)[\s\S])'
LBREAK = r'(?:\r?\n|\\+r\\+n|\\+[rn]|\\*[\'"],[ \t]*(?:(?:\r?\n|\\+n)[ \t]*)?\\*[\'"])'
LINE_END = r'(?=(?:\$|(?:\x1b|\\+u001[bB])\[[0-9;]*m)*(?:\\+[rn]|[\r\n]|\Z|\\*[\'"]))'
LAST_LINE = (LREST + '{0,%d}+' % PEM_REACH + LBREAK + LREST + '{0,%d}?' % PEM_REACH + EDGE
             + '(?:' + BOTH + B64C + r'++={0,2}|' + B64C + r'++={1,2})' + LINE_END)
# A body line cut by `head -c` with more output glued to the cut (`head -c N key; echo ---`) has no line end
# after its piece for LAST_LINE: what marks it is where it stands, at the start of the line right after the last run.
# Tried last, when no END line, text end or last line is in reach.
NEXT = LBREAK + PIECE + r'(?![A-Za-z0-9+/])'
END = ('(?:' + GAP + '(?:' + PEM_TAIL + r'|\Z|' + PEM_ARMOUR_CUT + GAP + r'\Z)'
       + '|' + JOURNAL_GAP + B64C + '++={0,2}+' + '|' + LAST_LINE + '|' + NEXT + ')?')
PRIVATE_KEY = '(?:' + START + STEP + '*+|' + STRICT + STEP + '++|' + ALONE + STEP + '*+)' + END
# The mirror: the forward chain read backwards from an END line, on the text reversed, each part its forward part
# written backwards. From the END line, the key's short last line (LAST_R) or a body run within a gap; then steps, any
# number (STEP_R: PLAIN_R, or RUN_R, a run within a gap or a MESSAGE field's run within a journal gap); then, optional,
# the cut top line (TOP_R): the line directly above the top line when all of it is base64 and under 48 (a line cut by
# `tail -c`). It reads no text's start: "a base64 run that starts the text" would hide everything before a key's tail
# when the text starts with a word, and has no edge (a 128 KB hex run before a tail cost 2.64 s). It runs only when the
# text holds one of MIRROR_TRIGGERS (raw_hits).
# A line break read backwards: `\n` then a CR, or an escaped break's letter and backslashes (`n\`, `n\\r\\`). The letter
# may be missing: the base64 run before it (read backwards) has taken it, `n` and `r` being base64 characters. Its
# backslash runs are possessive, as every loop here: PLAIN_R repeats LB_R, and a run that could split between the
# two was tried at every split, quadratic in a backslash run glued to a word above an END line (32,000
# backslashes took 13 to 16 s, now 0.003 s); the texts matched are the same.
LB_R = r'(?:\n\r?|[rn]?\\++(?:r\\++)?)'
# Where a line starts, read backwards: a line break (an escaped one's backslash when the run took its letter, or its
# letter and backslash), a quote, the text's start
LS_R = r'(?=[\r\n\\\'"]|[rn]\\|\Z)'
LISTSEP_R = r'[\'"]\\*(?:[ \t]*(?:\n\r?|n\\+))?[ \t]*,[\'"]\\*'  # LBREAK's list separator, read backwards
LREST_R = r'(?:(?!-----|[\r\n]|[rn]\\|[\'"])[\s\S])'  # one character of the top line's prefix, read backwards
SUFFIX_R = r'(?:\$|m[0-9;]*\[(?:\x1b|[bB]100u\\+))*+'  # LINE_END's `$` and colour codes, read backwards
MESSAGE_R = r'(?:"\\*[ \t]*:[ \t]*"\\*|=)EGASSEM'  # MESSAGE read backwards (the run is the field's value)
MIRROR_GAP = key_gap(PEM_REACH)
MIRROR_JOURNAL_GAP = key_gap(JOURNAL_REACH)  # the journal gap read backwards: JOURNAL_REACH's reach
PLAIN_R = '(?:' + LB_R + '){1,2}={0,2}+' + BOTH + B64C + '{16,}+' + LS_R  # PLAIN read backwards
RUN_R = ('(?:' + MIRROR_GAP + PEM_RUN + '|' + MIRROR_JOURNAL_GAP + PEM_RUN + '(?=' + MESSAGE_R + '))')
STEP_R = '(?:' + PLAIN_R + '|' + RUN_R + ')'  # STEP read backwards
# The key's short last line directly above the END line: any all-base64 line under 48, with OpenPGP's checksum line
# between them or not (`=` and 4 characters: its 24-bit CRC, RFC 4880 6.1)
LAST_R = '(?:' + LB_R + B64C + '{4}=' + LS_R + ')?' + LB_R + '={0,2}+' + PIECE + LS_R
# The cut top line: the line directly above the top line, all base64 and under 48 (LAST_LINE read backwards: the top
# run's own line prefix within PEM_REACH, as LAST_LINE's, a line break, `$` or colour codes, the piece)
TOP_R = ('(?:' + r'\\+(?:r\\+)?|' + LREST_R + '{0,%d}?' % PEM_REACH + r'(?:\n\r?|n\\+r\\+|[rn]\\+|' + LISTSEP_R + '))'
         + SUFFIX_R + PIECE + LS_R)
MIRROR = TAIL_R + '(?:' + LAST_R + '|' + RUN_R + ')' + STEP_R + '*+(?:' + TOP_R + ')?'
MIRROR_TRIGGERS = ('-----END ',)
GIT_FILES = {'.git', '.gitignore', '.gitattributes', '.gitmodules', '.gitkeep'}  # not .git-credentials
PEM_ARMOUR = re.compile(r'-----(?:BEGIN|END) [A-Z0-9 ]+-----')
# An armour line of a key file, which is no secret: also as a dotenv file writes a multi-line key, the name and the
# opening quote on the BEGIN line (`APPLE_KEY="-----BEGIN PRIVATE KEY-----`, `export K='-----BEGIN ...`) and the closing
# quote on the END line. Kept as a value, that line would hide its own text in code and docs. The separators: `=`, `:`
# (YAML `key: "-----BEGIN ...`), `:=` and `=>`.
ARMOUR_LINE = re.compile(r'''(?:(?:export\s+)?[A-Za-z_][A-Za-z0-9_.\-]*\s*(?:=>|:=|=|:)\s*)?["']?'''
                         + PEM_ARMOUR.pattern + r'''["']?''')
PLACEHOLDERS = {'pass', 'password', 'passwd', 'pw', 'pwd', 'secret', 'token', 'pass123'}
MARKER = re.compile(r'\[REDACTED:(?:known:[\w.\-/]+|[a-z0-9-]+)\]')


def mixed(v):  # letters and digits: a value, not a word or a number
    return re.search(r'[A-Za-z]', v) is not None and re.search(r'[0-9]', v) is not None


def mixed_or_login(v):  # a token, or `Authorization: Basic`'s login: base64 of a text with a colon (`user:password`)
    login = strict_b64(v) or b''  # 1 login in 30 has no digit in its base64; prose decodes to no text
    return mixed(v) or b':' in login and login.decode('utf-8', 'surrogateescape').isprintable()


def not_placeholder(v):
    return v[:1] not in '${<*[' and v.lower() not in PLACEHOLDERS and set(v) - set('x*')


# A short-flag value that not_placeholder drops, refused inside the rule too: a word of PLACEHOLDERS in any case,
# or a run of `x` and `*`, then the value's end (no character of the value's class follows). Built from PLACEHOLDERS, so
# the two can't drift; sorted, so the pattern's text is the same in every process (a set's order is not).
PLACEHOLDER_VALUE = ('(?i:' + '|'.join(re.escape(w) for w in sorted(PLACEHOLDERS)) + r''')(?![^\s"'\\`…])'''
                     r'''|[x*]+(?![^\s"'\\`…])''')


def nc_app_password(v):
    return all(re.search(c, v) for c in ('[a-z]', '[A-Z]', '[0-9]'))


# The fixed headers of the formats the token rules below know, by rule name: only those of PIECE_MIN (8) or more
# characters. A shorter header (ghp_, glpat-, xoxb-, hf_, AIza, SG., eyJ) can't be a head piece by itself, so listing it
# would only raise the length a cut must reach and show more of the key. No header is a prefix of another. A test
# checks that each rule matches a key that starts with each of its headers.
PUBLIC_HEADERS = {
    'anthropic-key': ('sk-ant-api03-', 'sk-ant-admin01-', 'sk-ant-oat01-', 'sk-ant-ort01-', 'sk-ant-sid01-'),  # ort01: refresh tokens
    'openrouter-key': ('sk-or-v1-',),
    'openai-key': ('sk-proj-', 'sk-svcacct-', 'sk-admin-'),
    'github-token': ('github_pat_',),
    'tailscale-key': ('tskey-auth-', 'tskey-client-', 'tskey-api-'),
    'pypi-token': ('pypi-AgEIcHlwaS5vcmc',),  # `pypi.org` as a macaroon's location: the same in every token
    'docker-pat': ('dckr_pat_',),
    'stripe-key': ('sk_live_', 'sk_test_', 'rk_live_', 'rk_test_'),
}
PUBLIC_HEADER_LIST = tuple(h for headers in PUBLIC_HEADERS.values() for h in headers)
TOKEN_RULES = [  # (name, pattern); the whole match is the secret
    ('anthropic-key', r'sk-ant-[A-Za-z0-9]{2,8}-[A-Za-z0-9_\-]{20,}'),
    ('openrouter-key', r'sk-or-v1-[A-Za-z0-9]{32,}'),
    ('openai-key', r'sk-(?:proj|svcacct|admin)-[A-Za-z0-9_\-]{20,}|' + after_not(r'A-Za-z0-9_\-') + r'sk-[A-Za-z0-9]{32,}'),
    ('github-token', r'gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}'),
    ('gitlab-token', r'glpat-[A-Za-z0-9_\-]{20,}'),
    ('google-api-key', r'AIza[0-9A-Za-z_\-]{35}'),
    ('google-aq-key', after_not(r'A-Za-z0-9') + r'AQ\.[A-Za-z0-9_\-]{40,}'),
    ('google-oauth', r'ya29\.[0-9A-Za-z_\-]{20,}|' + after_not(r'A-Za-z0-9') + r'1//0[0-9A-Za-z_\-]{40,}'),
    ('aws-key-id', r'(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])'),
    ('slack-token', r'xox[abposr]-[0-9A-Za-z\-]{10,}'),
    ('huggingface-token', after_not(r'A-Za-z0-9') + r'hf_[A-Za-z0-9]{30,}'),
    ('jina-key', r'jina_[A-Za-z0-9_\-]{30,}'),
    ('groq-key', r'gsk_[A-Za-z0-9]{40,}'),
    ('xai-key', after_not(r'A-Za-z0-9') + r'xai-[A-Za-z0-9]{40,}'),
    ('replicate-token', after_not(r'A-Za-z0-9') + r'r8_[A-Za-z0-9]{30,}'),
    ('tailscale-key', r'tskey-[a-z]+-[A-Za-z0-9]{6,}-[A-Za-z0-9]{10,}'),
    ('npm-token', r'npm_[A-Za-z0-9]{36}'),
    ('pypi-token', r'pypi-AgE[A-Za-z0-9_\-]{50,}'),
    ('docker-pat', r'dckr_pat_[A-Za-z0-9_\-]{20,}'),
    ('stripe-key', after_not(r'A-Za-z0-9') + r'[sr]k_(?:live|test)_[A-Za-z0-9]{20,}'),
    ('telegram-bot-token', r'(?<![0-9])[0-9]{8,10}:AA[A-Za-z0-9_\-]{33}'),
    # Firebase Cloud Messaging's legacy server key: `AAAA`, 7 characters, `:APA91b`, then 134 (152 in all).
    ('fcm-server-key', after_not(r'A-Za-z0-9+/_\-') + r'AAAA[A-Za-z0-9_\-]{7}:APA91b[A-Za-z0-9_\-]{134,}'),
    # An Azure Entra (AD) client secret: 3 characters, a digit, `Q~`, then 31 to 34 (gitleaks' azure-ad-client-secret;
    # Entra writes 40 characters, 3 + a digit + `Q~` + 34, and 31 is gitleaks' floor for older ones).
    # gitleaks: https://github.com/gitleaks/gitleaks, MIT license.
    # It holds dots and tildes, so without a rule 15% of stored ones had no pieces (no 12-run, or a name's end).
    ('azure-client-secret', after_not(r'A-Za-z0-9_~.\-') + r'[A-Za-z0-9_~.]{3}[0-9]Q~[A-Za-z0-9_~.\-]{31,34}'),
    ('sendgrid-key', r'SG\.[A-Za-z0-9_\-]{22}\.[A-Za-z0-9_\-]{43}'),
    # The header is read up to the next `eyJ` that could start a token, so that a text holding many is read once. A header that
    # itself holds one (a key's JSON in it) is hidden from there on: what stands before is public. Possessive: a greedy
    # group keeps a frame per character, 640 MB for 10 MB of base64.
    ('jwt', r'eyJ(?:(?!eyJ[A-Za-z0-9_\-]{8})[A-Za-z0-9_\-]){8,}+\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}'),
    # One rule for a private key in any shape: a block, plain or with a prefix, a quote mark or a colour code on
    # every line (a journal, `> `, a repr, git diff, bat, grep -n), in journalctl's JSON, verbose and export forms,
    # wrapped at 48 or more, cut short, or with no head (PRIVATE_KEY says how). raw_hits adds its mirror's hits, a key
    # with no BEGIN line, under this entry's name and order.
    ('private-key', PRIVATE_KEY),
    # Each form's parameter head is a named group: public_len reads a stored hash's public head from it, a label
    # before the form included. The lengths and classes are each format's own:
    # - crypt(5)'s format: bcrypt's `$2a$`, `$2b$`, `$2x$` and `$2y$` (and the first, `$2$`) with a 2-digit cost, then
    #   53 (22 of salt, 31 of hash); sha-crypt's salt of 0 to 16 and md5crypt's and apr1's of 0 to 8, any character but
    #   `$`, `:` and a line end, whitespace left out so prose is no salt (libxcrypt and openssl write an empty one, and
    #   take `web-01` or `my_salt`), then 43 (SHA-256) or 86 (SHA-512) and 22 of hash; yescrypt's and gost-yescrypt's
    #   salt, and scrypt's after its N, r and p in 11 characters, of 0 to 86, then 43 of hash; sha1crypt's `$sha1$` and
    #   rounds, a salt of 1 to 64, then 28 of hash (what libxcrypt writes: crypt(5)'s own pattern asks for 40 or more,
    #   which none of its hashes has); SunMD5's `$md5` and its rounds, 8 of salt, `$` or `$$`, then 22 of hash;
    # - argon2's salt and hash in base64, with `v=` or without (argon2 1.0), of any length;
    # - Django's (its hashers module): PBKDF2's `pbkdf2_sha256$` or `pbkdf2_sha1$`, the iterations, a
    #   salt of letters and digits of any length (Django sets no limit), then the hash in padded base64: 27 or more
    #   before the `=`, SHA-1's 20 bytes (SHA-256's 32 are 43); scrypt's `scrypt$`, n, the salt, r and p, then 86
    #   before `==` (its dklen, 64 bytes); and the labels it writes before argon2's and bcrypt's own forms (`argon2`,
    #   `bcrypt$`, `bcrypt_sha256$`: `argon2$argon2id$...`, `bcrypt$$2b$...`), as Nextcloud writes its hash version
    #   (`<digits>|`).
    # The first character every form starts with (a `$`, a label's digit, the `a`, `b`, `p` or `s` of argon2, bcrypt,
    # pbkdf2 or scrypt) is checked first, so a place no form starts at costs one test: on ordinary text the
    # rule took 0.27 s per MB without it and 0.065 with it.
    # A word's start has the edge the other token rules have, a JSON escape too, and a label's digits start only
    # where their run starts, so a long run of digits is read once.
    ('password-hash', r'(?=[$0-9abps])'
                      r'(?:(?P<bcrypt>(?:bcrypt(?:_sha256)?\$|(?<![0-9])[0-9]++\|)?\$2[abxy]?\$[0-9]{2}\$)'
                      r'[./A-Za-z0-9]{53}'
                      r'|(?P<argon2>(?:argon2|(?<![0-9])[0-9]++\|)?\$argon2(?:id|i|d)\$(?:v=[0-9]+\$)?'
                      r'm=[0-9]+,t=[0-9]+,p=[0-9]+\$)[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+'
                      r'|(?P<shacrypt>\$[56]\$(?:rounds=[0-9]+\$)?)[^\s$:]{0,16}\$[./A-Za-z0-9]{43,86}'
                      r'|(?P<yescrypt>\$g?y\$[./A-Za-z0-9]+\$)[./A-Za-z0-9]{0,86}\$[./A-Za-z0-9]{43}'
                      r'|(?P<md5crypt>\$(?:1|apr1)\$)[^\s$:]{0,8}\$[./A-Za-z0-9]{22}'
                      r'|(?P<scrypt>\$7\$[./A-Za-z0-9]{11})[./A-Za-z0-9]{0,86}\$[./A-Za-z0-9]{43}'
                      r'|(?P<sha1crypt>\$sha1\$[1-9][0-9]+\$)[./A-Za-z0-9]{1,64}\$[./A-Za-z0-9]{28}'
                      r'|(?P<sunmd5>\$md5(?:,rounds=[1-9][0-9]+)?\$)[./A-Za-z0-9]{8}\$\$?[./A-Za-z0-9]{22}'
                      r'|(?P<django>' + after_not(r'A-Za-z0-9_') + r'pbkdf2_sha(?:1|256)\$[0-9]+\$)'
                      r'[A-Za-z0-9]+\$[A-Za-z0-9+/]{27,}={0,2}'
                      r'|(?P<djangoscrypt>' + after_not(r'A-Za-z0-9_') + r'scrypt\$[0-9]+\$)'
                      r'[A-Za-z0-9]+\$[0-9]+\$[0-9]+\$[A-Za-z0-9+/]{86}={0,2})'),
    # X's app-only bearer token: a run of `A`s, then URL-encoded base64 (`%2B`, `%2F`, `%3D`). 20 and 60: X's one
    # documented example, 21 `A`s then 95 characters. The run is possessive: it takes every `A`, so a run of
    # `A`s alone (base64 of zero bytes) is no token; a stored value's leading run of `A`s is public (public_len). No
    # match starts inside a run of base64 or base64url (`_`, `-`): one-line base64url of binary data had runs of `A`s
    # after its `-` and `_` (314 hits on 211 MB of encoded binaries). A match starts after a JSON escape, as the
    # other rules' do, and after a URL-encoded delimiter, `%20 %22 %26 %27 %2C %3A %3D %3F` in either case (a
    # token in a query string or an encoded header); `%2B` and `%2F` stay out, being base64's own, and so do
    # `%0A`, `%0D` and `%09`: URL-encoded base64 wrapped in lines puts a line of zero bytes' `A`s after `%0A` (so a
    # token right after one of these shows, unless it is stored).
    # The `A` is checked before the edges: 0.037 s per MB of ordinary text without that, 0.006 with it.
    ('x-bearer-token', '(?=A)(?:' + after_not(r'A-Za-z0-9+/%_\-') + r'|(?<=%(?:2[0267Cc]|3[AaDdFf])))'
                       r'A{20,}+[A-Za-z0-9%]{60,}'),
]
VALUE_RULES = [  # (name, pattern, check); group 1 is the secret, and a match with a group 2 (CALL) is none
    ('url-password', SCHEME + r'''[^\s/:@"'<>\\]*:([^\s/@"'<>\\`…]{3,})@''', not_placeholder),
    ('authorization-token', r'''(?i:authorization)["']?[ \t]*[:=][ \t]*["']?(?i:token|bot)[ \t]+'''
                            r'''([A-Za-z0-9_\-.~+/]{16,}=*)''', mixed),
    # `%`: a URL-encoded token (`%2B`, `%2F`, `%3D`) is one value, not cut at its first escape; but no
    # `%20`, as a b64token holds no space (RFC 6750): a link's `Basic%20Concepts/dRAID%20Howto.html` is no value.
    # The value also after `Bearer%20` and form encoding's `Bearer+`: a header written into a URL or a
    # form (`Authorization%3A%20Bearer%20...`, `Authorization%3A+Bearer+...`). Both groups repeat
    # possessively: a greedy group keeps a frame per repeat, 1.43 GB for 10 million spaces after `bearer`.
    ('bearer-token', r'''(?i:bearer|basic)(?:[ \t+]|%20)++((?:[A-Za-z0-9_\-.~+/]|%(?!20)[0-9A-Fa-f]{2}){16,}+=*)''',
     mixed_or_login),
    ('sshpass', r'''sshpass[ \t]+-p[ \t]*(?:\\*["'])?([^\s"'\\`…]{4,})''', not_placeholder),
    # The command as a word (not "*/mysql'" in a find), and the flag before any | ; & that ends it. mysql's `-p` may be
    # the first argument, ahead of the database's name: the options before it are optional, and tried first, so only
    # when no later `-p` takes a value is the first one tried.
    # A value not_placeholder drops is refused here too: one starting as a placeholder does (`$ { < * [`), one of
    # its words or a run of `x` and `*` (PLACEHOLDER_VALUE). not_placeholder still decides, but a match it drops has
    # used up its text, so a later `-pPASSWORD`, `-pxxxx` or `-p$PW` on the line would hide the first argument's value
    # from the rule; refused here, the first `-p` is tried. find's -print, -printf, -print0 and -prune after a path or
    # name ending in mysql are no value (`find /var/lib/mysql -print`); a value going on with a letter, a digit or `_`
    # is (`-printAbc12`, `-p` then `runeword1`). So one going on with another character shows (`-prune!` and more), and
    # so does one that is exactly a primary (`mysql -prune db`): accepted, as refusing a primary only where a command
    # ends it masked prose (`find /var/lib/mysql -print.`, `-prune:`).
    ('short-flag', after_not(r'\w.\-') + r'''(?:(?:mysql|mariadb|mysqldump|mysqladmin)[ \t](?:[^\n|;&]{0,200}?[ \t])?'''
                   r'''-p(?=[^\s-])(?!(?:rint[f0]?|rune)\b)|'''
                   r'''(?:docker|podman)[ \t]+login[ \t][^\n|;&]{0,200}?(?<=[ \t])-p[ \t]+|'''
                   r'''redis-cli[ \t][^\n|;&]{0,200}?(?<=[ \t])-a[ \t]+)(?:\\*["'])?(?![${<*\[]|''' + PLACEHOLDER_VALUE
                   + r''')([^\s"'\\`…]{4,})''',
     not_placeholder),
    ('curl-user', r'''curl[^\n]{0,300}?(?:[ \t]-u|--user)[ \t]+(?:\\*["'])?[^\s:"'\\/]+:([^\s"'\\@]{4,})''',
     not_placeholder),
    ('cli-flag', r'''(?i:--(?:[a-z0-9]+-)*(?:password|passwd|passphrase|pass|token|secret|api-?key|auth-?key|'''
                 r'''authkey|access-?key))(?:=|[ \t]+)(?:\\*["'])?(''' + VAL + ')' + CALL, mixed),
    ('key-value', QUOTED_KEY + r'''"((?![$<{*%\[])[^\s"\\]{8,200})"''', mixed),
    ('key-value', QUOTED_KEY + r"""'((?![$<{*%\[])[^\s'\\]{8,200})'""", mixed),
    ('key-value', KEYWORD + SEP + '(' + VAL + ')' + CALL, mixed),
    ('password-word', after_not(r'A-Za-z') + r'''(?i:password)[ \t]+(?:\\*["'])?(''' + VAL + ')' + CALL, mixed),  # .netrc, SQL
    ('nextcloud-app-password',
     r'(?=[A-Za-z0-9]{5}-)' + after_not(r'A-Za-z0-9\-') + r'([A-Za-z0-9]{5}(?:-[A-Za-z0-9]{5}){4})(?![A-Za-z0-9\-])',
     nc_app_password),
]


# Fixed text of each rule: whatever it matches holds one of its words, as written here or, for a case-blind rule
# (`(?i`), in the folded text (folded). A text with none is not searched, and the regex is compiled at the first text
# that has one: a word is found 3 times as fast as the cheapest rule runs, 300 times as fast as `key-value`'s. No entry:
# no such text (`nextcloud-app-password`), or more words than the regex costs (`github-token`). A test derives from each
# pattern that no match can lack them all.
RULE_WORDS = {
    'anthropic-key': ('sk-ant-',), 'openrouter-key': ('sk-or-v1-',), 'openai-key': ('sk-',), 'gitlab-token': ('glpat-',),
    'google-api-key': ('AIza',), 'google-aq-key': ('AQ.',), 'google-oauth': ('ya29.', '1//0'),
    'aws-key-id': ('AKIA', 'ASIA'), 'slack-token': ('xox',), 'huggingface-token': ('hf_',), 'jina-key': ('jina_',),
    'groq-key': ('gsk_',), 'xai-key': ('xai-',), 'replicate-token': ('r8_',), 'tailscale-key': ('tskey-',),
    'npm-token': ('npm_',), 'pypi-token': ('pypi-AgE',), 'docker-pat': ('dckr_pat_',),
    'stripe-key': ('k_live_', 'k_test_'), 'telegram-bot-token': (':AA',), 'fcm-server-key': (':APA91b',),
    'azure-client-secret': ('Q~',), 'sendgrid-key': ('SG.',), 'jwt': ('eyJ',),
    # a head (PEM_HEAD, PGP_HEAD), OpenSSH's magic, or a fixed part of each of DER's six forms
    'private-key': ('PRIVATE KEY', MAGIC, 'CAQ', 'AgE', 'IBA', 'qhkiG9w0B', 'qGSIb3DQE', 'AYKKoZIhvcNAQwB'),
    'password-hash': ('$',), 'x-bearer-token': ('A' * 20,),
    'url-password': ('://',), 'authorization-token': ('authorization',), 'bearer-token': ('bearer', 'basic'),
    'sshpass': ('sshpass',), 'short-flag': ('mysql', 'mariadb', 'docker', 'podman', 'redis-cli'), 'curl-user': ('curl',),
    'cli-flag': ('--',), 'password-word': ('password ', 'password\t'),
    'key-value': ('pass', 'pw', 'secret', 'token', 'credential', 'cookie', 'apikey', 'api_key', 'api-key', 'accesskey',
                  'access_key', 'access-key', 'privatekey', 'private_key', 'private-key', 'authkey', 'auth_key',
                  'auth-key'),
}


def folded(text):
    """text as a case-blind pattern reads it, for a search of ASCII words alone: in lower case, the four letters outside
    ASCII that re takes for one of ASCII too (the dotted and the dotless i, the long s, the kelvin sign) written as that
    one. Any other letter outside ASCII comes out as its UTF-8 bytes: lower() of a str that holds one takes 12 bytes a
    character while it runs, of bytes none."""
    if text.isascii():
        return text.lower()
    for c, plain in (('\u0130', 'i'), ('\u0131', 'i'), ('\u017f', 's'), ('\u212a', 'k')):
        text = text.replace(c, plain)
    return text.encode('utf-8', 'surrogatepass').lower().decode('latin-1')


class Rule:
    """A rule's regex, compiled when a text first needs it (RULE_WORDS)."""
    def __init__(self, pattern, words=None):
        self.pattern, self.words, self.blind, self.rx = pattern, words, '(?i' in pattern, None

    def on(self, text, low):
        """The regex, when it can match in text (low: folded(text)); else None."""
        if self.words is not None:
            where = low if self.blind else text
            for w in self.words:
                if w in where:
                    break
            else:
                return None
        if self.rx is None:
            self.rx = re.compile(self.pattern)
        return self.rx


@functools.lru_cache  # the values a run's texts hold come back in the same few sets
def values_regex(values):
    return re.compile(trie_regex(values))


@functools.lru_cache
def pieces_matcher(values):
    """piece_rule's matcher with its two patterns compiled, or None when none of values has cut pieces."""
    pieces = piece_rule(values)
    return pieces and (re.compile(pieces[0]), re.compile(pieces[1])) + pieces[2:]


# How many different sets of stored values Values compiles a pattern for: a text with yet another set takes the one pattern
# of all of them, and a set that has its own keeps it. 127, which with that one is what lru_cache holds. The pattern of all
# costs no compile, but its search takes 80 ms a MB against 5 (made-up values, about a hundred).
VALUE_SETS = 127


class Values:
    """The stored values' two rules, compiled for each text with the values alone that it may hold: a value's
    letters and digits stand in every form of it as they are (literal_run), so a text without its longest run of them
    does not hold the value, and one without that of its first PIECE_MIN characters, nor of its last, holds no piece of
    it. in_base64: the values' cores are looked for too, with nothing decoded: what stands at every CORE_STEP-th place of the
    text is asked for among the starts of the cores (3.5% of a scan; a search for each core took 18). The spans are those of
    one pattern of all the values, which cost much of a hook call's CPU to compile. The looks grow with the values:
    from a few hundred on for short strings, about a thousand for long ones, a scan costs more than it did with the one
    pattern. Past VALUE_SETS sets a new one takes that one pattern: with key files of ordinary
    words nearly every text had a set of its own."""
    def __init__(self, values, matcher, *parts, in_base64=False):
        self.matcher, self.runs, self.windows = matcher, {}, {}
        self.sets, self.every = set(), None  # the sets that have a pattern of their own; all the values
        for v in sorted(values):
            for part in parts:
                self.runs.setdefault(literal_run(v[part]), []).append(v)
            # a line that different keys share has none: in a stranger's key it would name the stored one
            for core in cores(v) if in_base64 and v not in SHARED_LINES else ():
                for i in range(CORE_STEP):
                    self.windows.setdefault(core[i:i + PIECE_MIN], []).append(core)

    def on(self, text, low):
        """What Rule.on gives: the matcher of the values text may hold, or None."""
        held = [vs for run, vs in self.runs.items() if run in text]
        if self.windows:
            held += [cs for i in range(0, len(text), CORE_STEP) if (cs := self.windows.get(text[i:i + PIECE_MIN]))]
        if not held:
            return None
        values = tuple(sorted(set().union(*held)))
        if values not in self.sets:
            if len(self.sets) >= VALUE_SETS:
                self.every = self.every or tuple(sorted(set().union(*self.runs.values(), *self.windows.values())))
                return self.matcher(self.every)
            self.sets.add(values)
        return self.matcher(values)


def compile_rules(known):
    """The rules, as (name, what gives its regex for a text (Rule, Values), the group that is the secret, a check of
    it): the stored values' (whole, and their cut pieces), the token rules and the value rules. Each rule has its own
    guard: one regex of every rule before them all cost more than the rules (2.0 s a MB of 4 KB strings against 1.55),
    as it tries every alternative at every place."""
    scanned.cache_clear()
    known_value.cache_clear()  # it answers from KNOWN
    rules = [('known', Values(known, values_regex, slice(None), in_base64=True), 0, None),
             # its hits are named `known`, after the value a piece is of. The key-shaped alone, as piece_rule takes no other:
             # a line of ordinary words has no piece, and in a set it would use up a place of VALUE_SETS
             (PIECE_RULE, Values([v for v in known if key_shaped(v)], pieces_matcher, slice(PIECE_MIN), slice(-PIECE_MIN, None)), 0, None)]
    rules += [(n, Rule(p, RULE_WORDS.get(n)), 0, None) for n, p in TOKEN_RULES]
    rules += [(n, Rule(p, RULE_WORDS.get(n)), 1, c) for n, p, c in VALUE_RULES]
    return rules


TOKEN_TESTS = [Rule(p, RULE_WORDS.get(n)) for n, p in TOKEN_RULES]  # key_shaped's test of each stored value
MIRROR_RULE = Rule(MIRROR, MIRROR_TRIGGERS)


# In a key search (main: a value was stored since the last run), fresh_rule's regex; None in every other run. Text an
# earlier run scanned is then only searched with it, for about 1/15 of a scan's CPU (12 against 175 ms a MB of made-up
# transcripts, one new value), and a line that may hold a new value is scanned with every rule, which decides
# (scan_edits). opencode's database is scanned whole all the same (db_scan).
FRESH = None


def fresh_rule(values):
    """One regex for text scanned before the values were stored: what a scan would mask for one of them holds a word of
    it, but for a few rare forms, among them a colour code right after the value's own backslash. For a value with cut
    pieces, its first and its last PIECE_MIN characters that are no public header: every piece of it holds one of them
    (piece_spans), and the whole value both. For any other value, all of it. And each value's cores, its base64. Each word
    as any writer encodes it (trie_regex).

    Up to two characters before a word's first letter or digit are left out: trie_regex tries a word that starts with
    any other at every place, which took 3 times the CPU. No more than two, so a word keeps 6 characters or more: a
    shorter one is in every other line, and each such line is scanned."""
    words = set()
    for v in values:
        head, tail = min(public_len(v), len(v) - PIECE_MIN), max(len(v) - public_tail(v) - PIECE_MIN, 0)
        words |= {v[i:i + PIECE_MIN] for i in (head, tail)} if key_shaped(v) else {v}
        words.update(cores(v))
    return re.compile(trie_regex({re.sub(r'\A[^A-Za-z0-9]{1,2}(?=[A-Za-z0-9])', '', w) for w in words}))


def may_hold_fresh(raw):
    """Whether raw, a chunk of a file as written, may hold a new value: as it is, or with its colour codes out."""
    text = raw.decode('utf-8', 'surrogateescape')
    return FRESH.search(text) is not None or has_ansi(text) and FRESH.search(ANSI_RUN.sub('', text)) is not None

# ---------------------------------------------------------------- redaction ------------------------------------
KNOWN, RULES = {}, []
FIXED = set()  # a run's: the stored values that a person keeps (harvest)
READ_FROM = set()  # (st_dev, st_ino) of the files harvest() read secrets from


class Stats:
    def __init__(self):
        self.rules, self.known, self.samples, self.total = collections.Counter(), collections.Counter(), [], 0
        self.point = None  # a JSONL file's scan: where the next run may start reading it (scan_edits)
        # A file's scan: the 1-based line each mask starts on, one per mask, counted from where the read began (the
        # file's start but in a JSONL read resumed from its point; `check` never resumes). scan_edits fills it.
        self.lines = []


def classes(v):
    return ''.join(sorted({'a' if c.islower() else 'A' if c.isupper() else '9' if c.isdigit() else '#' for c in v}))


# Extra rounds of scan() on the text with each hit so far collapsed to one character. A rule with a bounded gap
# (curl-user 300 characters, short-flag 200) measures it on the text it sees, and a long secret inside the gap
# (a 370-character JWT between `curl` and `-u`) puts the second one out of reach until it is collapsed.
# 3: in 30,000 texts of glued made-up secrets, none needed more than 2 extra rounds; without a cap a planted chain would
# cost one full pass per token.
EXTRA_ROUNDS = 3
COLLAPSED = '\ue000'


PIECE_RULE, PIECE_ORDER = 'known-piece', 1  # the cut-piece rule's entry and place in RULES: its matcher is piece_rule's


def raw_hits(text):
    """Every rule's hits on text: (start, end, the rule's order, its name, the value). With a private-key rule in
    RULES, the mirror's too (MIRROR, on the text reversed, when it holds one of MIRROR_TRIGGERS): each match (a, b) of
    the reversed text is (n - b, n - a) here, a `private-key` hit with that rule's order."""
    hits, mirror, low = [], None, folded(text)
    for order, (name, rule, grp, check) in enumerate(RULES):
        if name == 'private-key' and mirror is None:
            mirror = order
        rx = rule.on(text, low)
        if rx is None:
            continue
        if name == PIECE_RULE:
            hits += [(a, b, order, 'known', v) for a, b, v in piece_spans(text, rx)]
            continue
        for m in rx.finditer(text):
            val = m.group(grp)
            if name == 'known':
                val = known_value(val)
            if check and (m.lastindex > grp or not check(val)):  # a call (CALL)
                continue
            hits.append((m.start(grp), m.end(grp), order, name, val))
    if mirror is not None and (rx := MIRROR_RULE.on(text, low)):
        n = len(text)
        for m in rx.finditer(text[::-1]):
            a, b = n - m.end(), n - m.start()
            hits.append((a, b, mirror, 'private-key', text[a:b]))
    return hits


def merge_hits(hits):  # [start, end, the widest hit, the stored values hit whole]; overlapping or touching hits merge
    groups = []
    for h in sorted(hits, key=lambda h: h[:3]):
        if groups and h[0] <= groups[-1][1]:
            g = groups[-1]
            g[1] = max(g[1], h[1])
            if (h[1] - h[0], -h[2]) > (g[2][1] - g[2][0], -g[2][2]):
                g[2] = h
        else:
            groups.append([h[0], h[1], h, []])
        if h[3] == 'known' and h[2] != PIECE_ORDER:  # a cut piece may be public material alone: a key's header, a word
            groups[-1][3].append(h[4])
    return groups


# How an ESC and a BEL are written in text, in one table: ANSI's three starts (CSI, charset, OSC), the OSC ends and
# has_ansi all read it, so a form that starts a code also ends one and is looked for. Per ESC form: its pattern, the
# pattern of an ST (ESC then a backslash) in that form, and the strings that show it may be in a text.
# - raw;
# - behind a run of backslashes: as JSON writes it, `\\u001b` (JSON inside JSON doubles the backslashes: b of them
#   before the `u`), or spelled out in text: `\e`, `\033`, `\x1b` (a script's echo, a log, a Python repr), `\33`
#   (strace), `\E` (bash's `set -x`, `printf %q`, `declare -p`), `\u{1b}` (Rust's and Swift's debug strings);
# - as `cat -v` prints it, `^[`.
# An ST's backslash is the text's own backslash escaped as the ESC's were: raw writes it once, the backslash-led forms as
# 2b backslashes after the ESC's b (`\u001b\\` in JSON, `\x1b\\` in a repr; the count is exact, a back-reference).
# A caret ST takes any run: `cat -v` writes `^[\`, and JSON then doubles its backslash (`^[\\` in a transcript or `jq`
# output) but not its `^[`; a run after it can't be the next code's, which starts with `^` or an ESC.
# A backslash-led ESC starts only where its run of backslashes starts (the lookbehind): otherwise every backslash of a
# run starts a scan of its own, and a run of K before an unended OSC body or a run with no code after it cost K times
# the scan (1,000 backslashes and 1 MB of body took 46 s of CPU, past the 30 s a client allows the hook). So an ST
# followed at once by another backslash-led code leaves its own 2b backslashes to that code, whose run starts there
# (the lookahead branch): the two codes still meet. A raw or caret ST (`ESC \`, `^[\`) followed at once by a
# backslash-led code loses that code, its backslash run read as starting at the ST's backslash: that needs raw and
# escaped forms side by side in one output, which no writer emits (0 of 196 real-writer cases).
_BS_ESC = r'(?:u001[bB]|e|E|033|33|x1[bB]|u\{1[bB]\})'  # what follows the backslashes of a JSON or spelled-out ESC
ESC_FORMS = (
    (r'\x1b', r'\x1b\\', ('\x1b',)),
    (r'(?<!\\)\\++' + _BS_ESC,
     r'(?P<b>\\++)' + _BS_ESC + r'(?:(?=(?P=b)(?P=b)\\++' + _BS_ESC + r'[\[\]()])|(?P=b)(?P=b))',
     ('\\u001', '\\e[', '\\e]', '\\e(', '\\e)', '\\E[', '\\E]', '\\E(', '\\E)', '\\033', '\\33[', '\\33]', '\\33(', '\\33)',
      '\\x1b', '\\x1B', '\\u{1b}', '\\u{1B}')),
    (r'\^\[', r'\^\[\\++', ('^[[', '^[(', '^[)', '^[]')),
)
BEL_FORMS = (r'\x07', r'\^G', r'\\++(?:u0007|x07|a|007|7|u\{7\})')  # raw, cat -v, JSON, spelled (\x07 \a \007, strace \7, Rust \u{7})
_ESC = '(?:' + '|'.join(esc for esc, _, _ in ESC_FORMS) + ')'
_OSC_END = '(?:' + '|'.join(BEL_FORMS + tuple(st for _, st, _ in ESC_FORMS)) + ')'
# ANSI: a terminal code, once or more. Three shapes:
# - CSI: ESC [ then ECMA-48's parameter bytes (0x30-0x3F: digits, `;`, and `:` of `38:2::255:0:0m`), intermediate
#   bytes and a final byte; also 8-bit CSI (U+009B);
# - a charset designator: ESC ( or ESC ) then one character (`tput sgr0` prints ESC ( B before its ESC [ m; `cat -v`
#   prints that as `^[(B^[[m`);
# - OSC: ESC ] then a string and BEL or ST, as OSC 8 hyperlinks (`ESC]8;;URL ESC\ text ESC]8;; ESC\`) and window titles
#   are. The string stops at a backslash, `^`, ESC, BEL or newline, so an OSC with no end is no code and each scan ends at
#   the next opener; with each backslash-led opener starting once per run (above), the whole pass is linear in the text:
#   no cap on an OSC's length.
ANSI = re.compile(r'(?:' + _ESC + r'\[|\x9b)[0-?]*[ -/]*[@-~]|' + _ESC + r'[()][0-9A-Za-z]'
                  r'|' + _ESC + r'\][^\x07\x1b\\^\n]*?' + _OSC_END)
ANSI_TRIGGERS = ('\x9b',) + tuple(t for _, _, triggers in ESC_FORMS for t in triggers)


def has_ansi(text):
    return any(t in text for t in ANSI_TRIGGERS)


def merge_spans(spans):
    out = []
    for a, b in sorted(map(tuple, spans)):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def collapsed_hits(text, windows, groups, ansi):
    """Hits of the rules on the text with each group and (if ansi) each colour code collapsed to one character,
    mapped back to the text's positions. Only the windows [start, end) are scanned (whole lines, so that no span is
    cut): a rule that a collapse can help has a value or gap class that stops at a newline, and on any other line
    the text is the same as in the first round. Memory is one copy of each window and a list entry per span in it,
    never per character or per code elsewhere. With groups, only hits not already inside one count, and known values
    (all found in the first round) are skipped."""
    bounds = [g[0] for g in groups]
    found = []
    for ws, we in windows:
        spans = [m.span() for m in ANSI.finditer(text, ws, we)] if ansi else []
        i = bisect.bisect_left(bounds, ws)
        while i < len(groups) and groups[i][0] < we:
            spans.append(groups[i][:2])
            i += 1
        parts, cidx, used, last, clen = [], [], [], ws, 0
        for a, b in merge_spans(spans):
            parts += [text[last:a], COLLAPSED]
            clen += a - last
            cidx.append(clen)
            used.append((a, b))
            clen += 1
            last = b
        parts.append(text[last:we])
        if we < len(text):  # the text goes on: its own newline, then armour, so the window's end is not the end of
            parts.append('\n-----\n-----')  # the text to a rule (the private-key rule's `\Z`); armour ends its gap
            # (five dashes and nothing after them: key_gap refuses exactly that). Two armour lines: the first can read as
            # a cut END line (PEM_ARMOUR_CUT, then `\Z`), so the second stands between it and the end.
        # Nothing before it: no rule reads a text's start alone, and a window starts where a line does.
        collapsed = ''.join(parts)

        def at(p, end):  # the original position of collapsed character p (its start, or its end)
            i = bisect.bisect_right(cidx, p) - 1
            if i >= 0 and cidx[i] == p:
                return used[i][1] if end else used[i][0]
            o = ws + p if i < 0 else used[i][1] + p - cidx[i] - 1
            return o + 1 if end else o
        for a, b, order, name, val in raw_hits(collapsed):
            if groups and name == 'known':
                continue
            oa, ob = at(a, False), at(b - 1, True)
            if groups:
                i = bisect.bisect_right(bounds, oa) - 1
                if i >= 0 and groups[i][1] >= ob:
                    continue
            found.append((oa, ob, order, name, val if name == 'known' else text[oa:ob]))
    return found


def line_windows(text, groups):
    """[start, end) of the lines holding each group (the groups are sorted and apart), merged. Linear: a group
    inside the last window costs nothing, and each newline search stops at the last window's end."""
    windows = []
    for a, b, *_ in groups:
        last = windows[-1][1] if windows else 0
        if windows and b <= last:
            continue
        we = text.find('\n', b)
        we = len(text) if we < 0 else we
        if windows and a <= last:
            windows[-1][1] = we
        else:
            windows.append([text.rfind('\n', last, a) + 1, we])
    return windows


def map_collapsed_hits(text, hits):
    """hits found on the text with each run of touching colour codes collapsed to one character (ANSI_RUN.sub(COLLAPSED,
    text): a value rule counts characters, so one character per code would let a short value next to `ESC[m ESC[K` reach
    its floor), at the text's positions, in one walk over the runs and the hits' sorted ends: a hit that starts or ends
    on a collapsed run starts at the run's start or ends at its end. Memory: the hits' ends, never an entry per code
    (about 350 bytes each, which adds up on one long colour line)."""
    want = sorted({h[0] for h in hits} | {h[1] - 1 for h in hits})
    start_at, end_at, shift, i = {}, {}, 0, 0
    for c in ANSI_RUN.finditer(text):
        if i == len(want):
            break
        at = c.start() - shift  # the code's position in the collapsed text
        while i < len(want) and want[i] < at:
            start_at[want[i]] = end_at[want[i]] = want[i] + shift
            i += 1
        if i < len(want) and want[i] == at:
            start_at[at], end_at[at] = c.start(), c.end() - 1
            i += 1
        shift += c.end() - c.start() - 1
    for p in want[i:]:
        start_at[p] = end_at[p] = p + shift
    return [(start_at[a], end_at[b - 1] + 1, order, name, val if name == 'known' else text[start_at[a]:end_at[b - 1] + 1])
            for a, b, order, name, val in hits]


ANSI_RUN = re.compile('(?:' + ANSI.pattern + ')+')  # codes one after another, as one


def at_line_edge(text, a, b):
    """Whether text[a:b] touches a line's start or end (a newline, raw or JSON-escaped, or the text's edge)."""
    return (a == 0 or text[a - 1] in '\r\n' or text[a - 2:a] in ('\\n', '\\r')
            or b == len(text) or text[b] in '\r\n' or text[b:b + 2] in ('\\n', '\\r'))


def stripped_hits(text):
    """Hits of the rules on the text with its colour codes removed, mapped back to the text's positions. A value or
    a key that codes split is whole there: grep or ugrep --color highlighting a letter or digit in it, a highlighter
    colouring it in pieces (bat), a BEGIN line split by a code (grep --color BEGIN, a word diff). Only codes inside a
    line go: no value spans lines, and a code at a line's start or end stays a boundary (one character, as in the
    collapsed round), so a key with no END line doesn't run on into the coloured line after it. Removing a code can
    also glue a token to the letter before it, which the collapsed round covers. Memory: one copy of the text, and
    two integers per run of codes only when there is a hit to map."""
    def strip(m):
        return COLLAPSED if at_line_edge(text, m.start(), m.end()) else ''
    stripped = ANSI_RUN.sub(strip, text)
    found = raw_hits(stripped)
    del stripped
    if not found:
        return []
    at = unstripped(text, strip)
    out = []
    for a, b, order, name, val in found:
        oa, ob = at(a), at(b - 1) + 1
        out.append((oa, ob, order, name, val if name == 'known' else text[oa:ob]))
    return out


def unstripped(text, strip):
    """The map from a position of ANSI_RUN.sub(strip, text) to its position in text: two integers per run of codes."""
    starts, shifts, removed = array.array('q'), array.array('q'), 0  # per run: the first stripped position after it,
    for m in ANSI_RUN.finditer(text):                                # and how much was removed up to there
        kept = len(strip(m))
        starts.append(m.start() - removed + kept)
        removed += m.end() - m.start() - kept
        shifts.append(removed)

    def at(p):  # the position in the text of stripped character p
        i = bisect.bisect_right(starts, p) - 1
        return p + (shifts[i] if i >= 0 else 0)
    return at


def scan(text, st):
    """(start, end, rule, value) of every secret in text. Every rule runs on the original text, so no rule's
    marker can break another rule's match (a known value inside a key block, a block with no END line before a
    token). Overlapping or touching hits merge into one span, named after the widest hit (the earliest rule on a
    tie, so `known` wins)."""
    return counted(found_in(text), st)


def found_in(text):
    """merge_hits' groups for text, none counted yet."""
    if len(text) < PIECE_MIN:  # no rule matches so short a text
        return []
    return scanned(text) if len(text) <= SCANNED_MAX else merge_hits(scan_hits(text))


# A session's lines hold the same strings again and again: ids, paths and names on every line, and a tool's result twice in
# one (of a stored session, 84% of the strings and 37% of their characters are repeats). What a scan found in the last 4,096 is
# remembered: with 256 of them a scan took a quarter more CPU. compile_rules() empties it, or the hook's second try, which
# has no stored values, would meet hits of the first. found_in() puts in no longer text than SCANNED_MAX, more than a tool's
# result comes to in a session: a worker would hold the last files of a folder of large ones. named_scan's pair goes in
# whatever its length: what programs write under a secret's name is short.
SCANNED_MAX = 100_000


@functools.lru_cache(4096)
def scanned(text):
    return merge_hits(scan_hits(text))


def counted(groups, st):
    """merge_hits' groups as (start, end, rule, value), each counted in st under its widest hit's rule. st.known counts a
    group once for each source whose value it holds whole (a line another key may hold, SHARED_LINES, does not
    count), and the hit's own value whatever it is; twice where it holds both a key that a person keeps and a login's token
    of one file: the pass record tells of the first alone as a key that got out."""
    for _, _, (_, _, _, name, val), stored in groups:
        st.rules[name] += 1
        st.total += 1
        # one value a source and kind, the hit's own last, so that it is the one named
        named = [v for v in stored if v not in SHARED_LINES] + ([val] if name == 'known' else [])
        st.known.update({(KNOWN[v], v in FIXED): v for v in named}.values())
    return [(a, b, h[3], h[4]) for a, b, h, _ in groups]


def scan_hits(text):
    """scan()'s hits before they merge: (start, end, the rule's order, its name, the value)."""
    ansi = has_ansi(text)
    if ansi:  # colour codes (grep --color=always) would glue a token to the letter before it: collapsed first
        collapsed = ANSI_RUN.sub(COLLAPSED, text)
        ansi = collapsed != text
    # Every rule runs on the original text too: a code that is none (a bare ESC[ then a token) would otherwise eat
    # the character after it, and a rule can match the original where it cannot match the collapsed text.
    hits = raw_hits(text)
    if ansi:
        hits += map_collapsed_hits(text, raw_hits(collapsed))
        del collapsed
        hits += stripped_hits(text)
    for _ in range(EXTRA_ROUNDS):
        if not hits:
            break
        groups = merge_hits(hits)
        more = collapsed_hits(text, line_windows(text, groups), groups, ansi)
        if not more:
            break
        hits += more
    return hits


def redact(s, st):
    return marked(s, scan(s, st), st)


def marker(name, val):
    if name == 'known':  # MARKER's label characters alone, `_` for any other: the edit guard knows every marker written
        name = 'known:' + re.sub(r'[^\w.\-/]', '_', KNOWN[val])
    return f'[REDACTED:{name}]'


def note_samples(s, groups, st):
    """The dry run's sample of each of scan()'s groups in s, noted in st: the 28 characters left of it as the
    redacted text shows them (earlier groups as their markers), its length and its character classes. Only the
    characters near each group are read, so a long text costs nothing here."""
    last, tail = 0, ''
    for a, b, name, val in groups:
        tail = (tail + s[max(last, a - 28):a])[-28:]
        if name != 'known' and sum(1 for x in st.samples if x[0] == name) < 3:
            st.samples.append((name, tail, b - a, classes(s[a:b])))
        tail = (tail + marker(name, val))[-28:]
        last = b


def marked(s, groups, st):
    """s with a marker for each of scan()'s groups, their samples noted in st. Behind the marker of a hit of many lines (a
    private key) stand as many line breaks as the hit held: an agent takes a line's number from what it read, and with
    the key as one line its `sed -i 13d` deleted a line of the real key."""
    note_samples(s, groups, st)
    out, last = [], 0
    for a, b, name, val in groups:
        out += [s[last:a], marker(name, val), '\n' * s.count('\n', a, b)]
        last = b
    out.append(s[last:])
    return ''.join(out)


def mask_context(ctx):  # a secret no rule caught may sit left of a hit: collapse anything shaped like one
    def mask(m):
        w = m.group()
        if re.search(r'[0-9]', w) or (re.search(r'[a-z]', w) and re.search(r'[A-Z]', w)):
            return f'⟨{len(w)} {classes(w)}⟩'
        return w
    parts = re.split(r'(\[REDACTED:[^\]\s]*\])', ctx)
    return ''.join(p if i % 2 else re.sub(r'\S{6,}', mask, p) for i, p in enumerate(parts))


DATA_URL = re.compile(r'data:[\w.+\-]+/[\w.+\-]+(?:;[\w.+\-]+=[\w.+\-]+)*;base64,[A-Za-z0-9+/=_\-]*')  # base64url too


# A string that is base64 from end to end and this long is file data, an image or a PDF: the rules a chance run of
# base64 trips (AIza and 35 characters: ~5% of 2 MB images) are not run on it, so a run in it that looks like a token
# is not masked; blob_hits() runs the rest. Base64 counts unwrapped (`base64 -w0`) or wrapped at one fixed width, every
# line that width and the last one no longer (the base64 CLI and MIME wrap at 76, PEM and openssl at 64), with a
# trailing newline allowed; the floor counts the data characters only. Shorter, a string of base64 alone could be a
# secret itself (a token, a key, a key file's line). A stored value can be longer (keep() has no longest), and file
# data still gets the known rule (blob_hits), so a stored value this long is found whole in it; a cut piece is not
# looked for there, of any stored value. The rules cost about 0.9 s of CPU per MB of base64 (0.09 s for 100 KB, 1.7 s
# for 2 MB, with 2,000 stored values) and the check 1.4 ms of CPU per MB unwrapped, 3.2 ms wrapped, so the skip saves
# real time from here on and little below.
BLOB_CHARS = re.compile(r'[A-Za-z0-9+/=_\-]++')
STD_B64 = re.compile(r'[A-Za-z0-9+/=]++')
BLOB_MIN = 100_000


def looks_like_blob(v):
    if v.startswith('data:') and DATA_URL.fullmatch(v):  # the whole string a data URL: an image or file, never text
        return True
    if len(v) <= BLOB_MIN:
        return False
    body = v.rstrip()  # the whole string: text after a base64 run is text
    if BLOB_CHARS.fullmatch(body):
        return len(body) > BLOB_MIN
    first = body.find('\n')
    if first < 1:
        return False
    lines = body.split('\r\n' if body[first - 1] == '\r' else '\n')
    width, last = len(lines[0]), lines.pop()
    # Wrapped, only the standard alphabet: the base64 CLI and MIME wrap standard base64, and an equal-width list
    # of tokens holding `-` or `_` (ghp_..., glpat-...) is text and gets every rule. A list in the standard alphabet
    # (AWS key ids, alphanumeric AIza keys) is still a blob: it gets the stored values, the long headers and
    # BLOB_RULES (aws-key-id), not the other short-header rules.
    return (0 < len(last) <= width and width * len(lines) + len(last) > BLOB_MIN
            and all(len(line) == width for line in lines) and STD_B64.fullmatch(''.join(lines) + last) is not None)


# Short-header rules that still run on file data, because chance can't make them there: an AWS key id is
# AKIA or ASIA and 16 upper-case letters and digits with no such character on either side, which random base64
# (mixed case) all but never holds: 0 matches in 220 MB of it, for 15 ms of CPU per MB. A list of ids (one a line,
# standard base64 at one width) is a blob, so without this every id but the last showed.
BLOB_RULES = {'aws-key-id'}


def blob_hits(s, st):
    """scan() for file data (a blob, a data URL): only the stored values (whole, as the known rule finds them) and
    the tokens whose fixed header is 8 or more characters (PUBLIC_HEADERS), which a chance run of base64 can't make:
    a given 8-character header in 2 MB of random base64 ~7e-9, AIza and 35 characters (google-api-key's whole match)
    ~4% (3.9% in theory; 3.8% measured in 100 GB of random base64, 2 MB at a time).
    A token with a shorter header glued onto a blob (ghp_, AIza...) is not found. Cost, on file data with
    2,000 stored values of 24 to 40 characters (looks_like_blob and blob_hits): 0.2 s of CPU per MB, against 1.4 to 1.6 s
    for the same text scanned as text.
    The last line of data with lines (wrapped base64, or one long line and more) gets every rule: it is where
    other output sits (`base64 -w0 f; echo; echo $GITHUB_TOKEN`), and a chance match in one line of 76 random
    characters is ~2e-6."""
    hits = []
    cut = s.rstrip().rfind('\n') + 1
    if cut:
        hits += [(cut + a, cut + b, order, name, val) for a, b, order, name, val in scan_hits(s[cut:])]
        s = s[:cut]
    for order, (name, rule, grp, check) in enumerate(RULES):
        if name != 'known' and name not in PUBLIC_HEADERS and name not in BLOB_RULES:
            continue
        rx = rule.on(s, s)  # none of these rules is case-blind
        if rx is None:
            continue
        if name == 'known':
            hits += [(m.start(), m.end(), order, name, known_value(m.group())) for m in rx.finditer(s)]
        elif name in PUBLIC_HEADERS:
            hits += [(m.start(), m.end(), order, name, m.group()) for m in rx.finditer(s)
                     if m.group().startswith(PUBLIC_HEADERS[name])]
        else:
            hits += [(m.start(), m.end(), order, name, m.group()) for m in rx.finditer(s)]
    return counted(merge_hits(hits), st)


# Kept as written by a run and the hook: signatures over the text next to them (Claude's signature, pi's
# thinkingSignature, Gemini's thoughtSignature), encrypted reasoning (encrypted_content, reasoningEncryptedContent) and
# base64 file data. A signature holding JSON (pi's reasoning item) is read: its text is redacted, its encrypted parts
# and an opaque signature are not (walk()). Only under an identifier key, ASCII letters, digits, `_`, `.` and `-`:
# every key this is for is one, while Claude Code keys an AskUserQuestion's answers and annotations by the question's
# text, so the answer to a question holding "encrypted" or ending in "signature" (`Should it be encrypted?`, a one-word
# `encrypted?`, CJK text) must not be kept. Linear: anchored, one pass for the class and one for each choice.
SKIP_KEY = re.compile(r'(?ai)\A(?=[A-Za-z0-9_.\-]+\Z)(?:.*signature\Z|.*encrypted|base64\Z)')
# Set by `check` alone, before its pool forks: the masker (json_spans) then reads what walk() keeps, as file
# data when it is file data by its shape or one line of over KEPT_BLOB_MIN characters of base64 alone, unless it starts
# as a private key's body (KEY_START), and as text otherwise. A run
# keeps those values as they are, since changing one can break its record (a session whose thinking no longer matches
# its signature may not resume); a check only answers whether a secret is there.
SCAN_KEPT = False
# 256: longer than every token rule's shortest match (the longest of those, fcm-server-key's 152: AAAA, 7, `:APA91b`,
# 134; of base64 characters alone, x-bearer-token's 80; computed from TOKEN_RULES), so a token of 256
# characters or fewer stored whole as a kept value is read as text and found. 22 of the 28 rules have no maximum, so a
# short-header token of over 256 characters of base64 alone stored whole is file data and not found. Over it, a
# kept value of base64 alone on one line is a signature, encrypted reasoning or image data: were it read as text,
# url-safe base64 (OpenAI's encrypted_content, pi's signatures) would trip the short-header rules (ghp_, hf_, r8_, gsk_,
# npm_ ...) by chance 0.30 times per MB (591 in 2,000 MB of random characters), ~8e-5 per value of 256, and one chance
# hit in a history that a push sends whole would block every later push. So such a value gets the file-data rules
# (blob_hits): a short-header token glued inside it is not found.
KEPT_BLOB_MIN = 256
# A kept value that starts as a private key's body is read as text, whatever its length: a one-line PKCS#8, encrypted
# PKCS#8 or OpenSSH body stored whole (under `encryptedKey`, `encrypted_private_key`, `base64`) can be over 256
# characters of base64 alone (an RSA one is; a P-256 or Ed25519 PKCS#8 one is not, and is text by its length), and
# blob_hits runs no private-key rule. The start is the private-key rule's own headless one (STRICT, ALONE): OpenSSH's
# magic or a DER start, after an optional `+`, there a diff's marker, kept here so that every value the rule could start on
# at its first character reaches it. KEY_START tests the value's first character only: a key's body glued after other
# characters inside a long kept value (`KEY=`, `a-`) is file data and is not found, just as a short-header token glued
# onto file data is not. No real kept value over 256 characters seen so far starts so; a random one does about 5e-10 of
# the time.
KEY_START = re.compile(r'\+?(?:' + MAGIC + '|' + DER + ')')


# What says which kind of thing a session's record is (`tool_use`, `assistant`): read as a field's name is (kind_scan), for
# a stored value that is the same word, masked there, would leave a session that can't be read any more. Not `id`: a
# service's answer can hold a key under it.
KIND_KEYS = {'type', 'role'}
# What `data` beside a MIME type holds when it is a file's bytes: base64 from end to end, wrapped or not, its padding at the
# end alone (with `=` anywhere, the `.env` lines of a text file under `data` passed as a file's bytes)
FILE_DATA = re.compile(r'[A-Za-z0-9+/_\-\r\n]*+=*+[\r\n]*+')


class Obj(dict):
    """A parsed JSON object that also keeps its pairs in document order, duplicate keys included (as a dict the last
    one wins, as in JSON.parse). The masker and every JSON config reader parse with it: an earlier duplicate's value is
    on disk too."""
    def __init__(self, pairs):
        super().__init__(pairs)
        self.pairs = pairs


def walk(o, skip=False):
    """Every string of a parsed JSON container, in document order and keys included, as (what, container, key,
    value). what is 'key' (the hook leaves it; the masker, which lines the strings up with the text, masks a token in it),
    'kind' (a record's `type` or `role`, KIND_KEYS), 'keep', 'text' (redact it), 'blob' (file data: only blob_hits()'
    rules) or 'json' (JSON inside a string). One walker decides for the hook (redact_obj) and the masker (json_spans). Never
    redacted: signatures over the text next to them, encrypted reasoning and base64 file data in an image or document block.
    pi stores some providers' reasoning as JSON in thinkingSignature (openai-responses: the whole reasoning item, with
    its summary text; openai-completions: reasoning_details): that text is redacted, its encrypted parts and an opaque
    signature are not."""
    if isinstance(o, dict):
        skip_data = not skip and (o.get('type') in ('base64', 'image', 'document', 'redacted_thinking') or any(
            m in o for m in ('mimeType', 'media_type', 'mime')))
        for k, v in (o.pairs if isinstance(o, Obj) else o.items()):
            yield 'key', o, k, k
            if not skip and SKIP_KEY.search(k):
                if isinstance(v, str) and 'encrypt' not in k.lower() and v.lstrip()[:1] in ('{', '['):
                    yield 'json', o, k, v
                elif isinstance(v, str):
                    yield 'keep', o, k, v
                else:
                    yield from walk(v, True)
            elif skip or k == 'data' and skip_data and (not isinstance(v, str) or FILE_DATA.fullmatch(v)):
                if isinstance(v, str):
                    yield 'keep', o, k, v
                else:
                    yield from walk(v, True)
            elif isinstance(v, str):
                yield ('kind' if k in KIND_KEYS else 'blob' if looks_like_blob(v) else 'text'), o, k, v
            elif isinstance(v, (dict, list)):
                yield from walk(v)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            if isinstance(v, str):
                yield ('keep' if skip else 'blob' if looks_like_blob(v) else 'text'), o, i, v
            elif isinstance(v, (dict, list)):
                yield from walk(v, skip)


@functools.lru_cache(4096)
def secret_key(k):  # a key of a parsed object that the key-value rules take for a secret's name (`password`, `apiKey`)
    return re.search(KEYWORD + r'\Z', k) is not None


def named_scan(c, k, v, st):
    """scan() of v, the string under k of c, a parsed object or list. In an object a value stands apart from its name, so
    `{"password": "..."}` met no rule that needs both, and `check` called a config that holds one clean: unless a hit on v
    alone covers it whole, v is also what a text's `k="v"` gives the key-value rules, a hit whole or none. That one takes
    the place of v's own hits (an AWS key id before a colon, a stored word before a password), so that one value counts
    once; the stored values that those held whole are still named."""
    groups = found_in(v)
    if isinstance(c, dict) and secret_key(k) and [g[:2] for g in groups] != [[0, len(v)]]:
        at = len(k) + 2
        if any(a <= at and b >= at + len(v) and h[3] == 'key-value' for a, b, h, _ in scanned(f'{k}="{v}"')):
            # with the stored keys that v's own hits held whole, and one that a hit names cut (its widest, g[2])
            held = [x for g in groups for x in g[3] + [g[2][4]] * (g[2][3] == 'known')]
            groups = [[0, len(v), (0, len(v), 0, 'key-value', v), held]]
    return counted(groups, st)


def kind_scan(s, st):
    """scan() of what a program tells its record by, a field's name or its `type` or `role`: a token can stand there
    (`{"ghp_...": "alice"}`), and so can a stored key. A stored word that is no key stays, as such a name (`username`) or in
    one (`tool_use` in `tool_use_id`): masked, the record can't be read any more. Left out before the count, so that a run
    and `check` count what they mask."""
    return counted([g for g in found_in(s) if g[2][3] != 'known' or key_shaped(s[g[0]:g[1]])], st)


def redact_obj(o, st):
    """The hook's path: each string walk() says to redact gets markers, in place."""
    for what, c, k, v in list(walk(o)):
        if what in ('text', 'blob', 'kind'):
            groups = named_scan(c, k, v, st) if what == 'text' else kind_scan(v, st) if what == 'kind' else blob_hits(v, st)
            nv = marked(v, groups, st) if groups else v
            if isinstance(c, dict):
                if nv != v:
                    c[k] = nv
            else:
                c[k] = nv
        elif what == 'json':
            try:
                inner = json.loads(v)
                list(walk([inner]))  # as deep as the call below goes: Python 3.14's json reads deeper than walk() can
            except (ValueError, RecursionError):  # not JSON, or nested too deep: kept as written
                continue
            if isinstance(inner, (dict, list)):
                before = st.total
                redact_obj(inner, st)
                if st.total != before:  # with no hit it stays as written, byte for byte
                    c[k] = dump(inner).decode('utf-8')


LONE_SURROGATE = re.compile('[\ud800-\udfff]')


def dump(o, indent=None):
    s = json.dumps(o, ensure_ascii=False, separators=(',', ':') if indent is None else None, indent=indent)
    # A lone surrogate can only sit inside a JSON string: escape it the way JSON.stringify does.
    return LONE_SURROGATE.sub(lambda m: f'\\u{ord(m.group()):04x}', s).encode('utf-8')

# ---------------------------------------------------------------- masks ----------------------------------------
# A stored file is never re-serialized: each secret is overwritten where it is by a mask of the same byte length,
# plain ASCII with no quote or backslash, so a JSON string stays a JSON string and every other byte stays as written.
# In valid JSON, scanned from the start, exactly its strings, in order (an unrolled loop: no backtracking).
STR_TOKEN = re.compile(r'"[^"\\]*+(?:\\.[^"\\]*+)*+"', re.S)
# One decoded character per match, as json decodes: a surrogate pair written as two escapes is one character.
UNIT = re.compile(r'\\u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2}|\\u[0-9a-fA-F]{4}|\\.|.', re.S)
HEAD = '[' + 'REDACTED:'
SHORT = 's'  # the label of a secret too short for its own name or its kind


def mask(n, labels):
    """n bytes of ASCII with no quote or backslash, for a secret of n bytes. The first of labels (the secret's own
    name, then its kind) or `s` that fits, whose mask today's MARKER matches and no rule does: the head, the label,
    `-` padding (MARKER's label classes both hold it) and `]`. The shortest is 12 bytes (head, one character, `]`),
    the shortest text MARKER recognises; under it, or when no label passes, n stars."""
    for label in (*labels, SHORT):
        if len(HEAD) + len(label) + 1 <= n:
            k = HEAD + label + '-' * (n - len(HEAD) - len(label) - 1) + ']'
            # The check is one scan of a few dozen bytes: a label taken from a file name (keys/sk-proj-...) padded
            # with dashes can look like a token, and a mask a rule matches would be masked again every run.
            if k.isascii() and MARKER.fullmatch(k) and not scan(k, Stats()):
                return k.encode()
    return b'*' * n


def labels_of(name, val):
    """A hit's labels, its own first: a stored value's source, then its kind."""
    if name != 'known':
        return (name,)
    return 'known:' + KNOWN[val], 'known'


def text_spans(s, st, c=None, k=None):
    """(start, end, labels) of the secrets in s, with each one's sample noted in st as the hook would; c and k, where s
    stands in a parsed document (named_scan)."""
    groups = named_scan(c, k, s, st)
    note_samples(s, groups, st)
    return [(a, b, labels_of(name, val)) for a, b, name, val in groups]


def json_spans(text, st):
    """(start, end, labels) character spans of text, a JSON document, to mask: every string walk() says to redact
    (in a check, SCAN_KEPT, every string it keeps too), mapped to the text as written (each span covers whole escapes),
    JSON inside a string through the outer string's escapes. None when text is not JSON. ValueError when a string token
    and its decoded string disagree."""
    try:
        walked = list(walk([json.loads(text, object_pairs_hook=Obj)]))
    except (ValueError, RecursionError):  # not JSON, or nested too deep for json or walk(): the rules on it as text
        return None
    found, tokens = [], STR_TOKEN.finditer(text)
    for what, c, k, s in walked:
        tok = next(tokens, None)
        if tok is None:
            raise ValueError('fewer string tokens than strings')
        if what == 'json':
            spans = json_spans(s, st)  # None: a signature that only looks like JSON, an opaque value: kept
            if spans is None and SCAN_KEPT:
                what = 'keep'
        if what == 'keep' and SCAN_KEPT:  # a check reads what a run keeps
            what = 'blob' if not KEY_START.match(s) and (
                looks_like_blob(s) or (len(s) > KEPT_BLOB_MIN and BLOB_CHARS.fullmatch(s))) else 'text'
        if what == 'text':
            spans = text_spans(s, st, c, k)
        elif what in ('key', 'kind'):
            groups = kind_scan(s, st)
            note_samples(s, groups, st)
            spans = [(a, b, labels_of(name, val)) for a, b, name, val in groups]
        elif what == 'blob':
            groups = blob_hits(s, st)
            note_samples(s, groups, st)
            spans = [(a, b, labels_of(name, val)) for a, b, name, val in groups]
        elif what != 'json':
            continue
        if not spans:
            continue
        a0, b0 = tok.start() + 1, tok.end() - 1
        if '\\' not in text[a0:b0]:  # no escape: one character per character
            if b0 - a0 != len(s):
                raise ValueError('string token and decoded string disagree')
            found += [(a0 + a, a0 + b, lab) for a, b, lab in spans]
            continue
        # Only the spans' first and last characters are looked up: a list of every character's span cost ~130 bytes a
        # character (1.4 GB for a 10 MB string).
        need = sorted({a for a, _, _ in spans} | {b - 1 for _, b, _ in spans})
        at, i, count = {}, 0, 0
        for count, u in enumerate(UNIT.finditer(text, a0, b0), 1):
            if i < len(need) and need[i] == count - 1:
                at[count - 1] = u.span()
                i += 1
        if count != len(s):
            raise ValueError('string token and decoded string disagree')
        found += [(at[a][0], at[b - 1][1], lab) for a, b, lab in spans]
    return found


def byte_masks(text, spans):
    """[(byte offset, mask)] for character spans of text (decoded with surrogateescape)."""
    out, pos_c, pos_b = [], 0, 0
    for a, b, labels in sorted(spans):
        pos_b += len(text[pos_c:a].encode('utf-8', 'surrogateescape'))
        n = len(text[a:b].encode('utf-8', 'surrogateescape'))
        out.append((pos_b, mask(n, labels)))
        pos_b, pos_c = pos_b + n, b
    return out


def chunk_masks(raw, st, as_json):
    """([(offset in raw, mask)], problem) for one chunk of a file (a JSONL line, a whole file). as_json: masked only
    inside the strings walk() says to redact, unless raw is no JSON (a broken line), when the rules run on it as
    written, as they do on text. problem is 'error json-map' when our map of a line's strings is wrong (a bug walk()
    and STR_TOKEN can't make on json.loads' output): nothing is written there, and the file is retried with the error
    shown."""
    text = raw.decode('utf-8', 'surrogateescape')
    if as_json:
        try:
            spans = json_spans(text, st)
        except ValueError:
            return [], 'error json-map'
        if spans is not None:
            return byte_masks(text, spans), None
    return byte_masks(text, text_spans(text, st)), None

# ---------------------------------------------------------------- the write ------------------------------------
# A stored file is never renamed or truncated: another program may append to it, or cut a line out of it, at any
# time. The masks go in with pwrite under a write lease (F_SETLEASE F_WRLCK), which the kernel grants only while no
# other process has the file open, and which holds back every other open() and truncate() of it until we release.


def digest(chunk):  # what an edit keeps of its chunk, to compare it with the file under the lease: 32 bytes
    import hashlib
    return hashlib.sha256(chunk).digest()


def prefix_hash(f, n):
    """A sha256 of the next n bytes of f, or None when f ends before them."""
    import hashlib
    h = hashlib.sha256()
    while n:
        b = f.read(min(n, 1 << 20))
        if not b:
            return None
        h.update(b)
        n -= len(b)
    return h


def scan_edits(path, st0, st, resume=None, before=None, since=0):
    """(edits, size, problem) from one read through a read-only fd, closed before anything is written: edits are
    (offset, length, the chunk's digest, complete, [(offset in chunk, mask)]). A chunk is a JSONL line, a .json file
    whole (its masks keep it JSON only all together), or one secret in other text; it is complete when it ends at the
    last newline or before. A JSONL file is read a line at a time and an edit keeps a digest, not the line, so a
    worker's memory follows the longest line, not the file. edits is None when path is no longer st0's file. st.lines
    gets the line each mask starts on, counted in the bytes this read took (`check` names them).

    A JSONL line is scanned on its own, so a file that only grew needs only its new lines: resume is (offset,
    sha256 hex) of the bytes an earlier run scanned, and the read starts at offset when the file's first offset bytes
    still hash so; otherwise it reads the file whole. before is [st_dev, st_ino, st_size] of the file as main found it
    before this run read its secrets. st.point is then [offset, sha256 hex] for the next run: the prefix it resumed
    after, and the complete lines read after it that end within that size (none when path is another file now, renamed
    over since). The hash alone says whether a file's first offset bytes are ones a run scanned, whatever file holds
    them; a point is worth keeping only from a clean scan (main keeps it for status 'clean' alone), as a scan with
    masks left to write leaves a secret in the bytes it covers.

    In a key search (FRESH), text an earlier run scanned is only searched for the new values, a JSONL line or another
    file whole at a time, and scanned where one may be: a file not changed since `since`, for which the scan gives no
    point (st.point None; main keeps the old one only when the file comes out clean), and what lies before the point of
    one that changed."""
    import hashlib
    edits, size, problem = [], 0, None
    with open(path, 'rb') as f:
        now = os.fstat(f.fileno())
        if (now.st_dev, now.st_ino) != (st0.st_dev, st0.st_ino):
            return None, 0, None
        seen = float('inf') if FRESH and now.st_ctime_ns < since else 0  # where the text an earlier run scanned ends
        if path.endswith('.jsonl'):
            h = None
            if resume and not seen:
                h = prefix_hash(f, resume[0])
                if h is not None and h.hexdigest() == resume[1]:
                    size = resume[0]
                else:  # rewritten, cut or shorter: read it whole
                    h = None
                    f.seek(0)
            h = h or hashlib.sha256()
            end, hashing = size, True
            if FRESH and size:  # the lines before the point are read too
                seen, size = size, 0
                f.seek(0)
            bound = before[2] if before and list(before[:2]) == [now.st_dev, now.st_ino] else 0
            for line, raw in enumerate(f, 1):
                ms, p = chunk_masks(raw, st, True) if size >= seen or may_hold_fresh(raw) else ([], None)
                problem = problem or p
                if ms:
                    edits.append((size, len(raw), digest(raw), raw.endswith(b'\n'), ms))
                    st.lines += [line] * len(ms)  # a line holds no newline but its last byte: every mask starts on it
                size += len(raw)
                # Bytes past bound may have been written after this run's secrets were read, as a token minted
                # meanwhile: out of the point, the next run reads them again with the secrets it reads, as it reads a
                # file that changed during a run. That holds for a file that only grew since the walk; one cut or
                # rewritten in place since can hold such bytes below bound, and they wait for a full pass or a change
                # of the file's earlier bytes.
                if size <= seen:
                    pass  # in the point already
                elif hashing and raw.endswith(b'\n') and size <= bound:
                    h.update(raw)
                    end = size
                else:
                    hashing = False
                if not raw.endswith(b'\n'):
                    # The end of the file when the read reached it. A line still being written in pieces (Node
                    # writes one over 512 KiB so, the fd held between them) goes on after it: read on, and its rest
                    # would be a "complete" chunk that is no JSON alone, masked as text, image data and all.
                    break
            st.point = [end, h.hexdigest()] if seen < float('inf') else None
        else:
            raw = f.read()
            if seen and not may_hold_fresh(raw):
                return [], len(raw), None
            size, complete = len(raw), raw.rfind(b'\n') + 1
            as_json = path.endswith('.json')
            ms, problem = chunk_masks(raw, st, as_json)
            line, at = 1, 0
            for o, _ in ms:  # in offset order (byte_masks')
                line, at = line + raw.count(b'\n', at, o), o
                st.lines.append(line)
            if as_json:
                # One document, final only as a whole: complete is None, masked only when the file's size under
                # the lease is the scan's. A read in the middle of a rewrite can end at a newline and still be a
                # prefix, no JSON alone, masked as raw text, image data and all.
                edits = [(0, len(raw), digest(raw), None, ms)] if ms else []
            else:
                edits = [(o, len(k), digest(raw[o:o + len(k)]), o + len(k) <= complete, [(0, k)]) for o, k in ms]
    return edits, size, problem


def put(fd, mask, orig, at):
    """pwrite a mask whole or not at all. The kernel can write part of it and return the count without an error
    (a full disk, an extent shared by a reflink copy that the overwrite must copy): then what it wrote is put back as
    it was, on blocks that are already the file's own so it needs no new space, and the write fails as ENOSPC. Half a
    mask would leave the secret's tail on disk, past any rule, behind a count that says it was masked."""
    w = os.pwrite(fd, mask, at)
    if w != len(mask):
        done = 0
        while done < w:
            done += os.pwrite(fd, orig[done:w], at + done)
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def commit(path, st0, edits, size, keep_times=True):
    """Write the edits' masks into path, under a write lease. Returns (masks written, status): 'changed', 'busy'
    (the file changed, another process has it open, it can't be leased, or the lease was broken: the rest waits for
    the next run) or 'busy: last line open' (a last line without its newline that grew since the scan).

    keep_times: the file gets its times back. In the agents' own stores it does, however the run was started (process),
    as `claude -c` goes on with the session whose file was written last. Not a file anywhere else, which --paths names:
    what watches such a folder, a backup tool, tells a changed file by its size and write time, and a mask it never saw is
    missing from the backup."""
    fd = os.open(path, os.O_RDWR)  # never O_APPEND: pwrite would append
    try:
        pre = os.fstat(fd)
        if (pre.st_dev, pre.st_ino) != (st0.st_dev, st0.st_ino):
            return 0, 'busy'  # replaced since the scan
        # Every chunk read and compared once before the lease: a changed one is dropped without leasing, and the
        # reads under the lease are cache hits.
        todo = [e for e in edits if digest(os.pread(fd, e[1], e[0])) == e[2]]
        changed = len(edits) - len(todo)
        if not todo:
            return 0, 'busy'
        try:
            fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_WRLCK)
        except OSError:
            # Somebody has it open (EAGAIN), or this filesystem or caller can't lease (EINVAL, EACCES, ENOLCK).
            # Without the lease a program that cuts a line out (Claude Code does, and so does pi's rewrite) could
            # strike between our check of a chunk and our write, and a mask would land in another line: the next run.
            return 0, 'busy'
        n = waited = stopped = 0
        failed = None  # an OSError under the lease (EIO, ENOSPC): the masks before it are on disk and count
        try:
            try:
                # No open() of any path from here to the release: the lease would hold our own open back for
                # lease-break-time (45 s). Only calls on fd: fstat, fcntl, pread, pwrite and utime(fd).
                now = os.fstat(fd)
                for off, length, want, complete, ms in todo:
                    # Nobody else has the file open: a last line without its newline is final, unless it grew since
                    # the scan (a writer added to it and closed): then the next run.
                    if not (complete or now.st_size == size):
                        if complete is None:
                            changed += 1  # a .json file that grew since the read: read it again, whole
                        else:
                            waited += 1
                        continue
                    # Compared again under the lease: nobody can write until we release, so what matches now is what
                    # the masks go over.
                    raw = os.pread(fd, length, off)
                    if digest(raw) != want:
                        changed += 1
                        continue
                    if fcntl.fcntl(fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK:
                        stopped = 1  # an opener waits, or the kernel broke the lease (a stall past lease-break-time)
                        break
                    for o, k in ms:
                        put(fd, k, raw[o:o + len(k)], off + o)
                        n += 1
                if n and keep_times and fcntl.fcntl(fd, fcntl.F_GETLEASE) == fcntl.F_WRLCK:
                    # Nobody else can have written since `now`: the only change is ours. atime as it was before our own
                    # scan read the file (relatime moves it on some reads).
                    os.utime(fd, ns=(st0.st_atime_ns, now.st_mtime_ns))
            except OSError as e:  # any call under the lease (a compare read, a pwrite, the time restore)
                failed = e
        finally:
            try:
                fcntl.fcntl(fd, fcntl.F_SETLEASE, fcntl.F_UNLCK)
            except OSError:  # EAGAIN: the kernel already broke it
                pass
        if n:
            try:
                os.fsync(fd)  # after the release, so a waiting opener never waits for the disk
            except OSError as e:
                failed = failed or e
        if failed:
            return n, 'error ' + errno.errorcode.get(failed.errno, type(failed).__name__)
        # Every chunk left from the read-back was dropped, waited, stopped or written: n is 0 only with a reason.
        return n, 'busy' if changed or stopped else 'busy: last line open' if waited else 'changed'
    finally:
        os.close(fd)


# Filesystems where a mask is never written. The lease holds back only the openers this kernel sees: on NFS and SMB/CIFS
# another client writes unseen; on FUSE (mergerfs included) and overlayfs the file is also reachable as another inode, a
# branch or a lower path. Seen on mergerfs: the lease through the mount is granted, and an O_TRUNC
# open of the same file through its branch path returns without breaking it, so a mask could land in another line.
NO_LEASE_FS = re.compile(r'fuse(?:blk|\..*)?|nfs4?|cifs|smb3?|smbfs|overlay')
MOUNTINFO = '/proc/self/mountinfo'


@functools.lru_cache(maxsize=None)
def mounts():
    """[(mount point, filesystem type)] from mountinfo, longest mount point first, and of two at one point (a FUSE behind
    systemd's autofs) the later, which hides the other. Field 5 is the mount point (octal
    escapes for spaces and the like), and the type follows the `-` that ends the optional fields."""
    out = []
    with open(MOUNTINFO) as f:
        for line in f:
            fields = line.split()
            point = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), fields[4])
            out.append((point, fields[fields.index('-') + 1]))
    return sorted(reversed(out), key=lambda m: -len(m[0]))


def fs_type(path):
    """The filesystem type path is on: its mount is the longest mount point that holds it. By path, not st_dev: an
    overlayfs file can show its lower layer's st_dev, and a btrfs subvolume has an st_dev no mount line names."""
    path = os.path.realpath(path)
    for point, fs in mounts():
        if path == point or path.startswith(point.rstrip('/') + '/'):
            return fs
    return None


def mask_file(path, st0, st, apply, resume=None, before=None, since=0, keep_times=True):
    """Scan path for secrets and, with apply, mask them in place. Returns (masks written, status). resume, before and
    since: scan_edits'; keep_times: commit's."""
    edits, size, problem = scan_edits(path, st0, st, resume, before, since)
    if edits is None:
        return 0, 'busy'
    if not edits or not apply:  # the dry run stops after the scan: read-only, no lease
        return 0, problem or ('would-change' if edits else 'clean')
    fs = fs_type(path)
    if fs and NO_LEASE_FS.fullmatch(fs):
        return 0, problem or f'busy: no lease on {fs}'
    n, status = commit(path, st0, edits, size, keep_times)
    return n, problem or status


def is_binary(path, stored=False):
    """Whether path is passed over as no text. stored: it lies in one of the agents' stores, where a command's output is text
    though a NUL ends each of its entries (`env -0`, `cat /proc/PID/environ`, `find -print0`), if what it starts with is
    UTF-8 (holds_text)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in BINARY_EXT:
        return True
    return holds_nul(path) and not (stored and ext in ('.output', '.txt', '.log') and holds_text(path))


def holds_text(path):
    """Whether a file's first 64 KB are UTF-8, NULs and all, as those of `env -0` are and those of a picture or an archive
    are not: read as text, 100 MB of random bytes took a run 207 s of CPU and 1.7 GB, and got 5 false masks."""
    with open(path, 'rb') as f:
        head = f.read(65536)
    try:
        head.decode('utf-8')
    except UnicodeDecodeError as e:
        return e.start > len(head) - 4  # a character that the read's end cuts
    return True


def holds_nul(path):
    with open(path, 'rb') as f:
        return b'\x00' in f.read(65536)


def scrub_value(v, st):
    """A database value with its secrets redacted, or None if it holds none. JSON stays JSON."""
    if not isinstance(v, str):
        return None
    before = st.total
    if v.lstrip()[:1] in ('{', '['):
        try:
            box = [json.loads(v)]
            list(walk([box]))  # as deep as redact_obj goes, a call further down
        except (ValueError, RecursionError):  # not JSON, or nested too deep for json or walk(): the rules on it as text
            box = None
        if box is not None:
            redact_obj(box, st)
            return dump(box[0]).decode('utf-8') if st.total != before else None
    new = redact(v, st)
    return new if new != v else None


def db_scan(path, st, tables):
    """(table, column, rowid, old, new) for every DB_COLUMNS value holding a secret; tables counts them."""
    conn = sqlite3.connect(db_uri(path), uri=True, timeout=30)
    try:
        changes = []
        for table, col in DB_COLUMNS:
            if col not in {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}:
                continue  # no such table or column in this opencode version
            for rowid, v in conn.execute(f'SELECT rowid, "{col}" FROM "{table}" WHERE "{col}" IS NOT NULL'):
                before = st.total
                new = scrub_value(v, st)
                if new is not None:
                    changes.append((table, col, rowid, v, new))
                    tables[f'{table}.{col}'] += 1
                    tables[f'{table}.{col} redactions'] += st.total - before
        return changes
    finally:
        conn.close()


def db_apply(path, changes):
    """Write changes in short transactions, each row only if it still holds what was scanned (opencode may have
    rewritten it meanwhile: that row is left for the next run).
    Returns (updated, skipped)."""
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)  # waiting for opencode's lock is fine
    try:
        # Freed space is zeroed: if VACUUM can't run this time (opencode busy), the old text is still gone from
        # every page we rewrote once the WAL is checkpointed.
        conn.execute('PRAGMA secure_delete=ON')
        updated = skipped = 0
        for table, col, rowid, old, new in changes:  # one row per transaction: opencode never waits long on us
            conn.execute('BEGIN IMMEDIATE')
            try:
                cur = conn.execute(f'UPDATE "{table}" SET "{col}"=? WHERE rowid=? AND "{col}"=?', (new, rowid, old))
                conn.execute('COMMIT')
            except BaseException:
                conn.execute('ROLLBACK')
                raise
            updated += cur.rowcount
            skipped += 1 - cur.rowcount
        return updated, skipped
    finally:
        conn.close()


# A checkpoint or VACUUM holds the write lock while it waits for opencode's readers, and opencode's own writes
# give up after 5 s: so ours wait at most this long, and a held one is retried next run.
DB_SHORT_WAIT = 0.5


def db_vacuum(path):
    """Rebuild the database so the old text in freed pages and overflow chains is gone; seconds taken, or None when
    opencode holds the database (the next run tries again)."""
    conn = sqlite3.connect(path, timeout=DB_SHORT_WAIT, isolation_level=None)
    try:
        t = time.monotonic()
        conn.execute('VACUUM')
        return time.monotonic() - t
    except sqlite3.OperationalError as e:
        if 'locked' in str(e) or 'busy' in str(e):
            return None
        raise
    finally:
        conn.close()


def db_checkpoint(path):
    """Copy the WAL into the database and truncate it, so the old text in the WAL (and, after a VACUUM, the old
    pages of the file) is gone. False when a reader (a running opencode) holds it back: the next run tries again."""
    conn = sqlite3.connect(path, timeout=DB_SHORT_WAIT, isolation_level=None)
    try:
        return conn.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0] == 0
    except sqlite3.OperationalError as e:
        if 'locked' in str(e) or 'busy' in str(e):
            return False
        raise
    finally:
        conn.close()


# A file that is read whole (any but a JSONL file, which is read a line at a time) is held in memory, plain text at about 3
# times its size and coloured text at about 6: 1 GB of it takes 3 to 6 GB. One larger is named before it is read, as a run
# that a memory cap ends on it prints nothing more: that line says which file it was.
WHOLE_NAMED = 10**9


def process(job):
    """(path, store, status, the scan's Stats, masks written). job: (path, store, apply), and main adds mask_file's
    resume, before and since. A path that bears another file than main's walk saw, or a link, is left alone: a program
    that renames a new file over a key file (Claude Code does over ~/.claude.json), or another account that puts a link
    into a folder it can write, would otherwise have masks written into a file that nobody looked at."""
    path, store, apply, *where = job
    st = Stats()
    try:
        st0 = os.lstat(path)
        if stat.S_ISLNK(st0.st_mode) or where and where[1][:2] != [st0.st_dev, st0.st_ino]:
            return path, store, 'busy', st, 0
        if is_binary(path, store != 'other'):
            return path, store, 'binary', st, 0
        if st0.st_size > WHOLE_NAMED and not path.endswith('.jsonl'):
            print(f'claude-scrub: reading {shown(path)} whole: {st0.st_size / 1e9:.1f} GB', file=sys.stderr, flush=True)
        n, status = mask_file(path, st0, st, apply, *where, keep_times=store != 'other')
        return path, store, status, st, n
    except FileNotFoundError:
        return path, store, 'gone', Stats(), 0
    except Exception as e:
        return path, store, f'error {type(e).__name__}', Stats(), 0


def store_of(path):
    if path.startswith(HOME + '/'):  # as TARGETS writes it
        path = '~' + path.removeprefix(HOME)
    if path.startswith(f'/tmp/claude-{UID}/'):
        return 'task-outputs'
    if path.startswith('~/.pi/agent/'):  # pi-sessions, pi-missions
        return 'pi-' + path.removeprefix('~/.pi/agent/').split('/')[0]
    if path.startswith('/tmp/pi-'):  # pi's bash logs and subagent folders
        return 'pi-tmp'
    if path.startswith('~/.local/state/opencode/'):
        return 'opencode-state'
    if path.startswith('~/.local/share/opencode/'):  # opencode-db, opencode-log, opencode-shell, ...
        first = path.removeprefix('~/.local/share/opencode/').split('/')[0]
        return 'opencode-db' if first == 'opencode.db' else 'opencode-' + first
    if not path.startswith('~/.claude/'):
        return 'other'
    rel = path.removeprefix('~/.claude/')
    if rel.startswith('projects/'):
        if '/memory/' in rel:
            return 'memory'
        if '/tool-results/' in rel:
            return 'tool-results'
        if '/subagents/' in rel:
            return 'subagent-transcripts'
        return 'transcripts' if rel.endswith('.jsonl') else 'transcript-sidecars'
    return rel.split('/')[0].removesuffix('.jsonl')


def anothers(path):
    """Whether path lies in /tmp and another account owns it, or the first folder on the way to it: any account can make
    /tmp/claude-<uid> before Claude Code does, and link from there into a folder of this one's. A store in the home is
    cleaned whoever owns it, as a folder that a container shares may be another's."""
    return path.startswith('/tmp/') and any(os.lstat(p).st_uid != UID for p in ('/'.join(path.split('/')[:3]), path))


def files_under(targets, missed=None, own=False):
    """What files_in yields for each of targets (a run's TARGETS, or what --paths names): a name that is there as it is,
    any other read as a pattern (`app/[id]` is a folder's name; read as a pattern it masked `app/i`). missed is given
    (path, why) for a name that gives nothing, and for a folder that can't be listed. own, the program's own TARGETS: a
    match in /tmp counts only when this account owns it (anothers), and one that is simply not there is no miss."""
    missed = missed or (lambda path, why: None)
    absent = FileNotFoundError, NotADirectoryError

    def unlisted(e):  # os.walk's; a folder may go while the walk is on
        if not isinstance(e, absent):
            missed(e.filename, no_file(e))
    for t in targets:
        for p in ([] if os.path.lexists(t) else sorted(glob.glob(t))) or [t]:
            try:
                if own and anothers(p):
                    continue
                os.stat(p)
            except OSError as e:
                if not own or os.path.islink(p) or not isinstance(e, absent):  # a link: to a disk not mounted, say
                    missed(p, no_file(e))
                continue
            yield from files_in(p, unlisted)


def files_in(p, onerror=None, onlink=None):
    """p when it is a regular file, or, under p, a folder, with no pattern, every entry that is not a folder or a
    symlink: regular files, and FIFOs, sockets and devices too (`check` stats each and names those). `check` calls it
    on each path it is given, files_under on each match. A symlink given as p is followed (somebody's sessions moved to
    another disk); one under it is skipped, as its target is scrubbed under its own path. onerror: os.walk's, given the
    OSError of each folder it could not list; onlink, given the path of each symlink a folder's walk skips: to a
    file, to a folder (which os.walk lists but does not enter), or to nothing (a dangling link). `check` names what
    they report; a run passes over the links."""
    if os.path.isfile(p):
        yield os.path.realpath(p) if os.path.islink(p) else p
        return
    for d, subs, names in os.walk(p, onerror=onerror):
        for n in names:
            path = os.path.join(d, n)
            if not os.path.islink(path):
                yield path
            elif onlink:
                onlink(path)
        if onlink:
            for n in subs:
                if os.path.islink(os.path.join(d, n)):
                    onlink(os.path.join(d, n))


def changed_since(path, since_ns):
    try:
        return os.stat(path).st_ctime_ns >= since_ns  # ctime: a copy that kept an old mtime still counts
    except FileNotFoundError:
        return False


def db_changed_since(db, since_ns):
    """Whether a SQLite database was written: its own ctime, or its -wal's mtime, where newer writes wait. Not the
    -wal's ctime: root opening the database, even to read it (harvest, each run), gives the -wal the database's owner
    again, which moves that alone: every hourly run would then scan the whole database."""
    try:
        return changed_since(db, since_ns) or os.stat(db + '-wal').st_mtime_ns >= since_ns
    except FileNotFoundError:  # no -wal
        return False


def program_hash():  # a full pass follows any change to this program, a comment's too
    import hashlib
    with open(__file__, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def slow_hash(data, salt):
    """What the state keeps of the hand-kept secrets, never one itself: scrypt with a salt of the state's own, so a
    state file that leaks (an agent prints it) gives away no random value, but a common password within minutes to
    hours: if it was ever printed, change any password a person made up. n, r and p are the ones scrypt's author gives
    for an interactive login (2009): 16 MiB and 22 ms of CPU a guess, where a sha256 takes under 1 us. 16 bytes: no
    two values share one by chance."""
    import hashlib
    return hashlib.scrypt(data, salt=salt, n=2 ** 14, r=8, p=1, dklen=16).hex()


def fingerprint(fixed, salt):
    """One slow_hash of all the hand-kept secrets: a run that finds the last run's one computes no other (main)."""
    import hashlib
    h = hashlib.sha256()
    for v in sorted(fixed):
        h.update(v.encode('utf-8', 'surrogatepass') + b'\0')
    return slow_hash(h.digest(), salt)


def told_state(state):
    """The salt of the state's `known`, and its slow_hash per hand-kept secret of the last run; a new salt and None
    where the state has none that reads."""
    try:
        return bytes.fromhex(state['known']['salt']), set(state['known']['values'])
    except (KeyError, TypeError, ValueError):
        return os.urandom(16), None


def load_state(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    """Write the state durably: XFS keeps no order between a file's data and a rename over it, so after a hard
    reset a plain write-then-rename can leave an empty state.json. The data is fsynced before the rename and the folder
    that holds the new name after it."""
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp = f'{path}.{os.getpid()}{TMP_SUFFIX}'
    try:
        # 0600: only its owner reads it, as a common password can be guessed from what it holds of the hand-kept
        # secrets (slow_hash).
        with open(tmp, 'w', opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
            json.dump(state, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:  # a full disk, a kill: no temporary left behind (the state folder is never swept)
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


DENY_REASON = ('This edit would write a [REDACTED:…] marker or mask into the file (a stored transcript shows masks '
               "padded with `-`). It stands for a secret you can't see: written over the real value it destroys it, and "
               "in a new file it is no value. Edit around it: use an Edit whose old_string and new_string leave the secret's "
               'line out, copy a whole file with cp, or ask the user to make that change.')
# Claude's, opencode's and pi's tools that write files, their path keys, and the keys of text being replaced (a
# marker there is fine: it only has to match what Claude was shown).
WRITE_TOOLS = {'write', 'edit', 'multiedit', 'notebookedit', 'patch', 'apply_patch', 'applypatch'}
PATCH_TOOLS = {'patch', 'apply_patch', 'applypatch'}
PATH_KEYS = ('file_path', 'filePath', 'path', 'notebook_path')
OLD_KEYS = {'old_string', 'oldString', 'oldText', 'old_str'}
# Claude's and opencode's tool that asks the person something. Its result is what they typed or picked: like a prompt, it
# reaches the model as written, since a key given on purpose has to arrive. A run masks the stored copy.
ASK_TOOLS = {'askuserquestion', 'question'}


def strings(o, skip):
    if isinstance(o, dict):
        for k, v in (o.pairs if isinstance(o, Obj) else o.items()):
            if k not in skip:
                yield from strings(v, skip)
    elif isinstance(o, list):
        for v in o:
            yield from strings(v, skip)
    elif isinstance(o, str):
        yield o


def in_own_source(path):
    """Whether a file (its real path) lies in a copy of this program's source, whose tests and docs may hold redaction
    markers: a folder above it holds tests/test_claude_scrub.py."""
    folder = os.path.dirname(path)
    while not os.path.isfile(os.path.join(folder, 'tests/test_claude_scrub.py')):
        if folder == os.path.dirname(folder):  # `/`
            return False
        folder = os.path.dirname(folder)
    return True


def hook():
    """Claude Code hook mode: read one hook event on stdin and answer on stdout. It never fails the tool call:
    on any error it prints nothing, and the result passes through unchanged."""
    global KNOWN, RULES
    try:
        event = json.load(sys.stdin.buffer)  # UTF-8 whatever the locale: in GBK an accent ended the read
        name, tool = event.get('hook_event_name'), str(event.get('tool_name', '')).lower()
        if name == 'PostToolUse' and tool not in ASK_TOOLS:
            box, st = [event.get('tool_response')], Stats()
            try:
                KNOWN = harvest([])[0]
                RULES = compile_rules(KNOWN)
                redact_obj(box, st)
            except Exception:  # a store we don't write broke the stored values, in the reading or where a text has one
                KNOWN = {}     # compiled (Values): the token and value rules run over what is left, and st counts both
                RULES = compile_rules(KNOWN)
                redact_obj(box, st)
            if st.total:
                answer = {'hookEventName': 'PostToolUse', 'updatedToolOutput': box[0]}
                sys.stdout.buffer.write(dump({'hookSpecificOutput': answer}) + b'\n')
        elif name == 'PreToolUse' and tool in WRITE_TOOLS:
            ti = event.get('tool_input')
            ti = ti if isinstance(ti, dict) else {'input': ti}  # a patch tool may take its patch text whole
            rel = next((ti[k] for k in PATH_KEYS if isinstance(ti.get(k), str) and ti[k]), '.')
            cwd = event.get('cwd') if isinstance(event.get('cwd'), str) else os.getcwd()  # the session's folder
            target = os.path.realpath(os.path.join(cwd, os.path.expanduser(rel)))
            texts = strings(ti, OLD_KEYS | set(PATH_KEYS))
            if tool in PATCH_TOOLS:  # only the lines a patch adds; '-' and context lines are the old text
                texts = (line for t in texts for line in t.splitlines()
                         if line.startswith('+') and not line.startswith('+++'))
            if any(MARKER.search(t) for t in texts) and not in_own_source(target):
                answer = {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                          'permissionDecisionReason': DENY_REASON}
                sys.stdout.buffer.write(dump({'hookSpecificOutput': answer}) + b'\n')
        sys.stdout.flush()
    except Exception:
        pass
    return 0


CHECK_HIT, CHECK_UNREAD = 1, 3  # check's exit status: a file holds a secret; none does, but something went unread
# process()'s statuses for a file it did not read whole, as check names them; the others are named as they are
# (binary, gone, `error <type>`). With nothing to write, `busy` only means another file took the path meanwhile.
CHECK_WHY = {'busy': 'replaced while it was read'}
# --secret-file's help, a run's and check's alike (one reader, harvest's given()). What a pattern passes over is
# accepted, and the help says what that is.
SECRET_FILE_HELP = ("another file holding one secret per line (repeatable): a name or a glob pattern, dir/** for "
                    "every file under a folder (git's own files aside). A pattern reads only what it matches: where it "
                    "finds some file, it passes over, with no line, a "
                    "folder it cannot list in a glob's folder part and a match it cannot stat (a link to a target under a "
                    "folder it cannot enter), which only a non-root user meets (under dir/** both are named), and a name "
                    "holding [, * or ? is read as a pattern (k[1].txt reads k1.txt). A name or pattern that gives no "
                    "regular file is named as not read, and so is a binary file that it names by its own path (a NUL byte in its "
                    "first 64 KB; one that a pattern or dir/** finds holds no keys and is not named)")


def check():
    """`claude-scrub check PATH...`: does any of these files hold a secret? Each file given, and each file under a
    folder given, read whole with the rules and stored values a run reads (harvest, compile_rules) through the dry
    run's path (process, nothing written, no state), the JSON values a run keeps read too (SCAN_KEPT, KEPT_BLOB_MIN).
    One line per file holding a hit: its path, the line each hit starts on and the hits by rule, a stored value by its
    source's label; never a value or the text around it (this output can land in a transcript or a log). Then one line
    per thing not read (a file, a folder, a symlink, a secret source by its path or the name given) and why, and a
    summary."""
    import argparse

    def workers(text):  # 0 or fewer workers is a usage error, not a pool that fails inside the check
        try:
            n = int(text)
        except ValueError:
            n = 0
        if n < 1:
            raise argparse.ArgumentTypeError(f'a positive whole number, not {text!r}')
        return n
    ap = argparse.ArgumentParser(
        prog='claude-scrub check',
        description='Look for access tokens and passwords in files and write nothing: every file given, and every '
                    'file under a folder given, is read whole with the rules and stored secrets a run uses, so for '
                    'each regular file it reads it reports what `claude-scrub --dry-run --paths` would mask there. It '
                    'differs from such a run in four ways: a secret source among the paths (a --secret-file, say), '
                    'which a run passes over and a check reads and reports; the files of a file-history folder (the '
                    'copies for /rewind), the same; a value a run leaves alone in a .json or '
                    '.jsonl file (a signature, encrypted reasoning, an image\'s or document\'s data), which a check '
                    'reads too: as file data, with the rules a run gives file data, when it is one line of over 256 '
                    'characters of base64 alone or file data by its shape, unless it starts as a private key\'s body, '
                    'and as text otherwise; and opencode.db and its -wal, -shm and '
                    '-journal files, which a run reads through SQLite and a check, as they are binary, does not read '
                    '(an empty -wal, -shm or -journal reads clean). Each PATH is taken as given (no patterns); a '
                    '--secret-file is a name or a pattern, as for a run. A symlink inside a folder is not followed, and '
                    'is named when its target lies outside every PATH or names nothing. One line per file holding a secret, '
                    'naming the lines and the rules that hit (never the value), one per thing not read and why, then a summary.',
        epilog=f'Exit status: 0 when every file was read and none holds a secret; {CHECK_HIT} when a file holds '
               f'one; {CHECK_UNREAD} when none does but something was not read (binary, no such file, gone, '
               f'unreadable, not a regular file, a symlink not followed, replaced while it was read, an error, a '
               f'worker that died), a secret source was not (but for one that the program looks for by itself outside '
               f'your home folder and that your account may not read), or the check could not finish: a check that '
               f'skipped something does not call it clean. 2 is a usage error.')
    ap.add_argument('paths', nargs='+', metavar='PATH', help='files or folders to check (names as given, no patterns)')
    ap.add_argument('--secret-file', '--secrets-file', dest='secret_files', action='append', default=[],
                    metavar='FILE', help=SECRET_FILE_HELP)
    ap.add_argument('--workers', type=workers, default=os.cpu_count() or 1,
                    help='parallel scans (default: every core)')
    a = ap.parse_args(sys.argv[2:])
    try:
        return check_paths(a.paths, a.secret_files, a.workers)
    except Exception as e:
        # The type only: a message can quote a file's text. 3, could not finish, even after a hit line went out: the
        # check gave no whole answer, and a gate that lets some hits (1) pass must not take it for one of those
        print(f'claude-scrub check: could not finish: {type(e).__name__}', file=sys.stderr)
        return CHECK_UNREAD


def check_paths(paths, secret_files, workers):
    """check's work, once its arguments are parsed: prints its lines and returns its exit status."""
    global KNOWN, RULES, SCAN_KEPT
    SCAN_KEPT = True  # before the pool forks, as KNOWN and RULES: the workers read it
    KNOWN, _, per_file, _ = harvest(secret_files)
    RULES = compile_rules(KNOWN)
    # (what, why) for each thing not read: a secret source by its path, or the name given (its values unknown to the
    # rules; a --secret-file that gives no regular file is one, harvest's), a file, a folder, a symlink. A set: a path
    # given twice names a thing once. A file is read and counted once whatever its spelling (seen, below), but a path
    # given that is not read, and a link or a folder not read under one, is named once per spelling of the paths given
    # (`check /x/d ./d`, run in /x).
    unread = {(f'secrets from {source}', n) for source, n in per_file if isinstance(n, str)}
    roots = [os.path.realpath(given) for given in paths]

    def why(e):  # a file or folder the walk found, gone or unreadable by the time it was read
        return 'gone' if isinstance(e, FileNotFoundError) else f'error {type(e).__name__}'

    def onlink(link):
        # A symlink inside a folder given is not followed. Its target is read under its own name when it lies inside
        # what was given (a path given, or under a folder given); one outside, or that names nothing, is named.
        t = os.path.realpath(link)
        if not os.path.exists(t) or not any(t == r or t.startswith(os.path.join(r, '')) for r in roots):
            unread.add((link, 'a symlink, not followed'))
    jobs, seen = [], set()  # seen: the real path of each file met, which is read under the first spelling met
    for given in paths:
        target = os.path.realpath(given) if os.path.islink(given) else given  # a symlink given is read as its target
        try:
            mode = os.stat(target).st_mode
        except OSError as e:  # a path that names nothing is no clean file
            unread.add((given, no_file(e)))
            continue
        if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):  # a FIFO, a device: a read could wait for ever
            unread.add((given, 'not a regular file'))
            continue
        # Its own name, no pattern: a glob of a name holding [, * or ? lists the folder above, and finds nothing where
        # that folder can be entered but not listed
        for p in files_in(target, lambda e: unread.add((e.filename, why(e))), onlink):
            real = os.path.realpath(p)
            if real in seen:
                continue
            seen.add(real)
            try:
                st = os.stat(p)
            except OSError as e:
                unread.add((p, why(e)))
                continue
            if stat.S_ISREG(st.st_mode):
                jobs.append((p, store_of(os.path.abspath(p)), False, st.st_size))  # by the whole path, as a run does
            else:  # a FIFO would hold the read for ever
                unread.add((p, 'not a regular file'))
    jobs.sort(key=lambda j: -j[3])  # biggest first, as a run sends them

    read, hits = 0, []
    for path, _, status, st, _ in pooled([j[:3] for j in jobs], workers):
        read += status in ('clean', 'would-change')
        if st.lines:  # each mask a run would write: its line, and its hit by rule
            rules = collections.Counter({n: c for n, c in st.rules.items() if n != 'known'})
            for v, c in st.known.items():
                rules['known:' + KNOWN[v]] += c
            hits.append((path, len(st.lines), sorted(set(st.lines)), rules))
        if status not in ('clean', 'would-change'):
            unread.add((path, CHECK_WHY.get(status, status)))

    for path, n, lines, rules in sorted(hits, key=lambda h: h[0]):
        print(f'{shown(path)}: {n} hit{"s" * (n != 1)} on line{"s" * (len(lines) != 1)} {", ".join(map(str, lines))} '
              f'({", ".join(f"{shown(r)} {c}" for r, c in sorted(rules.items()))})')
    for what, reason in sorted(unread):
        print(f'{shown(what)}: not read: {reason}')
    print(f'claude-scrub check: read {read} files; {sum(h[1] for h in hits)} hits in {len(hits)} files; '
          f'{len(unread)} not read; known values: {len(KNOWN)}')
    return CHECK_HIT if hits else CHECK_UNREAD if unread else 0


def pooled(jobs, workers):
    """process() of each job in a pool of workers forked from this process (they inherit KNOWN and RULES), sent in
    the order given: (path, store, status, the scan's Stats, masks written) per job, as each finishes. A worker that
    dies (killed for its memory, a crash) breaks the pool: every file not finished yet, in any worker, is
    `error worker died` (a key search then saves no state of its own: main); multiprocessing.Pool would wait for ever. A kill by
    a memory cap set on the unit is ended by
    systemd (OOMPolicy=stop): the run stops with no state saved, and the next run reads the same files again."""
    import concurrent.futures as cf, multiprocessing
    # A lease break signals its holder with SIGIO, whose default action ends the process: the first program that
    # opens a file a worker holds a lease on would kill that worker. Set before the pool forks.
    signal.signal(signal.SIGIO, signal.SIG_IGN)
    with cf.ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context('fork')) as pool:
        futures, unsent = {}, []
        for i, job in enumerate(jobs):  # one file per task
            try:
                futures[pool.submit(process, job)] = job
            except cf.BrokenExecutor:  # a worker died while the rest were still going in
                unsent = jobs[i:]
                break
        for done in cf.as_completed(futures):
            try:
                yield done.result()
            except cf.BrokenExecutor:  # BrokenProcessPool
                yield futures[done][0], futures[done][1], 'error worker died', Stats(), 0
        # A test pins this: a worker that dies while files still go in ends the run
        for path, store, *_ in unsent:  # a JSONL job carries its resume point too
            yield path, store, 'error worker died', Stats(), 0


def main():
    global KNOWN, RULES, FRESH, FIXED
    program = program_hash()  # first: a file replaced while this run goes on must not pass for the one that scanned
    import argparse
    ap = argparse.ArgumentParser(
        description=__doc__.split('\n\n')[0],
        epilog='`claude-scrub hook` is the Claude Code hook mode (see README.md); `claude-scrub check PATH...` '
               'looks for secrets in files and writes nothing (`claude-scrub check -h`). Exit status: 0 when every '
               'file was read (a file being written is left for the next run), 1 when a file or folder could not be '
               'read or written, or a name given with --paths finds nothing. The files that this machine keeps its '
               'own secrets in are named in ~/.config/claude-scrub/sources, one a line (see README.md).')
    ap.add_argument('-n', '--dry-run', '--dryrun', dest='dry_run', action='store_true',
                    help='write nothing; show what would be redacted, with masked samples')
    ap.add_argument('--full', action='store_true', help='read every file, not only those changed since the last run')
    ap.add_argument('--secret-file', '--secrets-file', dest='secret_files', action='append', default=[],
                    metavar='FILE', help=SECRET_FILE_HELP)
    ap.add_argument('--paths', '--path', nargs='+', metavar='PATH',
                    help="scrub these files or folders instead of Claude's stores: a name that is there as it is, another as a "
                         'pattern (all read unless --state is given; none in a file-history folder, as /rewind writes its files '
                         'back over the live ones). A masked file outside the agents\' own folders keeps the time of that write')
    ap.add_argument('--state', metavar='FILE', help=f'where the last run is recorded (default {STATE})')
    # Every core, so that a run ends as soon as it can; a worker costs ~31 MiB plus its longest line and the strings it
    # remembers (scanned).
    ap.add_argument('--workers', type=int, default=os.cpu_count() or 1, help='parallel scans (default: every core)')
    a = ap.parse_args()

    started = time.time_ns()
    targets = a.paths or TARGETS
    # Walked before the secrets are read, so each file's size is from before: a run adds to a resume point only
    # lines that end within it, so in a file that only grew since, a token minted meanwhile is read again next run
    # with the secrets that run reads. A file cut or rewritten in place since can hold such bytes below it: they wait
    # for a full pass or a change of the file's earlier bytes.
    walked, copies, missed = [], 0, []
    for p in files_under(targets, lambda *miss: missed.append(miss), own=not a.paths):
        # The copies for /rewind (TARGETS), told by a folder they lie in, file-history in every Claude folder, and
        # passed over however they are named: a shell's `~/.claude/*` names them too. By the path as given and as
        # resolved: a file-history moved behind a link counts, and so does a link to one
        if a.paths and ('/file-history/' in os.path.abspath(p) or '/file-history/' in os.path.realpath(p)):
            copies += 1
            continue
        try:
            walked.append((p, os.lstat(p)))
        except OSError:  # gone since the walk
            continue
    KNOWN, keys, per_file, FIXED = harvest(a.secret_files)  # before the pool forks: the workers count by them
    # A file that secrets are read from is never written (READ_FROM). An entry of the list that was not read (the list
    # itself; a line that is wrong or finds no file, `<list> line N`) may name such a file: a writing run over named
    # folders would mask the real key in its own source, so it stops first. The default folders hold none.
    lost = [(source, n) for source, n in per_file if isinstance(n, str)
            and any(source == p or source.startswith(p + ' line ') for p in SOURCES.get('list', []))]
    if lost and a.paths and not a.dry_run:
        for source, why in lost:
            print(f'claude-scrub: nothing written: {source}: {why}. It names files that secrets are read from, and none of '
                  'those may be masked itself (--dry-run shows what a run would mask)', file=sys.stderr)
        return 1
    RULES = compile_rules(KNOWN)
    state_path = a.state or (None if a.paths else STATE)
    state = load_state(state_path) if state_path else {}
    salt, told = told_state(state)
    # Why this run reads every file ('' when it reads only what changed); the pass record's `why`, so an API: a word may
    # be added, never changed. An older version's state holds no `program`. A state of `retry` alone is no earlier run's:
    # it is what a first run that did not end noted before it wrote into a database (below).
    why = ('--full' if a.full else 'program' if state.keys() - {'retry'} and state.get('program') != program
           else 'no state' if told is None else '')
    since = None if why else state.get('started', 0) - SLACK_NS
    # A key change: which hand-kept secrets are new is read from the secrets, not from any file's times. Only when
    # their fingerprint moved is each one hashed (22 ms a value), and one whose hash the last run did not hold is new,
    # whatever its file did: this run searches the text scanned before for the new ones alone (scan_edits). One that is
    # gone starts no reading: text that was clean of it is clean without it.
    fp, hashes, fresh = fingerprint(FIXED, salt), told, []
    if state_path and state.get('fingerprint') != fp:
        hashes = {slow_hash(v.encode('utf-8', 'surrogatepass'), salt): v for v in FIXED}
        fresh = [] if why else [v for h, v in hashes.items() if h not in told]
    FRESH = fresh_rule(fresh) if fresh else None
    why = 'keys' if fresh else why
    # What the last run left. In a full pass too: no scan finds a database's owed clean-up again.
    retry = set(state.get('retry', []))
    # Where the last scan of each JSONL file ended: path -> [offset, sha256 hex of the bytes before offset]. The
    # hash alone says whether a file's first offset bytes are ones a run scanned clean, whatever file holds them. Only
    # while the program stays the same: a full pass reads every file whole. A key search keeps them: it looks for the new
    # values before each point too.
    points = state.get('points', {}) if since is not None else {}
    kept = {p: points[p] for p, _ in walked if p in points}  # the next state's; a clean scan replaces its file's

    # By name too: a program can have put a new file in a key file's place since the walk (process) or since the harvest,
    # and READ_FROM tells the one that was read
    sources = {os.path.realpath(source) for source, _ in per_file}
    jobs, dbs = [], []  # files for the pool; opencode databases, scrubbed row by row through SQLite
    for p, st in walked:
        # A file the secrets are read from (a login, a config) is never written, by any name; and regular files alone
        # are read: opening a FIFO waits for a writer, and a socket can't be opened
        if (st.st_dev, st.st_ino) in READ_FROM or not stat.S_ISREG(st.st_mode):
            continue
        base = os.path.basename(p)
        if base in ('opencode.db-wal', 'opencode.db-shm', 'opencode.db-journal'):
            continue  # SQLite's own files: read through the database
        # Left to read, whatever its times say: a file the last run could not finish, and a JSONL file the state holds no
        # point for (new; binary, which is opened and passed over; moved or restored into a store under a new name, its
        # ctime kept; back after a run walked without it). Both are read with no `since`
        left = p in retry or p.endswith('.jsonl') and p not in points
        if base == 'opencode.db':
            if why or p in retry or db_changed_since(p, since):
                dbs.append(p)
        elif (why or left or changed_since(p, since)) and os.path.realpath(p) not in sources:
            # The store by the whole path: a name given from inside ~/.claude is one of its sessions
            jobs.append((p, store_of(os.path.abspath(p)), not a.dry_run, points.get(p),
                         [st.st_dev, st.st_ino, st.st_size], 0 if left else since))
    size = {p: st.st_size for p, st in walked}
    jobs.sort(key=lambda j: -size[j[0]])  # biggest first, by the walk's sizes: a file gone since raises nothing here
    by_store = collections.defaultdict(collections.Counter)
    rules, known, samples, problems, top = collections.Counter(), collections.Counter(), [], [], collections.Counter()
    known_in = collections.Counter()  # (stored value, store) -> hits: the pass record's `stored` and `rotating`
    # Biggest first. A file a dead worker left is `error worker died` (pooled): it goes into retry, and the run ends
    # with its state saved and exit 1.
    for path, store, status, st, n in pooled(jobs, a.workers):
        by_store[store]['files'] += 1
        by_store[store][status] += 1
        if status == 'clean' and st.point:
            # Nothing to write: the next run may start where this scan ended. A file with masks to write, or not
            # finished, keeps its old point (but in a key search, below): the masks went in after it, and its lines are
            # read again from there.
            kept[path] = st.point
        if FRESH and status != 'clean':
            # A key search: a new value may stand before this file's point, left there or just masked, and the point
            # would be a fast hash of bytes that held it. Without one the next run reads the file whole.
            kept.pop(path, None)
        whole = status in ('changed', 'would-change')
        if not whole and n:  # some masks went in before the file turned busy: they count, and so does the file
            by_store[store]['written in part'] += 1
        if whole or n:
            by_store[store]['redactions'] += st.total if whole else n
            rules.update(st.rules)
            known.update(st.known)
            known_in.update({(v, store): c for v, c in st.known.items()})
            top[path] = st.total
            for s in st.samples:
                if sum(1 for x in samples if x[1] == s[0]) < 10:
                    samples.append((store,) + s)
        if status.startswith(('error', 'busy')):
            problems.append((status, path))

    db_tables, db_vacuum_times = collections.Counter(), []
    db_unread = []  # stores whose scan did not finish (db_scan raised): none of their hits count; the record names them
    for path in dbs:
        store, st = store_of(os.path.abspath(path)), Stats()  # by the whole path, as a file's
        by_store[store]['files'] += 1
        changes = None
        try:
            changes = db_scan(path, st, db_tables)
            # A database's hits, and the database itself, are counted now, as the scan found them, written or not: a
            # step below can fail after the masks are written, and the next run finds nothing, so the summary and the
            # pass record would never tell them. A write that fails before its first row counts too: this errs
            # towards telling (a file in the pool counts only once it has masks in it).
            if changes:
                by_store[store]['would-change' if a.dry_run else 'changed'] += 1
                by_store[store]['redactions'] += st.total
                rules.update(st.rules)
                known.update(st.known)
                known_in.update({(v, store): c for v, c in st.known.items()})
                top[path] = st.total
                for smp in st.samples:
                    if sum(1 for x in samples if x[1] == smp[0]) < 10:
                        samples.append((store,) + smp)
            if changes and not a.dry_run:
                # What is owed is written down before the step that makes it owed. Once the rows are masked no scan
                # tells that freed pages and the -wal still hold the old text, and this run may be cut off, or (a key
                # search) save no state: the last state is saved first, this database in its retry.
                if state_path:
                    retry.add(path)
                    save_state(state_path, {**state, 'retry': sorted(retry)})
                updated, skipped = db_apply(path, changes)
                by_store[store]['rows rewritten'] += updated
                if skipped:  # opencode rewrote them while we worked: read again next run
                    by_store[store]['rows changed meanwhile'] += skipped
                    problems.append(('busy: rows changed meanwhile', path))
            if not a.dry_run and (changes or path in retry):
                took = db_vacuum(path)
                if took is None:
                    by_store[store]['vacuum held'] += 1
                    problems.append(('busy: vacuum held by opencode', path))
                else:
                    db_vacuum_times.append(took)
                if not db_checkpoint(path):
                    by_store[store]['checkpoint held'] += 1
                    problems.append(('busy: checkpoint held by a reader', path))
        except Exception as e:
            by_store[store][f'error {type(e).__name__}'] += 1
            problems.append((f'error {type(e).__name__}', path))
            if changes is None:  # the scan raised: a malformed database fails every run, another error maybe once
                db_unread.append(store)
            continue
        if not changes:
            by_store[store]['clean'] += 1

    labels = collections.Counter()
    for v, c in known.items():
        labels[KNOWN[v]] += c
    scope = 'all files' if why else 'files changed since the last run'
    rewritten = sum(c['changed'] + c['would-change'] + c['written in part'] for c in by_store.values())
    verb = 'would rewrite' if a.dry_run else 'rewrote'
    redactions = sum(c['redactions'] for c in by_store.values())
    # The count is what each text is searched for (Values), and the characters show what long values cost
    print(f'claude-scrub: read {len(jobs) + len(dbs)} {scope}; {verb} {rewritten}, {redactions} redactions'
          f'; known values: {len(KNOWN)} ({sum(map(len, KNOWN))} characters)'
          + (' (dry run: nothing written)' if a.dry_run else ''))
    if why and state_path:  # a run that keeps no state (--paths) always reads all it is given
        print('   all files: ' + {
            '--full': '--full was given', 'program': 'the program changed',
            'no state': 'no state of an earlier run that reads',
            'keys': 'stored keys changed; opencode.db gets every rule, other text scanned before was only searched for '
                    'the new values of ' + ', '.join(sorted({KNOWN[v] for v in fresh}))}[why])
    for path, reason in missed:
        print(f'   {shown(path)}: not read: {reason}')
    if copies:
        print(f'   {copies} files in folders named file-history not read: /rewind writes its copies back over the live '
              'files')
    for source, n in per_file:  # by label, as the pass record names a source
        if isinstance(n, str) or a.dry_run:
            print(f'   secrets from {label_of(source)}: {n}')
    if rewritten or a.dry_run:
        print('\n== stores')
        for store, c in sorted(by_store.items()):
            if a.dry_run or c['changed'] or c['written in part']:
                print(f'   {store:22} ' + ' '.join(f'{k}={v}' for k, v in sorted(c.items())))
        print('\n== rules')
        for n, c in rules.most_common():
            print(f'   {n:24} {c}')
        if db_tables:
            print('\n== opencode database (rows holding a secret, and their redactions)')
            for col in sorted({k.split(' ')[0] for k in db_tables}):
                print(f'   {col:30} rows={db_tables[col]} redactions={db_tables[col + " redactions"]}')
        for took in db_vacuum_times:
            print(f'   VACUUM took {took:.1f} s')
        if labels:
            print('\n== known-value hits by source')
            for label, c in labels.most_common():
                print(f'   {label:44} {c}')
    if a.dry_run:
        print('\n== most-hit known values (source, key, length, character classes, hits)')
        for v, c in known.most_common(15):
            print(f'   {KNOWN[v]:44} {keys[v]:24} len={len(v):<4} [{classes(v)}] {c}')
        print('\n== samples (text left of the value with anything secret-shaped collapsed; the value only as its '
              'length and classes)')
        for store, name, ctx, n, cls in sorted(samples):
            ctx = mask_context(ctx).replace('\n', '⏎').replace('\t', ' ')
            print(f'   {name:22} {store:20} …{ctx!r:34} len={n} [{cls}]')
        print('\n== top files')
        for p, c in top.most_common(10):
            print(f'   {c:6} {shown(p)}')
    if problems:
        print('\n== not done (read again next run)')
        for s, p in problems:
            print(f'   {s}: {shown(p)}')
    # The pass record (PASS_RECORD), before the state is saved, and flushed past every buffer: a save that fails (a full
    # disk; a mask needs no room) or a kill at the save would otherwise leave a key masked and nobody told, as no later run
    # finds it.
    # With the state not saved, the next run reads again from the last saved one.
    # A hit of a value from any secret source but those a program mints again (FIXED: harvest's, less ROTATING and the
    # minted tokens of PARTLY_ROTATING and opencode's database) is `stored`, by label and store; one of a secret a
    # program mints again (those) is `rotating`, by label: nothing to rotate. Other programs read these keys: every one is
    # on every record, empty or not. `paths`: a run over what --paths names, not over the stores, so that a watcher takes
    # its last run over the stores from the others.
    stored, rotating = collections.defaultdict(collections.Counter), collections.Counter()
    for (v, store), c in known_in.items():
        if v in FIXED:
            stored[KNOWN[v]][store] += c
        else:
            rotating[KNOWN[v]] += c
    # Not read: sources, by label; stores; and what the walk missed (a store that can't be listed, a --paths name that
    # gives nothing)
    unread = {label_of(source) for source, n in per_file if isinstance(n, str)}.union(
        db_unread, (label_of(p) for p, _ in missed))
    print(PASS_RECORD + json.dumps({
        'started': started, 'full': bool(why), 'why': why, 'paths': bool(a.paths), 'read': len(jobs) + len(dbs),
        'rules': rules, 'stored': stored, 'rotating': rotating, 'unread': sorted(unread)}, sort_keys=True), flush=True)
    # A key search whose worker died left files unsearched, as many as the pool still had: this run's state is not saved,
    # so the last run's `known` stands and the next run searches again. A file with a problem of its own is in retry,
    # without a point: the next run reads it whole, with the new values among its rules.
    cut_short = FRESH and any(s == 'error worker died' for s, _ in problems)
    if state_path and not a.dry_run and not cut_short:
        save_state(state_path, {'started': started, 'program': program, 'fingerprint': fp,
                                'known': {'salt': salt.hex(), 'values': sorted(hashes)},
                                'retry': sorted(p for _, p in problems), 'points': kept})
    return 1 if missed or any(s.startswith('error') for s, _ in problems) else 0


def run():
    # A file's name may hold bytes that are no UTF-8, which a UTF-8 locale's stdout raises on: printed as \udcff
    sys.stdout.reconfigure(errors='backslashreplace')
    mode = sys.argv[1:2]
    if mode == ['hook']:
        # One answer, then the process ends: no look for garbage meanwhile, and no freeing of every object at the end,
        # which together took about 1/8 of a call's CPU. hook() has flushed its answer
        gc.disable()
        os._exit(hook())
    return check() if mode == ['check'] else main()


if __name__ == '__main__':
    sys.exit(run())

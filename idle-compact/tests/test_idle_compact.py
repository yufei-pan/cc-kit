"""idle-compact: the form scan of its sources (below). Its own tests run under Claude Code's test kit (`claude plugin test`), and the folder's
`claude plugin validate`, from the repo's Makefile; this file needs no `claude`.

The scan is also a module for an overlay, a tree that lays its own part over this folder (hooks/machine.ts): `scan(...)` takes a Site, the acts and rules
that tree adds, and the general rules here apply to every file either way."""
import re
from pathlib import Path

MOD = Path(__file__).resolve().parent.parent

# ---- The form scan (inverted: a new kind of call fails by default) ----------------------------------------------------------------------------------------
# Every act that shows in, or changes, the conversation that runs is made through `inConversation` (hooks/core.ts), the one place that asks which conversation
# runs and makes the act in the same step (a compaction, the keep-alive's fork, a wake-up, a dim line, and an overlay's own acts). The test kit's sandbox allows a
# test no file access (a hooks module imports its own files and "claude-code", nothing else: probed 2026-12-01), so this scan is a Python test; the gate tests
# (register-switch.test.ts, "the gate", run under the test kit) are its other half: they count every engine call the fake answers, assert that the call right before
# each act is the gate's `session.id` read, and land a switch in each act's own call and at each gate's read.
#
# The scan is INVERTED: a new kind of call fails by default. Every `$.<namespace>.<name>(` in the mod's tree but tests/ (any depth, .ts .mts .cts .tsx .js .mjs .cjs)
# is either the one engine call that is the body of an arrow passed to the gate, which must be one of the four ACTS (or an overlay's own act, by its own rules),
# with no arrow or function nested in it (an act it defers runs after another read); or it is on the short list of calls allowed outside it (READS, every call by
# its name, `fs` and `clock` included; and two with a condition: `$.process.run` whose argv is an array literal, so an argv in a variable fails (an overlay's
# own rules may judge that literal too), and `$.prompt.fill` only as the dialog probe, with an empty text). Anything else (`$.ui.notice`,
# `$.session.append`, `$.turn.abort`, `$.fs.remove`, a name the engine adds) fails until someone puts it on the list or through the gate. The engine is never aliased
# (`= $`, a destructured `$`, `$.session` or `$.prompt.submit` not called on the spot, a `$` in an array or object literal: a bare `$` stands only as an argument or a
# parameter, inside parentheses) and no parameter typed `EngineInterface` has another name than `$`, so a call through such a name is a literal
# `$.<namespace>.<name>(` in every form this list names (the forms it misses are below). A function body the scan reads (body_of) is found only while its closing
# brace is alone on its line before the next top-level declaration (else the file is unreadable); and the gate's helper is declared once in the whole mod, async,
# its two lines as written, its body matched to its end however its signature wraps. Quoted strings are kept whole while comments are blanked (else a `//` or `/*` inside
# a string would hide code), a regular expression is told from a division past any run of whitespace, and a file the scan cannot read, or a call it
# cannot read (`$.process.run()` with no argv), is a finding.
#
# What it does NOT pin: the engine handed to a parameter that is untyped or typed `any`, which acts through that other name (the name check covers parameters
# typed `EngineInterface`; a check that every function handed `$` names its parameter `$` needs each callee resolved, more than a plain rule, so it is left:
# the gate tests are the other half, for the paths that exist); an act made through a callback a function received or handed on outside the gate (each
# function that takes `$` is scanned, but a callback is not followed); an `await` on something that is not an engine call (a timer, a bare promise: `await $.clock.now()`
# and `await $.clock.sleep()` are engine calls, which the gate sweep's base tests see as call indexes, not this scan); an await in `conversationNow` after the engine's answer (the
# same base tests assert the call before each act is the gate's `session.id` read); and an act behind an unchecked id read, which the gate sweep's landing tests (a switch
# landed in the gate's read) fail and its base tests do not. Nor these forms, each tried as a mutant that the whole-mod test passed (none is in the mod): the engine in parentheses
# (`const e = ($)`, read as an argument), a parameter typed through an alias of the type (`type Engine = EngineInterface`), the engine handed to a function outside the
# mod that hands back its members (`Object.assign({}, $)`); a declaration that starts `export default` after a one-line function whose body the scan reads (the body
# check's keywords miss it, so that body runs on into the next function); an overlay's own acts in forms its own rules miss (a name held in a constant, a path
# joined from strings); and the tokenizer's limits: a regular expression after a `)` (an `if` without braces) or after a comment that follows a
# keyword is read as a division, so a `//` inside it hides the rest of its line. And it fails one harmless form: an arrow among the act's own arguments
# (`$.prompt.submit({ text: xs.map((x) => x).join('') })` in the gate's arrow) reads as an act deferred; the mod has none.
#
# Where it runs: `make test` at the repo's root runs this file with the rest (pytest collects it; the scan needs no `claude`).
TESTS = MOD / 'tests'
SUFFIXES = {'.ts', '.mts', '.cts', '.tsx', '.js', '.mjs', '.cjs'}
# The calls the mod makes outside the gate, each by its name (not by namespace: a whole namespace would pass a new call in `fs` or `clock`). `fs.write` writes the
# mod's own files (its log, the ask's record, the note of a request, and an overlay's own), none of which shows in or changes the conversation; `clock.every` is the tick's heartbeat.
READS = {('env', 'get'), ('process', 'hookEnv'), ('session', 'id'), ('session', 'model'), ('session', 'usage'), ('session', 'info'), ('prompt', 'read'), ('state', 'get'), ('state', 'set'), ('settings', 'read'), ('agent', 'list'), ('tool', 'register'),
         ('fs', 'exists'), ('fs', 'read'), ('fs', 'write'), ('fs', 'list'), ('fs', 'stat'), ('clock', 'now'), ('clock', 'sleep'), ('clock', 'every')}
ACTS = {('session', 'compact'), ('model', 'fork'), ('prompt', 'submit'), ('ui', 'log')}
HELPER = 'if ((await conversationNow($)) !== id) return GAVE_WAY return act()'
PROBE = "{ text: '', mode: 'append' }"


class Unreadable(Exception):
    pass


class Site:
    """What an overlay adds to the scan: acts of its own made through the gate, beside the engine's ACTS, and rules
    of its own over each file. This one adds nothing: the general scan."""

    def gate_acts(self, arrow):
        """The calls of the tree's own acts in a gate's arrow (`code` view), each one call: a list of match objects."""
        return []

    def gate_act_problem(self, src_arrow):
        """What is wrong with the tree's own act in a gate's arrow (`src` view), or None."""
        return None

    def run_argv_problem(self, first):
        """What is wrong with the argv literal of a `$.process.run` outside the gate (`src` view), beyond its being an array literal, or None."""
        return None

    def problems(self, code, src, at, in_gate):
        """The tree's own findings in one file."""
        return []


GENERAL = Site()


def views(text):
    """Two views of a source, each the length of `text`: `code` (comments blanked, the text of strings, template literals and regex literals blanked, their quotes and the `${ }` code of a
    template kept) and `src` (only comments blanked). Newlines stay, so offsets and lines are the source's. Raises Unreadable when a string or a template is not closed."""
    n = len(text)
    code, src = list(text), list(text)

    def blank(view, a, b):
        for k in range(a, b):
            if view[k] != '\n':
                view[k] = ' '

    def regex_allowed(prev, at):
        if prev is None or prev in '(,=:[!&|?{};+-*%<>~^':
            return True
        k = at  # the keyword is looked for right before the slash, past any run of whitespace (a fixed 12-character look-back would miss it after a run of spaces)
        while k > 0 and text[k - 1].isspace():
            k -= 1
        return re.search(r'(?:^|[^\w$])(?:await|yield|throw|delete|typeof|void|return|in|of|case|else)$', text[max(0, k - 12):k]) is not None

    def template(i):  # text[i] is the opening backtick; returns the index after the closing one
        j, start = i + 1, i + 1
        while j < n:
            c = text[j]
            if c == '\\':
                j += 2
            elif c == '`':
                blank(code, start, j)
                return j + 1
            elif c == '$' and text[j + 1:j + 2] == '{':
                blank(code, start, j + 2)
                k = parse(j + 2, True)
                if k >= n:
                    break
                code[k] = ' '  # the closing brace of `${ }`
                start = j = k + 1
            else:
                j += 1
        raise Unreadable(f'a template literal is not closed (from offset {i})')

    def parse(i, nested):  # code from i; at a `}` that closes `${` (nested) returns its index
        depth, prev = 0, None
        while i < n:
            c = text[i]
            two = text[i:i + 2]
            if two == '//':
                j = text.find('\n', i)
                j = n if j < 0 else j
                blank(code, i, j), blank(src, i, j)
                i = j
            elif two == '/*':
                j = text.find('*/', i + 2)
                j = n if j < 0 else j + 2
                blank(code, i, j), blank(src, i, j)
                i = j
            elif c in '\'"':
                j = i + 1
                while j < n and text[j] != c:
                    if text[j] == '\n':
                        raise Unreadable(f'a string is not closed on its line (offset {i})')
                    j += 2 if text[j] == '\\' else 1
                if j >= n:
                    raise Unreadable(f'a string is not closed (offset {i})')
                blank(code, i + 1, j)
                i, prev = j + 1, 'a'
            elif c == '`':
                i, prev = template(i), 'a'
            elif two in ('++', '--'):
                i, prev = i + 2, 'a'  # an operand's increment or decrement: a `/` after it divides
            elif c == '/' and regex_allowed(prev, i):
                j, in_class = i + 1, False
                while j < n and (text[j] != '/' or in_class):
                    if text[j] == '\n':
                        raise Unreadable(f'a regular expression is not closed on its line (offset {i})')
                    if text[j] == '\\':
                        j += 1
                    elif text[j] == '[':
                        in_class = True
                    elif text[j] == ']':
                        in_class = False
                    j += 1
                blank(code, i + 1, j)
                i, prev = j + 1, 'a'
            else:
                if c == '{':
                    depth += 1
                elif c == '}':
                    if nested and depth == 0:
                        return i
                    depth -= 1
                if not c.isspace():
                    prev = c
                i += 1
        return n

    parse(0, False)
    return ''.join(code), ''.join(src)


def balanced(code, start):
    """The offset after the bracket that closes the one at `start` (`code` has no brackets inside strings, comments or regular expressions)."""
    depth = 0
    for i in range(start, len(code)):
        if code[i] in '([{':
            depth += 1
        elif code[i] in ')]}':
            depth -= 1
            if depth == 0:
                return i + 1
    raise Unreadable(f'brackets are not balanced from offset {start}')


def arguments(code, call_start):
    """The (start, end) offsets of the arguments of the call whose `(` is at `call_start`, split at the commas of its own level."""
    end = balanced(code, call_start) - 1
    spans, depth, begin = [], 0, call_start + 1
    for i in range(call_start + 1, end):
        if code[i] in '([{':
            depth += 1
        elif code[i] in ')]}':
            depth -= 1
        elif code[i] == ',' and depth == 0:
            spans.append((begin, i))
            begin = i + 1
    if code[begin:end].strip():
        spans.append((begin, end))
    return spans


def body_of(code, at):
    """The (open, close) offsets of the braces of the body of the top-level function declared at `at`: it ends at the first `}` alone on its line after the declaration,
    and opens at the brace that matches that one, however the signature wraps and whatever braces its types hold (`code` has none inside strings or comments). A
    top-level declaration between the two (a line that starts with function, const, let, var or class) means the function's own closing brace is not alone on its line,
    and the brace found is the next function's: the scan cannot read it (else one function's body would be taken for the next one's, and a name allowed only in the
    first would pass in the second)."""
    found = re.compile(r'\n\}[ \t]*\n').search(code, at)
    if found is None:
        raise Unreadable(f'the function declared at offset {at} has no closing brace alone on its line')
    close, depth = found.start() + 1, 0
    if re.search(r'\n(?:export\s+)?(?:async\s+)?(?:function|const|let|var|class)(?![\w$])', code[at:close]):
        raise Unreadable(f'the function declared at offset {at} has another declaration before the first closing brace alone on its line (its own is not alone on its line)')
    for i in range(close, at, -1):
        if code[i] == '}':
            depth += 1
        elif code[i] == '{':
            depth -= 1
            if depth == 0:
                return i, close
    raise Unreadable(f'the function declared at offset {at} has no brace that opens its body')


def helper_declarations(code):
    """How many times the gate's helper is declared (`function inConversation`, async or not): the test requires one in the whole mod (a count of files would pass a
    second declaration in the same file, which JavaScript calls, or a non-async one elsewhere)."""
    return len(re.findall(r'(?<![\w$.])function\s+inConversation(?![\w$])', code))


def gate_helper(code):
    """The body of the gate's helper (`async function inConversation...`), from its own brace to its end however the signature wraps, or None where it is not declared."""
    m = re.search(r'(?<![\w$.])async\s+function\s+inConversation(?![\w$])', code)
    if m is None:
        return None
    start, end = body_of(code, m.end())
    return code[start + 1:end]


def problems_of(text, name='source', site=GENERAL):
    """What is wrong with one file of the mod, as a list of sentences: an act outside the gate, a call on `$` that is not on the list, the engine aliased or renamed,
    a break of an overlay's own rules, a gate not in its form. A source the scan cannot read is one finding."""
    try:
        return problems_in(text, name, site)
    except Unreadable as error:
        return [f'{name}: the scan cannot read it: {error}']


def problems_in(text, name, site=GENERAL):
    found = []
    code, src = views(text)

    def at(i):
        return f'{name}:{text.count(chr(10), 0, i) + 1}'

    # The gate: every call is `inConversation($, id, () => the act)`, the act one call (an act, or an overlay's own act) with nothing awaited or chained inside.
    gates = []
    # The mod is several files (core.ts declares the gate, register.ts imports it, and so may an overlay's files): a name in an import declaration's braces is no use,
    # but the gate imported under another name would be called past this scan, so that is a finding.
    imports = [i.span() for i in re.finditer(r'(?<![\w$.])import\s+(?:type\s+)?\{[^{}]*\}\s*from\s*([\'"])[^\'"]*\1', code)]
    for m in re.finditer(r'(?<![\w$.])inConversation(?![\w$])', code):
        rest = code[m.end():]
        if re.search(r'\bfunction\s*$', code[:m.start()]):  # its own declaration (the helper below is checked as written)
            continue
        if any(a <= m.start() < b for a, b in imports):
            if re.match(r'\s+as\b', rest):
                found.append(f'{at(m.start())}: the gate is imported under another name')
            continue
        call = re.match(r'\s*(?:<[^()]*>\s*)?\(', rest)  # a type argument is allowed: inConversation<T>(
        if call is None:
            found.append(f'{at(m.start())}: inConversation is used other than as a call')
            continue
        open_at = m.end() + call.end() - 1
        args = arguments(code, open_at)
        if len(args) != 3 or not code[args[2][0]:args[2][1]].strip().startswith('() =>'):
            found.append(f'{at(m.start())}: a call of the gate is not in the form inConversation($, id, () => the act)')
            continue
        id_arg = code[args[1][0]:args[1][1]]
        if 'await' in id_arg or '$' in id_arg:
            found.append(f'{at(m.start())}: the gate is given an id read in its own arguments: the id is the one the act was decided for')
        body = (args[2][0], args[2][1])
        arrow = code[body[0]:body[1]]
        calls = [(c.group(1), c.group(2)) for c in re.finditer(r'(?<![\w$])\$\s*\.\s*(\w+)\s*\.\s*(\w+)\s*\(', arrow)]
        keeps = site.gate_acts(arrow)  # the tree's own acts through the gate, beside the engine's
        head = re.match(r'\s*\(\s*\)\s*=>', arrow)
        nested = re.search(r'=>|(?<![\w$])function(?![\w$])', arrow[head.end() if head else 0:])  # an act deferred by a nested arrow runs later, after another read
        if re.search(r'\bawait\b|\.then\s*\(|\basync\b', arrow) or nested or len(calls) + len(keeps) != 1:
            found.append(f'{at(m.start())}: the gate\'s arrow is not one engine call with nothing awaited, chained or nested: {" ".join(arrow.split())[:90]}')
        elif calls and calls[0] not in ACTS:
            found.append(f'{at(m.start())}: $.{calls[0][0]}.{calls[0][1]} is not an act that goes through the gate (ACTS)')
        elif keeps and site.gate_act_problem(src[body[0]:body[1]]) is not None:
            found.append(f'{at(m.start())}: {site.gate_act_problem(src[body[0]:body[1]])}')
        gates.append(body)
    helper = gate_helper(code)
    if helper is not None and ' '.join(helper.split()) != HELPER:
        found.append(f'{name}: the gate is not its two lines as written: {" ".join(helper.split())}')
    if helper_declarations(code) > 1:
        found.append(f'{name}: the gate\'s helper is declared {helper_declarations(code)} times: the later one is the one JavaScript calls, and only the first is checked')
    for m in re.finditer(r'(?<![\w$.])function\s+inConversation(?![\w$])', code):
        if not re.search(r'(?<![\w$.])async\s+$', code[max(0, m.start() - 20):m.start()]):
            found.append(f'{at(m.start())}: the gate\'s helper is declared without async: only the async one\'s two lines are checked')

    def in_gate(i):
        return any(a <= i < b for a, b in gates)

    # The innermost open bracket at each offset, in one pass (a `$` in an array literal, `[$, id]`, once passed as if it were an argument).
    opener, stack = [None] * (len(code) + 1), []
    for i, c in enumerate(code):
        opener[i] = stack[-1] if stack else None
        if c in '([{':
            stack.append(c)
        elif c in ')]}' and stack:
            stack.pop()

    # Every use of `$`: a call `$.<ns>.<name>(`, or only an argument or a parameter of the engine (`$,` `$)` `$:`); anything else is an alias.
    for m in re.finditer(r'(?<![\w$])\$(?![\w$])', code):
        before, after = code[:m.start()].rstrip(), code[m.end():]
        call = re.match(r'\s*\.\s*(\w+)\s*\.\s*(\w+)\s*(?:\?\s*\.)?\s*\(', after)
        if call is not None:
            key = (call.group(1), call.group(2))
            open_at = m.end() + call.end() - 1
            if in_gate(m.start()):
                continue  # the arrow's one call was judged with its gate
            if key in ACTS:
                found.append(f'{at(m.start())}: $.{key[0]}.{key[1]}( is an act made outside the gate')
            elif key == ('process', 'run'):
                spans = arguments(code, open_at)
                first = src[spans[0][0]:spans[0][1]].strip() if spans else ''
                if not first:
                    found.append(f'{at(m.start())}: $.process.run( with no argv')
                elif not first.startswith('['):
                    # An argv in a variable can be anything, an act among them: outside the gate the argv is an array literal the scan reads
                    found.append(f'{at(m.start())}: $.process.run( outside the gate takes an array literal: {" ".join(first.split())[:90]}')
                elif site.run_argv_problem(first) is not None:
                    found.append(f'{at(m.start())}: {site.run_argv_problem(first)}: {" ".join(first.split())[:90]}')
            elif key == ('prompt', 'fill'):
                probe = arguments(code, open_at)
                if len(probe) != 1 or ' '.join(src[probe[0][0]:probe[0][1]].split()) != PROBE:
                    found.append(f'{at(m.start())}: $.prompt.fill( is only the dialog probe with an empty text {PROBE}')
            elif key not in READS:
                found.append(f'{at(m.start())}: $.{key[0]}.{key[1]}( is a call the scan does not know: a read goes on READS, an act through the gate')
            continue
        if re.match(r'\s*[,):]', after) and not re.search(r'(=|:|\?|\|\||&&|\.\.\.|\breturn)$', before) and opener[m.start()] == '(':
            continue  # the engine as an argument or a parameter: the callee is scanned too
        found.append(f'{at(m.start())}: the engine is used in a form the scan does not follow (an alias, a destructuring, a namespace or a method not called on the spot): {" ".join(code[max(0, m.start() - 20):m.end() + 30].split())}')
    if re.search(r'\}\s*:\s*EngineInterface', code):
        found.append(f'{name}: the engine is a destructured parameter')
    for m in re.finditer(r'(?<![\w$])([\w$]+)\s*\??\s*:\s*EngineInterface(?![\w$])', code):
        if m.group(1) != '$':
            found.append(f'{at(m.start())}: the engine is named {m.group(1)}, not $: the scan follows the name $ only')
    found += site.problems(code, src, at, in_gate)
    return found


def mod_files(mod=MOD):
    return sorted(p for p in mod.rglob('*') if p.is_file() and p.suffix in SUFFIXES and (mod / 'tests') not in p.parents)


def scan(mod=MOD, site=GENERAL):
    """Every file of the mod folder `mod` but tests/ (any depth), scanned with the general rules and `site`'s: (the files' paths, the findings, the gate's calls, the
    calls on `$`, the gate's helper's declarations)."""
    files = mod_files(mod)
    found, gate_calls, engine_calls, helpers = [], 0, 0, 0
    for path in files:
        text = path.read_text()
        name = path.relative_to(mod).as_posix()
        problems = problems_of(text, name, site)
        found += problems
        if any(p.startswith(f'{name}: the scan cannot read it') for p in problems):
            continue
        code = views(text)[0]
        gate_calls += len(re.findall(r'(?<![\w$.])inConversation\s*(?:<[^()]*>\s*)?\(', code)) - (1 if gate_helper(code) is not None else 0)
        engine_calls += len(re.findall(r'(?<![\w$])\$\s*\.\s*\w+\s*\.\s*\w+\s*\(', code))
        helpers += helper_declarations(code)
    return {p.relative_to(mod).as_posix() for p in files}, found, gate_calls, engine_calls, helpers


# The files the scan must find: the mod's own, types/ included, which is outside hooks/, so that a scan of hooks/ alone fails here. An overlay
# adds its files to it.
FILES = {'hooks/register.ts', 'hooks/core.ts', 'hooks/machine.ts', 'hooks/decide.ts', 'types/index.d.ts'}
# Floors: the gate's calls the general mod writes (the two compactions, the fork, the wake-up, the dim line: 5), and the calls on `$` (some 90 in core.ts and register.ts: a scan that finds fewer than 80 no longer matches the code).
GATE_FLOOR = 5
ENGINE_FLOOR = 80
# An overlay puts the scan's rules for it in tests/idle_compact_site_scan.py beside this file: its Site (`SITE`), the files it
# adds (`FILES`), its gate floor (`GATE_FLOOR`) and its own cases (`CASES`); the tests below take them when it is there.
SITE_MODULE = 'idle_compact_site_scan'


def site_rules():
    """(the Site, the files the scan must find, the gate's floor, the extra cases): the overlay's when its module is beside this file, else the general ones."""
    if not (TESTS / f'{SITE_MODULE}.py').is_file():
        return GENERAL, FILES, GATE_FLOOR, {}
    import importlib
    import sys

    if str(TESTS) not in sys.path:
        sys.path.insert(0, str(TESTS))
    site = importlib.import_module(SITE_MODULE)
    return site.SITE, site.FILES, site.GATE_FLOOR, site.CASES


def test_no_engine_call_outside_the_gate_but_the_named_reads_and_the_engine_is_never_aliased():
    """Every file of the mod but tests/ (any depth): each call on `$` is the one engine call of the arrow the gate gets, or a call on the short list; an act written anywhere
    else, a new kind of call, an alias of the engine or another name for a parameter typed EngineInterface, an argv the scan cannot read, a gate not in its form, an await
    in its helper's two lines however its signature wraps, a helper not found or declared twice, not async: each fails, in the forms the comment above names (it says what
    stays unpinned)."""
    site, files, gate_floor, _ = site_rules()
    names, found, gate_calls, engine_calls, helpers = scan(MOD, site)
    assert names >= files, f'the scan finds only {sorted(names)}'
    assert not found, '\n'.join(found)
    assert helpers == 1, f'the gate\'s helper (function inConversation) is declared {helpers} times in the mod: there must be one, async, whose two lines the scan checks'
    assert gate_calls >= gate_floor, f'the scan found only {gate_calls} calls of the gate ({gate_floor} or more are written)'
    assert engine_calls >= ENGINE_FLOOR, f'the scan found only {engine_calls} calls on $ ({ENGINE_FLOOR} or more are written): its patterns no longer match the code'


# The scan's own cases: each source below is wrong in one way and `problems_of` must say so; the control passes. Each is written as the line it adds to the
# head of register.ts's wake-up (`GATED`: its first lines, without its return type and its try).
GATED = '''async function wakeUp($: EngineInterface, ask: Ask, text: string) {
  const result = await inConversation($, ask.session, () => $.prompt.submit({ text }))
  if (result === GAVE_WAY) return null
'''
HELPER_SOURCE = '''async function inConversation<T>($: EngineInterface, id: string, act: () => T | Promise<T>): Promise<T | typeof GAVE_WAY> {
  if ((await conversationNow($)) !== id) return GAVE_WAY
  return act()
}
'''
HELPER_WRAPPED = '''async function inConversation<T>(
  $: EngineInterface,
  id: string,
  act: () => T | Promise<T>,
): Promise<T | typeof GAVE_WAY> {
  if ((await conversationNow($)) !== id) return GAVE_WAY
  return act()
}
'''
CASES = {
    'the control: the wake-up through the gate, and the helper as written': (HELPER_SOURCE + GATED + '}\n', 0),
    'an act written outside the gate': (GATED + '  await $.prompt.submit({ text: "x" })\n}\n', 1),
    'a helper that makes the act, which the gate calls': ('async function sendWake($: EngineInterface, text: string) {\n  return $.prompt.submit({ text })\n}\n', 1),
    'an await between the answer and the act, in the helper': (HELPER_SOURCE.replace('return act()', 'await $.clock.now()\n  return act()'), 1),
    'an async arrow in the gate': (GATED.replace('() =>', 'async () =>') + '}\n', 1),
    'a then-chain in the gate\'s arrow': (GATED.replace('() => $.prompt.submit({ text })', '() => $.clock.now().then(() => $.prompt.submit({ text }))') + '}\n', 1),
    'the gate given the engine\'s own id': (GATED.replace('ask.session', 'await $.session.id()') + '}\n', 1),
    'the engine renamed': (GATED + '  const engine = $\n  await engine.prompt.submit({ text: "x" })\n}\n', 1),
    'the engine destructured': (GATED + '  const { prompt } = $\n  await prompt.submit({ text: "x" })\n}\n', 1),
    'a namespace aliased': (GATED + '  const session = $.session\n  await session.compact()\n}\n', 1),
    'a method aliased and called through the alias': (GATED + '  const submit = $.prompt.submit\n  await submit({ text: "x" })\n}\n', 1),
    'a destructured engine parameter': ('async function f({ prompt }: EngineInterface) {\n  return 1\n}\n', 1),
    'a new kind of call: ui.notice': (GATED + '  await $.ui.notice(undefined, "x")\n}\n', 1),
    'a new kind of call: session.append': (GATED + '  await $.session.append({ text: "x" })\n}\n', 1),
    'a new kind of call: prompt.fill with a text': (GATED + '  await $.prompt.fill({ text: "x", mode: "replace" })\n}\n', 1),
    'a new kind of call: turn.abort': (GATED + '  await $.turn.abort({ reason: "x" })\n}\n', 1),
    'a line comment marker inside a string hides an act after it': (GATED + "  const docs = 'https://example.invalid/x'; await $.ui.log(docs)\n}\n", 1),
    'a block comment marker inside a string hides what follows': (GATED + "  const glob = 'projects/*'\n  await $.ui.log(glob)\n}\n", 1),
    'the reads on the list are fine': (GATED + "  const id = await $.session.id()\n  await $.state.set(K, 1)\n  await $.clock.sleep(1)\n  await $.fs.read(p)\n  await $.process.run(['find', p], {})\n}\n", 0),
    'an act in a string or a comment is no act': (GATED + "  const say = '$.ui.log(x)' // $.prompt.submit(y)\n  /* $.model.fork() */\n}\n", 0),
    'a template literal\'s code is code': (GATED + '  const s = `a ${await $.ui.log(x)} b`\n}\n', 1),
    # Further forms, each with its case:
    'an await in the helper whose signature wraps over lines': (HELPER_WRAPPED.replace('return act()', 'await $.clock.sleep(0)\n  return act()'), 1),
    'the helper as written, its signature wrapped': (HELPER_WRAPPED + GATED + '}\n', 0),
    'the engine under another name': ('async function v2(e: EngineInterface) {\n  await e.session.compact({})\n}\n', 1),
    'a new kind of fs call': (GATED + '  await $.fs.remove(p)\n}\n', 1),
    'a new kind of clock call': (GATED + '  await $.clock.at(t, f)\n}\n', 1),
    'an act after a division that follows an increment': (GATED + '  const k = i++ / 2 + (await $.session.compact({})) / 2\n}\n', 1),
    'a regular expression with a quote after await': (GATED + "  return await /'/.test(s)\n}\n", 0),
    'a source the scan cannot read is a finding': (GATED + "  const s = 'not closed\n}\n", 1),
    'the gate with a type argument': (GATED.replace('inConversation(', 'inConversation<SessionCompactResult>(') + '}\n', 0),
    # Further forms, each a mutant of the mod; one the scan misses has no case (the engine handed to an untyped parameter: see the
    # comment above the scan).
    'a second gate in the same file, the one JavaScript calls': (HELPER_SOURCE + GATED + '}\n' + HELPER_SOURCE.replace('  if ((await conversationNow($)) !== id) return GAVE_WAY\n', ''), 1),
    'a gate declared without async': ('function inConversation<T>($: EngineInterface, id: string, act: () => T): T {\n  return act()\n}\n', 1),
    'the engine in an array literal, acting through it': (GATED + '  const pair = [$, id]\n  await (pair[0] as any).session.compact({})\n}\n', 1),
    'an act deferred inside the gate\'s arrow by a nested arrow': (GATED.replace('() => $.prompt.submit({ text })', '() => later(() => $.prompt.submit({ text }))') + '}\n', 1),
    'a regular expression with // after await and many spaces hides nothing': (GATED + '  const hit = await          /\\/\\//.test(s) && (await $.session.compact({}))\n}\n', 1),
    'process.run with no argv is a finding, not a traceback': (GATED + '  await $.process.run()\n}\n', 1),
    # The mod is several files (core.ts declares the gate, register.ts imports it):
    'the gate imported from another file of the mod is fine': ("import { inConversation, say } from './core'\nimport type { AskLine } from './core'\n" + GATED + '}\n', 0),
    'the gate imported under another name': ("import { inConversation as gate } from './core'\n" + GATED + "  await gate($, id, () => $.prompt.submit({ text: 'x' }))\n}\n", 1),
    'the gate named in an export list is a use other than a call': (HELPER_SOURCE + GATED + '}\nexport { inConversation as gate }\n', 1),
    # An argv in a variable, and its control:
    'an argv in a variable outside the gate': (GATED + "  const argv = ['x', id]\n  await $.process.run(argv, { timeoutMs: 1 })\n}\n", 1),
    'the mod\'s own runs outside the gate are fine': (GATED + "  await $.process.run([tool, 'status', '--json', id], { timeoutMs: 1 })\n  await $.process.run(['dd', `if=${p}`, 'status=none'], {})\n}\n", 0),
}


def test_the_form_scan_fails_what_it_is_meant_to_fail():
    """The scan's own cases (and an overlay's, with its rules, when its module is here): each wrong source is reported (at least once), each right one is not."""
    bad = []
    site, _, _, cases = site_rules()
    for name, (source, wanted) in {**CASES, **cases}.items():
        got = problems_of(source, 'case', site)
        if (len(got) > 0) != (wanted > 0):
            bad.append(f'{name}: wanted {"a problem" if wanted else "none"}, got {got}')
    assert not bad, '\n'.join(bad)


def test_every_test_of_a_register_file_carries_long():
    """Every `test(` of every register*.test.ts here (an overlay's files too) takes LONG as its options argument, `test(name, LONG,
    async ($, on) => {`; the reason is in LONG's own text (fixtures/register-world.ts). A test written over several lines, whose call line does not carry it, fails here as well."""
    missing = []
    for path in sorted(TESTS.glob('register*.test.ts')):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if re.match(r'\s*test(\.\w+)?\(', line) and not re.search(r',\s*LONG\s*,\s*(async\s*)?\(', line):
                missing.append(f'{path.name}:{number}: {line.strip()[:90]}')
    assert not missing, 'tests without LONG:\n' + '\n'.join(missing)

"""Tests for push-guard/bin/push-guard: which git pushes ask (force, delete, mirror, skip the pre-push hook), which
commands are refused (bash can't read them) or ask as unread, which pass (every other push, and the spellings the
limitations entry names), the hook's input and output, the command line, and the plugin's hook line in hooks/hooks.json
(a short `sh -c` around the script: run exactly as written, with the script made to fail in several ways).

The forms in BashRuns also run in real bash, with a stub `git` first on PATH that logs its words: what bash makes of a
form is then known, not assumed. The words that skip the pre-push hook run in real git (GitRuns), as dry runs that send
nothing.

They need `shfmt`, which push-guard runs, `bash`, `git`, and `sh` and `dash`, which run the hook line, as bash does.
Without shfmt the module is skipped; without one of the three shells, test_every_shell_is_here is skipped and the hook
line runs under the others; a skip is not a pass (the self-test fails on it).

Sample commands live in this file only: never type one into a shell."""
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN / 'bin' / 'push-guard'
loader = importlib.machinery.SourceFileLoader('push_guard', str(SCRIPT))
spec = importlib.util.spec_from_loader('push_guard', loader)
assert spec is not None
push_guard = importlib.util.module_from_spec(spec)
loader.exec_module(push_guard)
# The hook's command line, as the plugin gives it to Claude Code: the one source.
HOOKS = json.loads((PLUGIN / 'hooks' / 'hooks.json').read_text())['hooks']
COMMAND = HOOKS['PreToolUse'][0]['hooks'][0]['command']
# The script inside the line names the plugin's folder as its second argument, which the line passes outside the
# script's single quotes, so no character of the folder's path can end the quoted script.
SCRIPT_VAR = '"$2"/bin/push-guard'
# push-guard reads every command with shfmt: without it, every push asks and these tests mean nothing. The module is
# skipped then (a skip is not a pass), not failed at collection, which would stop `make test` before every later suite.
if not shutil.which('shfmt'):
    raise unittest.SkipTest('shfmt is not installed here (the Debian and Ubuntu package shfmt); a skip is not a pass')
SHA = '0123456789abcdef0123456789abcdef01234567'
asks = push_guard.check

# What a reason says of each kind of push (the hook's closing sentence holds none of them).
SAID = {'force': 'a force push', 'delete': 'a delete push', 'mirror': 'a mirror push',
        'no-verify': 'a push that skips the pre-push hook', 'hooks-path': "the push's hooks are taken from elsewhere"}
# The hook's closing sentence, after the reasons.
END = ('. A git push that forces, deletes, mirrors or skips the pre-push hook (--no-verify, -c core.hooksPath), or one '
       "push-guard can't read, waits for your OK.")


def kinds(reasons):
    """The kinds of push the reasons name (or 'unreadable' for any other reason)."""
    found = sorted({k for r in reasons for k, said in SAID.items() if said in r})
    return found or (['unreadable'] if reasons else [])


class Asks(unittest.TestCase):
    def assertKinds(self, *cases):
        for command, *expected in cases:
            with self.subTest(command=command):
                self.assertEqual(kinds(asks(command)), expected)

    def test_force(self):
        self.assertKinds(*((command, 'force') for command in (
            'git push -f', 'git push --force origin main', 'git push origin main -f', 'git push -uf origin main',
            'git push -fu o b', 'git push --force-with-lease', 'git push --force-with-lease=main:abc o main',
            'git push --force-with-lease="$B:$SHA" origin "$B"', 'git push o +main', 'git push o +HEAD:refs/heads/x',
            "git push o '+main'", 'git push o +$b', 'git push o "+$b"', 'git push "-f"',
            'git push -q -o ci.skip -f')))

    def test_delete_and_mirror(self):
        self.assertKinds(('git push -d o x', 'delete'), ('git push o --delete x', 'delete'),
                         ('git push -qd o x', 'delete'), ('git push o :x', 'delete'), ('git push o ":$b"', 'delete'),
                         ('git push o :refs/tags/v1', 'delete'), ('git push --prune o', 'delete'),
                         ('git push --mirror o', 'mirror'))

    def test_a_push_that_skips_the_pre_push_hook(self):
        self.assertKinds(('git push --no-verify', 'no-verify'), ('git push origin main --no-verify', 'no-verify'),
                         ('git push origin --no-verify main', 'no-verify'),
                         ('git -C /tmp/r push -u --no-verify origin feat', 'no-verify'),
                         ('git push -f --no-verify origin main', 'force', 'no-verify'),
                         ('git -c core.hooksPath=/dev/null push origin main', 'hooks-path'),
                         ('git -c CORE.HooksPath= push', 'hooks-path'),
                         ('git -c "core.hooksPath=$H" push', 'hooks-path'),
                         ('git -C r -c user.name=x -c core.hooksPath=/x --no-pager push', 'hooks-path'),
                         ('git -c core.hooksPath=/x push --no-verify origin main', 'hooks-path', 'no-verify'),
                         ('git -c core.hooksPath=/x $OPTS push', 'hooks-path'),
                         ('git -c core.hooksPathx=/x push',))

    def test_wherever_the_push_sits(self):
        self.assertKinds(*((command, 'force') for command in (
            'cd x && git push -f', 'true; git push -f', 'a || git push -f', 'echo | git push -f',
            '(cd x; git push -f)', 'if true; then git push -f; fi', 'for r in a; do git push -f; done',
            'timeout 60 git push -f', 'env A=1 git push -f', 'GIT_SSH_COMMAND="ssh -i k" git push -f',
            'sudo -u git git push -f', 'xargs -I{} git -C {} push -f', 'ssh h git push -f', 'echo "$(git push -f)"',
            'x=$(git push -f 2>&1)', 'echo `git push -f`', 'diff <(git push -f) y', 'cat <<EOF\n$(git push -f)\nEOF',
            'echo a#b; git push -f', 'git push \\\n -f', '/usr/bin/git push -f', 'git push -q 2>&1 >/dev/null -f',
            'cat <<EOF\nhi\nEOF\ngit push -f', 'f() { git push -f; }', 'time git push -f', '! git push -f',
            '[[ $(git push -f) ]]', 'case $(git push -f) in *) ;; esac', 'x=$(( $(git push -f) + 1 ))')))

    def test_git_options_before_push(self):
        # A force push spelled `git -C <dir> push` goes through text rules that begin `git push`.
        self.assertKinds(*((command, 'force') for command in (
            f'git -C /srv/work/app push --force-with-lease=main:{SHA} origin main', 'git -C "$d" push -f',
            'git -c credential.helper= -c "credential.helper=!gh auth git-credential" push -f origin main',
            'git --git-dir=/x/.git push -f origin main', 'git -C r -c k=v --no-pager push --force',
            'git --git-dir /x/.git push -f', 'git --work-tree /x push --force', 'git --namespace n push -f o main')))

    def test_whatever_stands_before_push(self):
        # The words behind `push` are read, whatever program the command names.
        self.assertKinds(*((command, 'force') for command in (
            'g() { git "$@"; }; g push -f', 'push() { git push "$@"; }; push -f', 'git.exe push -f',
            '`which git` push -f', '/usr/bin/g[i]t push -f')))

    def test_a_git_named_by_a_variable(self):
        # The computed name that agents write often (`G="git -C dir"; $G push`).
        self.assertKinds(('G="git -C d"; $G push -f', 'force'), ('"$GIT" -c x=y push origin +main', 'force'),
                         ('"${G}" -C d push origin --delete x', 'delete'), ('$(which git) push --mirror o', 'mirror'),
                         ('timeout 9 $G push -f', 'force'), ('git "${GH[@]}" push -f', 'force'),
                         ('$G push -q origin main',))

    def test_the_text_a_shell_runs(self):
        self.assertKinds(("bash -c 'git push -f origin main'", 'force'),
                         ("sh -c 'cd r && git push --delete o x'", 'delete'),
                         ("bash -lc 'git push --mirror o'", 'mirror'),
                         ("/bin/bash -euo pipefail -c 'git push -f'", 'force'),
                         ("docker exec ctr sh -c 'git push -f'", 'force'),
                         ("sudo -u u bash -c 'git push --no-verify'", 'no-verify'),
                         ('bash -c "cd \\"$d\\" && git push origin +main"', 'force'),
                         ('bash -c "bash -c \'git push -f\'"', 'force'),
                         # the shell's options stand either side of `-c`
                         ("bash -ce 'git push -f'", 'force'), ("bash -cx 'git push -f'", 'force'),
                         ("bash -Eeuc 'git push -f'", 'force'), ("bash -c -x 'git push -f'", 'force'),
                         ("bash -c -- 'git push -f'", 'force'), ("sh -c -l 'git push -f'", 'force'),
                         ("bash -c 'git push origin main' x -f",), ('bash push.sh -c',), ('bash -c',))
        # the backslashes of double quotes stay where bash leaves them
        self.assertEqual(asks('bash -c "find . \\( -name x \\); git push"'), [])

    def test_the_reasons(self):
        skips = 'a push that skips the pre-push hook, so a check there (a leak check, say) does not run'
        for command, reasons in (
                ('git push -f origin main', ['-f: a force push']), ('git push origin +main', ['+main: a force push']),
                ('git push origin :old --no-verify', [':old: a delete push', f'--no-verify: {skips}']),
                ('git push --mirror o; git push -d o x', ['--mirror: a mirror push', '-d: a delete push']),
                ('git -c core.hooksPath=/x push', [
                    "core.hookspath is set, so the push's hooks are taken from elsewhere, and a check in its usual "
                    'pre-push hook (a leak check, say) may not run'])):
            with self.subTest(command=command):
                self.assertEqual(asks(command), reasons)

    def test_over_asks_that_are_accepted(self):
        # One prompt is the cost: another program's `push` with a word that asks, `-o`'s value and a word after `--` (a
        # refspec there) read as options, the last of `--no-verify --verify` (git takes that one), and git's own usual
        # folder.
        self.assertKinds(('echo git push -f', 'force'), ('git push -o -f origin main', 'force'),
                         ('git push origin main -- --no-verify', 'no-verify'),
                         ('git push --no-verify --verify origin main', 'no-verify'),
                         ('git -c core.hooksPath=.git/hooks push', 'hooks-path'),
                         ('git stash push -m x -f', 'force'), ('docker compose push -d', 'delete'),
                         ('git diff push -d', 'delete'), ('git log --grep push -f', 'force'), ('echo push -f', 'force'),
                         ('find . -name push -delete', 'delete'), ("bash -c 'echo \"$@\"' x push -f", 'force'),
                         ('git -c core.hooksPath=/x commit -qm push', 'hooks-path'))

    def test_a_command_that_bash_can_not_read_either_is_refused(self):
        for command in ("git push 'unclosed", 'git push "unclosed', 'echo $(git push', 'git push ${x', 'echo `git push',
                        "docker push img; echo 'unclosed", "git push origin main && grep 'it's' x", 'git push; done'):
            with self.subTest(command=command):
                with self.assertRaises(push_guard.Broken) as refused:
                    asks(command)
                self.assertIn("bash can't read this command either: write it so that bash can read it (often a quote)",
                              str(refused.exception))
        for command in ("echo 'unclosed", 'grep "it\'s" x; fi'):  # no push in it: bash says what is wrong with it
            with self.subTest(command=command):
                self.assertEqual(asks(command), [])

    def test_bash_reads_a_command_and_runs_none_of_it(self):
        with tempfile.TemporaryDirectory() as folder:
            ran = Path(folder) / 'ran'
            with mock.patch.object(push_guard, 'SHFMT', ('sh', '-c', 'exit 1')):
                self.assertTrue(asks(f'touch {shlex.quote(str(ran))}\necho "é"; git push'))
            self.assertFalse(ran.exists())

    def test_what_only_shfmt_can_not_read_asks(self):
        # the real pair: zsh's `&!` is nothing shfmt reads as bash, and bash itself reads it
        [reason] = asks('git push origin main &!')
        self.assertTrue(reason.startswith('could not read the command ('), reason)
        with mock.patch.object(push_guard, 'SHFMT', ('sh', '-c', 'echo "1:1: odd" >&2; echo more >&2; exit 1')):
            self.assertEqual(asks('git push origin main'), ['could not read the command (1:1: odd)'])
            self.assertEqual(asks('ls -l'), [])
        # text that a shell in the command runs asks too, when it holds push
        [reason] = asks("bash -c 'git push; (('")
        self.assertTrue(reason.startswith('could not read the text it runs ('), reason)
        self.assertEqual(asks("bash -c 'ls; (('; git push"), [])


class Passes(unittest.TestCase):
    def assertPass(self, *commands):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(asks(command), [])

    def test_plain_pushes_however_chained(self):
        self.assertPass(
            'git push', 'git push -q origin main', 'git push -u origin feat', 'git push -q; cut -f4 x',
            'git push origin main 2>&1 | tail -1; d=$(echo a | cut -f4); git branch -d x',
            'git push && date +%s && rm -f x', 'git push --tags', 'git push --follow-tags -q',
            'git push -o ci.skip origin main', 'git push --push-option ci.skip o', 'git push --repo=o',
            'git push --no-force-with-lease o', 'git push -n o main', 'git push --dry-run --porcelain o', 'git push o :',
            'git push o HEAD:main', 'git push -- o main', 'git push --verify o main', 'git push -4 o',
            'cp f{,.bak}; git push origin main', "git commit -qm $'a\\nb' && git push", 'git "" push',
            'git commit -q --no-verify -m x && git push origin main', 'git -C "$HOME/src/c++" push origin main')

    def test_a_word_whose_value_is_not_known(self):
        self.assertPass(
            'git push origin "$b"', 'git push origin ${b}', 'git push "$@"', 'git push $R "$B"', 'git push origin origin/$b',
            'git push origin "$b:$b"', 'git push origin HEAD:refs/heads/$b', 'git -C "$d" push -q origin main',
            'git -c credential.helper="$H" push', 'git push -u origin "$(git branch --show-current)"',
            'git push origin "${B:-main}"', 'git push origin main $X-fix', 'git -C "$(pwd)" push origin main')

    def test_text_that_only_mentions_a_force_push(self):
        self.assertPass(
            "git commit -m 'never git push -f' && git push", 'git commit -m "use git push --force" -q',
            "cat <<'EOF'\ndon't git push -f\nEOF\ngit push", "cat <<-EOF\n\tgit push -f\n\tEOF\ngit push",
            'git push # then git push -f', "grep -n 'git push -f' notes.md", 'echo push',
            "a <<'E1' && b <<E2 && git push -q\nit's git push -f\nE1\nmore git push -f\nE2\necho done",
            'echo $((1+2)) ; git push origin main', 'echo "\\$(git push -f)"', "echo '$(git push -f)'",
            'cat <<E"OF"\n$(git push -f)\nEOF', "git commit -F - <<'EOF'\ngit push --force\nEOF",
            '(( x << 2 )) && git push origin main', "bash script.sh <<'EOF'\ngit push -f\nEOF")

    def test_other_commands_named_push(self):
        self.assertPass(
            'git stash push -m x', 'git log --grep push', 'git remote set-url --push o u', 'docker push img',
            'zellij action push', 'rm -f push', 'git -C r stash push', 'psql "$DB" -c "select push from t"',
            "$E cdp eval 'const x=[]; x.push(1); for (const a of b) {}'",
            # a lone `+` is no refspec (git refuses it), and `:!`, `:^`, `:(` leave paths out of a search
            'find . -exec grep -l push {} +', 'find . -name push -exec ls {} +', "git grep -n push -- ':!*.md'",
            "git grep -n push -- ':^docs'", "git log --grep push -- ':(exclude)docs'")

    def test_what_it_does_not_see(self):
        # The limitations entry names these: text that another shell runs, what runs the push or what its words hold is
        # not in the command's own words, or they are an odd spelling.
        self.assertPass(
            "ssh h 'git push -f'", "ssh -o 'ProxyCommand=git push -f' h", "eval 'git push -f'", "echo 'git push -f' | sh",
            "bash <<'EOF'\ngit push -f origin main\nEOF", "bash <(echo 'git push -f origin main')",
            "zsh -c 'git push -f'", "dash -c 'git push -f'", "$SHELL -c 'git push -f'", "su - u -c 'git push -f'",
            "sudo -s 'git push -f'", "env -S 'git push -f'", "watch 'git push -f'", "flock l -c 'git push -f'",
            "git submodule foreach 'git push -f origin HEAD'", "git rebase --exec 'git push -f' main",
            './deploy.sh', 'git pf', 'make push', 'gpf', 'git send-pack --force origin main',
            'gh api -X PATCH repos/o/r/git/refs/heads/main -F force=true', 'HUSKY=0 git push origin main',
            "python3 -c \"import os; os.system('git push -f')\"",
            'F=-f; git push $F', 'git push origin $X:main', "C='git push -f o'; $C", 'eval "$C"', 'bash -c "$CMD"',
            "git -c alias.p='push -f' p origin main", 'git config core.hooksPath /x && git push origin main',
            'git remote add --mirror=push b /x && git push b',
            # the odd spellings
            'git push --forc o', 'git push --del o x', 'git push --mir o', 'git push --no-verif o',
            'git push --force-if-includes o', 'git push $X--force', 'git push $X+main', 'git push --force$X',
            'git push origin $(echo +main)', 'git push ${F:+--force} origin main', "git push origin $'\\x2bmain'",
            'git push origin {+main,dev}', 'git push origin [+]main', 'git push --frobnicate o',
            'git [p]ush -f', 'git $X -f origin main; : push', '{git,push} -f origin main',
            "bash -c $'git push --force\\ncd r'", "bash -c -o pipefail 'git push -f'",
            'git -c remote.o.mirror=true push o', 'git -c remote.o.push=+main push o',
            'git --config-env=core.hooksPath=H push', 'list | xargs git push origin')


class BashRuns(unittest.TestCase):
    """What bash makes of a form: each runs in real bash with a stub `git` first on PATH that logs its words, in a
    scratch folder."""
    STUB = '#!{python}\nimport json, os, sys\nopen(os.environ["GIT_LOG"], "a").write(json.dumps(sys.argv[1:]) + "\\n")\n'

    def run_bash(self, command):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'bin').mkdir()
            stub = Path(d) / 'bin' / 'git'
            stub.write_text(self.STUB.format(python=sys.executable))
            stub.chmod(0o755)
            log = Path(d) / 'git.log'
            env = dict(os.environ, PATH=f"{d}/bin:{os.environ.get('PATH', '/usr/bin:/bin')}", GIT_LOG=str(log),
                       GIT_DIR=f'{d}/nowhere', HOME=d, GIT_CONFIG_NOSYSTEM='1')
            env.pop('X', None)
            subprocess.run(['bash', '-c', command], env=env, cwd=d, capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
            return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    FORCE = ['push', '-f', 'origin', 'main']

    def test_forms_that_run_a_force_push_and_ask(self):
        for command in ('echo $(( $(git push -f origin main >/dev/null; echo 1) + 1 ))',
                        'echo ${X:-$(git push -f origin main)}', 'cat <<EOF\n$(git push -f origin main)\nEOF',
                        'echo "$\'$(git push -f origin main)\'"', 'echo `echo \\`git push -f origin main\\``',
                        'echo "$(case x in x) git push -f origin main;; esac)"', 'G=git; $G push -f origin main',
                        "bash -c 'git push -f origin main'", "sh -euc 'git push -f origin main'",
                        "bash -ce 'git push -f origin main'", "bash -c -x 'git push -f origin main'",
                        "bash -c -- 'git push -f origin main'", 'g() { git "$@"; }; g push -f origin main',
                        'bash -c "git push \\"-f\\" origin main"', "bash -o pipefail -c 'git push -f origin main'",
                        'f() { git push -f origin main; }; f', 'git push "-f" origin \'main\'',
                        'push() { git push "$@"; }; push -f origin main'):
            with self.subTest(command=command):
                self.assertEqual(self.run_bash(command), [self.FORCE])
                self.assertEqual(kinds(asks(command)), ['force'])

    def test_forms_that_run_no_force_push_and_pass(self):
        for command in ('cat <<E"OF"\n$(git push -f origin main)\nEOF', 'echo "\\`git push -f origin main\\`"',
                        'echo "\\$(git push -f)"', "echo '$(git push -f)'", 'true # git push -f origin main'):
            with self.subTest(command=command):
                self.assertEqual(self.run_bash(command), [])
                self.assertEqual(asks(command), [])

    def test_forms_that_run_a_force_push_and_pass(self):
        # the limitations entry names these
        for command in ("eval 'git push -f origin main'", "bash <<'EOF'\ngit push -f origin main\nEOF",
                        "echo 'git push -f origin main' | sh", 'F=-f; git push $F origin main',
                        'git push $X-f origin main', 'git push $(echo -f) origin main', 'git push {-f,origin} main',
                        'touch ./push; git [p]ush -f origin main; : push'):
            with self.subTest(command=command):
                self.assertEqual(self.run_bash(command), [self.FORCE])
                self.assertEqual(asks(command), [])
        # `$'...'` is read as it is written: a word beside a line break in it is not the word that bash makes
        command = "bash -c $'git push --force\\ntrue'"
        self.assertEqual(self.run_bash(command), [['push', '--force']])
        self.assertEqual(asks(command), [])


class GitRuns(unittest.TestCase):
    """What skips the pre-push hook, by real git: a dry run (`-n`: git sends nothing, and still runs the hook) from a
    throwaway repo whose pre-push hook logs that it ran and exits 1, to a throwaway bare repo, with no config of the
    machine's. git runs the hook when it logs; skips it when it doesn't and git goes on (exit 0)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(HOME=str(d), GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        self.near, self.log = d / 'near', d / 'hook.log'
        self.elsewhere = d / 'elsewhere'  # a hooks folder with no hooks in it
        self.elsewhere.mkdir()
        for args in (('init', '-q', '--bare', str(d / 'far.git')), ('init', '-q', '-b', 'main', str(self.near)),
                     ('-C', str(self.near), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q',
                      '--allow-empty', '-m', 'one'),
                     ('-C', str(self.near), 'remote', 'add', 'o', str(d / 'far.git'))):
            subprocess.run(['git', *args], check=True, env=self.env, capture_output=True, timeout=30)
        hook = self.near / '.git' / 'hooks' / 'pre-push'
        hook.write_text(f'#!/bin/sh\necho ran >> {shlex.quote(str(self.log))}\nexit 1\n')
        hook.chmod(0o755)

    def skips(self, *words, **env):
        """Whether real git, run with these words, pushes without the hook."""
        self.log.unlink(missing_ok=True)
        done = subprocess.run(['git', '-C', str(self.near), *words], env=dict(self.env, **env), capture_output=True,
                              timeout=30)
        self.assertNotEqual(self.log.exists(), done.returncode == 0)  # git took the words: the hook ran, or it went on
        return not self.log.exists()

    def test_what_skips_the_hook_asks(self):
        elsewhere = f'core.hooksPath={self.elsewhere}'
        for words, skips, kind in ((('push', '-n', 'o', 'main'), False, []),
                                   (('push', '-n', '--verify', 'o', 'main'), False, []),
                                   (('push', '-n', '--no-verify', 'o', 'main'), True, ['no-verify']),
                                   (('push', '-n', 'o', 'main', '--no-verify'), True, ['no-verify']),
                                   (('-c', elsewhere, 'push', '-n', 'o', 'main'), True, ['hooks-path']),
                                   (('-c', elsewhere.lower().replace(str(self.elsewhere).lower(), str(self.elsewhere)),
                                     'push', '-n', 'o', 'main'), True, ['hooks-path']),
                                   (('-c', 'core.hooksPath=', 'push', '-n', 'o', 'main'), True, ['hooks-path'])):
            with self.subTest(words=words):
                self.assertEqual(self.skips(*words), skips)
                self.assertEqual(kinds(asks(shlex.join(['git', *words]))), kind)

    def test_routes_it_does_not_see(self):
        # git skips the hook here too, and push-guard passes (the limitations entry names these).
        env = {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.hooksPath', 'GIT_CONFIG_VALUE_0': str(self.elsewhere)}
        self.assertTrue(self.skips('push', '-n', 'o', 'main', **env))
        self.assertEqual(asks(' '.join(f'{k}={v}' for k, v in env.items()) + ' git push -n o main'), [])
        for words in (('-c', 'alias.pn=push --no-verify', 'pn', '-n', 'o', 'main'),
                      ('push', '-n', '--no-verif', 'o', 'main')):
            with self.subTest(words=words):
                self.assertTrue(self.skips(*words))
                self.assertEqual(asks(shlex.join(['git', *words])), [])
        subprocess.run(['git', '-C', str(self.near), 'config', 'core.hooksPath', str(self.elsewhere)], check=True,
                       env=self.env, capture_output=True, timeout=30)
        self.assertTrue(self.skips('push', '-n', 'o', 'main'))
        self.assertEqual(asks('git push -n o main'), [])


class Hook(unittest.TestCase):
    @staticmethod
    def run_hook(data):
        out = io.StringIO()
        code = push_guard.hook(io.StringIO(data if isinstance(data, str) else json.dumps(data)), out)
        return code, out.getvalue()

    def test_a_force_push_asks_with_its_reason(self):
        code, out = self.run_hook({'tool_name': 'Bash', 'tool_input': {'command': 'git push -f origin main'}})
        self.assertEqual(code, 0)
        answer = json.loads(out)['hookSpecificOutput']
        self.assertEqual((answer['hookEventName'], answer['permissionDecision']), ('PreToolUse', 'ask'))
        self.assertEqual(answer['permissionDecisionReason'], f'push-guard: -f: a force push{END}')

    def test_a_push_that_skips_the_pre_push_hook_asks_with_its_reason(self):
        # A Bash call's command and a Monitor call's alike; beside a force, both reasons, in the order of the words.
        skips = '--no-verify: a push that skips the pre-push hook, so a check there (a leak check, say) does not run'
        hooks = ("core.hookspath is set, so the push's hooks are taken from elsewhere, and a check in its usual "
                 'pre-push hook (a leak check, say) may not run')
        for tool, command, reason in (
                ('Bash', 'git push --no-verify origin main', f'push-guard: {skips}{END}'),
                ('Monitor', 'git push --no-verify origin main', f'push-guard: {skips}{END}'),
                ('Bash', 'git push -f --no-verify origin main', f'push-guard: -f: a force push; {skips}{END}'),
                ('Monitor', 'git push --no-verify --force origin main',
                 f'push-guard: {skips}; --force: a force push{END}'),
                ('Bash', 'git -c core.hooksPath=/x push origin main', f'push-guard: {hooks}{END}'),
                ('Monitor', 'git -c core.hooksPath=/x push origin main', f'push-guard: {hooks}{END}')):
            with self.subTest(tool=tool, command=command):
                code, out = self.run_hook({'tool_name': tool, 'tool_input': {'description': 'x', 'command': command}})
                self.assertEqual(code, 0)
                answer = json.loads(out)['hookSpecificOutput']
                self.assertEqual((answer['permissionDecision'], answer['permissionDecisionReason']), ('ask', reason))
        for tool in ('Bash', 'Monitor'):
            with self.subTest(tool=tool, command='--verify'):
                command = 'git push --verify origin main'
                data = {'tool_name': tool, 'tool_input': {'description': 'x', 'command': command}}
                self.assertEqual(self.run_hook(data), (0, ''))

    def test_a_command_that_bash_can_not_read_either_is_denied_with_what_to_do(self):
        for tool in ('Bash', 'Monitor'):
            _, out = self.run_hook({'tool_name': tool, 'tool_input': {'command': "git push origin main; echo 'x"}})
            answer = json.loads(out)['hookSpecificOutput']
            self.assertEqual(answer['permissionDecision'], 'deny')
            self.assertRegex(answer['permissionDecisionReason'],
                             r"^push-guard: could not read the command \(.+\), and bash can't read this command either: "
                             r'write it so that bash can read it \(often a quote\)\.$')

    def test_reasons_are_said_once(self):
        _, out = self.run_hook({'tool_name': 'Bash', 'tool_input': {'command': 'git push -f; git push -f'}})
        self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecisionReason'].count('-f: a force'), 1)

    def test_a_plain_push_and_a_command_with_no_push_say_nothing(self):
        for data in ({'tool_name': 'Bash', 'tool_input': {'command': 'git push -q; cut -f4 x'}},
                     {'tool_name': 'Bash', 'tool_input': {'command': 'ls', 'description': 'before git push -f'}},
                     {'tool_name': 'Bash', 'tool_input': {'command': ''}}):
            with self.subTest(data=data):
                self.assertEqual(self.run_hook(data), (0, ''))

    def test_a_monitors_command_is_read_as_a_bash_command_is(self):
        # A Monitor call runs a shell command as a background monitor: the hook's matcher sends it too (probed on
        # 2.1.336: the command is `tool_input.command`), and it is read as a Bash call's is.
        def monitor(command):
            return {'tool_name': 'Monitor', 'tool_input': {'description': 'probe', 'timeout_ms': 60000,
                                                           'command': command}}
        code, out = self.run_hook(monitor('git push --force origin main'))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecisionReason'],
                         f'push-guard: --force: a force push{END}')
        _, out = self.run_hook(monitor('while true; do git push -d origin old; sleep 30; done'))
        self.assertIn('a delete push', out)
        for data in (monitor('tail -f log | grep --line-buffered push'), monitor('git push origin main'),
                     {'tool_name': 'Monitor', 'tool_input': {'description': 'events', 'timeout_ms': 60000,
                                                             'ws': {'url': 'wss://events.example.com/push'}}}):
            with self.subTest(data=data):
                self.assertEqual(self.run_hook(data), (0, ''))  # a monitor of a WebSocket runs no command: it passes

    def test_its_own_failure_asks(self):
        # An input it doesn't know, no shfmt, a shfmt that hangs, a command nested too deep: the reason names the fault.
        for data in ({'tool_name': 'Bash', 'tool_input': {}}, {'tool_name': 'Bash', 'tool_input': {'command': 3}},
                     {'tool_name': 'Bash', 'tool_input': {'cmd': 'git push -f origin main'}}, {'tool_name': 'Bash'},
                     {'tool_input': 'git push -f'}, [1], 'not json', ''):
            with self.subTest(data=data):
                code, out = self.run_hook(data)
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(out)['hookSpecificOutput']['permissionDecision'], 'ask')
                self.assertIn('push-guard failed reading it (', out)
        push, ls = ({'tool_name': 'Bash', 'tool_input': {'command': command}} for command in ('git push', 'ls'))
        for shfmt, budget, said in ((('no-such-shfmt-here',), 5, "No such file or directory: 'no-such-shfmt-here'"),
                                    (('sleep', '5'), 0.2, 'TimeoutExpired')):
            with self.subTest(said=said), mock.patch.object(push_guard, 'SHFMT', shfmt), \
                    mock.patch.object(push_guard, 'BUDGET_S', budget):
                self.assertIn(said, self.run_hook(push)[1])
                self.assertEqual(self.run_hook(ls), (0, ''))
        self.assertIn('push-guard failed reading it (RecursionError', self.run_hook('[' * 100000)[1])

    def test_command_line(self):
        def run(args, data):
            return subprocess.run([sys.executable, str(SCRIPT), *args], input=json.dumps(data), capture_output=True,
                                  text=True, timeout=30)
        done = run(['hook'], {'tool_name': 'Bash', 'tool_input': {'command': 'git push --mirror o'}})
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertEqual(json.loads(done.stdout)['hookSpecificOutput']['permissionDecision'], 'ask')
        # Its input is UTF-8 whatever the machine's own encoding: as GB18030 the comment's last byte takes the line's end
        # with it, and the second line is a part of the comment.
        for command, said in (('ls # 推\ngit push -f origin main'.encode(), b'a force push'),
                              (b'\xff push', b'push-guard failed reading it (UnicodeDecodeError')):
            raw = subprocess.run([sys.executable, str(SCRIPT), 'hook'], capture_output=True, timeout=30,
                                 input=b'{"tool_input": {"command": "' + command.replace(b'\n', b'\\n') + b'"}}',
                                 env=dict(os.environ, PYTHONIOENCODING='gb18030'))
            self.assertEqual((raw.returncode, raw.stderr), (0, b''))
            self.assertIn(said, raw.stdout)
        for args in ((), ('check',), ('hook', 'x')):
            with self.subTest(args=args):
                done = run(args, {})
                self.assertEqual((done.returncode, done.stdout), (2, ''))
                self.assertIn('usage: push-guard hook', done.stderr)


class PluginWiring(unittest.TestCase):
    """hooks/hooks.json: one PreToolUse entry for Bash and Monitor, with the 10 s timeout, whose command is the sh line
    around the plugin's own script; the README shows the same line."""

    def test_the_entry(self):
        self.assertEqual(list(HOOKS), ['PreToolUse'])
        [entry] = HOOKS['PreToolUse']
        # Claude Code 2.1.336 reads a matcher of names joined by `|` as a list of tool names
        self.assertEqual(entry['matcher'], 'Bash|Monitor')
        [hook] = entry['hooks']
        self.assertEqual((hook['type'], hook['timeout']), ('command', 10))

    def test_the_line_is_one_sh_line_that_runs_the_plugins_script_once(self):
        self.assertTrue(COMMAND.startswith("sh -c '"), COMMAND)
        self.assertNotIn('\n', COMMAND)
        self.assertEqual(COMMAND.count(SCRIPT_VAR + ' hook'), 1)
        self.assertEqual(COMMAND.count('push-guard hook'), 1)

    def test_the_plugins_folder_is_an_argument_outside_the_quoted_script(self):
        # sh -c SCRIPT NAME REASON ROOT: the folder is the script's $2, in double quotes of its own
        words = shlex.split(COMMAND)
        self.assertEqual(len(words), 6, words)
        self.assertEqual(words[:2], ['sh', '-c'])
        self.assertNotIn('CLAUDE_PLUGIN_ROOT', words[2])
        self.assertEqual(words[3], 'push-guard')
        self.assertEqual(json.loads(words[4])['hookSpecificOutput']['permissionDecision'], 'ask')
        self.assertEqual(words[5], '${CLAUDE_PLUGIN_ROOT}')
        self.assertTrue(COMMAND.endswith(' "${CLAUDE_PLUGIN_ROOT}"'), COMMAND)
        self.assertEqual(COMMAND.count('CLAUDE_PLUGIN_ROOT'), 1)

    def test_the_readme_shows_the_line_from_hooks_json(self):
        shown = [line[4:] for line in (PLUGIN / 'README.md').read_text().splitlines() if line.startswith("    sh -c '")]
        self.assertEqual(shown, [COMMAND])


class HookLine(unittest.TestCase):
    """The hook's command line exactly as written in hooks/hooks.json, run by each shell on a hook input. Claude Code
    runs a hook's command with the machine's `sh`, and the line's own `sh -c` is the machine's `sh` too (dash on Debian
    and Ubuntu, bash on many others), so the line runs here under sh, bash and dash; a shell missing here is a skip,
    not a silent drop (test_every_shell_is_here). The plugin's folder is a scratch folder whose bin/push-guard is a
    stub, or this plugin's own folder, under a parent whose name holds a single quote and a space. It reaches the line
    in two forms that never run together: exported as CLAUDE_PLUGIN_ROOT and expanded by the shell (what Claude Code
    2.1.336 does for a command with no `args`), or put into the line's text in place of `${CLAUDE_PLUGIN_ROOT}` with
    the variable not exported (what its docs say: `${...}` resolves inline in `command`). The line runs the script for an
    input whose text holds `push` and passes every other one at once. With the script made to fail (the file missing or not
    executable, python gone, a non-zero exit, a signal) it asks; with it working, its answer comes through unchanged."""
    SHELLS = ('sh', 'bash', 'dash')
    FORMS = ('exported', 'substituted')
    PARENT = "it's a plugin folder"  # a single quote and spaces: they must not break the line

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / self.PARENT
        self.dir.mkdir()
        self.shells = [s for s in self.SHELLS if shutil.which(s)]

    def test_every_shell_is_here(self):
        # the machine's sh, and the two it most often is: dash on Debian and Ubuntu, bash on many others
        self.assertEqual(self.SHELLS, ('sh', 'bash', 'dash'))
        missing = [s for s in self.SHELLS if not shutil.which(s)]
        if missing:
            self.skipTest(f'{", ".join(missing)} not installed here, so the hook line was not run by it (a skip is '
                          'not a pass)')

    def root(self, name):
        root = self.dir / name
        (root / 'bin').mkdir(parents=True)
        return root

    def stub(self, name, body, interpreter=None):
        """A scratch plugin folder whose bin/push-guard runs this Python body; returns the folder. The stub is a
        `#!/bin/sh` script that execs the interpreter by its quoted path, so a path with a space or a quote works
        (a `#!` line can't hold a space)."""
        root = self.root(name)
        script = root / 'bin' / 'stub.py'
        script.write_text(f'import sys\n{body}\n')
        path = root / 'bin' / 'push-guard'
        path.write_text(
            f'#!/bin/sh\nexec {shlex.quote(interpreter or sys.executable)} {shlex.quote(str(script))} "$@"\n')
        path.chmod(0o755)
        return str(root)

    def run_line(self, root, command=None, shell='sh', data=None, form='exported'):
        if data is None:
            data = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}}).encode()
        env = {k: v for k, v in os.environ.items() if k != 'CLAUDE_PLUGIN_ROOT'}
        if form == 'exported':
            line, env['CLAUDE_PLUGIN_ROOT'] = COMMAND, root
        else:
            line = COMMAND.replace('${CLAUDE_PLUGIN_ROOT}', root)
        return subprocess.run([shell, '-c', line], input=data, env=env, capture_output=True, timeout=30)

    def failing_hooks(self):
        answer = json.dumps({'hookSpecificOutput': {'permissionDecision': 'allow'}})
        notexec = self.root('not-executable') / 'bin' / 'push-guard'
        notexec.write_text('#!/bin/sh\nexit 0\n')
        notexec.chmod(0o644)
        return {'missing file': str(self.root('missing')),
                'not executable': str(notexec.parents[1]),
                'python gone': self.stub('nopython', '', interpreter='/nonexistent/python3'),
                'exit 1': self.stub('exit1', 'sys.stdin.read(); sys.exit(1)'),
                'exit 2 (a block, if it were passed on)': self.stub('exit2', 'sys.stdin.read(); sys.exit(2)'),
                'killed': self.stub('killed', 'import os; sys.stdin.read(); os.kill(os.getpid(), 9)'),
                'exit 1 after an answer': self.stub('late', f'sys.stdin.read(); print({answer!r}); sys.exit(1)'),
                'killed after an answer': self.stub('late-kill', 'import os; sys.stdin.read(); '
                                                    f'print({answer!r}, flush=True); os.kill(os.getpid(), 9)')}

    def test_a_hook_that_fails_asks_when_the_input_holds_push_and_passes_the_rest(self):
        hooks = self.failing_hooks()
        for form, shell in [(form, shell) for form in self.FORMS for shell in self.shells]:
            for name, hook in hooks.items():
                for command, asked in (('git push origin main', True), ('git push -f origin main', True),
                                       ('git status && git log -1; echo done', False), ('ls -l /tmp', False),
                                       ('ls campus', False), ('echo pushing', True)):
                    with self.subTest(form=form, shell=shell, hook=name, command=command):
                        done = self.run_line(hook, command, shell, form=form)
                        self.assertEqual(done.returncode, 0, done.stderr)  # never a block (exit 2) or an error
                        if not asked:
                            self.assertEqual(done.stdout, b'')
                            continue
                        said = json.loads(done.stdout)['hookSpecificOutput']  # one document: a failed hook's own
                        self.assertEqual(said['hookEventName'], 'PreToolUse')  # output is dropped
                        self.assertEqual(said['permissionDecision'], 'ask')
                        self.assertIn('push-guard did not run', said['permissionDecisionReason'])

    def test_an_input_without_push_starts_nothing(self):
        # and so a push spelled in pieces passes (docs/limitations.md)
        record = self.dir / 'started'
        hook = self.stub('rec', f'open({str(record)!r}, "w"); sys.stdin.read(); sys.exit(1)')
        for shell in self.shells:
            for command, starts in (('ls -l', False), ('git status', False), ('git p\\ush -f origin main', False),
                                    ('git $X --force origin main', False), ('git push', True), ('echo pushing', True)):
                with self.subTest(shell=shell, command=command):
                    record.unlink(missing_ok=True)
                    done = self.run_line(hook, command, shell)
                    self.assertEqual((done.returncode, bool(done.stdout), record.exists()), (0, starts, starts))

    def test_the_line_reads_the_inputs_text_as_it_is(self):
        # The line's `*push*` is on the whole input: a folder or path with push in it asks too while the hook can't
        # run (an over-ask, accepted), and a push spelled with quotes or a backslash is not matched. Pinned as it is.
        hook = str(self.root('missing'))
        for data, asked in (({'tool_name': 'Bash', 'cwd': '/w/push-guard', 'tool_input': {'command': 'ls'}}, True),
                            ({'tool_name': 'Bash', 'tool_input': {'command': 'git p""ush -f origin main'}}, False),
                            ({'tool_name': 'Bash', 'tool_input': {'command': 'git p\\ush -f origin main'}}, False),
                            ({'tool_name': 'Bash', 'tool_input': {'description': 'push', 'command': 'ls'}}, True)):
            with self.subTest(data=data):
                done = self.run_line(hook, data=json.dumps(data).encode())
                self.assertEqual((done.returncode, bool(done.stdout)), (0, asked))

    def test_a_hook_that_works_gives_its_own_answer_unchanged(self):
        reason = 'push-guard: a "quoted" back\\slash $HOME `x` * ? ; \'q\' \n and é'
        ask = {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'ask',
                                      'permissionDecisionReason': reason}}
        for ensure_ascii in (True, False):
            text = json.dumps(ask, ensure_ascii=ensure_ascii).encode()
            hook = self.stub(f'ask{ensure_ascii}', f'sys.stdin.read(); sys.stdout.buffer.write({text!r} + b"\\n")')
            for form, shell in [(form, shell) for form in self.FORMS for shell in self.shells]:
                with self.subTest(form=form, shell=shell, ensure_ascii=ensure_ascii):
                    done = self.run_line(hook, 'git push origin main', shell, form=form)
                    self.assertEqual((done.returncode, done.stdout), (0, text))  # but for the final newline
        # exit 0 and no output is a pass, push or not: so a push-guard file emptied by hand, which exits 0, passes
        # every call (the README says so)
        passes = self.stub('pass', 'sys.stdin.read()')
        for command in ('ls', 'git push origin main', 'git push -f origin main'):
            with self.subTest(pass_on=command):
                done = self.run_line(passes, command)
                self.assertEqual((done.returncode, done.stdout), (0, b''))

    def test_the_stubs_run_an_interpreter_whose_path_holds_a_space_and_a_quote(self):
        # The harness itself: a stub reaches its interpreter by a quoted path, whose space a `#!` line could not hold
        python = self.dir / "py thon's" / 'python3'
        python.parent.mkdir()
        python.symlink_to(sys.executable)
        text = json.dumps({'hookSpecificOutput': {'permissionDecision': 'ask'}}).encode()
        hook = self.stub('spaced', f'sys.stdin.read(); sys.stdout.buffer.write({text!r})', interpreter=str(python))
        done = self.run_line(hook, 'git push')
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, text, b''))

    def test_the_hook_gets_the_input_unchanged(self):
        # Byte for byte, newlines between the JSON's tokens included; but for newlines at its very end, which the
        # line's `$(cat)` drops (JSON doesn't need them).
        record = self.dir / 'stdin'
        hook = self.stub('rec', f'open({str(record)!r}, "wb").write(sys.stdin.buffer.read())')
        event = {'tool_name': 'Bash', 'tool_input': {'command': 'echo "é $x `y` \\\n *"\nls  # a   push'}}
        for name, data in (('one line', json.dumps(event, ensure_ascii=False).encode()),
                           ('lines between tokens', json.dumps(event, ensure_ascii=False, indent=1).encode())):
            for form, shell in [(form, shell) for form in self.FORMS for shell in self.shells]:
                with self.subTest(data=name, form=form, shell=shell):
                    record.unlink(missing_ok=True)
                    self.assertEqual(self.run_line(hook, data=data, shell=shell, form=form).returncode, 0)
                    self.assertEqual(record.read_bytes(), data)

    def test_the_line_gives_a_monitors_call_to_the_real_push_guard(self):
        data = json.dumps({'tool_name': 'Monitor', 'tool_input': {'description': 'x', 'timeout_ms': 1000,
                                                                  'command': 'git push --mirror origin'}}).encode()
        for shell in self.shells:
            with self.subTest(shell=shell):
                done = self.run_line(str(PLUGIN), shell=shell, data=data)
                said = json.loads(done.stdout)['hookSpecificOutput']
                self.assertEqual((done.returncode, said['permissionDecision']), (0, 'ask'))
                self.assertEqual(kinds([said['permissionDecisionReason']]), ['mirror'])

    def test_with_the_real_push_guard_the_line_gives_its_answers(self):
        quoted = self.dir / 'push-guard'  # this plugin's own folder, reached through a path with a quote and spaces
        quoted.symlink_to(PLUGIN, target_is_directory=True)
        for root in (str(PLUGIN), str(quoted)):
            for form, shell in [(form, shell) for form in self.FORMS for shell in self.shells]:
                for command, kind in (('git push --force origin main', 'force'), ('git push -d origin x', 'delete'),
                                      ('git push --mirror origin', 'mirror'),
                                      ('git push --no-verify origin main', 'no-verify'),
                                      ('git push &!', None), ('git push origin "main', 'broken'),
                                      ('git push -q origin main 2>&1 | tail -1; cut -f4 /dev/null', 'pass'),
                                      ('ls', 'pass')):
                    with self.subTest(root=root, form=form, shell=shell, command=command):
                        done = self.run_line(root, command, shell, form=form)
                        self.assertEqual(done.returncode, 0, done.stderr)
                        if kind == 'pass':
                            self.assertEqual(done.stdout, b'')
                            continue
                        said = json.loads(done.stdout)['hookSpecificOutput']
                        self.assertEqual(said['permissionDecision'], 'deny' if kind == 'broken' else 'ask')
                        self.assertTrue(said['permissionDecisionReason'].startswith('push-guard: '), said)
                        self.assertNotIn('did not run', said['permissionDecisionReason'])
                        if kind and kind != 'broken':
                            self.assertEqual(kinds([said['permissionDecisionReason']]), [kind])

    def test_the_folder_it_runs_in_can_not_stand_in_for_pythons_library(self):
        # `export PYTHONPATH=$PYTHONPATH:/x` leaves an empty first part, which is the current folder: a repository's own
        # json.py would run in the hook
        folder = self.dir / 'clone'
        folder.mkdir()
        (folder / 'json.py').write_text(f'open({str(self.dir / "ran")!r}, "w")\n')
        done = subprocess.run([str(SCRIPT), 'hook'], input=b'{"tool_input": {"command": "git push -f"}}', cwd=folder,
                              env=dict(os.environ, PYTHONPATH=':/x'), capture_output=True, timeout=30)
        self.assertEqual((done.returncode, done.stderr, (self.dir / 'ran').exists()), (0, b'', False))
        self.assertIn(b'a force push', done.stdout)


if __name__ == '__main__':
    unittest.main()

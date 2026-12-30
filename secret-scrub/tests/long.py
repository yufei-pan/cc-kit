"""usage: python3 long.py: the long tests, side by side: every test_*.py here but test_quick.py, and test_plugins.mjs (node).
`make test` runs this file; the self-test does not, as they take minutes and make keys with openssl, ssh-keygen and puttygen,
which a user's machine may lack. A program that is missing is named (NOT CHECKED), and what needs it does not run.

Prints one line a script as it ends, and all that a failed one printed. Exit 1 when one failed."""
import concurrent.futures, os, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Against a hang only: about five times the longest script's 680 s on a busy machine.
TIMEOUT_S = 3600
# The tests read git's output, so no git settings but a repo's own: a `color.ui` or a `GIT_EXTERNAL_DIFF` of the user's
# breaks that.
ENV = dict({k: v for k, v in os.environ.items() if not k.startswith('GIT_')}, GIT_CONFIG_GLOBAL=os.devnull,
           GIT_CONFIG_NOSYSTEM='1')


def run(script):
    """(how it ended, its output); no script writes a .pyc into the checkout (-B)."""
    cmd = [sys.executable, '-I', '-B', script] if script.suffix == '.py' else ['node', script]
    t = time.monotonic()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=HERE, env=ENV)
    try:
        out, how = p.communicate(timeout=TIMEOUT_S)[0], None
    except subprocess.TimeoutExpired:
        p.terminate()
        out, how = p.communicate()[0], f'ran past {TIMEOUT_S} s'
    how = how or ('ok' if p.returncode == 0 else f'FAILED (exit {p.returncode})')
    return f'{how} ({time.monotonic() - t:.0f} s)', out.decode(errors='replace')


scripts = sorted(p for p in HERE.glob('test_*.*') if p.suffix in ('.py', '.mjs') and p.name != 'test_quick.py')
if not shutil.which('node'):
    scripts = [p for p in scripts if p.suffix == '.py']
    print('NOT CHECKED: no node on PATH, so the plugins for pi and opencode were not tested')
failed = False
with concurrent.futures.ThreadPoolExecutor(len(scripts)) as pool:
    jobs = {pool.submit(run, p): p for p in scripts}
    for job in concurrent.futures.as_completed(jobs):
        how, out = job.result()
        print(f'{jobs[job].name}: {how}', flush=True)
        if how.startswith('ok'):
            print(''.join(line + '\n' for line in out.splitlines() if line.startswith('NOT CHECKED')), end='', flush=True)
        else:
            failed = True
            print(out, flush=True)
sys.exit(failed)
